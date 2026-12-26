"use strict";
/* Win Disk Manager — interfaccia (vanilla JS, nessuna dipendenza) */

const TOKEN = document.querySelector('meta[name="token"]').content;
const $ = (id) => document.getElementById(id);

const st = {
  path: "/",
  hist: [],              // cartelle visitate, per il tasto Indietro
  listing: null,
  sortKey: "size",
  sortAsc: false,
  selected: new Set(),
  lastClicked: null,
  view: "list",
  tab: "overview",
  state: null,
  seq: -1,
  pollTimer: null,
  highlight: null,
  rowsData: [],
  programs: null,
  residues: null,
  bigFiles: null,
  forceWelcome: false,
};

// ------------------------------------------------------------------ icone
const ICONS = {
  folder: '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/>',
  file: '<path d="M6.5 3h7.5l4.5 4.5V21h-12z"/><path d="M14 3v4.5h4.5"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  disc: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="2.5"/>',
  package: '<path d="M3.5 7.5 12 3.5l8.5 4v9L12 20.5l-8.5-4z"/><path d="M3.5 7.5 12 11.5l8.5-4M12 11.5v9"/>',
  back: '<path d="M14.5 5.5 8 12l6.5 6.5"/>',
  up: '<path d="M12 19V5.5M6 11.5l6-6 6 6"/>',
  refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4.5H15"/>',
  search: '<circle cx="11" cy="11" r="6"/><path d="m19.5 19.5-4.2-4.2"/>',
  settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  help: '<circle cx="12" cy="12" r="8.5"/><path d="M9.7 9.6a2.4 2.4 0 0 1 4.7.6c0 1.6-2.4 2-2.4 3.6"/><path d="M12 16.8v.01"/>',
  lock: '<rect x="5.5" y="10.5" width="13" height="9.5" rx="1.5"/><path d="M8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5"/>',
  overview: '<rect x="4" y="4" width="7" height="7" rx="1.2"/><rect x="13" y="4" width="7" height="7" rx="1.2"/><rect x="4" y="13" width="7" height="7" rx="1.2"/><rect x="13" y="13" width="7" height="7" rx="1.2"/>',
  drive: '<rect x="3.5" y="13" width="17" height="6.5" rx="1.5"/><path d="M4 13.5 6.8 5.6A1.5 1.5 0 0 1 8.2 4.5h7.6a1.5 1.5 0 0 1 1.4 1.1L20 13.5M16.5 16.3h.01"/>',
  apps: '<rect x="4" y="5" width="16" height="14" rx="1.5"/><path d="M4 9h16M7 7h.01M9.5 7h.01"/>',
  broom: '<path d="M13.5 10.5 20 4M9 8.5l6.5 6.5-2 5.5H4.5L4 20l1.5-8.5z"/><path d="M8 20.5l1.5-3"/>',
};
const icon = (n) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ""}</svg>`;
function setIcon(id, name, label) { $(id).innerHTML = icon(name) + (label ? `<span>${label}</span>` : ""); }

// ------------------------------------------------------------------ utilità
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmtSize(b) {
  if (b === null || b === undefined) return "—";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, v = b;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i === 0 ? v : v.toFixed(v >= 100 ? 0 : v >= 10 ? 1 : 2)).toString().replace(".", ",") + " " + u[i];
}
function fmtNum(n) { return (n == null ? 0 : n).toLocaleString("it-IT"); }
function fmtDate(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toLocaleDateString("it-IT", { day: "2-digit", month: "2-digit", year: "numeric" }) + " " +
    d.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
}
function fmtTime(ts) {
  const d = new Date(ts * 1000);
  const today = new Date().toDateString() === d.toDateString();
  return (today ? "oggi" : d.toLocaleDateString("it-IT")) + " alle " + d.toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit" });
}
const EXT_NAMES = { exe: "Programma", msi: "Installer", msix: "Installer", iso: "Immagine disco", img: "Immagine disco",
  vhdx: "Disco virtuale", vhd: "Disco virtuale", dll: "Libreria", sys: "File di sistema", log: "Registro", txt: "Testo",
  pdf: "PDF", docx: "Documento", xlsx: "Foglio di calcolo", pptx: "Presentazione", lnk: "Collegamento", json: "JSON", ini: "Configurazione",
  mp4: "Video", mkv: "Video", mov: "Video", avi: "Video", mp3: "Audio", flac: "Audio", wav: "Audio",
  png: "Immagine", jpg: "Immagine", jpeg: "Immagine", heic: "Immagine", webp: "Immagine",
  zip: "Archivio", rar: "Archivio", "7z": "Archivio", crdownload: "Download parziale", part: "Download parziale" };
function typeOf(c) {
  if (c.is_link) return "Collegamento";
  if (c.is_dir) return parentOf(c.path) === "/" ? "Disco" : "Cartella";
  const m = /\.([A-Za-z0-9-]{1,10})$/.exec(c.name);
  if (!m) return "File";
  return EXT_NAMES[m[1].toLowerCase()] || "File " + m[1].toUpperCase();
}
function iconOf(c) {
  if (c.is_link) return "link";
  if (c.is_dir) return parentOf(c.path) === "/" ? "drive" : "folder";
  if (/\.(iso|img|vhdx?)$/i.test(c.name)) return "disc";
  if (/\.(msi|msix|zip|rar|7z)$/i.test(c.name)) return "package";
  return "file";
}
function parentOf(p) { if (p === "/") return "/"; const i = p.lastIndexOf("/"); return i <= 0 ? "/" : p.slice(0, i); }
function baseName(p) { return p === "/" ? "/" : p.slice(p.lastIndexOf("/") + 1); }
// Percorsi interni con la barra ("/C:/Users"), mostrati come li scrive Windows ("C:\\Users")
function disp(p) {
  if (p === "/") return "Questo PC";
  const s = p.slice(1).replace(/\//g, "\\");
  return s.length === 2 ? s + "\\" : s;
}
function plural(n, one, many) { return `${fmtNum(n)} ${n === 1 ? one : many}`; }

async function api(method, url, body) {
  const opt = { method, headers: { "X-Token": TOKEN } };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  let r;
  try { r = await fetch(url, opt); } catch (e) {
    throw new Error("L'app non risponde: chiudi questa finestra e avviala di nuovo.");
  }
  let data;
  try { data = await r.json(); } catch { data = { error: "Risposta non valida dal server locale" }; }
  if (r.status === 403 && /Token/.test(data.error || "")) {
    toast("L'app è stata riavviata: ricarico la pagina…", true);
    setTimeout(() => location.reload(), 1200);
  }
  if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}
const GET = (u) => api("GET", u);
const POST = (u, b) => api("POST", u, b || {});

let toastT;
function toast(msg, isErr) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toastT);
  toastT = setTimeout(() => t.classList.add("hidden"), isErr ? 8000 : 3200);
}

// ------------------------------------------------------------------ finestre
function modal(title, bodyHtml, actions) {
  $("modalTitle").textContent = title;
  $("modalBody").innerHTML = bodyHtml;
  const box = $("modalActions");
  box.innerHTML = "";
  (actions === undefined ? [{ label: "Chiudi", cls: "primary" }] : actions).forEach((a) => {
    const b = document.createElement("button");
    b.className = "btn " + (a.cls || "");
    b.textContent = a.label;
    b.onclick = async () => {
      if (a.onClick) {
        b.disabled = true;
        let keep;
        try { keep = await a.onClick(b); } finally { b.disabled = false; }
        if (keep === true) return;
      }
      closeModal();
    };
    box.appendChild(b);
  });
  $("modal").classList.remove("hidden");
  const first = box.querySelector(".primary");
  if (first && !$("modalBody").querySelector("input")) first.focus();
}
function closeModal() { $("modal").classList.add("hidden"); $("modalBody").innerHTML = ""; delete $("modal").dataset.locked; }
$("modal").addEventListener("mousedown", (e) => { if (e.target === $("modal") && !$("modal").dataset.locked) closeModal(); });
const WAIT = `<div class="progress indet"><div></div></div>`;

// ------------------------------------------------------------------ stato generale
async function refreshState() {
  try {
    const s = await GET("/api/state");
    st.state = s;
    renderState();
    const sess = s.session;
    if (sess && sess.seq !== st.seq) {
      st.seq = sess.seq;
      st.programs = null; st.residues = null; st.bigFiles = null;
      await refreshTab();
    }
  } catch (e) {
    $("dataStatus").innerHTML = `<span class="warn">${esc(e.message)}</span>`;
  } finally {
    clearTimeout(st.pollTimer);
    const scanning = !!(st.state && st.state.session && st.state.session.scan && st.state.session.scan.state === "running");
    st.pollTimer = setTimeout(refreshState, scanning ? 1000 : 4000);
  }
}

function renderState() {
  const s = st.state;
  const sess = s.session;
  const showWelcome = !sess || st.forceWelcome;
  if (showWelcome && $("welcome").classList.contains("hidden")) loadDrives();
  $("welcome").classList.toggle("hidden", !showWelcome);
  $("appMain").classList.toggle("hidden", showWelcome);
  $("side").classList.toggle("hidden", showWelcome);
  if (!sess) return;

  const sc = sess.scan;
  const running = sc && sc.state === "running";
  const failed = sc && sc.state === "failed";
  $("connName").textContent = sess.pc;
  $("connAddr").textContent = `${sess.os} · ${sess.drives.join(" ")}`;
  $("connDot").className = "dot " + (running ? "busy" : failed ? "off" : sc && sc.state === "done" ? "on" : "");
  $("connDot").title = running ? "Lettura in corso" : failed ? "Lettura non riuscita" : "Dati letti";

  // stato dei dati (in basso nella barra laterale)
  let html = "";
  if (sess.scanned_at) {
    html += `Dati di ${fmtTime(sess.scanned_at)}`;
    if (sess.from_cache && !running) html += ` · <span class="warn">salvati</span>`;
  } else if (!running) {
    html += `<span class="warn">Nessun dato</span>`;
  }
  if (sc && sc.state === "done" && sc.errors) html += `<br><button class="linkbtn" id="scanErrLink">${plural(sc.errors, "cartella non leggibile", "cartelle non leggibili")}</button>`;
  $("dataStatus").innerHTML = html;
  const el = $("scanErrLink");
  if (el) el.onclick = showScanErrors;

  $("scanBox").classList.toggle("hidden", !running);
  $("rescanBtn").disabled = running;
  if (running) {
    $("scanText").textContent = `Lettura${sc.phase ? ` (${sc.phase})` : ""}: ${fmtNum(sc.files)} file · ${fmtSize(sc.bytes)}`;
    $("scanText").title = sc.current || "";
  }

  const banner = $("banner");
  if (failed) {
    banner.className = "banner";
    banner.innerHTML = `<div class="b-txt"><b>Lettura non riuscita.</b> ${sess.scanned_at ? "Vedi i dati dell'ultima lettura riuscita." : ""}
      <span class="muted">${esc(sc.fatal || "")}</span></div>
      <div class="b-act"><button class="btn" id="bDrives">Scegli i dischi</button><button class="btn primary" id="bRetry">Riprova</button></div>`;
    $("bRetry").onclick = startScan;
    $("bDrives").onclick = () => { st.forceWelcome = true; renderState(); };
  } else if (sc && sc.state === "cancelled") {
    banner.className = "banner warn";
    banner.innerHTML = `<div class="b-txt">Lettura annullata${sess.scanned_at ? ": stai vedendo i dati precedenti" : ""}.</div>
      <div class="b-act"><button class="btn" id="bRetry">Riscansiona</button></div>`;
    $("bRetry").onclick = startScan;
  } else {
    banner.className = "banner hidden";
  }

  const n = sess.residues || 0;
  $("resCount").textContent = n || "";
  $("resCount").className = "count" + (n ? " alert" : "");
  $("programsCount").textContent = sess.programs_count || "";
  renderSideDisks(sess);
  if (st.tab === "overview" && !running) renderOverview();
}

function diskMeter(d, cls) {
  if (!d.total) return "";
  const used = d.total - (d.free == null ? 0 : d.free);
  const filesPct = Math.min(100, (Math.min(d.size, used) / d.total) * 100);
  const otherPct = Math.max(0, Math.min(100 - filesPct, ((used - d.size) / d.total) * 100));
  return `<div class="meter ${cls || ""}"><div class="m-files" style="width:${filesPct}%"></div><div class="m-other" style="width:${otherPct}%"></div></div>`;
}
function renderSideDisks(sess) {
  const list = sess.storages || [];
  const box = $("sideDisks");
  if (!list.length) { box.innerHTML = `<div class="side-empty">In attesa della prima lettura</div>`; return; }
  box.innerHTML = list.map((d, i) => `<button data-disk="${i}" title="${esc(d.label)}">
      <div class="sd-top"><span class="sd-name">${esc(d.label)}</span>
      <span class="sd-free">${d.total ? fmtSize(d.free) + " liberi" : fmtSize(d.size)}</span></div>
      ${diskMeter(d)}</button>`).join("");
  box.querySelectorAll("[data-disk]").forEach((b) => (b.onclick = () => openFolder(list[+b.dataset.disk].path)));
}

// ------------------------------------------------------------------ scelta dei dischi
async function loadDrives() {
  const box = $("driveList");
  $("backToSess").classList.toggle("hidden", !(st.state && st.state.session));
  let r;
  try { r = await GET("/api/drives"); } catch (e) { box.innerHTML = `<div class="msg danger">${esc(e.message)}</div>`; return; }
  box.innerHTML = r.drives.map((d) => `<label><input type="checkbox" value="${esc(d.letter)}"${(r.chosen ? r.chosen.includes(d.letter) : d.kind === "fixed") ? " checked" : ""}>
      <span class="f-main">${esc(d.label)}<span class="sub">${fmtSize(d.free)} liberi di ${fmtSize(d.total)}${d.kind === "removable" ? " · USB" : ""}</span>
      ${diskMeter({ total: d.total, free: d.free, size: d.total - d.free })}</span></label>`).join("") || `<div class="msg warn">Nessun disco trovato.</div>`;
}
$("driveForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const drives = [...$("driveList").querySelectorAll("input:checked")].map((i) => i.value);
  try {
    st.state = await POST("/api/choose", { drives });
    st.seq = -1; st.path = "/"; st.hist = []; st.selected.clear(); st.listing = null; st.forceWelcome = false;
    st.programs = null; st.residues = null; st.bigFiles = null;
    setTab("overview");
    refreshState();
  } catch (err) { toast(err.message, true); }
});
$("backToSess").onclick = () => { st.forceWelcome = false; renderState(); refreshTab(); };
$("changeConnBtn").onclick = () => { st.forceWelcome = true; renderState(); };

async function openIn(body) { try { await POST("/api/open", body); } catch (e) { toast(e.message, true); } }
async function startScan() { try { await POST("/api/scan", { action: "start" }); refreshState(); } catch (e) { toast(e.message, true); } }
$("rescanBtn").onclick = startScan;
$("cancelScanBtn").onclick = async () => { await POST("/api/scan", { action: "cancel" }); refreshState(); };

// ------------------------------------------------------------------ sezioni
const NAV_ICONS = { overview: "overview", explore: "folder", programs: "apps", residues: "broom" };
document.querySelectorAll(".nav button").forEach((b) => {
  b.insertAdjacentHTML("afterbegin", icon(NAV_ICONS[b.dataset.tab]));
  b.onclick = () => setTab(b.dataset.tab);
});
function showTab(t) {
  st.tab = t;
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === t));
  document.querySelectorAll(".tab").forEach((d) => d.classList.toggle("hidden", d.id !== "tab-" + t));
}
function setTab(t) { showTab(t); refreshTab(); }
async function refreshTab() {
  if (!st.state || !st.state.session) return;
  if (st.tab === "explore") return loadListing(st.path, true);
  if (st.tab === "overview") {
    await Promise.all([ensure("programs", "/api/programs"), ensure("residues", "/api/residues"), ensure("bigFiles", "/api/bigfiles")]);
    return renderOverview();
  }
  if (st.tab === "programs") { await ensure("programs", "/api/programs"); return renderPrograms(); }
  if (st.tab === "residues") { await ensure("residues", "/api/residues"); return renderResidues(); }
}
async function ensure(key, url) {
  if (st[key]) return;
  try { st[key] = await GET(url); } catch { st[key] = {}; }
}
const programList = () => (st.programs && st.programs.programs) || [];
const residueList = () => (st.residues && st.residues.residues) || [];
function openFolder(p) { showTab("explore"); navigate(p); }
function goToPath(p) { showTab("explore"); st.highlight = p; navigate(parentOf(p), p); }

// ------------------------------------------------------------------ panoramica
function renderOverview() {
  const sess = st.state && st.state.session;
  const box = $("overview");
  if (!sess) return;
  if (!sess.has_data) {
    box.innerHTML = `<p class="note">Prima lettura dei dischi in corso: può volerci qualche minuto.
      Dalle volte successive vedrai subito i dati salvati mentre l'app li aggiorna.</p>`;
    return;
  }
  const disks = sess.storages || [];
  let html = `<div class="section"><h2>Dischi</h2><div class="card"><table class="tbl">
    <tr><th>Disco</th><th>Occupazione</th><th class="r">Libero</th><th class="r">Totale</th><th class="r">Letti dall'app</th></tr>` +
    disks.map((d, i) => `<tr class="click disk-row" data-go="${i}">
      <td><b>${esc(d.label)}</b></td>
      <td>${diskMeter(d, "lg")}</td>
      <td class="r"><b>${d.total ? fmtSize(d.free) : "—"}</b></td>
      <td class="r">${d.total ? fmtSize(d.total) : "—"}</td>
      <td class="r">${fmtSize(d.size)}<span class="sub">${fmtNum(d.files)} file</span></td></tr>`).join("") +
    `</table></div><div class="legend"><span><i style="background:var(--bar)"></i>File letti dall'app</span><span><i style="background:var(--bar-other)"></i>Sistema e altro</span><span><i style="background:var(--track)"></i>Libero</span></div></div>`;

  const progs = programList().slice(0, 6);
  const res = residueList().filter((r) => r.reclaimable);
  const big = (st.bigFiles && st.bigFiles.files) || [];
  html += `<div class="grid2"><div class="section"><h2>Programmi più grandi ${progs.length ? `<button class="linkbtn" id="goPrograms">Tutti (${programList().length})</button>` : ""}</h2>`;
  html += progs.length ? `<div class="card"><table class="tbl compact">${progs.map((g, i) => `<tr class="click" data-g="${i}">
      <td>${esc(g.name)}<span class="sub">${esc(programSub(g))}</span></td>
      <td class="r"><b>${fmtSize(g.total)}</b></td></tr>`).join("")}</table></div>` : `<p class="muted">Nessun programma trovato.</p>`;
  html += `</div><div class="section"><h2>Spazio recuperabile ${res.length ? `<button class="linkbtn" id="goRes">Vedi tutti</button>` : ""}</h2>`;
  html += res.length ? `<div class="card"><table class="tbl compact">
      <tr><td colspan="2"><b>${fmtSize(res.reduce((a, r) => a + r.size, 0))}</b> <span class="muted">in ${plural(res.length, "elemento", "elementi")}: temporanei, cache, vecchi installer e doppioni</span></td></tr>
      ${res.slice(0, 5).map((r) => `<tr class="click" data-file="${esc(r.path)}"><td>${esc(r.title)}<span class="sub mono">${esc(disp(r.path))}</span></td><td class="r">${fmtSize(r.size)}</td></tr>`).join("")}
    </table></div>` : `<p class="muted">Niente da recuperare.</p>`;
  html += `</div></div>`;
  if (big.length) html += `<div class="section" style="margin-top:26px"><h2>File più grandi</h2><div class="card"><table class="tbl compact">
      ${big.map((f) => `<tr class="click" data-file="${esc(f.path)}"><td>${esc(f.name)}<span class="sub mono">${esc(disp(parentOf(f.path)))}</span></td>
      <td class="r muted">${fmtDate(f.mtime)}</td><td class="r"><b>${fmtSize(f.size)}</b></td></tr>`).join("")}</table></div></div>`;
  box.innerHTML = html;
  box.querySelectorAll("[data-go]").forEach((tr) => (tr.onclick = () => openFolder(disks[+tr.dataset.go].path)));
  box.querySelectorAll("[data-g]").forEach((tr) => (tr.onclick = () => showProgram(progs[+tr.dataset.g])));
  box.querySelectorAll("[data-file]").forEach((tr) => (tr.onclick = () => goToPath(tr.dataset.file)));
  if ($("goRes")) $("goRes").onclick = () => setTab("residues");
  if ($("goPrograms")) $("goPrograms").onclick = () => setTab("programs");
}

// ------------------------------------------------------------------ programmi
function programSub(g) {
  return [g.source === "Windows" ? g.publisher : "", g.version, g.drive].filter(Boolean).join(" · ") || "Windows";
}
function sourceTag(g) { return g.source === "Windows" ? "" : `<span class="tag sm">${esc(g.source)}</span>`; }
function renderPrograms() {
  const list = programList();
  const box = $("programs");
  $("programsSum").textContent = list.length ? `${plural(list.length, "programma", "programmi")} · ${fmtSize(st.programs.total)}` : "";
  if (!list.length) { box.innerHTML = `<p class="muted">Nessun programma trovato, oppure la prima lettura non è ancora finita.</p>`; return; }
  box.innerHTML = `<div class="section" style="max-width:none"><div class="card"><table class="tbl">
    <tr><th>Programma</th><th>Disco</th><th class="r">Cartella</th><th class="r">Dati aggiuntivi</th><th class="r">Totale</th></tr>` +
    list.map((g, i) => `<tr class="click" data-g="${i}">
      <td><b>${esc(g.name)}</b>${sourceTag(g)}<span class="sub">${esc([g.publisher, g.version].filter(Boolean).join(" · "))}</span></td>
      <td>${esc(g.drive || "—")}</td>
      <td class="r">${g.estimated ? `<span class="muted" title="Dimensione dichiarata dal programma: la cartella non è nota o non è su un disco letto">${g.size ? "circa " + fmtSize(g.size) : "—"}</span>` : fmtSize(g.size)}</td>
      <td class="r">${g.extra_size ? fmtSize(g.extra_size) : `<span class="muted">—</span>`}</td>
      <td class="r"><b>${g.total ? fmtSize(g.total) : "—"}</b></td></tr>`).join("") + `</table></div></div>
    <p class="note">Le app del Microsoft Store non compaiono: Windows tiene chiusa la loro cartella.</p>`;
  box.querySelectorAll("[data-g]").forEach((tr) => (tr.onclick = () => showProgram(list[+tr.dataset.g])));
}
function showProgram(g) {
  const rows = [];
  if (g.path) rows.push([g.path, "Cartella del programma", g.size]);
  g.extra.forEach((e) => rows.push([e.path, "Dati aggiuntivi", e.size]));
  const where = g.source === "Windows" ? "Per toglierlo usa App installate di Windows" : `Per toglierlo usa ${g.source}`;
  modal(g.name, `<p class="muted" style="margin-top:-6px">${esc([g.source === "Windows" ? g.publisher : g.source, g.version].filter(Boolean).join(" · "))}</p>
    ${rows.length ? `<table class="tbl compact">${rows.map((r, i) => `<tr><td>${esc(r[1])}<span class="sub mono">${esc(disp(r[0]))}</span></td>
      <td class="r">${fmtSize(r[2])}</td><td class="r"><button class="btn sm" data-open="${i}">Mostra</button></td></tr>`).join("")}</table>`
    : `<p>Cartella non nota o non su un disco letto. ${g.size ? `Il programma dichiara circa ${fmtSize(g.size)}.` : ""}</p>`}
    <div class="msg info">${esc(where)}: eliminare solo la cartella lascia voci e collegamenti rotti.</div>`, [
    { label: "Apri App installate", onClick: async () => { await openIn({ target: "apps" }); return true; } },
    { label: "Chiudi", cls: "primary" },
  ]);
  $("modalBody").querySelectorAll("[data-open]").forEach((b) => (b.onclick = () => { closeModal(); goToPath(rows[+b.dataset.open][0]); }));
}

// ------------------------------------------------------------------ pulizia
const RES_KIND = { duplicate: "File doppio", installer: "Installer", partial: "Download", temp: "Temporanei", cache: "Cache", windows: "Windows" };
function renderResidues() {
  const list = residueList();
  const box = $("residues");
  const rec = list.filter((f) => f.reclaimable);
  const win = list.filter((f) => !f.reclaimable);
  $("resSum").textContent = rec.length ? `${plural(rec.length, "elemento", "elementi")} · ${fmtSize(rec.reduce((a, f) => a + f.size, 0))}` : "";
  const item = (f) => {
    const i = list.indexOf(f);
    return `<div class="res">
      <div class="res-title">${esc(f.title)}<span class="muted">${esc(f.is_dir ? RES_KIND[f.kind] : f.name)}</span></div>
      <div class="res-size">${fmtSize(f.size)}</div>
      <div class="res-path mono">${esc(disp(f.path))}</div>
      <div class="res-meta">${esc(f.detail)}${f.same_as ? ` Uguale a <span class="mono">${esc(disp(f.same_as))}</span>.` : ""}</div>
      <div class="res-act"><button class="btn sm" data-go="${i}">Mostra nei file</button>
        ${f.same_as ? `<button class="btn sm" data-same="${i}">Mostra l'altra copia</button>` : ""}
        ${f.open ? `<button class="btn sm" data-ext="${i}">${f.open === "recyclebin" ? "Apri il Cestino" : "Apri Archiviazione"}</button>` : ""}
        ${f.reclaimable ? `<button class="btn sm danger" data-del="${i}">${f.contents ? "Svuota…" : "Elimina…"}</button>` : ""}</div>
    </div>`;
  };
  const group = (title, kinds) => {
    const g = rec.filter((f) => kinds.includes(f.kind));
    return g.length ? `<div class="section"><h2>${title}</h2><div class="card">${g.map(item).join("")}</div></div>` : "";
  };
  let html = `<p class="note">Quello che di solito si può togliere senza conseguenze. L'app non elimina nulla da sola:
    prima di ogni azione vedi cosa verrà tolto e confermi.</p>`;
  html += rec.length ? group("Temporanei e cache", ["temp", "cache"]) + group("Installer e download", ["installer", "partial"]) + group("Doppioni", ["duplicate"])
    : `<div class="section"><p class="muted">Niente da pulire.</p></div>`;
  if (win.length) html += `<div class="section"><h2>Gestiti da Windows: non si eliminano da qui</h2><div class="card">${win.map(item).join("")}</div></div>`;
  box.innerHTML = html;
  const on = (attr, fn) => box.querySelectorAll(`[data-${attr}]`).forEach((b) => (b.onclick = () => fn(list[+b.dataset[attr]])));
  on("go", (f) => goToPath(f.path));
  on("same", (f) => goToPath(f.same_as));
  on("ext", (f) => openIn({ target: f.open }));
  on("del", (f) => prepareAndConfirm("delete", [f.path], { contents: f.contents }));
}

// ------------------------------------------------------------------ file: elenco
async function loadListing(path, keepSel, selectPath) {
  if (!st.state || !st.state.session) return;
  try {
    const l = await GET("/api/list?path=" + encodeURIComponent(path));
    if (!l.exists && !l.no_data && path !== "/") return loadListing(parentOf(path), false, selectPath);
    st.listing = l;
    if (l.exists) {
      if (st.path !== l.path) $("filter").value = "";
      st.path = l.path;
    }
    if (!keepSel) st.selected.clear();
    else {
      const names = new Set((l.children || []).map((c) => c.path));
      [...st.selected].forEach((p) => { if (!names.has(p)) st.selected.delete(p); });
    }
    if (selectPath) { st.selected.clear(); st.selected.add(selectPath); }
    renderCrumbs();
    renderRows();
    if (st.view === "map") renderTreemap();
  } catch (e) { toast(e.message, true); }
}
function navigate(path, selectPath, fromHistory) {
  if (!fromHistory && path !== st.path) { st.hist.push(st.path); if (st.hist.length > 100) st.hist.shift(); }
  if (!selectPath) st.highlight = null;
  loadListing(path, false, selectPath);
}
function goBack() { if (st.hist.length) navigate(st.hist.pop(), null, true); }

function renderCrumbs() {
  const p = st.path;
  const parts = p === "/" ? [] : p.slice(1).split("/");
  let html = `<a data-p="/">Questo PC</a>`;
  let acc = "";
  parts.forEach((x) => { acc += "/" + x; html += `<span class="sep">›</span><a data-p="${esc(acc)}">${esc(x)}</a>`; });
  $("crumbs").innerHTML = html;
  $("crumbs").querySelectorAll("a").forEach((a) => (a.onclick = () => navigate(a.dataset.p)));
  $("upBtn").disabled = p === "/";
  $("backBtn").disabled = !st.hist.length;
}

function sortedChildren() {
  const f = $("filter").value.trim().toLowerCase();
  let kids = [...((st.listing && st.listing.children) || [])];
  if (f) kids = kids.filter((c) => c.name.toLowerCase().includes(f) || (c.label || "").toLowerCase().includes(f));
  const k = st.sortKey, dir = st.sortAsc ? 1 : -1;
  kids.sort((a, b) => {
    let r = 0;
    if (k === "name") r = a.name.localeCompare(b.name, "it", { numeric: true, sensitivity: "base" });
    else if (k === "size") r = (a.size - b.size) || (a.is_dir - b.is_dir);
    else if (k === "type") r = typeOf(a).localeCompare(typeOf(b)) || a.name.localeCompare(b.name);
    else if (k === "mtime") r = (a.mtime || 0) - (b.mtime || 0);
    return r * dir;
  });
  return kids;
}

function tagsFor(c) {
  let b = "";
  if (c.residue) b += `<span class="tag warn" title="${esc(c.residue.title)}">recuperabile</span>`;
  if (c.contains_residues) b += `<span class="tag warn">${plural(c.contains_residues, "recuperabile", "recuperabili")} dentro</span>`;
  if (c.err) b += `<span class="tag danger" title="${esc(c.err)}">non leggibile</span>`;
  if (c.excluded) b += `<span class="tag" title="Esclusa nelle Impostazioni">non letta</span>`;
  else if (c.unread) b += `<span class="tag" title="Creata dopo l'ultima lettura: usa Rileggi per vederne il peso">nuova</span>`;
  if (c.cloud) b += `<span class="tag" title="Su questo PC non occupa spazio">solo su OneDrive</span>`;
  if (c.protection === "blocked" && parentOf(c.path) !== "/") b += `<span class="tag lock" title="Di sistema: protetto">${icon("lock")}</span>`;
  return b;
}

function renderRows() {
  const tbody = $("rows");
  const l = st.listing;
  const empty = $("emptyMsg");
  document.querySelectorAll(".files th[data-sort]").forEach((th) => {
    th.classList.toggle("sorted", th.dataset.sort === st.sortKey && th.textContent !== "Quota");
    th.classList.toggle("asc", st.sortAsc);
  });
  if (!l || l.no_data) {
    tbody.innerHTML = "";
    st.rowsData = [];
    empty.classList.remove("hidden");
    empty.textContent = "Prima lettura dei dischi in corso: l'elenco comparirà al termine.";
    updateSelectionUi();
    return;
  }
  const kids = sortedChildren();
  empty.classList.toggle("hidden", kids.length > 0);
  if (!kids.length) empty.textContent = l.err ? "Cartella non leggibile: " + l.err
    : l.excluded ? "Cartella vuota."
    : $("filter").value ? "Nessun elemento corrisponde al filtro." : "Cartella vuota.";
  const total = Math.max(1, l.size || 0);
  tbody.innerHTML = kids.map((c, i) => {
    const pct = (c.size / total) * 100;
    const sizeCell = c.is_link || c.excluded || c.unread ? `<span class="muted">—</span>` : fmtSize(c.size) +
      (c.is_dir && c.files !== null ? `<small>${fmtNum(c.files)} file</small>` : "");
    const cls = [c.is_dir ? "dir" : "file", st.selected.has(c.path) ? "sel" : "", st.highlight === c.path ? "flash" : ""].join(" ");
    return `<tr class="${cls}" data-i="${i}">
      <td><input type="checkbox" class="rchk" aria-label="Seleziona"${st.selected.has(c.path) ? " checked" : ""}></td>
      <td title="${esc(disp(c.path))}"><div class="nmcell">${icon(iconOf(c))}<div class="nmtext"><span class="nm">${esc(c.name)}</span>${tagsFor(c)}${c.label ? `<span class="game">${esc(c.label)}</span>` : ""}</div></div></td>
      <td class="size">${sizeCell}</td>
      <td>${c.is_link || c.excluded || c.unread ? "" : `<div class="share"><div class="meter ${c.is_dir ? "" : "file"}"><div style="width:${pct.toFixed(2)}%"></div></div><span class="pct">${pct >= 0.5 ? Math.round(pct) + "%" : pct > 0 ? "<1%" : ""}</span></div>`}</td>
      <td class="dim">${esc(typeOf(c))}</td>
      <td class="dim">${fmtDate(c.mtime)}</td></tr>`;
  }).join("");
  st.rowsData = kids;
  updateSelectionUi();
  if (st.highlight) {
    const tr = tbody.querySelector("tr.flash");
    if (tr) tr.scrollIntoView({ block: "center" });
  }
}

function rowSync() {
  document.querySelectorAll("#rows tr").forEach((r) => {
    const p = st.rowsData[+r.dataset.i].path;
    r.classList.toggle("sel", st.selected.has(p));
    r.querySelector(".rchk").checked = st.selected.has(p);
  });
  updateSelectionUi();
}
$("rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr");
  if (!tr) return;
  const i = +tr.dataset.i;
  const c = st.rowsData[i];
  if (e.target.classList.contains("rchk")) {
    if (e.target.checked) st.selected.add(c.path); else st.selected.delete(c.path);
  } else if (e.shiftKey && st.lastClicked !== null) {
    const [a, b] = [Math.min(st.lastClicked, i), Math.max(st.lastClicked, i)];
    for (let k = a; k <= b; k++) st.selected.add(st.rowsData[k].path);
  } else if (e.ctrlKey || e.metaKey) {
    if (st.selected.has(c.path)) st.selected.delete(c.path); else st.selected.add(c.path);
  } else if (e.target.classList.contains("nm") && (c.is_dir)) {
    return openItem(c);   // clic sul nome di una cartella = apri
  } else {
    st.selected.clear(); st.selected.add(c.path);
  }
  st.lastClicked = i;
  rowSync();
});
$("rows").addEventListener("dblclick", (e) => {
  const tr = e.target.closest("tr");
  if (!tr || e.target.classList.contains("rchk")) return;
  openItem(st.rowsData[+tr.dataset.i]);
});
function openItem(c) {
  if (c.is_dir) navigate(c.path);
  else openIn({ path: c.path });
}
$("rows").addEventListener("contextmenu", (e) => {
  const tr = e.target.closest("tr");
  if (!tr) return;
  e.preventDefault();
  const c = st.rowsData[+tr.dataset.i];
  if (!st.selected.has(c.path)) { st.selected.clear(); st.selected.add(c.path); rowSync(); }
  const n = st.selected.size;
  const items = [];
  if (n === 1 && c.is_dir) items.push({ t: "Apri", k: "Invio", f: () => openItem(c) });
  items.push({ t: "Rinomina…", k: "F2", f: () => startAction("rename"), off: n !== 1 });
  items.push({ t: "Sposta…", f: () => startAction("move") });
  if (n === 1) items.push({ t: "Mostra in Esplora file", f: () => openIn({ path: c.path }) });
  items.push({ t: "Rileggi dal disco", f: () => refreshPath(c.path) });
  items.push({ t: "Copia percorso", f: () => { if (navigator.clipboard) navigator.clipboard.writeText(disp(c.path)).then(() => toast("Percorso copiato")); } });
  items.push(null);
  items.push({ t: n > 1 ? `Elimina ${n} elementi…` : "Elimina…", k: "Canc", f: () => startAction("delete"), cls: "danger" });
  const m = $("ctxMenu");
  m.innerHTML = "";
  items.forEach((it) => {
    if (!it) { m.appendChild(document.createElement("hr")); return; }
    const b = document.createElement("button");
    b.innerHTML = `<span>${esc(it.t)}</span>${it.k ? `<span class="k">${it.k}</span>` : ""}`;
    b.disabled = !!it.off;
    if (it.cls) b.className = it.cls;
    b.onclick = () => { hideCtx(); it.f(); };
    m.appendChild(b);
  });
  m.classList.remove("hidden");
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.min(e.clientX, innerWidth - w - 8) + "px";
  m.style.top = Math.min(e.clientY, innerHeight - h - 8) + "px";
});
function hideCtx() { $("ctxMenu").classList.add("hidden"); }
document.addEventListener("click", (e) => { if (!e.target.closest("#ctxMenu")) hideCtx(); });
window.addEventListener("blur", hideCtx);

$("chkAll").addEventListener("change", (e) => {
  st.selected.clear();
  if (e.target.checked) (st.rowsData || []).forEach((c) => st.selected.add(c.path));
  rowSync();
});
document.querySelectorAll(".files th[data-sort]").forEach((th) => (th.onclick = () => {
  const k = th.dataset.sort;
  if (st.sortKey === k) st.sortAsc = !st.sortAsc;
  else { st.sortKey = k; st.sortAsc = k === "name" || k === "type"; }
  renderRows();
}));
$("filter").addEventListener("input", () => { renderRows(); if (st.view === "map") renderTreemap(); });
$("clearSelBtn").onclick = () => { st.selected.clear(); rowSync(); };

function updateSelectionUi() {
  const items = (st.rowsData || []).filter((c) => st.selected.has(c.path));
  const n = st.selected.size;
  const l = st.listing;
  if (n) {
    const size = items.reduce((a, c) => a + c.size, 0);
    $("selInfo").innerHTML = `<b>${n === 1 ? "1 selezionato" : n + " selezionati"}</b> · ${fmtSize(size)}`;
  } else if (l && !l.no_data) {
    $("selInfo").innerHTML = `${plural((st.rowsData || []).length, "elemento", "elementi")} · <b>${fmtSize(l.size)}</b>` +
      (l.files != null ? ` · ${fmtNum(l.files)} file` : "") + ` <span class="muted">· clic destro per le azioni</span>`;
  } else {
    $("selInfo").textContent = "";
  }
  $("selActions").classList.toggle("hidden", !n);
  $("renameBtn").disabled = n !== 1;
  $("chkAll").checked = n > 0 && n === (st.rowsData || []).length;
}

// ------------------------------------------------------------------ mappa (treemap squarified)
function squarify(items, x, y, w, h, out) {
  items = items.filter((i) => i.v > 0);
  if (!items.length) return;
  const total = items.reduce((a, i) => a + i.v, 0);
  const scale = (w * h) / total;
  let rest = items.map((i) => ({ ...i, a: i.v * scale }));
  while (rest.length) {
    const short = Math.min(w, h);
    let row = [rest[0]], best = worst(row, short), k = 1;
    while (k < rest.length) {
      const cand = row.concat(rest[k]);
      const wv = worst(cand, short);
      if (wv > best) break;
      row = cand; best = wv; k++;
    }
    const sum = row.reduce((a, r) => a + r.a, 0);
    if (w >= h) {
      const cw = sum / h; let cy = y;
      row.forEach((r) => { const rh = r.a / cw; out.push({ ...r, x, y: cy, w: cw, h: rh }); cy += rh; });
      x += cw; w -= cw;
    } else {
      const ch = sum / w; let cx = x;
      row.forEach((r) => { const rw = r.a / ch; out.push({ ...r, x: cx, y, w: rw, h: ch }); cx += rw; });
      y += ch; h -= ch;
    }
    rest = rest.slice(k);
  }
  function worst(row, s) {
    const sum = row.reduce((a, r) => a + r.a, 0);
    let mx = 0, mn = Infinity;
    row.forEach((r) => { mx = Math.max(mx, r.a); mn = Math.min(mn, r.a); });
    return Math.max((s * s * mx) / (sum * sum), (sum * sum) / (s * s * mn));
  }
}
function tileColor(c, i) {
  if (c.residue) return "hsl(34 62% 40%)";                                      // recuperabile
  if (!c.is_dir) return "hsl(40 4% 40%)";                                       // file
  return `hsl(214 42% ${44 - (i % 4) * 4}%)`;                                    // cartelle
}
function renderTreemap() {
  const box = $("treemap");
  const kids = sortedChildren().filter((c) => c.size > 0).sort((a, b) => b.size - a.size);
  const W = box.clientWidth, H = box.clientHeight;
  const rects = [];
  squarify(kids.map((c) => ({ c, v: c.size })), 0, 0, W, H, rects);
  const total = kids.reduce((a, c) => a + c.size, 0) || 1;
  box.innerHTML = rects.map((r, i) => {
    const c = r.c;
    const label = r.w > 56 && r.h > 30 ? `<div class="t">${esc(c.name)}</div><div class="s">${fmtSize(c.size)} · ${Math.round(c.size / total * 100)}%${c.label ? " · " + esc(c.label) : ""}</div>` : "";
    return `<div class="tm" data-i="${i}" style="left:${r.x}px;top:${r.y}px;width:${r.w}px;height:${r.h}px;background:${tileColor(c, i)}" title="${esc(c.name)} · ${fmtSize(c.size)}">${label}</div>`;
  }).join("") || `<div class="empty">Niente da mostrare.</div>`;
  box.querySelectorAll(".tm").forEach((d) => (d.onclick = () => {
    const c = rects[+d.dataset.i].c;
    if (c.is_dir) navigate(c.path);
    else { st.selected.clear(); st.selected.add(c.path); setView("list"); }
  }));
}
function setView(v) {
  st.view = v;
  $("viewList").classList.toggle("active", v === "list");
  $("viewMap").classList.toggle("active", v === "map");
  $("listView").classList.toggle("hidden", v !== "list");
  $("mapView").classList.toggle("hidden", v !== "map");
  if (v === "map") renderTreemap(); else renderRows();
}
$("viewList").onclick = () => setView("list");
$("viewMap").onclick = () => setView("map");
window.addEventListener("resize", () => { if (st.view === "map" && st.tab === "explore") renderTreemap(); });

$("upBtn").onclick = () => navigate(parentOf(st.path));
$("backBtn").onclick = goBack;
async function refreshPath(path) {
  try {
    const r = await POST("/api/refresh", { path });
    if (!r.ok) toast(r.error, true); else toast("Riletta dal disco");
    await refreshState();
  } catch (e) { toast(e.message, true); }
}
$("refreshDirBtn").onclick = async () => {
  if (st.path === "/") return startScan();   // tutti i dischi: lettura completa
  $("refreshDirBtn").disabled = true;
  await refreshPath(st.path);
  $("refreshDirBtn").disabled = false;
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") hideCtx();
  if (!$("modal").classList.contains("hidden")) { if (e.key === "Escape" && !$("modal").dataset.locked) closeModal(); return; }
  if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") {
    if (e.key === "Escape" && e.target.id === "filter") { e.target.value = ""; renderRows(); e.target.blur(); }
    return;
  }
  if (e.key === "F5") { e.preventDefault(); if (st.state && st.state.session) startScan(); return; }
  if (st.tab !== "explore") return;
  if (e.key === "Backspace") { e.preventDefault(); navigate(parentOf(st.path)); }
  if (e.key === "ArrowLeft" && e.altKey) { e.preventDefault(); goBack(); }
  if (e.key === "/") { e.preventDefault(); $("filter").focus(); }
  if (e.key === "Delete" && st.selected.size) startAction("delete");
  if (e.key === "F2" && st.selected.size === 1) startAction("rename");
  if (e.key === "Enter" && st.selected.size === 1) { const c = st.rowsData.find((x) => st.selected.has(x.path)); if (c) openItem(c); }
});

// ------------------------------------------------------------------ azioni
$("deleteBtn").onclick = () => startAction("delete");
$("renameBtn").onclick = () => startAction("rename");
$("moveBtn").onclick = () => startAction("move");

async function startAction(action) {
  const paths = [...st.selected];
  if (!paths.length) return;
  if (action === "rename") {
    const cur = baseName(paths[0]);
    modal("Rinomina", `<label class="fld">Nuovo nome per <span class="mono">${esc(disp(paths[0]))}</span></label>
      <input id="newName" style="width:100%" value="${esc(disp(cur))}">`, [
      { label: "Annulla" },
      { label: "Continua", cls: "primary", onClick: async () => { await prepareAndConfirm(action, paths, { new_name: $("newName").value }); return true; } },
    ]);
    setTimeout(() => {
      const i = $("newName"); if (!i) return;
      i.focus();
      const dot = i.value.lastIndexOf(".");
      i.setSelectionRange(0, dot > 0 ? dot : i.value.length);
      i.onkeydown = (e) => { if (e.key === "Enter") $("modalActions").querySelector(".primary").click(); };
    }, 30);
    return;
  }
  if (action === "move") {
    pickFolder(parentOf(paths[0]), async (dest) => prepareAndConfirm(action, paths, { dest }));
    return;
  }
  return prepareAndConfirm(action, paths, {});
}

async function pickFolder(start, done) {
  let cur = start;
  async function draw() {
    let l;
    try { l = await GET("/api/list?path=" + encodeURIComponent(cur)); } catch (e) { l = { children: [] }; }
    cur = l.path || cur;
    const dirs = (l.children || []).filter((c) => c.is_dir).sort((a, b) => a.name.localeCompare(b.name));
    $("modalBody").innerHTML = `<p class="muted" style="margin-top:-4px">Sullo stesso disco lo spostamento è immediato; verso un altro disco l'app copia i dati, li controlla e poi elimina l'originale.</p>
      <label class="fld">Destinazione</label><input id="destPath" class="mono" style="width:100%" value="${esc(disp(cur))}">
      <div class="folderpick">${cur !== "/" ? `<div data-p="${esc(parentOf(cur))}">${icon("up")}<span>Cartella superiore</span></div>` : ""}${dirs.map((d) => `<div data-p="${esc(d.path)}">${icon(iconOf(d))}<span>${esc(cur === "/" ? d.label || d.name : d.name)}</span></div>`).join("") || `<div class="muted">Nessuna sottocartella</div>`}</div>`;
    $("modalBody").querySelectorAll(".folderpick div[data-p]").forEach((d) => (d.onclick = () => { cur = d.dataset.p; draw(); }));
  }
  modal("Sposta in…", "", [
    { label: "Annulla" },
    { label: "Sposta qui", cls: "primary", onClick: async () => { await done($("destPath").value.trim()); return true; } },
  ]);
  await draw();
}

const ACTION_LABEL = { delete: "Eliminazione", move: "Spostamento", rename: "Rinomina" };

async function prepareAndConfirm(action, paths, extra) {
  modal("Controllo sul disco", `<p>Rileggo gli elementi dal disco prima di procedere.</p>${WAIT}`, []);
  $("modal").dataset.locked = "1";
  let plan;
  try {
    plan = await POST("/api/prepare", { action, paths, ...extra });
  } catch (e) {
    closeModal();
    modal("Impossibile procedere", `<div class="msg danger">${esc(e.message)}</div>`);
    return;
  }
  delete $("modal").dataset.locked;
  refreshState();
  const rows = plan.items.map((it) => {
    let note = "";
    if (!it.exists) note = `<span class="tag danger">non esiste più</span>`;
    else if (it.changed) note = `<span class="tag warn">cambiato</span>`;
    if (it.protection.level === "blocked") note += `<span class="tag danger">protetto</span>`;
    else if (it.protection.level === "warn") note += `<span class="tag warn">delicato</span>`;
    return `<tr><td><span class="mono">${esc(disp(it.path))}</span>${note}</td><td class="r">${it.exists ? fmtSize(it.size) : "—"}</td>
      <td class="r">${it.exists && it.files != null ? fmtNum(it.files) : "—"}</td></tr>`;
  }).join("");
  let html = "";
  if (plan.changed) html += `<div class="msg warn">Dall'ultima lettura qualcosa è cambiato: i valori qui sotto sono quelli letti adesso.</div>`;
  plan.items.filter((i) => i.protection.level !== "ok").forEach((i) => {
    html += `<div class="msg ${i.protection.level === "blocked" ? "danger" : "warn"}">${esc(i.protection.reason)}</div>`;
  });
  plan.problems.forEach((p) => (html += `<div class="msg danger">${esc(p)}</div>`));
  (plan.warnings || []).forEach((p) => (html += `<div class="msg warn">${esc(p)}</div>`));
  html += `<table class="tbl compact"><tr><th>Elemento</th><th class="r">Dimensione</th><th class="r">File</th></tr>${rows}</table>`;
  if (action === "delete" && !plan.blocked) {
    html += `<p class="total">Totale ${fmtSize(plan.total_size)} · ${fmtNum(plan.total_files)} file.</p>`;
    html += plan.can_recycle
      ? `<label class="fld check"><input type="checkbox" id="permanent"${plan.recycle_default ? "" : " checked"}> Elimina definitivamente, senza passare dal Cestino</label>
         <p class="muted">Nel Cestino gli elementi si possono recuperare, ma lo spazio si libera solo quando lo svuoti.</p>`
      : `<p class="muted">${plan.contents ? "Il contenuto viene eliminato" : "Questo disco non ha un Cestino: gli elementi vengono eliminati"} definitivamente.</p>`;
  } else if (action === "move") {
    html += `<p>Destinazione: <span class="mono">${esc(disp(plan.dest))}</span></p>`;
  } else if (action === "rename") {
    html += `<p>Nuovo nome: <span class="mono">${esc(plan.new_name)}</span></p>`;
  }
  if (plan.needs_typed_confirm && !plan.blocked) {
    html += `<label class="fld">Operazione delicata: per confermare scrivi <b>${esc(plan.confirm_word)}</b></label><input id="typedConfirm" autocomplete="off" spellcheck="false" style="width:100%">`;
  }
  const actions = [{ label: plan.blocked ? "Chiudi" : "Annulla", cls: plan.blocked ? "primary" : "" }];
  if (!plan.blocked) {
    actions.push({
      label: action === "delete" ? `${plan.contents ? "Svuota" : "Elimina"} ${fmtSize(plan.total_size)}` : action === "move" ? "Sposta" : "Rinomina",
      cls: action === "delete" ? "danger solid" : "primary",
      onClick: async () => {
        const typed = $("typedConfirm") ? $("typedConfirm").value : "";
        try {
          const job = await POST("/api/execute", { plan_id: plan.id, typed, permanent: !!($("permanent") && $("permanent").checked) });
          runJob(job);
        } catch (e) { toast(e.message, true); }
        return true;
      },
    });
  }
  const n = plan.items.length;
  const what = n === 1 ? "1 elemento" : `${n} elementi`;
  const title = plan.blocked ? "Operazione non consentita"
    : plan.contents ? "Svuotare la cartella?" : action === "delete" ? `Eliminare ${what}?` : action === "move" ? `Spostare ${what}?` : "Rinominare?";
  modal(title, html, actions);
  const tc = $("typedConfirm"); if (tc) tc.focus();
}

function runJob(job) {
  modal(ACTION_LABEL[job.kind] + " in corso", `<div class="progress"><div id="jobBar" style="width:0%"></div></div><p id="jobText" class="mono"></p><p id="jobNote" class="muted"></p>`, [
    { label: "Interrompi", cls: "danger", onClick: async () => { await POST("/api/job/cancel", { id: job.id }); return true; } },
  ]);
  $("modal").dataset.locked = "1";
  const tick = async () => {
    let j;
    try { j = await GET("/api/job?id=" + job.id); } catch (e) { setTimeout(tick, 1000); return; }
    const pct = j.total ? Math.min(100, (j.done / j.total) * 100) : 0;
    if ($("jobBar")) $("jobBar").style.width = pct.toFixed(1) + "%";
    if ($("jobText")) $("jobText").textContent = j.unit === "byte" ? (j.current || "") : `${fmtNum(j.done)} / ${fmtNum(j.total)} · ${j.current || ""}`;
    if ($("jobNote")) $("jobNote").textContent = j.note || "";
    if (j.state === "running") { setTimeout(tick, 600); return; }
    delete $("modal").dataset.locked;
    const okN = j.results.filter((r) => r.ok).length;
    const allOk = okN === j.results.length && !j.error;
    let html = j.error ? `<div class="msg danger">${esc(j.error)}</div>` : "";
    if (j.state === "cancelled") html += `<div class="msg warn">Operazione interrotta.</div>`;
    html += `<div class="msg ${allOk ? "ok" : "warn"}">${okN} di ${j.results.length} completati in ${j.elapsed} s.</div>`;
    j.results.filter((r) => !r.ok).forEach((r) => {
      html += `<div class="msg danger"><span class="mono">${esc(disp(r.path))}</span>: ${esc(r.error || "non completato")}
        ${(r.details || []).length ? `<details><summary>Dettagli</summary><div class="mono">${r.details.map(esc).join("<br>")}</div></details>` : ""}</div>`;
    });
    j.results.filter((r) => r.ok && r.details).forEach((r) => {
      html += `<div class="msg">${esc(r.note)}.<details><summary>Dettagli</summary><div class="mono">${r.details.map(esc).join("<br>")}</div></details></div>`;
    });
    modal(allOk ? "Fatto" : "Operazione terminata", html);
    st.selected.clear();
    refreshState();
  };
  tick();
}

// ------------------------------------------------------------------ impostazioni / guida / errori
$("settingsBtn").onclick = () => {
  const s = st.state.settings;
  modal("Impostazioni", `
    <label class="fld check"><input type="checkbox" id="setRecycle" ${s.recycle ? "checked" : ""}>
      Quando elimino, manda nel Cestino (si può cambiare ogni volta)</label>
    <label class="fld">Cartelle da non leggere, una per riga (* = qualsiasi nome)</label><textarea id="setExclude" placeholder="D:\\Backup">${esc((s.exclude || []).join("\n"))}</textarea>
    <label class="fld">Cartelle lette in parallelo (1–32; su un disco meccanico prova 2)</label><input id="setWorkers" type="number" min="1" max="32" value="${s.workers}">
    <p class="muted">Windows, il registro del profilo e le altre cartelle di sistema restano sempre protetti.</p>`, [
    { label: "Annulla" },
    { label: "Salva", cls: "primary", onClick: async () => {
      try {
        st.state = await POST("/api/settings", { workers: +$("setWorkers").value || 6, recycle: $("setRecycle").checked, exclude: $("setExclude").value.split("\n") });
        toast("Salvato: le cartelle da non leggere valgono dalla prossima lettura");
      } catch (e) { toast(e.message, true); return true; }
    } },
  ]);
};

$("helpBtn").onclick = () => modal("Guida", `<dl class="help">
  <dt>Panoramica</dt><dd>Spazio libero di ogni disco, programmi e file più grandi, spazio recuperabile.</dd>
  <dt>File</dt><dd>Come Esplora file, ma ogni cartella mostra quanto pesa. Doppio clic o clic sul nome per aprire una cartella,
    clic destro per le azioni. <kbd>Backspace</kbd> cartella superiore, <kbd>Alt</kbd>+<kbd>←</kbd> indietro,
    <kbd>/</kbd> filtra, <kbd>F2</kbd> rinomina, <kbd>Canc</kbd> elimina.</dd>
  <dt>Programmi</dt><dd>Programmi installati e giochi Steam, Epic e Xbox, con il peso vero della loro cartella.</dd>
  <dt>Pulizia</dt><dd>Temporanei, cache, vecchi installer, download interrotti e file doppi da almeno 50 MB.</dd>
  <dt>Come si leggono i numeri</dt><dd>La dimensione di una cartella è la somma dei file al suo interno. I collegamenti non vengono
    seguiti e i file presenti solo su OneDrive contano zero. La cartella Windows può risultare più grande del vero, perché
    lo stesso file vi compare con più nomi.</dd>
  <dt>Sicurezza</dt><dd>Prima di ogni modifica l'app rilegge il disco. Le cartelle di sistema sono bloccate; per quelle
    dei programmi va scritta una parola di conferma. Le azioni vengono registrate in actions.log.</dd>
  <dt>Aggiornare i dati</dt><dd><kbd>F5</kbd> o Riscansiona rilegge tutti i dischi; il pulsante accanto al filtro rilegge solo la cartella aperta.</dd>
  </dl>`);

async function showScanErrors() {
  const r = await GET("/api/scan_errors");
  modal("Cartelle non leggibili", `<p class="muted" style="margin-top:-4px">Windows non permette di leggere queste cartelle, di solito perché sono di sistema o di altri utenti.
    Per vederle, chiudi l'app e riaprila con clic destro → Esegui come amministratore.</p>
    <table class="tbl compact">${r.errors.map((e) => `<tr><td class="mono">${esc(disp(e.path))}</td><td class="muted">${esc(e.error)}</td></tr>`).join("")}</table>`);
}

// ------------------------------------------------------------------ avvio
setIcon("backBtn", "back");
setIcon("upBtn", "up");
setIcon("refreshDirBtn", "refresh");
setIcon("settingsBtn", "settings");
setIcon("helpBtn", "help");
setIcon("rescanBtn", "refresh", "Riscansiona");
document.querySelector(".search-ico").innerHTML = icon("search");
refreshState();
