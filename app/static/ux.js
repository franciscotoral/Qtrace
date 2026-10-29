"use strict";
/* QTrace UX helpers: role queues, responsive NCR filtering and field-form feedback. */

function renderActionBoard(list) {
  const role = USER;
  const roleLabel = META.users[USER]?.role || USER;
  const needs = { inspector: ["open"], quality: ["open", "dispositioned", "action"], engineer: ["contained"] };
  const nextAction = { open: "Record containment", contained: "Approve engineering disposition", dispositioned: "Document corrective action", action: "Verify effectiveness and close" };
  const tasks = list.filter(n => (needs[role] || []).includes(n.status))
    .sort((a, b) => Number(b.due_date && b.due_date < META.today) - Number(a.due_date && a.due_date < META.today) || String(a.due_date || "9999").localeCompare(String(b.due_date || "9999")));
  const urgent = list.filter(n => n.status !== "closed" && n.due_date && n.due_date < META.today).length;
  return `<section class="panel work-queue" aria-label="My actions">
    <div class="panel-h"><div><span class="eyebrow">ROLE-BASED WORKLIST</span><h2>My actions <span class="muted small">· ${esc(roleLabel)}</span></h2></div>
      <a class="btn sm" href="#/ncrs">Open NCR register →</a></div>
    <p class="small muted">Decisions currently awaiting your role. These are not personal assignments.</p>
    ${tasks.length ? `<div class="work-queue-list">${tasks.slice(0, 5).map(n => `<a class="work-queue-item" href="#/ncr/${n.id}">
      <span class="work-queue-main"><b>${esc(n.code)} · ${esc(n.title)}</b><span class="small muted">${esc(n.element || "Project-wide")} · ${esc(nextAction[n.status] || n.status)}</span></span>
      <span class="work-queue-side">${n.due_date && n.due_date < META.today ? '<span class="chip c-open">Overdue</span>' : chip(n.status)}<span aria-hidden="true">→</span></span></a>`).join("")}</div>`
      : '<p class="empty">No NCR decisions are waiting for your role.</p>'}
    <div class="work-queue-footer"><span>${tasks.length} decision${tasks.length === 1 ? "" : "s"} to review</span><span>${urgent} overdue NCR${urgent === 1 ? "" : "s"} project-wide</span></div>
  </section>`;
}

function renderNcrToolbar() {
  return `<div class="ncr-filters" role="group" aria-label="NCR filters">
    <label>Search NCRs<input type="search" id="ncr-query" placeholder="Code, title or element…" autocomplete="off"></label>
    <label>Status<select id="ncr-status"><option value="">All statuses</option>${STEPS.map(s => `<option value="${s}">${esc(STATUS[s][0])}</option>`).join("")}</select></label>
    <label>Severity<select id="ncr-severity"><option value="">All severities</option><option value="major">Major</option><option value="minor">Minor</option></select></label>
    <label>Source<select id="ncr-source"><option value="">All sources</option><option value="inspection">Inspection</option><option value="rig_data">Rig data</option><option value="audit">Audit</option></select></label>
    <label class="ncr-check"><input type="checkbox" id="ncr-mine"> Awaiting my role</label>
    <label class="ncr-check"><input type="checkbox" id="ncr-overdue"> Overdue only</label>
    <button type="button" class="btn sm" id="ncr-clear">Clear filters</button>
    <span class="small muted ncr-count" id="ncr-count" role="status" aria-live="polite"></span>
  </div>`;
}

function renderNcrMobileCards(list) {
  return `<div class="ncr-cards" aria-label="Non-conformity records">${list.map(n => {
    const overdue = n.status !== "closed" && n.due_date && n.due_date < META.today;
    return `<a class="ncr-mobile-record" href="#/ncr/${n.id}">
      <span class="row" style="justify-content:space-between"><b class="mono">${esc(n.code)}</b>${chip(n.status)}</span>
      <strong>${esc(n.title)}</strong>
      <span class="small muted">${esc(n.element || "Project-wide")} · ${esc(SRC[n.source] || n.source)}</span>
      <span class="row" style="justify-content:space-between">${sev(n.severity)}<span class="${overdue ? "ncr-late" : "small muted"}">${n.status === "closed" ? "Closed" : `Due ${esc(n.due_date || "not set")}${overdue ? " · overdue" : ""}`}</span></span>
    </a>`;
  }).join("")}</div>`;
}

function wireNcrFilters(list) {
  const controls = ["ncr-query", "ncr-status", "ncr-severity", "ncr-source", "ncr-mine", "ncr-overdue"].map(id => document.getElementById(id));
  const rows = Array.from(view.querySelectorAll(".ncr-table-panel tbody tr"));
  const cards = Array.from(view.querySelectorAll(".ncr-mobile-record"));
  const count = document.getElementById("ncr-count");
  const empty = document.getElementById("ncr-no-results");
  const clear = document.getElementById("ncr-clear");
  const role = USER;
  const allowed = { inspector: ["open"], quality: ["open", "dispositioned", "action"], engineer: ["contained"] }[role] || [];
  function update() {
    const [query, status, severity, source, mine, overdue] = controls;
    const q = query.value.trim().toLocaleLowerCase();
    let visible = 0;
    list.forEach((n, i) => {
      const matches = (!q || [n.code, n.title, n.element, n.source, n.severity].some(s => String(s || "").toLocaleLowerCase().includes(q)))
        && (!status.value || n.status === status.value)
        && (!severity.value || n.severity === severity.value)
        && (!source.value || n.source === source.value)
        && (!mine.checked || allowed.includes(n.status))
        && (!overdue.checked || (n.status !== "closed" && n.due_date && n.due_date < META.today));
      if (rows[i]) rows[i].hidden = !matches;
      if (cards[i]) cards[i].hidden = !matches;
      if (matches) visible++;
    });
    count.textContent = `${visible} of ${list.length} records`;
    empty.hidden = visible > 0;
  }
  controls.forEach(control => control.addEventListener(["checkbox", "select-one"].includes(control.type) ? "change" : "input", update));
  clear.addEventListener("click", () => {
    controls.forEach(control => { if (control.type === "checkbox") control.checked = false; else control.value = ""; });
    update();
    controls[0].focus();
  });
  update();
}

function installMobileNav() {
  const button = document.getElementById("mobile-menu-toggle");
  const nav = document.getElementById("main-nav");
  if (!button || !nav || button.dataset.bound === "1") return;
  button.dataset.bound = "1";
  const close = () => { nav.classList.remove("is-open"); button.setAttribute("aria-expanded", "false"); button.textContent = "Menu"; };
  button.addEventListener("click", () => {
    const open = nav.classList.toggle("is-open");
    button.setAttribute("aria-expanded", String(open));
    button.textContent = open ? "Close menu" : "Menu";
  });
  nav.addEventListener("click", event => { if (event.target.closest("a")) close(); });
  window.addEventListener("hashchange", close);
  document.addEventListener("keydown", event => { if (event.key === "Escape") close(); });
}

function enhanceInspectionForm(f, id) {
  const notes = f.querySelector(`#n-${id}`);
  const evidence = f.querySelector(`#ev-${id}`);
  const save = f.querySelector("[data-save]");
  const label = f.querySelector(`#ev-${id}`).previousElementSibling;
  notes.required = true;
  const helper = document.createElement("p");
  helper.className = "small muted";
  helper.setAttribute("role", "status");
  helper.textContent = "Select Pass or Fail to see what is required.";
  save.before(helper);
  function update() {
    const result = f.querySelector("[data-r].on")?.dataset.r;
    evidence.required = result === "pass";
    save.disabled = !result || !notes.value.trim() || (result === "pass" && !evidence.files.length);
    label.textContent = result === "pass" ? "Supporting evidence (required to pass)" : "Supporting evidence (optional for a failed inspection)";
    helper.textContent = result === "pass" ? (evidence.files.length ? "Ready to save: measurement notes and evidence provided." : "Attach a PDF or image to release this activity.") :
      result === "fail" ? "A failed inspection creates a linked NCR; describe the non-conformity." : "Select Pass or Fail to see what is required.";
  }
  notes.addEventListener("input", update);
  evidence.addEventListener("change", update);
  f.querySelectorAll("[data-r]").forEach(b => b.addEventListener("click", () => { f.querySelectorAll("[data-r]").forEach(x => x.setAttribute("aria-pressed", String(x === b))); update(); }));
  update();
  return update;
}

function organizeProjectSetup() {
  const grid = view.querySelector(".grid.g2e");
  const panels = grid ? Array.from(grid.children).filter(el => el.matches("section.panel")) : [];
  if (!panels.length) return;
  const nav = document.createElement("nav");
  nav.className = "setup-jumps";
  nav.setAttribute("aria-label", "Project setup sections");
  nav.innerHTML = `<span class="small muted">Jump to</span>${panels.map((panel, i) => {
    panel.id = `setup-section-${i + 1}`;
    return `<a href="#${panel.id}">${esc(panel.querySelector("h2")?.textContent || `Section ${i + 1}`)}</a>`;
  }).join("")}`;
  view.querySelector(".head")?.after(nav);
  nav.addEventListener("click", event => {
    const a = event.target.closest("a");
    if (!a) return;
    event.preventDefault();
    const section = view.querySelector(a.getAttribute("href"));
    section?.scrollIntoView({ behavior: "smooth", block: "start" });
    section?.querySelector("h2")?.setAttribute("tabindex", "-1");
    section?.querySelector("h2")?.focus({ preventScroll: true });
  });
}

function wireRigPreflight() {
  const input = document.getElementById("kcfile");
  const button = document.getElementById("kcup");
  if (!input || !button) return;
  button.disabled = true;
  button.dataset.preflightOk = "0";
  const status = document.createElement("p");
  status.className = "small muted";
  status.setAttribute("role", "status");
  status.textContent = "Choose a CSV file to check its size and header before importing.";
  input.after(status);
  const expected = ["column_no", "installed_on", "design_depth_m", "depth_m", "design_binder_kg_m", "binder_kg_m"];
  input.addEventListener("change", async () => {
    button.disabled = true;
    button.dataset.preflightOk = "0";
    const file = input.files?.[0];
    if (!file) { status.textContent = "No file selected."; return; }
    if (file.size > 2 * 1024 * 1024) { status.textContent = "File exceeds the 2 MB import limit."; status.className = "small ncr-late"; return; }
    if (!file.size) { status.textContent = "The selected file is empty."; status.className = "small ncr-late"; return; }
    status.textContent = "Checking CSV header…";
    status.className = "small muted";
    const firstLine = (await file.slice(0, 8192).text()).replace(/^\uFEFF/, "").split(/\r?\n/)[0];
    if (input.files?.[0] !== file) return;
    const columns = firstLine.split(",").map(v => v.trim().replace(/^"|"$/g, "").toLowerCase());
    if (columns.length !== expected.length || expected.some(s => !columns.includes(s))) {
      status.textContent = "CSV header mismatch. Check the six required columns shown above; no data was sent.";
      status.className = "small ncr-late";
      return;
    }
    status.textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KB · header recognised. The server will validate all rows before importing.`;
    button.dataset.preflightOk = "1";
    button.disabled = false;
  });
}
