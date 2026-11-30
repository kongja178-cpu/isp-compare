const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fmt = (v, d = 0) => v == null ? "–" : (typeof v === "number" ? v.toFixed(d) : esc(v));
const SERIES_COLORS = ["#2f6fde", "#e0662f", "#1f9d55", "#8e6ad8", "#c93a7a", "#20a39e"];
const CHECKS = { page: "Page load (real browser)", http: "HTTP timing", dns: "DNS compare", ping: "Ping", tcp: "TCP ping", mtr: "MTR", speed: "Speed test (per link)" };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (!r.ok) {
    const e = new Error((await r.json().catch(() => ({}))).detail || r.statusText || `HTTP ${r.status}`);
    e.status = r.status;
    throw e;
  }
  return r.json();
}

/* ---------- tabs ---------- */
function showTab(name) {
  $$("nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$("main > section").forEach(s => s.hidden = s.id !== "tab-" + name);
  if (name === "runs") loadRuns();
  if (name === "trend") loadTrendTargets();
  // the laptop may have changed network since last time: always re-detect
  if (name === "new") loadInterfaces();
  if (name === "mtr") loadLiveLinks();
}
$$("nav button").forEach(b => b.onclick = () => showTab(b.dataset.tab));

/* ---------- new test ---------- */
function wifiLine(w) {
  if (!w) return "";
  return `<div class="small">📶 <b>${esc(w.ssid)}</b> · BSSID <span class="mono">${esc(w.bssid)}</span> · ${esc(w.band)} ch ${fmt(w.channel)} · ${esc(w.radio)}<br>
    RSSI <b>${fmt(w.rssi_dbm)} dBm</b>${w.rssi_estimated ? " (est.)" : ""} · signal ${fmt(w.signal_pct)}% · rx ${fmt(w.rx_mbps)} / tx ${fmt(w.tx_mbps)} Mbps</div>`;
}

async function loadInterfaces() {
  const box = $("#iface-list"), btn = $("#refresh-ifaces");
  box.innerHTML = `<div class="muted small" style="padding:8px 0">Detecting interfaces…</div>`;
  btn.disabled = true; btn.textContent = "Refreshing…";
  let list;
  try { list = await api("/api/interfaces"); }
  catch (e) {
    // one retry: a single failed fetch is usually the server restarting or busy
    await new Promise(r => setTimeout(r, 2000));
    try { list = await api("/api/interfaces"); }
    catch (e2) {
      box.innerHTML = `<div class="worst small" style="padding:8px 0">Interface detection failed: ${esc(e2.message)}. Is <span class="mono">python app.py</span> still running? Then click Refresh interfaces.</div>`;
      btn.disabled = false; btn.textContent = "Refresh interfaces";
      return;
    }
  }
  finally { btn.disabled = false; btn.textContent = "Refresh interfaces"; }
  if (!list.length) { box.innerHTML = `<div class="muted">No interface with a default gateway found.</div>`; return; }
  box.innerHTML = list.map((i, n) => `
    <div class="link-row" data-ip="${esc(i.ip)}" data-alias="${esc(i.alias)}">
      <input type="checkbox" ${(plat.multi_link && list.length > 1) || n === 0 ? "checked" : ""}>
      <div><b>${esc(i.alias)}</b> <span class="pill">${esc(i.media)}</span>
        <div class="muted small">${esc(i.desc)}</div></div>
      <input type="text" value="${esc(i.media)} – ${esc(i.alias)}" placeholder="label">
      <div class="small">
        <span class="mono">${esc(i.ip)}/${fmt(i.prefix)}</span> → gw <span class="mono">${esc(i.gateway)}</span>
        <span class="muted">(${esc(i.gateway_mac || "?")})</span><br>
        MAC <span class="mono">${esc(i.mac)}</span> · ${esc(i.link_speed)} · DNS ${esc(i.dns.join(", ") || "–")}
        ${wifiLine(i.wifi)}${cellLine(i.cell)}
      </div>
    </div>`).join("") + (plat.multi_link ? "" : `<div class="muted small" style="padding-top:6px">On ${esc(plat.platform)} only the active network can be tested, one link per run: run once on Wi-Fi, switch to mobile data, run again, then compare the two runs.</div>`);
}
const cellLine = c => c ? `<br>Mobile: ${esc(c.operator)} · ${esc(c.network_type)}${c.rsrp_dbm != null ? ` · RSRP ${fmt(c.rsrp_dbm)} dBm` : c.dbm != null ? ` · ${fmt(c.dbm)} dBm` : ""}` : "";
$("#refresh-ifaces").onclick = loadInterfaces;

async function loadSavedLists() {
  const lists = await api("/api/target-lists");
  const sel = $("#saved-lists");
  sel.innerHTML = `<option value="">Load saved list…</option>` +
    Object.keys(lists).map(n => `<option>${esc(n)}</option>`).join("");
  sel.onchange = () => { if (sel.value) $("#targets").value = lists[sel.value].join("\n"); };
}
$("#save-list").onclick = async () => {
  const targets = $("#targets").value.split("\n").map(s => s.trim()).filter(Boolean);
  if (!targets.length) return $("#start-msg").textContent = "Add targets first, then save them as a list.";
  const name = window.prompt ? prompt("Name for this target list:") : null;
  if (!name || !name.trim()) return;
  try {
    await api("/api/target-lists", { method: "POST", body: { name: name.trim(), targets } });
    $("#start-msg").textContent = `Saved list "${name.trim()}".`;
    loadSavedLists();
  } catch (e) { $("#start-msg").textContent = "Could not save the list: " + e.message; }
};

async function initSettings() {
  const d = await api("/api/defaults");
  $("#s-page").value = d.page_repeats;
  $("#s-speed").value = d.speed_seconds;
  $("#s-http").value = d.http_repeats; $("#s-ping").value = d.ping_count;
  $("#s-mtr").value = d.mtr_cycles; $("#s-hops").value = d.max_hops;
  loadSessions();
  $("#checks").innerHTML = Object.entries(CHECKS).filter(([k]) => k !== "page" || plat.page_load).map(([k, v]) =>
    `<label style="margin:0;color:var(--fg);font-size:13px"><input type="checkbox" value="${k}" ${d.checks.includes(k) ? "checked" : ""}> ${v}</label>`).join("");
}

let sessions = [];
async function loadSessions(select) {
  const d = await api("/api/sessions");
  sessions = d.sessions;
  const cur = select ?? $("#s-session").value;
  $("#s-session").innerHTML = `<option value="">none (logged out)</option>` +
    sessions.map(s => `<option value="${esc(s.name)}" ${s.name === cur ? "selected" : ""}>${esc(s.name)}</option>`).join("");
  showSession();
  return d.login;
}
function showSession() {
  const s = sessions.find(x => x.name === $("#s-session").value);
  $("#session-info").textContent = s ? `saved ${s.saved_at} · ${s.cookies} cookies · ${s.domains.slice(0, 4).join(", ")}${s.domains.length > 4 ? "…" : ""}${s.earliest_expiry ? ` · first cookie expires ${s.earliest_expiry}` : ""}` : "";
  $("#login-del").disabled = !s;
}
$("#s-session").onchange = showSession;
$("#login-new").onclick = () => {
  $("#login-box").hidden = !$("#login-box").hidden;
  if ($("#s-session").value) $("#login-name").value = $("#s-session").value;
};
$("#login-del").onclick = async () => {
  const n = $("#s-session").value;
  if (!n) return;
  if ($("#login-del").dataset.confirm !== n) {
    $("#login-del").dataset.confirm = n; $("#login-del").textContent = `Delete "${n}"?`;
    return setTimeout(() => { $("#login-del").dataset.confirm = ""; $("#login-del").textContent = "Delete"; }, 4000);
  }
  await api(`/api/sessions/${encodeURIComponent(n)}`, { method: "DELETE" });
  $("#login-del").dataset.confirm = ""; $("#login-del").textContent = "Delete";
  loadSessions("");
};
let loginTimer = null;
$("#login-open").onclick = async () => {
  const name = $("#login-name").value.trim(), url = $("#login-url").value.trim();
  if (!name || !url) return $("#login-msg").textContent = "Enter a session name and the login URL.";
  try {
    await api("/api/sessions/login", { method: "POST", body: { name, url } });
  } catch (e) { return $("#login-msg").textContent = e.message; }
  $("#login-done").disabled = false; $("#login-open").disabled = true;
  $("#login-msg").textContent = "Chrome is open — log in, then click Done (or close the window).";
  clearInterval(loginTimer);
  loginTimer = setInterval(async () => {
    let st;
    try { st = await loadSessions(name); }
    catch (e) { st = { status: "error", error: "dashboard not reachable (" + e.message + ")" }; }
    if (st.status === "open") return;
    clearInterval(loginTimer);
    $("#login-done").disabled = true; $("#login-open").disabled = false;
    $("#login-msg").textContent = st.status === "saved" ? `Login "${name}" saved — selected for page loads.` : `Login failed: ${st.error}`;
  }, 1500);
};
$("#login-done").onclick = () => api("/api/sessions/login/done", { method: "POST" })
  .catch(e => $("#login-msg").textContent = e.message);

let pollTimer = null, currentRun = null;
$("#start").onclick = async () => {
  const links = $$("#iface-list .link-row").filter(r => $("input[type=checkbox]", r).checked).map(r => ({
    label: $("input[type=text]", r).value.trim() || r.dataset.alias, src_ip: r.dataset.ip, iface: r.dataset.alias }));
  if ($("#default-route").checked)
    links.push({ label: $("#default-label").value.trim() || "Default route", src_ip: null });
  const targets = $("#targets").value.split("\n").map(s => s.trim()).filter(Boolean);
  const msg = $("#start-msg");
  if (!links.length) return msg.textContent = "Select at least one link.";
  if (!targets.length) return msg.textContent = "Add at least one target.";
  const LIM = { "s-page": [1, 10, "Page loads"], "s-speed": [3, 60, "Speed test seconds"], "s-http": [1, 20, "HTTP repeats"],
                "s-ping": [1, 100, "Ping count"], "s-mtr": [1, 100, "MTR cycles"], "s-hops": [1, 64, "Max hops"] };
  for (const [id, [lo, hi, name]] of Object.entries(LIM)) {
    const el = $("#" + id);
    if (el.closest("[hidden]")) continue;
    const v = el.value.trim() === "" ? NaN : +el.value;
    if (!Number.isInteger(v) || v < lo || v > hi) { el.focus(); return msg.textContent = `${name} must be a whole number from ${lo} to ${hi}.`; }
  }
  if (!$$("#checks input:checked").length) return msg.textContent = "Tick at least one check.";
  const settings = {
    page_repeats: +$("#s-page").value,
    speed_seconds: +$("#s-speed").value,
    http_repeats: +$("#s-http").value, ping_count: +$("#s-ping").value,
    mtr_cycles: +$("#s-mtr").value, max_hops: +$("#s-hops").value,
    checks: $$("#checks input:checked").map(c => c.value),
    page_session: $("#s-session").value,
  };
  try {
    const { id } = await api("/api/runs", { method: "POST", body: {
      name: $("#run-name").value || `Run ${new Date().toLocaleString()}`, notes: $("#run-notes").value,
      targets, links, settings } });
    msg.textContent = "";
    watchRun(id);
  } catch (e) { msg.textContent = e.message; }
};
$("#cancel").onclick = () => currentRun && api(`/api/runs/${currentRun}/cancel`, { method: "POST" })
  .then(() => $("#live-count").textContent += " · cancelling…").catch(e => $("#start-msg").textContent = e.message);

function watchRun(id) {
  currentRun = id;
  $("#live").hidden = false; $("#cancel").hidden = false; $("#start").disabled = true;
  clearInterval(pollTimer);
  let fails = 0;
  const stopWatch = text => {
    clearInterval(pollTimer); currentRun = null;
    $("#cancel").hidden = true; $("#start").disabled = false;
    $("#live-count").textContent = text;
  };
  pollTimer = setInterval(async () => {
    let run;
    try { run = await api(`/api/runs/${id}`); fails = 0; }
    catch (e) {
      if (e.status === 404) return stopWatch("run was deleted");
      if (++fails >= 10) stopWatch("lost contact with the dashboard - is ISP Compare still running?");
      return;
    }
    const p = run.progress || { done: 0, total: 1, active: [], log: [] };
    $("#live-title").textContent = `#${id} ${run.name}`;
    $("#live-count").textContent = `${p.done}/${p.total} checks · ${run.status}`;
    $("#live-bar").style.width = `${Math.round(100 * p.done / Math.max(p.total, 1))}%`;
    $("#live-active").textContent = p.active.length ? "Testing: " + p.active.join(", ") : "";
    $("#live-log").textContent = p.log.join("\n");
    if (run.status !== "running") {
      clearInterval(pollTimer); currentRun = null;
      $("#cancel").hidden = true; $("#start").disabled = false;
      if (run.links.length) openCompare(run.links.map(l => `${id}:${l.label}`));
    }
  }, 1000);
}

/* ---------- runs ---------- */
async function loadRuns() {
  const runs = await api("/api/runs");
  const tbl = $("#runs-tbl");
  if (!runs.length) { tbl.innerHTML = `<tr><td class="empty">No runs yet.</td></tr>`; return; }
  tbl.innerHTML = `<tr><th class="l"><input type="checkbox" id="run-all" title="select all runs"></th><th class="l">#</th><th class="l">Time</th><th class="l">Name</th><th class="l">Status</th>
    <th class="l">Links (tick to compare)</th><th>Targets</th><th class="l">Actions</th></tr>` +
    runs.map(r => `<tr>
      <td class="l"><input type="checkbox" class="run-sel" value="${r.id}" ${r.status === "running" ? 'disabled title="still running"' : ""}></td>
      <td class="l">${r.id}</td><td class="l">${esc(r.created_at.replace("T", " "))}</td>
      <td class="l"><b>${esc(r.name)}</b><div class="muted small">${esc(r.notes)}</div></td>
      <td class="l"><span class="pill ${esc(r.status)}">${esc(r.status)}</span></td>
      <td class="l small">${r.links.map(l => {
        const i = l.info?.interface, w = i?.wifi;
        return `<label style="margin:2px 0;color:var(--fg)"><input type="checkbox" class="series" value="${r.id}:${esc(l.label)}">
          <b>${esc(l.label)}</b> · ${esc(l.isp || "?")} · <span class="mono">${esc(l.public_ip || "")}</span>
          ${w ? ` · ${esc(w.ssid)} ${fmt(w.rssi_dbm)}dBm` : ""}</label>`;
      }).join("")}</td>
      <td>${r.targets.length}</td>
      <td class="l"><div class="row">
        <button class="btn" data-cmp="${r.id}">Compare</button>
        <a class="btn" href="/api/runs/${r.id}/export.csv" title="one row per link × target (summary)">CSV</a>
        <a class="btn" href="/api/runs/${r.id}/export-mtr.csv" title="one row per hop: full MTR tables">MTR CSV</a>
        <a class="btn" href="/api/runs/${r.id}/export.json" target="_blank">JSON</a>
        <button class="btn danger" data-del="${r.id}" ${r.status === "running" ? 'disabled title="still running - cancel it first"' : ""}>Delete</button></div></td>
    </tr>`).join("");
  $$("[data-cmp]", tbl).forEach(b => b.onclick = () => {
    const r = runs.find(x => x.id == b.dataset.cmp);
    openCompare(r.links.map(l => `${r.id}:${l.label}`));
  });
  $$("[data-del]", tbl).forEach(b => b.onclick = async () => {
    if (b.dataset.armed) {
      try { await api(`/api/runs/${b.dataset.del}`, { method: "DELETE" }); }
      catch (e) { b.textContent = e.message; b.disabled = true; return; }
      loadRuns();
    }
    else { b.dataset.armed = 1; b.textContent = "Confirm delete"; }
  });
  const upd = () => $("#compare-selected").disabled = $$(".series:checked").length < 1;
  $$(".series", tbl).forEach(c => c.onchange = upd); upd();
  const del = $("#delete-selected");
  const updDel = () => {
    const n = $$(".run-sel:checked").length;
    del.disabled = !n; del.dataset.armed = "";
    del.textContent = n ? `Delete selected runs (${n})` : "Delete selected runs";
  };
  $$(".run-sel", tbl).forEach(c => c.onchange = updDel);
  $("#run-all").onchange = e => { $$(".run-sel:not(:disabled)", tbl).forEach(c => c.checked = e.target.checked); updDel(); };
  updDel();
}
$("#delete-selected").onclick = async () => {
  const b = $("#delete-selected"), ids = $$(".run-sel:checked").map(c => c.value);
  if (!ids.length) return;
  if (!b.dataset.armed) {
    b.dataset.armed = 1; b.textContent = `Confirm: delete ${ids.length} run${ids.length > 1 ? "s" : ""} (${ids.map(i => "#" + i).join(", ")})`;
    return;
  }
  b.disabled = true; b.textContent = "Deleting…";
  const failed = [];
  for (const id of ids) { try { await api(`/api/runs/${id}`, { method: "DELETE" }); } catch (e) { failed.push(`#${id}: ${e.message}`); } }
  await loadRuns();
  if (failed.length) b.textContent = "Not deleted: " + failed.join("; ");
};
$("#compare-selected").onclick = () => openCompare($$(".series:checked").map(c => c.value));

/* ---------- compare ---------- */
let cmp = null, selTarget = null;

async function openCompare(series) {
  showTab("compare");
  if (!series.length) { cmp = null; $("#compare-body").innerHTML = `<div class="card empty">This run has no links to compare.</div>`; return; }
  const q = series.map(s => "series=" + encodeURIComponent(s)).join("&");
  cmp = await api("/api/compare?" + q);
  cmp.series.forEach((s, i) => s.color = SERIES_COLORS[i % SERIES_COLORS.length]);
  selTarget = Object.keys(cmp.targets)[0];
  renderCompare();
}

const sname = s => {
  const sameRun = new Set(cmp.series.map(x => x.run_id)).size === 1;
  return sameRun ? s.label : `#${s.run_id} ${s.label}`;
};
const dot = s => `<i style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${s.color};margin-right:5px"></i>`;

function median(a) { a = a.filter(x => x != null).sort((x, y) => x - y); return a.length ? a[Math.floor(a.length / 2)] : null; }

function linkCard() {
  const rows = [
    ["Run", s => `#${s.run_id} ${esc(s.run_name)}<div class="muted small">${esc(s.created_at.replace("T", " "))}</div>`],
    ["Interface", s => esc(s.iface || s.info?.interface?.alias || "default route")],
    ["Media", s => esc(s.info?.interface?.media)],
    ["Local IP", s => `<span class="mono">${esc(s.info?.interface?.ip || s.src_ip || "–")}</span>`],
    ["MAC", s => `<span class="mono">${esc(s.info?.interface?.mac)}</span>`],
    ["Link speed", s => esc(s.info?.interface?.link_speed)],
    ["Gateway", s => `<span class="mono">${esc(s.info?.interface?.gateway)}</span>`],
    ["Gateway MAC", s => `<span class="mono">${esc(s.info?.interface?.gateway_mac)}</span>`],
    ["Gateway ping avg / max", s => { const g = s.info?.gateway_ping; return g ? `${fmt(g.avg_ms, 1)} / ${fmt(g.max_ms, 1)} ms` : "–"; }],
    ["Gateway loss / jitter", s => { const g = s.info?.gateway_ping; return g ? `${fmt(g.loss_pct, 1)}% / ${fmt(g.jitter_ms, 1)} ms` : "–"; }],
    ["Internet ping (median of targets)", s => {
      const m = median(Object.values(cmp.targets).map(t => t[s.key]?.ping?.avg_ms));
      const g = s.info?.gateway_ping?.avg_ms;
      return m == null ? "–" : `${fmt(m, 1)} ms <span class="muted small">(gw share ${g != null ? Math.round(100 * g / m) : "?"}%)</span>`;
    }],
    ["Public IP", s => `<span class="mono">${esc(s.public_ip)}</span>`],
    ["ISP / ASN", s => esc(s.isp)],
    ["DNS servers", s => `<span class="mono small">${esc((s.info?.interface?.dns || []).join(", "))}</span>`],
    ["Wi-Fi SSID", s => esc(s.info?.interface?.wifi?.ssid)],
    ["BSSID (start)", s => `<span class="mono">${esc(s.info?.interface?.wifi?.bssid)}</span>`],
    ["BSSIDs during run", s => { const w = s.info?.wifi_during_run; return w ? `<span class="mono small">${esc(w.bssids.join(", "))}</span>${w.roamed ? ' <span class="flag">ROAMED</span>' : ""}` : "–"; }],
    ["Band / channel / radio", s => { const w = s.info?.interface?.wifi; return w ? `${esc(w.band)} · ch ${fmt(w.channel)} · ${esc(w.radio)}` : "–"; }],
    ["RSSI start", s => { const w = s.info?.interface?.wifi; return w ? `${fmt(w.rssi_dbm)} dBm (${fmt(w.signal_pct)}%)` : "–"; }],
    ["RSSI during run min / avg / max", s => { const w = s.info?.wifi_during_run; return w ? `${fmt(w.rssi_min)} / ${fmt(w.rssi_avg, 1)} / ${fmt(w.rssi_max)} dBm` : "–"; }],
    ["PHY rate rx / tx", s => { const w = s.info?.interface?.wifi; return w ? `${fmt(w.rx_mbps)} / ${fmt(w.tx_mbps)} Mbps` : "–"; }],
    ["Mobile network", s => { const c = s.info?.interface?.cell; return c ? `${esc(c.operator)} · ${esc(c.network_type)}${c.rsrp_dbm != null ? ` · RSRP ${fmt(c.rsrp_dbm)} dBm, RSRQ ${fmt(c.rsrq_db)} dB` : ""}` : "–"; }],
  ];
  return `<div class="card"><h2>Links</h2><div class="tbl-wrap"><table>
    <tr><th class="l"></th>${cmp.series.map(s => `<th class="l">${dot(s)}${esc(sname(s))}</th>`).join("")}</tr>
    ${rows.map(([n, f]) => `<tr><td class="l muted">${n}</td>${cmp.series.map(s => `<td class="l">${f(s) ?? "–"}</td>`).join("")}</tr>`).join("")}
  </table></div>
  <div class="muted small" style="margin-top:8px">Gateway ping high/lossy → local problem (Wi-Fi signal, LAN, gateway CPU). Gateway clean but targets slow → upstream (ISP / firewall / proxy).</div></div>`;
}

function speedCard() {
  const sp = s => s.info?.speed;
  if (!cmp.series.some(sp)) return "";
  const ll = (s, k) => sp(s)?.[k]?.loaded_latency?.median_ms;
  const rows = [
    ["Download", s => sp(s)?.download_mbps, "Mbps", true],
    ["Upload", s => sp(s)?.upload_mbps, "Mbps", true],
    ["Download peak (0.5 s)", s => sp(s)?.download?.peak_mbps, "Mbps", true],
    ["Upload peak (0.5 s)", s => sp(s)?.upload?.peak_mbps, "Mbps", true],
    ["Latency idle", s => sp(s)?.idle_latency?.median_ms, "ms", false],
    ["Latency during download", s => ll(s, "download"), "ms", false],
    ["Latency during upload", s => ll(s, "upload"), "ms", false],
    ["Latency increase under load (down / up)"],
    ["Data used (down / up)"],
    ["Server"],
  ];
  const cell = (s, [n, f, unit, hi]) => {
    const x = sp(s);
    if (!x) return '<td class="l muted">not run</td>';
    if (x.error) return n === "Download" ? `<td class="l worst">${esc(x.error)}</td>` : '<td class="l">–</td>';
    if (n.startsWith("Latency increase")) {
      const v = [x.download?.latency_increase_ms, x.upload?.latency_increase_ms];
      const bad = v.some(a => a != null && a > 100);
      return `<td class="l ${bad ? "worst" : ""}">+${fmt(v[0])} / +${fmt(v[1])} ms</td>`;
    }
    if (n.startsWith("Data")) return `<td class="l">${fmt(x.download?.mb)} / ${fmt(x.upload?.mb)} MB</td>`;
    if (n === "Server") return `<td class="l small">${esc(x.server)} <b>${esc(x.colo)}</b> <span class="mono">${esc(x.client_ip)}</span></td>`;
    const vals = cmp.series.map(f).filter(v => v != null), v = f(s);
    const best = vals.length > 1 && v === (hi ? Math.max : Math.min)(...vals);
    return `<td class="l ${best ? "best" : ""}">${v == null ? "–" : `${fmt(v, 1)} ${unit}`}</td>`;
  };
  return `<div class="card"><h2>Speed test <span class="muted small">(Cloudflare speed endpoints, ${fmt(cmp.series.map(sp).find(x => x?.download)?.download?.streams)} streams, per link)</span></h2>
    <div class="tbl-wrap"><table>
    <tr><th class="l"></th>${cmp.series.map(s => `<th class="l">${dot(s)}${esc(sname(s))}</th>`).join("")}</tr>
    ${rows.map(r => `<tr><td class="l muted">${r[0]}</td>${cmp.series.map(s => cell(s, r)).join("")}</tr>`).join("")}
    </table></div>
    <div class="muted small" style="margin-top:8px">Server = Cloudflare PoP reached (CGK Jakarta, SIN Singapore…). Latency here is an HTTP request on a warm connection, so it's higher than ICMP ping. A big latency increase under load (&gt;100 ms) = bufferbloat: the link feels slow during downloads/video calls even if Mbps look fine. Firewall SSL/proxy inspection on the path also caps these numbers.</div></div>`;
}

const PAGE_METRICS = [
  ["page", "lcp_ms", "Page: content visible (LCP)"], ["page", "load_ms", "Page: load"],
  ["page", "fully_loaded_ms", "Page: fully loaded"],
];
const BASE_METRICS = [
  ["http", "total_ms", "HTML total ms"], ["http", "ttfb_ms", "TTFB ms"], ["http", "tls_ms", "TLS ms"],
  ["http", "tcp_ms", "TCP ms"], ["http", "dns_ms", "DNS ms"], ["ping", "avg_ms", "Ping ms"],
  ["ping", "loss_pct", "Loss %"], ["ping", "jitter_ms", "Jitter ms"], ["tcp", "avg_ms", "TCP-ping ms"],
];
let METRICS = BASE_METRICS;

function summaryCard() {
  const targets = Object.keys(cmp.targets);
  const hasPage = targets.some(t => cmp.series.some(s => cmp.targets[t][s.key]?.page));
  METRICS = hasPage ? [...PAGE_METRICS, ...BASE_METRICS] : BASE_METRICS;
  // "who's faster" is judged on what users feel: page content visible, else HTML total
  const scoreKind = hasPage ? "page" : "http", scoreKey = hasPage ? "lcp_ms" : "total_ms";
  const wins = Object.fromEntries(cmp.series.map(s => [s.key, 0]));
  const head1 = `<tr><th class="l" rowspan="2">Target</th>${METRICS.map(m => `<th colspan="${cmp.series.length}" style="text-align:center">${m[2]}</th>`).join("")}</tr>`;
  const head2 = `<tr>${METRICS.map(() => cmp.series.map(s => `<th>${dot(s)}</th>`).join("")).join("")}</tr>`;
  const body = targets.map(t => {
    const cells = METRICS.map(([kind, k]) => {
      const vals = cmp.series.map(s => cmp.targets[t][s.key]?.[kind]?.[k] ?? null);
      const ok = vals.filter(v => v != null);
      const best = ok.length > 1 ? Math.min(...ok) : null, worst = ok.length > 1 ? Math.max(...ok) : null;
      if (kind === scoreKind && k === scoreKey && best != null && best !== worst) wins[cmp.series[vals.indexOf(best)].key]++;
      return vals.map((v, i) => {
        const err = cmp.targets[t][cmp.series[i].key]?.[kind]?.error;
        if (v == null && err) return `<td class="worst" title="${esc(err)}">err</td>`;
        const cls = best == null || best === worst ? "" : v === best ? "best" : v === worst && v > best * 1.3 + 2 ? "worst" : "";
        return `<td class="${cls}">${fmt(v, k === "loss_pct" ? 0 : 0)}</td>`;
      }).join("");
    }).join("");
    return `<tr class="click ${t === selTarget ? "sel" : ""}" data-t="${esc(t)}"><td class="l">${esc(t.replace(/^https?:\/\//, ""))}</td>${cells}</tr>`;
  }).join("");
  const score = cmp.series.length > 1 ? `<div class="row small" style="margin-bottom:8px">Faster ${hasPage ? "page (content visible)" : "total time"}: ${cmp.series.map(s => `<span>${dot(s)}<b>${esc(sname(s))}</b> ${wins[s.key]}/${targets.length}</span>`).join(" ")}</div>` : "";
  return `<div class="card"><h2>Per-target comparison <span class="muted small">(median of repeats · click a row for detail)</span></h2>${score}
    <div class="tbl-wrap"><table>${head1}${head2}${body}</table></div></div>`;
}

function phaseBody(t) {
  const segs = [["dns_ms", "--c-dns", "DNS"], ["tcp_ms", "--c-tcp", "TCP"], ["tls_ms", "--c-tls", "TLS"], ["ttfb_ms", "--c-ttfb", "Server wait (TTFB)"]];
  const max = Math.max(1, ...cmp.series.map(s => cmp.targets[t][s.key]?.http?.total_ms || 0));
  const bars = cmp.series.map(s => {
    const h = cmp.targets[t][s.key]?.http;
    if (!h || h.total_ms == null) return `<div class="row small">${dot(s)}${esc(sname(s))}: <span class="worst">${esc(h?.error || "no data")}</span></div>`;
    const parts = segs.map(([k, c]) => [h[k] || 0, `var(${c})`]);
    parts.push([Math.max(0, h.total_ms - parts.reduce((a, [v]) => a + v, 0)), "var(--c-dl)"]);
    return `<div style="margin:6px 0"><div class="small">${dot(s)}<b>${esc(sname(s))}</b> — ${fmt(h.total_ms)} ms · HTTP ${fmt(h.status)} · ${fmt(h.bytes)} B
      ${h.mbps ? ` · ${fmt(h.mbps, 1)} Mbps` : ""} · ${esc(h.remote_ip)} · ${esc(h.tls_version || "")} · cert: ${esc(h.cert_issuer || "–")}
      ${h.cert_error ? ` <span class="flag loss">cert error: ${esc(h.cert_error)}</span>` : ""}${h.location ? ` · → ${esc(h.location)}` : ""}
      · ok ${h.success}/${h.attempts}${cmp.targets[t][s.key]?.tcp?.proxy_suspected ? ' · <span class="flag loss" title="A closed port accepted the connection: a firewall/proxy terminates TCP locally. TCP time = laptop→firewall.">TCP proxied by middlebox</span>' : ""}${h.dns_via ? ` · DNS via ${h.dns_via === "os" ? '<span class="flag">Windows resolver (link DNS failed)</span>' : esc(h.dns_via)}` : ""}</div>
      <div class="phase" style="width:${100 * h.total_ms / max}%">${parts.map(([v, c]) => `<div style="width:${100 * v / h.total_ms}%;background:${c}" title="${v.toFixed(0)} ms"></div>`).join("")}</div></div>`;
  }).join("");
  return bars;
}
const PHASE_SEGS = [["--c-dns", "DNS"], ["--c-tcp", "TCP"], ["--c-tls", "TLS"], ["--c-ttfb", "Server wait (TTFB)"], ["--c-dl", "Download"]];
const PHASE_INTRO = `<div class="legend">${PHASE_SEGS.map(([c, n]) => `<span><i style="background:var(${c})"></i>${n}</span>`).join("")}</div>
  <div class="muted small">First HTML response only (no images/scripts) — see Page load for the full page.</div>`;
const phaseSummary = t => cmp.series.map(s => {
  const h = cmp.targets[t][s.key]?.http;
  return `${dot(s)}${h && h.total_ms != null ? `${fmt(h.total_ms)} ms · HTTP ${fmt(h.status)}` : `<span class="worst">${esc(h?.error ? "error" : "no data")}</span>`}`;
}).join(" &nbsp;·&nbsp; ");

const PAGE_MARKS = [["ttfb_ms", "Server response", "--c-ttfb"], ["fcp_ms", "First paint", "--c-tls"],
  ["lcp_ms", "Content visible", "--good"], ["dcl_ms", "DOM ready", "--c-tcp"], ["load_ms", "Load", "--c-dns"],
  ["fully_loaded_ms", "Fully loaded", "--c-dl"]];

function pageBody(t) {
  const rows = cmp.series.map(s => [s, cmp.targets[t][s.key]?.page]).filter(([, p]) => p);
  if (!rows.length) return "";
  const max = Math.max(1, ...rows.map(([, p]) => p.fully_loaded_ms || p.load_ms || 0));
  const fmtS = v => v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`;
  const body = rows.map(([s, p]) => {
    if (p.error && !p.success) return `<div style="margin:8px 0">${dot(s)}<b>${esc(sname(s))}</b> <span class="worst small">${esc(p.error)}</span></div>`;
    const marks = PAGE_MARKS.filter(([k]) => p[k] != null).map(([k, n, c]) =>
      `<div title="${n}: ${fmtS(p[k])}" style="position:absolute;left:${Math.min(100, 100 * p[k] / max)}%;top:0;bottom:0;width:3px;background:var(${c})"></div>`).join("");
    return `<div style="margin:10px 0">
      <div class="small">${dot(s)}<b>${esc(sname(s))}</b> · HTTP ${fmt(p.status)} · ${fmt(p.requests)} requests · ${fmt((p.bytes || 0) / 1e6, 1)} MB · ${fmt(p.domains)} domains
        ${p.failed_count ? ` · <span class="flag loss">${p.failed_count} failed</span>` : ""}${p.load_timeout ? ' · <span class="flag">load event timed out</span>' : ""}
        · ok ${fmt(p.success)}/${fmt(p.attempts)}${p.session ? ` · login session <b>${esc(p.session)}</b>` : ""}
        ${p.login_page ? ' · <span class="flag loss">ended on a login page — measured the login screen, not the app</span>' : ""}
        ${p.final_url && p.final_url !== t ? `<div class="muted mono" style="word-break:break-all">→ ${esc(p.final_url)}</div>` : ""}</div>
      <div class="tbl-wrap"><table style="margin:4px 0"><tr>${PAGE_MARKS.map(([, n]) => `<th>${n}</th>`).join("")}</tr>
        <tr>${PAGE_MARKS.map(([k]) => `<td>${fmtS(p[k])}</td>`).join("")}</tr></table></div>
      <div style="position:relative;height:14px;background:var(--bg);border-radius:4px;width:${Math.max(2, 100 * (p.fully_loaded_ms || p.load_ms || 0) / max)}%">${marks}</div>
      ${p.failed && p.failed.length ? `<details class="small" style="margin-top:4px"><summary class="worst">Failed requests (${p.failed_count})</summary>${p.failed.map(f => `<div class="mono">${esc(f.error)} — ${esc(f.url)}</div>`).join("")}</details>` : ""}
      ${p.slowest && p.slowest.length ? `<details class="small"><summary class="muted">Slowest resources</summary>${p.slowest.map(r => `<div class="mono">${fmtS(r.ms)} — ${esc(r.url)}</div>`).join("")}</details>` : ""}
    </div>`;
  }).join("");
  return body;
}
const PAGE_INTRO = `<div class="legend">${PAGE_MARKS.map(([, n, c]) => `<span><i style="background:var(${c})"></i>${n}</span>`).join("")}</div>
  <div class="muted small">Headless Chrome, cold cache, all requests through that link (median of repeats). <b>Content visible (LCP)</b> ≈ when the user sees the page; <b>Fully loaded</b> = all network activity finished. Failed requests often mean something blocked (firewall, ISP).</div>`;
const secs = v => v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`;
const pageSummary = t => cmp.series.map(s => {
  const p = cmp.targets[t][s.key]?.page;
  if (!p) return `${dot(s)}<span class="muted">no data</span>`;
  if (p.error && !p.success) return `${dot(s)}<span class="worst">failed</span>`;
  return `${dot(s)}${p.login_page ? '<span class="flag loss">login page</span> ' : ""}visible ${secs(p.lcp_ms)} · fully ${secs(p.fully_loaded_ms)}${p.failed_count ? ` · <span class="flag loss">${p.failed_count} failed</span>` : ""}`;
}).join(" &nbsp;·&nbsp; ");

function dnsBody(t) {
  const rows = cmp.series.flatMap(s => (Array.isArray(cmp.targets[t][s.key]?.dns) ? cmp.targets[t][s.key].dns : []).map(d =>
    `<tr><td class="l">${dot(s)}${esc(sname(s))}</td><td class="l mono">${esc(d.resolver)}</td><td class="l">${esc(d.role)}</td>
     <td>${fmt(d.ms, 1)}</td><td class="l mono small">${d.error ? `<span class="worst">${esc(d.error)}</span>` : esc(d.answers.join(", "))}</td></tr>`));
  if (!rows.length) return "";
  return `<div class="tbl-wrap"><table><tr><th class="l">Link</th><th class="l">Resolver</th><th class="l">Type</th><th>ms</th><th class="l">Answers</th></tr>${rows.join("")}</table></div>`;
}
const DNS_INTRO = `<div class="muted small">Different answers across resolvers/links = different CDN edge chosen.</div>`;
const dnsSummary = t => cmp.series.map(s => {
  const d = Array.isArray(cmp.targets[t][s.key]?.dns) ? cmp.targets[t][s.key].dns : [];
  const bad = d.filter(x => x.error).length, ms = d.filter(x => x.ms != null).map(x => x.ms);
  return `${dot(s)}${d.length ? `${ms.length ? `${fmt(Math.min(...ms), 0)}–${fmt(Math.max(...ms), 0)} ms` : ""}${bad ? ` · <span class="flag loss">${bad} failed</span>` : ""}` : '<span class="muted">no data</span>'}`;
}).join(" &nbsp;·&nbsp; ");

// One card per check, one collapsible section per target (all targets, not just the clicked one)
function allTargetsCard(id, title, intro, kind, body, summary) {
  const targets = Object.keys(cmp.targets).filter(t => cmp.series.some(s => cmp.targets[t][s.key]?.[kind]));
  if (!targets.length) return "";
  return `<div class="card"><div class="row" style="justify-content:space-between"><h2 style="margin:0">${title} — all targets</h2>
      <div class="row"><button class="btn" data-open="${id}">Expand all</button><button class="btn" data-close="${id}">Collapse all</button></div></div>
    <div style="margin:6px 0 8px">${intro}</div>
    ${targets.map(t => `<details class="${id}" ${t === selTarget ? "open" : ""} style="border-top:1px solid var(--line);padding:6px 0">
      <summary style="cursor:pointer"><b>${esc(t.replace(/^https?:\/\//, ""))}</b> <span class="small">${summary(t)}</span></summary>
      <div style="margin-top:6px">${body(t)}</div></details>`).join("")}</div>`;
}

const MTR_LEGEND = `+Nms = latency jump vs previous hop. "loss→dest" = loss that carries to the destination (real).
  "icmp-ratelimit?" = hop drops replies but later hops are fine (usually harmless). Destination 100% loss with clean hops before it = target blocks ICMP.`;

function mtrTable(m) {
  return `<div class="tbl-wrap"><table><tr><th>#</th><th class="l">Host</th><th class="l">ASN</th><th>Loss%</th><th>Snt</th>
    <th>Last</th><th>Avg</th><th>Best</th><th>Wrst</th><th>StDev</th><th>Jit</th><th class="l"></th></tr>
    ${m.hops.map(h => `<tr><td>${h.hop}</td>
      <td class="l"><span class="mono">${esc(h.ip || "???")}</span>${h.host ? `<div class="muted small">${esc(h.host)}</div>` : ""}${(h.other_ips || []).length ? `<div class="muted small">also: ${esc(h.other_ips.join(", "))}</div>` : ""}</td>
      <td class="l small">${esc(h.asn || "")}</td><td class="${h.loss_pct > 0 && h.ip ? "worst" : ""}">${fmt(h.loss_pct, 1)}</td>
      <td>${fmt(h.sent)}</td><td>${fmt(h.last_ms, 1)}</td><td>${fmt(h.avg_ms, 1)}</td><td>${fmt(h.min_ms, 1)}</td>
      <td>${fmt(h.max_ms, 1)}</td><td>${fmt(h.stdev_ms, 1)}</td><td>${fmt(h.jitter_ms, 1)}</td>
      <td class="l">${(h.flags || []).map(f => `<span class="flag ${f.startsWith("loss") ? "loss" : ""}">${esc(f)}</span>`).join(" ")}</td></tr>`).join("")}
    </table></div>`;
}

function mtrPanes(t) {
  return cmp.series.map(s => {
    const m = cmp.targets[t][s.key]?.mtr;
    if (!m || !m.hops) return `<div><b>${dot(s)}${esc(sname(s))}</b><div class="muted">${esc(m?.error || "no data")}</div></div>`;
    return `<div><div class="row"><b>${dot(s)}${esc(sname(s))}</b><span class="muted small">→ ${esc(m.dst)} · ${m.hops.length} hops${m.cycles ? ` · ${m.cycles} cycles` : ""} · ${m.reached ? "reached" : '<span class="flag loss">not reached</span>'}</span></div>
      ${mtrTable(m)}</div>`;
  }).join("");
}

function mtrSummary(t) {
  // one-line per link: hops, final-hop avg/loss, and any flags along the path
  return cmp.series.map(s => {
    const m = cmp.targets[t][s.key]?.mtr;
    if (!m || !m.hops || !m.hops.length) return `${dot(s)}<span class="muted">no data</span>`;
    const last = [...m.hops].reverse().find(h => h.ip) || m.hops[m.hops.length - 1];
    const flags = m.hops.flatMap(h => (h.flags || []).filter(f => !f.startsWith("icmp")).map(f => `hop ${h.hop} ${f}`));
    return `${dot(s)}${m.hops.length} hops · ${fmt(last.avg_ms, 0)} ms · loss ${fmt(last.loss_pct, 0)}%` +
      (flags.length ? ` <span class="flag ${flags.some(f => f.includes("loss")) ? "loss" : ""}">${esc(flags.join(", "))}</span>` : "");
  }).join(" &nbsp;·&nbsp; ");
}

function mtrCard() {
  const targets = Object.keys(cmp.targets).filter(t => cmp.series.some(s => cmp.targets[t][s.key]?.mtr));
  if (!targets.length) return "";
  return `<div class="card"><div class="row" style="justify-content:space-between"><h2 style="margin:0">MTR — all targets</h2>
      <div class="row"><button class="btn" id="mtr-open">Expand all</button><button class="btn" id="mtr-close">Collapse all</button></div></div>
    <div class="muted small" style="margin:6px 0 8px">${MTR_LEGEND}</div>
    ${targets.map(t => `<details class="mtr-t" ${t === selTarget ? "open" : ""} style="border-top:1px solid var(--line);padding:6px 0">
      <summary style="cursor:pointer"><b>${esc(t.replace(/^https?:\/\//, ""))}</b> <span class="small">${mtrSummary(t)}</span></summary>
      <div class="paths" style="margin-top:8px">${mtrPanes(t)}</div></details>`).join("")}</div>`;
}

/* ---------- live MTR ---------- */
let liveId = null, livePoll = null;

async function loadLiveLinks() {
  const box = $("#lm-links");
  box.innerHTML = `<div class="muted small">Detecting interfaces…</div>`;
  try {
    const list = await api("/api/interfaces");
    box.innerHTML = list.map(i => `<label style="margin:4px 0;color:var(--fg)"><input type="checkbox" class="lm-link" data-ip="${esc(i.ip)}" data-alias="${esc(i.alias)}" checked>
        <b>${esc(i.alias)}</b> <span class="pill">${esc(i.media)}</span> <span class="mono small">${esc(i.ip)}</span>
        ${i.wifi ? `<span class="muted small">${esc(i.wifi.ssid)} ${fmt(i.wifi.rssi_dbm)}dBm</span>` : ""}</label>`).join("") +
      `<label style="margin:4px 0;color:var(--fg)"><input type="checkbox" class="lm-link" data-ip="" data-alias="Default route" ${list.length ? "" : "checked"}> <b>OS default route</b></label>`;
  } catch (e) { box.innerHTML = `<div class="worst small">${esc(e.message)}</div>`; }
}

function renderLive(s) {
  // keep the user's open/closed choice per target across refreshes
  const open = {};
  $$("#lm-out details").forEach(d => open[d.dataset.t] = d.open);
  const pane = e => `<div class="card" style="margin:0">
      <div class="row"><b>${esc(e.label)}</b>
        <span class="muted small">→ <span class="mono">${esc(e.dst || "?")}</span> · src ${esc(e.src_ip || "default")} ·
        ${fmt(e.cycles)} cycles · ${fmt(e.elapsed_s)} s · ${e.running ? '<span class="pill running">running</span>' : '<span class="pill">stopped</span>'}</span></div>
      ${e.error ? `<div class="worst small">${esc(e.error)}</div>` : ""}
      ${e.hops && e.hops.length ? mtrTable(e) : `<div class="muted small">${e.error ? "" : "waiting for first cycle…"}</div>`}
    </div>`;
  const line = e => {
    const last = (e.hops || []).slice().reverse().find(h => h.ip);
    return `${esc(e.label)}: ${e.hops && e.hops.length ? `${e.hops.length} hops · ${fmt(last?.avg_ms, 0)} ms · loss ${fmt(last?.loss_pct, 0)}%` : esc(e.error || "…")}`;
  };
  $("#lm-out").innerHTML = s.targets.map((t, i) => {
    const es = s.entries.filter(e => e.target === t);
    const isOpen = t in open ? open[t] : i === 0;
    return `<details class="card" data-t="${esc(t)}" ${isOpen ? "open" : ""} style="padding:12px 16px">
      <summary style="cursor:pointer"><b>${esc(t.replace(/^https?:\/\//, ""))}</b> <span class="muted small">${es.map(line).join(" · ")}</span></summary>
      <div class="paths" style="margin-top:10px">${es.map(pane).join("")}</div></details>`;
  }).join("") + `<div class="muted small" style="margin-top:8px">${MTR_LEGEND}</div>`;
}

function liveButtons(running) {
  $("#lm-start").disabled = running; $("#lm-stop").disabled = !running; $("#lm-save").disabled = !liveId;
}

$("#lm-start").onclick = async () => {
  const targets = $("#lm-target").value.split("\n").map(s => s.trim()).filter(Boolean), msg = $("#lm-msg");
  const sel = $$(".lm-link:checked").map(c => ({ label: c.dataset.ip ? c.dataset.alias : ($("#lm-label").value.trim() || "Default route"),
                                                src_ip: c.dataset.ip || null, iface: c.dataset.alias }));
  if (!targets.length) return msg.textContent = "Enter at least one target.";
  if (!sel.length) return msg.textContent = "Pick at least one link.";
  msg.textContent = "Starting…";
  try {
    ({ id: liveId } = await api("/api/mtr", { method: "POST", body: {
      targets, links: sel, interval: +$("#lm-interval").value, max_minutes: +$("#lm-max").value } }));
  } catch (e) { msg.textContent = e.message; return; }
  msg.textContent = "";
  liveButtons(true);
  clearInterval(livePoll);
  let fails = 0;
  livePoll = setInterval(async () => {
    let s;
    try { s = await api(`/api/mtr/${liveId}`); fails = 0; }
    catch (e) {
      if (e.status === 404 || ++fails >= 10) {
        clearInterval(livePoll); liveId = null; liveButtons(false);
        msg.textContent = e.status === 404 ? "This live MTR is gone (ISP Compare was restarted). Start it again." : "Lost contact with ISP Compare - is it still running?";
      }
      return;
    }
    renderLive(s);
    if (!s.entries.some(e => e.running)) { clearInterval(livePoll); liveButtons(false); }
  }, 1000);
};
$("#lm-stop").onclick = async () => {
  if (!liveId) return;
  try { await api(`/api/mtr/${liveId}/stop`, { method: "POST" }); }
  catch (e) { $("#lm-msg").textContent = e.message; clearInterval(livePoll); liveButtons(false); }
};
$("#lm-save").onclick = async () => {
  if (!liveId) return;
  const b = $("#lm-save");
  b.disabled = true; $("#lm-msg").textContent = "Saving…";
  try {
    const { run_id } = await api(`/api/mtr/${liveId}/save`, { method: "POST",
      body: { name: $("#lm-name").value, notes: "" } });
    clearInterval(livePoll); liveId = null; liveButtons(false);
    $("#lm-msg").innerHTML = `Saved as run #${run_id}. Compare it on the <b>Runs</b> tab.`;
  } catch (e) {
    $("#lm-msg").textContent = "Not saved: " + e.message;
    if (e.status === 404) { clearInterval(livePoll); liveId = null; liveButtons(false); } else b.disabled = false;
  }
};

function renderCompare() {
  const body = $("#compare-body");
  if (!cmp || !cmp.series.length) { body.innerHTML = `<div class="card empty">No data.</div>`; return; }
  body.innerHTML = `<div class="card" id="ai-card"></div>` + linkCard() + speedCard() + summaryCard() +
    allTargetsCard("pg-t", "Page load in a real browser", PAGE_INTRO, "page", pageBody, pageSummary) +
    allTargetsCard("http-t", "HTTP phases", PHASE_INTRO, "http", phaseBody, phaseSummary) +
    mtrCard() +
    allTargetsCard("dns-t", "DNS resolvers", DNS_INTRO, "dns", dnsBody, dnsSummary);
  $$("tr[data-t]", body).forEach(tr => tr.onclick = () => { selTarget = tr.dataset.t; renderCompare(); });
  $$("[data-open]", body).forEach(b => b.onclick = () => $$(`details.${b.dataset.open}`).forEach(d => d.open = true));
  $$("[data-close]", body).forEach(b => b.onclick = () => $$(`details.${b.dataset.close}`).forEach(d => d.open = false));
  if ($("#mtr-open")) {
    $("#mtr-open").onclick = () => $$("details.mtr-t").forEach(d => d.open = true);
    $("#mtr-close").onclick = () => $$("details.mtr-t").forEach(d => d.open = false);
  }
  renderAnalysis();
}

/* ---------- Claude analysis ---------- */
let analyses = [], aiPoll = null;

function md(src) {
  // minimal Markdown: headings, bullets, numbered lists, bold, inline code, paragraphs
  const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`([^`]+)`/g, '<code class="mono">$1</code>');
  let html = "", list = null;
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (const line of src.split("\n")) {
    let m;
    if ((m = line.match(/^#{1,4}\s+(.*)/))) { close(); html += `<h3 style="margin:12px 0 6px;font-size:14px">${inline(m[1])}</h3>`; }
    else if ((m = line.match(/^\s*[-*]\s+(.*)/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = line.match(/^\s*\d+\.\s+(.*)/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += `<li>${inline(m[1])}</li>`; }
    else if (line.trim()) { close(); html += `<p style="margin:6px 0">${inline(line)}</p>`; }
    else close();
  }
  close();
  return html;
}

async function loadAnalyses() {
  const q = cmp.series.map(s => "series=" + encodeURIComponent(s.key)).join("&");
  analyses = await api("/api/analyses?" + q);
}

async function renderAnalysis() {
  await loadAnalyses();
  const card = $("#ai-card");
  if (!card) return;
  const a = analyses[0];
  const running = a && a.status === "running";
  card.innerHTML = `<div class="row" style="justify-content:space-between">
      <h2 style="margin:0">Claude analysis</h2>
      <div class="row">
        ${analyses.length > 1 ? `<select id="ai-hist" style="width:auto">${analyses.map((x, i) => `<option value="${i}">${esc(x.created_at.replace("T", " "))} · ${esc(x.status)}</option>`).join("")}</select>` : ""}
        <button class="btn primary" id="ai-go" ${running ? "disabled" : ""}>${running ? "Analyzing…" : a ? "Re-analyze" : "Analyze with Claude"}</button>
      </div></div>
    <div id="ai-text" style="margin-top:8px"></div>`;
  const show = x => {
    const t = $("#ai-text");
    if (!x) t.innerHTML = `<div class="muted small">Sends a compact summary of the links shown here to Claude Code (local <span class="mono">claude -p</span>, your login) for a diagnosis. Takes ~30–60 s.</div>`;
    else if (x.status === "running") t.innerHTML = `<div class="muted">Claude is analyzing… (started ${esc(x.created_at.replace("T", " "))})</div>`;
    else if (x.status === "done") t.innerHTML = md(x.text);
    else t.innerHTML = `<div class="worst">Analysis ${esc(x.status)}: ${esc(x.text)}</div>`;
  };
  show(a);
  if ($("#ai-hist")) $("#ai-hist").onchange = e => show(analyses[+e.target.value]);
  $("#ai-go").onclick = async () => {
    try {
      const { id } = await api("/api/analyze", { method: "POST", body: { series: cmp.series.map(s => s.key) } });
      pollAnalysis(id);
    } catch (e) { $("#ai-text").innerHTML = `<div class="worst">Could not start the analysis: ${esc(e.message)}</div>`; }
  };
  if (running) pollAnalysis(a.id);
}

function pollAnalysis(id) {
  clearInterval(aiPoll);
  renderAnalysisShell();
  let fails = 0;
  aiPoll = setInterval(async () => {
    let a;
    try { a = await api(`/api/analyze/${id}`); fails = 0; }
    catch (e) {
      if (++fails >= 10 || e.status === 404) { clearInterval(aiPoll); const t = $("#ai-text"); if (t) t.innerHTML = `<div class="worst">Lost the analysis: ${esc(e.message)}</div>`; }
      return;
    }
    if (a.status !== "running") { clearInterval(aiPoll); renderAnalysis(); }
  }, 2000);
}

function renderAnalysisShell() {
  const b = $("#ai-go"), t = $("#ai-text");
  if (b) { b.disabled = true; b.textContent = "Analyzing…"; }
  if (t) t.innerHTML = `<div class="muted">Claude is analyzing…</div>`;
}

/* ---------- trend ---------- */
async function loadTrendTargets() {
  const targets = await api("/api/targets");
  const sel = $("#trend-target");
  const cur = sel.value;
  sel.innerHTML = targets.map(t => `<option ${t === cur ? "selected" : ""}>${esc(t)}</option>`).join("");
  sel.onchange = $("#trend-metric").onchange = renderTrend;
  renderTrend();
}

async function renderTrend() {
  const t = $("#trend-target").value, metric = $("#trend-metric").value;
  if (!t) { $("#trend-chart").innerHTML = `<div class="empty">No data yet.</div>`; $("#trend-tbl").innerHTML = ""; return; }
  const pts = await api("/api/trend?target=" + encodeURIComponent(t));
  const labels = [...new Set(pts.map(p => p.link))];
  const vals = pts.map(p => p[metric]).filter(v => v != null);
  const W = 900, H = 260, P = 40, maxV = Math.max(1, ...vals);
  const x = i => P + (pts.length < 2 ? (W - 2 * P) / 2 : i * (W - 2 * P) / (pts.length - 1));
  const y = v => H - P - v / maxV * (H - 2 * P);
  const lines = labels.map((l, li) => {
    const c = SERIES_COLORS[li % SERIES_COLORS.length];
    const ps = pts.map((p, i) => [i, p]).filter(([, p]) => p.link === l && p[metric] != null);
    return `<polyline fill="none" stroke="${c}" stroke-width="2" points="${ps.map(([i, p]) => `${x(i)},${y(p[metric])}`).join(" ")}"/>` +
      ps.map(([i, p]) => `<circle cx="${x(i)}" cy="${y(p[metric])}" r="3.5" fill="${c}"><title>${esc(p.link)} · ${esc(p.time)} · ${p[metric]}</title></circle>`).join("");
  }).join("");
  const grid = [0, .25, .5, .75, 1].map(f => `<line x1="${P}" x2="${W - P}" y1="${y(maxV * f)}" y2="${y(maxV * f)}" stroke="currentColor" opacity=".1"/><text x="4" y="${y(maxV * f) + 4}">${Math.round(maxV * f)}</text>`).join("");
  $("#trend-chart").innerHTML = `<div class="legend">${labels.map((l, i) => `<span><i style="background:${SERIES_COLORS[i % SERIES_COLORS.length]}"></i>${esc(l)}</span>`).join("")}</div>
    <div class="tbl-wrap"><svg viewBox="0 0 ${W} ${H}" style="width:100%;min-width:600px;color:var(--fg)">${grid}${lines}</svg></div>`;
  $("#trend-tbl").innerHTML = `<tr><th class="l">Time</th><th class="l">Run</th><th class="l">Link</th><th>Total</th><th>TTFB</th><th>TCP</th><th>Ping</th><th>Loss%</th></tr>` +
    pts.slice().reverse().map(p => `<tr><td class="l">${esc(p.time.replace("T", " "))}</td><td class="l">#${p.run_id} ${esc(p.run_name)}</td><td class="l">${esc(p.link)}</td>
      <td>${fmt(p.total_ms)}</td><td>${fmt(p.ttfb_ms)}</td><td>${fmt(p.tcp_ms)}</td><td>${fmt(p.ping_ms, 1)}</td><td>${fmt(p.loss_pct)}</td></tr>`).join("");
}

/* ---------- init ---------- */
let plat = { multi_link: true, page_load: true, platform: "" };
async function loadPlatform() {
  try { plat = await api("/api/platform"); } catch (e) { return; }
  if (!plat.page_load) {
    $("#login-new").hidden = $("#login-del").hidden = $("#s-session").parentElement.hidden = true;
    $("#s-page").parentElement.hidden = true;
  }
  $("#platform").textContent = plat.platform;
  if (plat.platform === "android" && !plat.termux_api)
    $("#platform").title = "Install Termux:API (pkg install termux-api + the Termux:API app) for Wi-Fi / mobile signal details";
}
loadPlatform().then(() => { loadInterfaces(); initSettings(); });
$("#quit").onclick = async () => {
  const b = $("#quit");
  if (!b.dataset.armed) { b.dataset.armed = 1; b.textContent = "Quit? click again"; return setTimeout(() => { b.dataset.armed = ""; b.textContent = "Quit"; }, 4000); }
  try { await api("/api/quit", { method: "POST" }); } catch (e) {}
  document.body.innerHTML = `<div class="card empty" style="margin:40px">ISP Compare stopped. You can close this tab; results are saved. Start it again from its icon.</div>`;
};
loadSavedLists();
