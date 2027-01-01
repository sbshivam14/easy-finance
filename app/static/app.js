/* Easy Finance – front end (no external libraries, works offline) */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const S = {
  month: new Date().toISOString().slice(0, 7),
  categories: [], accounts: [], tabs: [], settings: {}, today: "",
  route: "dashboard", routeArg: null,
};
const INCOME = "#22c55e", EXPENSE = "#f26b5e", NET = "#e6f2e9";

/* ---------------------------------------------------------------- utils */
async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData)) {
    o.headers["Content-Type"] = "application/json";
    o.body = JSON.stringify(o.body);
  }
  const r = await fetch(path, o);
  const data = await r.json().catch(() => ({}));
  if (r.status === 401 && data.login) { // signed out (or the password changed): go to the sign-in page
    location.replace("/login?next=" + encodeURIComponent(location.pathname + location.search + location.hash));
    throw new Error("Please sign in");
  }
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
const cur = () => S.settings.currency || "$";
function money(c, opts = {}) {
  const v = (c || 0) / 100;
  const s = Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: opts.round ? 0 : 2, maximumFractionDigits: opts.round ? 0 : 2 });
  const sign = v < 0 ? "−" : opts.plus && v > 0 ? "+" : "";
  return `${sign}${cur()}${s}`;
}
function shortMoney(c) {
  const v = Math.abs(c / 100);
  const s = v >= 1e6 ? (v / 1e6).toFixed(1) + "M" : v >= 1e3 ? (v / 1e3).toFixed(v >= 1e4 ? 0 : 1) + "k" : v.toFixed(0);
  return (c < 0 ? "−" : "") + cur() + s;
}
function monthName(m, short) {
  const [y, mo] = m.split("-").map(Number);
  return new Date(y, mo - 1, 1).toLocaleString(undefined, short ? { month: "short" } : { month: "long", year: "numeric" });
}
function shiftMonth(m, n) {
  const [y, mo] = m.split("-").map(Number);
  const d = new Date(y, mo - 1 + n, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}
/** Splitwise sending is on (connected, and not switched off in Settings). */
function swPushOn() { return S.settings?.splitwise_connected === "1" && S.settings?.splitwise_push !== "0"; }
/** Add what happened with Splitwise to a "saved" message. */
function swNote(r, done) {
  const sw = r && r.splitwise;
  if (!sw) return done;
  return sw.ok ? `${done} · sent to Splitwise` : `${done}. Not in Splitwise yet: ${sw.error}`;
}
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 2200);
}
function pctChange(now, prev) {
  if (!prev) return null;
  return Math.round(((now - prev) / Math.abs(prev)) * 100);
}
const catById = (id) => S.categories.find((c) => c.id === id);
const subsOf = (id) => S.categories.filter((c) => c.parent_id === id).sort((a, b) => a.sort - b.sort || a.name.localeCompare(b.name));
const mainCats = (type) => S.categories.filter((c) => !c.parent_id && (!type || c.type === type)).sort((a, b) => a.sort - b.sort || a.name.localeCompare(b.name));
function catLabel(c) { if (!c) return "Uncategorized"; const p = catById(c.parent_id); return p ? `${p.name} › ${c.name}` : c.name; }
/** <option>s with sub-categories indented under their main category */
function catOptions(type, selected) {
  return ["expense", "income"].filter((t) => !type || t === type).map((t) => {
    const opts = mainCats(t).map((c) => [c, ...subsOf(c.id)].map((x) => `<option value="${x.id}" ${x.id === selected ? "selected" : ""}>${x.parent_id ? "\u00a0\u00a0\u00a0↳ " : ""}${esc(x.icon || "")} ${esc(x.name)}</option>`).join("")).join("");
    return type ? opts : `<optgroup label="${t === "expense" ? "Expenses" : "Income"}">${opts}</optgroup>`;
  }).join("");
}
const KINDS = { bank: ["🏦", "Chequing / bank"], savings: ["🐷", "Savings"], credit: ["💳", "Credit card"], cash: ["💵", "Cash"], investment: ["📈", "Investment"], other: ["👛", "Other"] };
const kindIcon = (k) => (KINDS[k] || KINDS.other)[0];
const ordinal = (n) => n + (n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
const HKINDS = {
  gold: ["🥇", "Gold / precious metal", "asset"], stocks: ["📈", "Stocks & ETFs (e.g. Wealthsimple)", "asset"],
  retirement: ["🏦", "Retirement / TFSA / RRSP / FHSA", "asset"], crypto: ["🪙", "Crypto", "asset"],
  property: ["🏠", "Property / home", "asset"], vehicle: ["🚗", "Vehicle", "asset"], other: ["💎", "Other asset", "asset"],
  loan: ["🧾", "Loan (car, student, personal)", "debt"], mortgage: ["🏡", "Mortgage", "debt"], debt: ["📄", "Other debt", "debt"],
};
const isDebt = (k) => HKINDS[k]?.[2] === "debt";
const WGROUPS = { cash: ["Bank & cash", "#22c55e"], investments: ["Investments", "#4ade80"], gold: ["Gold", "#eab308"], property: ["Property & vehicles", "#10b981"], other: ["Other", "#86efac"] };
function wealthDelta(w) {
  const d = w.net - w.previous_net, pct = w.previous_net ? Math.round((d / Math.abs(w.previous_net)) * 1000) / 10 : null;
  return `<span class="${d >= 0 ? "pos" : "neg"}">${d >= 0 ? "▲" : "▼"} ${money(Math.abs(d), { round: true })}${pct !== null ? ` (${Math.abs(pct)}%)` : ""}</span> vs last month`;
}
function stackBar(w) {
  const parts = Object.entries(w.groups).filter(([, v]) => v > 0);
  const tot = parts.reduce((a, [, v]) => a + v, 0) || 1;
  return `<div class="stack">${parts.map(([k, v]) => `<i style="width:${(v / tot) * 100}%;background:${WGROUPS[k][1]}" title="${WGROUPS[k][0]}"></i>`).join("")}</div>
    <div class="stack-legend">${parts.map(([k, v]) => `<span><i class="dot" style="background:${WGROUPS[k][1]}"></i>${WGROUPS[k][0]} <b>${money(v, { round: true })}</b></span>`).join("")}
    ${w.liabilities ? `<span><i class="dot" style="background:var(--red)"></i>Owed <b class="neg">−${money(w.liabilities, { round: true })}</b></span>` : ""}</div>`;
}
/** Line + area chart that handles negative values (net worth). */
function netChart(el, { labels, values, color = "#22c55e", height = innerWidth < 760 ? 190 : 240, tipTitle = (i) => labels[i] }) {
  const W = Math.max(el.clientWidth || 600, 280), H = height, pad = { l: 56, r: 10, t: 12, b: 28 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const hi = Math.max(0, ...values), lo = Math.min(0, ...values), step = niceMax((hi - lo) / 4 || 100);
  const maxV = Math.max(step, Math.ceil(hi / step) * step), minV = Math.floor(lo / step) * step;
  const x = (i) => pad.l + (iw * i) / Math.max(1, values.length - 1), y = (v) => pad.t + ih - ((v - minV) / (maxV - minV)) * ih;
  let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><defs><linearGradient id="nw" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".35"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>`;
  for (let v = minV; v <= maxV + 1; v += step) svg += `<line class="grid-line" x1="${pad.l}" x2="${W - pad.r}" y1="${y(v)}" y2="${y(v)}"/><text x="${pad.l - 8}" y="${y(v) + 4}" text-anchor="end">${shortMoney(v)}</text>`;
  const pts = values.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  svg += `<polygon points="${x(0)},${y(Math.max(0, minV))} ${pts} ${x(values.length - 1)},${y(Math.max(0, minV))}" fill="url(#nw)"/><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2.4"/>`;
  values.forEach((v, i) => (svg += `<circle cx="${x(i)}" cy="${y(v)}" r="3" fill="#000" stroke="${color}" stroke-width="2"/>`));
  const ls = Math.ceil(labels.length / Math.floor(iw / 44));
  labels.forEach((l, i) => { if (i % ls === 0) svg += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${esc(l)}</text>`; });
  const gw = iw / Math.max(1, values.length - 1);
  values.forEach((_, i) => (svg += `<rect class="hit" data-i="${i}" x="${x(i) - gw / 2}" y="${pad.t}" width="${gw}" height="${ih}"/>`));
  el.innerHTML = svg + "</svg>"; el.style.height = H + "px";
  $$(".hit", el).forEach((r) => {
    r.addEventListener("pointermove", (e) => showTip(e, `<b>${esc(tipTitle(+r.dataset.i))}</b><div><span>Net worth</span><span>${money(values[+r.dataset.i])}</span></div>`));
    r.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && hideTip());
  });
}
function sparkline(values, color = "#22c55e") {
  const W = 300, H = 54, hi = Math.max(...values), lo = Math.min(...values), span = hi - lo || 1;
  const pts = values.map((v, i) => `${(i / Math.max(1, values.length - 1)) * W},${H - 4 - ((v - lo) / span) * (H - 8)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2.2" vector-effect="non-scaling-stroke"/></svg>`;
}
const REPEAT_PRESETS = [["monthly", "Monthly (same day each month)"], ["7", "Every 7 days (weekly)"], ["14", "Every 14 days (bi-weekly)"], ["28", "Every 28 days"], ["custom", "Custom number of days…"]];
function scheduleText(r) {
  if (r.freq === "days") return `Every ${r.every_days} days`;
  return `Monthly on day ${r.day}`;
}
const accById = (id) => S.accounts.find((a) => a.id === id);
const fmtDate = (d) => new Date(d + "T00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

/* ---------------------------------------------------------------- confirm box (no browser pop-ups) */
function ask(msg, yes = "Yes, delete") {
  return new Promise((resolve) => {
    const d = $("#askDialog");
    $("#askMsg").textContent = msg;
    $("#askYes").textContent = yes;
    const done = (v) => { d.close(); resolve(v); };
    $("#askYes").onclick = () => done(true);
    $("#askNo").onclick = () => done(false);
    d.onclose = () => resolve(false);
    d.showModal();
  });
}

/* ---------------------------------------------------------------- tooltip */
const tip = $("#tooltip");
function showTip(e, html) {
  tip.innerHTML = html; tip.hidden = false;
  const r = tip.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY + 14;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 14;
  tip.style.left = x + "px"; tip.style.top = y + "px";
}
const hideTip = () => (tip.hidden = true);
// on a phone a tap shows the tooltip; tapping elsewhere or scrolling hides it
document.addEventListener("pointerdown", (e) => { if (!e.target.closest(".hit, .chart path")) hideTip(); });
window.addEventListener("scroll", hideTip, { passive: true });

/* ---------------------------------------------------------------- charts (SVG) */
function niceMax(v) {
  if (v <= 0) return 100;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

/** Grouped bar chart with optional line. series: [{name,color,values}] */
function barChart(el, { labels, tipLabels, series, line, height = innerWidth < 760 ? 210 : 260 }) {
  const W = Math.max(el.clientWidth || 600, 280), H = height;
  const pad = { l: 52, r: 10, t: 12, b: 28 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const all = series.flatMap((s) => s.values).concat(line ? line.values : []);
  const hi = Math.max(0, ...all), lo = Math.min(0, ...all);
  const stepV = niceMax((hi - lo) / 4 || 100);
  const maxV = Math.max(stepV, Math.ceil(hi / stepV) * stepV), minN = Math.floor(lo / stepV) * stepV;
  const ticks = Math.round((maxV - minN) / stepV);
  const y = (v) => pad.t + ih - ((v - minN) / (maxV - minN)) * ih;
  const n = labels.length, gw = iw / n;
  const bw = Math.min(26, (gw * 0.72) / series.length);
  let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
  for (let i = 0; i <= ticks; i++) {
    const v = minN + stepV * i, yy = y(v);
    svg += `<line class="grid-line" x1="${pad.l}" x2="${W - pad.r}" y1="${yy}" y2="${yy}"/>`;
    svg += `<text x="${pad.l - 8}" y="${yy + 4}" text-anchor="end">${shortMoney(v)}</text>`;
  }
  if (minN < 0) svg += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(0)}" y2="${y(0)}" stroke="#3a4a3e"/>`;
  const step = Math.ceil(n / Math.floor(iw / 44));
  labels.forEach((lb, i) => {
    const gx = pad.l + gw * i, cx = gx + gw / 2;
    const totalW = bw * series.length + 3 * (series.length - 1);
    series.forEach((s, j) => {
      const v = s.values[i] || 0, x = cx - totalW / 2 + j * (bw + 3);
      const h = Math.max(0, y(0) - y(v));
      if (v > 0) svg += `<rect x="${x}" y="${y(v)}" width="${bw}" height="${h}" rx="${Math.min(4, bw / 3)}" fill="${s.color}" opacity=".92"/>`;
    });
    if (i % step === 0) svg += `<text x="${cx}" y="${H - 8}" text-anchor="middle">${esc(lb)}</text>`;
  });
  if (line) {
    const pts = line.values.map((v, i) => `${pad.l + gw * i + gw / 2},${y(v)}`);
    svg += `<polyline points="${pts.join(" ")}" fill="none" stroke="${line.color}" stroke-width="2" stroke-dasharray="4 3"/>`;
    if (n <= 16) line.values.forEach((v, i) => (svg += `<circle cx="${pad.l + gw * i + gw / 2}" cy="${y(v)}" r="3.2" fill="#000" stroke="${line.color}" stroke-width="2"/>`));
  }
  labels.forEach((_, i) => (svg += `<rect class="hit" data-i="${i}" x="${pad.l + gw * i}" y="${pad.t}" width="${gw}" height="${ih}"/>`));
  svg += "</svg>";
  el.innerHTML = svg;
  el.style.height = H + "px";
  $$(".hit", el).forEach((r) => {
    r.addEventListener("pointermove", (e) => {
      const i = +r.dataset.i;
      let h = `<b>${esc((tipLabels || labels)[i])}</b>`;
      series.forEach((s) => (h += `<div><span><i class="dot" style="background:${s.color}"></i> ${s.name}</span><span>${money(s.values[i])}</span></div>`));
      if (line) h += `<div><span>${line.name}</span><span>${money(line.values[i], { plus: true })}</span></div>`;
      showTip(e, h);
    });
    r.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && hideTip());
  });
}

/** Area/line chart for cumulative spending. */
function areaChart(el, { labels, values, color, compare, height = innerWidth < 760 ? 180 : 220 }) {
  const W = Math.max(el.clientWidth || 600, 280), H = height;
  const pad = { l: 52, r: 10, t: 12, b: 28 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const maxV = niceMax(Math.max(1, ...values, compare || 0));
  const x = (i) => pad.l + (iw * i) / Math.max(1, labels.length - 1);
  const y = (v) => pad.t + ih - (v / maxV) * ih;
  let svg = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><defs><linearGradient id="ag${color.slice(1)}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".35"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>`;
  for (let i = 0; i <= 4; i++) {
    const v = (maxV * i) / 4;
    svg += `<line class="grid-line" x1="${pad.l}" x2="${W - pad.r}" y1="${y(v)}" y2="${y(v)}"/><text x="${pad.l - 8}" y="${y(v) + 4}" text-anchor="end">${shortMoney(v)}</text>`;
  }
  if (compare) svg += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(compare)}" y2="${y(compare)}" stroke="${INCOME}" stroke-dasharray="5 4" opacity=".6"/><text x="${W - pad.r}" y="${y(compare) - 6}" text-anchor="end" style="fill:${INCOME}">Income ${shortMoney(compare)}</text>`;
  const pts = values.map((v, i) => `${x(i)},${y(v)}`).join(" ");
  svg += `<polygon points="${x(0)},${y(0)} ${pts} ${x(values.length - 1)},${y(0)}" fill="url(#ag${color.slice(1)})"/>`;
  svg += `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2.2"/>`;
  const step = Math.ceil(labels.length / Math.floor(iw / 34));
  labels.forEach((lb, i) => { if (i % step === 0) svg += `<text x="${x(i)}" y="${H - 8}" text-anchor="middle">${esc(lb)}</text>`; });
  const gw = iw / Math.max(1, labels.length - 1);
  values.forEach((_, i) => (svg += `<rect class="hit" data-i="${i}" x="${x(i) - gw / 2}" y="${pad.t}" width="${gw}" height="${ih}"/>`));
  svg += "</svg>";
  el.innerHTML = svg; el.style.height = H + "px";
  $$(".hit", el).forEach((r) => {
    r.addEventListener("pointermove", (e) => showTip(e, `<b>Day ${labels[+r.dataset.i]}</b><div><span>Spent so far</span><span>${money(values[+r.dataset.i])}</span></div>`));
    r.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && hideTip());
  });
}

/** Donut + legend list. items: [{label, value, color, icon}] */
function donut(el, items, centerTitle) {
  const total = items.reduce((a, b) => a + b.value, 0);
  if (!total) { el.innerHTML = `<div class="empty">Nothing here yet</div>`; return; }
  const R = 80, r = 56, C = 90;
  let a0 = -Math.PI / 2, paths = "";
  items.forEach((it, i) => {
    const frac = it.value / total;
    const a1 = a0 + frac * Math.PI * 2 - (items.length > 1 ? 0.012 : 0);
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const p = (ang, rad) => `${C + rad * Math.cos(ang)},${C + rad * Math.sin(ang)}`;
    const d = frac >= 0.9999
      ? `M${C},${C - R}A${R},${R} 0 1 1 ${C - 0.01},${C - R}L${C - 0.01},${C - r}A${r},${r} 0 1 0 ${C},${C - r}Z`
      : `M${p(a0, R)}A${R},${R} 0 ${large} 1 ${p(a1, R)}L${p(a1, r)}A${r},${r} 0 ${large} 0 ${p(a0, r)}Z`;
    paths += `<path d="${d}" fill="${it.color}" data-i="${i}" style="cursor:pointer"/>`;
    a0 = a0 + frac * Math.PI * 2;
  });
  el.innerHTML = `<div class="donut-wrap"><div class="chart"><svg viewBox="0 0 180 180">${paths}
    <text x="90" y="84" text-anchor="middle" style="font-size:11px">${esc(centerTitle)}</text>
    <text x="90" y="104" text-anchor="middle" style="font-size:17px;font-weight:700;fill:#e6f2e9">${shortMoney(total)}</text></svg></div>
    <div class="donut-list">${items.slice(0, 8).map((it) => `<div><i class="dot" style="background:${it.color}"></i><span class="name">${esc(it.icon || "")} ${esc(it.label)}</span><span class="num">${money(it.value, { round: true })}</span><span class="pct">${Math.round((it.value / total) * 100)}%</span></div>`).join("")}
    ${items.length > 8 ? `<div class="muted">+ ${items.length - 8} more</div>` : ""}</div></div>`;
  $$("path", el).forEach((p) => {
    p.addEventListener("pointermove", (e) => { const it = items[+p.dataset.i]; showTip(e, `<b>${esc(it.icon || "")} ${esc(it.label)}</b><div><span>${Math.round((it.value / total) * 100)}%</span><span>${money(it.value)}</span></div>`); });
    p.addEventListener("pointerleave", (e) => e.pointerType === "mouse" && hideTip());
  });
}

/* ---------------------------------------------------------------- shared pieces */
function kpiCards(t, p, opts = {}) {
  const dIn = pctChange(t.income, p.income), dEx = pctChange(t.expense, p.expense);
  const rate = t.income ? Math.round((t.net / t.income) * 100) : null;
  const delta = (d, goodUp) => d === null ? `<span class="muted">no data last month</span>` :
    `<span class="${(d >= 0) === goodUp ? "pos" : "neg"}">${d >= 0 ? "▲" : "▼"} ${Math.abs(d)}%</span> vs last month`;
  const cards = [];
  if (opts.type !== "expense") cards.push(`<div class="card kpi"><div class="label"><i class="dot" style="background:${INCOME}"></i>Earnings</div><div class="value">${money(t.income)}</div><div class="delta">${delta(dIn, true)}</div></div>`);
  if (opts.type !== "income") cards.push(`<div class="card kpi"><div class="label"><i class="dot" style="background:${EXPENSE}"></i>Expenses</div><div class="value">${money(t.expense)}</div><div class="delta">${delta(dEx, false)}</div></div>`);
  if (!opts.type) cards.push(`<div class="card kpi hero"><div class="label">Difference (left over)</div><div class="value ${t.net >= 0 ? "pos" : "neg"}">${money(t.net, { plus: true })}</div><div class="delta">Last month: ${money(p.net, { plus: true })}</div></div>`);
  if (opts.budget) {
    const left = opts.budget - t.expense;
    cards.push(`<div class="card kpi"><div class="label">Budget left</div><div class="value ${left >= 0 ? "pos" : "neg"}">${money(left)}</div>${progress(t.expense, opts.budget)}</div>`);
  } else if (!opts.type) {
    cards.push(`<div class="card kpi"><div class="label">Savings rate</div><div class="value ${rate === null ? "" : rate >= 0 ? "pos" : "neg"}">${rate === null ? "—" : rate + "%"}</div><div class="delta">${t.count} transactions this month</div></div>`);
  }
  return `<div class="grid kpis">${cards.join("")}</div>`;
}
function progress(spent, budget) {
  const pct = budget ? Math.min(100, (spent / budget) * 100) : 0;
  const cls = spent > budget ? "over" : pct > 80 ? "warn" : "";
  return `<div class="bar ${cls}" style="margin-top:8px"><i style="width:${pct}%"></i></div>`;
}
/* ---------------------------------------------------------------- friends & split bills */
const activeFriends = () => (S.friends || []).filter((f) => !f.archived);
const friendName = (id) => (S.friends || []).find((f) => f.id === +id)?.name || "Friend";
function toCents(str) { const v = parseFloat(String(str ?? "").replace(/[^0-9.\-]/g, "")); return Number.isFinite(v) ? Math.round(Math.abs(v) * 100) : 0; }
const centsStr = (c) => (c / 100).toFixed(2);
const firstName = (n) => String(n || "").split(" ")[0];
/** What a row shows as its amount, and the small line under it for split bills. */
function txAmountCell(t) {
  if (t.type === "settle") return { cls: t.amount_cents > 0 ? "pos" : "muted", text: (t.amount_cents > 0 ? "+" : "−") + money(Math.abs(t.amount_cents)), note: "" };
  if (t.type === "expense" && t.paid_by) return { cls: "", text: "−" + money(t.share_cents ?? t.amount_cents), note: `${esc(firstName(t.paid_by.name))} paid ${money(t.amount_cents)}` };
  const base = { cls: t.type === "income" ? "pos" : t.type === "transfer" ? "muted" : "", text: (t.type === "income" ? "+" : t.type === "transfer" ? "" : "−") + money(t.amount_cents), note: "" };
  if (t.type === "expense" && t.share_cents != null) base.note = `your share ${money(t.share_cents)}`;
  return base;
}
function txTable(items, { showAccount = true } = {}) {
  if (!items.length) return `<div class="empty">No transactions yet. Tap the round <b>＋</b> button to add one.</div>`;
  return `<div class="table-wrap"><table class="tx-table"><thead><tr><th>Date</th><th>Category</th><th>Note</th>${showAccount ? '<th class="hide-sm">Account</th>' : ""}<th class="amt">Amount</th><th class="hide-sm"></th></tr></thead><tbody>
  ${items.map((t) => `<tr class="tx-row" data-edit="${t.id}" tabindex="0" title="Tap to edit">
    <td class="muted td-date">${fmtDate(t.date)}</td>
    <td>${t.type === "settle" ? `<span class="tx-cat"><span class="tx-icon">🤝</span><span>Settle-up <small>${esc((t.splits[0] || {}).name || "")}</small></span></span>` : t.type === "transfer" ? `<span class="tx-cat"><span class="tx-icon">↔</span><span>Transfer <small>${esc(t.account || "?")} → ${esc(t.to_account || "?")}</small></span></span>` : `<span class="tx-cat"><span class="tx-icon">${esc(t.icon || "🏷️")}</span>${t.parent_category ? `<span><small>${esc(t.parent_category)} ›</small> ${esc(t.category)}</span>` : esc(t.category || "Uncategorized")}${t.recurring_id ? ' <span class="pill" title="Added by a recurring rule">🔁</span>' : ""}</span>`}</td>
    <td class="td-note">${esc(t.description)} ${(t.tags || "").split(",").filter(Boolean).map((g) => `<span class="tag">${esc(g)}</span>`).join("")}</td>
    ${showAccount ? `<td class="hide-sm muted">${esc(t.account || "")}</td>` : ""}
    ${(() => { const a = txAmountCell(t); return `<td class="amt ${a.cls}">${a.text}${a.note ? `<small class="split-note">${a.note}</small>` : ""}</td>`; })()}
    <td class="row-actions hide-sm"><span class="icon-btn" aria-hidden="true">✎</span></td></tr>`).join("")}
  </tbody></table></div>`;
}
function bindTxEdits(root, items) {
  $$("[data-edit]", root).forEach((b) => {
    const open = async () => {
      const t = items.find((x) => x.id === +b.dataset.edit);
      if (t.type !== "settle") return openTx(t);
      const who = (t.splits[0] || {}).name || "a friend";
      const inSw = t.splitwise_id && swPushOn() ? " It's also deleted in Splitwise." : "";
      if (!(await ask(`${t.amount_cents > 0 ? `${who} paid you` : `You paid ${who}`} ${money(Math.abs(t.amount_cents))} on ${fmtDate(t.date)}. Delete this settle-up?${inSw}`))) return;
      const r = await api(`/api/transactions/${t.id}`, { method: "DELETE" }); toast(swNote(r, "Deleted")); render();
    };
    b.addEventListener("click", open);
    b.addEventListener("keydown", (e) => e.key === "Enter" && open());
  });
}
function catItems(list, type) {
  return list.filter((c) => c.type === type).map((c) => ({ label: c.name, value: c.total, color: c.color, icon: c.icon }));
}

/* ---------------------------------------------------------------- movable tiles (Dashboard, Net Worth) */
const TILE_DEFAULTS = {
  dashboard: [["kpis", "This month's numbers", "full"], ["wealth", "Total wealth", "full"], ["trend", "Earnings vs expenses", "full"],
    ["donut", "Where the money went", "half"], ["spending", "Spending this month", "half"], ["budgets", "Budgets", "half"],
    ["recent", "Recent transactions", "half"], ["accounts", "Accounts", "half"], ["friends", "Friends & splits", "half"], ["upcoming", "Upcoming bills", "half"], ["goals", "Savings goals", "half"]],
  wealth: [["summary", "Net worth summary", "full"], ["mix", "Wealth at a glance", "full"], ["history", "Net worth history", "half"],
    ["donut", "What you own", "half"], ["assets", "Assets", "full"], ["debts", "Debts", "full"], ["accounts", "Bank accounts & cards", "full"]],
};
const tileEditing = {};
function tileLayout(page) {
  const defs = TILE_DEFAULTS[page];
  let saved = [];
  try { saved = JSON.parse(S.settings[`layout_${page}`] || "[]"); } catch { saved = []; }
  const known = new Map(defs.map(([id, title, size]) => [id, { id, title, size, hidden: false }]));
  const out = [];
  saved.forEach((t) => { const def = known.get(t.id); if (def) { out.push({ ...def, size: t.size === "full" ? "full" : "half", hidden: !!t.hidden }); known.delete(t.id); } });
  return out.concat([...known.values()]); // tiles added in a newer version go at the end
}
async function saveTileLayout(page, layout) {
  const value = JSON.stringify(layout.map(({ id, size, hidden }) => ({ id, size, hidden })));
  S.settings[`layout_${page}`] = value;
  try { await api("/api/settings", { method: "PUT", body: { [`layout_${page}`]: value } }); } catch (err) { toast(err.message); }
}
function renderTiles(el, page, parts) {
  const editing = !!tileEditing[page];
  const layout = tileLayout(page).filter((t) => parts[t.id] && (editing || !t.hidden));
  const bar = (t, i) => `<div class="tile-bar"><span class="grip tile-grip" title="Hold and drag to move">⠿</span><b>${esc(t.title)}</b><span class="grow"></span>
      <button class="icon-btn t-up" ${i === 0 ? "disabled" : ""} title="Move up" aria-label="Move up">↑</button>
      <button class="icon-btn t-down" ${i === layout.length - 1 ? "disabled" : ""} title="Move down" aria-label="Move down">↓</button>
      <button class="icon-btn t-size hide-sm" title="${t.size === "full" ? "Make half width" : "Make full width"}" aria-label="Change width">${t.size === "full" ? "⇥⇤" : "⇤⇥"}</button>
      <button class="icon-btn t-hide" title="${t.hidden ? "Show this tile" : "Hide this tile"}" aria-label="${t.hidden ? "Show" : "Hide"}">${t.hidden ? "🙈" : "👁"}</button></div>`;
  el.innerHTML = `<div class="tiles-toolbar">${editing
      ? `<span class="muted grow">Drag tiles by <span class="grip">⠿</span> or use the arrows. 👁 hides a tile.</span><button class="btn small" data-t="reset">Reset</button><button class="btn small primary" data-t="done">Done</button>`
      : `<span class="grow"></span><button class="btn small ghost" data-t="edit">✎ Arrange</button>`}</div>
    <div class="tiles ${editing ? "editing" : ""}">${layout.map((t, i) => `<section class="tile ${t.hidden ? "is-hidden" : ""}" data-tile="${t.id}" data-size="${t.size}">${editing ? bar(t, i) : ""}<div class="tile-body">${parts[t.id].html}</div></section>`).join("")}</div>`;
  layout.forEach((t) => { if (!t.hidden || !editing) parts[t.id].after?.($(`[data-tile="${t.id}"]`, el)); });
  $("[data-t=edit]", el)?.addEventListener("click", () => { tileEditing[page] = true; render(); });
  $("[data-t=done]", el)?.addEventListener("click", () => { tileEditing[page] = false; render(); toast("Layout saved"); });
  $("[data-t=reset]", el)?.addEventListener("click", async () => { if (await ask("Put every tile back where it started?")) { await saveTileLayout(page, []); S.settings[`layout_${page}`] = "[]"; render(); } });
  if (!editing) return;
  const full = tileLayout(page);
  const update = async (fn) => { fn(full); await saveTileLayout(page, full); render(); };
  $$(".tile", el).forEach((tile) => {
    const id = tile.dataset.tile, idx = () => full.findIndex((t) => t.id === id);
    const step = (dir) => update((L) => {
      const vis = L.filter((t) => parts[t.id]); const i = vis.findIndex((t) => t.id === id), j = i + dir;
      if (j < 0 || j >= vis.length) return;
      const a = L.indexOf(vis[i]), b = L.indexOf(vis[j]); [L[a], L[b]] = [L[b], L[a]];
    });
    $(".t-up", tile).addEventListener("click", () => step(-1));
    $(".t-down", tile).addEventListener("click", () => step(1));
    $(".t-size", tile).addEventListener("click", () => update((L) => { const t = L[idx()]; t.size = t.size === "full" ? "half" : "full"; }));
    $(".t-hide", tile).addEventListener("click", () => update((L) => { const t = L[idx()]; t.hidden = !t.hidden; }));
    // drag to move (finger or mouse): the tile floats under the pointer while an empty slot
    // shows where it will land. The held tile is never moved in the page until you let go,
    // so the browser keeps tracking the finger.
    const grip = $(".tile-grip", tile), grid = $(".tiles", el);
    let drag = null;
    const onMove = (e) => {
      if (!drag) return;
      drag.y = e.clientY;
      tile.style.left = e.clientX - drag.dx + "px"; tile.style.top = e.clientY - drag.dy + "px";
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest(".tile");
      if (!over || over === tile || over.parentNode !== grid) return;
      const r = over.getBoundingClientRect(), oneCol = innerWidth < 1100 || over.dataset.size === "full" || tile.dataset.size === "full";
      const before = oneCol ? e.clientY < r.top + r.height / 2 : e.clientX < r.left + r.width / 2;
      const key = over.dataset.tile + before;
      if (key === drag.last) return; drag.last = key;
      grid.insertBefore(drag.ph, before ? over : over.nextSibling);
    };
    const onEnd = async () => {
      if (!drag) return;
      const { ph, timer } = drag; drag = null; clearInterval(timer);
      removeEventListener("pointermove", onMove); removeEventListener("pointerup", onEnd); removeEventListener("pointercancel", onEnd);
      grid.insertBefore(tile, ph); ph.remove();
      tile.removeAttribute("style"); tile.classList.remove("tile-dragging"); grid.classList.remove("is-dragging");
      const order = $$(".tile", grid).map((t) => t.dataset.tile);
      const L = [...order.map((o) => full.find((t) => t.id === o)), ...full.filter((t) => !order.includes(t.id))];
      await saveTileLayout(page, L); render();
    };
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      const r = tile.getBoundingClientRect();
      const ph = document.createElement("div");
      ph.className = "tile tile-ph"; ph.dataset.size = tile.dataset.size; ph.style.height = r.height + "px";
      grid.insertBefore(ph, tile);
      Object.assign(tile.style, { position: "fixed", left: r.left + "px", top: r.top + "px", width: r.width + "px", zIndex: 60, pointerEvents: "none" });
      tile.classList.add("tile-dragging"); grid.classList.add("is-dragging");
      drag = { ph, dx: e.clientX - r.left, dy: e.clientY - r.top, y: e.clientY, last: null,
        timer: setInterval(() => { if (!drag) return; const top = $(".topbar").getBoundingClientRect().bottom + 60, bottom = innerHeight - (innerWidth < 760 ? 150 : 60); if (drag.y < top) scrollBy(0, -16); else if (drag.y > bottom) scrollBy(0, 16); }, 16) };
      addEventListener("pointermove", onMove); addEventListener("pointerup", onEnd); addEventListener("pointercancel", onEnd);
      if (navigator.vibrate) try { navigator.vibrate(10); } catch { /* ignore */ }
    });
  });
}

/* ---------------------------------------------------------------- views */
const V = {};

V.dashboard = async (el) => {
  const d = await api(`/api/dashboard?month=${S.month}`);
  const t = d.totals, w = d.wealth;
  let cum = 0;
  const days = S.month === S.today.slice(0, 7) ? d.daily.slice(0, +S.today.slice(8, 10)) : d.daily;
  const cumul = days.map((x) => (cum += x.expense));
  const legend = `<span class="legend"><span><i class="dot" style="background:${INCOME}"></i>Earnings</span><span><i class="dot" style="background:${EXPENSE}"></i>Expenses</span><span><i class="dot" style="background:${NET}"></i>Difference</span></span>`;
  renderTiles(el, "dashboard", {
    kpis: { html: kpiCards(t, d.previous) },
    wealth: { html: `<div class="card wealth-card"><h3>Total wealth <a href="#wealth">Details</a></h3>
      <div class="wealth-top"><div class="big ${w.net < 0 ? "neg" : ""}">${money(w.net)}</div><div class="sub">${wealthDelta(w)}</div></div>
      <div class="sub">You own ${money(w.assets, { round: true })} · you owe ${money(w.liabilities, { round: true })}</div>
      ${stackBar(w)}${sparkline(w.history.map((h) => h.net))}</div>` },
    trend: { html: `<div class="card"><h3><span data-title>Earnings vs Expenses</span>
        <span class="seg seg-sm" data-range>${TREND_RANGES.map(([k, l]) => `<button type="button" data-r="${k}">${l}</button>`).join("")}</span></h3>
        <div class="trend-meta">${legend}<small class="muted" data-sum></small></div><div class="chart" data-chart></div></div>`,
      after: (tile) => {
        const pick = (r) => { $$("[data-r]", tile).forEach((b) => b.classList.toggle("on", b.dataset.r === r)); loadTrend(tile, r); };
        $$("[data-r]", tile).forEach((b) => b.addEventListener("click", async () => {
          pick(b.dataset.r); S.settings.trend_range = b.dataset.r;
          try { await api("/api/settings", { method: "PUT", body: { trend_range: b.dataset.r } }); } catch { /* not critical */ }
        }));
        pick(S.settings.trend_range || "3y");
      } },
    donut: { html: `<div class="card"><h3>Where the money went</h3><div data-chart></div></div>`,
      after: (tile) => donut($("[data-chart]", tile), catItems(d.by_category, "expense"), "Spent") },
    spending: { html: `<div class="card"><h3>Spending through ${monthName(S.month)}</h3><div class="chart" data-chart></div></div>`,
      after: (tile) => areaChart($("[data-chart]", tile), { labels: d.daily.map((x) => x.day), values: cumul, color: EXPENSE, compare: t.income }) },
    budgets: { html: `<div class="card"><h3>Budgets <a href="#budgets">Manage</a></h3>${d.budgets.length ? d.budgets.map((c) => budgetRow(c, c.spent)).join("") : `<div class="empty">No budgets set. <a href="#budgets">Set one</a></div>`}</div>` },
    recent: { html: `<div class="card"><h3>Recent transactions <a href="#transactions">See all</a></h3><div data-list>${txTable(d.recent, { showAccount: false })}</div></div>`,
      after: (tile) => bindTxEdits(tile, d.recent) },
    accounts: { html: `<div class="card"><h3>Accounts <a href="#accounts">Manage</a></h3>${d.accounts.map((a) => `<div class="list-item"><i class="dot" style="background:${esc(a.color)}"></i><span>${kindIcon(a.kind)}</span><span class="grow">${esc(a.name)}</span>${a.kind === "credit" ? `<b class="num ${a.balance < 0 ? "neg" : "pos"}">${a.balance < 0 ? money(-a.balance) + " owed" : money(a.balance)}</b>` : `<b class="num ${a.balance < 0 ? "neg" : ""}">${money(a.balance)}</b>`}</div>`).join("")}</div>` },
    friends: { html: friendsTile(d.friends) },
    upcoming: { html: `<div class="card"><h3>Upcoming bills this month <a href="#recurring">All</a></h3>${d.upcoming.length ? d.upcoming.map((r) => `<div class="list-item"><span>${esc(r.icon || "🔁")}</span><span class="grow">${esc(r.description || r.category)} <small>· ${fmtDate(r.due)}</small></span><b class="num ${r.type === "income" ? "pos" : ""}">${money(r.amount_cents)}</b></div>`).join("") : `<div class="muted">Nothing else due.</div>`}</div>` },
    goals: { html: `<div class="card"><h3>Savings goals <a href="#goals">Open</a></h3>${d.goals.length ? d.goals.slice(0, 4).map((g) => `<div class="budget-row"><span>${esc(g.icon)} ${esc(g.name)}</span><span class="num">${Math.round((g.saved_cents / g.target_cents) * 100)}%</span>${progress(g.saved_cents, g.target_cents).replace(/ (warn|over)/, "")}</div>`).join("") : `<div class="muted">No goals yet. <a href="#goals">Add one</a></div>`}</div>` },
  });
};

function friendsTile(f) {
  if (!f) return `<div class="card"><h3>Friends &amp; splits</h3><div class="muted">No split bills yet.</div></div>`;
  const people = f.people.map((p) => `<div class="list-item"><span class="avatar sm" style="background:${esc(p.color || "#22c55e")}">${esc(p.name.slice(0, 1).toUpperCase())}</span><span class="grow">${esc(p.name)}</span><b class="num ${p.balance > 0 ? "pos" : "neg"}">${p.balance > 0 ? "owes you " + money(p.balance) : "you owe " + money(-p.balance)}</b></div>`).join("");
  return `<div class="card"><h3>Friends &amp; splits <a href="#friends">Open</a></h3>${f.owed_to_me || f.i_owe
    ? `<div class="split-kpis"><div><small>Friends owe you</small><b class="num pos">${money(f.owed_to_me)}</b></div><div><small>You owe</small><b class="num ${f.i_owe ? "neg" : ""}">${money(f.i_owe)}</b></div></div>${people}`
    : `<div class="muted">Everyone is settled up. To split a bill, turn on <b>Split with friends</b> in the ＋ sheet.</div>`}</div>`;
}

const TREND_RANGES = [["1m", "1M"], ["3m", "3M"], ["6m", "6M"], ["1y", "1Y"], ["3y", "3Y"]];
const TREND_TITLES = { "1m": "this month, by day", "3m": "last 3 months, by week", "6m": "last 6 months", "1y": "last 12 months", "3y": "last 3 years, by quarter" };
async function loadTrend(tile, range) {
  const d = await api(`/api/trend?month=${S.month}&range=${range}`);
  const b = d.buckets, short = { month: "short", day: "numeric" };
  const day = (iso) => new Date(iso + "T00:00");
  const fmt = {
    day: [(x) => String(day(x.start).getDate()), (x) => day(x.start).toLocaleDateString(undefined, { weekday: "short", ...short })],
    week: [(x) => day(x.start).toLocaleDateString(undefined, short), (x) => `${day(x.start).toLocaleDateString(undefined, short)} – ${day(x.end).toLocaleDateString(undefined, short)}`],
    month: [(x) => monthName(x.key, true), (x) => monthName(x.key)],
    quarter: [(x) => `${x.key.slice(5)} '${x.key.slice(2, 4)}`, (x) => `${x.key.slice(5)} ${x.key.slice(0, 4)} (${day(x.start).toLocaleDateString(undefined, { month: "short" })}–${day(x.end).toLocaleDateString(undefined, { month: "short" })})`],
  }[d.unit];
  $("[data-title]", tile).textContent = `Earnings vs Expenses — ${TREND_TITLES[range]}`;
  const inc = b.reduce((a, x) => a + x.income, 0), exp = b.reduce((a, x) => a + x.expense, 0);
  $("[data-sum]", tile).innerHTML = `In ${money(inc, { round: true })} · out ${money(exp, { round: true })} · <span class="${inc - exp >= 0 ? "pos" : "neg"}">${money(inc - exp, { round: true, plus: true })}</span>`;
  barChart($("[data-chart]", tile), {
    labels: b.map(fmt[0]), tipLabels: b.map(fmt[1]),
    series: [{ name: "Earnings", color: INCOME, values: b.map((x) => x.income) }, { name: "Expenses", color: EXPENSE, values: b.map((x) => x.expense) }],
    line: { name: "Difference", color: NET, values: b.map((x) => x.net) },
  });
}

function budgetRow(c, spent) {
  const left = c.budget_cents - spent;
  return `<div class="budget-row"><span>${esc(c.icon || catById(c.parent_id)?.icon || "")} ${esc(catLabel(c))}</span><span class="num">${money(spent, { round: true })} / ${money(c.budget_cents, { round: true })} <small class="${left < 0 ? "neg" : ""}">${left < 0 ? money(-left, { round: true }) + " over" : money(left, { round: true }) + " left"}</small></span>${progress(spent, c.budget_cents)}</div>`;
}

V.transactions = async (el) => {
  const f = V.transactions.f ||= { q: "", type: "", category_id: "", account_id: "", all: false };
  el.innerHTML = `<div class="toolbar">
    <input id="fQ" placeholder="🔍 Search notes…" value="${esc(f.q)}">
    <select id="fType"><option value="">All types</option><option value="expense">Expenses</option><option value="income">Income</option><option value="transfer">Transfers</option><option value="settle">Settle-ups</option></select>
    <select id="fCat"><option value="">All categories</option>${catOptions()}</select>
    <select id="fAcc"><option value="">All accounts</option>${S.accounts.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("")}</select>
    <label style="flex-direction:row;align-items:center;margin:0;gap:6px"><input type="checkbox" id="fAll" ${f.all ? "checked" : ""}> All months</label>
    <span class="grow"></span><span id="fSum" class="muted"></span></div>
    <div class="card" id="txList"></div>`;
  $("#fType").value = f.type; $("#fCat").value = f.category_id; $("#fAcc").value = f.account_id;
  const load = async () => {
    const p = new URLSearchParams({ q: f.q, type: f.type, category_id: f.category_id, account_id: f.account_id });
    if (!f.all) p.set("month", S.month);
    const d = await api(`/api/transactions?${p}`);
    $("#txList").innerHTML = txTable(d.items);
    bindTxEdits($("#txList"), d.items);
    $("#fSum").innerHTML = `${d.items.length} items · <span class="pos">+${money(d.income)}</span> · <span class="neg">−${money(d.expense)}</span>`;
  };
  let tmo;
  $("#fQ").addEventListener("input", (e) => { f.q = e.target.value; clearTimeout(tmo); tmo = setTimeout(load, 250); });
  $("#fType").addEventListener("change", (e) => { f.type = e.target.value; load(); });
  $("#fCat").addEventListener("change", (e) => { f.category_id = e.target.value; load(); });
  $("#fAcc").addEventListener("change", (e) => { f.account_id = e.target.value; load(); });
  $("#fAll").addEventListener("change", (e) => { f.all = e.target.checked; load(); });
  await load();
};

V.budgets = async (el) => {
  const list = await api(`/api/budgets?month=${S.month}`);
  const byId = Object.fromEntries(list.map((c) => [c.id, c]));
  // a sub-category's budget only counts when its main category has none (avoids counting twice)
  const withB = list.filter((c) => c.budget_cents > 0 && !(c.parent_id && byId[c.parent_id]?.budget_cents > 0));
  const totB = withB.reduce((a, c) => a + c.budget_cents, 0), totS = withB.reduce((a, c) => a + c.spent, 0);
  el.innerHTML = `
    <div class="grid kpis"><div class="card kpi"><div class="label">Total budget</div><div class="value">${money(totB)}</div></div>
    <div class="card kpi"><div class="label">Spent in budgeted categories</div><div class="value">${money(totS)}</div>${progress(totS, totB)}</div>
    <div class="card kpi hero"><div class="label">Left to spend</div><div class="value ${totB - totS >= 0 ? "pos" : "neg"}">${money(totB - totS)}</div></div>
    <div class="card kpi"><div class="label">Over budget</div><div class="value ${withB.some((c) => c.spent > c.budget_cents) ? "neg" : "pos"}">${withB.filter((c) => c.spent > c.budget_cents).length}</div><div class="delta">categories</div></div></div>
    <div class="card section-gap"><h3>Monthly budget per category <small>Type an amount and press Enter. 0 = no budget. A main category's budget covers its sub-categories.</small></h3>
    <div class="table-wrap"><table class="budget-table"><thead><tr><th>Category</th><th class="amt">Spent (${monthName(S.month, true)})</th><th style="width:140px">Budget</th><th style="width:30%">Progress</th></tr></thead><tbody>
    ${list.map((c) => `<tr><td><span class="tx-cat" style="${c.parent_id ? "padding-left:28px" : ""}">${c.parent_id ? '<span class="muted">↳</span>' : ""}<span class="tx-icon">${esc(c.icon)}</span>${c.parent_id ? esc(c.name) : `<b>${esc(c.name)}</b>`}</span></td><td class="amt">${money(c.spent)}</td>
      <td><input class="budget-in" data-id="${c.id}" inputmode="decimal" value="${c.budget_cents ? (c.budget_cents / 100).toFixed(0) : ""}" placeholder="—" style="width:110px"></td>
      <td>${c.budget_cents ? progress(c.spent, c.budget_cents) + `<small>${Math.round((c.spent / c.budget_cents) * 100)}%</small>` : '<small>no budget</small>'}</td></tr>`).join("")}
    </tbody></table></div></div>`;
  $$(".budget-in", el).forEach((inp) => {
    const save = async () => { await api(`/api/categories/${inp.dataset.id}`, { method: "PUT", body: { budget: inp.value || 0 } }); await loadMeta(); toast("Budget saved"); render(); };
    inp.addEventListener("keydown", (e) => e.key === "Enter" && save());
    inp.addEventListener("change", save);
  });
};

V.recurring = async (el) => {
  const list = await api("/api/recurring");
  el.innerHTML = `<div class="card"><h3>Add a recurring bill or income <small>It is added automatically when it comes due: monthly, or every 7, 14, 28 or any number of days.</small></h3>
    <form class="inline-form" id="recForm">
      <label>Type<select name="type"><option value="expense">Expense</option><option value="income">Income</option></select></label>
      <label>Amount<input name="amount" inputmode="decimal" required placeholder="0.00" style="width:110px"></label>
      <label>Category<select name="category_id" id="recCat"></select></label>
      <label>Repeats<select name="repeat" id="recRepeat">${REPEAT_PRESETS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
      <label id="recEveryWrap" hidden>Every how many days<input name="every_days" type="number" min="1" max="366" value="14" style="width:90px"></label>
      <label>Account<select name="account_id">${S.accounts.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("")}</select></label>
      <label>Note<input name="description" placeholder="e.g. Rent" required></label>
      <label class="rec-monthly">Day of month<input name="day" type="number" min="1" max="31" value="1" style="width:80px"></label>
      <label class="rec-monthly">Starting month<input name="start_month" type="month" value="${S.month}"></label>
      <label class="rec-days" hidden>First date<input name="start_date" type="date" value="${S.today}"></label>
      <button class="btn primary">Add</button></form></div>
    <div class="card section-gap"><h3>Your recurring items</h3>${list.length ? `<div class="table-wrap"><table class="rec-table"><thead><tr><th>Note</th><th>Category</th><th>Repeats</th><th>Next</th><th class="hide-sm">Account</th><th class="amt">Amount</th><th>Status</th><th></th></tr></thead><tbody>
      ${list.map((r) => `<tr><td>${esc(r.description)}</td><td>${esc(r.icon || catById(catById(r.category_id)?.parent_id)?.icon || "")} ${esc(catLabel(catById(r.category_id)))}</td><td>${scheduleText(r)}</td><td class="muted">${r.next_due ? fmtDate(r.next_due) : "—"}</td><td class="hide-sm muted">${esc(r.account || "")}</td>
      <td class="amt ${r.type === "income" ? "pos" : ""}">${r.type === "income" ? "+" : "−"}${money(r.amount_cents)}</td>
      <td><button class="pill ${r.active ? "on" : ""}" data-toggle="${r.id}" data-active="${r.active}" style="cursor:pointer">${r.active ? "Active" : "Paused"}</button></td>
      <td class="row-actions"><button class="icon-btn" data-del="${r.id}" title="Delete">🗑</button></td></tr>`).join("")}</tbody></table></div>` : `<div class="empty">No recurring items yet. Add rent, phone, Netflix, your salary…</div>`}
      <p class="muted" style="margin-bottom:0">Already-added transactions stay when you pause or delete a rule.</p></div>`;
  const form = $("#recForm");
  const fillCats = () => ($("#recCat").innerHTML = catOptions(form.type.value));
  fillCats(); form.type.addEventListener("change", fillCats);
  const syncRepeat = () => {
    const v = form.repeat.value, days = v !== "monthly";
    $$(".rec-monthly", form).forEach((x) => (x.hidden = days));
    $$(".rec-days", form).forEach((x) => (x.hidden = !days));
    $("#recEveryWrap").hidden = v !== "custom";
    if (days && v !== "custom") form.every_days.value = v;
  };
  form.repeat.addEventListener("change", syncRepeat); syncRepeat();
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(form));
    b.freq = b.repeat === "monthly" ? "monthly" : "days";
    if (b.freq === "monthly") { delete b.every_days; delete b.start_date; } else { delete b.day; delete b.start_month; }
    delete b.repeat;
    try { await api("/api/recurring", { method: "POST", body: b }); toast("Recurring item added"); render(); }
    catch (err) { toast(err.message); }
  });
  $$("[data-toggle]", el).forEach((b) => b.addEventListener("click", async () => { await api(`/api/recurring/${b.dataset.toggle}`, { method: "PUT", body: { active: b.dataset.active === "1" ? 0 : 1 } }); render(); }));
  $$("[data-del]", el).forEach((b) => b.addEventListener("click", async () => { if (await ask("Delete this recurring rule?")) { await api(`/api/recurring/${b.dataset.del}`, { method: "DELETE" }); render(); } }));
};

V.goals = async (el) => {
  const list = await api("/api/goals");
  el.innerHTML = `<div class="card"><h3>New savings goal</h3><form class="inline-form" id="goalForm">
      <label>Icon<input name="icon" value="🎯" maxlength="4" style="width:60px"></label>
      <label>Name<input name="name" required placeholder="e.g. Emergency fund"></label>
      <label>Target<input name="target" inputmode="decimal" required placeholder="5000" style="width:120px"></label>
      <label>Already saved<input name="saved" inputmode="decimal" placeholder="0" style="width:120px"></label>
      <label>Target date<input name="deadline" type="date"></label>
      <button class="btn primary">Add goal</button></form></div>
    <div class="grid goals section-gap">${list.map((g) => {
      const pct = Math.min(100, Math.round((g.saved_cents / g.target_cents) * 100));
      let hint = "";
      if (g.deadline && g.saved_cents < g.target_cents) {
        const months = Math.max(1, Math.round((new Date(g.deadline) - new Date()) / (30.44 * 864e5)));
        hint = `<small>Save ${money((g.target_cents - g.saved_cents) / months, { round: true })}/month to hit it by ${new Date(g.deadline + "T00:00").toLocaleDateString(undefined, { month: "short", year: "numeric" })}</small>`;
      }
      return `<div class="card goal"><h3>${esc(g.icon)} ${esc(g.name)} <span class="pill ${pct >= 100 ? "on" : ""}">${pct}%</span></h3>
        <div class="big">${money(g.saved_cents, { round: true })} <small>of ${money(g.target_cents, { round: true })}</small></div>
        <div class="bar"><i style="width:${pct}%"></i></div><div style="margin-top:8px">${pct >= 100 ? '<small class="pos">Goal reached 🎉</small>' : hint}</div>
        <div class="actions"><input data-amt="${g.id}" inputmode="decimal" placeholder="$" aria-label="Amount" style="width:100px">
        <button class="btn small" data-add="${g.id}">＋ Add</button><button class="btn small" data-sub="${g.id}">− Remove</button>
        <span class="grow"></span><button class="icon-btn" data-delg="${g.id}" title="Delete">🗑</button></div></div>`;
    }).join("") || `<div class="empty card">No goals yet. Try “Emergency fund” or “New GPU”.</div>`}</div>`;
  $("#goalForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/goals", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Goal added"); render(); } catch (err) { toast(err.message); }
  });
  const adjust = async (id, sign) => {
    const g = list.find((x) => x.id === +id), v = parseFloat($(`[data-amt="${id}"]`).value);
    if (!v) return toast("Type an amount first");
    await api(`/api/goals/${id}`, { method: "PUT", body: { saved: Math.max(0, g.saved_cents / 100 + sign * v) } }); render();
  };
  $$("[data-add]", el).forEach((b) => b.addEventListener("click", () => adjust(b.dataset.add, 1)));
  $$("[data-sub]", el).forEach((b) => b.addEventListener("click", () => adjust(b.dataset.sub, -1)));
  $$("[data-delg]", el).forEach((b) => b.addEventListener("click", async () => { if (await ask("Delete this goal?")) { await api(`/api/goals/${b.dataset.delg}`, { method: "DELETE" }); render(); } }));
};

V.reports = async (el) => {
  const year = V.reports.year ||= S.month.slice(0, 4);
  const d = await api(`/api/year?year=${year}`);
  const tot = d.months.reduce((a, m) => ({ income: a.income + m.income, expense: a.expense + m.expense }), { income: 0, expense: 0 });
  const active = d.months.filter((m) => m.income || m.expense).length || 1;
  el.innerHTML = `<div class="year-nav"><button class="btn" id="yPrev">‹ ${+year - 1}</button><b>${year}</b><button class="btn" id="yNext">${+year + 1} ›</button></div>
    ${kpiCards({ ...tot, net: tot.income - tot.expense, count: 0 }, { income: 0, expense: 0, net: 0 }).replace(/<div class="delta">.*?<\/div>/g, "")}
    <div class="grid two section-gap"><div class="card"><h3>Month by month <span class="legend"><span><i class="dot" style="background:${INCOME}"></i>Earnings</span><span><i class="dot" style="background:${EXPENSE}"></i>Expenses</span><span><i class="dot" style="background:${NET}"></i>Difference</span></span></h3><div class="chart" id="yChart"></div></div>
    <div class="card"><h3>Spending by category</h3><div id="yDonut"></div></div></div>
    <div class="card section-gap"><h3>Summary <small>Average per active month: earn ${money(tot.income / active, { round: true })}, spend ${money(tot.expense / active, { round: true })}</small></h3><div class="table-wrap"><table class="year-table"><thead><tr><th>Month</th><th class="amt">Earnings</th><th class="amt">Expenses</th><th class="amt">Difference</th><th class="amt hide-sm">Savings rate</th></tr></thead><tbody>
    ${d.months.map((m) => `<tr><td>${innerWidth < 760 ? monthName(m.month, true) : monthName(m.month)}</td><td class="amt pos">${money(m.income)}</td><td class="amt">${money(m.expense)}</td><td class="amt ${m.net >= 0 ? "pos" : "neg"}">${money(m.net, { plus: true })}</td><td class="amt muted hide-sm">${m.income ? Math.round((m.net / m.income) * 100) + "%" : "—"}</td></tr>`).join("")}
    <tr><td><b>Total</b></td><td class="amt pos">${money(tot.income)}</td><td class="amt">${money(tot.expense)}</td><td class="amt ${tot.income - tot.expense >= 0 ? "pos" : "neg"}">${money(tot.income - tot.expense, { plus: true })}</td><td class="amt hide-sm">${tot.income ? Math.round(((tot.income - tot.expense) / tot.income) * 100) + "%" : "—"}</td></tr>
    </tbody></table></div></div>`;
  barChart($("#yChart"), { labels: d.months.map((m) => monthName(m.month, true)), series: [{ name: "Earnings", color: INCOME, values: d.months.map((m) => m.income) }, { name: "Expenses", color: EXPENSE, values: d.months.map((m) => m.expense) }], line: { name: "Difference", color: NET, values: d.months.map((m) => m.net) } });
  donut($("#yDonut"), catItems(d.categories, "expense"), "Spent");
  $("#yPrev").onclick = () => { V.reports.year = String(+year - 1); render(); };
  $("#yNext").onclick = () => { V.reports.year = String(+year + 1); render(); };
};

V.tab = async (el, id) => {
  const d = await api(`/api/tabs/${id}/data?month=${S.month}`);
  const tab = d.tab, f = tab.filter || {};
  $("#pageTitle").textContent = `${tab.icon || ""} ${tab.name}`;
  const chips = [];
  if (f.type) chips.push(f.type === "expense" ? "Expenses only" : "Income only");
  (f.category_ids || []).forEach((c) => { const x = catById(+c); x && chips.push(`${x.icon} ${catLabel(x)}${subsOf(x.id).length ? " (+ subs)" : ""}`); });
  (f.account_ids || []).forEach((a) => { const x = accById(+a); x && chips.push(x.name); });
  if (f.tag) chips.push(`#${f.tag}`);
  if (f.q) chips.push(`“${f.q}”`);
  const showIncome = f.type !== "expense", showExp = f.type !== "income";
  const series = [];
  if (showIncome) series.push({ name: "Earnings", color: INCOME, values: d.trend.map((x) => x.income) });
  if (showExp) series.push({ name: "Expenses", color: EXPENSE, values: d.trend.map((x) => x.expense) });
  el.innerHTML = `<div class="tab-head"><div class="filters">${chips.map((c) => `<span class="pill on">${esc(c)}</span>`).join("") || '<span class="pill">All transactions</span>'}</div>
      <button class="btn" id="editTab">✎ Edit tab</button></div>
    ${kpiCards(d.totals, d.previous, { type: f.type, budget: tab.budget_cents })}
    <div class="grid two section-gap"><div class="card"><h3>Last 12 months</h3><div class="chart" id="tabChart"></div></div>
    <div class="card"><h3>By category</h3><div id="tabDonut"></div></div></div>
    <div class="card section-gap"><h3>Transactions in ${monthName(S.month)}</h3><div id="tabTx"></div></div>`;
  barChart($("#tabChart"), { labels: d.trend.map((x) => monthName(x.month, true)), series, line: showIncome && showExp ? { name: "Difference", color: NET, values: d.trend.map((x) => x.net) } : null });
  donut($("#tabDonut"), catItems(d.by_category, f.type === "income" ? "income" : "expense"), f.type === "income" ? "Earned" : "Spent");
  $("#tabTx").innerHTML = txTable(d.transactions);
  bindTxEdits($("#tabTx"), d.transactions);
  $("#editTab").onclick = () => openTab(tab);
};

const PALETTE = ["#22c55e", "#4ade80", "#16a34a", "#86efac", "#10b981", "#a3e635", "#059669", "#34d399", "#65a30d", "#6ee7b7"];

V.categories = async (el) => {
  const stats = await api(`/api/category-stats?month=${S.month}`);
  const st = Object.fromEntries(stats.map((c) => [c.id, c]));
  const row = (c, isSub) => `<tr data-id="${c.id}" data-type="${c.type}" class="${isSub ? "sub-row" : "main-row"}">
      <td class="drag-cell"><span class="grip" title="Drag onto a main category to make this a sub-category">⠿</span>${isSub ? '<span class="muted">↳</span>' : ""}</td>
      <td><input class="c-icon" value="${esc(c.icon)}" maxlength="4" aria-label="Icon"></td>
      <td><input class="c-name" value="${esc(c.name)}" aria-label="Name"></td>
      <td><input class="c-color" type="color" value="${esc(c.color || "#22c55e")}" aria-label="Colour"></td>
      <td><select class="c-parent" aria-label="Main category"><option value="">— Main category —</option>${mainCats(c.type).filter((p) => p.id !== c.id).map((p) => `<option value="${p.id}" ${p.id === c.parent_id ? "selected" : ""}>Under ${esc(p.name)}</option>`).join("")}</select></td>
      <td class="amt">${money(isSub ? st[c.id]?.own : st[c.id]?.spent)}</td>
      <td class="row-actions">${isSub ? "" : `<button class="btn small c-addsub" title="Add a sub-category">＋ Sub</button>`}<button class="icon-btn c-del" title="Delete">🗑</button></td></tr>
      ${isSub ? "" : `<tr class="addsub-row" data-for="${c.id}" hidden><td></td><td colspan="6"><form class="inline-form add-sub"><span class="muted">↳ New sub-category of <b>${esc(c.name)}</b>:</span><input name="icon" placeholder="${esc(c.icon || "🏷️")}" maxlength="4" style="width:56px"><input name="name" placeholder="e.g. Gas" required><button class="btn primary small">Add</button><button type="button" class="btn small cancel-sub">Cancel</button></form></td></tr>`}`;
  const table = (type) => `<div class="drop-main" data-type="${type}">⤴ Drag a sub-category here to make it a main category</div><div class="table-wrap"><table class="cat-table"><thead><tr><th></th><th>Icon</th><th>Name</th><th>Colour</th><th>Placement</th><th class="amt">${monthName(S.month, true)}</th><th></th></tr></thead><tbody>
    ${mainCats(type).map((c) => row(c, false) + subsOf(c.id).map((x) => row(x, true)).join("")).join("")}</tbody></table></div>`;
  el.innerHTML = `<div class="card"><h3>Add a category</h3>
      <form class="inline-form" id="addCat">
        <label>Type<select name="type" id="acType"><option value="expense">Expense</option><option value="income">Income</option></select></label>
        <label>Icon<input name="icon" placeholder="🏷️" maxlength="4" style="width:60px"></label>
        <label>Name<input name="name" required placeholder="e.g. Car"></label>
        <label>Colour<input name="color" type="color" value="${PALETTE[S.categories.length % PALETTE.length]}"></label>
        <label>Put it under<select name="parent_id" id="acParent"></select></label>
        <button class="btn primary">Add category</button></form>
      <p class="muted" style="margin:10px 0 0"><b style="color:var(--green-2)">Tip:</b> hold a row's <span class="grip">⠿</span> handle and drag it onto a main category to make it a sub-category (for example drop Gas on <b>Car</b>). Drag a sub-category onto the dashed bar to make it a main category again. Works with your finger too. Charts and budgets add sub-categories into their main category. Edits save as soon as you leave a field.</p></div>
    <div class="card section-gap"><h3>Expense categories <span class="legend">${mainCats("expense").length} main · ${S.categories.filter((c) => c.parent_id && c.type === "expense").length} sub</span></h3>${table("expense")}</div>
    <div class="card section-gap"><h3>Income categories <span class="legend">${mainCats("income").length} main · ${S.categories.filter((c) => c.parent_id && c.type === "income").length} sub</span></h3>${table("income")}</div>`;
  const fillParents = () => ($("#acParent").innerHTML = `<option value="">Nothing (main category)</option>` + mainCats($("#acType").value).map((p) => `<option value="${p.id}">${esc(p.icon)} ${esc(p.name)}</option>`).join(""));
  fillParents(); $("#acType").addEventListener("change", fillParents);
  const refresh = async (msg) => { await loadMeta(); if (msg) toast(msg); render(); };
  $("#addCat").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(e.target));
    if (!b.icon) b.icon = b.parent_id ? catById(+b.parent_id)?.icon || "🏷️" : "🏷️";
    b.sort = 99;
    try { await api("/api/categories", { method: "POST", body: b }); refresh("Category added"); } catch (err) { toast(err.message); }
  });
  $$("tr[data-id]", el).forEach((tr) => {
    const id = +tr.dataset.id;
    $$(".c-icon, .c-name, .c-color", tr).forEach((inp) => inp.addEventListener("change", async () => {
      if (!$(".c-name", tr).value.trim()) return toast("Name can't be empty");
      try { await api(`/api/categories/${id}`, { method: "PUT", body: { icon: $(".c-icon", tr).value, name: $(".c-name", tr).value.trim(), color: $(".c-color", tr).value } }); await loadMeta(); toast("Saved"); } catch (err) { toast(err.message); }
    }));
    $(".c-parent", tr).addEventListener("change", async (e) => {
      try { await api(`/api/categories/${id}`, { method: "PUT", body: { parent_id: e.target.value || null } }); refresh("Moved"); } catch (err) { toast(err.message); render(); }
    });
    $(".c-addsub", tr)?.addEventListener("click", () => { const f = $(`.addsub-row[data-for="${id}"]`, el); f.hidden = false; $("input[name=name]", f).focus(); });
    $(".c-del", tr).addEventListener("click", async () => {
      const c = catById(id), subs = subsOf(id).length, used = st[id]?.uses || 0;
      let msg = `Delete “${c.name}”?`;
      if (used) msg += ` Its ${used} transaction${used > 1 ? "s" : ""} will become “Uncategorized”.`;
      if (subs) msg += ` Its ${subs} sub-categor${subs > 1 ? "ies" : "y"} will become main categories.`;
      if (!(await ask(msg))) return;
      await api(`/api/categories/${id}`, { method: "DELETE" }); refresh("Deleted");
    });
  });
  // drag & drop with finger or mouse: drop a row on a main category to nest it,
  // or on the bar to make it a main category. Hold the ⠿ handle to drag.
  let dragId = null, ghost = null, overEl = null, lastY = 0, scrollTimer = null;
  const clearHi = () => $$(".drop-hi", el).forEach((x) => x.classList.remove("drop-hi"));
  const canDrop = (target) => {
    const d = catById(dragId); if (!d || !target) return false;
    if (target.classList.contains("drop-main")) return !!d.parent_id && target.dataset.type === d.type;
    const t = catById(+target.dataset.id);
    return t && !t.parent_id && t.id !== d.id && t.id !== d.parent_id && t.type === d.type;
  };
  const move = async (parent_id) => {
    const d = catById(dragId);
    if (parent_id && subsOf(d.id).length) return toast(`“${d.name}” has its own sub-categories, so it can't go inside another one`);
    try { await api(`/api/categories/${d.id}`, { method: "PUT", body: { parent_id } }); refresh(parent_id ? `“${d.name}” is now under ${catById(parent_id).name}` : `“${d.name}” is now a main category`); }
    catch (err) { toast(err.message); }
  };
  const findTarget = (x, y) => document.elementFromPoint(x, y)?.closest("tr.main-row, .drop-main");
  // scroll the page when the finger is near the top or bottom (speeds up closer to the edge)
  const autoScroll = () => {
    const top = $(".topbar").getBoundingClientRect().bottom + 70;
    const bottom = innerHeight - (matchMedia("(max-width: 760px)").matches ? 150 : 70);
    if (lastY < top) scrollBy(0, -Math.min(22, 6 + (top - lastY) / 4));
    else if (lastY > bottom) scrollBy(0, Math.min(22, 6 + (lastY - bottom) / 4));
  };
  $$("tr[data-id] .grip", el).forEach((grip) => {
    const tr = grip.closest("tr");
    grip.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      grip.setPointerCapture(e.pointerId);
      dragId = +tr.dataset.id;
      const c = catById(dragId);
      ghost = document.createElement("div");
      ghost.className = "drag-ghost";
      ghost.textContent = `${c.icon || "🏷️"} ${c.name}`;
      document.body.appendChild(ghost);
      ghost.style.left = e.clientX + "px"; ghost.style.top = e.clientY + "px";
      document.documentElement.style.setProperty("--topbar-h", $(".topbar").offsetHeight + "px");
      tr.classList.add("dragging"); el.classList.add("is-dragging");
      lastY = e.clientY; scrollTimer = setInterval(autoScroll, 16);
      if (navigator.vibrate) try { navigator.vibrate(10); } catch { /* ignore */ }
    });
    grip.addEventListener("pointermove", (e) => {
      if (!dragId) return;
      ghost.style.left = e.clientX + "px"; ghost.style.top = e.clientY + "px"; lastY = e.clientY;
      const t = findTarget(e.clientX, e.clientY);
      if (t !== overEl) { clearHi(); overEl = t; if (t && canDrop(t)) t.classList.add("drop-hi"); }
    });
    const end = (e, cancelled) => {
      if (!dragId) return;
      clearInterval(scrollTimer);
      const t = cancelled ? null : findTarget(e.clientX, e.clientY);
      tr.classList.remove("dragging"); el.classList.remove("is-dragging"); clearHi(); ghost?.remove(); ghost = null; overEl = null;
      if (t && canDrop(t)) move(t.classList.contains("drop-main") ? null : +t.dataset.id);
      else if (t && t.dataset.id && +t.dataset.id !== dragId) toast("Drop it on a main category of the same kind");
      dragId = null;
    };
    grip.addEventListener("pointerup", (e) => end(e, false));
    grip.addEventListener("pointercancel", (e) => end(e, true));
  });
  $$(".addsub-row", el).forEach((r) => {
    const pid = +r.dataset.for, f = $("form", r);
    $(".cancel-sub", r).addEventListener("click", () => (r.hidden = true));
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const p = catById(pid);
      try { await api("/api/categories", { method: "POST", body: { name: f.name.value.trim(), icon: f.icon.value || p.icon, color: p.color, type: p.type, parent_id: pid, sort: 99 } }); refresh("Sub-category added"); } catch (err) { toast(err.message); }
    });
  });
};

/* swipe a card left to show its Delete button (touch screens) */
const Swipe = (() => {
  const W = 96; // width of the Delete button
  let openCard = null;
  const set = (card, x, anim) => { card.style.transition = anim ? "transform .2s ease" : "none"; card.style.transform = x ? `translateX(${x}px)` : ""; card.parentElement.classList.toggle("swiped", x < 0); };
  const close = (card) => { if (card) set(card, 0, true); if (openCard === card) openCard = null; };
  document.addEventListener("pointerdown", (e) => { if (openCard && !openCard.parentElement.contains(e.target)) close(openCard); }, true);
  return {
    close,
    attach(card) {
      let sx = 0, sy = 0, x0 = 0, dx = 0, mode = null, id = null;
      card.addEventListener("pointerdown", (e) => {
        if (e.pointerType === "mouse" || e.target.closest("input, select, textarea, button, summary, details[open] *")) return;
        id = e.pointerId; sx = e.clientX; sy = e.clientY; mode = null; dx = 0;
        x0 = openCard === card ? -W : 0;
      });
      card.addEventListener("pointermove", (e) => {
        if (e.pointerId !== id) return;
        const mx = e.clientX - sx, my = e.clientY - sy;
        if (!mode) {
          if (Math.abs(mx) < 8 && Math.abs(my) < 8) return;
          mode = Math.abs(mx) > Math.abs(my) * 1.3 ? "x" : "y";
          if (mode === "x") { card.setPointerCapture(id); if (openCard && openCard !== card) close(openCard); }
        }
        if (mode !== "x") return;
        dx = Math.min(0, Math.max(-W - 30, x0 + mx));
        set(card, dx, false);
      });
      const end = (e) => {
        if (e.pointerId !== id) return;
        id = null;
        if (mode !== "x") return;
        if (dx < -W / 2) { set(card, -W, true); openCard = card; } else close(card);
        const eat = (ev) => { ev.preventDefault(); ev.stopPropagation(); };
        card.addEventListener("click", eat, { capture: true, once: true });
        setTimeout(() => card.removeEventListener("click", eat, { capture: true }), 400);
      };
      card.addEventListener("pointerup", end);
      card.addEventListener("pointercancel", end);
    },
  };
})();

V.accounts = async (el) => {
  const list = await api(`/api/account-stats?month=${S.month}`);
  const assets = list.filter((a) => a.kind !== "credit").reduce((s, a) => s + a.balance, 0);
  const owed = list.filter((a) => a.kind === "credit").reduce((s, a) => s + Math.max(0, -a.balance), 0);
  const kindOpts = (sel) => Object.entries(KINDS).map(([k, [ic, l]]) => `<option value="${k}" ${k === sel ? "selected" : ""}>${ic} ${l}</option>`).join("");
  el.innerHTML = `<div class="grid kpis">
      <div class="card kpi"><div class="label">Money you have</div><div class="value">${money(assets)}</div><div class="delta">Bank, savings, cash &amp; investments</div></div>
      <div class="card kpi"><div class="label">Owed on credit cards</div><div class="value ${owed ? "neg" : ""}">${money(owed)}</div><div class="delta">${list.filter((a) => a.kind === "credit").length} card(s)</div></div>
      <div class="card kpi hero"><div class="label">Net worth</div><div class="value ${assets - owed >= 0 ? "pos" : "neg"}">${money(assets - owed)}</div><div class="delta">Have minus owe</div></div>
      <div class="card kpi"><div class="label">Spent in ${monthName(S.month, true)}</div><div class="value">${money(list.reduce((s, a) => s + a.month_out, 0))}</div><div class="delta">across ${list.length} accounts</div></div></div>
    <div class="card section-gap"><h3>Add an account <small>Name it anything: “Visa – travel card”, “TD Chequing”, “Emergency savings”…</small></h3>
      <form class="inline-form" id="addAcc">
        <label>Name<input name="name" required placeholder="e.g. Amex Cobalt"></label>
        <label>Type<select name="kind" id="aaKind">${kindOpts("credit")}</select></label>
        <label id="aaOpenL"><span id="aaOpenT">Amount owed now</span><input name="opening" inputmode="decimal" placeholder="0.00" style="width:130px"></label>
        <label id="aaLimitL">Credit limit<input name="limit" inputmode="decimal" placeholder="optional" style="width:120px"></label>
        <label id="aaDueL">Payment due day<input name="due_day" type="number" min="1" max="31" placeholder="e.g. 23" style="width:100px"></label>
        <label>Colour<input name="color" type="color" value="${PALETTE[list.length % PALETTE.length]}"></label>
        <button class="btn primary">Add account</button></form></div>
    <div class="grid acc-grid section-gap">${list.map((a) => {
      const credit = a.kind === "credit", owe = Math.max(0, -a.balance);
      const util = credit && a.limit_cents ? Math.round((owe / a.limit_cents) * 100) : null;
      return `<div class="swipe-wrap" data-id="${a.id}"><button type="button" class="swipe-del" tabindex="-1" aria-hidden="true">🗑<span>Delete</span></button><div class="card acc-card" data-id="${a.id}">
        <div class="acc-top"><span class="acc-ic" style="border-color:${esc(a.color)}">${kindIcon(a.kind)}</span>
          <input class="a-name" value="${esc(a.name)}" aria-label="Account name">
          <input class="a-color" type="color" value="${esc(a.color || "#22c55e")}" aria-label="Colour"></div>
        <div class="acc-bal"><small>${credit ? "Owed" : "Balance"}</small><b class="${credit ? (owe ? "neg" : "pos") : a.balance < 0 ? "neg" : ""}">${money(credit ? owe : a.balance)}</b>
          ${credit && a.limit_cents ? `<small>${money(a.limit_cents - owe, { round: true })} available of ${money(a.limit_cents, { round: true })}</small>` : ""}
          ${credit ? `<small class="${a.due_day ? "" : "muted"}">${a.due_day ? `🔔 Payment due on the ${ordinal(a.due_day)} of each month` : "No payment due day set (Edit details)"}</small>` : ""}</div>
        ${util !== null ? `<div class="bar ${util > 90 ? "over" : util > 30 ? "warn" : ""}"><i style="width:${Math.min(100, util)}%"></i></div><small class="muted">${util}% of limit used</small>` : ""}
        <div class="acc-month"><span>In ${monthName(S.month, true)}: <b class="pos">+${money(a.month_in, { round: true })}</b></span><span><b>−${money(a.month_out, { round: true })}</b> spent</span></div>
        <details><summary>Edit details</summary>
          <div class="row2" style="margin-top:10px"><label>Type<select class="a-kind">${kindOpts(a.kind)}</select></label>
          <label>${credit ? "Owed when you started" : "Starting balance"}<input class="a-open" inputmode="decimal" value="${((credit ? -a.opening_cents : a.opening_cents) / 100).toFixed(2)}"></label></div>
          <label>Name in Apple Wallet <small>(optional, for Apple Pay)</small><input class="a-wallet" value="${esc(a.wallet_name || "")}" placeholder="e.g. TD Aeroplan Visa"></label>
          ${credit ? `<div class="row2"><label>Credit limit<input class="a-limit" inputmode="decimal" value="${a.limit_cents ? (a.limit_cents / 100).toFixed(0) : ""}" placeholder="optional"></label>
            <label>Payment due day<input class="a-due" type="number" min="1" max="31" value="${a.due_day || ""}" placeholder="e.g. 23"></label></div>` : ""}
          <div class="dlg-foot"><button class="btn small a-del danger" type="button">Delete account</button><span class="grow"></span><button class="btn small a-save primary" type="button">Save</button></div></details>
        <div class="acc-foot"><a href="#transactions" class="a-tx">View transactions →</a><small class="muted">${a.uses} transactions</small></div></div></div>`;
    }).join("")}</div>
    <p class="muted swipe-hint">Tip: on a phone, swipe an account to the left to delete it.</p>`;
  const syncKind = () => { const c = $("#aaKind").value === "credit"; $("#aaLimitL").hidden = !c; $("#aaDueL").hidden = !c; $("#aaOpenT").textContent = c ? "Amount owed now" : "Current balance"; };
  $("#aaKind").addEventListener("change", syncKind); syncKind();
  $("#addAcc").addEventListener("submit", async (e) => {
    e.preventDefault();
    const b = Object.fromEntries(new FormData(e.target));
    const open = parseFloat(b.opening) || 0;
    b.opening = b.kind === "credit" ? -Math.abs(open) : open;
    b.opening_cents = Math.round(b.opening * 100); delete b.opening;
    if (b.kind !== "credit") { delete b.limit; delete b.due_day; } else b.due_day = b.due_day || 0;
    try { await api("/api/accounts", { method: "POST", body: b }); await loadMeta(); toast("Account added"); render(); } catch (err) { toast(err.message); }
  });
  $$(".acc-card", el).forEach((card) => {
    const id = +card.dataset.id, a = list.find((x) => x.id === id);
    const quick = async (body) => { try { await api(`/api/accounts/${id}`, { method: "PUT", body }); await loadMeta(); toast("Saved"); } catch (err) { toast(err.message); } };
    $(".a-name", card).addEventListener("change", (e) => e.target.value.trim() ? quick({ name: e.target.value.trim() }) : toast("Name can't be empty"));
    $(".a-color", card).addEventListener("change", (e) => quick({ color: e.target.value }).then(render));
    $(".a-save", card).addEventListener("click", async () => {
      const kind = $(".a-kind", card).value, open = parseFloat($(".a-open", card).value) || 0;
      const body = { kind, opening_cents: Math.round((a.kind === "credit" ? -Math.abs(open) : open) * 100) };
      if ($(".a-limit", card)) body.limit = $(".a-limit", card).value || 0;
      if ($(".a-due", card)) body.due_day = $(".a-due", card).value || 0;
      body.wallet_name = $(".a-wallet", card).value.trim();
      await quick(body); render();
    });
    const del = async () => {
      if (!(await ask(`Delete “${a.name}”?${a.uses ? ` Its ${a.uses} transactions are kept but will have no account.` : ""}`, "Delete"))) { Swipe.close(card); return; }
      try { await api(`/api/accounts/${id}`, { method: "DELETE" }); await loadMeta(); toast("Deleted"); render(); } catch (err) { toast(err.message); }
    };
    $(".a-del", card).addEventListener("click", del);
    $(".swipe-del", card.parentElement).addEventListener("click", del);
    Swipe.attach(card);
    $(".a-tx", card).addEventListener("click", () => { V.transactions.f = { q: "", type: "", category_id: "", account_id: String(id), all: false }; });
  });
};

V.wealth = async (el) => {
  const d = await api(`/api/wealth?month=${S.month}`);
  const assets = d.holdings.filter((h) => !isDebt(h.kind)), debts = d.holdings.filter((h) => isDebt(h.kind));
  const card = (h) => {
    const k = HKINDS[h.kind] || HKINDS.other, debt = isDebt(h.kind), byQty = h.quantity && h.unit_price_cents;
    const gain = !debt && h.cost_cents ? h.value_cents - h.cost_cents : null;
    return `<div class="card hold-card ${debt ? "debt" : ""}" data-id="${h.id}">
      <div class="acc-top"><span class="acc-ic" style="border-color:${h.kind === "gold" ? "#eab308" : "var(--green-dim)"}">${k[0]}</span><b style="flex:1">${esc(h.name)}</b><button class="icon-btn h-edit" title="Edit">✎</button></div>
      <div class="acc-bal"><small>${debt ? "Still owed" : "Worth now"}</small><b class="${debt ? "neg" : h.kind === "gold" ? "gold" : ""}">${money(h.value_cents)}</b></div>
      ${byQty ? `<div class="detail">${+h.quantity} ${esc(h.unit)} × ${money(h.unit_price_cents)} per ${esc(h.unit)}</div>` : ""}
      ${gain !== null ? `<div class="detail">Put in ${money(h.cost_cents, { round: true })} · <span class="${gain >= 0 ? "pos" : "neg"}">${gain >= 0 ? "+" : "−"}${money(Math.abs(gain), { round: true })} (${Math.round((gain / h.cost_cents) * 1000) / 10}%)</span></div>` : ""}
      ${h.note ? `<div class="detail">${esc(h.note)}</div>` : ""}
      <div class="upd"><input class="h-new" inputmode="decimal" placeholder="${byQty ? `New price per ${esc(h.unit)}` : debt ? "New balance owed" : "New value"}"><button class="btn small primary h-upd">Update</button></div>
      <small class="muted">Updated ${h.updated_at ? fmtDate(h.updated_at) : "—"}</small></div>`;
  };
  renderTiles(el, "wealth", {
    summary: { html: `<div class="grid kpis">
      <div class="card kpi hero"><div class="label">Net worth</div><div class="value ${d.net < 0 ? "neg" : "pos"}">${money(d.net)}</div><div class="delta">${wealthDelta(d)}</div></div>
      <div class="card kpi"><div class="label">Everything you own</div><div class="value">${money(d.assets)}</div><div class="delta">Accounts + assets</div></div>
      <div class="card kpi"><div class="label">Everything you owe</div><div class="value ${d.liabilities ? "neg" : ""}">${money(d.liabilities)}</div><div class="delta">Cards ${money(d.debts.cards, { round: true })} · loans ${money(d.debts.loans, { round: true })}</div></div>
      <div class="card kpi"><div class="label">Gold</div><div class="value gold">${money(d.groups.gold)}</div><div class="delta">${assets.filter((h) => h.kind === "gold").map((h) => `${+h.quantity || ""} ${esc(h.unit || "")}`).join(" + ") || "none yet"}</div></div></div>` },
    mix: { html: `<div class="card"><h3>Your wealth at a glance</h3>${stackBar(d)}</div>` },
    history: { html: `<div class="card"><h3>Net worth — last 12 months <small>end of each month</small></h3><div class="chart" data-chart></div></div>`,
      after: (tile) => netChart($("[data-chart]", tile), { labels: d.history.map((h) => monthName(h.month, true)), values: d.history.map((h) => h.net), tipTitle: (i) => monthName(d.history[i].month) }) },
    donut: { html: `<div class="card"><h3>What you own</h3><div data-chart></div></div>`,
      after: (tile) => donut($("[data-chart]", tile), Object.entries(d.groups).filter(([, v]) => v > 0).map(([k, v]) => ({ label: WGROUPS[k][0], value: v, color: WGROUPS[k][1] })), "You own") },
    assets: { html: `<div class="card"><h3>Assets <small>Gold, stocks, property… update the value whenever you check it</small></h3>
      <div class="grid hold-grid">${assets.map(card).join("")}<button class="card add-tile" data-add="gold">＋ Add an asset<br><small>gold, stocks, property…</small></button></div></div>` },
    debts: { html: `<div class="card"><h3>Debts <small>Loans and mortgages (credit cards come from your accounts)</small></h3>
      <div class="grid hold-grid">${debts.map(card).join("")}<button class="card add-tile" data-add="loan">＋ Add a loan or debt</button></div></div>` },
    accounts: { html: `<div class="card"><h3>Bank accounts &amp; cards <a href="#accounts">Manage</a></h3>
      ${d.accounts.map((a) => `<div class="list-item"><span>${kindIcon(a.kind)}</span><span class="grow">${esc(a.name)}</span>${a.kind === "credit" ? `<b class="num ${a.balance < 0 ? "neg" : ""}">${a.balance < 0 ? "−" + money(-a.balance) + " owed" : money(a.balance)}</b>` : `<b class="num">${money(a.balance)}</b>`}</div>`).join("")}</div>` },
  });
  $$("[data-add]", el).forEach((b) => b.addEventListener("click", () => openHolding(null, b.dataset.add)));
  $$(".hold-card", el).forEach((c) => {
    const h = d.holdings.find((x) => x.id === +c.dataset.id);
    $(".h-edit", c).addEventListener("click", () => openHolding(h));
    const upd = async () => {
      const v = $(".h-new", c).value.trim(); if (!v) return toast("Type the new amount first");
      const body = h.quantity && h.unit_price_cents ? { unit_price: v } : { value: v };
      try { await api(`/api/holdings/${h.id}/value`, { method: "POST", body }); toast("Updated"); render(); } catch (err) { toast(err.message); }
    };
    $(".h-upd", c).addEventListener("click", upd);
    $(".h-new", c).addEventListener("keydown", (e) => e.key === "Enter" && upd());
  });
};

V.friends = async (el) => {
  const d = await api("/api/friends");
  S.friends = d.friends.map(({ id, name, color, archived, splitwise_id }) => ({ id, name, color, archived, splitwise_id }));
  const active = d.friends.filter((f) => !f.archived), archived = d.friends.filter((f) => f.archived);
  const sw = S.settings.splitwise_connected === "1";
  const row = (f) => `<div class="list-item friend-row" data-friend="${f.id}" tabindex="0">
      <span class="avatar" style="background:${esc(f.color || "#22c55e")}">${esc(f.name.slice(0, 1).toUpperCase())}</span>
      <span class="grow"><b>${esc(f.name)}</b>${f.splitwise_id ? ' <span class="pill">Splitwise</span>' : ""}<br><small>${f.balance > 0 ? "owes you" : f.balance < 0 ? "you owe" : swOther(f) ? `nothing in ${esc(swCur())}` : "settled up"}</small>${swOtherLines(f)}</span>
      <b class="num ${f.balance > 0 ? "pos" : f.balance < 0 ? "neg" : "muted"}">${money(Math.abs(f.balance))}</b>
      ${f.balance ? `<button type="button" class="btn small" data-settle="${f.id}">Settle up</button>` : ""}</div><div class="friend-detail" data-detail="${f.id}" hidden></div>`;
  el.innerHTML = `<div class="grid kpis two">
      <div class="card kpi"><div class="label">Friends owe you</div><div class="value pos">${money(d.owed_to_me)}</div></div>
      <div class="card kpi"><div class="label">You owe friends</div><div class="value ${d.i_owe ? "neg" : ""}">${money(d.i_owe)}</div></div></div>
    <div class="card sw-strip">${sw
      ? `<span class="grow">🔗 Splitwise connected${S.settings.splitwise_last_sync ? ` · synced ${esc(swWhen(S.settings.splitwise_last_sync))}` : ""}${S.settings.splitwise_last_error ? `<br><small class="warn-text">${esc(S.settings.splitwise_last_error)}</small>` : ""}</span><button type="button" class="btn small" id="swSyncNow">Sync now</button>
        <label class="sw-cur">Splitwise currency<select id="swCurrency">${swCurrencyOptions()}</select></label>`
      : `<span class="grow">Use Splitwise? Connect it and your Splitwise bills come in by themselves.</span><a class="btn small" href="#settings" id="swGo">Connect</a>`}</div>
    <div class="card"><h3>Friends</h3>
      ${active.length ? active.map(row).join("") : `<div class="empty">No friends yet. Add one here, or turn on <b>Split with friends</b> when you add an expense.</div>`}
      <form class="inline-form" id="addFriendForm"><input id="newFriendName" placeholder="Friend's name" maxlength="40" required><button class="btn primary">Add friend</button></form>
    </div>
    ${archived.length ? `<details class="card"><summary>Archived friends (${archived.length})</summary>${archived.map(row).join("")}</details>` : ""}
    <p class="muted small-print">Splitting a bill: tap ＋, enter the full amount, turn on <b>Split with friends</b>. Your account goes down by what you paid; only your share counts as spending.</p>`;
  $("#swGo")?.addEventListener("click", () => { S.scrollTo = "swCard"; });
  $("#swSyncNow")?.addEventListener("click", (e) => swSync(e.target));
  $("#swCurrency")?.addEventListener("change", async (e) => {
    const v = e.target.value;
    try { await api("/api/settings", { method: "PUT", body: { splitwise_currency: v } }); } catch (err) { return toast(err.message); }
    S.settings.splitwise_currency = v;
    e.target.disabled = true;
    try { await api("/api/splitwise/sync", { method: "POST" }); } catch { /* balances refresh on the next sync */ }
    await loadMeta(); render();
    toast(`Splitwise now uses ${v || S.settings.splitwise_account_currency || "your Splitwise currency"}. Balances updated. To change a bill already sent, open it and tap Save.`);
  });
  $("#addFriendForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try { await api("/api/friends", { method: "POST", body: { name: $("#newFriendName").value, color: PALETTE[d.friends.length % PALETTE.length] } }); toast("Friend added"); render(); }
    catch (err) { toast(err.message); }
  });
  $$("[data-settle]", el).forEach((b) => b.addEventListener("click", (e) => { e.stopPropagation(); openSettle(d.friends.find((f) => f.id === +b.dataset.settle)); }));
  $$(".friend-row", el).forEach((r) => {
    const open = () => toggleFriend(el, d.friends.find((f) => f.id === +r.dataset.friend));
    r.addEventListener("click", open); r.addEventListener("keydown", (e) => e.key === "Enter" && open());
  });
};
async function toggleFriend(el, f) {
  const box = $(`[data-detail="${f.id}"]`, el);
  if (!box.hidden) { box.hidden = true; return; }
  box.hidden = false; box.innerHTML = `<div class="muted">Loading…</div>`;
  const d = await api(`/api/friends/${f.id}`);
  const line = (t) => {
    const their = t.their;
    const what = t.type === "settle" ? (their < 0 ? `${esc(firstName(f.name))} paid you` : `you paid ${esc(firstName(f.name))}`)
      : their > 0 ? `${esc(firstName(f.name))}'s part` : `${esc(firstName(f.name))} paid · your part`;
    return `<div class="list-item hist" data-tx="${t.id}"><span class="muted td-date">${fmtDate(t.date)}</span><span class="grow">${esc(t.description || t.category || "Bill")}<br><small>${what}</small></span><b class="num ${their > 0 ? "pos" : "neg"}">${their > 0 ? "+" : "−"}${money(Math.abs(their))}</b></div>`;
  };
  box.innerHTML = `${d.items.length ? d.items.map(line).join("") : `<div class="muted">Nothing shared yet.</div>`}
    ${f.opening_cents ? `<div class="list-item"><span class="grow"><small>Earlier balance (from Splitwise)</small></span><b class="num">${money(f.opening_cents)}</b></div>` : ""}
    <div class="friend-actions"><button type="button" class="btn small" data-act="rename">Rename</button>
      <button type="button" class="btn small" data-act="archive">${f.archived ? "Unarchive" : "Archive"}</button>
      <button type="button" class="btn small danger" data-act="delete">Delete</button></div>`;
  $$(".hist", box).forEach((r) => r.addEventListener("click", () => { const t = d.items.find((x) => x.id === +r.dataset.tx); if (t && t.type !== "settle") openTx(t); }));
  $("[data-act=rename]", box).addEventListener("click", () => {
    const a = $(".friend-actions", box);
    a.innerHTML = `<form class="inline-form"><input value="${esc(f.name)}" maxlength="40" required><button class="btn small primary">Save</button></form>`;
    const inp = $("input", a); inp.focus(); inp.select();
    $("form", a).addEventListener("submit", async (e) => { e.preventDefault(); await api(`/api/friends/${f.id}`, { method: "PUT", body: { name: inp.value } }); toast("Renamed"); await loadMeta(); render(); });
  });
  $("[data-act=archive]", box).addEventListener("click", async () => { await api(`/api/friends/${f.id}`, { method: "PUT", body: { archived: !f.archived } }); toast(f.archived ? "Back in your list" : "Archived"); await loadMeta(); render(); });
  $("[data-act=delete]", box).addEventListener("click", async () => {
    if (!(await ask(`Delete ${f.name}? What they owe (or you owe them) is forgotten. Your own spending stays as it is.`))) return;
    await api(`/api/friends/${f.id}`, { method: "DELETE" }); toast("Deleted"); await loadMeta(); render();
  });
}
/** The currency Splitwise balances here are in. */
function swCur() { return S.settings.splitwise_currency || S.settings.splitwise_account_currency || "CAD"; }
/** A friend's Splitwise balances in other currencies: {USD: 1200} (positive = they owe you). */
function swOther(f) { try { const o = JSON.parse(f.sw_other || "{}"); return Object.keys(o).length ? o : null; } catch { return null; } }
function swOtherLines(f) {
  const o = swOther(f);
  if (!o) return "";
  return Object.entries(o).map(([c, a]) => `<br><small class="${a > 0 ? "pos" : "neg"}">${a > 0 ? "also owes you" : "you also owe"} ${esc(c)} ${(Math.abs(a) / 100).toFixed(2)}</small>`).join("");
}
const SW_CURRENCIES = [["CAD", "Canadian dollar"], ["USD", "US dollar"], ["EUR", "Euro"], ["GBP", "British pound"], ["INR", "Indian rupee"], ["AUD", "Australian dollar"], ["NZD", "New Zealand dollar"], ["JPY", "Japanese yen"], ["CNY", "Chinese yuan"], ["MXN", "Mexican peso"], ["CHF", "Swiss franc"], ["AED", "UAE dirham"], ["SGD", "Singapore dollar"], ["HKD", "Hong Kong dollar"], ["PHP", "Philippine peso"], ["PKR", "Pakistani rupee"], ["BDT", "Bangladeshi taka"], ["LKR", "Sri Lankan rupee"], ["NPR", "Nepalese rupee"]];
/** Options for the Splitwise currency picker: "same as my Splitwise account" plus common currencies. */
function swCurrencyOptions() {
  const cur = (S.settings.splitwise_currency || "").toUpperCase(), acct = S.settings.splitwise_account_currency || "";
  const list = SW_CURRENCIES.some(([c]) => c === cur) || !cur ? SW_CURRENCIES : [[cur, cur], ...SW_CURRENCIES];
  return `<option value="">Same as Splitwise${acct ? ` (${esc(acct)})` : ""}</option>` +
    list.map(([c, n]) => `<option value="${c}" ${c === cur ? "selected" : ""}>${c} – ${esc(n)}</option>`).join("");
}
function swWhen(iso) { const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }); }
async function swSync(btn) {
  if (btn) { btn.disabled = true; btn.textContent = "Syncing…"; }
  try {
    const r = await api("/api/splitwise/sync", { method: "POST" });
    const parts = [r.sent ? `${r.sent} sent` : "", r.added ? `${r.added} new` : "", r.updated ? `${r.updated} changed` : "", r.removed ? `${r.removed} removed` : ""].filter(Boolean);
    toast(parts.length ? `Splitwise: ${parts.join(", ")}` : "Splitwise: already up to date");
  } catch (err) { toast(err.message); }
  await loadMeta(); render();
}

/* ---------------------------------------------------------------- settle up dialog */
const settleDlg = $("#settleDialog");
let settleFriend = null, settleDir = "in";
function setSettleDir(dir) {
  settleDir = dir;
  $$("#settleDir button").forEach((b) => b.classList.toggle("on", b.dataset.dir === dir));
  $("#settleAccLabel").textContent = dir === "in" ? "Into account" : "From account";
}
$$("#settleDir button").forEach((b) => b.addEventListener("click", () => setSettleDir(b.dataset.dir)));
function openSettle(f) {
  settleFriend = f;
  $("#settleTitle").textContent = `Settle up with ${f.name}`;
  $("#settleInfo").textContent = f.balance > 0 ? `${f.name} owes you ${money(f.balance)}.` : f.balance < 0 ? `You owe ${f.name} ${money(-f.balance)}.` : "You're even.";
  $$("#settleDialog .cur-sym").forEach((x) => (x.textContent = cur()));
  setSettleDir(f.balance < 0 ? "out" : "in");
  $("#settleAmount").value = f.balance ? centsStr(Math.abs(f.balance)) : "";
  $("#settleDate").value = S.today;
  $("#settleAccount").innerHTML = `<option value="">— not tracked —</option>` + S.accounts.map((a) => `<option value="${a.id}">${kindIcon(a.kind)} ${esc(a.name)}</option>`).join("");
  $("#settleAccount").value = localStorageGet("ef-last-account") || S.accounts[0]?.id || "";
  $("#settleNote").value = "";
  settleDlg.showModal();
}
$("#settleForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const amount = toCents($("#settleAmount").value);
  if (!amount) return toast("Enter an amount");
  let r;
  try {
    r = await api(`/api/friends/${settleFriend.id}/settle`, { method: "POST", body: { amount: centsStr(amount), direction: settleDir, account_id: $("#settleAccount").value || null, date: $("#settleDate").value, description: $("#settleNote").value.trim() } });
  } catch (err) { return toast(err.message); }
  settleDlg.close(); toast(swNote(r, "Settled up")); render();
});

V.settings = async (el) => {
  el.innerHTML = `<div class="grid half">
    <div class="card settings-card"><h3>General</h3><label>Currency symbol<input id="setCur" value="${esc(cur())}" maxlength="4" style="width:80px"></label>
      <div class="list-item"><span class="grow">Categories &amp; sub-categories</span><a class="btn" href="#categories">Manage categories</a></div>
      <div class="list-item"><span class="grow">Use it like an app<br><small>iPhone: Share → Add to Home Screen. Android: ⋮ menu → Add to Home screen.</small></span></div>
      ${S.settings.login_on ? `<div class="list-item"><span class="grow">Sign out<br><small>You'll need your username and password to come back in on this device.</small></span><button class="btn" id="signOut">Sign out</button></div>` : ""}</div>
    <div class="card"><h3>Accounts</h3><div class="list-item"><span class="grow">Bank accounts, credit cards, cash…<br><small>${S.accounts.map((a) => esc(a.name)).join(" · ")}</small></span><a class="btn" href="#accounts">Manage accounts</a></div></div>
    <div class="card settings-card" id="applePayCard"><h3>Apple Pay → Easy Finance <small>one-time setup on your iPhone, about 2 minutes</small></h3>
      <p class="muted" style="margin-top:0">After you pay with Apple Pay, your iPhone opens Easy Finance with the expense already filled in. You check it and tap <b>Save</b>.</p>
      <h4 class="ap-h">1 · Create the automation</h4>
      <ol class="steps">
        <li>Open the <b>Shortcuts</b> app → <b>Automation</b> tab → <b>＋</b>.</li>
        <li>Search <b>Wallet</b> and pick <b>When Any Card is tapped</b>. <small>(Older iPhones call it <b>Transaction</b>.)</small></li>
        <li>Leave <b>Any Card</b>, <b>Any Category</b> and <b>Any Merchant</b> as they are. Keep <b>Enabled</b> on and turn <b>Notify</b> off. <small>(Older iPhones: choose <b>Run Immediately</b>, then <b>New Blank Automation</b>.)</small></li>
      </ol>
      <h4 class="ap-h">2 · Add four actions <small>use the Search bar at the bottom</small></h4>
      <ol class="steps">
        <li><b>Text</b>. Tap inside it, then tap the blue <b>Transaction</b> variable under the trigger. Tap the bubble it adds and choose <b>Amount</b>. Type <b>|</b>, add <b>Transaction</b> again and set it to <b>Merchant</b>. Type <b>|</b>, add it once more and set it to <b>Card or Pass</b>.
          <div class="ap-look"><span class="ap-var">Amount</span>|<span class="ap-var">Merchant</span>|<span class="ap-var">Card or Pass</span></div>
          <small>They must be three blue bubbles, not typed words. Older iPhones call the variable <b>Shortcut Input</b>.</small></li>
        <li><b>URL Encode</b>. It picks up the Text from step 1 by itself.</li>
        <li><b>Text</b> again. Paste this address, then tap right after <b>p=</b> and add the blue <b>URL Encoded Text</b> variable (no space):
          <div class="copy-row"><input readonly class="copy-src" id="apLink" value=""><button type="button" class="btn small" data-copy="apLink">Copy</button></div></li>
        <li><b>Open URLs</b>. It should read <b>Open Text</b>. Tap the back arrow to save.</li>
      </ol>
      <div class="ap-check"><b>Finished, it looks like this:</b>
        <div>When Any Card is tapped</div>
        <div>Text: <span class="ap-var">Amount</span>|<span class="ap-var">Merchant</span>|<span class="ap-var">Card or Pass</span></div>
        <div>URL Encode: Text</div>
        <div>Text: <span class="ap-addr"></span><span class="ap-var">URL Encoded Text</span></div>
        <div>Open: Text</div></div>
      <h4 class="ap-h">3 · Match your cards</h4>
      <p class="muted" style="margin-top:0">On the <a href="#accounts">Accounts</a> page, open each card's <b>Edit details</b> and fill in <b>Name in Apple Wallet</b>. One word from the Wallet name is enough, e.g. <b>Cobalt</b> for “American Express Cobalt® Card” or <b>Scene+ Visa</b> for “Scotiabank Scene+ Visa Card”. You find the exact name in the Wallet app by tapping the card.</p>
      <h4 class="ap-h">4 · Test it</h4>
      <p class="muted" style="margin-top:0">Pay for something small with Apple Pay. Easy Finance opens with the amount, the shop and the card already filled in; pick a category and tap <b>Save</b>. If iPhone asks to allow opening the page, choose <b>Always Allow</b>. The ▶ button in Shortcuts can't test it, because there is no payment to read.</p>
      <p class="muted"><b>Away from home?</b> Turn on Tailscale on your phone and use the number address above (not a .homelab name). <b>Login on?</b> Sign in once in Safari with “Keep me signed in”, because the link opens in Safari.</p>
      <button type="button" class="btn" id="apTry">Try it with a sample payment</button></div>
    ${swCard()}
    <div class="card settings-card"><h3>Notifications <small>shown under the 🔔 at the top right</small></h3>
      <div class="list-item"><label class="check grow"><input type="checkbox" data-set="alert_budget_on"> Budget warnings</label>
        <label class="inline-num">at <input type="number" min="1" max="100" data-set="alert_budget_pct" style="width:72px"> % used</label></div>
      <div class="list-item"><label class="check grow"><input type="checkbox" data-set="alert_bills_on"> Upcoming recurring payments</label>
        <label class="inline-num"><input type="number" min="0" max="31" data-set="alert_bill_days" style="width:64px"> days ahead</label></div>
      <div class="list-item"><label class="check grow"><input type="checkbox" data-set="alert_cards_on"> Credit card bill reminders</label>
        <label class="inline-num"><input type="number" min="0" max="31" data-set="alert_card_days" style="width:64px"> days ahead</label></div>
      <small class="muted">Set each card's payment due day on the <a href="#accounts">Accounts</a> page.</small></div>
    <div class="card settings-card"><h3>Your data</h3>
      <div class="list-item"><span class="grow">Export all transactions to CSV (opens in Excel)</span><a class="btn" href="/api/export.csv">Export CSV</a></div>
      <div class="list-item"><span class="grow">Import a CSV<br><small>Columns: date, type, amount, category, account, description, tags. Bank exports work too: negative amounts become expenses.</small></span><label class="btn" style="margin:0;color:var(--text)">Import CSV<input type="file" id="impFile" accept=".csv" hidden></label></div>
      <div class="list-item"><span class="grow">Download a backup<br><small>One .db file with everything: transactions, accounts, categories, net worth, settings.</small></span><a class="btn" href="/api/backup">Download backup</a></div>
      <div class="list-item"><span class="grow">Restore from a backup<br><small>Replaces all current data with the backup. Your current data is saved as a safety copy first.</small></span><label class="btn" style="margin:0;color:var(--text)">Restore backup<input type="file" id="restFile" hidden></label></div>
      <div id="safetyList"></div>
      <div class="list-item"><span class="grow">Keyboard shortcuts<br><small><kbd>N</kbd> add transaction · <kbd>←</kbd> <kbd>→</kbd> change month · <kbd>Esc</kbd> close</small></span></div>
    </div></div>`;
  const ALERT_DEF = { alert_budget_on: "1", alert_budget_pct: "80", alert_bills_on: "1", alert_bill_days: "3", alert_cards_on: "1", alert_card_days: "5" };
  $$("[data-set]", el).forEach((inp) => {
    const k = inp.dataset.set, v = S.settings[k] ?? ALERT_DEF[k];
    if (inp.type === "checkbox") inp.checked = v === "1"; else inp.value = v;
    inp.addEventListener("change", async () => {
      const val = inp.type === "checkbox" ? (inp.checked ? "1" : "0") : String(Math.max(+inp.min, Math.min(+inp.max, parseInt(inp.value, 10) || 0)));
      if (inp.type !== "checkbox") inp.value = val;
      S.settings[k] = val;
      try { await api("/api/settings", { method: "PUT", body: { [k]: val } }); toast("Saved"); Alerts.refresh(); } catch (err) { toast(err.message); }
    });
  });
  // Apple Pay setup: link for this server, copy buttons, sample run
  // the link must point at your server; in the preview (or on this computer) show a placeholder to fill in
  const host = location.hostname;
  const local = /^(localhost|127\.)/.test(host) || /claudeusercontent\.com$|claude\.ai$/.test(host);
  const origin = local ? "http://YOUR-SERVER-IP:8082" : location.origin;
  $("#apLink").value = `${origin}/add?p=`;
  $$(".ap-addr").forEach((e) => { e.textContent = `${origin}/add?p=`; });
  if (!local && !/^\d+\.\d+\.\d+\.\d+$/.test(host)) {
    $("#apLink").closest("li").insertAdjacentHTML("beforeend", `<small class="warn-text">You opened Easy Finance by name (${esc(host)}). For use away from home with Tailscale, change the start to the number address, e.g. http://192.168.1.50:8082</small>`);
  }
  $$(".copy-src", el).forEach((inp) => inp.addEventListener("focus", () => inp.select()));
  $$("[data-copy]", el).forEach((b) => b.addEventListener("click", async () => {
    const inp = $("#" + b.dataset.copy);
    try { await navigator.clipboard.writeText(inp.value); toast("Copied"); }
    catch { inp.focus(); inp.select(); toast("Selected – press and hold to copy"); }
  }));
  $("#apTry").addEventListener("click", () => openFromPayment({ amount: "$54.20", merchant: "PETRO-CANADA #0042", card: S.accounts.find((a) => a.kind === "credit")?.wallet_name || S.accounts.find((a) => a.kind === "credit")?.name || "Visa" }));
  $("#signOut")?.addEventListener("click", async () => {
    if (!(await ask("Sign out of Easy Finance on this device?", "Sign out"))) return;
    try { await fetch("/api/logout", { method: "POST" }); } finally { location.replace("/login"); }
  });
  bindSwCard(el);
  $("#setCur").addEventListener("change", async (e) => { await api("/api/settings", { method: "PUT", body: { currency: e.target.value || "$" } }); await loadMeta(); toast("Saved"); });
  // restore from a backup file
  $("#restFile").addEventListener("change", async (e) => {
    const file = e.target.files[0]; e.target.value = "";
    if (!file) return;
    if (!(await ask(`Replace ALL your current data with “${file.name}”? A safety copy of what you have now is saved first, so you can undo this.`))) return;
    const fd = new FormData(); fd.append("file", file);
    toast("Restoring…");
    try { await api("/api/restore", { method: "POST", body: fd }); toast("Backup restored"); setTimeout(() => location.reload(), 700); }
    catch (err) { toast(err.message); }
  });
  // safety copies made before each restore (newest first): undo a restore
  api("/api/safety-copies").then((list) => {
    if (!list.length) return;
    const when = (n) => {
      const m = n.match(/(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d)/);
      if (!m) return n;
      return new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    };
    $("#safetyList").innerHTML = `<div class="list-item"><span class="grow">Undo a restore<br><small>Your data as it was just before a restore. The newest ${list.length} are kept.</small></span></div>` +
      list.map((c) => `<div class="list-item"><span class="grow"><small>Before restore on</small> ${esc(when(c.name))} <small>· ${(c.bytes / 1024).toFixed(0)} KB</small></span><button class="btn small" data-safety="${esc(c.name)}">Go back to this</button></div>`).join("");
    $$("[data-safety]", el).forEach((b) => b.addEventListener("click", async () => {
      if (!(await ask(`Go back to your data from ${when(b.dataset.safety)}? What you have now is saved as a safety copy too.`))) return;
      try { await api(`/api/safety-copies/${encodeURIComponent(b.dataset.safety)}/restore`, { method: "POST" }); toast("Restored"); setTimeout(() => location.reload(), 700); }
      catch (err) { toast(err.message); }
    }));
  }).catch(() => {});
  $("#impFile").addEventListener("change", async (e) => {
    const fd = new FormData(); fd.append("file", e.target.files[0]);
    try { const r = await api("/api/import", { method: "POST", body: fd }); toast(`Imported ${r.added} · skipped ${r.skipped}`); await loadMeta(); }
    catch (err) { toast(err.message); }
  });
};

function swCard() {
  const on = S.settings.splitwise_connected === "1";
  let last = "";
  try { const r = JSON.parse(S.settings.splitwise_last_result || "null"); if (r) last = ` · ${r.friends} friends`; } catch { /* ignore */ }
  const accOpts = S.accounts.map((a) => `<option value="${a.id}">${kindIcon(a.kind)} ${esc(a.name)}</option>`).join("");
  return `<div class="card settings-card" id="swCard"><h3>Splitwise <small>your Splitwise bills come in by themselves</small></h3>
    ${on ? `<div class="list-item"><span class="grow">🔗 Connected${S.settings.splitwise_user ? ` as <b>${esc(S.settings.splitwise_user)}</b>` : ""}<br><small>${S.settings.splitwise_last_sync ? `Last sync ${esc(swWhen(S.settings.splitwise_last_sync))}${last}` : "Not synced yet"}</small>${S.settings.splitwise_last_error ? `<br><small class="warn-text">${esc(S.settings.splitwise_last_error)}</small>` : ""}</span>
        <button type="button" class="btn small primary" id="swSync">Sync now</button><button type="button" class="btn small" id="swOff">Disconnect</button></div>`
    : `<p class="muted" style="margin-top:0">Get your personal API key from Splitwise (one time, on a computer):</p>
      <ol class="steps"><li>Open <b>secure.splitwise.com/apps</b> and sign in.</li>
        <li>Click <b>Register your application</b>. Name: <i>Easy Finance</i>, Homepage URL: <i>http://localhost</i>. Save.</li>
        <li>Under <b>API keys</b>, click <b>Create API key</b> and copy it into the box below.</li></ol>`}
    <label>${on ? "Change API key <small>(leave empty to keep " + esc(S.settings.splitwise_key_hint) + ")</small>" : "API key"}<input type="password" id="swKey" autocomplete="off" placeholder="${on ? "••••••••" : "Paste your Splitwise API key"}"></label>
    <div class="row2"><label>Bills you paid come out of<select id="swAcc"><option value="">— no account —</option>${accOpts}</select></label>
      <label>Bring in bills from<input type="date" id="swSince"></label></div>
    ${on ? "" : `<button type="button" class="btn primary" id="swConnect">Connect &amp; sync</button>`}
    ${on ? `<label class="check-row"><input type="checkbox" id="swPush" ${S.settings.splitwise_push !== "0" ? "checked" : ""}> <span>Send bills I add here to Splitwise<br><small>Splits and settle-ups with your Splitwise friends go to Splitwise right away. Edits and deletes follow.</small></span></label>` : ""}
    <p class="muted small-print">Each Splitwise bill comes in once: what you paid leaves the account above, only your share counts as spending, and the rest shows on <a href="#friends">Friends</a>. Payments in Splitwise become settle-ups. Edits and deletes in Splitwise follow along. It syncs by itself when you open the app (at most every 15 minutes). Bills you split here with friends marked <span class="pill">Splitwise</span> are sent to Splitwise too. Friends you added only in Easy Finance stay here. Your key stays on your server.</p></div>`;
}
function bindSwCard(el) {
  const acc = $("#swAcc", el), since = $("#swSince", el), key = $("#swKey", el);
  if (!acc) return;
  acc.value = S.settings.splitwise_account_id || S.accounts.find((a) => a.kind === "credit")?.id || "";
  since.value = S.settings.splitwise_since || `${S.today.slice(0, 4)}-01-01`;
  const on = S.settings.splitwise_connected === "1";
  const save = async (body) => { await api("/api/settings", { method: "PUT", body }); Object.assign(S.settings, body); };
  if (on) {
    acc.addEventListener("change", async () => { await save({ splitwise_account_id: acc.value }); toast("Saved. New Splitwise bills use this account."); });
    since.addEventListener("change", async () => { if (!since.value) return; await save({ splitwise_since: since.value }); toast("Saved. The next sync goes back to this date."); });
    key.addEventListener("change", async () => { if (!key.value.trim()) return; await save({ splitwise_key: key.value.trim() }); key.value = ""; toast("Key saved"); swSync($("#swSync", el)); });
    $("#swSync", el).addEventListener("click", (e) => swSync(e.target));
    $("#swPush", el).addEventListener("change", async (e) => { await save({ splitwise_push: e.target.checked ? "1" : "0" }); toast(e.target.checked ? "Bills you add here now go to Splitwise too" : "Bills you add here stay in Easy Finance"); });
    $("#swOff", el).addEventListener("click", async () => {
      if (!(await ask("Disconnect Splitwise? Bills already brought in stay (tagged “splitwise”). New ones stop coming in."))) return;
      await api("/api/splitwise/disconnect", { method: "POST" }); toast("Disconnected"); await loadMeta(); render();
    });
  } else {
    $("#swConnect", el).addEventListener("click", async (e) => {
      if (!key.value.trim()) { key.focus(); return toast("Paste your API key first"); }
      await save({ splitwise_key: key.value.trim(), splitwise_account_id: acc.value, splitwise_since: since.value || `${S.today.slice(0, 4)}-01-01` });
      key.value = "";
      swSync(e.target);
    });
  }
}

/* ---------------------------------------------------------------- quick add dialog */
const txDlg = $("#txDialog");
let txEditing = null, txType = "expense", txCat = null;

const split = { on: false, payer: "", sel: new Map(), shareTouched: false, amtTouched: false };
const txTotal = () => toCents($("#txAmount").value);
function resetSplit(t) {
  split.on = false; split.payer = ""; split.sel = new Map(); split.shareTouched = false; split.amtTouched = false;
  $("#txShare").value = "";
  if (t && t.type === "expense" && (t.share_cents != null || (t.splits || []).length)) {
    split.on = true; split.shareTouched = split.amtTouched = true;
    if (t.paid_by) split.payer = String(t.paid_by.friend_id);
    else (t.splits || []).filter((x) => x.amount_cents > 0).forEach((x) => split.sel.set(x.friend_id, centsStr(x.amount_cents)));
    $("#txShare").value = centsStr(t.share_cents ?? t.amount_cents);
  }
}
function evenSplit() {
  const total = txTotal();
  if (split.payer) { $("#txShare").value = total ? centsStr(Math.round(total / 2)) : ""; return; }
  const n = split.sel.size + 1, each = Math.floor(total / n);
  [...split.sel.keys()].forEach((id) => split.sel.set(id, total ? centsStr(each) : ""));
  $("#txShare").value = total ? centsStr(total - each * (n - 1)) : "";
}
function autoShare() {
  if (split.payer || split.shareTouched) return;
  const theirs = [...split.sel.values()].reduce((a, v) => a + toCents(v), 0);
  $("#txShare").value = centsStr(Math.max(0, txTotal() - theirs));
}
function updateSplitSum() {
  const box = $("#txSplitSum"), total = txTotal(), share = toCents($("#txShare").value);
  if (!split.on || txType !== "expense") return;
  if (split.payer) {
    const who = esc(firstName(friendName(split.payer)));
    box.className = "split-sum" + (share > total ? " bad" : "");
    box.innerHTML = share > total ? `Your share is more than the total.` : `${who} paid ${money(total)} · you owe ${who} <b>${money(share)}</b> · nothing leaves your accounts`;
    return;
  }
  const parts = [...split.sel.entries()].map(([id, v]) => [firstName(friendName(id)), toCents(v)]);
  if (!parts.length) { box.className = "split-sum"; box.textContent = "Pick who you split with."; return; }
  const sum = share + parts.reduce((a, [, c]) => a + c, 0), diff = total - sum;
  box.className = "split-sum" + (diff ? " bad" : "");
  box.innerHTML = diff ? `The shares add up to ${money(sum)}: ${diff > 0 ? money(diff) + " not split yet" : money(-diff) + " too much"}.`
    : `${money(total)} = you <b>${money(share)}</b> + ${parts.map(([n, c]) => `${esc(n)} ${money(c)}`).join(" + ")}`;
}
async function addFriendInline() {
  const inp = $("#txNewFriend"), name = inp.value.trim();
  if (!name) return inp.focus();
  try {
    const r = await api("/api/friends", { method: "POST", body: { name, color: PALETTE[(S.friends || []).length % PALETTE.length] } });
    S.friends = [...(S.friends || []), { id: r.id, name, archived: 0, color: PALETTE[(S.friends || []).length % PALETTE.length] }];
    split.sel.set(r.id, "");
    if (!split.amtTouched) evenSplit(); else autoShare();
    renderSplit();
  } catch (err) { toast(err.message); }
}
function renderSplit() {
  const show = txType === "expense";
  $("#txSplitWrap").hidden = !show;
  $("#txAccount").disabled = false;
  if (!show) return;
  $("#txSplitOn").checked = split.on;
  $("#txSplitBody").hidden = !split.on;
  if (!split.on) { $("#txAccLabel").textContent = "Account"; return; }
  const fr = activeFriends();
  if (split.payer && !fr.some((f) => String(f.id) === split.payer)) split.payer = "";
  $("#txPayer").innerHTML = `<option value="">Me</option>` + fr.map((f) => `<option value="${f.id}">${esc(f.name)}</option>`).join("");
  $("#txPayer").value = split.payer;
  const byFriend = !!split.payer;
  $("#txMineBody").hidden = byFriend;
  $("#txAccount").disabled = byFriend;
  $("#txAccLabel").textContent = byFriend ? "Account (not used)" : "Account";
  $("#txSplitEven").textContent = byFriend ? "Half" : "Split equally";
  if (!byFriend) {
    $("#txFriends").innerHTML = fr.map((f) => `<button type="button" data-f="${f.id}" class="${split.sel.has(f.id) ? "on" : ""}">${esc(f.name)}</button>`).join("") +
      `<span class="chip-add"><input id="txNewFriend" placeholder="New friend…" maxlength="40" aria-label="New friend's name"><button type="button" class="btn small" id="txAddFriend">Add</button></span>`;
    $$("#txFriends [data-f]").forEach((b) => b.addEventListener("click", () => {
      const id = +b.dataset.f;
      if (split.sel.has(id)) split.sel.delete(id); else split.sel.set(id, "");
      if (!split.amtTouched) evenSplit(); else autoShare();
      renderSplit();
    }));
    $("#txAddFriend").addEventListener("click", addFriendInline);
    $("#txNewFriend").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); addFriendInline(); } });
    $("#txSplitRows").innerHTML = [...split.sel.entries()].map(([id, v]) => `<label class="split-row"><span>${esc(friendName(id))} <small>owes you</small></span><input inputmode="decimal" data-amt="${id}" value="${esc(v)}" placeholder="0.00"></label>`).join("");
    $$("#txSplitRows [data-amt]").forEach((inp) => inp.addEventListener("input", () => { split.sel.set(+inp.dataset.amt, inp.value); split.amtTouched = true; autoShare(); updateSplitSum(); }));
  }
  updateSplitSum();
  swHint();
}
function swHint() {
  const el = $("#txSwHint");
  const ids = split.payer ? [+split.payer] : [...split.sel.keys()];
  if (!swPushOn() || !split.on || !ids.length) { el.hidden = true; return; }
  const onSw = (id) => (S.friends || []).find((f) => f.id === id)?.splitwise_id;
  const off = ids.filter((id) => !onSw(id)).map(friendName);
  el.hidden = false;
  el.className = "sw-hint" + (off.length === ids.length ? " off" : "");
  el.textContent = off.length === ids.length
    ? `Stays in Easy Finance only: ${off.join(", ")} ${off.length > 1 ? "aren't" : "isn't"} on Splitwise.`
    : `↗ Also goes to Splitwise${off.length ? ` (without ${off.join(", ")}, not on Splitwise)` : ""}.`;
}
$("#txSplitOn").addEventListener("change", (e) => {
  split.on = e.target.checked;
  if (split.on && !split.amtTouched && !split.shareTouched) evenSplit();
  renderSplit();
});
$("#txPayer").addEventListener("change", (e) => {
  split.payer = e.target.value; split.shareTouched = false;
  swHint();
  if (split.payer) evenSplit(); else if (!split.amtTouched) evenSplit(); else autoShare();
  renderSplit();
});
$("#txShare").addEventListener("input", () => { split.shareTouched = true; updateSplitSum(); });
$("#txSplitEven").addEventListener("click", () => { split.amtTouched = false; split.shareTouched = false; evenSplit(); renderSplit(); });
$("#txAmount").addEventListener("input", () => {
  if (!split.on) return;
  if (split.payer) { if (!split.shareTouched) evenSplit(); }
  else if (!split.amtTouched && !split.shareTouched) { evenSplit(); renderSplit(); return; }
  else autoShare();
  updateSplitSum();
});

function renderTxCats() {
  renderSplit();
  const transfer = txType === "transfer";
  $("#txCats").hidden = transfer; $("#txToWrap").hidden = !transfer;
  $("#txAccLabel").textContent = transfer ? "From account" : "Account";
  if (transfer) { $("#txSubs").hidden = true; $("#txType").className = "seg transfer"; $$("#txType button").forEach((b) => b.classList.toggle("on", b.dataset.type === txType)); return; }
  const list = mainCats(txType);
  const sel = catById(txCat);
  if (!sel || sel.type !== txType) txCat = null;
  const mainId = sel ? sel.parent_id || sel.id : null;
  $("#txCats").innerHTML = list.map((c) => `<button type="button" data-id="${c.id}" class="${c.id === mainId ? "on" : ""}"><span class="ic">${esc(c.icon || "🏷️")}</span>${esc(c.name)}${subsOf(c.id).length ? '<small class="has-sub">▾</small>' : ""}</button>`).join("");
  $$("#txCats button").forEach((b) => b.addEventListener("click", () => { txCat = +b.dataset.id; renderTxCats(); }));
  const subs = mainId ? subsOf(mainId) : [];
  const sr = $("#txSubs");
  sr.hidden = !subs.length;
  sr.innerHTML = subs.length ? `<span class="muted">${esc(catById(mainId).name)}:</span><button type="button" data-id="${mainId}" class="${txCat === mainId ? "on" : ""}">General</button>` +
    subs.map((c) => `<button type="button" data-id="${c.id}" class="${c.id === txCat ? "on" : ""}">${esc(c.icon || "")} ${esc(c.name)}</button>`).join("") : "";
  $$("button", sr).forEach((b) => b.addEventListener("click", () => { txCat = +b.dataset.id; renderTxCats(); }));
  $("#txType").className = "seg " + txType;
  $$("#txType button").forEach((b) => b.classList.toggle("on", b.dataset.type === txType));
}
$$("#txType button").forEach((b) => b.addEventListener("click", () => { txType = b.dataset.type; renderTxCats(); $("#txAmount").focus(); }));

function openTx(t = null) {
  txEditing = t;
  txType = t ? t.type : "expense";
  txCat = t ? t.category_id : null;
  $("#curSym").textContent = cur();
  $("#txAmount").value = t ? (t.amount_cents / 100).toFixed(2) : "";
  const thisMonth = S.today.slice(0, 7) === S.month;
  $("#txDate").value = t ? t.date : thisMonth ? S.today : `${S.month}-01`;
  const accOpts = S.accounts.map((a) => `<option value="${a.id}">${kindIcon(a.kind)} ${esc(a.name)}</option>`).join("");
  $("#txAccount").innerHTML = `<option value="">—</option>` + accOpts;
  $("#txTo").innerHTML = accOpts;
  $("#txTo").value = t?.to_account_id || S.accounts.find((a) => a.kind === "credit")?.id || S.accounts[1]?.id || "";
  $("#txAccount").value = t ? t.account_id || "" : localStorageGet("ef-last-account") || (S.accounts[0]?.id ?? "");
  $("#txDesc").value = t ? t.description : "";
  $("#txTags").value = t ? t.tags : "";
  $("#txDelete").hidden = !t;
  $("#txSaveAnother").hidden = !!t;
  $("#txSource").hidden = true;
  resetSplit(t);
  if (t?.splitwise_id) {
    const note = !swPushOn() ? "changes made in Splitwise will replace edits made here"
      : t.sw_full ? "changes you save here are sent to Splitwise too"
      : "this bill has more people in Splitwise: the description and date are sent from here, but change amounts in Splitwise";
    $("#txSource").innerHTML = `<div><b>In Splitwise</b> <small>· ${note}</small></div>`; $("#txSource").hidden = false;
  }
  renderTxCats();
  txDlg.showModal();
  setTimeout(() => $("#txAmount").focus(), 30);
}
function localStorageGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function localStorageSet(k, v) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

async function saveTx(keepOpen) {
  const amount = $("#txAmount").value.trim();
  if (!amount || !parseFloat(amount.replace(/[^0-9.\-]/g, ""))) { $("#txAmount").focus(); return toast("Enter an amount"); }
  if (txType === "transfer") {
    if (!$("#txAccount").value) return toast("Pick the account the money comes from");
    if ($("#txAccount").value === $("#txTo").value) return toast("Pick two different accounts");
  } else if (!txCat) return toast("Pick a category");
  const body = { type: txType, amount: amount.replace(/[^0-9.\-]/g, ""), category_id: txType === "transfer" ? null : txCat, to_account_id: txType === "transfer" ? $("#txTo").value : null, date: $("#txDate").value, account_id: $("#txAccount").value || null, description: $("#txDesc").value, tags: $("#txTags").value };
  if (txType === "expense" && split.on) {
    const total = toCents(amount), share = toCents($("#txShare").value);
    if (split.payer) {
      if (share > total) return toast("Your share can't be more than the total");
      Object.assign(body, { paid_by: +split.payer, share: centsStr(share), account_id: null });
    } else {
      const parts = [...split.sel.entries()].map(([id, v]) => ({ friend_id: id, amount: centsStr(toCents(v)) })).filter((x) => toCents(x.amount));
      if (!parts.length) return toast("Pick who you split with, or turn Split off");
      const sum = share + parts.reduce((a, x) => a + toCents(x.amount), 0);
      if (sum !== total) return toast(`The shares add up to ${money(sum)}, not ${money(total)}`);
      Object.assign(body, { splits: parts, share: centsStr(share) });
    }
  }
  let r;
  try {
    if (txEditing) r = await api(`/api/transactions/${txEditing.id}`, { method: "PUT", body });
    else r = await api("/api/transactions", { method: "POST", body });
  } catch (e) { return toast(e.message); }
  if (body.account_id) localStorageSet("ef-last-account", body.account_id);
  toast(swNote(r, txEditing ? "Updated" : `${{ income: "Income", expense: "Expense", transfer: "Transfer" }[txType]} added`));
  if (keepOpen) { $("#txAmount").value = ""; $("#txDesc").value = ""; resetSplit(null); renderSplit(); $("#txAmount").focus(); }
  else txDlg.close();
  render();
}
$("#txForm").addEventListener("submit", (e) => { e.preventDefault(); saveTx(false); });
$("#txSaveAnother").addEventListener("click", () => saveTx(true));
$("#txDelete").addEventListener("click", async () => {
  const inSw = txEditing?.splitwise_id && swPushOn();
  if (!txEditing || !(await ask(inSw ? "Delete this transaction? It's also deleted in Splitwise, for everyone in it." : "Delete this transaction?"))) return;
  const r = await api(`/api/transactions/${txEditing.id}`, { method: "DELETE" });
  txDlg.close(); toast(swNote(r, "Deleted")); render();
});

/* ---------------------------------------------------------------- Apple Pay: pre-filled add sheet from a link */
/** "$54.20", "CA$1,234.56", "54,20 $" -> 54.2 */
function parseAmount(str) {
  let s = String(str || "").replace(/[^\d.,]/g, "");
  if (s.includes(",") && s.includes(".")) s = s.lastIndexOf(",") > s.lastIndexOf(".") ? s.replace(/\./g, "").replace(",", ".") : s.replace(/,/g, "");
  else if (s.includes(",")) s = /,\d{1,2}$/.test(s) ? s.replace(",", ".") : s.replace(/,/g, "");
  return Math.abs(parseFloat(s)) || 0;
}
/** Read a payment from the link: /add?p=AMOUNT|MERCHANT|CARD (or ?amount=&merchant=&card=) */
function paymentFromLink(search) {
  const q = new URLSearchParams(search);
  if (q.get("p")) {
    const parts = q.get("p").split("|");
    return { amount: parts[0], merchant: parts.slice(1, -1).join("|") || parts[1] || "", card: parts.length > 2 ? parts[parts.length - 1] : "" };
  }
  return { amount: q.get("amount"), merchant: q.get("merchant") || "", card: q.get("card") || "" };
}
async function openFromPayment(pay) {
  const amount = parseAmount(pay.amount), merchant = (pay.merchant || "").trim(), card = (pay.card || "").trim();
  let sug = {};
  try { sug = await api(`/api/suggest?${new URLSearchParams({ merchant, card, amount: amount || "" })}`); } catch { /* fill in what we have */ }
  openTx();
  txType = "expense";
  if (sug.category_id) txCat = sug.category_id;
  renderTxCats();
  if (amount) $("#txAmount").value = amount.toFixed(2);
  $("#txDesc").value = merchant;
  $("#txTags").value = "apple-pay";
  if (sug.account_id) $("#txAccount").value = sug.account_id;
  const acc = accById(sug.account_id);
  const bits = [`<b>Apple Pay</b>${card ? ` · ${esc(card)}` : ""}${acc ? ` → ${esc(acc.name)}` : card ? ` <small>(no matching account – pick one below)</small>` : ""}`];
  if (sug.last) bits.push(`<small>Last time at this merchant: ${esc(sug.last.category)} (${fmtDate(sug.last.date)})</small>`);
  else if (merchant) bits.push(`<small>New merchant – pick a category. Next time it's remembered.</small>`);
  if (!amount) bits.push(`<small class="warn-text">The amount didn't come through – please type it.</small>`);
  if (sug.duplicate) bits.push(`<small class="warn-text">⚠ You already added ${money(Math.round(amount * 100))} at this merchant today. Save only if it's a second payment.</small>`);
  $("#txSource").innerHTML = bits.map((b) => `<div>${b}</div>`).join("");
  $("#txSource").hidden = false;
  if (!amount) $("#txAmount").focus();
}

/* ---------------------------------------------------------------- asset / debt dialog */
const holdDlg = $("#holdDialog");
let holdEditing = null;
$("#hKind").innerHTML = `<optgroup label="Things you own">${Object.entries(HKINDS).filter(([, v]) => v[2] === "asset").map(([k, v]) => `<option value="${k}">${v[0]} ${v[1]}</option>`).join("")}</optgroup>
  <optgroup label="Things you owe">${Object.entries(HKINDS).filter(([, v]) => v[2] === "debt").map(([k, v]) => `<option value="${k}">${v[0]} ${v[1]}</option>`).join("")}</optgroup>`;
function syncHolding() {
  const kind = $("#hKind").value, debt = isDebt(kind), byQty = $("#hByQty").checked && !debt;
  $("#hByQty").closest("label").hidden = debt;
  $$(".h-qty", holdDlg).forEach((x) => (x.hidden = !byQty));
  $(".h-val", holdDlg).hidden = byQty;
  $(".h-cost", holdDlg).hidden = debt || kind === "property" || kind === "vehicle";
  $("#hValLabel").textContent = debt ? "Balance still owed" : "Current value";
  $("#hUnitName").textContent = $("#hUnit").value;
  $("#holdTitle").textContent = (holdEditing ? "Edit " : "Add ") + (debt ? "a debt" : "an asset");
  const q = parseFloat($("#hQty").value), p = parseFloat($("#hPrice").value);
  $("#hPreview").textContent = byQty && q && p ? `Worth ${money(Math.round(q * p * 100))}` : "";
}
["#hKind", "#hByQty", "#hUnit", "#hQty", "#hPrice"].forEach((id) => $(id).addEventListener("input", syncHolding));
$("#hKind").addEventListener("change", () => { if (!holdEditing) { $("#hByQty").checked = $("#hKind").value === "gold"; if ($("#hKind").value === "stocks") $("#hUnit").value = "shares"; else if ($("#hKind").value === "gold") $("#hUnit").value = "g"; } syncHolding(); });
function openHolding(h = null, kind = "gold") {
  holdEditing = h;
  $("#hKind").value = h ? h.kind : kind;
  $("#hName").value = h?.name || "";
  $("#hByQty").checked = h ? !!(h.quantity && h.unit_price_cents) : kind === "gold";
  $("#hQty").value = h?.quantity || "";
  $("#hUnit").value = h?.unit || (kind === "gold" ? "g" : "shares");
  $("#hPrice").value = h?.unit_price_cents ? (h.unit_price_cents / 100).toFixed(2) : "";
  $("#hValue").value = h ? (h.value_cents / 100).toFixed(2) : "";
  $("#hCost").value = h?.cost_cents ? (h.cost_cents / 100).toFixed(2) : "";
  $("#hNote").value = h?.note || "";
  $("#hName").placeholder = { gold: "e.g. Gold bars", stocks: "e.g. Wealthsimple TFSA", loan: "e.g. Car loan", mortgage: "e.g. Home mortgage" }[kind] || "Name";
  $("#hDelete").hidden = !h;
  syncHolding();
  holdDlg.showModal();
}
$("#holdForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const kind = $("#hKind").value, byQty = $("#hByQty").checked && !isDebt(kind);
  const body = { kind, name: $("#hName").value.trim(), note: $("#hNote").value.trim(), cost: $("#hCost").value || 0 };
  if (byQty) {
    if (!parseFloat($("#hQty").value) || !parseFloat($("#hPrice").value)) return toast("Enter the quantity and the price");
    Object.assign(body, { quantity: $("#hQty").value, unit: $("#hUnit").value, unit_price: $("#hPrice").value });
  } else {
    if ($("#hValue").value === "") return toast("Enter the value");
    Object.assign(body, { quantity: 0, unit: "", unit_price: 0, value: $("#hValue").value });
  }
  try {
    if (holdEditing) await api(`/api/holdings/${holdEditing.id}`, { method: "PUT", body });
    else await api("/api/holdings", { method: "POST", body });
    holdDlg.close(); toast("Saved"); render();
  } catch (err) { toast(err.message); }
});
$("#hDelete").addEventListener("click", async () => {
  if (!holdEditing || !(await ask(`Delete “${holdEditing.name}” and its value history?`))) return;
  await api(`/api/holdings/${holdEditing.id}`, { method: "DELETE" }); holdDlg.close(); toast("Deleted"); render();
});

/* ---------------------------------------------------------------- custom tab dialog */
const tabDlg = $("#tabDialog");
let tabEditing = null, tabSel = { cats: new Set(), accs: new Set() };
function chipToggle(container, items, set) {
  container.innerHTML = items.map((x) => `<button type="button" data-id="${x.id}" class="${set.has(x.id) ? "on" : ""}">${esc(x.label)}</button>`).join("");
  $$("button", container).forEach((b) => b.addEventListener("click", () => { const id = +b.dataset.id; set.has(id) ? set.delete(id) : set.add(id); b.classList.toggle("on"); }));
}
function renderTabCats() {
  const type = $("#tabType").value;
  const list = ["expense", "income"].filter((t) => !type || t === type).flatMap((t) => mainCats(t).flatMap((c) => [c, ...subsOf(c.id)]));
  chipToggle($("#tabCats"), list.map((c) => ({ id: c.id, label: c.parent_id ? `↳ ${c.name}` : `${c.icon} ${c.name}` })), tabSel.cats);
}
$("#tabType").addEventListener("change", renderTabCats);
function openTab(tab = null) {
  tabEditing = tab;
  const f = tab?.filter || {};
  tabSel = { cats: new Set((f.category_ids || []).map(Number)), accs: new Set((f.account_ids || []).map(Number)) };
  $("#tabDlgTitle").textContent = tab ? "Edit tab" : "New tab";
  $("#tabName").value = tab?.name || "";
  $("#tabIcon").value = tab?.icon || "📁";
  $("#tabType").value = f.type || "";
  $("#tabBudget").value = tab?.budget_cents ? (tab.budget_cents / 100).toFixed(0) : "";
  $("#tabTag").value = f.tag || "";
  $("#tabQ").value = f.q || "";
  $("#tabDelete").hidden = !tab;
  renderTabCats();
  chipToggle($("#tabAccs"), S.accounts.map((a) => ({ id: a.id, label: a.name })), tabSel.accs);
  tabDlg.showModal();
}
$("#addTabBtn").addEventListener("click", () => openTab());
$("#tabForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const type = $("#tabType").value;
  const validCats = [...tabSel.cats].filter((id) => !type || catById(id)?.type === type);
  const body = { name: $("#tabName").value.trim(), icon: $("#tabIcon").value || "📁", budget: $("#tabBudget").value || 0,
    filter: { type, category_ids: validCats, account_ids: [...tabSel.accs], tag: $("#tabTag").value.trim(), q: $("#tabQ").value.trim() } };
  try {
    let id = tabEditing?.id;
    if (tabEditing) await api(`/api/tabs/${id}`, { method: "PUT", body });
    else id = (await api("/api/tabs", { method: "POST", body })).id;
    tabDlg.close(); await loadMeta(); location.hash = `#tab-${id}`; render(); toast("Tab saved");
  } catch (err) { toast(err.message); }
});
$("#tabDelete").addEventListener("click", async () => {
  if (!tabEditing || !(await ask(`Delete the “${tabEditing.name}” tab? (Transactions are not deleted.)`))) return;
  await api(`/api/tabs/${tabEditing.id}`, { method: "DELETE" });
  tabDlg.close(); await loadMeta(); location.hash = "#dashboard";
});

$$("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));
$$("dialog").forEach((d) => d.addEventListener("click", (e) => { if (e.target === d) d.close(); }));

/* ---------------------------------------------------------------- shell */
async function loadMeta() {
  const b = await api("/api/bootstrap");
  Object.assign(S, b);
  $("#tabNav").innerHTML = S.tabs.map((t) => `<a href="#tab-${t.id}" data-view="tab-${t.id}"><span>${esc(t.icon || "📁")}</span>${esc(t.name)}</a>`).join("") ||
    `<a href="#" id="firstTab" class="muted"><span>＋</span>Create your first tab</a>`;
  $("#firstTab")?.addEventListener("click", (e) => { e.preventDefault(); openTab(); });
  markNav();
}
const TITLES = { dashboard: "Dashboard", transactions: "Transactions", budgets: "Budgets", categories: "Categories", accounts: "Accounts", friends: "Friends & Splits", wealth: "Net Worth", recurring: "Recurring", goals: "Savings Goals", reports: "Yearly Report", settings: "Settings" };
function parseRoute() {
  const h = location.hash.replace(/^#\/?/, "");
  const m = h.match(/^tab-(\d+)$/);
  if (m) { S.route = "tab"; S.routeArg = m[1]; return; }
  S.route = V[h] && h !== "tab" ? h : "dashboard"; S.routeArg = null;
}
function markNav() {
  const key = S.route === "tab" ? `tab-${S.routeArg}` : S.route;
  $$("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === key));
}
let renderSeq = 0;
async function render() {
  parseRoute(); markNav(); hideTip();
  const seq = ++renderSeq;
  $("#pageTitle").textContent = TITLES[S.route] || "";
  $("#monthLabel").textContent = innerWidth < 760 ? (() => { const [y, m] = S.month.split("-").map(Number); return new Date(y, m - 1, 1).toLocaleString(undefined, { month: "short", year: "numeric" }); })() : monthName(S.month);
  $("#monthPicker").style.visibility = ["recurring", "goals", "reports", "settings", "friends"].includes(S.route) ? "hidden" : "visible";
  const el = document.createElement("div");
  const view = $("#view");
  // swap in the new page right away (so lookups by id only ever find the new page),
  // keeping the old height to avoid the page jumping while it loads
  view.style.minHeight = view.offsetHeight + "px";
  view.replaceChildren(el);
  try {
    await V[S.route](el, S.routeArg);
    if (seq !== renderSeq) return;
    if (S.scrollTo && $("#" + S.scrollTo)) { $("#" + S.scrollTo).scrollIntoView({ block: "start" }); S.scrollTo = null; }
  } catch (e) {
    if (seq === renderSeq) view.innerHTML = `<div class="card empty">Something went wrong: ${esc(e.message)}</div>`;
  }
  view.style.minHeight = "";
  Alerts.refresh();
}

$("#prevMonth").onclick = () => { S.month = shiftMonth(S.month, -1); render(); };
$("#nextMonth").onclick = () => { S.month = shiftMonth(S.month, 1); render(); };
/* ---------------------------------------------------------------- notifications (bell, top right) */
const Alerts = (() => {
  let items = [];
  const dlg = $("#alertDialog"), badge = $("#bellBadge");
  const TYPE = { budget: "Budget", bill: "Upcoming payment", card: "Credit card bill" };
  const draw = () => {
    badge.hidden = !items.length;
    badge.textContent = items.length > 9 ? "9+" : items.length;
    $("#bellBtn").classList.toggle("has-alerts", items.length > 0);
    $("#bellBtn").setAttribute("aria-label", items.length ? `Notifications: ${items.length}` : "Notifications");
    $("#alertsClear").hidden = !items.length;
    $("#alertList").innerHTML = items.length ? items.map((a) => `<div class="alert-item ${a.level}" data-id="${esc(a.id)}" data-link="${esc(a.link)}" tabindex="0">
        <span class="alert-ic">${esc(a.icon)}</span>
        <div class="alert-text"><small>${TYPE[a.type] || ""}</small><b>${esc(a.title)}</b><span>${esc(a.body)}</span></div>
        <button class="icon-btn alert-x" title="Dismiss" aria-label="Dismiss">✕</button></div>`).join("")
      : `<div class="empty"><div style="font-size:34px">✓</div>You're all caught up.<br><small>Budget warnings, upcoming payments and card bills show up here.</small></div>`;
    $$(".alert-item", dlg).forEach((it) => {
      const go = () => { dlg.close(); location.hash = it.dataset.link; };
      it.addEventListener("click", (e) => { if (!e.target.closest(".alert-x")) go(); });
      it.addEventListener("keydown", (e) => e.key === "Enter" && go());
      $(".alert-x", it).addEventListener("click", () => dismiss([it.dataset.id]));
    });
  };
  const refresh = async () => { try { items = await api("/api/alerts"); draw(); } catch { /* offline: keep the last list */ } };
  const dismiss = async (ids) => {
    items = items.filter((a) => !ids.includes(a.id)); draw();
    try { await api("/api/alerts/dismiss", { method: "POST", body: { ids } }); } catch (err) { toast(err.message); }
  };
  $("#bellBtn").addEventListener("click", () => { draw(); dlg.showModal(); refresh(); });
  $("#alertsClear").addEventListener("click", () => dismiss(items.map((a) => a.id)));
  $("#alertsSettings").addEventListener("click", () => dlg.close());
  setInterval(refresh, 5 * 60 * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  return { refresh };
})();

/* ---------------------------------------------------------------- round ＋ button: fixed, tap to add */
(() => {
  const fab = $("#fab");
  try { localStorage.removeItem("ef-fab-pos"); } catch { /* old drag position from v0.3 */ }
  fab.addEventListener("click", () => openTx());
})();

/* ---------------------------------------------------------------- side menu (desktop) / More drawer (phone) */
const sidebar = $("#sidebar"), scrim = $("#scrim");
const setDrawer = (open) => { sidebar.classList.toggle("open", open); scrim.hidden = !open; };
$("#menuBtn").onclick = () => setDrawer(!sidebar.classList.contains("open"));
$("#moreBtn").onclick = () => setDrawer(!sidebar.classList.contains("open"));
scrim.addEventListener("click", () => setDrawer(false));
sidebar.addEventListener("click", (e) => { if (e.target.closest("a")) setDrawer(false); });
window.addEventListener("hashchange", render);
let rsz, lastW = innerWidth; window.addEventListener("resize", () => { if (innerWidth === lastW) return; lastW = innerWidth; clearTimeout(rsz); rsz = setTimeout(render, 200); });
document.addEventListener("keydown", (e) => {
  if ($("dialog[open]") || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "n" || e.key === "N") { e.preventDefault(); openTx(); }
  if (e.key === "ArrowLeft") $("#prevMonth").click();
  if (e.key === "ArrowRight") $("#nextMonth").click();
});

(async () => {
  // opened from the iPhone Apple Pay automation: /add?p=AMOUNT|MERCHANT|CARD
  const incoming = /\/add\/?$/.test(location.pathname) ? paymentFromLink(location.search) : null;
  if (incoming) history.replaceState(null, "", "/#dashboard");
  try { await loadMeta(); S.month = S.today.slice(0, 7); } catch (e) { /* render shows error */ }
  await render();
  if (incoming) openFromPayment(incoming);
})();
