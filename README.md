# Order Kural

**The shop's order book that listens.** A voice agent for small garment wholesalers in Tirupur, Tamil Nadu. The owner
**talks** (Tamil, Hindi, Malayalam, Kannada, mixed with English), or forwards a buyer's voice note. Order Kural builds
the order from the pieces, reads it back in his language, saves it only when he says **"sari"**, then makes the **GST
tax invoice**, the packing list and the **khata** entry, and answers questions like *"what's still to ship?"*.

Built for the Scaler × Wispr "India Runs on Voice" hackathon (track: livelihoods and small business).

**Demo video (2:47):** https://youtu.be/WvNZ_tAcksE

**Write-up:** [An Order Is Never One Message](https://medium.com/@karthickbalaje01/an-order-is-never-one-message-4af7903b926f) (Medium): the problem, the architecture, the guards, the eval and what was missing.

> **Status:** a hackathon prototype, built in three days for Round 2 (27-29 Nov 2026). It runs end to end with one
> command and no API key, but it has not been used in a real shop yet. See
> [what is real](#sample-vs-live-what-is-real) and [the limits of the eval](docs/round2/05-evalset.md#limits).

<p align="center"><img src="docs/media/cover.png" alt="One order arrives as four messages over four days; Order Kural turns them into one order, a GST invoice, a khata entry and a stock update" width="820"></p>

<p align="center"><img src="docs/round2/screens/r2-sample-talk.png" alt="A Tamil order spoken in pieces becomes one order, read back in Tamil" width="330">
&nbsp;<img src="docs/round2/screens/r2-invoice.png" alt="The GST tax invoice in the shop's own layout" width="430"></p>

---

## The problem

- **An order arrives in pieces:** calls, forwarded WhatsApp voice notes and shop visits, in four languages, over
  hours or days. One real interstate order was **20 lines, 6,443 pieces, ₹4.6 lakh**.
- **It gets written three or four times:** a customer notebook, an order notebook, a hand-written GST invoice, and a
  credit app. The auditor gets the invoices on paper once a month.
- **Nothing remembers.** The owner stitches the pieces together from memory and works out rates, GST and balances
  by hand.

## What it does

1. **Talk, forward, or type.** Tap **Talk** and speak hands-free, interrupting at any time. Or upload a buyer's voice
   note. Or type.
2. **The agent builds one order from many pieces.** It finds the customer, adds and changes lines, and asks one
   short question when unsure (*"Which customer is this for?"*).
3. **Code does the maths and the checks:** list rates, minimum quantities, unknown items, sizes nobody said, and
   items whose code doesn't match the words.
4. **It reads back in the owner's language.** Nothing is saved until he says **"sari"** (or taps it).
5. **"Bill it"** makes a real **GST tax invoice** in the shop's own paper layout:
   - IGST for another state, CGST + SGST inside Tamil Nadu;
   - HSN codes, round-off, the amount in words;
   - B2C invoices for buyers without a GSTIN;
   - plus a **packing list** for staff.
6. **The khata:** each invoice is added to what the buyer owes, *"paid 5,000 by UPI"* is subtracted, and mistakes
   are undone by a reversal entry, never deleted.
7. **Ask the shop:** *"what's still to ship?"*, a customer's order and balance, how many of an item were ordered
   this week, or how much of an item is in stock. Answers are worked out by code and spoken back.
8. **For the auditor:** one tap downloads the month's invoices as a spreadsheet (CSV).
9. **The shop's own catalogue:** items sold in sets (*"stripes crop rendu set"* = M12 L12 XL12, from the 6-6-6 set
   ratio), minimum order quantities and opening stock. Code expands the sets, never the AI.
10. **Stock that keeps itself:** worked out from the bills (opening stock minus what was invoiced), so undoing a bill
    puts the pieces back. Ordering more than is on the shelf is flagged before "sari".
11. **The same note never counts twice:** forwarding a buyer's voice note again is answered *"already added to
    Kerala Fancy's order"* (same audio, or the same words), with no AI call.

## From two notebooks to one database

The base everything else stands on: the shop's paper records become one searchable record, filled in by voice.

| On paper today | In Order Kural | Table |
|---|---|---|
| Notebook 1: customers and places | **Customer book**: name, town, state, GSTIN, order count, balance | `customers` |
| Notebook 2: order details | **Order book**: every order and line, its status, its invoice number, and **the exact words each line came from** | `orders`, `order_lines`, `voice_pieces` |
| Hand-written GST invoice | Numbered **tax invoice** (FY series), frozen when issued | `bills` |
| Khatabook app | **Khata**: invoices add to what the buyer owes, payments subtract, undo by reversal | `ledger_entries` |
| (nothing) | Every change, and every AI call's time and cost | `order_events`, `traces` |
| (no stock book) | **Stock**: opening stock from the catalogue minus pieces on billed orders | computed, not stored |

Each customer gets one page, laid out like the shop's ruled account book. The red margin shows **when and how each
piece of the order arrived** (after a call, a forwarded note, a correction), next to the words and what they changed.
A **Today** screen lists what to bill, what to send and who owes what.

<p align="center"><img src="docs/round2/screens/r2-customer.png" alt="A customer page: the order built from three pieces over three days, with the words and what each changed" width="330">
&nbsp;<img src="docs/round2/screens/r2-today.png" alt="Today: what to bill, what to send, who owes what" width="330"></p>

```mermaid
erDiagram
    customers ||--o{ orders : places
    orders ||--o{ order_lines : has
    voice_pieces ||--o{ order_lines : "words behind"
    orders ||--o| bills : "invoiced as"
    customers ||--o{ ledger_entries : "khata"
    bills ||--o| ledger_entries : "debit"
    voice_pieces ||--o{ order_events : "changed"
    customers { text name  text city }
    orders { text state  text transport  text payment  text gstin  text state_code }
    order_lines { text item_code  json sizes  int quantity  int rate_paise }
    voice_pieces { text transcript  text state }
    bills { int number  int total_paise  json invoice  int voided }
    ledger_entries { text kind  int amount_paise  int reverses }
```

## What works (as submitted, 29 Nov)

| Part | State |
|---|---|
| `docker compose up` with **no keys** shows the main screen, a "key not set" banner and the full **keyless sample** (12 steps, synthetic Bulbul voice) | ✅ Checked from a fresh clone, and by CI on every push |
| **Live voice agent** (Pipecat + Sarvam realtime STT, sarvam-105b with tools, Bulbul TTS), barge-in | ✅ Working with a key; checked end to end in Docker on 27 Nov (replies in about 0.3-1.2 s in that test) |
| Typed messages and **forwarded voice notes** (cut at pauses, Sarvam STT) | ✅ Working; tested on a real customer's Hindi note |
| Order engine, guardrails, "sari" confirm, merging pieces | ✅ Unit-tested |
| **GST tax invoice**, packing list, **khata** with undo, monthly GST CSV | ✅ Unit-tested; invoice checked in a browser |
| Read-back in Tamil, Hindi, Malayalam, Kannada and English | ✅ Malayalam and Kannada wording still to be checked by native speakers |
| **Eval:** 13 conversations through the real AI | ✅ **12/13 fully correct on the final run (11/13 on one earlier run), 0 wrong lines saved**, median about 0.33 s of AI time per typed turn; 12 of the 13 cases are synthetic ([report](docs/round2/05-evalset.md)) |
| Catalogue sets, stock from bills, duplicate-note refusal, Today / Customers / Stock screens | ✅ Unit-tested; checked in a browser at phone and laptop size. "Stripes crop rendu set" also checked with the real AI (29 Nov): it passes `sets: 2` and code makes M12 L12 XL12 |
| Tests | ✅ 396 passing |
| Live link | Not deployed; run it locally with one command (below) |

## Run it in one command

```bash
git clone https://github.com/kb2326/order-kural.git
cd order-kural
docker compose up --build
```

Open **http://localhost:8000**.

- **No key needed to look around:** press **Try the sample** to follow one order arriving over four days: a Tamil
  line after a phone call ("2 sets"), a buyer's forwarded Hindi note joining the same order, the same note forwarded
  again and refused, a correction ("not 24, thirty"), the GST invoice, stock going 800 → 764, a UPI part payment and
  a stock question. It uses saved AI answers and a synthetic voice, all through the real agent and rules, with an
  English line under every Tamil sentence.
- **Live voice:** copy `.env.example` to `.env`, set `SARVAM_API_KEY` (from [sarvam.ai](https://www.sarvam.ai/)),
  and run `docker compose up --build` again. Then tap **Talk** (use headphones, or the agent may hear itself).
- The shop details on the invoice (`data/shop.json`) are **made up** for the demo.
- **What you see first:** the main screen with a "Sarvam API key not set" notice (Talk, Upload and Type are off) and
  **Try the sample**. Each **Next step** plays the owner's line and the reply with English underneath; afterwards
  open **Customers** (the order's page, piece by piece), **Stock**, and **Bills** (invoice, packing list, monthly CSV).
  The sample lives only in your browser tab and never touches the real shop's data.

### Sample vs live: what is real

The sample exists because the rules say the app must start with no keys. It is not a mock-up: only the AI's *hearing
and understanding* is pre-recorded; everything after that runs for real.

| Part of the flow | Sample (no key) | Live (your `SARVAM_API_KEY`) |
|---|---|---|
| What the owner says | A recorded line, synthetic voice (Sarvam Bulbul) | Your microphone, an uploaded voice note, or typing |
| Speech-to-text and the AI's choice of tool | **Saved results** of real AI runs (`app/sample/conversation.json`) | Real calls to Sarvam speech-to-text and sarvam-105b |
| Order engine, guards, "sari" check, sets, duplicate refusal, GST invoice, khata, stock, screens | **The real code, running now** | The real code, running now |
| The spoken reply | Pre-made Bulbul audio of the exact sentence the code builds (a test fails if they ever differ) | Live Bulbul voice |

Tests and the eval without Docker:

```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # Windows: .venv\Scripts\pip
.venv/bin/python -m pytest -q
SARVAM_API_KEY=... .venv/bin/python -m eval.run                          # about ₹1.50 per run
```

## How it works: a bounded voice agent

<p align="center"><img src="docs/media/architecture.png" alt="The flow: owner speaks, Sarvam speech-to-text, number words turned to digits in code, sarvam-105b picks a tool, tools stage the change, guards check it, code builds the spoken sentence, owner says sari and SQLite saves" width="820"></p>

**One rule: the AI proposes, the code decides, the owner confirms.**
- The AI only understands speech and picks a **tool**.
- Tested code does every lookup, check, sum and save.
- Every sentence about orders, money or the khata is **built by code from what the tool actually did**, so the voice
  can never claim something that didn't happen.

```mermaid
flowchart LR
    O(["Owner<br/>talks / forwards / types"]) --> E

    subgraph Agent["Order Kural agent (one container)"]
        E["Ears<br/>Sarvam STT<br/>(realtime or batch)"] --> N["Number words → digits<br/>(code)"]
        N --> B["Brain<br/>sarvam-105b<br/>picks a tool"]
        B --> T["Tools<br/>(tested code)"]
        T --> G{"Guards<br/>(code)"}
        G --> M["Mouth<br/>code-built sentence<br/>→ Bulbul voice"]
        G --> DB[("Shop memory<br/>SQLite")]
    end

    M --> O
    O -->|"sari"| T
```

| Layer | Where | What it does |
|---|---|---|
| **Live voice pipeline** | `app/voice/` | Pipecat streams mic audio over a WebSocket (`/api/voice`): Sarvam realtime STT → sarvam-105b with tools → Bulbul TTS. It knows when the owner stops talking, and he can interrupt it. |
| **Text brain** | `app/agent/text_loop.py` | The same agent for typed messages, uploaded voice notes and the eval. It calls Sarvam chat with tools, at most 4 rounds per turn. |
| **Tools** | `app/agent/session.py`, `tools.py` | 12 tools. **Read:** `find_customer`, `get_open_order`, `ask_shop`. **Write** (these only *stage* a change): `add_to_order`, `change_line`, `remove_line`, `set_detail`, `bill_order`, `record_payment`, `mark_shipped`. **Approve:** `confirm_pending`, `discard_pending`. |
| **Spoken sentences** | `app/agent/say.py` | Every read-back, in 5 languages, built from tool results. Money is exact. |
| **Domain** | `app/domain/` | Item list, order engine, rules (minimums, rate checks), the GST invoice (`bill.py`, `gst.py`), the khata. All money is in integer paise. |
| **Shop services** | `app/flow/` | Piece state machine, invoice, payment, shipping, undo, stock, the screens' views, and the 4 Ask questions. |
| **Store** | `app/store/db.py` | SQLite: customers, orders, lines, voice pieces, events, invoices, khata entries, and traces (time and cost of every AI call). |
| **Screen** | `app/static/` | One plain page, no build step: Talk / Upload / Type, the order slip with **Sari** and **Cancel**, and the Today, Customers, Stock and Bills tabs. |
| **Eval** | `eval/` | 13 conversations scored against correct answers ([results](docs/round2/05-evalset.md)). |

### The guards: code that checks the AI's work

Most guards were added because a real test caught the AI doing that.

| The AI might… | The code… | Found by |
|---|---|---|
| invent a customer ("Sir") from a greeting | asks *"Which customer is this for?"* | Real Hindi note, 27 Nov |
| code "women's pant" as Girls pant | refuses item codes whose name doesn't fit the words (incl. women's / teen / ladies) | Real Hindi note |
| add a size nobody said ("1-10 yrs" on "shorts set 20") | refuses sizes whose numbers weren't said; keeps the other lines | Eval |
| say "added" without calling a tool | says *"That was not added. Please say it again."* | Live voice spike |
| confirm on its own | saves only if the owner's last words were a yes word, or he tapped Sari | Design |
| send the same tool call twice | ignores a repeat within one turn | Sarvam docs |
| mishear "S aaru" (S six) as "SR", or drop "irupathu naalu" (24) | turns number words and "SR" into digits before the AI sees them | Live voice, eval |

### One order, end to end

```mermaid
sequenceDiagram
    actor Owner
    participant Agent as Order Kural agent
    participant Code as Tools + guards (code)
    participant DB as Shop memory

    Owner->>Agent: "Kerala Fancy, Palakkad-ku 24 print palazzo"
    Agent->>Code: add_to_order(Kerala Fancy, PRP x 24, city Palakkad)
    Code-->>Owner: "Kerala Fancy: Print palazzo 24. Total ₹1,632. Say sari to save."
    Owner->>Agent: "appuram crop top S aaru M aaru L aaru"
    Agent->>Code: add_to_order(... CRT S6 M6 L6)  merged into the same waiting order
    Owner->>Agent: "சரி"
    Agent->>Code: confirm_pending (checks the yes word)
    Code->>DB: save, in one transaction
    Owner->>Agent: "bill podunga"
    Code-->>Owner: "GST invoice ₹3,131 including GST. Say sari."
    Owner->>Agent: "சரி"
    Code->>DB: invoice KG/26-27/0001 (IGST 5%), khata += ₹3,131
    Owner->>Agent: "aayiram UPI-la kuduthaanga"
    Code->>DB: khata −= ₹1,000 (after sari)
```

### Order life cycle

```mermaid
stateDiagram-v2
    direction LR
    [*] --> waiting: tool stages a change
    waiting --> waiting: more pieces merge in
    waiting --> open: "sari"
    waiting --> [*]: "cancel"
    open --> billed: "bill it" + "sari" (GST invoice, khata debit)
    billed --> open: Undo (reversal entry)
    billed --> shipped: "sent by KPN" + "sari"
    shipped --> [*]
```

<p align="center"><img src="docs/media/eval.png" alt="Eval runs: orders fully correct out of 13 went 8, 11, 12, 11, 10, 11, 12, 11, 12; wrong lines saved went 2, 0, 0, 1, 0, 0, 0, 0, 0" width="820"></p>

## Why AI, and why code

| Job | Who | Why |
|---|---|---|
| Hear mixed Tamil / Hindi / Malayalam / Kannada and English | AI (Sarvam STT) | Code can't transcribe speech |
| Work out which customer, which item, what changed | AI (sarvam-105b, tool calls) | Speech is messy: "make crop tops twelve", "same shop as before" |
| Rates, minimums, GST, invoices, balances, every spoken number | **Code** | Must be exact and the same every time |
| Final say | **The owner** ("sari") | A wrong invoice costs money and trust |

## What it depends on

| Service | Used for | If it gets costly or stops |
|---|---|---|
| Sarvam Saaras (speech-to-text) | Live and uploaded voice | Swap the provider in `app/providers/`; typing still works |
| Sarvam sarvam-105b (LLM) | Picking tools | Any tool-calling LLM fits the same tool definitions |
| Sarvam Bulbul (text-to-speech) | Spoken read-back | The screen shows every reply as text |
| Pipecat (open source, BSD) | Real-time voice pipeline | Runs in our container; no paid service |

Cost is estimated from the measured tokens and audio of every call at list prices: about **₹0.03-0.08 per typed
turn** and about **₹1.50 for the whole 13-case eval**. Every AI call is traced with its time and estimated cost.

## Project docs

| Doc | What it covers |
|---|---|
| [Discovery](docs/round2/01-discovery.md) | The user, the real workflow, real voice notes and bills |
| [Market scan](docs/round2/02-market-scan.md) | Tally, Vyapar, Khatabook, ChatGPT and the gap |
| [PRD](docs/round2/03-prd.md), [RFC](docs/round2/04-rfc.md), [ADRs](docs/round2/adr/) | Requirements, first design, key decisions |
| [Design: the order book that listens](docs/superpowers/specs/2026-11-27-order-book-that-listens-design.md) | The approved agent design, including the GST-invoice change |
| [Eval](docs/round2/05-evalset.md) | What we measure, every run, and the limits |

## Where it was heading (Round 3 design, not built)

The next step was one voice-first app for the whole shop: Tamil first, one push-to-talk button, every
screen also usable by tapping. These are design mock-ups with sample figures, not part of this code.

<p align="center"><img src="docs/media/vision.png" alt="Round 3 design mock-ups: Today, Listening, Draft order, GST bill and Khata screens" width="820"></p>

## Built by voice

Planned and written by dictating with [Wispr Flow](https://wisprflow.ai/). See
[built-by-voice.md](docs/round2/built-by-voice.md).

## License

MIT. See [LICENSE](LICENSE).
