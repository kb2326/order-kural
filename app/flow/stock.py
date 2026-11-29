"""Stock, worked out from the books instead of typed in: opening stock from the catalogue, minus what was billed.
Goods leave the shop on the tax invoice, so a bill takes stock out and undoing the bill puts it back by itself.
Pieces on open (not yet billed) orders are shown separately, so the owner sees what is already promised."""
from __future__ import annotations

from app.domain.catalog import Catalog, Item
from app.store.db import Store


def _quantities(store: Store, states: list[str], skip_order_id: int | None = None) -> dict[str, int]:
    out: dict[str, int] = {}
    for order in store.orders_in_states(states):
        if order.id == skip_order_id:
            continue
        for line in order.lines:
            out[line.item_code] = out.get(line.item_code, 0) + line.quantity
    return out


def view(store: Store, catalog: Catalog) -> list[dict]:
    """One row per item: opening stock, billed (gone), on open orders (promised), available (on the shelf)."""
    billed = _quantities(store, ["billed", "shipped"])
    promised = _quantities(store, ["open"])
    rows = []
    for item in catalog.all():
        sold = billed.get(item.code, 0)
        rows.append({"code": item.code, "name": item.name, "rate_paise": item.rate_paise,
                     "set": " ".join(f"{s}{q}" for s, q in item.set_ratio), "min_kind": item.min_kind,
                     "min_qty": item.min_qty, "opening": item.stock_pcs, "billed": sold,
                     "on_open_orders": promised.get(item.code, 0),
                     "available": None if item.stock_pcs is None else item.stock_pcs - sold})
    return rows


def available(store: Store, item: Item) -> int | None:
    if item.stock_pcs is None:
        return None
    return item.stock_pcs - _quantities(store, ["billed", "shipped"]).get(item.code, 0)


def shortages(store: Store, catalog: Catalog, lines, order_id: int | None) -> list[str]:
    """Problems for an order being read back: more pieces than are free on the shelf (after other open orders)."""
    others = _quantities(store, ["open"], skip_order_id=order_id)
    out = []
    for line in lines:
        item = catalog.get(line.item_code)
        free = available(store, item) if item else None
        if free is not None and line.quantity + others.get(item.code, 0) > free:
            out.append(f"Only {max(free - others.get(item.code, 0), 0)} {item.name} in stock")
    return out
