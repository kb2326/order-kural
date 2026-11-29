"""29 Nov: the shop's real catalogue (sets, MOQ, stock), 'N sets' said by voice, stock that follows the bills, and
a forwarded voice note that is never added twice."""
from app.agent.session import AgentSession
from app.domain.catalog import Catalog
from app.domain.changes import AddLine, ChangeLine
from app.domain.order import Order, apply_changes
from app.flow import stock
from app.flow.pieces import PieceService
from app.flow.shop import ShopService
from app.store.db import Store

CAT = Catalog.load("data/items.json")
CROP = {"name_as_spoken": "stripes crop", "item_code": "SCT", "sets": 2}


def empty() -> Order:
    return Order(id=None, customer_name="Kerala Fancy", city="Palakkad", state="open", transport=None, payment=None,
                 lines=[])


def agent() -> AgentSession:
    store = Store(":memory:")
    return AgentSession(PieceService(store, CAT), ShopService(store, CAT))


def say_and_do(a: AgentSession, words: str, tool: str, **args):
    a.heard(words, "en-IN")
    return a.call(tool, args)


# ---- 1. the real catalogue -----------------------------------------------------------------------------------
def test_catalogue_has_the_real_crop_top_with_its_set_and_stock():
    item = CAT.get("SCT")
    assert item.name == "Stripes collar crop T-shirt" and item.rate_paise == 9500
    assert dict(item.set_ratio) == {"M": 6, "L": 6, "XL": 6} and item.stock_pcs == 800
    assert (item.min_kind, item.min_qty) == ("total", 18)
    assert CAT.get("PNS").name == "Kids pant set" and CAT.get("PNS").stock_pcs == 2500
    assert CAT.match("stripes crop") == item and CAT.plausible(item, "stripes crop")


# ---- 2. "2 sets" becomes sizes, by code -------------------------------------------------------------------------
def test_two_sets_become_sizes_from_the_catalogue_ratio():
    r = apply_changes(empty(), [AddLine(op="add_line", **CROP)], CAT)
    [line] = r.order.lines
    assert line.sizes == {"M": 12, "L": 12, "XL": 12} and line.quantity == 36 and not r.problems


def test_sets_for_an_item_without_a_set_ratio_is_a_problem_not_a_guess():
    r = apply_changes(empty(), [AddLine(op="add_line", name_as_spoken="print palazzo", item_code="PRP", sets=2)],
                      CAT)
    assert not r.order.lines and r.problems == ["No set size known for Print palazzo: say the sizes"]


def test_change_to_three_sets():
    first = apply_changes(empty(), [AddLine(op="add_line", **CROP)], CAT).order
    r = apply_changes(first, [ChangeLine(op="change_line", item_code="SCT", sets=3)], CAT)
    assert r.order.lines[0].sizes == {"M": 18, "L": 18, "XL": 18} and r.order.lines[0].quantity == 54


# ---- 3. stock follows the bills ---------------------------------------------------------------------------------
def test_stock_goes_down_on_the_bill_and_back_on_undo():
    a = agent()
    say_and_do(a, "Kerala Fancy stripes crop 2 sets", "add_to_order", customer="Kerala Fancy", city="Palakkad",
               items=[CROP])
    say_and_do(a, "sari", "confirm_pending")
    view = {r["code"]: r for r in stock.view(a.store, CAT)}
    assert view["SCT"]["on_open_orders"] == 36 and view["SCT"]["available"] == 800
    say_and_do(a, "Kerala Fancy bill podu", "bill_order", customer="Kerala Fancy")
    say_and_do(a, "sari", "confirm_pending")
    assert {r["code"]: r for r in stock.view(a.store, CAT)}["SCT"]["available"] == 764
    a.shop.undo_last(a.store.find_customers("Kerala Fancy")[0]["id"])
    assert {r["code"]: r for r in stock.view(a.store, CAT)}["SCT"]["available"] == 800


def test_ordering_more_than_the_stock_warns_before_sari():
    a = agent()
    r = say_and_do(a, "Kerala Fancy stripes crop 50 sets", "add_to_order", customer="Kerala Fancy",
                   items=[dict(CROP, sets=50)])
    assert "Only 800 Stripes collar crop T-shirt in stock" in a.pending.view["problems"]
    assert "800" in r.say


def test_stock_question_by_voice():
    a = agent()
    r = say_and_do(a, "stripes crop evlo stock irukku", "ask_shop", question="stock", item="stripes crop")
    assert r.say == "Stripes collar crop T-shirt: 800 pieces in stock, 0 on open orders."


# ---- 4. the same forwarded note is never added twice ----------------------------------------------------------
NOTE = "Forwarded voice note from a buyer: Kerala Fancy, kids palazzo set S M L das das"


def forward(a: AgentSession, keys=("audio:abc",)):
    seen = a.note_seen(list(keys))
    if seen:
        return seen
    a.note_arrived(list(keys))
    a.heard(NOTE, "en-IN")
    return a.call("add_to_order", {"customer": "Kerala Fancy", "items": [
        {"name_as_spoken": "kids palazzo set", "item_code": "KPS", "sizes": {"S": 10, "M": 10, "L": 10}}]})


def test_forwarding_the_same_note_again_is_refused_after_it_was_saved():
    a = agent()
    forward(a)
    say_and_do(a, "sari", "confirm_pending")
    again = forward(a)
    assert again.say == "This voice note was already added to Kerala Fancy's order. Not added again."
    assert not again.wrote and a.pending is None
    assert a.store.open_orders()[0].lines[0].quantity == 30


def test_same_note_while_still_waiting_for_sari():
    a = agent()
    forward(a)
    assert forward(a, keys=("text:xyz", "audio:abc")).say == "This voice note is already waiting for your sari."


def test_a_cancelled_note_can_be_forwarded_again():
    a = agent()
    forward(a)
    say_and_do(a, "cancel", "discard_pending")
    assert forward(a).wrote


def test_note_whose_customer_comes_in_the_next_sentence_is_still_remembered():
    a = agent()
    a.note_arrived(["audio:n1"])
    a.heard("Forwarded voice note from a buyer: girls pant 50", "en-IN")  # no customer: the AI asks
    say_and_do(a, "Sri Murugan Tex, Erode", "add_to_order", customer="Sri Murugan Tex", city="Erode",
               items=[{"name_as_spoken": "girls pant", "item_code": "GPT", "quantity_total": 50}])
    say_and_do(a, "sari", "confirm_pending")
    assert "Sri Murugan Tex" in a.note_seen(["audio:n1"]).say
