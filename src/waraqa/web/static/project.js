"use strict";
// Projects: a folder of PDFs read one by one, and their review. Uses the helpers of app.js, which loads after this file.
let project = null, projectTimer = null, treeKey = "", treeRows = new Map(), treeFolders = [], scanned = null, scanRequest = 0;

// ---------------------------------------------------------------- new project

const source = () => mode() === "book" && config?.folders_editable ? document.querySelector("input[name=source]:checked").value : "files";
const batchMode = () => source() === "folder";
const postJSON = (path, body = {}) => getJSON(path, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
function showSource() {
  const from = source(), batch = from === "folder";
  $("sourceChoice").hidden = mode() !== "book" || !config?.folders_editable;
  $("filePicker").hidden = from !== "files"; $("folderPicker").hidden = !batch; $("projectPicker").hidden = from !== "project";
  document.querySelectorAll("[data-files-only]").forEach((n) => { n.hidden = from !== "files"; });
  $("browseInput").hidden = $("browseBatch").hidden = $("browseProject").hidden = !desktop;
  $("scanButton").hidden = !!desktop;  // choosing in the dialog, or Enter, already starts the search
  $("runButton").textContent = t({files: "run", folder: "runBatch", project: "openProject"}[from]);
  $("runButton").disabled = batch ? !scanned?.books.length : from === "project" ? !$("project_dir").value.trim() : !files.length;
}
async function scanFolder() {
  const path = $("input_dir").value.trim(), request = ++scanRequest;
  scanned = null; showScan(); showSource(); note("");
  if (!path) return;
  $("scanNote").textContent = t("scanning");
  try {
    const found = await getJSON("api/projects/scan", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({input_dir: path})});
    if (request !== scanRequest) return;
    scanned = found;
    $("input_dir").value = found.input_dir; $("batch_dir").value = found.output_dir;
  } catch (e) { if (request === scanRequest) { showScan(); note(e.message); } return; }
  showScan(); showSource();
}
function showScan() {
  const books = scanned?.books || [];
  $("scanTree").hidden = $("batchOutput").hidden = !books.length;
  $("scanNote").textContent = !scanned ? "" : [
    books.length ? t("found")(books.length, new Set(books.map((b) => folderOf(b.path))).size, fileSize(books.reduce((sum, b) => sum + b.size, 0))) : t("noPdfs"),
    ...(scanned.unreadable.length ? [`${t("unreadable")} ${scanned.unreadable.slice(0, 5).join(", ")}${scanned.unreadable.length > 5 ? "…" : ""}`] : []),
  ].join(" — ");
  $("scanTree").replaceChildren(...folderTree(books, (b) => el("div", {className: "leaf"}, nameOf(b.path), el("small", {textContent: fileSize(b.size), dir: "ltr"}))).nodes);
}
async function startBatch() {
  $("runButton").disabled = true;
  try {
    const created = await getJSON("api/projects", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({input_dir: scanned.input_dir, output_dir: $("batch_dir").value, settings: settings(), copy_pdfs: $("copy_pdfs").checked})});
    scanned = null; $("input_dir").value = ""; showScan(); note("");
    showProjectView(created);
    refreshHistory();
  } catch (e) { note(e.message); }
  showSource();
}

async function openProjectFolder(path = $("project_dir").value) {
  $("runButton").disabled = true;
  try {
    let opened;
    try { opened = await postJSON("api/projects/open", {output_dir: path}); } catch (e) {
      if (e.status !== 409) throw e;
      if (!confirm(t("busyConfirm")(e.host || t("busyConfirmHere")))) return;
      opened = await postJSON("api/projects/open", {output_dir: path, force: true});
    }
    $("project_dir").value = ""; note("");
    showProjectView(opened);
    refreshHistory();
  } catch (e) { note(e.message); } finally { showSource(); }
}

// ---------------------------------------------------------------- folder tree

const folderOf = (path) => path.split("/").slice(0, -1).join("/");
const leafOf = (path) => path.split("/").pop();
const nameOf = (path) => el("strong", {title: path}, el("bdi", {textContent: leafOf(path)}));  // aligned with the page, whatever its language
// Folders as nested <details>; folders: [{path, node, note, books}], outer ones first.
function folderTree(books, leaf, extra = () => []) {
  const top = {children: []}, folders = new Map();
  const place = (path) => {
    if (!path) return top;
    if (folders.has(path)) return folders.get(path);
    const parent = place(folderOf(path)), info = el("small", {dir: "auto"});
    const body = el("div", {className: "branch"});
    const node = el("details", {open: books.length <= 40}, el("summary", {}, nameOf(path), info, ...extra(path)), body);
    const folder = {path, node, note: info, books: books.filter((b) => b.path.startsWith(`${path}/`)), children: {push: (n) => body.append(n)}};
    folders.set(path, folder);
    parent.children.push(node);
    return folder;
  };
  for (const b of books) place(folderOf(b.path)).children.push(leaf(b));
  for (const f of folders.values()) f.note.textContent = f.books.length;
  return {nodes: top.children, folders: [...folders.values()]};
}

// ---------------------------------------------------------------- open project

const currentBook = () => project?.books.find((b) => b.job === jobId);
const copying = () => project.copy_pdfs && project.copied + project.missing < project.total && !project.copy_error;
const waiting = (b) => b.status === "complete" && !b.reviewed;
async function openProject(id, book) {
  try { showProjectView(await getJSON(`api/projects/${id}`), book); note(""); } catch (e) { location.hash = ""; note(e.message); }
}
function showProjectView(data, book) {
  closeProject();
  project = data; treeKey = "";
  document.body.classList.add("in-project");
  const start = project.books.find((b) => b.job === book) || project.books.find(waiting) || project.books.find((b) => b.status === "running") || project.books[0];
  showProject();
  if (start) openBook(start.job); else location.hash = `${project.id}/`;
  followProject();
}
function closeProject() {
  if (!project) return;
  clearTimeout(projectTimer);
  project = null;
  document.body.classList.remove("in-project");
  $("projectCard").hidden = $("bookBar").hidden = true;
  closeJob();
  note("");
}
function followProject() {
  clearTimeout(projectTimer);
  if (project && (ACTIVE.includes(project.status) || copying())) projectTimer = setTimeout(pollProject, 2000);
}
async function pollProject() {
  const id = project?.id;
  if (!id) return;
  clearTimeout(projectTimer);
  try {
    const next = await getJSON(`api/projects/${id}`);
    if (project?.id !== id) return;
    const changed = ["status", "finished", "reviewed"].some((k) => next[k] !== project[k]);
    project = next;
    showProject();
    if (changed) refreshHistory();
    // A book opened while it was waiting or paused starts to change once its turn comes.
    const book = currentBook();
    if (book && job && !ACTIVE.includes(job.status) && book.status !== job.status) poll(jobId);
  } catch (e) {
    if (project?.id === id && [400, 409].includes(e.status)) { closeProject(); refreshHistory(); note(e.message); return; }  // its folder went away, or another computer took it
    if (project?.id === id) $("projectNote").textContent = e.message;
    projectTimer = setTimeout(pollProject, 4000); return;
  }
  followProject();
}
async function projectAction(action, body) {
  const id = project.id;
  try {
    const next = await getJSON(`api/projects/${id}/${action}`, {method: "POST", ...(body && {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})});
    if (project?.id !== id) return false;
    project = next; showProject(); followProject(); refreshHistory();
    if (jobId) { clearTimeout(pollTimer); poll(jobId); }
    return true;
  } catch (e) { note(e.message); return false; }
}
function openBook(id) {
  note("");
  openJob(id);
  for (const f of treeFolders) if (f.books.some((b) => b.job === id)) f.node.open = true;
  showProject();
  const tree = $("projectTree"), row = treeRows.get(id)?.button;
  if (!row) return;  // scroll the tree only, never the whole page
  const box = tree.getBoundingClientRect(), at = row.getBoundingClientRect();
  if (at.top < box.top) tree.scrollTop -= box.top - at.top + 8;
  else if (at.bottom > box.bottom) tree.scrollTop += at.bottom - box.bottom + 8;
}
function showProject() {
  const key = project.id + lang;
  if (key !== treeKey) {  // rows are updated in place afterwards, so scrolling and keyboard focus survive
    treeKey = key; treeRows = new Map();
    const tree = folderTree(project.books, (b) => {
      const state = el("small", {}), button = el("button", {type: "button", className: "leaf", onclick: () => openBook(b.job)}, nameOf(b.path), state);
      treeRows.set(b.job, {button, state});
      return button;
    }, (path) => desktop ? [el("button", {type: "button", className: "open-folder", textContent: "↗", title: t("openThis"), "aria-label": `${t("openThis")}: ${path}`, onclick: (e) => { e.preventDefault(); desktop.openFolder(`${project.output_dir}/${path}`); }})] : []);
    treeFolders = tree.folders;
    $("projectTree").replaceChildren(...tree.nodes);
  }
  const books = new Map(project.books.map((b) => [b.job, b]));
  for (const [id, row] of treeRows) {
    const b = books.get(id);
    if (!b) { row.button.hidden = true; continue; }
    const state = b.status === "complete" ? (b.reviewed ? "reviewed" : "toReview") : b.status;
    row.button.className = `leaf ${state}` + (id === jobId ? " on" : "");
    row.button.ariaCurrent = id === jobId ? "true" : null;
    row.state.textContent = [t(state), ...(b.total_pages && b.status !== "complete" ? [`${b.completed_pages}/${b.total_pages}`] : []), ...(b.edited ? [t("notInFiles")] : [])].join(" · ");
    row.button.title = b.error;
    row.button.classList.toggle("problem", !!b.error);
  }
  for (const f of treeFolders) {
    const inside = f.books.map((b) => books.get(b.job)).filter(Boolean);
    f.note.textContent = `${inside.filter((b) => b.reviewed).length}/${inside.length}`;
    f.note.title = t("reviewed");
    const open = f.node.querySelector(":scope > summary .open-folder");
    if (open) open.hidden = !inside.some((b) => b.folder);
  }
  const active = ACTIVE.includes(project.status), stopping = project.books.some((b) => b.stopping);
  $("projectCard").hidden = false;
  $("projectName").textContent = $("projectName").title = project.name;
  $("projectState").textContent = stopping ? t("stopping") : t(project.status);
  $("projectProgress").value = project.total ? project.finished / project.total : 0;
  $("projectCount").textContent = t("booksRead")(project.finished, project.total, project.reviewed);
  $("projectNote").textContent = project.copy_error || "";
  $("findOriginals").hidden = !project.missing || !config.folders_editable;
  $("missingNote").textContent = t("missingPdfs")(project.missing);
  $("originals_dir").hidden = !!desktop; $("browseOriginals").textContent = t(desktop ? "findPdfs" : "findPdfsHere");
  $("portableNote").textContent = !project.portable ? t("notPortable") : copying() ? t("copying")(project.copied, project.total) : `${t("portable")}${project.copy_pdfs && project.copied === project.total ? ` ${t("pdfsInside")}` : ""}`;
  const canCopy = project.portable && project.missing < project.total && (!project.copy_pdfs || !!project.copy_error);
  $("portableButton").hidden = !config.folders_editable || !(canCopy || !project.portable);
  $("portableButton").disabled = !project.portable && ACTIVE.includes(project.status);
  $("portableButton").textContent = t(project.portable ? "addPdfs" : "makePortable");
  $("stopProject").hidden = !active; $("stopProject").disabled = stopping;
  $("resumeProject").hidden = active || !project.books.some((b) => ["paused", "failed"].includes(b.status));
  $("resumeProject").textContent = t(project.status === "paused" ? "resume" : "retryFailed");
  $("openOutput").hidden = !desktop;
  $("projectOutput").replaceChildren(`${t("projectOutput")} `, el("bdi", {textContent: project.output_dir}));

  const book = currentBook(), at = project.books.indexOf(book);
  $("bookBar").hidden = !book;
  if (!book) return;
  $("bookPath").textContent = book.path.split("/").join(" / ");
  $("prevBook").disabled = at <= 0; $("nextBook").disabled = at >= project.books.length - 1;
  $("review").hidden = book.reviewed; $("unreview").hidden = !book.reviewed;
  $("review").disabled = book.status !== "complete";
}
async function setReviewed(reviewed) {
  const id = jobId;
  try { await api(`api/jobs/${id}`, {method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({reviewed})}); } catch (e) { note(e.message); return; }
  await pollProject();
  if (!project || jobId !== id) return;
  const at = project.books.findIndex((b) => b.job === id);
  const next = reviewed && [...project.books.slice(at + 1), ...project.books.slice(0, at)].find(waiting);
  if (next) openBook(next.job);
  else { poll(id); if (reviewed) note(t("noneLeft"), true); }
}
async function changeProject(action, body) {
  const id = project.id;
  try {
    const next = await postJSON(`api/projects/${id}/${action}`, body);
    if (project?.id !== id) return;
    project = next; note(""); showProject(); followProject(); refreshHistory();
  } catch (e) { note(e.message); if (project) showProject(); }
}
function projectRow(p, date) {
  const away = !("total" in p);
  return el("div", {className: "history-row" + (p.id === project?.id ? " active" : "")},
    el("button", {type: "button", className: "open", onclick: () => p.status === "busy" ? openProjectFolder(p.output_dir) : openProject(p.id), title: p.output_dir}, el("strong", {textContent: p.name, dir: "auto"}), el("small", {textContent: away ? `${t(p.status === "missing" ? "missing_project" : "busy")}${p.host ? ` (${p.host})` : ""} · ${date}` : `${t(p.status)} · ${t("booksRead")(p.finished, p.total, p.reviewed)} · ${date}`})),
    ...(ACTIVE.includes(p.status) ? [] : [el("button", {type: "button", textContent: "×", title: t("delProject"), "aria-label": `${t("delProject")}: ${p.name}`, onclick: () => removeProject(p.id)})]));
}
async function removeProject(id) {
  if (!confirm(t("delProjectConfirm"))) return;
  try { await api(`api/projects/${id}`, {method: "DELETE"}); } catch (e) { note(e.message); return; }
  if (id === project?.id) closeProject();
  refreshHistory();
}

// ---------------------------------------------------------------- events, set by app.js when the helpers exist

function projectEvents() {
  document.querySelectorAll("input[name=source]").forEach((r) => { r.onchange = showSource; });
  $("input_dir").onchange = scanFolder;
  $("scanButton").onclick = scanFolder;
  $("browseInput").onclick = async () => { const path = await desktop.chooseFolder($("input_dir").value); if (path) { $("input_dir").value = path; scanFolder(); } };
  $("browseBatch").onclick = async () => { const path = await desktop.chooseFolder($("batch_dir").value); if (path) $("batch_dir").value = path; };
  $("project_dir").oninput = showSource;
  $("project_dir").onkeydown = (e) => { if (e.key === "Enter" && !$("runButton").disabled) openProjectFolder(); };
  $("browseProject").onclick = async () => { const path = await desktop.chooseFolder($("project_dir").value); if (path) { $("project_dir").value = path; openProjectFolder(); } };
  $("browseOriginals").onclick = async () => {
    const path = desktop ? await desktop.chooseFolder(project.input_dir) : $("originals_dir").value;
    if (path && project) changeProject("originals", {input_dir: path});
  };
  $("portableButton").onclick = () => {
    $("portableButton").disabled = true;
    if (!project.portable) $("portableNote").textContent = t("movingProject");
    changeProject(project.portable ? "copies" : "portable");
  };
  $("closeProject").onclick = () => { closeProject(); refreshHistory(); };
  $("stopProject").onclick = () => projectAction("stop");
  $("resumeProject").onclick = () => projectAction("resume");
  $("openOutput").onclick = () => desktop.openFolder(project.output_dir);
  const move = (by) => { const at = project.books.findIndex((b) => b.job === jobId); openBook(project.books[at + by].job); };
  $("prevBook").onclick = () => move(-1);
  $("nextBook").onclick = () => move(1);
  $("review").onclick = () => setReviewed(true);
  $("unreview").onclick = () => setReviewed(false);
  $("applyAll").onclick = async () => {
    exportDefaults = exportChoices();
    localStorage.setItem("waraqa-exports", JSON.stringify(exportDefaults));
    if (await projectAction("export", exportDefaults)) note(t("appliedAll"), true);
  };
}
