"""The agent's hands: the tools the LLM may call, over the shop's tested services.

Rules this file enforces, whatever the LLM does:
- Write tools only *stage* a change. Nothing is saved until confirm_pending runs AND the owner's last words were a yes
  word (words.classify), or he tapped Sari.
- One thing waits for "sari" at a time. More changes for the same customer merge into it; anything else is refused
  until he says sari or cancel.
- Every sentence about orders, bills, khata or answers comes from say.render, from facts these tools computed.
"""
from __future__ import annotations

import difflib
import json
import re
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from app.agent import say, words
from app.domain.catalog import normalise
from app.domain.changes import CustomerRef, PieceResult
from app.domain.order import Order, describe
from app.domain.rules import normalise_payment
from app.flow import ask, stock
from app.flow.pieces import PieceService, PieceStateError, Proposal
from app.flow.shop import ShopError, ShopService

RECENT_TURNS = 6

TOOL_NAMES = ("find_customer", "get_open_order", "add_to_order", "change_line", "remove_line", "set_detail",
              "bill_order", "record_payment", "mark_shipped", "ask_shop", "confirm_pending", "discard_pending")


@dataclass
class ToolResult:
    facts: dict
    say: str
    ui: dict
    wrote: bool
    repeat: bool = False  # an identical call already ran this turn: do not speak it again
    kind: str = ""  # which say.render sentence this is ('' for read tools)


@dataclass
class Pending:
    kind: str  # "order" | "bill" | "payment" | "ship"
    customer: str
    piece_id: int | None = None
    changes: list[dict] = field(default_factory=list)
    city: str | None = None
    args: dict = field(default_factory=dict)
    view: dict = field(default_factory=dict)
    staged_turn: int = 0  # the turn of speech in which this was read back


def _loose_items(items: Any) -> list[dict]:
    """LLMs sometimes send items as a JSON string or as plain names (27 Nov live check). Accept both, so a tool
    never crashes; a bare name then becomes a 'No quantity' problem the owner hears."""
    if isinstance(items, list) and items and all(isinstance(i, str) for i in items) \
            and items[0].lstrip().startswith(("[", "{")):
        items = ", ".join(items)  # streamed JSON split at commas (27 Nov live voice check): put it back together
    if isinstance(items, str):
        try:  # raw_decode reads the first complete JSON value and ignores stray trailing brackets
            items = json.JSONDecoder().raw_decode(items.strip())[0]
        except json.JSONDecodeError:
            items = [items]
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        raise TypeError("items must be a list")
    return [i if isinstance(i, dict) else {"name_as_spoken": str(i)} for i in items]


def _total(order: Order) -> int:
    return sum(l.quantity * l.rate_paise for l in order.lines)


class AgentSession:
    def __init__(self, pieces: PieceService, shop: ShopService, source: str = "live", now=None):
        self.pieces = pieces
        self.shop = shop
        self.store = pieces.store
        self.catalog = pieces.catalog
        self.source = source
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.pending: Pending | None = None
        self.language = say.DEFAULT
        self.last_user_text = ""
        self.recent_heard: list[str] = []  # the last few things the owner said, for grounding checks
        self.turn = 0
        self.since_saved: list[str] = []  # everything said since the last save or cancel: the words behind a piece
        self._last_call: tuple | None = None  # (turn, name, args) of the last tool call, and its result
        self.yes_used_turn = -1  # a yes word approves one thing only
        self.note_keys: list[str] = []  # fingerprints of forwarded notes behind what is being staged now
        self.brain = None  # the text brain for this conversation, if any (kept here so eviction frees it)
        self.lock = threading.RLock()  # HTTP taps (worker threads) and voice tools (event loop) share a session

    # ---- plumbing ------------------------------------------------------------------------------------------
    def heard(self, text: str, language: str | None = None) -> None:
        """Called by every brain before each LLM turn, with what the owner just said."""
        self.last_user_text = text
        self.recent_heard = (self.recent_heard + [text])[-RECENT_TURNS:]
        self.turn += 1  # a new thing said: the same tool call is allowed again
        self.since_saved = (self.since_saved + [text])[-RECENT_TURNS:]
        if language:
            self.language = say.lang(language)

    def _say(self, kind: str, facts: dict, wrote: bool) -> ToolResult:
        return ToolResult(facts=facts, say=say.render(kind, facts, self.language), ui=self.slip(), wrote=wrote,
                          kind=kind)

    def _quiet(self, facts: dict) -> ToolResult:
        """A read tool: facts go back to the LLM, nothing is spoken by code."""
        return ToolResult(facts=facts, say="", ui=self.slip(), wrote=False)

    def slip(self) -> dict:
        p = self.pending
        return {"pending": None if p is None else {"kind": p.kind, "customer": p.customer, **p.view}}

    def _name(self, code: str) -> str:
        item = self.catalog.get(code)
        return item.name if item else code

    def _lines_view(self, order: Order) -> list[dict]:
        return [{"item": self._name(l.item_code), "qty": describe(l), "rate_paise": l.rate_paise,
                 "amount_paise": l.quantity * l.rate_paise, "flags": l.flags} for l in order.lines]

    def _open_order(self, customer: str) -> Order | None:
        wanted = normalise(customer)
        found = [o for o in self.store.open_orders() if normalise(o.customer_name) == wanted]
        return found[-1] if found else None

    def _customer_id(self, customer: str) -> int | None:
        found = self.store.find_customers(customer)
        return found[0]["id"] if found else None

    def _near_customer(self, customer: str) -> str | None:
        names = [c["name"] for c in self.store.all_customers()]
        close = difflib.get_close_matches(customer, names, n=1, cutoff=0.75)
        return close[0] if close else None

    def _busy(self, customer: str, kind: str) -> ToolResult | None:
        p = self.pending
        if p and (p.kind != kind or kind != "order" or normalise(p.customer) != normalise(customer)):
            return self._say("other_pending", {"customer": p.customer}, wrote=False)
        return None

    # ---- forwarded notes -----------------------------------------------------------------------------------
    def note_seen(self, keys: list[str]) -> ToolResult | None:
        """Was this forwarded note (same audio bytes, or same words) already used? Then say so instead of adding
        it twice. A note whose order was cancelled may be forwarded again."""
        for key in keys:
            piece_id = self.store.note_piece(key)
            piece = self.store.get_piece(piece_id) if piece_id else None
            if piece is None:
                continue
            if piece["state"] == "applied":
                order = self.store.get_order(piece["order_id"]) if piece["order_id"] else None
                return self._say("note_duplicate", {"customer": order.customer_name if order else "?"},
                                 wrote=False)
            if piece["state"] == "read_back":
                return self._say("note_waiting", {}, wrote=False)
        return None

    def note_arrived(self, keys: list[str]) -> None:
        """A new forwarded note: remember its fingerprints until what it asked for is saved or cancelled."""
        self.note_keys = list(dict.fromkeys(self.note_keys + keys))

    # ---- read tools ----------------------------------------------------------------------------------------
    def find_customer(self, name: str, city: str | None = None) -> ToolResult:
        matches = [c for c in self.store.find_customers(name) if not city or not c["city"]
                   or normalise(c["city"]) == normalise(city)]
        return self._quiet({"matches": matches, "near": self._near_customer(name) if not matches else None})

    def get_open_order(self, customer: str) -> ToolResult:
        order = self._open_order(customer)
        if order is None:
            return self._quiet({"customer": customer, "open_order": None})
        return self._quiet({"customer": order.customer_name, "lines": self._lines_view(order),
                            "transport": order.transport, "payment": order.payment, "total_paise": _total(order)})

    # ---- order changes -------------------------------------------------------------------------------------
    def add_to_order(self, customer: str, items: list[dict], city: str | None = None, transport: str | None = None,
                     payment: str | None = None, gstin: str | None = None, state: str | None = None) -> ToolResult:
        changes = [{"op": "add_line", "name_as_spoken": i.get("name_as_spoken") or i.get("item_code") or "",
                    "item_code": i.get("item_code") or None, "sizes": i.get("sizes") or {},
                    "quantity_total": i.get("quantity_total"), "sets": i.get("sets") or None,
                    "rate_spoken": i.get("rate_spoken")}
                   for i in _loose_items(items)]
        changes += [{"op": "set_field", "field": f, "value": v}
                    for f, v in (("transport", transport), ("payment", payment), ("gstin", gstin), ("state", state))
                    if v]
        return self._stage_order(customer, city, changes)

    def change_line(self, customer: str, item_code: str, sizes: dict | None = None,
                    quantity_total: int | None = None, sets: int | None = None) -> ToolResult:
        return self._stage_order(customer, None, [{"op": "change_line", "item_code": item_code, "sizes": sizes,
                                                   "quantity_total": quantity_total, "sets": sets or None}])

    def remove_line(self, customer: str, item_code: str) -> ToolResult:
        return self._stage_order(customer, None, [{"op": "remove_line", "item_code": item_code}])

    def set_detail(self, customer: str, field: str, value: str) -> ToolResult:
        return self._stage_order(customer, None, [{"op": "set_field", "field": field, "value": value}])

    def _ungrounded_sizes(self, change: dict) -> list[str]:
        """Size labels with numbers (ages, waists) whose numbers the owner never said in his recent words
        (27 Nov eval: the LLM put '1-10 yrs' on 'shorts set 20'). Letter sizes are not checked: live STT writes
        them oddly ('SR' for 'S aaru')."""
        said = set(re.findall(r"\d+", " ".join(self.recent_heard)))
        return [label for label in (change.get("sizes") or {})
                if re.search(r"\d", label) and not set(re.findall(r"\d+", label)) <= said]

    def _stage_order(self, customer: str, city: str | None, changes: list[dict]) -> ToolResult:
        customer = (customer or "").strip()
        # Drop only the lines whose sizes were never said; keep the rest and tell the owner which were dropped.
        size_problems = [f"Size not said: {label}" for ch in changes for label in self._ungrounded_sizes(ch)]
        changes = [ch for ch in changes if not self._ungrounded_sizes(ch)]
        if size_problems and not changes:
            return self._say("problems", {"customer": customer or "?", "problems": size_problems}, wrote=False)
        if not customer:
            return self._say("ask_customer", {"near": None}, wrote=False)
        busy = self._busy(customer, "order")
        if busy:
            return busy
        old = self.pending
        combined = (old.changes if old else []) + changes
        city = city or (old.city if old else None)
        result = PieceResult(intent="order_changes", changes=combined,
                             customer=CustomerRef(name_as_spoken=customer, city=city))
        said_text = " | ".join(t for t in self.since_saved if words.classify(t) != "yes") or self.last_user_text
        proposal: Proposal = self.pieces.propose(said_text, result, source=self.source)
        if proposal.ask_customer:
            near = self._near_customer(customer) if proposal.readback.startswith("Is this for") else None
            return self._say("ask_customer", {"near": near}, wrote=False)
        if not proposal.diff or (proposal.is_new_order and not proposal.order.lines):
            # Nothing usable, or a new order with no items (27 Nov eval: a Rs 0 order with only a transport).
            problems = proposal.problems or ["No items in the order yet"]
            self.pieces.discard_if_waiting(proposal.piece_id)
            return self._say("problems", {"customer": customer, "problems": problems}, wrote=False)
        if old and old.piece_id:
            self.pieces.discard(old.piece_id)
        latest: dict[str, str] = {}  # one phrase per item or field, with its final value
        for d in proposal.diff:
            key = d.item_code or d.field
            latest[key] = (f"{self._name(d.item_code)} removed" if d.kind == "removed" else
                           f"{self._name(d.item_code)} {d.after}" if d.item_code else f"{d.field} {d.after}")
        changed, removed = list(latest.values()), []
        total = _total(proposal.order)
        short = stock.shortages(self.store, self.catalog, proposal.order.lines, proposal.order_id)
        self.pending = Pending(staged_turn=self.turn, kind="order", customer=proposal.order.customer_name, piece_id=proposal.piece_id,
                               changes=combined, city=city,
                               view={"lines": self._lines_view(proposal.order), "total_paise": total,
                                     "transport": proposal.order.transport, "payment": proposal.order.payment,
                                     "problems": size_problems + proposal.problems + short,
                                     "is_new_order": proposal.is_new_order})
        if self.note_keys:  # the forwarded note(s) behind this order now point at the piece waiting for sari
            self.store.link_note_keys(self.note_keys, proposal.piece_id)
        return self._say("staged", {"customer": proposal.order.customer_name, "changes": changed + removed,
                                    "total_paise": total, "problems": size_problems + proposal.problems + short,
                                    "piece_id": proposal.piece_id}, wrote=True)

    # ---- bill, payment, shipping ---------------------------------------------------------------------------
    def bill_order(self, customer: str) -> ToolResult:
        busy = self._busy(customer, "bill")
        if busy:
            return busy
        order = self._open_order(customer)
        if order is None or not order.lines:
            return self._say("no_open_order", {"customer": customer}, wrote=False)
        try:
            inv = self.shop.preview_invoice(order)
        except ShopError as e:  # e.g. place of supply unknown: the owner must say the state or GSTIN
            return self._say("problems", {"customer": order.customer_name, "problems": [str(e)]}, wrote=False)
        self.pending = Pending(staged_turn=self.turn, kind="bill", customer=order.customer_name, args={"order_id": order.id},
                               view={"lines": self._lines_view(order), "taxable_paise": inv.taxable_paise,
                                     "tax_paise": inv.igst_paise + inv.cgst_paise + inv.sgst_paise,
                                     "total_paise": inv.grand_total_paise, "interstate": inv.interstate,
                                     "b2b": inv.b2b})
        return self._say("bill_staged", {"customer": order.customer_name, "total_paise": inv.grand_total_paise,
                                         "items": len(order.lines), "pcs": sum(l.quantity for l in order.lines)},
                         wrote=True)

    def record_payment(self, customer: str, amount_rupees: int, mode: str) -> ToolResult:
        busy = self._busy(customer, "payment")
        if busy:
            return busy
        customer_id = self._customer_id(customer)
        if customer_id is None:
            return self._say("ask_customer", {"near": self._near_customer(customer)}, wrote=False)
        try:  # exact paise from whatever number the AI sent (27 Nov review: 1500.55 crashed the turn)
            amount_paise = int((Decimal(str(amount_rupees)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        except (InvalidOperation, ValueError, TypeError):
            amount_paise = 0
        if amount_paise <= 0:
            return self._say("problems", {"customer": customer, "problems": ["Amount not clear"]}, wrote=False)
        mode = normalise_payment(mode or "") or "cash"
        name = self.store.customer_name(customer_id)
        self.pending = Pending(staged_turn=self.turn, kind="payment", customer=name,
                               args={"customer_id": customer_id, "amount_paise": amount_paise, "mode": mode},
                               view={"amount_paise": amount_paise, "mode": mode})
        return self._say("payment_staged", {"customer": name, "amount_paise": amount_paise, "mode": mode},
                         wrote=True)

    def mark_shipped(self, customer: str, transport: str | None = None) -> ToolResult:
        busy = self._busy(customer, "ship")
        if busy:
            return busy
        wanted = normalise(customer)
        found = [o for o in self.store.orders_in_states(["billed"]) if normalise(o.customer_name) == wanted]
        if not found:
            unbilled = any(normalise(o.customer_name) == wanted for o in self.store.open_orders())
            if unbilled:  # 27 Nov review: shipping an unbilled order made it impossible to invoice
                return self._say("problems", {"customer": customer,
                                              "problems": ["Make the GST bill before marking it shipped"]},
                                 wrote=False)
            return self._say("no_open_order", {"customer": customer}, wrote=False)
        order = found[-1]
        self.pending = Pending(staged_turn=self.turn, kind="ship", customer=order.customer_name,
                               args={"order_id": order.id, "transport": transport}, view={"transport": transport})
        return self._say("shipped_staged", {"customer": order.customer_name, "transport": transport}, wrote=True)

    # ---- ask the shop --------------------------------------------------------------------------------------
    def ask_shop(self, question: str, customer: str | None = None, item: str | None = None) -> ToolResult:
        if question == "to_ship":
            answer = ask.to_ship(self.store, self.catalog)
        elif question == "customer" and customer:
            customer_id = self._customer_id(customer)
            if customer_id is None:
                return self._say("ask_customer", {"near": self._near_customer(customer)}, wrote=False)
            answer = ask.customer_summary(self.store, self.catalog, customer_id)
        elif question == "item_count" and item:
            found = self.catalog.get(item) or self.catalog.match(item)
            if found is None:
                return self._say("cannot_answer", {}, wrote=False)
            answer = ask.item_count(self.store, self.catalog, found.code, now=self.now())
        elif question == "stock" and item:
            found = self.catalog.get(item) or self.catalog.match(item)
            if found is None:
                return self._say("cannot_answer", {}, wrote=False)
            row = next(r for r in stock.view(self.store, self.catalog) if r["code"] == found.code)
            if row["available"] is None:
                return self._say("stock_untracked", {"item": found.name}, wrote=False)
            return self._say("stock", {"item": found.name, "available": row["available"],
                                         "on_open_orders": row["on_open_orders"]}, wrote=False)
        else:
            return self._say("cannot_answer", {}, wrote=False)
        return self._say(answer.kind, answer.facts, wrote=False)

    # ---- approval ------------------------------------------------------------------------------------------
    def confirm_pending(self) -> ToolResult:
        p = self.pending
        if p is None:
            return self._say("nothing_pending", {}, wrote=False)
        # The yes must be said AFTER this was read back, and one yes approves one thing (27 Nov review: one "sari"
        # in the same reply confirmed an order and then an invoice the owner never heard).
        if words.classify(self.last_user_text) != "yes" or self.turn <= p.staged_turn \
                or self.yes_used_turn == self.turn:
            return self._say("need_yes", {"customer": p.customer}, wrote=False)
        self.yes_used_turn = self.turn
        self.pending = None  # cleared first, so the slip returned with the result shows nothing waiting
        self.since_saved = []
        self.note_keys = []
        try:
            return self._apply(p)
        except ShopError as e:
            return self._say("problems", {"customer": p.customer, "problems": [str(e)]}, wrote=False)

    def _apply(self, p: Pending) -> ToolResult:
        if p.kind == "order":
            order = self.pieces.confirm(p.piece_id)
            return self._say("saved", {"customer": order.customer_name, "total_paise": _total(order),
                                       "order_id": order.id}, wrote=True)
        if p.kind == "bill":
            inv = self.shop.issue_bill(p.args["order_id"])
            return self._say("bill_saved", {"number": inv.number, "invoice_no": inv.invoice_no,
                                            "total_paise": inv.grand_total_paise}, wrote=True)
        if p.kind == "payment":
            new_balance = self.shop.record_payment(p.args["customer_id"], p.args["amount_paise"], p.args["mode"])
            return self._say("payment_saved", {"customer": p.customer, "balance_paise": new_balance}, wrote=True)
        self.shop.mark_shipped(p.args["order_id"], p.args["transport"])
        return self._say("shipped_saved", {"customer": p.customer}, wrote=True)

    def discard_pending(self) -> ToolResult:
        p = self.pending
        if p is None:
            return self._say("nothing_pending", {}, wrote=False)
        if p.kind == "order" and p.piece_id:
            self.pieces.discard(p.piece_id)
        self.pending = None
        self.since_saved = []
        self.note_keys = []
        return self._say("discarded", {}, wrote=True)

    def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        """Run a tool by name with LLM-supplied arguments; unknown names or bad arguments never crash a turn."""
        if name not in TOOL_NAMES:
            return self._quiet({"error": f"Unknown tool {name}"})
        # sarvam-105b can send the same tool call twice in one reply (27 Nov Docker voice check: every quantity
        # doubled). An identical call within the same turn of speech returns the first result instead of re-applying.
        with self.lock:
            key = (self.turn, name, json.dumps(args, sort_keys=True, default=str))
            if self._last_call and self._last_call[0] == key:
                return replace(self._last_call[1], repeat=True)
            try:
                result = getattr(self, name)(**args)
            except (TypeError, ValueError, ShopError, PieceStateError) as e:
                return self._quiet({"error": f"{name} failed: {e}"})
            self._last_call = (key, result)
            return result
