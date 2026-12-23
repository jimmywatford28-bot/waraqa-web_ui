"use strict";
const $ = (id) => document.getElementById(id);
const ACTIVE = ["queued", "running"];
const ROLE_COLORS = {body: "#0f766e", matn: "#b45309", sharh: "#0369a1", marginalia: "#7c3aed", heading: "#be123c", header: "#64748b", pagenum: "#64748b", footnote: "#4d7c0f", poetry: "#c026d3", caption: "#0891b2", table: "#1d4ed8", figure_text: "#78716c", code: "#334155", other: "#94a3b8"};
const OUT_OF_FLOW = ["header", "pagenum", "figure_text", "other"];
const EXCLUDE = ["exclude_headers", "exclude_headings", "exclude_footnotes", "exclude_marginalia"];
const CHOOSABLE = ["body", "heading", "footnote", "marginalia", "header", "pagenum", "matn", "sharh", "caption", "other"];
const desktop = window.waraqaDesktop;  // only in the desktop app: folder dialogs
const DEFAULTS = {version: "v1", workers: 1, english: true, threshold: 0.3, crop: true, split: true};

let lang = localStorage.getItem("waraqa-lang") || (navigator.language.startsWith("ar") ? "ar" : "en");
if (!I18N[lang]) lang = "en";
let config = null, modelState = null, files = [], job = null, jobId = null, docIndex = 0, pageId = "", tab = "page", zoom = 1, showBoxes = true;
let pollTimer = null, paneKey = "", paneRequest = 0;
const t = (key) => I18N[lang][key] ?? key;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k in node && k !== "style") node[k] = v; else node.setAttribute(k, v);
  }
  node.append(...children);
  return node;
}
async function api(path, options) {
  let response;
  try { response = await fetch(path, options); } catch { throw new Error(t("serverDown")); }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    let host;
    try { const body = await response.json(); detail = body.detail || detail; host = body.host; } catch { /* not JSON */ }
    throw Object.assign(new Error(detail), {status: response.status, host});
  }
  return response;
}
const getJSON = async (path, options) => (await api(path, options)).json();
const fileSize = (n) => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
const note = (text, good = false) => { $("actionNote").textContent = text; $("actionNote").classList.toggle("good", good); };
const mode = () => document.querySelector("input[name=mode]:checked").value;

// ---------------------------------------------------------------- settings

function saveOptions() {
  localStorage.setItem("waraqa-options", JSON.stringify({version: $("version").value, workers: +$("workers").value, english: $("english").checked, threshold: +$("threshold").value, crop: $("crop").checked, split: $("split").checked}));
  showValues();
}
// Export choices belong to the finished run on screen; the last ones used are kept for new runs.
let exportDefaults = {}, exportShown = "";
const exportChoices = () => ({...Object.fromEntries(EXCLUDE.map((id) => [id, $(id).checked])), page_breaks: $("pageBreaks").checked, page_separator: $("separator").value});
const jobExport = () => Object.fromEntries(Object.keys(exportChoices()).map((k) => [k, job.settings[k] ?? (k === "page_separator" ? "" : false)]));
function showExport() {
  const book = job.settings.mode === "book", finished = ["complete", "completed_with_errors"].includes(job.status);
  const updating = book && !finished && ACTIVE.includes(job.status) && job.docs.some((d) => d.files.length) && job.completed_pages === job.total_pages;
  const applied = jobExport(), shown = job.id + JSON.stringify(applied);
  if (shown !== exportShown) {  // not on every poll: that would undo ticks that are not applied yet
    exportShown = shown;
    for (const id of EXCLUDE) $(id).checked = applied[id];
    $("pageBreaks").checked = applied.page_breaks; $("separator").value = applied.page_separator;
  }
  const edited = finished && job.docs.some((d) => d.edited);  // line types corrected since the files were made
  const changed = edited || (finished && JSON.stringify(exportChoices()) !== JSON.stringify(applied));
  if (edited) $("jobMessage").textContent = t("edited");
  const open = tab === "files" && book && (finished || updating);
  $("exportButton").hidden = !book || !finished || tab === "files";
  $("exportPanel").hidden = !open;
  $("applyAll").hidden = !project;
  $("excludeHint").textContent = t(project ? "excludeHintBook" : "excludeHint");
  $("exportFields").disabled = updating;
  $("applyExport").disabled = !changed;
  $("exportNote").textContent = t(updating ? "exportBusy" : changed ? "exportChanged" : "exportDone");
  $("bookZip").href = `api/jobs/${job.id}/results.zip`;
  $("bookZip").inert = $("pane").inert = open && (changed || updating);  // no downloads of files that do not match the ticks
}
function showValues() {
  $("workersValue").textContent = $("workers").value;
  $("thresholdValue").textContent = (+$("threshold").value).toFixed(2);
}
function setOptions(o) {
  if (config.versions.includes(o.version)) $("version").value = o.version;
  for (const id of ["workers", "threshold"]) $(id).value = o[id];
  for (const id of ["english", "crop", "split"]) $(id).checked = !!o[id];
  showValues();
}
function settings() {
  const m = mode();
  const common = {mode: m, version: $("version").value};
  if (m === "lines") return {...common, crop: $("crop").checked, split: $("split").checked};
  return {...common, pages: $("pages").value, title: $("bookTitle").value, combine: $("combine").checked, workers: +$("workers").value,
    english: $("english").checked, ...exportDefaults, layout_threshold: +$("threshold").value};
}
async function refreshModels() {
  try {
    modelState = await getJSON(`api/models?${new URLSearchParams({mode: mode(), version: $("version").value, english: $("english").checked})}`);
  } catch { modelState = null; }
  showModels();
}
function showModels() {
  $("modelPill").hidden = !modelState;
  if (!modelState) { $("modelStatus").replaceChildren(t("serverDown")); return; }
  const label = t(modelState.ready ? "ready" : "missing");
  $("modelPill").firstElementChild.className = "dot" + (modelState.ready ? " ready" : "");
  $("modelPillText").textContent = label;
  $("modelStatus").className = "models" + (modelState.ready ? " ready" : "");
  const missing = modelState.files.filter((f) => !f.ready).map((f) => f.name).join(", ");
  $("modelStatus").title = modelState.folder;
  $("modelStatus").replaceChildren(el("strong", {textContent: label}), missing ? `${t("missingLocal")} ${missing}` : "");
}
function showMode() {
  const lines = mode() === "lines";
  document.querySelectorAll("[data-mode=book]").forEach((n) => { n.hidden = lines; });
  showSource();
  $("modeHint").textContent = t(lines ? "hintLines" : "hintBook");
  const accepted = (config?.suffixes || []).filter((s) => !lines || s !== ".pdf");
  $("fileInput").accept = accepted.join(",");
  $("dropHint").textContent = accepted.map((s) => s.slice(1).toUpperCase()).join(" · ");
}
function showFolders() {
  for (const key of ["model_dir", "output_dir"]) {
    $(key).value = $(key).title = config.folders[key]; $(key).placeholder = t("folderDefault"); $(key).disabled = !config.folders_editable;
  }
  document.querySelectorAll("[data-browse]").forEach((b) => { b.hidden = !desktop; });
  $("folderNote").textContent = config.folders_editable ? "" : t("foldersLocked");
}
async function saveFolder(key, value) {
  const note = $("folderNote");
  try {
    config.folders = await getJSON("api/folders", {method: "PUT", headers: {"Content-Type": "application/json"}, body: JSON.stringify({[key]: value})});
    showFolders();
    note.className = "note"; note.textContent = t("foldersSaved");
    refreshModels();
  } catch (e) { note.className = "note error"; note.textContent = e.message; }
}
function applyLanguage() {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === "ar" ? "rtl" : "ltr";
  document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
  document.querySelectorAll("[data-i18n-label]").forEach((n) => { n.setAttribute("aria-label", t(n.dataset.i18nLabel)); n.title = t(n.dataset.i18nLabel); });
  $("langButton").textContent = t("other");
  $("themeButton").textContent = t(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  if (config) {
    showFolders();
    $("dataDir").replaceChildren(`${t("dataDir")} `, el("bdi", {textContent: config.data_dir}));
    if (config.custom_reader) $("version").options[0].textContent = t("readerCustom");
  }
  showMode(); showModels(); showFiles(); refreshHistory();
  showScan(); treeKey = "";
  if (project) showProject();
  paneKey = "";
  if (job) showJob();
}

// ---------------------------------------------------------------- files and runs

function addFiles(list) {
  const rejected = [];
  for (const f of list) {
    const suffix = "." + f.name.split(".").pop().toLowerCase();
    if (!config?.suffixes.includes(suffix)) rejected.push(f.name);
    else if (!files.some((x) => x.name === f.name && x.size === f.size && x.lastModified === f.lastModified)) files.push(f);
  }
  note(rejected.length ? `✕ ${rejected.join(", ")}` : "");
  showFiles();
}
function showFiles() {
  $("selectedFiles").replaceChildren(...files.map((f, i) => el("div", {className: "file-row"},
    el("div", {}, el("strong", {textContent: f.name, dir: "auto"}), el("small", {textContent: fileSize(f.size)})),
    el("button", {type: "button", className: "btn icon", textContent: "×", title: t("remove"), "aria-label": `${t("remove")}: ${f.name}`, onclick: () => { files.splice(i, 1); showFiles(); }}))));
  showSource();
}
async function run() {
  if (source() === "project") return openProjectFolder();
  if (batchMode()) return startBatch();
  $("runButton").disabled = true;
  note(t("uploading"));
  const form = new FormData();
  files.forEach((f) => form.append("files", f, f.name));
  form.append("settings_json", JSON.stringify(settings()));
  try {
    const created = await getJSON("api/jobs", {method: "POST", body: form});
    files = [];
    note("");
    openJob(created.id, created);
  } catch (e) { note(e.message); }
  showFiles();
}
async function refreshHistory() {
  let jobs, projects;
  try { [jobs, projects] = await Promise.all([getJSON("api/jobs"), getJSON("api/projects")]); } catch { return; }
  const date = (at) => new Date(at * 1000).toLocaleString(lang, {dateStyle: "short", timeStyle: "short"});
  const rows = [...projects, ...jobs].sort((a, b) => b.created - a.created);
  $("history").replaceChildren(...(rows.length ? rows.map((j) => "output_dir" in j ? projectRow(j, date(j.created)) : el("div", {className: "history-row" + (j.id === jobId ? " active" : "")},
    el("button", {type: "button", className: "open", onclick: () => { closeProject(); openJob(j.id); }},
      el("strong", {textContent: j.names.join(", "), dir: "auto"}),
      el("small", {textContent: `${t(j.status)} · ${t("count")(j.completed_pages, j.total_pages)} · ${date(j.created)}`})),
    ...(ACTIVE.includes(j.status) ? [] : [el("button", {type: "button", textContent: "×", title: t("del"), "aria-label": `${t("del")}: ${j.names[0]}`, onclick: () => removeJob(j.id)})]))) : [el("p", {className: "hint", textContent: t("noHistory")})]));
}
async function removeJob(id) {
  if (!confirm(t("delConfirm"))) return;
  try { await api(`api/jobs/${id}`, {method: "DELETE"}); } catch (e) { note(e.message); return; }
  if (id === jobId) closeJob();
  refreshHistory();
}
function closeJob() { clearTimeout(pollTimer); job = null; jobId = null; $("job").hidden = true; location.hash = ""; }
function openJob(id, known) {
  clearTimeout(pollTimer);
  jobId = id; docIndex = 0; pageId = ""; paneKey = ""; job = null;
  location.hash = project ? `${project.id}/${id}` : id;
  if (known) { job = known; showJob(); }
  poll(id);
}
async function poll(id) {
  try {
    const next = await getJSON(`api/jobs/${id}`);
    if (id !== jobId) return;
    const changed = next.status !== job?.status;
    job = next;
    showJob();
    if (changed) { refreshHistory(); refreshModels(); if (project) pollProject(); }
    if (ACTIVE.includes(job.status)) pollTimer = setTimeout(() => poll(id), 1000);
  } catch (e) {
    if (id !== jobId) return;
    if (job) { $("jobMessage").textContent = e.message; pollTimer = setTimeout(() => poll(id), 3000); }
    else { jobId = null; location.hash = ""; }
  }
}
async function jobAction(action, body) {
  const id = jobId;
  clearTimeout(pollTimer);
  try { await api(`api/jobs/${id}/${action}`, {method: "POST", ...(body && {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})}); } catch (e) { note(e.message); }
  if (id === jobId) poll(id);
}
function showJob() {
  const active = ACTIVE.includes(job.status);
  $("job").hidden = false;
  $("jobState").textContent = t(job.status);
  $("jobMessage").textContent = t(job.message);
  $("jobMessage").classList.toggle("error", job.status === "failed");
  $("stopButton").hidden = !active || !!project;  // a project is paused as a whole
  $("stopButton").disabled = job.message === "stopping";
  $("resumeButton").hidden = !["paused", "failed", "completed_with_errors"].includes(job.status);
  showExport();
  $("zipLink").hidden = active || (job.settings.mode === "book" && ["complete", "completed_with_errors"].includes(job.status)) || !job.docs.some((d) => d.files.length);
  $("zipLink").href = `api/jobs/${job.id}/results.zip`;
  const waiting = active && !job.total_pages;
  if (waiting) $("progress").removeAttribute("value"); else $("progress").value = job.total_pages ? job.completed_pages / job.total_pages : 0;
  $("progressCount").textContent = job.total_pages ? t("count")(job.completed_pages, job.total_pages) : "";
  const showDocs = job.docs.length > 1 || job.docs.some((d) => d.error);
  $("docProgress").replaceChildren(...(showDocs ? job.docs.map((d) => el("div", {}, el("b", {textContent: d.name, dir: "auto"}), ` ${t(d.status)}`, ...(d.total_pages ? [` · ${d.completed_pages}/${d.total_pages}`] : []), ...(d.error ? [el("div", {className: "error", style: "border:0;padding:0", textContent: d.error})] : []))) : []));

  const doc = job.docs[docIndex], lines = job.settings.mode === "lines";
  $("docSelect").hidden = job.docs.length < 2;
  $("docSelect").replaceChildren(...job.docs.map((d, i) => el("option", {value: i, textContent: d.name})));
  $("docSelect").value = docIndex;
  if (!doc.pages.some((p) => p.id === pageId) && pageId !== "all") pageId = doc.pages[0]?.id || "";
  const manySources = new Set(doc.pages.map((p) => p.source)).size > 1;
  const pageName = (p) => p.number === null ? p.source : (manySources ? `${p.source} · ` : "") + t("pageLabel")(p.number);
  $("pageSelect").replaceChildren(el("option", {value: "all", textContent: t("whole")}), ...doc.pages.map((p) => el("option", {value: p.id, textContent: pageName(p)})));
  $("pageSelect").value = pageId;
  const at = doc.pages.findIndex((p) => p.id === pageId);
  $("prevPage").disabled = at <= 0;
  $("nextPage").disabled = at < 0 || at >= doc.pages.length - 1;
  for (const id of ["prevPage", "pageSelect", "nextPage"]) $(id).hidden = lines || !doc.pages.length;
  document.querySelectorAll("[data-tab]").forEach((b) => {
    b.setAttribute("aria-selected", b.dataset.tab === tab);
    b.hidden = lines && ["preview", "markdown"].includes(b.dataset.tab);
  });
  // Only redraw when the shown content can have changed, so scrolling and selection survive the polling.
  const key = [job.id, docIndex, tab, pageId, doc.files.map((f) => f.size), lines ? doc.completed_pages : "", doc.pages.length > 0, active, doc.folder, JSON.stringify(EXCLUDE.map((k) => job.settings[k]))].join("|");
  if (key !== paneKey) { paneKey = key; return showPane(doc, lines); }
}

// ---------------------------------------------------------------- results

const empty = (text) => el("div", {className: "empty", textContent: text});
async function showPane(doc, lines) {
  const request = ++paneRequest, base = `api/jobs/${job.id}/docs/${docIndex}`;
  let content;
  try {
    if (tab === "files") content = outputList(doc, base);
    else if (!doc.pages.length) content = empty(t("waiting"));
    else if (lines) content = await lineResults(doc, base);
    else if (tab === "page") content = pageId === "all" ? empty(t("choosePage")) : pageView(await getJSON(`${base}/pages/${pageId}.json`), `${base}/pages/${pageId}`);
    else {
      const whole = pageId === "all", ready = !whole || doc.files.some((f) => f.name === "book.md");
      const version = `?${EXCLUDE.map((k) => +!!job.settings[k]).join("")}`;  // reload when the exports change
      const source = whole ? `${base}/files/book` : `${base}/pages/${pageId}`;
      if (!ready) content = empty(t("choosePage"));
      else if (tab === "preview") content = el("iframe", {src: `${source}.html${version}`, title: t("tabPreview"), sandbox: ""});
      else {
        const text = await (await api(`${source}.md`)).text();
        content = el("div", {}, el("div", {className: "toolbar"}, copyButton(() => text)), el("pre", {className: "source", textContent: text, dir: "rtl"}));
      }
    }
  } catch (e) { content = empty(e.message); paneKey = ""; }
  if (request === paneRequest) $("pane").replaceChildren(content);
}
function copyButton(text) {
  const button = el("button", {type: "button", className: "btn", textContent: t("copy")});
  button.onclick = async () => {
    let ok = true;
    try { await navigator.clipboard.writeText(text()); } catch {
      const area = el("textarea", {value: text()});
      document.body.append(area); area.select();
      ok = document.execCommand("copy");
      area.remove();
    }
    button.textContent = t(ok ? "copied" : "copyFailed");
    setTimeout(() => { button.textContent = t("copy"); }, 1600);
  };
  return button;
}
function outputList(doc, base) {
  if (!doc.files.length) return empty(t("noFiles"));
  const saved = doc.folder && el("div", {className: "saved"}, el("span", {}, `${t("savedIn")} `, el("bdi", {textContent: doc.folder})),
    ...(desktop ? [el("button", {type: "button", className: "btn", textContent: t("openFolder"), onclick: () => desktop.openFolder(doc.folder)})] : []));
  return el("div", {className: "outputs"}, ...(saved ? [saved] : []), ...doc.files.map((f) => el("a", {href: `${base}/files/${f.name}?download`, download: ""}, el("strong", {textContent: t("files")[f.name] || f.name}), el("small", {textContent: fileSize(f.size), dir: "ltr"}))));
}
async function lineResults(doc, base) {
  const rows = await Promise.all(doc.pages.map(async (p) => ({id: p.id, ...await getJSON(`${base}/pages/${p.id}.json`)})));
  return el("div", {}, el("div", {className: "toolbar"}, copyButton(() => rows.map((r) => r.text).join("\n"))),
    ...rows.map((r) => el("div", {className: "line-result"},
      el("div", {}, el("img", {src: `${base}/pages/${r.id}.jpg`, alt: r.file, loading: "lazy"}), el("div", {className: "note", textContent: r.file, dir: "auto"})),
      el("div", {}, el("p", {textContent: r.text || "—"}), el("div", {className: "note", textContent: `${t("confidence")}: ${Math.round(r.confidence * 100)}%`})))));
}
function pageView(page, path) {
  const svgNode = (name, attrs) => { const n = document.createElementNS("http://www.w3.org/2000/svg", name); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); return n; };
  const rectOf = ([x0, y0, x1, y1]) => ({x: x0, y: y0, width: Math.max(0, x1 - x0), height: Math.max(0, y1 - y0)});
  const svg = svgNode("svg", {viewBox: `0 0 ${page.width} ${page.height}`, preserveAspectRatio: "none"});
  const leftOut = [...OUT_OF_FLOW, ...EXCLUDE.filter((k) => job.settings[k]).map((k) => ({exclude_headers: "header", exclude_headings: "heading", exclude_footnotes: "footnote", exclude_marginalia: "marginalia"})[k])];
  const inOrder = [...new Set([...page.order, ...page.lines.keys()])];
  const boxes = new Map(), rows = new Map(), used = new Set(), fixed = new Set(page.fixed);
  let chosen = new Set(), last = null;
  // Click selects a line, Ctrl or ⌘ adds one, Shift adds a range.
  const select = (i, from, e = {}) => {
    if (e.shiftKey && last !== null) {
      const [a, b] = [inOrder.indexOf(last), inOrder.indexOf(i)].sort((x, y) => x - y);
      chosen = new Set(inOrder.slice(a, b + 1));
    } else if (e.ctrlKey || e.metaKey) {
      if (!chosen.delete(i)) chosen.add(i);
      last = i;
    } else { chosen = new Set([i]); last = i; }
    for (const map of [boxes, rows]) for (const [k, n] of map) n.classList.toggle("on", chosen.has(k));
    (from === "scan" ? rows : boxes).get(i)?.scrollIntoView({block: "nearest", inline: "nearest"});
  };
  const menu = (i, from) => (e) => {
    e.preventDefault();
    if (!chosen.has(i)) select(i, from);
    const lines = [...chosen], free = lines.filter((k) => !fixed.has(k));
    const same = new Set(lines.map((k) => page.lines[k].role));
    const back = free.filter((k) => k in page.detected);
    const auto = new Set(back.map((k) => page.detected[k]));
    showMenu(e, rows.get(i), free.length ? [
      ...CHOOSABLE.map((role) => ({label: role === "other" ? t("notText") : t("roles")[role], color: ROLE_COLORS[role], checked: same.size === 1 && same.has(role), action: () => setRoles(path, free, role)})),
      ...(back.length ? [{label: `${t("autoRole")}${auto.size === 1 ? ` (${t("roles")[[...auto][0]]})` : ""}`, action: () => setRoles(path, back, null)}] : []),
    ] : [], lines.length > 1 ? t("linesType")(lines.length) : t("lineType"));
  };
  for (const a of page.assets) svg.append(svgNode("rect", {...rectOf(a.box), class: "asset", style: `--role:${ROLE_COLORS.table}`}));
  for (const i of inOrder) {
    const line = page.lines[i], color = `--role:${ROLE_COLORS[line.role] || ROLE_COLORS.other}`;
    used.add(line.role);
    const rect = svgNode("rect", {...rectOf(line.box), style: color});
    rect.append(svgNode("title", {}));
    rect.firstChild.textContent = t("roles")[line.role];
    rect.onclick = (e) => select(i, "scan", e);
    rect.oncontextmenu = menu(i, "scan");
    svg.append(rect); boxes.set(i, rect);
    rows.set(i, el("button", {type: "button", "data-line": i, className: "line" + (leftOut.includes(line.role) ? " muted" : ""), style: color, onclick: (e) => select(i, "list", e), oncontextmenu: menu(i, "list")},
      el("span", {className: "role", textContent: t("roles")[line.role] + (i in page.detected ? ` · ${t("corrected")}` : "")}), el("span", {className: "text", textContent: line.text || "—"})));
  }
  const sheet = el("div", {className: "sheet" + (showBoxes ? "" : " plain")}, el("img", {src: `${path}.jpg`, alt: t("page")}), svg);
  const setZoom = (z) => { zoom = Math.min(4, Math.max(0.5, z)); sheet.style.width = `${zoom * 100}%`; percent.textContent = `${Math.round(zoom * 100)}%`; };
  const percent = el("span", {className: "note"});
  const toggle = el("input", {type: "checkbox", checked: showBoxes, onchange: (e) => { showBoxes = e.target.checked; sheet.classList.toggle("plain", !showBoxes); }});
  const button = (label, action) => el("button", {type: "button", className: "btn", textContent: label, onclick: action});
  setZoom(zoom);
  const text = () => inOrder.filter((i) => !leftOut.includes(page.lines[i].role)).map((i) => page.lines[i].text).join("\n");
  return el("div", {}, el("div", {className: "viewer"},
    el("div", {}, el("div", {className: "toolbar"}, button("−", () => setZoom(zoom - 0.25)), percent, button("+", () => setZoom(zoom + 0.25)), button(t("fit"), () => setZoom(1)), el("span", {className: "spacer"}), el("label", {className: "note"}, toggle, ` ${t("boxes")}`)), el("div", {className: "scan"}, sheet)),
    el("div", {}, el("div", {className: "toolbar"}, copyButton(text), el("span", {className: "note", textContent: t("roleHint")})), el("div", {className: "lines"}, ...(rows.size ? rows.values() : [empty(t("noLines"))])))),
    el("div", {className: "legend"}, ...[...used].map((r) => el("span", {}, el("i", {style: `--role:${ROLE_COLORS[r]}`}), t("roles")[r]))));
}

async function setRoles(path, lines, role) {
  const id = job.id, doc = docIndex;
  try {
    await api(`${path}/roles`, {method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify(Object.fromEntries(lines.map((i) => [i, role])))});
    note("");
  } catch (e) { note(e.message); return; }
  if (job?.id !== id) return;
  job.docs[doc].edited = true;
  if (project) pollProject();
  const places = () => [...document.querySelectorAll(".scan, .lines")];
  const at = places().map((n) => [n.scrollTop, n.scrollLeft]);
  paneKey = "";
  await showJob();
  places().forEach((n, k) => { if (at[k]) [n.scrollTop, n.scrollLeft] = at[k]; });
  places()[1]?.querySelector(`[data-line="${lines[0]}"]`)?.focus({preventScroll: true});
}
function showMenu(event, anchor, items, title) {
  const box = $("menu"), before = document.activeElement;
  const close = (refocus) => { box.hidden = true; box.replaceChildren(); if (refocus) before?.focus?.({preventScroll: true}); };
  box.replaceChildren(el("div", {className: "menu-title", textContent: title}), ...(items.length ? items.map((item) =>
    el("button", {type: "button", role: "menuitemradio", "aria-checked": !!item.checked, onclick: () => { close(true); item.action(); }},
      el("i", {style: `--role:${item.color || "transparent"}`}), item.label)) : [el("div", {className: "note", textContent: t("fixedLine")})]));
  box.hidden = false;
  const from = anchor.getBoundingClientRect(), byKey = !event.clientX && !event.clientY;
  const x = byKey ? from.left + 20 : event.clientX, y = byKey ? from.bottom : event.clientY;
  box.style.left = `${Math.max(6, Math.min(x, innerWidth - box.offsetWidth - 6))}px`;
  box.style.top = `${Math.max(6, Math.min(y, innerHeight - box.offsetHeight - 6))}px`;
  const buttons = [...box.querySelectorAll("button")];
  (buttons.find((b) => b.ariaChecked === "true") || buttons[0] || box).focus();
  box.onkeydown = (e) => {
    const step = {ArrowDown: 1, ArrowUp: -1}[e.key];
    if (step && buttons.length) { e.preventDefault(); buttons[(buttons.indexOf(document.activeElement) + step + buttons.length) % buttons.length].focus(); }
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); close(true); }
  };
  box.closeMenu = close;
}

// ---------------------------------------------------------------- events

function setTheme(theme) { document.documentElement.dataset.theme = theme; localStorage.setItem("waraqa-theme", theme); }
$("themeButton").onclick = () => { setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark"); $("themeButton").textContent = t(document.documentElement.dataset.theme === "dark" ? "light" : "dark"); };
$("langButton").onclick = () => { lang = lang === "ar" ? "en" : "ar"; localStorage.setItem("waraqa-lang", lang); applyLanguage(); };
$("configButton").onclick = () => $("drawer").showModal();
$("drawerClose").onclick = () => $("drawer").close();
$("drawer").onclick = (e) => { if (e.target === $("drawer")) $("drawer").close(); };
const showDrawer = (name) => {
  document.querySelectorAll("[data-drawer]").forEach((b) => b.setAttribute("aria-selected", b.dataset.drawer === name));
  document.querySelectorAll("[data-pane]").forEach((p) => { p.hidden = p.dataset.pane !== name; });
};
document.querySelectorAll("[data-drawer]").forEach((b) => { b.onclick = () => showDrawer(b.dataset.drawer); });
$("resetConfig").onclick = () => { setOptions({...DEFAULTS, version: $("version").value, workers: $("workers").value}); saveOptions(); refreshModels(); };
for (const id of ["workers", "threshold", "crop", "split"]) $(id).addEventListener("input", saveOptions);
for (const id of ["separator", "pageBreaks", ...EXCLUDE]) $(id).addEventListener("input", showExport);
for (const id of ["version", "english"]) $(id).addEventListener("change", () => { saveOptions(); refreshModels(); });
document.querySelectorAll("input[name=mode]").forEach((r) => { r.onchange = () => { showMode(); refreshModels(); }; });
for (const key of ["model_dir", "output_dir"]) $(key).onchange = () => saveFolder(key, $(key).value);
document.querySelectorAll("[data-browse]").forEach((b) => { b.onclick = async () => { const path = await desktop.chooseFolder($(b.dataset.browse).value); if (path) saveFolder(b.dataset.browse, path); }; });
$("dropZone").onclick = () => $("fileInput").click();
$("fileInput").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
const dropZone = $("dropZone");
document.addEventListener("dragover", (e) => { e.preventDefault(); dropZone.classList.add("drag"); });
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) dropZone.classList.remove("drag"); });
document.addEventListener("drop", (e) => { e.preventDefault(); dropZone.classList.remove("drag"); addFiles(e.dataTransfer.files); });
document.addEventListener("paste", (e) => { if (e.clipboardData.files.length) { e.preventDefault(); addFiles(e.clipboardData.files); } });
$("runButton").onclick = run;
projectEvents();
$("stopButton").onclick = () => jobAction("stop");
addEventListener("pointerdown", (e) => { if (!$("menu").hidden && !$("menu").contains(e.target)) $("menu").closeMenu(); });
for (const name of ["wheel", "resize", "blur"]) addEventListener(name, (e) => { if (!$("menu").hidden && !(e.target instanceof Node && $("menu").contains(e.target))) $("menu").closeMenu(); });
$("exportButton").onclick = () => { tab = "files"; showJob(); };
$("exportPanel").onsubmit = (e) => {
  e.preventDefault();
  if ($("applyExport").disabled) return;
  exportDefaults = exportChoices();
  localStorage.setItem("waraqa-exports", JSON.stringify(exportDefaults));
  jobAction("export", exportDefaults);
};
$("resumeButton").onclick = () => jobAction("resume");
$("docSelect").onchange = (e) => { docIndex = +e.target.value; pageId = ""; showJob(); };
$("pageSelect").onchange = (e) => { pageId = e.target.value; showJob(); };
const step = (by) => { const pages = job.docs[docIndex].pages; pageId = pages[pages.findIndex((p) => p.id === pageId) + by].id; showJob(); };
$("prevPage").onclick = () => step(-1);
$("nextPage").onclick = () => step(1);
document.querySelectorAll("[data-tab]").forEach((b) => { b.onclick = () => { tab = b.dataset.tab; showJob(); }; });

$("apiDocs").replaceChildren(...[
  ["POST", "/api/jobs", "Multipart form: one or more “files” and a “settings_json” field."],
  ["POST", "/api/projects", `Read every PDF below a folder: {"input_dir", "output_dir", "settings"}. Each one becomes a job.`],
  ["GET", "/api/projects/{project}", "State of every PDF. POST …/stop, …/resume or …/export for all of them; DELETE keeps the files."],
  ["POST", "/api/projects/open", `Open the project in a folder: {"output_dir"}. 409 when it is open on another computer; "force": true takes it over.`],
  ["PATCH", "/api/jobs/{job}", `Mark as reviewed: {"reviewed": true}. Corrections are added to the files.`],
  ["GET", "/api/jobs/{job}", "Status, finished pages and output files."],
  ["POST", "/api/jobs/{job}/stop", "Pause after the pages being read now."],
  ["POST", "/api/jobs/{job}/resume", "Continue from the saved pages."],
  ["POST", "/api/jobs/{job}/export", "Make the exports again with other exclude_…, page_breaks or page_separator values."],
  ["PATCH", "/api/jobs/{job}/docs/{n}/pages/{page}/roles", `Correct line types: {"3": "body"}, or null for the detected one. One of ${CHOOSABLE.join(", ")}. Then make the exports again.`],
  ["GET", "/api/jobs/{job}/docs/{n}/pages/{page}.json", "One page: lines, boxes, roles and order. Also .jpg, .html and .md."],
  ["GET", "/api/jobs/{job}/docs/{n}/files/{name}", "One output, for example book.epub."],
  ["GET", "/api/jobs/{job}/results.zip", "All outputs."],
  ["DELETE", "/api/jobs/{job}", "Delete a run and its files."],
].map(([method, path, text]) => el("div", {className: "api"}, el("b", {textContent: `${method} `}), el("code", {textContent: path}), el("p", {textContent: text}))));

(async () => {
  setTheme(localStorage.getItem("waraqa-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"));
  showDrawer("options");
  try {
    config = await getJSON("api/config");
    $("version").replaceChildren(...config.versions.map((v) => el("option", {value: v, textContent: v === "v1-int8" ? "v1-int8 · 14 MB" : v === "v1" ? "v1 · 24 MB" : v})));
    if (config.custom_reader) { $("version").replaceChildren(el("option", {value: config.versions[0]})); }
    $("workers").max = config.max_workers;
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem("waraqa-options")) || {}; } catch { /* unreadable */ }
    setOptions({...DEFAULTS, version: config.versions[0], ...saved});
    exportDefaults = {page_breaks: false, page_separator: config.page_separator, ...Object.fromEntries(EXCLUDE.map((k) => [k, !!saved[k]]))};
    try { Object.assign(exportDefaults, JSON.parse(localStorage.getItem("waraqa-exports"))); } catch { /* unreadable */ }
  } catch (e) { note(e.message); }
  applyLanguage();
  if (config) refreshModels();
  const [first, second] = location.hash.slice(1).split("/");
  if (!/^[0-9a-f]{32}$/.test(first)) return;
  if (second !== undefined) openProject(first, second); else openJob(first);
})();
