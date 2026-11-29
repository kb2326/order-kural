import json
from pathlib import Path

import pytest

STEPS = 12


@pytest.fixture(autouse=True)
def sample_session(client, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)  # the sample must work with no key at all
    client.headers["X-Sample-Session"] = "test-session-a"


def run_sample(client, upto=STEPS):
    client.post("/api/sample/reset")
    return [client.post("/api/sample/next").json() for _ in range(upto)]


def test_sample_runs_all_steps_without_key(client):
    steps = run_sample(client)
    assert [s["index"] for s in steps] == list(range(1, STEPS + 1)) and steps[0]["total"] == STEPS
    assert all(s["spoken"] for s in steps)
    assert steps[0]["label"] == "Sample: saved AI results · synthetic voice"
    assert "₹5,052" in steps[0]["spoken"][0] and steps[0]["slip"]["pending"]["customer"] == "Kerala Fancy"
    assert "M 12, L 12, XL 12" in steps[0]["spoken"][0]  # "2 sets" became sizes from the catalogue's 6-6-6
    assert "₹8,652" in steps[2]["spoken"][0]  # the forwarded note merged into the same open order


def test_sample_refuses_the_same_note_twice(client):
    steps = run_sample(client)
    assert steps[4]["spoken"] == ["இந்த வாய்ஸ் நோட் ஏற்கனவே Kerala Fancy ஆர்டர்ல சேர்த்தாச்சு. மறுபடி சேர்க்கல."]
    assert steps[4]["slip"]["pending"] is None
    assert "Print palazzo 30" in steps[5]["spoken"][0] and "₹9,060" in steps[5]["spoken"][0]


def test_sample_ends_with_bill_stock_and_balance(client):
    steps = run_sample(client)
    assert steps[8]["bill_number"] == 1
    assert "₹4,513" in steps[10]["spoken"][0]  # 9,060 + 5% IGST = 9,513 invoiced - 5,000 paid
    assert "764" in steps[11]["spoken"][0]  # 800 in stock - 36 billed
    bill = client.get("/api/bills/1").json()
    assert bill["customer"] == "Kerala Fancy" and bill["total"] == "₹9,513.00" and bill["interstate"]
    assert [c["name"] for c in client.get("/api/customers").json()] == ["Kerala Fancy"]


def test_sample_bill_page_uses_sample_session(client):
    run_sample(client)
    r = client.get("/bill/1?sample=test-session-a")
    assert r.status_code == 200 and "Kerala Fancy" in r.text


def test_sample_finished_409(client):
    run_sample(client)
    r = client.post("/api/sample/next")
    assert r.status_code == 409 and r.json() == {"detail": "Sample finished"}


def test_get_missing_order_404(client):
    assert client.get("/api/orders/999").status_code == 404


def test_two_sample_sessions_are_independent(client):
    run_sample(client, upto=3)
    r = client.post("/api/sample/next", headers={"X-Sample-Session": "test-session-b"})
    assert r.status_code == 200 and r.json()["index"] == 1


def test_sample_reset_does_not_touch_live_orders(client):
    from app.domain.order import Order
    live = client.app.state.pieces.store
    live.save_order(Order(id=None, customer_name="Real Shop", city="Erode", state="open",
                          transport=None, payment=None, lines=[]))
    run_sample(client)
    client.post("/api/sample/reset")
    del client.headers["X-Sample-Session"]
    names = [o["customer_name"] for o in client.get("/api/orders").json()]
    assert names == ["Real Shop"]


def test_sample_bot_audio_text_matches_say(client):
    """The pre-made bot audio must say exactly what the code says now, or the demo would contradict the screen."""
    texts_file = Path("app/sample/audio/say_texts.json")
    if not texts_file.exists():
        pytest.skip("sample audio not generated yet (scripts/make_sample_audio.py needs a key)")
    saved = json.loads(texts_file.read_text(encoding="utf-8"))
    steps = run_sample(client)
    assert [" ".join(s["spoken"]) for s in steps] == saved["bot"]


def test_books_keep_every_word_each_line_came_from(client):
    """The order book must show the words behind each line: all pieces merged into it, and the forwarded note."""
    run_sample(client)
    books = client.get("/api/books").json()
    kerala = next(o for o in books["orders"] if o["customer"] == "Kerala Fancy")
    said = {l["item"]: l["said"] for l in kerala["lines"]}
    assert "Stripes crop" in said["Stripes collar crop T-shirt"]
    assert "Forwarded voice note from a buyer" in said["Kids palazzo set"]
    assert "முப்பது" in said["Print palazzo"]  # the line keeps the words of its latest change


def test_customer_page_shows_the_order_arriving_in_pieces(client):
    run_sample(client)
    cid = client.get("/api/customers").json()[0]["id"]
    [order] = client.get(f"/api/customers/{cid}").json()["past"]
    assert [t["kind"] for t in order["timeline"]] == ["Said by owner", "Forwarded voice note", "Said by owner"]
    assert order["timeline"][2]["changes"] == ["Print palazzo: 24 → 30"]


def test_sample_routes_never_touch_the_live_shop(client):
    """29 Nov (Chrome check): a sample step sent without a sample session wrote into the live database, and a reset
    without one would have wiped it. Both are refused now."""
    from app.domain.order import Order
    live = client.app.state.pieces.store
    live.save_order(Order(id=None, customer_name="Real Shop", city="Erode", state="open", transport=None,
                          payment=None, lines=[]))
    del client.headers["X-Sample-Session"]
    assert client.post("/api/sample/reset").status_code == 400
    assert client.post("/api/sample/next").status_code == 400
    assert [o.customer_name for o in live.open_orders()] == ["Real Shop"]
