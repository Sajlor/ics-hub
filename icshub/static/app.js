"use strict";
const $ = id => document.getElementById(id);
let state = {sources: [], outputs: [], logs: []};
let sourceId = null, outputId = null, busy = false, toastTimer;
let configLoaded = false, configDirty = false;
const create = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const button = (text, fn, cls = "") => {
  const b = create("button", text, cls);
  b.type = "button";
  b.addEventListener("click", fn);
  return b;
};
const cell = (tr, value, cls) => {
  const td = create("td", undefined, cls);
  if (value instanceof Node) td.append(value);
  else td.textContent = value;
  tr.append(td);
};
const stamp = value => value ? new Date(value * 1000).toLocaleString() : "—";
const showToast = (message, error = false) => {
  $("toast").textContent = message;
  $("toast").className = error ? "bad" : "";
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").hidden = true, 6000);
};
async function api(path, method = "GET", data) {
  const response = await fetch("/api/" + path, {
    method,
    headers: {"X-ICS-Hub": "1", ...(data === undefined ? {} : {"Content-Type": "application/json"})},
    body: data === undefined ? undefined : JSON.stringify(data),
    cache: "no-store"
  });
  const result = await response.json();
  if (!response.ok) {
    const message = typeof result.detail === "string" ? result.detail :
      (Array.isArray(result.detail) ? result.detail.map(x => x.msg).join("; ") : "Request failed");
    throw new Error(message);
  }
  return result;
}
async function refresh() {
  try {
    state = await api("status");
    $("connection").className = "pill good";
    $("connection").replaceChildren(create("span", "", "dot"), document.createTextNode(state.syncing ? " Syncing" : " Online"));
    $("version").textContent = "v" + state.version;
    render();
  } catch (error) {
    $("connection").className = "pill bad";
    $("connection").replaceChildren(create("span", "", "dot"), document.createTextNode(" Offline"));
    showToast(error.message, true);
  }
}
async function perform(fn, message) {
  if (busy) return;
  busy = true;
  $("sync-all").disabled = true;
  updateConfigButtons();
  try {
    await fn();
    await refresh();
    if (message) showToast(message);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    busy = false;
    $("sync-all").disabled = false;
    updateConfigButtons();
  }
}
function render() {
  const active = state.sources.filter(s => s.enabled);
  const errors = active.filter(s => s.error).length;
  const pending = active.filter(s => !s.last_success && !s.error).length;
  $("active").textContent = active.length;
  $("source-total").textContent = state.sources.length + " configured";
  $("events").textContent = active.reduce((sum, s) => sum + s.event_count, 0);
  $("outputs-count").textContent = state.outputs.length;
  $("health").textContent = !active.length ? "Idle" : errors ? errors + " issue" + (errors === 1 ? "" : "s") : pending ? "Pending" : "Healthy";
  $("health").className = errors ? "bad" : pending ? "warn" : active.length ? "good" : "";
  $("health-label").textContent = errors ? "Cached data retained" : pending ? "Waiting for first fetch" : "No active source errors";
  $("source-empty").hidden = state.sources.length > 0;
  $("sources").replaceChildren();
  for (const s of state.sources) {
    const tr = create("tr");
    const title = create("div");
    title.append(create("strong", s.name));
    if (s.prefix) title.append(create("small", s.prefix));
    if (s.all_day) title.append(create("small", "All-day conversion enabled"));
    cell(tr, title);
    const status = create("div");
    const label = !s.enabled ? "Disabled" : s.error ? "Error" : s.last_success ? "Healthy" : "Pending";
    const cls = !s.enabled ? "" : s.error ? "bad" : s.last_success ? "good" : "warn";
    const pill = create("span", undefined, "pill " + cls);
    pill.append(create("span", "", "dot"), document.createTextNode(label));
    status.append(pill);
    if (s.error) status.append(create("small", s.error));
    cell(tr, status);
    cell(tr, String(s.event_count));
    cell(tr, s.interval + " min");
    cell(tr, stamp(s.last_success));
    const actions = create("div", undefined, "actions");
    const sync = button("Sync", () => perform(() => api("sources/" + s.id + "/sync", "POST"), "Source sync finished; see log."));
    sync.disabled = !s.enabled;
    actions.append(sync, button("Edit", () => sourceDialog(s)), button("Delete", () => {
      if (confirm("Delete source " + s.name + " and remove its events from published calendars?"))
        perform(() => api("sources/" + s.id, "DELETE"), "Source deleted.");
    }, "danger"));
    cell(tr, actions);
    $("sources").append(tr);
  }
  $("outputs").replaceChildren();
  for (const o of state.outputs) {
    const card = create("article", undefined, "output-card");
    const body = create("div");
    body.append(create("strong", o.name), create("small", o.all_sources ? "All enabled sources · default" :
      o.source_ids.map(id => state.sources.find(s => s.id === id)?.name || "").filter(Boolean).join(" · ") || "No sources selected"));
    const addUrl = (label, url) => {
      body.append(create("small", label, "url-label"));
      const row = create("div", undefined, "url-line");
      const input = create("input");
      input.value = url; input.readOnly = true; input.setAttribute("aria-label", label);
      row.append(input, button("Copy URL", async () => {
        try { await navigator.clipboard.writeText(url); showToast("Subscription URL copied."); }
        catch { input.focus(); input.select(); showToast("Select and copy the URL manually."); }
      }));
      body.append(row);
    };
    addUrl("Local subscription URL", location.origin + "/calendar/" + o.token + ".ics");
    if (o.external_url) {
      addUrl("External subscription URL · " + stamp(o.external_published_at), o.external_url);
    } else if (o.external_enabled) {
      body.append(create("small", state.sftp?.enabled ? "External publishing selected — awaiting upload" :
        "External publishing selected — disabled in Configuration", "warn"));
    }
    const actions = create("div", undefined, "actions");
    actions.append(button("Preview", () => openPreview(o)), button("Edit", () => outputDialog(o)),
      button("Reset link", () => {
        if (confirm("Reset the local and external subscription links? Remote revocation may be delayed until SFTP cleanup succeeds."))
          perform(() => api("outputs/" + o.id + "/rotate", "POST"), "Private URL reset.");
      }));
    if (!o.all_sources) actions.append(button("Delete", () => {
      if (confirm("Delete this published calendar? Sources will be kept. Remote revocation may be delayed until SFTP cleanup succeeds."))
        perform(() => api("outputs/" + o.id, "DELETE"), "Output deleted.");
    }, "danger"));
    card.append(body, actions);
    $("outputs").append(card);
  }
  renderConfig();
  renderUpdate();
  $("logs").replaceChildren();
  $("log-empty").hidden = state.logs.length > 0;
  for (const log of state.logs) {
    const tr = create("tr");
    cell(tr, stamp(log.ts)); cell(tr, log.source);
    cell(tr, log.message, log.status === "ok" ? "good" : "bad");
    cell(tr, "+" + log.added); cell(tr, String(log.updated)); cell(tr, "−" + log.removed);
    $("logs").append(tr);
  }
}
function sourceDialog(s) {
  sourceId = s ? s.id : null;
  $("source-title").textContent = s ? "Edit source" : "Add source";
  const f = $("source-form");
  f.elements.name.value = s?.name || "";
  f.elements.url.value = s?.url || "";
  f.elements.prefix.value = s?.prefix || "";
  f.elements.interval.value = s?.interval || 5;
  f.elements.enabled.checked = s ? Boolean(s.enabled) : true;
  f.elements.all_day.checked = Boolean(s?.all_day);
  $("source-dialog").showModal();
}
function outputDialog(o) {
  outputId = o ? o.id : null;
  $("output-title").textContent = o ? "Edit output" : "Add output";
  $("output-form").elements.name.value = o?.name || "";
  $("output-form").elements.external_enabled.checked = Boolean(o?.external_enabled);
  const choices = $("output-choices");
  choices.replaceChildren();
  if (o?.all_sources) {
    choices.append(create("p", "The default calendar always includes all enabled sources."));
  } else {
    choices.append(create("p", "Include these calendar sources:"));
    for (const s of state.sources) {
      const label = create("label", undefined, "check");
      const input = create("input");
      input.type = "checkbox"; input.name = "source_ids"; input.value = s.id;
      input.checked = o?.source_ids.includes(s.id) || false;
      label.append(input, document.createTextNode(s.name));
      choices.append(label);
    }
    if (!state.sources.length) choices.append(create("p", "No sources configured yet."));
  }
  $("output-dialog").showModal();
}
async function openPreview(o) {
  try {
    const result = await api("outputs/" + o.id + "/preview");
    $("preview-title").textContent = o.name;
    $("preview-count").textContent = result.events.length + " displayed of " + result.count +
      " calendar components (recurring series are not expanded).";
    $("preview-warning").textContent = (result.warnings || []).join(" ");
    $("preview-warning").hidden = !result.warnings?.length;
    $("preview-events").replaceChildren();
    for (const e of result.events) {
      const item = create("div", undefined, "preview-item");
      item.append(create("strong", e.summary),
        create("small", e.start + (e.all_day ? " · All day" : "") + (e.recurring ? " · Recurring" : "") + (e.location ? " · " + e.location : "")));
      $("preview-events").append(item);
    }
    $("preview-dialog").showModal();
  } catch (err) { showToast(err.message, true); }
}
$("source-form").addEventListener("submit", event => {
  event.preventDefault();
  const f = event.currentTarget.elements;
  const data = {name: f.name.value, url: f.url.value, prefix: f.prefix.value,
    interval: Number(f.interval.value), enabled: f.enabled.checked, all_day: f.all_day.checked};
  const id = sourceId;
  perform(async () => {
    await api(id ? "sources/" + id : "sources", id ? "PUT" : "POST", data);
    $("source-dialog").close();
  }, "Source saved. Scheduled synchronization will follow.");
});
$("output-form").addEventListener("submit", event => {
  event.preventDefault();
  const data = {name: event.currentTarget.elements.name.value,
    external_enabled: event.currentTarget.elements.external_enabled.checked,
    source_ids: [...$("output-choices").querySelectorAll("input:checked")].map(x => Number(x.value))};
  const id = outputId;
  perform(async () => {
    await api(id ? "outputs/" + id : "outputs", id ? "PUT" : "POST", data);
    $("output-dialog").close();
  }, "Output saved.");
});
document.querySelectorAll("[data-close]").forEach(b => b.addEventListener("click", () => $(b.dataset.close).close()));
$("sync-all").addEventListener("click", () => perform(() => api("sync", "POST"), "Sync finished; see log."));
$("add-source").addEventListener("click", () => sourceDialog(null));
$("add-output").addEventListener("click", () => outputDialog(null));
$("refresh").addEventListener("click", refresh);
function updateConfigButtons() {
  const configured = Boolean(state.sftp?.host && state.sftp?.password_saved);
  $("sftp-save").disabled = busy || !configLoaded;
  $("sftp-test").disabled = busy || !configured || configDirty;
  $("sftp-publish").disabled = busy || !configured || configDirty;
  renderUpdate();
}
function fillConfig(c) {
  const f = $("sftp-form").elements;
  for (const field of ["host", "username", "host_key", "remote_dir", "public_base_url"])
    f[field].value = c[field] || "";
  f.port.value = c.port || 22;
  f.interval.value = c.interval || 30;
  f.password.value = "";
  f.enabled.checked = Boolean(c.enabled);
  f.hosting_ready.checked = Boolean(c.hosting_ready);
  f.password.placeholder = c.password_saved ? "Leave blank to retain saved password" : "Enter SFTP password";
  $("sftp-password-note").textContent = c.password_saved ?
    "Password saved. A changed destination requires a new password." : "Stored only on this ICS Hub instance.";
  configLoaded = true;
  configDirty = false;
  updateConfigButtons();
}
function renderConfig() {
  const c = state.sftp;
  if (!c) return;
  const status = c.publishing ? "Working" : c.error ? "Attention" : c.enabled ? "Enabled" : "Disabled";
  $("sftp-state").textContent = status;
  $("sftp-state").className = c.error ? "warn" : c.enabled ? "good" : "";
  $("sftp-state-detail").textContent = c.enabled ? "Automatic publication active" : "Automatic uploads off";
  $("sftp-count").textContent = c.published_count;
  $("sftp-selected").textContent = c.selected_count + " selected calendars";
  $("sftp-pending").textContent = c.pending_revocations;
  $("sftp-pending").className = c.pending_revocations ? "warn" : "";
  $("sftp-last").textContent = stamp(c.last_success);
  $("sftp-test-time").textContent = c.tested_at ? "Test passed · " + stamp(c.tested_at) : "Connection not verified";
  $("sftp-error").textContent = c.error || "";
  $("sftp-error").hidden = !c.error;
  if (!configLoaded && !$("config-view").hidden) fillConfig(c);
  updateConfigButtons();
}
function navigate(config) {
  $("calendar-view").hidden = config;
  $("config-view").hidden = !config;
  for (const [id, active] of [["nav-calendars", !config], ["nav-config", config]]) {
    if (active) $(id).setAttribute("aria-current", "page");
    else $(id).removeAttribute("aria-current");
  }
  if (config) renderConfig();
}
$("nav-calendars").addEventListener("click", () => navigate(false));
$("nav-config").addEventListener("click", () => navigate(true));
const localAdmin = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const secureAdmin = location.protocol === "https:" || localAdmin;
let installingUpdate = false;
function renderUpdate() {
  const u = state.update;
  if (!u) return;
  $("update-current").textContent = "Installed: v" + u.current;
  $("update-available").textContent = u.available ? " · Latest: v" + u.available : "";
  $("update-message").textContent = u.message || "";
  $("update-result").textContent = u.last_result || "";
  $("update-result").hidden = !u.last_result;
  $("update-secure").hidden = secureAdmin;
  $("update-check").disabled = busy || installingUpdate || u.busy || Boolean(u.pending);
  $("update-install").disabled = busy || installingUpdate || !secureAdmin || !u.can_install || u.busy;
}
$("update-check").addEventListener("click", () => perform(async () => {
  state.update = await api("update/check", "POST");
  renderUpdate();
}));
$("update-install").addEventListener("click", async () => {
  const u = state.update;
  if (busy || installingUpdate || !u?.can_install || !secureAdmin) return;
  if (!confirm("Install ICS Hub v" + u.available + "? The service will restart briefly.")) return;
  installingUpdate = true;
  renderUpdate();
  try {
    await api("update/install", "POST", {version: u.available, revision: u.revision});
    $("update-message").textContent = "Downloaded and verified. Waiting for ICS Hub to restart…";
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 2000));
      try {
        const response = await fetch("/healthz", {cache: "no-store"});
        if (response.ok && (await response.json()).version === u.available) {
          location.reload();
          return;
        }
      } catch (_) { /* service is restarting */ }
    }
    showToast("Restart not yet confirmed. Refresh the Webconfig and check the update result.", true);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    installingUpdate = false;
    await refresh();
  }
});
$("sftp-secure").hidden = secureAdmin;
$("sftp-form").elements.password.disabled = !secureAdmin;
$("sftp-form").addEventListener("input", () => {
  configDirty = true;
  updateConfigButtons();
});
$("sftp-form").addEventListener("submit", event => {
  event.preventDefault();
  const f = event.currentTarget.elements;
  const data = {host: f.host.value, port: Number(f.port.value), username: f.username.value,
    password: f.password.disabled ? "" : f.password.value, host_key: f.host_key.value,
    remote_dir: f.remote_dir.value, public_base_url: f.public_base_url.value,
    interval: Number(f.interval.value), enabled: f.enabled.checked, hosting_ready: f.hosting_ready.checked};
  if (state.sftp?.enabled && !data.enabled &&
      !confirm("Disable external publishing and revoke every published external link? Cleanup will retry if the host is offline.")) return;
  perform(async () => {
    const result = await api("sftp", "PUT", data);
    fillConfig(result);
  }, "SFTP settings saved.");
});
async function remoteAction(action) {
  await perform(async () => {
    const result = await api("sftp/" + action, "POST");
    await refresh();
    if (!result.ok) throw new Error(result.message);
    showToast(result.message);
  });
}
$("sftp-test").addEventListener("click", () => remoteAction("test"));
$("sftp-publish").addEventListener("click", () => remoteAction("publish"));
refresh();
setInterval(() => { if (!busy && !installingUpdate) refresh(); }, 15000);
