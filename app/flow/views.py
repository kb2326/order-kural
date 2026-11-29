"""What the owner's screens show, built from the records: one page per customer (the two paper notebooks joined up)
and a 'Today' list of what needs him. Plain reads only; nothing here changes the books."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from app.domain.catalog import Catalog
from app.domain.gst import STATE_NAMES
from app.domain.khata import balance
from app.domain.money import format_inr
from app.domain.order import describe
from app.flow import stock
from app.store.db import Store

NOTE_PREFIX = "Forwarded voice note from a buyer: "
FIELD_NAMES = {"transport": "Transport", "payment": "Payment", "gstin": "GSTIN", "state": "State", "city": "Town"}
IST = timedelta(hours=5, minutes=30)


def when(utc_text: str | None) -> str:
    """SQLite's UTC timestamp -> '29 Nov, 2:10 pm' in India time."""
    if not utc_text:
        return ""
    t = datetime.strptime(utc_text[:19], "%Y-%m-%d %H:%M:%S") + IST
    return f"{t.day} {t:%b}, {t.hour % 12 or 12}:{t:%M} {'am' if t.hour < 12 else 'pm'}"


def _name(catalog: Catalog, code: str) -> str:
    item = catalog.get(code)
    return item.name if item else code


def piece_view(piece: dict) -> dict:
    words = piece["transcript"]
    forwarded = words.startswith(NOTE_PREFIX)
    return {"kind": "Forwarded voice note" if forwarded else "Said by owner",
            "words": words[len(NOTE_PREFIX):] if forwarded else words}


def _timeline(store: Store, catalog: Catalog, order_id: int) -> list[dict]:
    """Every piece that changed this order, oldest first: when, how it came in, the words, and what it changed."""
    out = []
    for ev in store.events_for_order(order_id):
        changes = []
        for d in json.loads(ev["change_json"]):
            if not d.get("item_code"):  # a detail: 'Transport: KPN', 'State: Kerala'
                value = STATE_NAMES.get(d["after"], d["after"]) if d["field"] == "state" else d["after"]
                changes.append(f"{FIELD_NAMES.get(d['field'], d['field'])}: {value}")
                continue
            what = _name(catalog, d["item_code"])
            changes.append(f"{what} removed" if d["kind"] == "removed" else
                           f"{what}: {d['before']} → {d['after']}" if d["kind"] == "changed" else f"{what} {d['after']}")
        out.append({"at": when(ev["created_at"]), **piece_view(ev), "changes": changes})
    return out


def _order_view(store: Store, catalog: Catalog, order, created: dict[int, str]) -> dict:
    bill = store.bill_for_order(order.id)
    inv = json.loads(bill["lines_json"]) if bill else None
    lines = [{"item": _name(catalog, l.item_code), "qty": describe(l), "quantity": l.quantity,
              "rate": format_inr(l.rate_paise), "amount": format_inr(l.quantity * l.rate_paise)} for l in order.lines]
    subtotal = sum(l.quantity * l.rate_paise for l in order.lines)
    return {"id": order.id, "state": order.state, "started": when(created.get(order.id)), "lines": lines,
            "pcs": sum(l.quantity for l in order.lines), "subtotal_paise": subtotal, "subtotal": format_inr(subtotal),
            "transport": order.transport, "payment": order.payment,
            "bill_number": bill["number"] if bill else None, "invoice_no": inv["invoice_no"] if inv else None,
            "invoice_total": format_inr(bill["total_paise"]) if bill else None,
            "timeline": _timeline(store, catalog, order.id)}


def reminder_text(shop: dict, customer: str, balance_paise: int, last_invoice: str | None) -> str:
    bill = f" (last invoice {last_invoice})" if last_invoice else ""
    return (f"Vanakkam {customer}, this is {shop['name']}. Your balance is {format_inr(balance_paise)}{bill}. "
            f"Kindly pay by UPI or bank transfer. Thank you.")


def customer_page(store: Store, catalog: Catalog, shop: dict, customer_id: int) -> dict:
    name = store.customer_name(customer_id)
    created = store.order_dates()
    orders = [o for o in store.orders_in_states(["open", "billed", "shipped", "cancelled"])
              if store.customer_id_of_order(o.id) == customer_id]
    orders.sort(key=lambda o: o.id, reverse=True)
    views = [_order_view(store, catalog, o, created) for o in orders]
    entries = store.ledger_for(customer_id)
    bal = balance(entries)
    last_invoice = next((v["invoice_no"] for v in views if v["invoice_no"]), None)
    city = next((c["city"] for c in store.all_customers() if c["id"] == customer_id), None)
    khata = [{"at": when(e["created_at"]), "kind": e["kind"], "mode": e.get("mode"),
              "amount": format_inr(e["amount_paise"]), "amount_paise": e["amount_paise"]} for e in entries]
    return {"id": customer_id, "name": name, "city": city, "balance_paise": bal, "balance": format_inr(abs(bal)),
            "open": [v for v in views if v["state"] == "open"],
            "past": [v for v in views if v["state"] != "open"], "khata": khata,
            "reminder": reminder_text(shop, name, bal, last_invoice) if bal > 0 else None}


def customers(store: Store, catalog: Catalog) -> list[dict]:
    """The customer list: who has an open order, how big, and who owes what."""
    open_by_name = {}
    for o in store.open_orders():
        open_by_name.setdefault(o.customer_name, []).append(o)
    out = []
    for c in store.all_customers():
        mine = open_by_name.get(c["name"], [])
        pcs = sum(l.quantity for o in mine for l in o.lines)
        value = sum(l.quantity * l.rate_paise for o in mine for l in o.lines)
        pieces = sum(len(store.events_for_order(o.id)) for o in mine)
        bal = balance(store.ledger_for(c["id"]))
        out.append({**c, "open_pcs": pcs, "open_value": format_inr(value), "open_pieces": pieces,
                    "balance_paise": bal, "balance": format_inr(abs(bal))})
    return out


def today(store: Store, catalog: Catalog) -> dict:
    """What needs the owner now: orders to bill, goods to send, money to collect, stock running low."""
    ids = {c["name"]: c["id"] for c in store.all_customers()}
    to_bill = [{"id": ids.get(o.customer_name), "customer": o.customer_name, "pcs": sum(l.quantity for l in o.lines),
                "value": format_inr(sum(l.quantity * l.rate_paise for l in o.lines))} for o in store.open_orders()]
    to_send = []
    for o in store.orders_in_states(["billed"]):
        bill = store.bill_for_order(o.id)
        to_send.append({"id": ids.get(o.customer_name), "customer": o.customer_name, "transport": o.transport,
                        "invoice_no": json.loads(bill["lines_json"])["invoice_no"] if bill else None})
    dues = []
    for c in store.all_customers():
        bal = balance(store.ledger_for(c["id"]))
        if bal > 0:
            dues.append({"id": c["id"], "customer": c["name"], "balance_paise": bal, "balance": format_inr(bal)})
    dues.sort(key=lambda d: -d["balance_paise"])
    low = [{"item": r["name"], "available": r["available"], "on_open_orders": r["on_open_orders"]}
           for r in stock.view(store, catalog)
           if r["available"] is not None and r["available"] - r["on_open_orders"] < max(r["min_qty"], 1) * 5]
    return {"to_bill": to_bill, "to_send": to_send, "dues": dues,
            "due_total": format_inr(sum(d["balance_paise"] for d in dues)), "low_stock": low}
