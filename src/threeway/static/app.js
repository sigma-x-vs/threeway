"use strict";
const $ = id => document.getElementById(id);
const state = { token: sessionStorage.getItem("token") || "", me: null, view: "waiting", id: null, pdf: null, items: [], side: "invoice", onlyProblems: false };
const VERDICT = { approve: "Ready to pay", review: "Needs a person", block: "Stopped" };
const VIEWS = { waiting: "Waiting", stopped: "Stopped", approved: "Approved", rejected: "Rejected" };
// Each check: label, the problem code that fails it, and what must be known before it can run.
const CHECKS = [
  ["Supplier known", ["UNKNOWN_VENDOR"], "read"], ["Bank account", ["BANK_CHANGED", "NO_BANK"], "vendor"], ["Not a duplicate", ["DUPLICATE"], "vendor"],
  ["Order found", ["MISSING_PO"], "read"], ["Order is theirs", ["VENDOR_MISMATCH"], "both"], ["Currency", ["CURRENCY"], "order"], ["Items ordered", ["UNKNOWN_ITEM"], "order"],
  ["Prices", ["PRICE"], "order"], ["Quantities", ["OVERBILLED"], "order"], ["Tax", ["TAX"], "order"], ["Sums", ["TOTAL"], "read"],
];

// Everything from a document goes in as text, never as HTML.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter(c => c !== null && c !== undefined && c !== false));
  return node;
}
const num = v => v === null || v === undefined ? "–" : Number(v).toLocaleString("en", { maximumFractionDigits: 4 });
const cash = v => Number(v).toLocaleString("en", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

let timer;
function toast(text) { $("toast").textContent = text; $("toast").classList.add("on"); clearTimeout(timer); timer = setTimeout(() => $("toast").classList.remove("on"), 5000); }
const safely = work => Promise.resolve().then(work).catch(error => toast(error.message));

async function api(path, options = {}) {
  const response = await fetch("/api" + path, { ...options, headers: { Authorization: "Bearer " + state.token, ...options.headers } });
  if (response.status === 401) { signOut(); throw new Error("Please sign in with a valid token."); }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body.detail) ? body.detail.map(d => d.loc.slice(1).join(" ") + ": " + d.msg).join("; ") : body.detail;
    throw new Error(detail || "Something went wrong.");
  }
  return response;
}
const send = (path, method, body) => api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(r => r.json());

function signOut() {
  sessionStorage.removeItem("token"); Object.assign(state, { token: "", me: null, id: null });
  $("detail").replaceChildren(); $("work").hidden = $("account").hidden = true; $("signin").hidden = false;
}

async function start() {
  if (!state.token) return signOut();
  state.me = await (await api("/me")).json();
  $("signin").hidden = true; $("work").hidden = $("account").hidden = false;
  $("drop").hidden = state.me.role !== "clerk";
  $("who").textContent = `${state.me.name}, ${state.me.role}`; $("avatar").textContent = state.me.name[0].toUpperCase();
  await refresh(true);
}

async function refresh(openFirst) {
  const data = await (await api("/invoices?status=" + (state.view === "stopped" ? "waiting" : state.view))).json();
  state.items = state.view === "stopped" ? data.items.filter(i => i.decision === "block") : data.items;
  const totals = { ...data.counts, stopped: data.summary.stopped };
  $("tiles").replaceChildren(...Object.entries(VIEWS).map(([key, label]) => el("button", {
    type: "button", className: `tile ${key === "stopped" ? "block" : key === "approved" ? "go" : ""}`, "aria-pressed": key === state.view,
    onclick: () => safely(() => { state.view = key; $("search").value = ""; return refresh(true); }) },
    el("span", {}, label, el("br"), el("small", {}, { waiting: "need a decision", stopped: "possible fraud or double payment", approved: `${data.summary.automatic} without a person`, rejected: "not paid" }[key])),
    el("b", { className: "num" }, totals[key] || 0))));
  drawList();
  if (openFirst) state.items.length ? await open(state.items[0].id) : blank();
}

function blank() {
  state.id = null;
  $("detail").replaceChildren(el("div", { className: "card empty" }, el("h2", {}, "Nothing here"), el("p", {}, state.me.role === "clerk" ? "Add an invoice PDF to check it." : "New invoices appear here when a clerk adds them.")));
}

function visible() {
  const words = $("search").value.trim().toLowerCase();
  return state.items.filter(i => !words || `${i.vendor} ${i.number} ${i.filename}`.toLowerCase().includes(words));
}
function drawList() {
  const items = visible();
  $("list").replaceChildren(...items.map(i => el("li", {}, el("button", { type: "button", className: "item", "data-id": i.id, "aria-current": i.id === state.id, onclick: () => open(i.id).then(() => { if (matchMedia("(max-width:860px)").matches) $("detail").scrollIntoView(); }) },
    el("b", {}, i.vendor || i.filename), el("b", { className: "num" }, i.total ? cash(i.total) : ""),
    el("small", {}, i.number || "Could not be read"), el("small", { style: "text-align:right" }, i.currency || ""),
    el("span", {}, el("span", { className: "pill " + i.decision }, i.status === "waiting" ? VERDICT[i.decision] : VIEWS[i.status])), el("small", { style: "text-align:right" }, i.problems ? plural(i.problems, "problem") : "")))));
  if (!items.length) $("list").append(el("li", { className: "empty" }, $("search").value ? "No invoice matches your search." : "Nothing here."));
}

const open = id => safely(async () => show(await (await api("/invoices/" + id)).json()));

function show(item) {
  state.id = item.id; state.onlyProblems = false; drawList();
  const { invoice, result } = item;
  const done = item.status !== "waiting";
  const correct = done || state.me.role !== "clerk" ? null : el("div", { className: "card title" }, el("span", {}, invoice ? "Did the reader get something wrong?" : "Copy the values from the invoice beside this."),
    el("button", { type: "button", className: invoice ? "" : "primary", onclick: event => { const form = fixForm(item); event.target.closest(".card").replaceWith(form); form.querySelector("input").focus(); } }, invoice ? "Correct the data" : "Type in the data"));
  const main = el("div", {}, invoice ? goods(item) : null, nextStep(item), correct), side = sidePanel(item);
  $("detail").replaceChildren(
    el("article", { className: "card head" },
      el("div", {}, el("h1", {}, invoice ? invoice.vendor_name : item.filename), el("small", {}, invoice ? `Invoice ${invoice.invoice_number}, order ${invoice.po_number || "not given"}` : "The data could not be read"),
        el("div", {}, el("span", { className: "pill " + (done ? { approved: "approve", rejected: "block" }[item.status] : result.decision) }, done ? VIEWS[item.status] : VERDICT[result.decision]))),
      invoice ? el("div", { className: "sum num" }, cash(invoice.total), el("small", {}, invoice.currency + " including tax")) : null,
      checks(item)),
    ...(result.problems.length ? [el("div", { className: "problems" }, result.problems.map(p => problem(p, result.decision)))] : []),
    el("div", { className: "cols" }, main, side),
    done || state.me.role !== "approver" ? "" : decision(item));
}

function checks({ invoice, result }) {
  const codes = new Set(result.problems.map(p => p.code));
  const known = { read: !!invoice, vendor: !!invoice && !codes.has("UNKNOWN_VENDOR"), order: !!invoice && !codes.has("MISSING_PO") };
  known.both = known.vendor && known.order;
  const states = CHECKS.map(([label, fails, needs]) => [label, fails.some(c => codes.has(c)) ? "bad" : known[needs] ? "ok" : ""]);
  const passed = states.filter(s => s[1] === "ok").length;
  return el("div", { className: "checks" }, el("div", { className: "meter", role: "img", "aria-label": `${passed} of ${states.length} checks passed` }, states.map(([, s], i) => el("i", { className: s, style: `animation-delay:${i * 40}ms` }))),
    el("ul", {}, states.map(([label, s]) => el("li", { className: s, title: s === "ok" ? "Passed" : s === "bad" ? "Failed" : "Could not be checked" }, label))));
}

function problem(p, decision) {
  const text = el("span", {}, p.message, p.found ? el("span", { className: "cmp" }, el("br"), p.expected ? `Expected ${p.expected}, found ` : "Found ", el("b", {}, p.found)) : null);
  if (!p.line) return el("div", { className: `problem ${decision}` }, text);
  return el("button", { type: "button", className: `problem ${decision}`, onclick: () => {
    const card = $("line" + p.line); if (!card) return;
    card.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth", block: "center" });
    card.classList.remove("pulse"); void card.offsetWidth; card.classList.add("pulse");
  } }, text, el("span", { className: "go" }, "Show item"));
}

function goods({ invoice, result }) {
  const failed = new Map();
  for (const p of result.problems) if (p.line) failed.set(p.line, [...(failed.get(p.line) || []), p.code]);
  const list = el("div", { className: "goods" });
  const draw = () => list.replaceChildren(...result.lines.filter(r => !state.onlyProblems || failed.has(r.line)).map(r => good(r, failed.get(r.line) || [])));
  draw();
  const toggle = failed.size && failed.size < result.lines.length ? el("button", { type: "button", "aria-pressed": false, onclick: event => {
    state.onlyProblems = !state.onlyProblems; event.target.textContent = state.onlyProblems ? "Show all items" : "Show only problems"; event.target.setAttribute("aria-pressed", state.onlyProblems); draw(); } }, "Show only problems") : null;
  return [el("div", { className: "title" }, el("h2", {}, "Order, delivery and invoice"), toggle), list,
    el("div", { className: "card totals num" }, [["Subtotal", "subtotal"], ["Tax", "tax"], ["Total", "total"]].map(([label, key]) => el("span", {}, label, el("b", {}, cash(invoice[key])))))];
}

function good(r, codes) {
  const over = codes.includes("OVERBILLED"), price = codes.includes("PRICE"), unknown = codes.includes("UNKNOWN_ITEM");
  const step = (label, value, bad) => el("div", { className: "step num" + (bad ? " bad" : "") }, el("small", {}, label), el("b", {}, num(value)));
  const card = el("article", { className: "card good" + (codes.length ? " bad" : ""), id: "line" + r.line },
    el("h3", {}, el("span", {}, r.description), el("small", {}, r.sku || "No item code")),
    el("div", { className: "flow" }, step("Ordered", r.ordered, unknown), el("i", { className: "link" + (r.ordered === null ? " bad" : "") }), step("Received", r.received), el("i", { className: "link" + (over || r.received === null ? " bad" : "") }), step("Billed now", r.billed, over)));
  if (r.ordered === null) return card;
  const limit = Math.min(Number(r.ordered), Number(r.received)), past = Number(r.already_billed), now = Number(r.billed);
  const fits = Math.max(0, Math.min(now, limit - past)), extra = now - fits, whole = Math.max(limit, past + now) || 1;
  const part = (name, size) => el("i", { className: name, style: `width:${size / whole * 100}%` });
  const rise = (Number(r.billed_price) / Number(r.order_price) - 1) * 100;
  card.append(el("div", { className: "track", role: "img", "aria-label": `${num(past)} billed before, ${num(now)} billed now, ${num(limit)} can be billed` }, part("past", Math.min(past, whole)), part("now", fits), part("over", extra)),
    el("div", { className: "under num" },
      el("span", { className: extra > 0 ? "bad" : "" }, extra > 0 ? `${num(extra)} more than can be billed` : limit - past - now > 0 ? `${num(limit - past - now)} left to bill` : "Fully billed", past ? `, ${num(past)} billed before` : ""),
      el("span", { className: price ? "bad" : "" }, "Price ", cash(r.order_price), " → ", el("b", { style: price ? "color:inherit" : "" }, cash(r.billed_price)), Math.abs(rise) >= .05 ? ` (${rise > 0 ? "+" : ""}${rise.toFixed(1)}%)` : "")));
  return card;
}

function nextStep({ note, result, status }) {
  if (!note || !result.problems.length || status !== "waiting") return null;
  return el("article", { className: "card" }, el("h2", {}, "Suggested next step"), el("p", {}, note.summary),
    note.message ? [el("div", { className: "draft" }, note.message), el("button", { type: "button", onclick: event => navigator.clipboard.writeText(note.message).then(() => { event.target.textContent = "Copied"; }, () => toast("Copying is blocked. Select the text instead.")) }, "Copy message")] : null,
    el("p", {}, el("small", {}, note.source === "model" ? "Written by an AI model. Check it before you use it." : "Written from the rule results. Nothing has been sent.")));
}

function sidePanel(item) {
  const frame = el("iframe", { title: "Original invoice" });
  const log = el("ul", { className: "log" }, item.history.map(h => el("li", {}, el("b", {}, h.who), ` ${h.action}`, h.detail && !h.detail.startsWith("{") ? `: ${h.detail}` : "", el("small", {}, el("time", { dateTime: h.at }, new Date(h.at).toLocaleString())))));
  const tabs = [["invoice", "Original invoice", frame], ["history", `History (${item.history.length})`, log]];
  const buttons = tabs.map(([key, label]) => el("button", { type: "button", onclick: () => pick(key) }, label));
  const pick = key => { state.side = key; tabs.forEach(([k, , panel], i) => { panel.hidden = k !== key; buttons[i].setAttribute("aria-pressed", k === key); }); };
  pick(state.side);
  safely(async () => {
    const blob = await (await api(`/invoices/${item.id}/pdf`)).blob();
    if (state.id !== item.id) return;
    if (state.pdf) URL.revokeObjectURL(state.pdf);
    frame.src = state.pdf = URL.createObjectURL(blob);
  });
  return el("aside", { className: "card side" }, el("div", { className: "seg" }, buttons), frame, log);
}

function decision(item) {
  const needed = item.result.problems.length ? 10 : 0;
  const reason = el("textarea", { id: "reason", rows: 1, maxLength: 500, placeholder: needed ? "Why is this safe to pay, or why not?" : "Optional when you approve" });
  const hint = el("small", { role: "status" });
  const act = action => () => safely(async () => {
    approve.disabled = reject.disabled = true;
    try { await send(`/invoices/${item.id}/decision`, "POST", { action, reason: reason.value.trim() }); toast(action === "approve" ? "Invoice approved." : "Invoice rejected."); await refresh(true); }
    catch (error) { update(); if (error.message.startsWith("Purchasing")) await open(item.id); throw error; }
  });
  const approve = el("button", { type: "button", className: "primary", id: "approve", onclick: act("approve") }, needed ? "Approve anyway" : "Approve");
  const reject = el("button", { type: "button", className: "danger", id: "reject", onclick: act("reject") }, "Reject");
  const update = () => {
    const size = reason.value.trim().length;
    approve.disabled = !item.invoice || size < needed; reject.disabled = size < 3;
    hint.textContent = !item.invoice ? " A clerk must type in the data before this can be approved." : size < needed ? ` ${plural(needed - size, "more character")} needed to approve` : "";
  };
  reason.addEventListener("input", update); update();
  return el("div", { className: "card decide" }, el("label", { htmlFor: "reason" }, "Reason for your decision"), hint, el("div", { className: "rowx" }, reason, reject, approve));
}

const FIELDS = [["invoice_number", "Invoice number", 1], ["vendor_name", "Supplier", 1], ["vendor_tax_id", "Supplier tax ID"], ["po_number", "Order number"], ["invoice_date", "Invoice date"], ["currency", "Currency", 1], ["bank_account", "Bank account"], ["subtotal", "Subtotal", 1], ["tax", "Tax", 1], ["total", "Total", 1]];
const COLUMNS = [["sku", "Item code"], ["description", "Description", 1], ["quantity", "Quantity", 1], ["unit_price", "Price", 1], ["amount", "Amount", 1]];
function fixForm(item) {
  const data = item.invoice || {};
  const field = ([key, label, must], value) => el("label", {}, label, el("input", { name: key, value: value ?? "", required: !!must }));
  const line = values => { const box = el("div", { className: "line" }, COLUMNS.map(c => field(c, values[c[0]])), el("button", { type: "button", onclick: () => box.remove() }, "Remove")); return box; };
  const add = el("button", { type: "button", onclick: () => add.before(line({})) }, "Add a line");
  const read = (box, fields) => Object.fromEntries(fields.map(([key]) => [key, box.querySelector(`[name=${key}]`).value.trim() || null]));
  const form = el("form", { className: "card fix", onsubmit: event => { event.preventDefault(); safely(async () => {
    const body = { ...read(form, FIELDS), lines: [...form.querySelectorAll(".line")].map(l => read(l, COLUMNS)) };
    const saved = await send(`/invoices/${item.id}/data`, "PUT", body); await refresh(false); show(saved); toast("Saved and checked again. An approver still has to confirm it.");
  }); } }, el("h2", {}, "Copy the values from the original invoice"), FIELDS.map(f => field(f, data[f[0]])), (data.lines || [{}]).map(line), add, el("button", { className: "primary" }, "Save and check again"));
  return form;
}

async function upload(files) {
  let last = null, done = 0; const failed = [];
  for (const [i, file] of files.entries()) {
    $("droptext").textContent = `Checking ${i + 1} of ${files.length}`; $("progress").style.width = `${(i + .5) / files.length * 100}%`;
    const body = new FormData(); body.append("file", file);
    try { last = await (await api("/invoices", { method: "POST", body })).json(); done++; } catch (error) { failed.push(`${file.name}: ${error.message}`); }
  }
  $("file").value = ""; $("droptext").textContent = "Add invoice PDFs"; $("progress").style.width = "0";
  if (last) { state.view = last.status; $("search").value = ""; await refresh(false); show(last); }
  toast(failed.length ? failed.join(" ") : done === 1 ? `Checked: ${last.status === "approved" ? "approved, every check passed" : VERDICT[last.result.decision].toLowerCase()}.` : `${done} invoices checked.`);
}

$("signform").addEventListener("submit", event => { event.preventDefault(); state.token = $("token").value.trim(); sessionStorage.setItem("token", state.token); $("token").value = ""; safely(start); });
$("signout").addEventListener("click", signOut);
$("search").addEventListener("input", drawList);
$("file").addEventListener("change", event => { const files = [...event.target.files]; if (files.length) safely(() => upload(files)); });
for (const type of ["dragover", "dragleave", "drop"]) $("drop").addEventListener(type, event => { event.preventDefault(); $("drop").classList.toggle("over", type === "dragover"); if (type === "drop") safely(() => upload([...event.dataTransfer.files])); });
document.addEventListener("keydown", event => {
  if ($("work").hidden || event.ctrlKey || event.metaKey || event.altKey || /INPUT|TEXTAREA/.test(event.target.tagName)) return;
  const move = { j: 1, k: -1 }[event.key.toLowerCase()];
  if (event.key === "/") { event.preventDefault(); $("search").focus(); }
  else if (move) { const items = visible(), next = items[items.findIndex(i => i.id === state.id) + move]; if (next) open(next.id).then(() => document.querySelector(".item[aria-current=true]")?.scrollIntoView({ block: "nearest" })); }
});
safely(start);
