// Order Kural front end: plain JS, no build step. All text goes in via textContent (never innerHTML).
// Two modes share one screen: "live" (the real shop, talk / upload / type) and "sample" (this tab's own sample shop,
// replaying saved AI results with a synthetic voice, so the whole flow works with no API key).

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function newId() { return (crypto.randomUUID && crypto.randomUUID()) || String(Date.now()) + Math.random(); }
function remembered(key) {
  try { const v = sessionStorage.getItem(key) || newId(); sessionStorage.setItem(key, v); return v; }
  catch (_) { return newId(); }
}

const AGENT_SESSION = remembered("kural-agent-session");
let SAMPLE_SESSION = newId();
const state = { mode: "live", keyReady: false, voice: null, botBubble: null, customer: null };
const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 2 });
const money = (paise) => rupees.format(paise / 100).replace(/\.00$/, "");
const FLAG_TEXT = { below_min: "below minimum", sizes_missing: "sizes missing", rate_off_list: "rate differs from list" };

async function api(path, { method = "GET", json, form } = {}) {
  const headers = { "X-Agent-Session": AGENT_SESSION };
  if (state.mode === "sample") headers["X-Sample-Session"] = SAMPLE_SESSION;
  let body;
  if (json !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(json); }
  if (form) body = form;
  const res = await fetch(path, { method, headers, body });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.detail || res.statusText), { status: res.status });
  return data;
}

// ---- conversation ---------------------------------------------------------------------------------------------
function bubble(who, text, meta, english) {
  $("chat-empty")?.remove();
  const b = el("div", { class: `bubble ${who}` }, el("p", { class: "voice" }, text),
    english && english !== text ? el("p", { class: "english" }, english) : null,
    meta ? el("p", { class: "meta" }, meta) : null);
  $("chat").append(b);
  showLatest();
  return b;
}

// Keep the newest thing in view above the bottom bar: the slip waiting for sari if there is one, else the last
// bubble. Instant scroll: several smooth scrolls in a row cancel each other (29 Nov review).
function showLatest() {
  const dock = document.querySelector(".dock");
  if (dock) {
    document.querySelector("main").style.paddingBottom = `${dock.offsetHeight + 24}px`;
    document.documentElement.style.setProperty("--dock", `${dock.offsetHeight + 12}px`);  // scroll stops above the bar
  }
  const slip = $("slip").firstElementChild;
  const last = slip || [...document.querySelectorAll(".bubble")].pop();
  if (last) last.scrollIntoView({ block: "end" });
}
const owner = (text, meta, en) => { state.botBubble = null; return bubble("owner", text, meta, en); };
const bot = (text, meta, en) => { state.botBubble = null; return bubble("bot", text, meta, en); };
function botPartial(text) {
  if (!state.botBubble) state.botBubble = bubble("bot", "");
  state.botBubble.querySelector(".voice").textContent += text;
}
function addMeta(node, text) {
  if (!node) return;
  const m = node.querySelector(".meta") || node.appendChild(el("p", { class: "meta" }));
  m.textContent = m.textContent ? `${m.textContent} · ${text}` : text;
}

// ---- the slip: what is waiting for "sari" ----------------------------------------------------------------------
function renderSlip(ui) {
  const box = $("slip");
  const p = ui && ui.pending;
  if (!p) { box.replaceChildren(); return; }
  const parts = [];
  if (p.kind === "order") {
    const rows = (p.lines || []).map((l) => el("tr", {},
      el("td", {}, l.item, el("span", { class: "sizes" }, l.qty),
        ...(l.flags || []).map((f) => el("span", { class: "badge" }, FLAG_TEXT[f] || f))),
      el("td", { class: "num" }, money(l.rate_paise)),
      el("td", { class: "num" }, money(l.amount_paise))));
    parts.push(el("table", {},
      el("thead", {}, el("tr", {}, el("th", {}, "Item"), el("th", { class: "num" }, "Rate"), el("th", { class: "num" }, "Amount"))),
      el("tbody", {}, ...rows)));
    parts.push(el("div", { class: "totals" }, el("span", { class: "grand" }, "Order total"),
      el("span", { class: "grand" }, money(p.total_paise))));
    const details = [p.transport && `Transport: ${p.transport}`, p.payment && `Payment: ${p.payment}`].filter(Boolean);
    if (details.length) parts.push(el("p", { class: "needed" }, details.join(" · ")));
    if (p.problems && p.problems.length) parts.push(el("ul", { class: "problems" }, ...p.problems.map((x) => el("li", {}, x))));
    parts.push(el("p", { class: "foot" }, "GST is added on the tax invoice when you say “bill it”."));
  } else if (p.kind === "bill") {
    parts.push(el("p", { class: "big" }, `GST tax invoice: ${money(p.total_paise)}`),
      el("p", { class: "needed" }, `Taxable ${money(p.taxable_paise)} + ${p.interstate ? "IGST" : "CGST + SGST"} ${money(p.tax_paise)} · ${p.b2b ? "B2B (GSTIN)" : "B2C (no GSTIN)"}`));
  } else if (p.kind === "payment") {
    parts.push(el("p", { class: "big" }, `Payment received: ${money(p.amount_paise)} by ${String(p.mode).toUpperCase()}`));
  } else if (p.kind === "ship") {
    parts.push(el("p", { class: "big" }, `Mark as shipped${p.transport ? ` by ${p.transport}` : ""}`));
  }
  const title = { order: p.is_new_order ? "New order" : "Adding to the order", bill: "Bill", payment: "Khata", ship: "Shipping" }[p.kind];
  const slip = el("article", { class: "slip fresh", "aria-label": "Waiting for sari" },
    el("div", { class: "slip-head" }, el("h3", {}, p.customer), el("span", { class: "tag" }, title)),
    ...parts);
  if (state.mode === "live") {
    const yes = el("button", { class: "yes" }, "Sari ✔");
    const no = el("button", { class: "no" }, "Cancel ✖");
    yes.addEventListener("click", () => tap("confirm"));
    no.addEventListener("click", () => tap("discard"));
    slip.append(el("p", { class: "hint" }, "Say sari, or tap:"), el("div", { class: "actions" }, yes, no));
  } else {
    slip.append(el("p", { class: "hint" }, "Waiting for “சரி” (next step)"));
  }
  box.replaceChildren(slip);
  showLatest();
}

async function tap(action) {
  owner(action === "confirm" ? "Sari ✔" : "Cancel ✖", "tapped");
  if (state.voice && state.voice.open) { state.voice.send({ type: "tap", action }); return; }
  try {
    const r = await api(`/api/agent/${action}`, { method: "POST" });
    r.spoken.forEach((s) => bot(s));
    renderSlip(r.ui);
    refreshPanels();
  } catch (e) { bot(`Could not ${action}: ${e.message}`); }
}

// ---- panels: Today, Customers (one notebook page each), Stock, Bills -----------------------------------------
function billLink(n) {
  const q = state.mode === "sample" ? `?sample=${encodeURIComponent(SAMPLE_SESSION)}` : "";
  return `/bill/${n}${q}`;
}

function showTab(name) {
  for (const t of document.querySelectorAll('[role="tab"]')) {
    const on = t.dataset.panel === name;
    t.setAttribute("aria-selected", String(on));
    $(`panel-${t.dataset.panel}`).hidden = !on;
  }
}

function openCustomer(id) {
  state.customer = id;
  showTab("customers");
  refreshPanels();
  $("panel-customers").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function refreshPanels() {
  try {
    const [today, customers, stock, bills] = await Promise.all([api("/api/today"), api("/api/customers"),
      api("/api/stock"), api("/api/bills")]);
    renderToday(today);
    renderStock(stock);
    renderBills(bills);
    const page = state.customer && customers.some((c) => c.id === state.customer)
      ? await api(`/api/customers/${state.customer}`) : null;
    if (page) renderCustomer(page); else { state.customer = null; renderCustomers(customers); }
  } catch (e) { /* panels are a convenience; the conversation still works */ }
}

function tapRow(id, ...children) {
  const row = el("button", { class: "row tap", type: "button" }, ...children);
  if (id) row.addEventListener("click", () => openCustomer(id)); else row.disabled = true;
  return row;
}

function group(title, note, rows, empty) {
  return el("section", { class: "group" },
    el("div", { class: "group-head" }, el("h3", {}, title), note ? el("span", { class: "group-note" }, note) : null),
    ...(rows.length ? rows : [el("p", { class: "muted" }, empty)]));
}

// Today: what needs the owner now, each row opens that customer's page.
function renderToday(t) {
  $("panel-today").replaceChildren(
    group("Bill these orders", null, t.to_bill.map((o) => tapRow(o.id,
      el("span", { class: "name" }, o.customer), el("span", { class: "amt" }, o.value),
      el("span", { class: "sub" }, `${o.pcs} pcs on the open order`))),
      "No open orders. Say an order, or forward a buyer's voice note."),
    group("Send these goods", null, t.to_send.map((o) => tapRow(o.id,
      el("span", { class: "name" }, o.customer), el("span", { class: "amt" }, o.invoice_no || ""),
      el("span", { class: "sub" }, o.transport ? `Billed, to go by ${o.transport}` : "Billed, transport not said"))),
      "Nothing billed is waiting to go."),
    group("Collect this money", t.dues.length ? `${t.due_total} in all` : null, t.dues.map((d) => tapRow(d.id,
      el("span", { class: "name" }, d.customer), el("span", { class: "amt due" }, d.balance),
      el("span", { class: "sub" }, "owes the shop"))), "Nobody owes the shop."),
    t.low_stock.length ? group("Running low", null, t.low_stock.map((s) => el("div", { class: "row" },
      el("span", { class: "name" }, s.item), el("span", { class: "amt" }, `${s.available} pcs`),
      el("span", { class: "sub" }, `${s.on_open_orders} already on open orders`))), "") : "");
}

// Customers: the customer notebook. Tap a name to open that customer's page.
function renderCustomers(list) {
  $("panel-customers").replaceChildren(...(list.length ? list.map((c) => tapRow(c.id,
    el("span", { class: "name" }, c.name),
    el("span", { class: `amt ${c.balance_paise > 0 ? "due" : ""}` },
      c.balance_paise > 0 ? `owes ${c.balance}` : c.balance_paise < 0 ? `advance ${c.balance}` : "settled"),
    el("span", { class: "sub" }, [c.city, c.open_pcs ? `open order ${c.open_pcs} pcs, ${c.open_value}` : "no open order",
      c.open_pieces > 1 ? `built from ${c.open_pieces} pieces` : null].filter(Boolean).join(", "))))
    : [el("p", { class: "muted" }, "No customers yet. The first order you say makes the first page.")]));
}

// One customer's page: like the notebook page, but the margin shows how the order arrived, piece by piece.
function renderCustomer(p) {
  const back = el("button", { class: "link back", type: "button" }, "‹ All customers");
  back.addEventListener("click", () => { state.customer = null; refreshPanels(); });
  const head = el("div", { class: "cust-head" },
    el("div", {}, el("h3", {}, p.name), el("p", { class: "sub" }, p.city || "")),
    el("div", { class: "cust-bal" },
      el("span", { class: `amt ${p.balance_paise > 0 ? "due" : ""}` },
        p.balance_paise > 0 ? `owes ${p.balance}` : p.balance_paise < 0 ? `advance ${p.balance}` : "settled"),
      p.reminder ? el("a", { class: "remind", target: "_blank", rel: "noopener",
        href: `https://wa.me/?text=${encodeURIComponent(p.reminder)}` }, "Send reminder on WhatsApp") : null));
  const orders = [...p.open, ...p.past].map(orderPage);
  const undo = el("button", { class: "link", type: "button" }, "Undo the last bill or payment");
  undo.addEventListener("click", () => undoLast({ id: p.id, name: p.name }));
  const khata = el("section", { class: "group" },
    el("div", { class: "group-head" }, el("h3", {}, "Khata")),
    p.khata.length ? el("table", { class: "book" }, el("tbody", {}, ...p.khata.map((e) => el("tr", {},
      el("td", {}, e.at), el("td", {}, e.kind === "bill" ? "Bill" : e.kind === "payment" ? `Paid${e.mode ? `, ${e.mode.toUpperCase()}` : ""}` : "Undone"),
      el("td", { class: "num" }, `${e.kind === "bill" ? "+" : "−"} ${e.amount}`)))))
      : el("p", { class: "muted" }, "No bills or payments yet."),
    p.khata.length ? undo : null);
  $("panel-customers").replaceChildren(back, head, ...orders, khata);
}

const STATE_WORD = { open: "Open order", billed: "Billed, to send", shipped: "Sent", cancelled: "Cancelled" };
// "Print palazzo: 24 → 30" is a change, "X removed" a removal, anything else an addition: each gets its own mark.
const changeKind = (c) => (c.includes("→") ? "chg" : / removed$/.test(c) ? "del" : "add");

function orderPage(o) {
  const pieces = o.timeline.map((t) => el("li", { class: "piece" },
    el("span", { class: "margin" }, ...t.at.split(", ").map((part) => el("span", { class: "when-part" }, part)),
      el("small", {}, t.kind)),
    el("div", { class: "entry" }, el("q", {}, t.words),
      el("ul", { class: "changed" }, ...t.changes.map((c) => el("li", { class: changeKind(c) }, c))))));
  const lines = el("table", { class: "book" }, el("tbody", {}, ...o.lines.map((l) => el("tr", {},
    el("td", {}, l.item), el("td", {}, l.qty), el("td", { class: "num" }, l.amount)))));
  const foot = [o.transport && `Transport ${o.transport}`, o.payment && `Payment ${o.payment}`].filter(Boolean).join(", ");
  return el("article", { class: `ledger ${o.state}` },
    el("header", {}, el("b", {}, STATE_WORD[o.state] || o.state),
      o.bill_number ? el("a", { href: billLink(o.bill_number), target: "_blank" }, `Invoice ${o.invoice_no}, ${o.invoice_total}`)
        : el("span", {}, `${o.pcs} pcs, ${o.subtotal} before GST`)),
    o.timeline.length ? el("ol", { class: "pieces", "aria-label": "How this order arrived" }, ...pieces) : null,
    lines, foot ? el("p", { class: "sub" }, foot) : null);
}

// Stock: the shelf, worked out from the bills (no stock book needed).
function renderStock(rows) {
  const counted = rows.filter((r) => r.available !== null);
  const other = rows.filter((r) => r.available === null);
  $("panel-stock").replaceChildren(
    el("table", { class: "book stock" },
      el("thead", {}, el("tr", {}, el("th", {}, "Item"), el("th", { class: "num" }, "On shelf"),
        el("th", { class: "num" }, "On open orders"), el("th", { class: "num" }, "Billed"))),
      el("tbody", {}, ...counted.map((r) => el("tr", {},
        el("td", {}, r.name, el("span", { class: "sizes" }, [r.set && `set ${r.set}`, `${r.rate}`, r.min_qty ? `MOQ ${r.min_qty}` : null].filter(Boolean).join(", "))),
        el("td", { class: "num strong" }, r.available), el("td", { class: "num" }, r.on_open_orders),
        el("td", { class: "num" }, r.billed))))),
    el("p", { class: "foot" }, "Opening stock comes from your catalogue. A bill takes pieces off the shelf; undoing the bill puts them back."),
    other.length ? el("p", { class: "muted" }, `Stock is counted only for items whose opening stock is in the shop’s catalogue. Not counted yet: ${other.map((r) => r.name).join(", ")}.`) : null);
}

function renderBills(bills) {
  $("panel-bills").replaceChildren(...(bills.length ? bills.map((b) => el("div", { class: "row" },
    el("a", { class: "name", href: billLink(b.number), target: "_blank" }, `Invoice ${b.number}, ${b.customer}`),
    el("span", { class: "amt" }, b.total),
    el("span", { class: "sub" }, b.voided ? "undone" : b.created_at.slice(0, 10)),
    el("span", { class: "row-actions" }, shareButton(b.number))))
    : [el("p", { class: "muted" }, "No invoices yet. Say “bill it” after an order is saved.")]),
    reportLink());
}

function reportLink() {
  const month = new Date().toISOString().slice(0, 7);
  const a = el("a", { class: "report", href: `/api/reports/gst.csv?month=${month}`, download: "" },
    `⤓ Monthly GST report for the auditor (${month})`);
  if (state.mode === "sample") {
    a.addEventListener("click", async (ev) => {
      ev.preventDefault();
      const res = await fetch(a.getAttribute("href"), { headers: { "X-Sample-Session": SAMPLE_SESSION } });
      const url = URL.createObjectURL(await res.blob());
      Object.assign(document.createElement("a"), { href: url, download: `gst-invoices-${month}.csv` }).click();
    });
  }
  return a;
}

function shareButton(number) {
  const b = el("button", { class: "link" }, "Share");
  b.addEventListener("click", async () => {
    const bill = await api(`/api/bills/${number}`);
    try {
      if (navigator.share) await navigator.share({ title: `Bill ${number}`, text: bill.share_text });
      else { await navigator.clipboard.writeText(bill.share_text); b.textContent = "Copied"; }
    } catch (_) { /* the owner closed the share sheet */ }
  });
  return b;
}

async function undoLast(c) {
  try {
    const r = await api(`/api/customers/${c.id}/undo`, { method: "POST" });
    bot(`${c.name}: ${r.message}`);
  } catch (e) { bot(`${c.name}: ${e.message}`); }
  refreshPanels();
}

// ---- live: talk, upload, type ----------------------------------------------------------------------------------
function turnMeta(r) {
  const ms = Object.values(r.timings_ms || {}).reduce((a, b) => a + b, 0);
  return ms ? `AI ${(ms / 1000).toFixed(1)} s · ₹${(r.cost_paise / 100).toFixed(2)} (estimated)` : null;
}

async function typed(text) {
  owner(text, "typed");
  try {
    const r = await api("/api/agent/text", { method: "POST", json: { text } });
    r.spoken.forEach((s, i) => bot(s, i === r.spoken.length - 1 ? turnMeta(r) : null));
    renderSlip(r.ui);
    refreshPanels();
  } catch (e) { bot(e.message); }
}

async function uploaded(file) {
  const form = new FormData();
  form.append("audio", file, file.name);
  const note = owner(`📎 ${file.name}`, "transcribing…");
  try {
    if (state.voice && state.voice.open) {
      const t = await api("/api/agent/transcribe", { method: "POST", form });
      note.querySelector(".voice").textContent = `📎 ${t.transcript || file.name}`;
      note.querySelector(".meta").textContent = t.duplicate ? "forwarded again: not added" : "forwarded voice note";
      if (t.duplicate) { t.spoken.forEach((s) => bot(s)); return; }
      state.voice.send({ type: "note", text: t.transcript });
      return;
    }
    const r = await api("/api/agent/upload", { method: "POST", form });
    note.querySelector(".voice").textContent = `📎 ${r.transcript || file.name}`;
    note.querySelector(".meta").textContent = r.duplicate ? "forwarded again: not added" : "forwarded voice note";
    r.spoken.forEach((s, i) => bot(s, i === r.spoken.length - 1 ? turnMeta(r) : null));
    renderSlip(r.ui);
    refreshPanels();
  } catch (e) { note.querySelector(".meta").textContent = e.message; }
}

function onVoiceEvent(m) {
  if (m.type === "user") owner(m.text, "🎤");
  else if (m.type === "bot" && m.partial) botPartial(m.text);
  else if (m.type === "bot") bot(m.text);
  else if (m.type === "latency") addMeta(state.botBubble || [...document.querySelectorAll(".bubble.bot")].pop(), `reply in ${m.s} s`);
  else if (m.type === "slip") { renderSlip(m); refreshPanels(); }
  else if (m.type === "closed") {
    setTalk(false);
    if (m.code === 4003) $("key-banner").hidden = false;
    else if (m.code === 4029) bot("Too many voice sessions from here. Please try again later, or type.");
  }
}

function setTalk(on) {
  $("talk").textContent = on ? "■ Stop" : "🎤 Talk";
  $("talk").classList.toggle("on", on);
}

async function toggleTalk() {
  if (state.voice && state.voice.open) { state.voice.stop(); setTalk(false); return; }
  state.voice = new window.KuralVoice(onVoiceEvent);
  try {
    await state.voice.start(AGENT_SESSION, $("lang").value);
    setTalk(true);
    bot("Listening… speak your order.");
  } catch (e) { bot(`Could not start the microphone: ${e.message}`); setTalk(false); }
}

// ---- sample ----------------------------------------------------------------------------------------------------
// One voice at a time: a new step (or restart, or leaving the sample) stops whatever is still playing, so clicking
// Next quickly never plays two steps over each other (29 Nov, heard in Chrome).
const player = { audio: null, run: 0 };
function stopAudio() {
  player.run += 1;
  if (player.audio) { player.audio.pause(); player.audio = null; }
}
function playInOrder(urls) {
  stopAudio();
  const run = player.run;
  const list = urls.filter(Boolean);
  const next = () => {
    if (run !== player.run) return;  // a newer step took over
    const url = list.shift();
    if (!url) { player.audio = null; return; }
    const a = new Audio(url);
    player.audio = a;
    a.onended = next;
    a.play().catch(next);
  };
  next();
}

async function sampleNext() {
  $("sample-next").disabled = true;
  try {
    const s = await api("/api/sample/next", { method: "POST" });
    owner(s.user_text, [s.scene, `step ${s.index} of ${s.total}`].filter(Boolean).join(", "), s.user_en);
    s.spoken.forEach((t, i) => bot(t, null, (s.spoken_en || [])[i]));
    if (s.bill_number) {
      const b = bubble("bot", "");
      b.querySelector(".voice").append(el("a", { href: billLink(s.bill_number), target: "_blank" }, `Open tax invoice ${s.bill_number} and packing list`));
    }
    renderSlip(s.slip);
    showLatest();
    refreshPanels();
    playInOrder([s.user_audio_url, s.bot_audio_url]);
    if (s.index === s.total) {
      $("sample-next").hidden = true;
      bot("That is the whole flow: one order arriving in pieces over days, the same note refused, a correction, sari, GST invoice, stock, khata. Open Customers to see the order's page.");
    }
  } catch (e) {
    if (e.status === 409) $("sample-next").hidden = true;
    else bot(`Could not load the next step: ${e.message}`);
  } finally { $("sample-next").disabled = false; }
}

async function sampleStart() {
  stopAudio();
  if (state.voice && state.voice.open) { state.voice.stop(); setTalk(false); }
  state.mode = "sample";
  SAMPLE_SESSION = newId();
  document.body.classList.add("sample-mode");
  $("mode-banner").hidden = false;
  $("chat").replaceChildren();
  $("slip").replaceChildren();
  await api("/api/sample/reset", { method: "POST" });
  $("sample-start").textContent = "Restart the sample";
  $("sample-next").hidden = false;
  await sampleNext();
}

async function leaveSample() {
  stopAudio();
  state.mode = "live";
  document.body.classList.remove("sample-mode");
  $("mode-banner").hidden = true;
  $("sample-next").hidden = true;
  $("sample-start").textContent = "Try the sample";
  $("chat").replaceChildren();
  await showLive();
}

async function showLive() {
  const r = await api("/api/agent/state").catch(() => ({ ui: null }));
  renderSlip(r.ui);
  refreshPanels();
}

// ---- start -----------------------------------------------------------------------------------------------------
async function loadStatus() {
  const data = await api("/api/status");
  state.keyReady = !Object.values(data.providers).some((s) => s === "not_set");
  $("key-banner").hidden = state.keyReady;
  $("talk").disabled = !state.keyReady;
  $("upload").disabled = !state.keyReady;
  $("type-box").disabled = !state.keyReady;
  $("upload-label").classList.toggle("disabled", !state.keyReady);
  if (!state.keyReady) $("type-box").placeholder = "Key not set: try the sample";
}

for (const tab of document.querySelectorAll('[role="tab"]')) {
  tab.addEventListener("click", () => {
    if (tab.dataset.panel === "customers" && state.customer) { state.customer = null; refreshPanels(); }
    showTab(tab.dataset.panel);
  });
}
$("talk").addEventListener("click", toggleTalk);
$("upload").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; if (f) uploaded(f); });
$("type-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("type-box").value.trim();
  if (text) { $("type-box").value = ""; typed(text); }
});
$("sample-start").addEventListener("click", sampleStart);
$("sample-next").addEventListener("click", sampleNext);
$("leave-sample").addEventListener("click", leaveSample);
loadStatus();
showLive();
