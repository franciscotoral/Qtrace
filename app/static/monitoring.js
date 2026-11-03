/* QTrace – field devices and battery-test telemetry (phase 1). Loaded before app.js. */
"use strict";

const DEVICE_STATUS = { online: ["Reporting", "c-closed"], stale: ["No recent data", "c-open"], never: ["Waiting for first reading", "c-contained"], retired: ["Retired", "c-dispositioned"], shutdown: ["Low-battery shutdown", "c-open"] };
const RUN_END = { external_power: "Plugged in", session_end: "Device stopped", low_battery: "Low-battery cut-off", open: "Still on battery" };
const powerChip = (s) => (s.power === "external" ? '<span class="chip c-contained">External power</span>' : s.power === "battery" ? '<span class="chip c-dispositioned">On battery</span>' : "");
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
      <td class="num">${d.session.power === "external" ? '<span class="small">External power</span>' : `${fmtNum(d.session.volts, 3, " V")}<br><span class="small muted">${fmtNum(d.session.battery_pct, 0, " %")}</span>`}</td>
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
  // Periods on external power: the battery cannot be measured, so they are shaded.
  let band = null;
  const bands = [];
  for (const q of points) {
    if (q.ext && band === null) band = q.x;
    if (!q.ext && band !== null) { bands.push([band, q.x]); band = null; }
  }
  if (band !== null) bands.push([band, points[points.length - 1].x]);
  s = bands.map(([a, b]) => `<rect x="${x(a).toFixed(1)}" y="${pt}" width="${Math.max(2, x(b) - x(a)).toFixed(1)}" height="${H - pt - pb}" fill="var(--info-soft)"/>`).join("") + s;
  s += `<path d="${path("pct", yp)}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="4 4"/>`;
  s += `<path d="${path("v", yv)}" fill="none" stroke="var(--spruce)" stroke-width="2.2" stroke-linejoin="round"/>`;
  const label = `Battery voltage over ${fmtHours(maxX)}: from ${points[0].v?.toFixed(2) ?? "—"} V to ${points[points.length - 1].v?.toFixed(2) ?? "—"} V`;
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${s}</svg>`;
}

// Route map: OpenStreetMap tiles (Web Mercator) under an SVG track, scaled by CSS.
function routeMap(points) {
  const W = 640, H = 360, T = 256;
  const lat = points.map((p) => p.lat), lon = points.map((p) => p.lon);
  const world = (la, lo, z) => {
    const n = T * 2 ** z, r = (la * Math.PI) / 180;
    return [((lo + 180) / 360) * n, ((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n];
  };
  let z = 18;
  for (; z > 2; z--) {
    const [x1, y1] = world(Math.max(...lat), Math.min(...lon), z), [x2, y2] = world(Math.min(...lat), Math.max(...lon), z);
    if (x2 - x1 < W * 0.85 && y2 - y1 < H * 0.85) break;
  }
  const [cx, cy] = world((Math.max(...lat) + Math.min(...lat)) / 2, (Math.max(...lon) + Math.min(...lon)) / 2, z);
  const ox = cx - W / 2, oy = cy - H / 2, max = 2 ** z;
  let tiles = "";
  for (let tx = Math.floor(ox / T); tx <= Math.floor((ox + W) / T); tx++) {
    for (let ty = Math.floor(oy / T); ty <= Math.floor((oy + H) / T); ty++) {
      if (ty < 0 || ty >= max) continue;
      const wx = ((tx % max) + max) % max;
      tiles += `<img alt="" loading="lazy" referrerpolicy="strict-origin-when-cross-origin" src="https://tile.openstreetmap.org/${z}/${wx}/${ty}.png" style="position:absolute;left:${(((tx * T - ox) / W) * 100).toFixed(3)}%;top:${(((ty * T - oy) / H) * 100).toFixed(3)}%;width:${((T / W) * 100).toFixed(3)}%;height:${((T / H) * 100).toFixed(3)}%">`;
    }
  }
  const xy = points.map((p) => { const [x, y] = world(p.lat, p.lon, z); return [(x - ox).toFixed(1), (y - oy).toFixed(1)]; });
  const [sx, sy] = xy[0], [ex, ey] = xy[xy.length - 1];
  return `<div class="route-map" role="img" aria-label="Route with ${points.length} positions">${tiles}
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${xy.map((q) => q.join(",")).join(" ")}" fill="none" stroke="#fff" stroke-width="7" stroke-linejoin="round" stroke-linecap="round" opacity=".8"/><polyline points="${xy.map((q) => q.join(",")).join(" ")}" fill="none" stroke="var(--spruce)" stroke-width="4" stroke-linejoin="round" stroke-linecap="round"/>
    <circle cx="${sx}" cy="${sy}" r="7" fill="var(--ok)" stroke="#fff" stroke-width="2"/><circle cx="${ex}" cy="${ey}" r="7" fill="var(--bad)" stroke="#fff" stroke-width="2"/></svg>
    <span class="route-credit">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors</span></div>`;
}

async function deviceDetail(rawId, bootParam) {
  const id = decodeURIComponent(rawId);
  const base = `/api/devices/${encodeURIComponent(id)}`;
  const d = await api(base);
  const boot = bootParam ? +bootParam : d.boot_count;
  const [readings, sessions, trackData] = d.boot_count ? await Promise.all([api(`${base}/telemetry?boot=${boot}`), api(`${base}/sessions`), api(`${base}/track?boot=${boot}`)]) : [[], [], { points: [] }];
  const pts = trackData.points;
  const lastFix = pts[pts.length - 1];
  const s = d.session;
  const current = boot === d.boot_count;
  const t0 = readings.length ? Date.parse(readings[0].received_at) : 0;
  const gapLimit = (2 * d.report_interval_s) / 3600;
  const points = readings.map((r) => ({ x: (Date.parse(r.received_at) - t0) / 3.6e6, v: r.volts, pct: r.battery_pct, ext: r.ext_power, gapLimit }));
  const manage = canManageDevices() && d.status === "active";
  const src = d.battery_curve_source;
  const canCalibrate = (run) => ["session_end", "low_battery"].includes(run.ended_by) && run.hours >= 6;
  view.innerHTML = `
  <div class="head"><div><a href="#/monitoring" class="small">← Field monitoring</a><span class="eyebrow">${esc(d.hardware || "Field device")}</span>
    <h1>${esc(d.name)}</h1><span class="small muted"><span class="mono">${esc(d.id)}</span> · ${d.element ? `Element ${esc(d.element.code)}` : "Not linked to an element"} · every ${Math.round(d.report_interval_s / 60)} min · registered by ${esc(d.created_by)}</span></div>
    <div class="row">${powerChip(s)}${deviceChip(s.status)}</div></div>
  ${s.status === "stale" && d.status === "active" ? `<div class="callout sig"><b>No reading for ${fmtAgo(s.minutes_since_last).replace(" ago", "")}.</b><span>If this was a battery endurance test, the last reading marks the end of the run: ${fmtHours(s.on_battery_h ?? s.duration_h)} on battery.</span></div>` : ""}
  ${s.status === "shutdown" ? `<div class="callout bad"><b>The device switched itself off with a low battery.</b><span>It checks the battery every 30 minutes and resumes when USB is connected or the cell recovers. Charge it to bring it back.</span></div>` : ""}
  ${s.power === "external" ? `<div class="callout info"><b>On external power.</b><span>With USB connected the board cannot measure its battery, so voltage, charge and remaining time are not estimated until it runs on battery again.</span></div>` : ""}
  <section class="kpis" aria-label="Current session">
    <div class="kpi"><span class="v">${fmtNum(s.volts, 3)}</span><span class="l">Battery voltage, V</span></div>
    <div class="kpi"><span class="v">${fmtNum(s.battery_pct, 0)}</span><span class="l">Estimated charge, %${s.calibrated ? " · calibrated" : ""}</span></div>
    <div class="kpi"><span class="v">${fmtNum(s.on_battery_h, 1)}</span><span class="l">On battery, h · session ${fmtNum(s.duration_h, 1)} h</span></div>
    <div class="kpi"><span class="v">${s.status === "online" ? fmtNum(s.remaining_h, 1) : "—"}</span><span class="l">Estimated remaining, h${s.drain_pct_per_h ? ` · ${fmtNum(s.drain_pct_per_h, 1)} %/h` : ""}</span></div>
    <div class="kpi"><span class="v">${s.csq ?? "—"}</span><span class="l">Signal, CSQ (0–31)</span></div>
    <div class="kpi ${s.missed_reports ? "warn" : ""}"><span class="v">${s.missed_reports}</span><span class="l">Missed reports</span></div>
  </section>
  <section class="panel"><div class="panel-h"><h2>Battery over ${current ? "the current session" : `session ${boot}`}</h2><span class="small muted">${current ? `Session ${s.boot ?? "—"} · ${s.readings} readings · last ${fmtAgo(s.minutes_since_last)}` : `${readings.length} readings · <a href="#/device/${encodeURIComponent(d.id)}">back to the current session</a>`}</span></div>
    <div class="chart">${batteryChart(points)}</div>
    <div class="legend"><span><i style="background:var(--spruce)"></i>Voltage (left axis)</span><span><i style="background:var(--muted)"></i>Estimated charge (right axis)</span><span><i style="background:var(--info-soft);border:1px solid var(--info)"></i>External power</span></div>
    <p class="small muted">${src ? `Charge uses this device's own curve, calibrated from session ${src.boot} (${fmtNum(src.hours, 1)} h on battery, ${fmtNum(src.v_start, 2)} → ${fmtNum(src.v_end, 2)} V).` : "Charge is interpolated from a generic LiPo voltage curve until this device is calibrated."} It is an estimate, not a fuel-gauge measurement. Gaps longer than two intervals are drawn as breaks.</p>
  </section>
  ${pts.length || readings.some((r) => r.gnss_sats !== null && r.gnss_sats !== undefined) ? `<section class="panel"><div class="panel-h"><h2>Route</h2><span class="small muted">${pts.length} positions${lastFix ? ` · last fix ${esc(fmtDT(lastFix.received_at))} UTC · ${lastFix.gnss_sats ?? "—"} satellites` : ""}</span></div>
    ${pts.length >= 2 ? routeMap(pts) : `<p class="muted">${pts.length ? "One position so far. The route appears from the second fix." : `Waiting for a GPS fix${(() => { const r = [...readings].reverse().find((x) => x.gnss_sats !== null && x.gnss_sats !== undefined); return r ? ` · ${r.gnss_sats} satellites in view at the last reading` : ""; })()}. Keep the antenna's metal face towards the open sky; the first fix can take a few minutes.`}</p>`}
    ${pts.length ? `<section class="kpis" aria-label="Route summary">
      <div class="kpi"><span class="v">${fmtNum(trackData.distance_km, 2)}</span><span class="l">Distance, km</span></div>
      <div class="kpi"><span class="v">${fmtHours(trackData.duration_h)}</span><span class="l">Time</span></div>
      <div class="kpi"><span class="v">${fmtNum(trackData.avg_speed_kmh, 1)}</span><span class="l">Average speed, km/h</span></div>
      <div class="kpi"><span class="v">${fmtNum(lastFix.alt_m, 0)}</span><span class="l">Altitude, m</span></div></section>
    <div class="row"><a class="btn sm" href="${base}/track.gpx?boot=${boot}" download>Download GPX</a><a class="btn sm" href="https://www.openstreetmap.org/?mlat=${lastFix.lat}&amp;mlon=${lastFix.lon}#map=17/${lastFix.lat}/${lastFix.lon}" target="_blank" rel="noopener">Last position on OpenStreetMap</a></div>` : ""}
  </section>` : ""}
  <section class="panel"><div class="panel-h"><h2>Sessions and discharges</h2><span class="small muted">A session starts at every restart; stretches on battery end when it is plugged in or stops</span></div>
    ${sessions.length ? `<div class="tbl"><table><thead><tr><th>Session</th><th>Started (UTC)</th><th>Duration</th><th>On battery</th></tr></thead><tbody>
    ${sessions.map((x) => `<tr><td><a href="#/device/${encodeURIComponent(d.id)}/session/${x.boot}" class="mono">${x.boot}</a>${x.boot === d.boot_count ? ' <span class="small muted">current</span>' : ""}</td><td class="small mono">${esc(fmtDT(x.started_at))}</td><td class="num small">${fmtNum(x.duration_h, 1)} h · ${x.readings}</td>
      <td class="small">${x.battery_runs.length ? x.battery_runs.map((r) => `<div>${fmtNum(r.hours, 1)} h · ${fmtNum(r.v_start, 2)} → ${fmtNum(r.v_end, 2)} V · ${esc(RUN_END[r.ended_by] || r.ended_by)}${manage && canCalibrate(r) ? ` <button class="btn sm" data-calibrate="${x.boot}" data-from="${r.start_seq}" data-to="${r.end_seq}">Calibrate from this discharge</button>` : ""}</div>`).join("") : '<span class="muted">External power only</span>'}</td></tr>`).join("")}
    </tbody></table></div>` : '<p class="muted">No sessions yet.</p>'}
    <p class="small muted">Calibrate from a discharge that started fully charged and ran until the device stopped. Charge is then read from this device's own discharge, assuming its load stays as during that run.</p>
    ${manage && src ? `<div class="row"><span class="small">Calibrated by ${esc(src.calibrated_by)} · ${esc(fmtDT(src.calibrated_at))}</span><button class="btn sm" id="reset-calibration">Use the generic curve again</button></div>` : ""}
  </section>
  <div class="grid g2">
    <section class="panel"><h2>Recent readings</h2>${readings.length ? `<div class="tbl" style="max-height:360px;overflow:auto"><table><thead><tr><th>#</th><th>Received (UTC)</th><th>Power</th><th>Battery</th><th>Modem</th><th>CSQ</th><th>Uptime</th></tr></thead><tbody>
      ${readings.slice(-100).reverse().map((r) => `<tr><td class="num">${r.seq}</td><td class="small mono">${esc(fmtDT(r.received_at))}</td><td class="small">${r.low_battery ? "Low · cut-off" : r.ext_power ? "USB" : "Battery"}</td><td class="num">${r.bat_mv ?? "—"}</td><td class="num">${r.modem_mv ?? "—"}</td><td class="num">${r.csq ?? "—"}</td><td class="num small">${fmtHours(r.uptime_s / 3600)}</td></tr>`).join("")}
      </tbody></table></div>` : '<p class="muted">No readings received yet.</p>'}</section>
    <section class="panel"><h2>Firmware settings</h2>
      <p class="small muted">Send JSON readings with the device token in an <span class="mono">Authorization: Bearer</span> header.</p>
      <dl class="small"><dt>Ingest URL</dt><dd class="mono">${esc(location.origin)}/api/telemetry/ingest</dd><dt>DEVICE_ID</dt><dd class="mono">${esc(d.id)}</dd><dt>Interval</dt><dd>${d.report_interval_s} s (minimum accepted spacing 30 s)</dd></dl>
      ${manage ? `<div class="row"><button class="btn" id="rotate-token">Issue new token</button><button class="btn bad" id="retire-device">Retire device</button></div><div id="device-token"></div>` : d.status === "retired" ? `<p class="small">Retired ${esc(fmtDT(d.retired_at))}. Its token is no longer accepted.</p>` : ""}
    </section>
  </div>`;
  view.querySelectorAll("[data-calibrate]").forEach((button) => button.addEventListener("click", async () => {
    if (button.dataset.armed !== "1") { button.dataset.armed = "1"; button.textContent = "Click again to replace the charge curve"; return; }
    button.disabled = true;
    try {
      const r = await api(`${base}/calibration`, { body: { boot: +button.dataset.calibrate, start_seq: +button.dataset.from, end_seq: +button.dataset.to } });
      toast(`Battery curve calibrated from session ${r.battery_curve_source.boot}`);
      route();
    } catch (error) { toast(error.message, true); button.disabled = false; }
  }));
  $("#reset-calibration")?.addEventListener("click", async (event) => {
    if (event.target.dataset.armed !== "1") { event.target.dataset.armed = "1"; event.target.textContent = "Click again to discard the calibration"; return; }
    try { await api(`${base}/calibration`, { method: "DELETE" }); toast("Generic battery curve restored"); route(); }
    catch (error) { toast(error.message, true); }
  });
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
