/* QTrace – field devices and battery-test telemetry (phase 1). Loaded before app.js. */
"use strict";

const DEVICE_STATUS = { online: ["Reporting", "c-closed"], stale: ["No recent data", "c-open"], never: ["Waiting for first reading", "c-contained"], retired: ["Retired", "c-dispositioned"] };
const canManageDevices = () => ["quality", "engineer"].includes(USER);
const fmtNum = (v, digits = 1, unit = "") => (v === null || v === undefined ? "—" : `${Number(v).toFixed(digits)}${unit}`);
const fmtHours = (h) => {
  if (h === null || h === undefined || !isFinite(h)) return "—";
  const H = Math.floor(h), M = Math.round((h - H) * 60);
  return `${H} h ${String(M).padStart(2, "0")} min`;
};
const fmtAgo = (m) => (m === null || m === undefined ? "—" : m < 90 ? `${Math.round(m)} min ago` : `${fmtHours(m / 60)} ago`);
const deviceChip = (s) => { const [label, cls] = DEVICE_STATUS[s] || [s, ""]; return `<span class="chip ${cls}">${esc(label)}</span>`; };

function tokenCallout(id, token) {
  return `<div class="callout sig" role="status"><b>Device token for ${esc(id)} — shown only once.</b>
    <span class="small">Copy it into the device firmware now. QTrace stores only its SHA-256 hash; a lost token is replaced by rotating it.</span>
    <code class="mono token-value">${esc(token)}</code></div>`;
}

async function monitoring() {
  const [devices, els] = await Promise.all([api("/api/devices"), api("/api/elements")]);
  const online = devices.filter((d) => d.session.status === "online").length;
  view.innerHTML = `
  <div class="head"><div><span class="eyebrow">Field devices · Fältutrustning</span><h1>Field monitoring</h1>
    <span class="muted small">Registered sensor devices report over LTE with their own token. Phase 1 tracks device health and battery endurance; readings are immutable and are not quality acceptance evidence.</span></div></div>
  <section class="kpis" aria-label="Device summary">
    <div class="kpi"><span class="v">${devices.filter((d) => d.status === "active").length}</span><span class="l">Active devices</span></div>
    <div class="kpi"><span class="v">${online}</span><span class="l">Reporting now</span></div>
    <div class="kpi ${devices.some((d) => d.status === "active" && d.session.status === "stale") ? "warn" : ""}"><span class="v">${devices.filter((d) => d.status === "active" && d.session.status === "stale").length}</span><span class="l">Without recent data</span></div>
  </section>
  <section class="panel"><div class="panel-h"><h2>Devices</h2><span class="small muted">Battery % is estimated from voltage</span></div>
    ${devices.length ? `<div class="tbl"><table><thead><tr><th>Device</th><th>Status</th><th>Element</th><th>Battery</th><th>Session</th><th>Signal</th><th>Last reading</th></tr></thead><tbody>
    ${devices.map((d) => `<tr><td><a href="#/device/${encodeURIComponent(d.id)}"><b class="mono">${esc(d.id)}</b></a><br><span class="small muted">${esc(d.name)}</span></td>
      <td>${deviceChip(d.session.status)}</td><td>${d.element ? esc(d.element.code) : '<span class="muted">—</span>'}</td>
      <td class="num">${fmtNum(d.session.volts, 3, " V")}<br><span class="small muted">${fmtNum(d.session.battery_pct, 0, " %")}</span></td>
      <td class="num small">${fmtHours(d.session.duration_h)}<br><span class="muted">${d.session.readings} readings</span></td>
      <td class="num">${d.session.csq ?? "—"}</td><td class="small">${fmtAgo(d.session.minutes_since_last)}</td></tr>`).join("")}
    </tbody></table></div>` : '<p class="muted">No devices registered yet.</p>'}
  </section>
  ${canManageDevices() ? `<section class="panel"><h2>Register a device</h2>
    <p class="small muted">The identifier must match <span class="mono">DEVICE_ID</span> in the firmware. A token is issued once on registration.</p>
    <form id="new-device" class="grid g2e">
      <label for="d-id">Device identifier<input id="d-id" required pattern="[a-z0-9][a-z0-9._\\-]{2,39}" placeholder="tsim7672-01" autocomplete="off"></label>
      <label for="d-name">Name<input id="d-name" required minlength="3" maxlength="120" placeholder="Battery endurance test"></label>
      <label for="d-element">Element (optional)<select id="d-element"><option value="">Not linked</option>${els.map((e) => `<option value="${e.id}">${esc(e.code)} · ${esc(e.name)}</option>`).join("")}</select></label>
      <label for="d-interval">Report interval, seconds<input id="d-interval" type="number" min="60" max="86400" value="300" required></label>
      <label for="d-hw">Hardware<input id="d-hw" maxlength="200" placeholder="T-SIM7672G-S3 · LiPo 2600 mAh"></label>
      <div class="row" style="align-self:end"><button class="btn pri" type="submit">Register device</button></div>
    </form><div id="device-token"></div></section>` : ""}`;
  $("#new-device")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.target.querySelector("button");
    button.disabled = true;
    try {
      const body = { id: $("#d-id").value.trim(), name: $("#d-name").value.trim(), report_interval_s: +$("#d-interval").value, hardware: $("#d-hw").value.trim() };
      if ($("#d-element").value) body.element_id = +$("#d-element").value;
      const r = await api("/api/devices", { body });
      await monitoring();
      $("#device-token").innerHTML = tokenCallout(r.id, r.token);
      toast(`Device ${r.id} registered`);
    } catch (error) { toast(error.message, true); } finally { button.disabled = false; }
  });
}

function batteryChart(points) {
  const W = 640, H = 240, pl = 44, pr = 40, pt = 12, pb = 30;
  if (points.length < 2) return '<p class="muted small">The chart appears after two readings.</p>';
  const maxX = Math.max(1, points[points.length - 1].x);
  const vLo = 3.2, vHi = 4.3;
  const x = (h) => pl + ((W - pl - pr) * h) / maxX;
  const yv = (v) => pt + (H - pt - pb) * (1 - (Math.min(vHi, Math.max(vLo, v)) - vLo) / (vHi - vLo));
  const yp = (p) => pt + (H - pt - pb) * (1 - p / 100);
  let s = "";
  for (const v of [3.3, 3.5, 3.7, 3.9, 4.1, 4.3]) s += `<line x1="${pl}" x2="${W - pr}" y1="${yv(v)}" y2="${yv(v)}" stroke="var(--line)"/><text x="${pl - 6}" y="${yv(v) + 4}" text-anchor="end">${v.toFixed(1)}</text>`;
  for (const p of [0, 50, 100]) s += `<text x="${W - pr + 6}" y="${yp(p) + 4}">${p}%</text>`;
  const step = maxX > 48 ? 12 : maxX > 12 ? 4 : 1;
  for (let h = 0; h <= maxX + 1e-9; h += step) s += `<text x="${x(h)}" y="${H - 10}" text-anchor="middle">${h}h</text>`;
  const path = (key, y) => {
    let d = "", pen = false, prev = null;
    for (const q of points) {
      if (q[key] === null) { pen = false; continue; }
      const gap = prev && q.x - prev.x > q.gapLimit;
      d += `${!pen || gap ? "M" : "L"}${x(q.x).toFixed(1)},${y(q[key]).toFixed(1)}`;
      pen = true; prev = q;
    }
    return d;
  };
  s += `<path d="${path("pct", yp)}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="4 4"/>`;
  s += `<path d="${path("v", yv)}" fill="none" stroke="var(--spruce)" stroke-width="2.2" stroke-linejoin="round"/>`;
  const label = `Battery voltage over ${fmtHours(maxX)}: from ${points[0].v?.toFixed(2) ?? "—"} V to ${points[points.length - 1].v?.toFixed(2) ?? "—"} V`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${s}</svg>`;
}

async function deviceDetail(rawId) {
  const id = decodeURIComponent(rawId);
  const d = await api(`/api/devices/${encodeURIComponent(id)}`);
  const readings = d.boot_count ? await api(`/api/devices/${encodeURIComponent(id)}/telemetry`) : [];
  const s = d.session;
  const t0 = readings.length ? Date.parse(readings[0].received_at) : 0;
  const gapLimit = (2 * d.report_interval_s) / 3600;
  const points = readings.map((r) => ({ x: (Date.parse(r.received_at) - t0) / 3.6e6, v: r.volts, pct: r.battery_pct, gapLimit }));
  const manage = canManageDevices() && d.status === "active";
  view.innerHTML = `
  <div class="head"><div><a href="#/monitoring" class="small">← Field monitoring</a><span class="eyebrow">${esc(d.hardware || "Field device")}</span>
    <h1>${esc(d.name)}</h1><span class="small muted"><span class="mono">${esc(d.id)}</span> · ${d.element ? `Element ${esc(d.element.code)}` : "Not linked to an element"} · every ${Math.round(d.report_interval_s / 60)} min · registered by ${esc(d.created_by)}</span></div>
    <div class="row">${deviceChip(s.status)}</div></div>
  ${s.status === "stale" && d.status === "active" ? `<div class="callout sig"><b>No reading for ${fmtAgo(s.minutes_since_last).replace(" ago", "")}.</b><span>If this was a battery endurance test, the last reading marks the end of the run: ${fmtHours(s.duration_h)} of reporting.</span></div>` : ""}
  <section class="kpis" aria-label="Current session">
    <div class="kpi"><span class="v">${fmtNum(s.volts, 3)}</span><span class="l">Battery voltage, V</span></div>
    <div class="kpi"><span class="v">${fmtNum(s.battery_pct, 0)}</span><span class="l">Estimated charge, %</span></div>
    <div class="kpi"><span class="v">${fmtNum(s.duration_h, 1)}</span><span class="l">Session duration, h</span></div>
    <div class="kpi"><span class="v">${s.status === "online" ? fmtNum(s.remaining_h, 1) : "—"}</span><span class="l">Estimated remaining, h${s.drain_pct_per_h ? ` · ${fmtNum(s.drain_pct_per_h, 1)} %/h` : ""}</span></div>
    <div class="kpi"><span class="v">${s.csq ?? "—"}</span><span class="l">Signal, CSQ (0–31)</span></div>
    <div class="kpi ${s.missed_reports ? "warn" : ""}"><span class="v">${s.missed_reports}</span><span class="l">Missed reports</span></div>
  </section>
  <section class="panel"><div class="panel-h"><h2>Battery over the current session</h2><span class="small muted">Session ${s.boot ?? "—"} · ${s.readings} readings · last ${fmtAgo(s.minutes_since_last)}</span></div>
    <div class="chart">${batteryChart(points)}</div>
    <div class="legend"><span><i style="background:var(--spruce)"></i>Voltage (left axis)</span><span><i style="background:var(--muted)"></i>Estimated charge (right axis)</span></div>
    <p class="small muted">Charge is interpolated from a generic LiPo voltage curve, not measured by a fuel gauge. Gaps longer than two intervals are drawn as breaks.</p>
  </section>
  <div class="grid g2">
    <section class="panel"><h2>Recent readings</h2>${readings.length ? `<div class="tbl" style="max-height:360px;overflow:auto"><table><thead><tr><th>#</th><th>Received (UTC)</th><th>Battery</th><th>Modem</th><th>CSQ</th><th>Uptime</th></tr></thead><tbody>
      ${readings.slice(-100).reverse().map((r) => `<tr><td class="num">${r.seq}</td><td class="small mono">${esc(fmtDT(r.received_at))}</td><td class="num">${r.bat_mv ?? "—"}</td><td class="num">${r.modem_mv ?? "—"}</td><td class="num">${r.csq ?? "—"}</td><td class="num small">${fmtHours(r.uptime_s / 3600)}</td></tr>`).join("")}
      </tbody></table></div>` : '<p class="muted">No readings received yet.</p>'}</section>
    <section class="panel"><h2>Firmware settings</h2>
      <p class="small muted">Send JSON readings with the device token in an <span class="mono">Authorization: Bearer</span> header.</p>
      <dl class="small"><dt>Ingest URL</dt><dd class="mono">${esc(location.origin)}/api/telemetry/ingest</dd><dt>DEVICE_ID</dt><dd class="mono">${esc(d.id)}</dd><dt>Interval</dt><dd>${d.report_interval_s} s (minimum accepted spacing 30 s)</dd></dl>
      ${manage ? `<div class="row"><button class="btn" id="rotate-token">Issue new token</button><button class="btn bad" id="retire-device">Retire device</button></div><div id="device-token"></div>` : d.status === "retired" ? `<p class="small">Retired ${esc(fmtDT(d.retired_at))}. Its token is no longer accepted.</p>` : ""}
    </section>
  </div>`;
  $("#rotate-token")?.addEventListener("click", async (event) => {
    if (event.target.dataset.armed !== "1") { event.target.dataset.armed = "1"; event.target.textContent = "Click again: the current token stops working"; return; }
    try { const r = await api(`/api/devices/${encodeURIComponent(id)}/rotate-token`, { method: "POST" }); $("#device-token").innerHTML = tokenCallout(r.id, r.token); event.target.dataset.armed = ""; event.target.textContent = "Issue new token"; toast("New device token issued"); }
    catch (error) { toast(error.message, true); }
  });
  $("#retire-device")?.addEventListener("click", async (event) => {
    if (event.target.dataset.armed !== "1") { event.target.dataset.armed = "1"; event.target.textContent = "Click again to retire permanently"; return; }
    try { await api(`/api/devices/${encodeURIComponent(id)}/retire`, { method: "POST" }); toast(`Device ${id} retired`); route(); }
    catch (error) { toast(error.message, true); }
  });
}
