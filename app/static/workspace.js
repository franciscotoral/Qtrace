/* Workspace helpers: accessible navigation, evidence and controlled records. */
"use strict";

function showLogin() {
  document.querySelector(".who").hidden = true;
  document.querySelector("#reset").hidden = true;
  document.querySelector("#main-nav").hidden = true;
  document.querySelector("#mobile-menu-toggle").hidden = true;
  document.querySelector("#view").innerHTML = `<section class="panel login-card"><span class="eyebrow">QTRACE · QUALITY WORKSPACE</span><h1>Welcome back</h1><p class="muted">Sign in to review records and approve work with your named account.</p><form id="login-form" class="form"><label>Username<input name="username" autocomplete="username" required maxlength="100"></label><label>Password<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label><button class="btn pri">Sign in</button><p id="login-error" role="alert"></p></form></section>`;
  document.querySelector("#login-form").addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.target.querySelector("button");
    button.disabled = true;
    try { await api("/api/auth/login", {body:Object.fromEntries(new FormData(event.target))}); await boot(); }
    catch (error) { document.querySelector("#login-error").textContent = error.message; }
    finally { button.disabled = false; }
  });
}

async function uploadEvidence(file, elementId, itemId, ncrId) {
  const data = new FormData();
  if (elementId != null) data.append("element_id", elementId);
  if (itemId != null) data.append("itp_item_id", itemId);
  if (ncrId != null) data.append("ncr_id", ncrId);
  data.append("file", file);
  return (await api("/api/evidence", {body:data})).id;
}

function wireElementControls(element) {
  view.insertAdjacentHTML("beforeend", `<section class="panel"><div class="panel-h"><div><span class="eyebrow">DELIVERY CONTROL</span><h2>Evidence & handover</h2></div><span class="chip ${element.handover_ready ? "c-closed" : "c-contained"}">${element.evidence_completeness}% evidence linked</span></div><p class="muted small">${element.missing_evidence.length} activities need evidence. Approval requires all activities accepted, all evidence linked and no open NCRs. Historical demo records are not treated as verified documents.</p>${pbar(element.evidence_completeness,element.handover_ready)}
    ${USER === "quality" ? `<button class="btn pri" id="approve-handover" ${element.handover_ready ? "" : "disabled"}>Approve & freeze handover</button>` : ""}
    ${element.handovers.map(h => `<a href="/api/handovers/${h.id}/download">Download revision ${h.revision} · ${esc(h.approved_by)} · ${esc(fmtDT(h.approved_at).slice(0,16))}</a>`).join("")}</section>`);
  $("#approve-handover")?.addEventListener("click", async event => {
    event.target.disabled = true;
    try { const result = await api(`/api/elements/${element.id}/handover`, {method:"POST"}); toast(`Handover revision ${result.revision} approved`); route(); }
    catch (error) { toast(error.message,true); event.target.disabled = false; }
  });
  view.querySelectorAll("[data-supplement]").forEach(button => button.addEventListener("click", () => {
    const file = document.createElement("input");
    file.type = "file"; file.accept = ".pdf,.jpg,.jpeg,.png,.webp";
    file.addEventListener("change", async () => {
      if (!file.files[0]) return;
      button.disabled = true;
      try {
        const id = await uploadEvidence(file.files[0], element.id, button.dataset.supplement);
        const data = new FormData(); data.append("evidence_id",id);
        await api(`/api/inspections/${button.dataset.inspection}/evidence`, {body:data});
        toast("Supplementary evidence linked; original decision retained"); route();
      } catch (error) { toast(error.message,true); button.disabled = false; }
    });
    file.click();
  }));
  if (USER === "engineer") view.querySelectorAll("[data-inspect]").forEach(button => { button.disabled = true; button.title = "Inspections are recorded by site inspectors or quality"; });
}

function enhanceTables() {
  view.querySelectorAll("table").forEach((table,index) => {
    if (!table.tBodies[0] || table.tBodies[0].rows.length < 4 || table.closest(".ncr-table-panel")) return;
    const toolbar = document.createElement("div"); toolbar.className = "table-tools";
    toolbar.innerHTML = `<label for="filter-${index}">Find in this table<input type="search" id="filter-${index}" placeholder="Search records…"></label><span class="small muted" role="status"></span>`;
    table.closest(".tbl")?.before(toolbar);
    const records = Array.from(table.tBodies[0].rows);
    const update = () => {
      const term = toolbar.querySelector("input").value.toLocaleLowerCase(); let visible = 0;
      records.forEach(row => { row.hidden = !row.textContent.toLocaleLowerCase().includes(term); if (!row.hidden) visible++; });
      toolbar.querySelector("span").textContent = `${visible} of ${records.length} records`;
    };
    toolbar.querySelector("input").addEventListener("input",update); update();
  });
  view.querySelectorAll("tr[data-href]").forEach(row => {
    row.tabIndex = 0; row.setAttribute("role","link");
    row.addEventListener("keydown", event => { if (event.key === "Enter") location.hash = row.dataset.href; });
  });
  document.querySelectorAll(".nav a").forEach(a => { if (a.classList.contains("on")) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current"); });
}

const field = (name,label,value="",type="text") => `<label>${label}<input name="${name}" type="${type}" value="${esc(value)}" required></label>`;
const option = (value,label) => `<option value="${value}">${esc(label)}</option>`;
function bindForm(id, action) {
  $(id).addEventListener("submit",async event => {
    event.preventDefault(); const button = event.target.querySelector('button[type="submit"]') || event.target.querySelector("button");
    button.disabled = true;
    try { await action(Object.fromEntries(new FormData(event.target)), event.target); toast("Record saved"); await registersView(); }
    catch (error) { toast(error.message,true); }
    finally { button.disabled = false; }
  });
}

async function registersView() {
  const [elements,requirements,itps] = await Promise.all([api("/api/elements"),api("/api/requirements"),api("/api/itps")]);
  const kc = elements.filter(e => e.type === "kc_area");
  view.innerHTML = `<div class="head"><div><span class="eyebrow">CONTROLLED PROJECT RECORDS</span><h1>Project setup</h1><p class="muted">Create new records and revisions. Existing inspection references are preserved.</p></div></div>
  <div class="grid g2e">
    <section class="panel"><h2>Design baselines</h2><p class="small muted">Production measurements are checked against a separately approved revision. Enter one column per line: identifier, depth in metres, binder in kg/m.</p>
    ${kc.length ? `<form id="design-form" class="form"><label>Element<select name="element_id">${kc.map(e=>option(e.id,e.code)).join("")}</select></label>${field("revision","New revision")}${field("reference","Approved drawing / specification reference")}<div class="grid g2e">${field("depth_tolerance","Depth tolerance, m","0.2","number")}${field("binder_ratio","Minimum binder ratio","0.95","number")}</div><label>Column schedule<textarea name="columns" required placeholder="H2-071,10.5,28&#10;H2-072,10.5,28"></textarea></label><button type="submit" class="btn pri" ${USER === "inspector" ? "disabled" : ""}>Save draft baseline</button></form><div id="design-list"></div>` : '<p>Create a KC element first.</p>'}</section>
    <section class="panel"><h2>Record an audit NCR</h2><p class="small muted">Project-level findings can be recorded here. Element findings must identify the affected activity.</p><form id="manual-ncr" class="form"><label>Scope<select name="element_id" id="audit-element"><option value="">Project-level audit</option>${elements.map(e=>option(e.id,e.code)).join("")}</select></label><label>Affected activity<select name="itp_item_id" id="audit-item"><option value="">Project-level</option></select></label><label>Requirement<select name="requirement_id">${requirements.map(r=>option(r.id,`${r.code} · ${r.title}`)).join("")}</select></label>${field("title","Finding")}<label>Description<textarea name="description" minlength="10" required></textarea></label><label>Severity<select name="severity"><option>minor</option><option>major</option></select></label>${field("due_date","Due date","","date")}<button type="submit" class="btn pri" ${USER === "engineer" ? "disabled" : ""}>Raise NCR</button></form></section>
    <section class="panel"><h2>Register a requirement</h2><form id="requirement-form" class="form">${field("code","Unique code (include revision for a revised record)")}${field("revision","Revision","A")}<label>Source<select name="source">${["Contract","Design","Permit","Standard"].map(x=>option(x,x)).join("")}</select></label>${field("reference","Source reference")}${field("title","Title")}<label>Requirement<textarea name="text" required></textarea></label>${field("owner","Owner")}${field("verification","Verification method")}<button type="submit" class="btn pri" ${USER !== "quality" ? "disabled" : ""}>Register requirement</button></form></section>
    <section class="panel"><h2>Add an element</h2><form id="element-form" class="form">${field("code","Element code")}${field("name","Name")}${field("package","Work package")}${field("chainage","Chainage / location")}<label>Applicable ITP<select name="itp_id">${itps.filter(i=>i.status==="approved").map(i=>option(i.id,`${i.code} · revision ${i.revision}`)).join("")}</select></label><button type="submit" class="btn pri" ${USER !== "quality" ? "disabled" : ""}>Create element</button></form></section>
    <section class="panel"><h2>Register an ITP revision</h2><p class="small muted">Create a new revision with its source requirements and required evidence. The final activity must be a hold point.</p><form id="itp-form" class="form">${field("code","Unique ITP code")}${field("title","Title")}${field("revision","Revision","A")}<label>Element type<select name="applies_to">${["foundation","kc_area","tunnel_section","other"].map(x=>option(x,x.replaceAll("_"," "))).join("")}</select></label><div id="itp-activities"></div><button type="button" id="add-activity" class="btn">Add activity</button><button type="submit" class="btn pri" ${USER !== "quality" ? "disabled" : ""}>Register ITP revision</button></form></section>
  </div>`;
  organizeProjectSetup();
  const drafts=[...requirements.filter(r=>r.status==="draft").map(r=>({...r,kind:"requirements"})),...itps.filter(r=>r.status==="draft").map(r=>({...r,kind:"itps"}))];
  view.insertAdjacentHTML("beforeend",`<section class="panel"><h2>Revisions awaiting approval</h2><p class="small muted">Authenticated mode requires a different reviewer. Existing elements retain their original ITP revision.</p>${drafts.length?drafts.map(r=>`<div class="mini"><b>${esc(r.code)} · revision ${esc(r.revision)}</b><span>${esc(r.title)}</span>${USER!=="inspector"?`<button class="btn sm" data-approve-record="${r.kind}/${r.id}">Approve revision</button>`:""}</div>`).join(""):'<p class="muted">No draft requirements or ITPs.</p>'}</section>`);
  view.querySelectorAll("[data-approve-record]").forEach(button=>button.addEventListener("click",async()=>{button.disabled=true;try{await api(`/api/registers/${button.dataset.approveRecord}/approve`,{method:"POST"});toast("Revision approved");registersView();}catch(error){toast(error.message,true);button.disabled=false;}}));
  document.querySelectorAll('#design-form input[type="number"]').forEach(i => {i.step="0.01";i.min="0";});
  if (kc.length) {
    const loadDesigns = async () => {
      const eid = $('#design-form select[name="element_id"]').value;
      const list = await api(`/api/elements/${eid}/designs`);
      $("#design-list").innerHTML = `<h3>Revisions</h3>${list.length ? list.map(d=>`<div class="mini"><b>${esc(d.revision)} · ${esc(d.status)}</b><span>${esc(d.reference)}</span><span class="small muted">${d.columns.length} columns · ${esc(d.approved_by || "Awaiting independent approval")}</span>${d.status === "draft" && USER === "engineer" ? `<button class="btn sm" data-approve-design="${d.id}">Approve baseline</button>` : ""}</div>`).join("") : '<p class="muted">No baseline registered.</p>'}`;
      view.querySelectorAll("[data-approve-design]").forEach(b => b.addEventListener("click",async()=>{ b.disabled=true; try { await api(`/api/designs/${b.dataset.approveDesign}/approve`,{method:"POST"}); await loadDesigns(); } catch(e){toast(e.message,true);b.disabled=false;} }));
    };
    $('#design-form select[name="element_id"]').addEventListener("change",loadDesigns); await loadDesigns();
    bindForm("#design-form",async d => {const eid=+d.element_id;delete d.element_id;d.depth_tolerance=+d.depth_tolerance;d.binder_ratio=+d.binder_ratio;d.columns=d.columns.trim().split(/\r?\n/).map(line=>{const [column_no,depth,binder]=line.split(",").map(x=>x.trim());return {column_no,depth:+depth,binder:+binder};});await api(`/api/elements/${eid}/designs`,{body:d});});
  }
  $("#audit-element").addEventListener("change",async event=>{ const e=event.target.value ? await api(`/api/elements/${event.target.value}`) : null; $("#audit-item").innerHTML=e ? e.items.map(i=>option(i.id,`${i.seq}. ${i.activity}`)).join("") : '<option value="">Project-level</option>'; });
  bindForm("#manual-ncr",d=>api("/api/ncrs",{body:{...d,element_id:d.element_id?+d.element_id:null,itp_item_id:d.itp_item_id?+d.itp_item_id:null,requirement_id:+d.requirement_id}}));
  bindForm("#requirement-form",d=>api("/api/requirements",{body:d}));
  bindForm("#element-form",d=>api("/api/elements",{body:{...d,itp_id:+d.itp_id,type:itps.find(i=>i.id===+d.itp_id).applies_to}}));
  const addActivity=()=> { const index=$("#itp-activities").children.length+1; $("#itp-activities").insertAdjacentHTML("beforeend",`<fieldset class="activity-input"><legend>Activity ${index}</legend>${field("activity","Activity")}${field("check_text","What to check")}${field("criteria","Acceptance criteria")}<label>Point type<select name="point_type"><option>R</option><option>W</option><option>H</option></select></label><label>Requirement<select name="requirement_id">${requirements.filter(r=>r.status==="approved").map(r=>option(r.id,r.code)).join("")}</select></label>${field("evidence","Required evidence")}<label>Check category<select name="check_kind"><option value="inspection">Inspection</option><option value="production_review">Production data review (KC)</option></select></label></fieldset>`); };
  $("#add-activity").addEventListener("click",addActivity);addActivity();addActivity();
  bindForm("#itp-form",(d,form)=>{const items=Array.from(form.querySelectorAll("fieldset")).map(set=>{const item={activity_sv:""};set.querySelectorAll("[name]").forEach(input=>item[input.name]=input.name==="requirement_id"?+input.value:input.value);return item;});return api("/api/itps",{body:{code:d.code,title:d.title,revision:d.revision,applies_to:d.applies_to,title_sv:"",items}});});
}
