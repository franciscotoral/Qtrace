/* QTrace demo – vanilla JS single-page front end. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const view = $("#view");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDT = (s) => (s ? s.slice(0, 19).replace("T", " ") : "");
const fmtD = (s) => (s ? s.slice(0, 10) : "");

let USER = "quality";
try { USER = localStorage.getItem("qtrace-user") || "quality"; } catch (e) {}
let META = null;
let SESSION = null;
let routeController = null;
if (!["quality", "inspector", "engineer"].includes(USER)) USER = "quality";

/* ---------------- API ---------------- */
async function api(path, opts = {}) {
  const headers = Object.assign({ "X-Demo-User": USER, "X-QTrace-Request": "1" }, opts.headers || {});
  let body = opts.body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
  const method = opts.method || (body ? "POST" : "GET");
  const signal = method === "GET" ? routeController?.signal : undefined;
  const r = await fetch(path, { method, headers, body, signal });
  let data = null;
  try { data = await r.json(); } catch (e) {}
  if (signal?.aborted) throw new DOMException("Navigation superseded", "AbortError");
  if (!r.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map(x => x.msg || String(x)).join("; ") : detail ? [detail.message, ...(detail.errors || [])].join("\n") : `Error ${r.status}`;
    throw new Error(message);
  }
  const next = r.headers.get("X-Next-Offset");
  if (next && Array.isArray(data)) { const url=new URL(path,location.origin);url.searchParams.set("offset",next);data.push(...await api(url.pathname+url.search)); }
  return data;
}

function toast(msg, err) {
  const t = $("#toast");
  t.textContent = msg; t.className = "toast" + (err ? " err" : ""); t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), err ? 6000 : 3500);
}

/* ---------------- labels ---------------- */
const STATUS = {
  open: ["Open", "Öppen"], contained: ["Contained", "Begränsad"], dispositioned: ["Disposition approved", "Beslut fattat"],
  action: ["Corrective action", "Korrigerande åtgärd"], closed: ["Closed", "Stängd"],
};
const STEPS = ["open", "contained", "dispositioned", "action", "closed"];
const ITEM_STATE = {
  passed: "Released", pending: "Ready to inspect", reinspect: "Ready for re-inspection",
  awaiting_action: "Awaiting corrective work", awaiting_disposition: "Awaiting engineering disposition", blocked: "Blocked",
};
const PT = { H: "Hold point", W: "Witness point", R: "Review" };
const SRC = { inspection: "Inspection", rig_data: "Rig data", audit: "Audit" };
const DISPOSITION = { rework: "Rework to drawing", repair: "Repair per approved method", use_as_is: "Use as is (justified)", reject: "Reject / replace", other: "Other" };
// File picker with English labels (the native control follows the browser language)
function filePick(id, accept, extra = "") {
  return `<span class="file-pick"><input id="${id}" type="file" accept="${accept}" ${extra}><label class="btn sm" for="${id}">Choose file</label><span class="small muted" data-file-name="${id}">No file selected</span></span>`;
}
document.addEventListener("change", (e) => {
  const t = e.target;
  if (!(t instanceof HTMLInputElement) || t.type !== "file") return;
  const out = document.querySelector(`[data-file-name="${t.id}"]`);
  if (out) out.textContent = t.files && t.files.length ? t.files[0].name : "No file selected";
});
const chip = (st) => `<span class="chip c-${st}">${esc(STATUS[st][0])}</span>`;
const sev = (s) => `<span class="chip c-${s}">${esc(s)}</span>`;
const pt = (p) => `<span class="pt pt-${p}" title="${esc(PT[p])}">${p}</span>`;
const pbar = (v, done) => `<div class="bar-p${done ? " done" : ""}" role="img" aria-label="${v}%"><span style="width:${v}%"></span></div>`;

/* ---------------- user switch ---------------- */
function paintUser() {
  document.querySelectorAll(".who button").forEach((b) => b.classList.toggle("on", b.dataset.user === USER));
}
document.querySelectorAll(".who button").forEach((b) =>
  b.addEventListener("click", () => {
    USER = b.dataset.user;
    try { localStorage.setItem("qtrace-user", USER); } catch (e) {}
    paintUser();
    const u = META && META.users[USER];
    if (u) toast(`Now acting as ${u.name} – ${u.role}`);
    route();
  })
);

$("#reset").addEventListener("click", async () => {
  const b = $("#reset");
  if (b.dataset.armed !== "1") { b.dataset.armed = "1"; b.textContent = "Click again to reset all data"; setTimeout(() => { b.dataset.armed = ""; b.textContent = "Reset demo data"; }, 4000); return; }
  try { await api("/api/demo/reset", { method: "POST" }); toast("Demo data reset"); b.dataset.armed = ""; b.textContent = "Reset demo data"; location.hash = "#/dashboard"; route(); }
  catch (e) { toast(e.message, true); }
});

/* ---------------- router ---------------- */
const routes = [
  [/^#\/registers$/, registersView, "registers"],
  [/^#\/dashboard$/, dashboard, "dashboard"],
  [/^#\/elements$/, elements, "elements"],
  [/^#\/element\/(\d+)$/, element, "elements"],
  [/^#\/ncrs$/, ncrs, "ncrs"],
  [/^#\/ncr\/(\d+)$/, ncr, "ncrs"],
  [/^#\/requirements$/, requirements, "requirements"],
  [/^#\/req\/(\d+)$/, req, "requirements"],
  [/^#\/rig$/, rig, "rig"],
  [/^#\/monitoring$/, monitoring, "monitoring"],
  [/^#\/device\/([a-z0-9._-]+)$/, deviceDetail, "monitoring"],
  [/^#\/device\/([a-z0-9._-]+)\/session\/(\d+)$/, deviceDetail, "monitoring"],
  [/^#\/log$/, logView, "log"],
];
async function route() {
  if (SESSION?.mode === "authenticated" && !SESSION.user) return showLogin();
  routeController?.abort();
  const controller = routeController = new AbortController();
  const h = location.hash || "#/dashboard";
  for (const [re, fn, nav] of routes) {
    const m = h.match(re);
    if (m) {
      document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === nav));
      $("#page-label").textContent = {dashboard:"Overview",elements:"Elements & inspections",ncrs:"Non-conformities",requirements:"Requirements",rig:"Production data",monitoring:"Field monitoring",log:"Activity & audit",registers:"Project setup"}[nav];
      view.setAttribute("aria-busy", "true");
      view.inert = true;
      delete view.dataset.route;
      try {
        await fn(...m.slice(1));
        if (controller.signal.aborted) return;
        enhanceTables();
        view.dataset.route = h;
      } catch (e) {
        if (controller.signal.aborted) return;
        view.innerHTML = `<div class="callout bad"><b>Could not load this page.</b><span>${esc(e.message)}</span></div>`;
      } finally {
        if (!controller.signal.aborted) {
          view.removeAttribute("aria-busy");
          view.inert = false;
          view.focus({preventScroll:true});
        }
      }
      return;
    }
  }
  location.hash = "#/dashboard";
}
window.addEventListener("hashchange", () => { route(); window.scrollTo(0, 0); });

/* ---------------- dashboard ---------------- */
async function dashboard() {
  const [d, ncrList, devices] = await Promise.all([api("/api/dashboard"), api("/api/ncrs"), api("/api/devices").catch(() => null)]);
  const k = d.kpi;
  const readyCount = Number(k.handover_ready) || 0;
  const elementCount = Number(k.elements) || 0;
  const readyPct = elementCount ? Math.min(100, Math.max(0, Math.round(readyCount / elementCount * 100))) : 0;
  const activeDevices = devices?.filter((device) => device.status === "active") || [];
  const onlineCount = activeDevices.filter((device) => device.session?.status === "online").length;
  const staleCount = activeDevices.filter((device) => ["stale", "shutdown"].includes(device.session?.status)).length;
  const latestDevice = activeDevices.find((device) => device.session?.status === "online") || activeDevices[0];
  const weeks = d.weeks;
  const max = Math.max(2, ...weeks.map((w) => Math.max(w.raised, w.closed)));
  const W = 560, H = 170, pad = 26, bw = (W - pad * 2) / weeks.length;
  const y = (v) => H - 22 - (v / max) * (H - 40);
  let bars = "";
  for (let v = 0; v <= max; v += Math.ceil(max / 4)) bars += `<line x1="${pad}" x2="${W - 6}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${pad - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  weeks.forEach((w, i) => {
    const x = pad + i * bw + bw * 0.18, b = bw * 0.3;
    bars += `<rect x="${x}" y="${y(w.raised)}" width="${b}" height="${y(0) - y(w.raised)}" rx="2" fill="var(--bad)"><title>${w.week}: ${w.raised} raised</title></rect>`;
    bars += `<rect x="${x + b + 2}" y="${y(w.closed)}" width="${b}" height="${y(0) - y(w.closed)}" rx="2" fill="var(--ok)"><title>${w.week}: ${w.closed} closed</title></rect>`;
    bars += `<text x="${x + b}" y="${H - 6}" text-anchor="middle">${w.week}</text>`;
  });
  const pipeCol = { open: "bad", contained: "signal", dispositioned: "info", action: "spruce", closed: "ok" };
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Civil infrastructure · quality status</span><h1>Quality dashboard</h1></div>
    <span class="muted small mono">${esc(META.today)}</span></div>
  <section class="quality-intro" aria-label="Quality workflow">
    <span class="eyebrow">Connected quality management</span>
    <p>From controlled requirements to inspection evidence, NCR decisions and traceable handover. Values below come from this demo workspace (synthetic data).</p>
  </section>
  <nav class="quality-flow" aria-label="Explore the quality lifecycle">
    <a class="quality-stage" href="#/elements"><span class="quality-index">01 · ASSETS</span><strong>Infrastructure elements</strong><span>Bridge · Tunnel · Foundation</span></a>
    <a class="quality-stage" href="#/requirements"><span class="quality-index">02 · CONTROL</span><strong>Inspection & evidence</strong><span>Requirements · ITP · Tests</span></a>
    <a class="quality-stage" href="#/ncrs"><span class="quality-index">03 · DECISIONS</span><strong>NCR & corrective action</strong><span>Containment · Disposition · Closure</span></a>
    <a class="quality-stage" href="#/elements"><span class="quality-index">04 · DELIVERY</span><strong>Quality traceability</strong><span>Approval · Handover · Audit trail</span></a>
  </nav>
  ${renderActionBoard(ncrList)}
  <div class="kpis">
    <a class="kpi ${k.open_ncrs ? "warn" : ""}" href="#/ncrs"><span class="v">${k.open_ncrs}</span><span class="l">Open NCRs · ${k.major_open} major</span></a>
    <a class="kpi ${k.overdue ? "bad" : ""}" href="#/ncrs"><span class="v">${k.overdue}</span><span class="l">Overdue NCRs</span></a>
    <div class="kpi"><span class="v">${k.avg_close_days ?? "–"}<small style="font-size:14px"> d</small></span><span class="l">Avg. time to close</span></div>
    <div class="kpi ${k.hold_waiting ? "warn" : ""}"><span class="v">${k.hold_waiting}</span><span class="l">Hold points awaiting release</span></div>
    <div class="kpi" title="First-ever inspection per element and activity, first inspected in the last 30 days"><span class="v">${k.first_time_pass_pct ?? "–"}<small style="font-size:14px">%</small></span><span class="l">First attempt passed · 30 days</span></div>
    <div class="kpi"><span class="v">${k.handover_ready}/${k.elements}</span><span class="l">Elements ready for handover</span></div>
    <a class="kpi ${k.kc_ok_pct !== null && k.kc_ok_pct < 100 ? "warn" : ""}" href="#/rig"><span class="v">${k.kc_ok_pct ?? "–"}<small style="font-size:14px">%</small></span><span class="l">KC columns in tolerance (${k.kc_total})</span></a>
  </div>
  <div class="grid g2 quality-insights">
    <section class="panel">
      <div class="panel-h"><h2>Handover readiness</h2><a href="#/elements" class="small">View elements →</a></div>
      <div class="readiness-layout">
        <div class="readiness-donut" role="img" aria-label="${readyPct}% of elements ready for handover" style="--readiness:${readyPct}%"><span>${readyPct}%</span></div>
        <div class="readiness-details"><strong>${readyCount} of ${elementCount} elements</strong>
          <span class="muted">Meet the system's handover-ready conditions, including accepted inspections, linked evidence and no active NCR restrictions.</span></div>
      </div>
    </section>
    <section class="panel">
      <div class="panel-h"><h2>Technical monitoring</h2><a href="#/monitoring" class="small">Devices & sessions →</a></div>
      ${devices ? `<div class="monitor-overview">
        <div class="monitor-stat"><strong>${activeDevices.length}</strong><span>Active devices</span></div>
        <div class="monitor-stat"><strong>${onlineCount}</strong><span>Reporting</span></div>
        <div class="monitor-stat"><strong>${staleCount}</strong><span>Stale / shutdown</span></div>
      </div>
      ${latestDevice ? `<div class="monitor-sample"><span><a href="#/device/${encodeURIComponent(latestDevice.id)}">${esc(latestDevice.name)}</a> · ${esc(latestDevice.id)}</span><span>${latestDevice.session?.volts == null ? "No voltage" : `${Number(latestDevice.session.volts).toFixed(2)} V`} · ${latestDevice.session?.readings ?? 0} readings</span></div>` : '<p class="empty">No active devices. Register equipment in Field monitoring.</p>'}
      <p class="small muted">Equipment-health telemetry is separate from engineering acceptance evidence.</p>` : '<p class="empty">Device summary unavailable. Open monitoring to retry.</p>'}
    </section>
  </div>
  <div class="grid g2">
    <section class="panel">
      <div class="panel-h"><h2>NCRs raised vs closed per week</h2><div class="legend"><span><i style="background:var(--bad)"></i>Raised</span><span><i style="background:var(--ok)"></i>Closed</span></div></div>
      <div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="NCRs raised and closed per week">${bars}</svg></div>
      <div class="pipe">${STEPS.map((s) => `<div style="background:var(--${pipeCol[s]}-soft, var(--sunk));color:var(--${pipeCol[s] === "signal" ? "signal-ink" : pipeCol[s]})"><b>${d.by_status[s] || 0}</b><span>${esc(STATUS[s][0])}</span></div>`).join("")}</div>
    </section>
    <section class="panel">
      <div class="panel-h"><h2>Hold points waiting</h2></div>
      ${d.hold_waiting.length ? `<div class="stack">${d.hold_waiting.map((h) => `<a class="mini" href="#/element/${h.element_id}"><span class="row" style="justify-content:space-between"><b class="mono">${esc(h.element)}</b>${h.state === "awaiting_disposition" ? '<span class="chip c-open">NCR open</span>' : '<span class="chip c-contained">to inspect</span>'}</span><span>${esc(h.activity)}</span></a>`).join("")}</div>` : '<p class="empty">No hold points waiting.</p>'}
      ${d.overdue.length ? `<div class="callout bad"><b>Overdue</b>${d.overdue.map((n) => `<a href="#/ncr/${n.id}">${esc(n.code)} · ${esc(n.title)} (due ${esc(n.due_date)})</a>`).join("")}</div>` : ""}
    </section>
  </div>
  <div class="grid g2">
    <section class="panel">
      <div class="panel-h"><h2>Handover readiness</h2><a href="#/elements" class="small">All elements</a></div>
      <div class="tbl"><table><thead><tr><th>Element</th><th>Package</th><th>ITP released</th><th>Open NCRs</th></tr></thead><tbody>
      ${d.elements.map((e) => `<tr class="click" data-href="#/element/${e.id}"><td><b class="mono">${esc(e.code)}</b><br><span class="small muted">${esc(e.name)}</span></td><td class="small">${esc(e.package)}</td><td><div class="row" style="flex-wrap:nowrap">${pbar(e.completeness, e.handover_ready)}<span class="mono small">${e.completeness}%</span></div></td><td class="num">${e.open_ncrs || "–"}</td></tr>`).join("")}
      </tbody></table></div>
    </section>
    <section class="panel">
      <div class="panel-h"><h2>Recent activity</h2><a href="#/log" class="small">Full log</a></div>
      ${eventsList(d.events)}
    </section>
  </div>`;
  wireRows();
}

function eventsList(evs) {
  if (!evs.length) return '<p class="empty">No activity yet.</p>';
  return `<ul class="events">${evs.map((e) => `<li><time class="mono muted" datetime="${esc(e.ts)}" title="${esc(e.ts)}">${esc(fmtDT(e.ts).slice(5))}</time><span><b>${esc(e.actor)}</b> · ${esc(e.detail)}</span></li>`).join("")}</ul>`;
}
function wireRows() {
  view.querySelectorAll("tr[data-href]").forEach((tr) => tr.addEventListener("click", () => (location.hash = tr.dataset.href)));
}

/* ---------------- elements ---------------- */
async function elements() {
  const list = await api("/api/elements");
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Inspection and test plans per element</span><h1>Elements</h1></div></div>
  <section class="panel"><div class="tbl"><table><thead><tr><th>Element</th><th>Chainage</th><th>ITP</th><th>Released</th><th>Open NCRs</th><th>Status</th></tr></thead><tbody>
  ${list.map((e) => `<tr class="click" data-href="#/element/${e.id}"><td><b class="mono">${esc(e.code)}</b><br><span class="small muted">${esc(e.name)}</span></td><td class="num small">${esc(e.chainage)}</td><td class="small">${esc(e.itp_code)} rev ${esc(e.itp_rev)}</td><td><div class="row" style="flex-wrap:nowrap">${pbar(e.completeness, e.handover_ready)}<span class="mono small">${e.passed}/${e.total}</span></div></td><td class="num">${e.open_ncrs || "–"}</td><td>${e.handover_ready ? '<span class="chip c-closed">Ready</span>' : '<span class="chip c-minor">In progress</span>'}</td></tr>`).join("")}
  </tbody></table></div></section>`;
  wireRows();
}

async function element(id) {
  const e = await api(`/api/elements/${id}`);
  const u = META.users[USER];
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">${esc(e.package)} · ${esc(e.chainage)}</span><h1><span class="mono">${esc(e.code)}</span> ${esc(e.name.split("–").slice(1).join("–") || e.name)}</h1>
    <span class="muted small">${esc(e.itp_code)} rev ${esc(e.itp_rev)} · ${esc(e.itp_title)}</span></div>
    <div class="row"><a class="btn" href="/dossier/${e.id}" target="_blank" rel="noopener">Handover file ↗</a></div></div>
  <div class="grid g2">
    <section class="panel">
      <div class="panel-h"><h2>Inspection and test plan</h2><span class="small muted">${e.passed}/${e.total} released</span></div>
      <ol class="itp">${e.items.map((it) => itpItem(e, it, u)).join("")}</ol>
    </section>
    <aside class="grid" style="align-content:start">
      <section class="panel">
        <h2>Element status</h2>
        <div class="row" style="flex-wrap:nowrap">${pbar(e.completeness, e.handover_ready)}<span class="mono">${e.completeness}%</span></div>
        ${e.handover_ready ? '<div class="callout ok"><b>Ready for handover.</b> All ITP items released and no open NCRs.</div>'
          : `<p class="small muted">Handover requires every ITP item released and no open NCRs. ${e.open_ncrs} open NCR(s).</p>`}
      </section>
      <section class="panel">
        <h2>NCRs on this element</h2>
        ${e.ncrs.length ? `<div class="stack">${e.ncrs.map((n) => `<a class="mini" href="#/ncr/${n.id}"><span class="row" style="justify-content:space-between"><b class="mono">${esc(n.code)}</b>${chip(n.status)}</span><span>${esc(n.title)}</span></a>`).join("")}</div>` : '<p class="empty">None.</p>'}
      </section>
      ${e.kc ? `<section class="panel"><h2>Rig data</h2><p class="small">${e.kc.length} columns recorded · ${e.kc.filter((c) => !c.ok).length} out of tolerance</p><a class="btn sm" href="#/rig">Open rig data</a></section>` : ""}
    </aside>
  </div>`;
  wireInspect(e);
  wireElementControls(e);
}

function itpItem(e, it, u) {
  const isNext = e.next_item === it.id;
  const hist = it.inspections.length ? `<div class="hist">${it.inspections.map((i) => `<span><span class="mono muted">${esc(fmtDT(i.inspected_at))}</span> · ${esc(i.inspector)} · <span class="${i.result}">${i.result.toUpperCase()}</span>${i.notes ? " – " + esc(i.notes) : ""}${i.photo ? ` · <a href="/uploads/${esc(i.photo)}" target="_blank" rel="noopener">photo</a>` : ""}</span>`).join("")}</div>` : "";
  let action = "";
  if (it.state === "blocked") action = `<div class="lock">🔒 Blocked until hold point <b>${esc(it.blocked_by)}</b> is released</div>`;
  else if (it.state === "awaiting_action") action = `<div class="callout info">Record corrective work and evidence in <a href="#/ncr/${it.ncr.id}">${esc(it.ncr.code)}</a> before re-inspection.</div>`;
  else if (it.state === "awaiting_disposition") action = `<div class="callout bad"><span><b>Work restricted.</b> Engineering disposition is required for <a href="#/ncr/${it.ncr.id}">${esc(it.ncr.code)}</a>.</span></div>`;
  else if (it.state === "pending" || it.state === "reinspect") action = `<div><button class="btn ${isNext ? "pri" : ""} sm" data-inspect="${it.id}">${it.state === "reinspect" ? "Re-inspect" : "Record inspection"}</button></div><div class="form" data-form="${it.id}" hidden></div>`;
  return `<li class="s-${it.state}${isNext ? " next" : ""}"><span class="node">${it.state === "passed" ? "✓" : it.seq}</span>
    <div class="itp-card"><div class="itp-top"><div><h3>${esc(it.activity)}</h3>
      <div class="small muted">${esc(it.check_text)} · <b>Criteria:</b> ${esc(it.criteria)}</div>
      <div class="small muted">Evidence: ${esc(it.evidence)}${it.req_code ? ` · <a href="#/req/${it.requirement_id}">${esc(it.req_code)}</a>` : ""}</div></div>
      <div class="row">${pt(it.point_type)}<span class="small">${esc(ITEM_STATE[it.state])}</span></div></div>
      ${action}${hist}<div class="evidence-status">${it.evidence_complete ? '<span class="chip c-closed">Evidence linked</span>' : '<span class="chip c-contained">Evidence required</span>'}
      ${it.evidence_files.map(f => `<a href="/api/evidence/${f.id}/file" class="small">${esc(f.name)}</a>`).join(" · ")}</div>
      ${it.state === "passed" && !it.evidence_complete && USER === "quality" ? `<button class="btn sm" data-supplement="${it.id}" data-inspection="${it.inspections[it.inspections.length-1].id}">Supplement legacy evidence</button>` : ""}</div></li>`;
}

function wireInspect(e) {
  view.querySelectorAll("[data-inspect]").forEach((b) => b.addEventListener("click", () => {
    const id = +b.dataset.inspect;
    const it = e.items.find((x) => x.id === id);
    const f = view.querySelector(`[data-form="${id}"]`);
    b.hidden = true; f.hidden = false;
    let result = "";
    f.innerHTML = `
      <div class="row"><span class="seg"><button type="button" class="pass" data-r="pass">Pass</button><button type="button" class="fail" data-r="fail">Fail</button></span>
        <span class="small muted">as ${esc(META.users[USER].name)} (${esc(META.users[USER].role)})</span></div>
      <label for="n-${id}">Notes <span class="muted" style="font-weight:400" id="nh-${id}">– measurements, location, what you checked</span></label>
      <textarea id="n-${id}" placeholder="e.g. Cover 50–55 mm measured at 12 points"></textarea>
      <label for="ev-${id}">Evidence document (PDF or image; required to pass)</label>${filePick(`ev-${id}`, ".pdf,.jpg,.jpeg,.png,.webp")}
      <label for="p-${id}">Photo <span class="muted" style="font-weight:400">(optional, opens camera on phones)</span></label>
      ${filePick(`p-${id}`, "image/*", 'capture="environment"')}
      ${it.point_type === "H" ? `<div class="callout sig small">This is a <b>hold point</b>: work on the following steps stays locked until it passes.</div>` : ""}
      <div class="row"><button class="btn pri" data-save disabled>Save inspection</button><button class="btn" data-cancel>Cancel</button></div>`;
    f.querySelectorAll("[data-r]").forEach((r) => r.addEventListener("click", () => {
      result = r.dataset.r;
      f.querySelectorAll("[data-r]").forEach((x) => x.classList.toggle("on", x === r));
      f.querySelector(`#nh-${id}`).textContent = result === "fail" ? "– required: becomes the NCR description" : "– measurements, location, what you checked";
    }));
    const refreshInspection = enhanceInspectionForm(f, id);
    f.querySelector("[data-cancel]").addEventListener("click", () => { f.hidden = true; b.hidden = false; });
    f.querySelector("[data-save]").addEventListener("click", async (ev) => {
      refreshInspection();
      if (ev.target.disabled) return;
      const submittedRoute = location.hash;
      const fd = new FormData();
      fd.append("element_id", e.id); fd.append("itp_item_id", id); fd.append("result", result);
      fd.append("notes", f.querySelector(`#n-${id}`).value);
      const file = f.querySelector(`#p-${id}`).files[0];
      if (file) fd.append("photo", file);
      ev.target.disabled = true;
      ev.target.textContent = "Saving inspection…";
      try {
        const evidence = f.querySelector(`#ev-${id}`).files[0];
        if (evidence) fd.append("evidence_id", await uploadEvidence(evidence, e.id, id));
        const r = await api("/api/inspections", { body: fd });
        if (location.hash !== submittedRoute) return;
        if (r.ncr) { toast(`Inspection failed – ${r.ncr.code} raised automatically`); location.hash = `#/ncr/${r.ncr.id}`; }
        else { toast(it.point_type === "H" ? "Hold point released" : "Inspection recorded"); route(); }
      } catch (err) { toast(err.message, true); ev.target.textContent = "Save inspection"; refreshInspection(); }
    });
  }));
}

/* ---------------- NCRs ---------------- */
async function ncrs() {
  const list = await api("/api/ncrs");
  const today = META.today;
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Non-conformity register</span><h1>NCRs</h1></div>
    <div class="row small muted">${list.filter((n) => n.status !== "closed").length} open · ${list.length} total</div></div>
  ${renderNcrToolbar()}
  <section class="panel ncr-table-panel"><div class="tbl"><table><thead><tr><th>Code</th><th>Title</th><th>Element</th><th>Source</th><th>Severity</th><th>Status</th><th>Due</th></tr></thead><tbody>
  ${list.map((n) => {
    const late = n.status !== "closed" && n.due_date < today;
    return `<tr class="click" data-href="#/ncr/${n.id}"><td class="mono"><b>${esc(n.code)}</b></td><td>${esc(n.title)}</td><td class="mono small">${esc(n.element || "–")}</td><td class="small">${esc(SRC[n.source])}</td><td>${sev(n.severity)}</td><td>${chip(n.status)}</td><td class="num small" style="${late ? "color:var(--bad);font-weight:700" : ""}">${n.status === "closed" ? "–" : esc(n.due_date) + (late ? " · late" : "")}</td></tr>`;
  }).join("")}
  </tbody></table></div></section>
  ${renderNcrMobileCards(list)}
  <p class="empty" id="ncr-no-results" hidden>No NCRs match these filters.</p>`;
  wireRows();
  wireNcrFilters(list);
}

const ROLE_FOR = { open: ["inspector", "quality"], contained: ["engineer"], dispositioned: ["quality"], action: ["quality"] };
const ROLE_NAME = { inspector: "Site inspector", quality: "Quality Officer", engineer: "Design engineer" };

async function ncr(id) {
  const n = await api(`/api/ncrs/${id}`);
  const idx = STEPS.indexOf(n.status);
  const late = n.status !== "closed" && n.due_date < META.today;
  const done = (label, val, sv) => (val ? `<div><dt>${label}</dt><dd class="pre">${esc(val)}</dd></div>` : "");
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">${esc(SRC[n.source])} · raised by ${esc(n.raised_by)} · ${esc(fmtDT(n.created_at))}</span>
    <h1><span class="mono">${esc(n.code)}</span> ${esc(n.title)}</h1>
    <div class="row">${chip(n.status)}${sev(n.severity)}<span class="small ${late ? "" : "muted"}" style="${late ? "color:var(--bad);font-weight:700" : ""}">${n.status === "closed" ? "Closed " + esc(fmtDT(n.closed_at)) : "Due " + esc(n.due_date) + (late ? " · overdue" : "")}</span></div></div>
    <a class="btn" href="#/ncrs">All NCRs</a></div>
  <ol class="stepper">${STEPS.map((s, i) => `<li class="${i < idx || n.status === "closed" ? "done" : i === idx ? "cur" : ""}">${esc(STATUS[s][0])}</li>`).join("")}</ol>
  <div class="grid g2">
    <section class="panel">
      <h2>What happened</h2>
      <p class="pre">${esc(n.description)}</p>
      ${n.columns.length ? `<div class="tbl"><table><thead><tr><th>Column</th><th>Depth / design</th><th>Binder / design</th></tr></thead><tbody>${n.columns.map((c) => `<tr><td class="mono">${esc(c.column_no)}</td><td class="num">${c.depth.toFixed(2)} / ${c.design_depth.toFixed(2)} m</td><td class="num">${c.binder.toFixed(1)} / ${c.design_binder.toFixed(1)} kg/m</td></tr>`).join("")}</tbody></table></div>` : ""}
      <dl class="kv">
        ${done("Containment", n.containment, "Omedelbar åtgärd")}
        ${n.disposition ? `<div><dt>Disposition</dt><dd><b>${esc(DISPOSITION[n.disposition] || n.disposition.replace(/_/g, " "))}</b> – ${esc(n.disposition_note)} <span class="muted">(${esc(n.disposition_by)})</span></dd></div>` : ""}
        ${done("Correction", n.correction)}
        ${n.root_cause ? `<div><dt>Root cause</dt><dd><span class="chip c-minor">${esc(n.root_cause_cat)}</span> ${esc(n.root_cause)}</dd></div>` : ""}
        ${done("Corrective action", n.corrective_action, "Korrigerande åtgärd")}
        ${done("Verification", n.verification)}
      </dl>
      ${n.status !== "closed" ? nextStepForm(n) : '<div class="callout ok"><b>Closed.</b> Correction done, cause addressed and effectiveness verified.</div>'}
    </section>
    <aside class="grid" style="align-content:start">
      <section class="panel"><h2>Traceability</h2>
        <dl class="kv">
          <dt>Element</dt><dd>${n.element ? `<a href="#/element/${n.element_id}" class="mono">${esc(n.element)}</a><br><span class="small muted">${esc(n.element_name)}</span>` : "Project-level"}</dd>
          ${n.activity ? `<dt>ITP item</dt><dd>${esc(n.activity)}</dd>` : ""}
          <dt>Requirement</dt><dd>${n.req_code ? `<a href="#/req/${n.requirement_id}">${esc(n.req_code)}</a> ${esc(n.req_title)}<br><span class="small muted">${esc(n.req_text)}</span>` : "–"}</dd>
        </dl>
      </section>
      <section class="panel"><h2>History</h2>${eventsList(n.history.slice().reverse())}</section>
    </aside>
  </div>`;
  wireNcrForm(n);
  if (n.evidence.length) view.insertAdjacentHTML("beforeend", `<section class="panel"><h2>NCR evidence</h2>${n.evidence.map(f => `<a href="/api/evidence/${f.id}/file">${esc(f.name)}</a>`).join("")}</section>`);
}

function nextStepForm(n) {
  const roles = ROLE_FOR[n.status];
  const allowed = roles.includes(USER);
  const who = roles.map((r) => ROLE_NAME[r]).join(" or ");
  let fields = "";
  if (n.status === "open") fields = `
    <label for="f-containment">Containment – what was done immediately to stop the problem spreading</label>
    <textarea id="f-containment" placeholder="e.g. Pour postponed, area tagged, hold point kept closed"></textarea>`;
  if (n.status === "contained") fields = `
    <label for="f-disposition">Disposition</label>
    <select id="f-disposition"><option value="">Choose…</option><option value="rework">Rework to drawing</option><option value="repair">Repair per approved method</option><option value="use_as_is">Use as is (justified)</option><option value="reject">Reject / replace</option><option value="other">Other</option></select>
    <label for="f-disposition_note">Technical justification</label>
    <textarea id="f-disposition_note" placeholder="Approved engineering justification"></textarea>
    <label for="f-release_conditions">Acceptance conditions and required verification</label><textarea id="f-release_conditions" placeholder="Measurements, tests, replacement or concession conditions"></textarea>`;
  if (n.status === "dispositioned") fields = `
    <label for="f-correction">Correction carried out</label>
    <textarea id="f-correction" placeholder="What was done to the product"></textarea>
    <label for="f-root_cause_cat">Root cause category</label>
    <select id="f-root_cause_cat"><option value="">Choose…</option>${["Procedure", "Competence", "Materials", "Equipment", "Document control", "Supplier", "Design"].map((c) => `<option>${c}</option>`).join("")}</select>
    <label for="f-root_cause">Root cause</label>
    <textarea id="f-root_cause" placeholder="Why did it happen? (5 whys)"></textarea>
    <label for="f-corrective_action">Corrective action – what prevents it happening again</label>
    <textarea id="f-corrective_action" placeholder="e.g. Bar diameters added to pre-pour checklist; toolbox talk for the rebar crew"></textarea>`;
  if (n.status === "action") fields = `
    <label for="f-verification">Effectiveness verification</label>
    <textarea id="f-verification" placeholder="How you confirmed the action works, e.g. ${n.source === "audit" ? "next 2 supplier deliveries checked without recurrence" : n.source === "rig_data" ? "next 3 weekly calibration checks within tolerance" : "next 3 inspections of the same activity without recurrence"}"></textarea>`;
  if (n.status === "dispositioned" || n.status === "action") fields += '<label for="ncr-evidence">Supporting evidence (PDF or image)</label>' + filePick("ncr-evidence", ".pdf,.jpg,.jpeg,.png,.webp") + '<p class="small muted">A linked document is required for this decision.</p>';
  if (n.status === "dispositioned" && n.disposition === "reject") fields += '<label class="row"><input type="checkbox" id="replacement-confirmed"> Rejected work has been replaced; evidence attached</label>';
  if (n.release_conditions) fields = `<div class="callout info"><b>Acceptance conditions</b>${esc(n.release_conditions)}</div>` + fields;
  const btn = { open: "Record containment", contained: "Approve disposition", dispositioned: "Record action", action: "Verify and close" }[n.status];
  return `<div class="panel ncr-next-step">
    <div class="panel-h"><h3>Next step: ${esc(STATUS[STEPS[STEPS.indexOf(n.status) + 1]][0])}</h3><span class="small muted">by ${who}</span></div>
    ${allowed ? `<div class="form">${fields}<div><button class="btn pri" id="adv">${btn}</button></div></div>`
      : `<div class="callout info"><span>You are acting as <b>${esc(META.users[USER].role)}</b>. This step belongs to the <b>${who}</b>.</span><div class="row">${roles.map((r) => `<button class="btn sm" data-switch="${r}">Switch to ${ROLE_NAME[r]}</button>`).join("")}</div></div>`}
  </div>`;
}

function wireNcrForm(n) {
  view.querySelectorAll("[data-switch]").forEach((b) => b.addEventListener("click", () => document.querySelector(`.who button[data-user="${b.dataset.switch}"]`).click()));
  const b = $("#adv", view);
  if (!b) return;
  b.addEventListener("click", async () => {
    const body = {expected_version:n.version};
    view.querySelectorAll("[id^='f-']").forEach((el) => (body[el.id.slice(2)] = el.value));
    b.disabled = true;
    try {
      const evidence = $("#ncr-evidence")?.files[0];
      if (evidence) body.evidence_id = await uploadEvidence(evidence, n.element_id, n.itp_item_id, n.id);
      body.replacement_confirmed = !!$("#replacement-confirmed")?.checked;
      const r = await api(`/api/ncrs/${n.id}/advance`, { body });
      toast(`${r.code}: ${STATUS[r.status][0]}`);
      route();
    } catch (e) { toast(e.message, true); b.disabled = false; }
  });
}

/* ---------------- requirements + trace ---------------- */
async function requirements() {
  const list = await api("/api/requirements");
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Single register of contract, design, permit and standard requirements</span><h1>Requirements</h1></div></div>
  <section class="panel"><div class="tbl"><table><thead><tr><th>Code</th><th>Source</th><th>Requirement</th><th>Verification</th><th>ITP items</th><th>NCRs</th></tr></thead><tbody>
  ${list.map((r) => `<tr class="click" data-href="#/req/${r.id}"><td class="mono"><b>${esc(r.code)}</b></td><td><span class="chip c-minor">${esc(r.source)}</span></td><td><b>${esc(r.title)}</b><br><span class="small muted">${esc(r.reference)}</span></td><td class="small">${esc(r.verification)}</td><td class="num">${r.itp_items || '<span style="color:var(--bad)">0</span>'}</td><td class="num">${r.ncrs}${r.open_ncrs ? ` <span class="chip c-open">${r.open_ncrs} open</span>` : ""}</td></tr>`).join("")}
  </tbody></table></div>
  <p class="small muted">A requirement with 0 ITP items is verified outside the ITPs (document review, audit) – or is a gap.</p></section>`;
  wireRows();
}

async function req(id) {
  const d = await api(`/api/requirements/${id}/trace`);
  const r = d.requirement;
  const stateChip = (s) => ({ passed: '<span class="chip c-closed">released</span>', blocked: '<span class="chip c-minor">blocked</span>', awaiting_disposition: '<span class="chip c-open">failed</span>' }[s] || '<span class="chip c-contained">to inspect</span>');
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Requirements traceability</span><h1><span class="mono">${esc(r.code)}</span> ${esc(r.title)}</h1></div><a class="btn" href="#/requirements">Register</a></div>
  <div class="chain">
    <section class="panel"><span class="eyebrow">Requirement · ${esc(r.source)}</span><p>${esc(r.text)}</p>
      <dl class="kv small"><dt>Reference</dt><dd>${esc(r.reference)}</dd><dt>Owner</dt><dd>${esc(r.owner)}</dd><dt>Verified by</dt><dd>${esc(r.verification)}</dd></dl></section>
    <div class="arrow" aria-hidden="true">→</div>
    <section class="panel"><span class="eyebrow">Checks on site (${d.checks.length})</span>
      ${d.checks.length ? `<div class="stack">${d.checks.map((c) => `<a class="mini" href="#/element/${c.element_id}"><span class="row" style="justify-content:space-between"><b class="mono">${esc(c.element)}</b>${stateChip(c.state)}</span><span>${pt(c.point_type)} ${esc(c.itp_code)} · ${c.seq}. ${esc(c.activity)}</span>${c.last ? `<span class="muted">${esc(fmtDT(c.last.inspected_at))} · ${esc(c.last.inspector)} · ${c.last.result.toUpperCase()}</span>` : ""}</a>`).join("")}</div>` : '<p class="empty">Not linked to any ITP item.</p>'}</section>
    <div class="arrow" aria-hidden="true">→</div>
    <section class="panel"><span class="eyebrow">Non-conformities (${d.ncrs.length})</span>
      ${d.ncrs.length ? `<div class="stack">${d.ncrs.map((n) => `<a class="mini" href="#/ncr/${n.id}"><span class="row" style="justify-content:space-between"><b class="mono">${esc(n.code)}</b>${chip(n.status)}</span><span>${esc(n.title)}</span></a>`).join("")}</div>` : '<p class="empty">None recorded.</p>'}</section>
  </div>`;
}

/* ---------------- rig data ---------------- */
async function rig() {
  const els = (await api("/api/elements")).filter((e) => e.type === "kc_area");
  if (!els.length) { view.innerHTML = '<section class="panel"><h1>Production data</h1><p>Create a KC element and approve its design baseline in Project setup to begin.</p><a href="#/registers" class="btn">Project setup</a></section>'; return; }
  const selected = els.find(e => e.id === window.qtraceRigElement) || els[0];
  const e = await api(`/api/elements/${selected.id}`);
  const designs = await api(`/api/elements/${e.id}/designs`);
  const approved = designs.find(d => d.status === "approved");
  const cols = e.kc;
  const t = approved ? {depth_m:approved.depth_tolerance,binder_ratio:approved.binder_ratio} : META.kc_tolerances;
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Ground improvement · Lime-cement columns</span><h1>Rig data check</h1>
    <span class="muted small">Each column is checked against the design: depth ≥ design − ${t.depth_m.toFixed(2)} m, binder ≥ ${Math.round(t.binder_ratio * 100)} % of design. Columns outside tolerance raise an NCR automatically.</span></div></div>
  <div class="grid g2">
    <section class="panel">
      <div class="panel-h"><h2>Binder content, % of design</h2><span class="small muted mono">${esc(e.code)} · ${cols.length} columns</span></div>
      <div class="chart">${stripChart(cols, (c) => (100 * c.binder) / c.design_binder, t.binder_ratio * 100, "%", 80, 110)}</div>
      <div class="panel-h"><h2>Depth vs design, m</h2></div>
      <div class="chart">${stripChart(cols, (c) => c.depth - c.design_depth, -t.depth_m, " m", -0.8, 0.4)}</div>
      <div class="legend"><span><i style="background:var(--spruce-2)"></i>Within tolerance</span><span><i style="background:var(--bad)"></i>Out of tolerance</span><span><i style="background:var(--signal)"></i>Limit</span></div>
    </section>
    <section class="panel" style="align-content:start">
      <h2>Import rig export (CSV)</h2>
      <p class="small muted">Columns: column_no, installed_on, design_depth_m, depth_m, design_binder_kg_m, binder_kg_m</p>
      <label for="kcfile">CSV file</label>${filePick("kcfile", ".csv,text/csv")}
      <div class="row"><button class="btn pri" id="kcup">Import file</button><button class="btn sig" id="kcsample">Import sample export (30 columns)</button></div>
      <a class="small" href="/sample/kc_rig_export.csv">Download sample CSV</a>
      <div id="kcres"></div>
    </section>
  </div>
  <section class="panel"><h2>Columns</h2><div class="tbl" style="max-height:360px;overflow:auto"><table><thead><tr><th>Column</th><th>Installed</th><th>Depth / design</th><th>Binder / design</th><th>Result</th></tr></thead><tbody>
  ${cols.slice().reverse().map((c) => `<tr><td class="mono">${esc(c.column_no)}</td><td class="num small">${esc(c.installed_on)}</td><td class="num">${c.depth.toFixed(2)} / ${c.design_depth.toFixed(2)}</td><td class="num">${c.binder.toFixed(1)} / ${c.design_binder.toFixed(1)}</td><td>${c.ok ? '<span class="chip c-closed">OK</span>' : `<a href="#/ncr/${c.ncr_id}" class="chip c-open">Out · NCR</a>`}</td></tr>`).join("")}
  </tbody></table></div></section>`;
  view.querySelector(".head").insertAdjacentHTML("afterend", `<section class="panel"><label for="rig-element">Element<select id="rig-element">${els.map(el=>`<option value="${el.id}" ${el.id===e.id?"selected":""}>${esc(el.code)}</option>`).join("")}</select></label><p>${approved ? `Approved baseline: <b>${esc(approved.revision)}</b> · ${esc(approved.reference)}` : "No approved baseline. Imports are blocked."}</p><a href="#/registers">Manage design revisions →</a></section>`);
  $("#rig-element").addEventListener("change",event=>{window.qtraceRigElement=+event.target.value;rig();});
  const send = async (blob, name) => {
    $("#kcup").disabled = true; $("#kcsample").disabled = true;
    const fd = new FormData(); fd.append("element_id", e.id); fd.append("file", blob, name);
    try {
      const r = await api("/api/kc/import", { body: fd });
      await rig();
      const res = $("#kcres");
      res.innerHTML = `<div class="callout ${r.ncr ? "bad" : "ok"}"><b>${r.added} columns imported${r.skipped ? `, ${r.skipped} duplicates skipped` : ""}.</b>
        ${r.out_of_tolerance.length ? `<span>${r.out_of_tolerance.length} out of tolerance:</span><span class="small">${r.out_of_tolerance.map((x) => `${esc(x.column_no)} – ${esc(x.reasons.join("; "))}`).join("<br>")}</span><a class="btn bad sm" href="#/ncr/${r.ncr.id}">Open ${esc(r.ncr.code)} (${esc(r.ncr.severity)})</a>` : r.added ? "<span>New measurements are within tolerance.</span>" : "<span>No new measurements. Existing records were preserved.</span>"}
        ${r.errors.length ? `<span class="small">${r.errors.map(esc).join("<br>")}</span>` : ""}</div>`;
      toast(r.ncr ? `${r.ncr.code} raised from rig data` : "Rig data imported");
    } catch (err) { $("#kcres").textContent = err.message; $("#kcres").className = "callout bad pre"; toast("Import rejected; no rows saved", true); }
    finally { $("#kcup").disabled = $("#kcup").dataset.preflightOk !== "1"; $("#kcsample").disabled = false; }
  };
  $("#kcup").addEventListener("click", () => { const f = $("#kcfile").files[0]; if (!f) return toast("Choose a CSV file first", true); send(f, f.name); });
  $("#kcsample").addEventListener("click", async () => { const r = await fetch("/sample/kc_rig_export.csv"); send(await r.blob(), "kc_rig_export.csv"); });
  wireRigPreflight();
}

function stripChart(cols, val, limit, unit, lo, hi) {
  const W = 560, H = 120, pl = 40, pr = 8, pt_ = 8, pb = 18;
  const n = Math.max(cols.length, 1);
  const x = (i) => pl + ((W - pl - pr) * (i + 0.5)) / n;
  const y = (v) => pt_ + (H - pt_ - pb) * (1 - (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo));
  let s = "";
  const ticks = [lo, limit, hi];
  ticks.forEach((tv) => { s += `<text x="${pl - 6}" y="${y(tv) + 4}" text-anchor="end">${+tv.toFixed(2)}</text>`; });
  s += `<line x1="${pl}" x2="${W - pr}" y1="${y(hi)}" y2="${y(hi)}" stroke="var(--line)"/><line x1="${pl}" x2="${W - pr}" y1="${y(lo)}" y2="${y(lo)}" stroke="var(--line)"/>`;
  s += `<line x1="${pl}" x2="${W - pr}" y1="${y(limit)}" y2="${y(limit)}" stroke="var(--signal)" stroke-width="2" stroke-dasharray="5 4"/>`;
  cols.forEach((c, i) => {
    const v = val(c), bad = v < limit - 1e-9;
    s += `<circle cx="${x(i)}" cy="${y(v)}" r="${bad ? 4.5 : 3}" fill="${bad ? "var(--bad)" : "var(--spruce-2)"}"><title>${esc(c.column_no)}: ${v.toFixed(2)}${unit}</title></circle>`;
  });
  s += `<text x="${pl}" y="${H - 3}">${esc(cols[0] ? cols[0].column_no : "")}</text><text x="${W - pr}" y="${H - 3}" text-anchor="end">${esc(cols.length ? cols[cols.length - 1].column_no : "")}</text>`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Per-column values with tolerance limit">${s}</svg>`;
}

/* ---------------- log ---------------- */
async function logView() {
  const evs = await api("/api/events");
  view.innerHTML = `<div class="head"><div><span class="eyebrow">Who did what, when</span><h1>Activity log</h1></div></div>
  <section class="panel" id="event-pages">${eventsList(evs)}<button class="btn" id="older-events" ${evs.length<50?"hidden":""}>Load older events</button></section>${USER === "quality" ? '<section class="panel"><h2>Audit integrity</h2><p class="small muted">Verify the event hash chain. Legacy seed events are identified separately. Independent backups are required to detect privileged database replacement.</p><button class="btn" id="verify-audit">Verify audit chain</button><p id="audit-result" role="status"></p></section>' : ""}`;
  let before = evs.length ? evs[evs.length-1].id : null;
  $("#older-events").addEventListener("click",async event=>{event.target.disabled=true;try {const older=await api(`/api/events?before=${before}`);event.target.insertAdjacentHTML("beforebegin",eventsList(older));if(older.length)before=older[older.length-1].id;event.target.hidden=older.length<50;}catch(error){toast(error.message,true);}finally{event.target.disabled=false;}});
  $("#verify-audit")?.addEventListener("click",async()=>{try {const r=await api("/api/audit/verify");$("#audit-result").textContent=r.valid?`${r.checked} events verified; ${r.legacy_unverified} legacy events without hashes.`:`Integrity check failed at event ${r.failed_event}.`;}catch(error){toast(error.message,true);}});
}

/* ---------------- boot ---------------- */
async function boot() {
  SESSION = await api("/api/auth/session");
  if (SESSION.mode === "authenticated" && !SESSION.user) return showLogin();
  META = await api("/api/meta");
  if (SESSION.user && SESSION.mode !== "demo") { USER = SESSION.user.key; META.users[USER] = SESSION.user; }
  $(".who").hidden = SESSION.mode !== "demo";
  $("#signout").hidden = SESSION.mode === "demo";
  $("#reset").hidden = !META.reset_enabled;
  $("#main-nav").hidden = false;
  $("#mobile-menu-toggle").hidden = false;
  installMobileNav();
  $("#mode-banner").textContent = SESSION.mode === "demo" ? "INDEPENDENT DEMO · Synthetic seed data and simulated approvals · No project or company affiliation" : "AUTHENTICATED WORKSPACE · Named approvals and controlled evidence";
  $("#session-label").textContent = SESSION.mode === "demo" ? "Demo workspace" : SESSION.user.name;
  paintUser();
  route();
}
$("#signout").addEventListener("click", async () => { await api("/api/auth/logout", {method:"POST"}); location.reload(); });
boot().catch(e => { view.innerHTML = `<div class="callout bad">Unable to connect: ${esc(e.message)}</div>`; });
