// Dashboard logic. All text from the server is inserted with textContent,
// never innerHTML, so a device name cannot inject HTML or script.
(function () {
  "use strict";

  var REFRESH_MS = 5000;
  var token = null, role = null, timer = null;
  var selectedId = null, range = "24h";

  function $(id) { return document.getElementById(id); }
  function el(tag, text, cls) {
    var node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function loadToken() {
    try { token = sessionStorage.getItem("nmd_token"); role = sessionStorage.getItem("nmd_role"); }
    catch (e) { token = null; }
  }
  function saveToken(t, r, name) {
    token = t; role = r;
    try { sessionStorage.setItem("nmd_token", t); sessionStorage.setItem("nmd_role", r);
          sessionStorage.setItem("nmd_user", name); } catch (e) { /* storage blocked: stay in memory */ }
  }
  function clearToken() {
    token = role = null;
    try { sessionStorage.clear(); } catch (e) { /* ignore */ }
  }

  function api(method, path, body) {
    var opts = { method: method, headers: {} };
    if (token) opts.headers["Authorization"] = "Bearer " + token;
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(path, opts).then(function (res) {
      if (res.status === 401 && path !== "/api/login") { clearToken(); showLogin(); throw new Error("signed out"); }
      if (res.status === 204) return null;
      return res.json().catch(function () { return {}; }).then(function (data) {
        if (!res.ok) throw new Error(errorText(data) || ("Error " + res.status));
        return data;
      });
    });
  }

  function errorText(data) {
    if (!data || !data.detail) return "";
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail) && data.detail[0] && data.detail[0].msg) return data.detail[0].msg;
    return "Invalid input";
  }

  function ago(ts) {
    if (!ts) return "never";
    var s = Math.max(0, Math.round(Date.now() / 1000 - ts));
    if (s < 60) return s + "s ago";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    return Math.floor(s / 86400) + "d ago";
  }
  function stamp(ts) { return ts ? new Date(ts * 1000).toLocaleString() : ""; }

  function showLogin() {
    clearInterval(timer);
    selectedId = null;
    $("detail").hidden = true;
    $("app-view").hidden = true;
    $("login-view").hidden = false;
    $("password").value = "";
  }

  function showApp() {
    $("login-view").hidden = true;
    $("app-view").hidden = false;
    var isAdmin = role === "admin";
    Array.prototype.forEach.call(document.querySelectorAll(".admin-only"), function (n) { n.hidden = !isAdmin; });
    $("detail").hidden = selectedId === null;
    var name = ""; try { name = sessionStorage.getItem("nmd_user") || ""; } catch (e) { /* ignore */ }
    $("who").textContent = name + (role ? " (" + role + ")" : "");
    refresh();
    clearInterval(timer);
    timer = setInterval(refresh, REFRESH_MS);
  }

  function refresh() {
    Promise.all([api("GET", "/api/summary"), api("GET", "/api/devices"), api("GET", "/api/incidents?limit=15")])
      .then(function (r) { renderSummary(r[0]); renderDevices(r[1]); renderIncidents(r[2]); loadMetrics(); })
      .catch(function () { /* a failed refresh keeps the last data on screen */ });
  }

  function renderSummary(s) {
    $("n-up").textContent = s.up; $("n-degraded").textContent = s.degraded;
    $("n-down").textContent = s.down; $("n-unknown").textContent = s.unknown;
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString();
  }

  function fixed(value, digits, suffix) {
    return value === null || value === undefined ? "-" : Number(value).toFixed(digits) + suffix;
  }

  function renderDevices(devices) {
    var body = $("devices");
    body.textContent = "";
    $("no-devices").hidden = devices.length > 0;
    var stillThere = false;
    devices.forEach(function (d) {
      if (d.id === selectedId) stillThere = true;
      var tr = document.createElement("tr");
      tr.className = "clickable" + (d.id === selectedId ? " selected" : "");
      tr.title = "Show graphs";
      var badge = el("span", null, "badge " + d.status);
      badge.appendChild(el("span", null, "dot"));
      badge.appendChild(document.createTextNode(d.status === "unknown" ? "pending" : d.status));
      var statusCell = document.createElement("td"); statusCell.appendChild(badge);
      tr.appendChild(statusCell);
      tr.appendChild(el("td", d.name));
      tr.appendChild(el("td", d.host));
      tr.appendChild(el("td", d.check_type === "tcp" ? "TCP " + d.port : "Ping"));
      tr.appendChild(el("td", fixed(d.latency_ms, 1, " ms")));
      tr.appendChild(el("td", fixed(d.loss_pct, 0, " %")));
      tr.appendChild(el("td", d.uptime_24h === null || d.uptime_24h === undefined ? "-" : d.uptime_24h + " %"));
      tr.appendChild(el("td", ago(d.last_checked)));
      var actions = el("td"); actions.className = "admin-only";
      if (role === "admin") {
        var del = el("button", "Delete", "danger");
        del.addEventListener("click", function () {
          if (window.confirm("Delete " + d.name + " and its history?")) {
            api("DELETE", "/api/devices/" + d.id).then(refresh).catch(function (e) { window.alert(e.message); });
          }
        });
        actions.appendChild(del);
      } else { actions.hidden = true; }
      tr.appendChild(actions);
      tr.addEventListener("click", function (ev) {
        if (ev.target.tagName === "BUTTON") return;
        selectDevice(d);
        tr.classList.add("selected");
      });
      body.appendChild(tr);
    });
    if (selectedId !== null && !stillThere) { selectedId = null; $("detail").hidden = true; }
  }

  function renderIncidents(items) {
    var list = $("incidents");
    list.textContent = "";
    $("no-incidents").hidden = items.length > 0;
    items.forEach(function (i) {
      var li = document.createElement("li");
      li.appendChild(el("strong", i.device_name));
      li.appendChild(document.createTextNode(" went down " + stamp(i.started_at) +
        (i.ended_at ? ", recovered " + stamp(i.ended_at) : " (still down)")));
      list.appendChild(li);
    });
  }

  // ---- device detail: charts and warning limits ---------------------------------

  function selectDevice(d) {
    selectedId = d.id;
    $("detail-title").textContent = d.name + " (" + d.host + ")";
    $("t-latency").value = d.latency_warn_ms === null || d.latency_warn_ms === undefined ? "" : d.latency_warn_ms;
    $("t-loss").value = d.loss_warn_pct === null || d.loss_warn_pct === undefined ? "" : d.loss_warn_pct;
    $("thresholds-msg").textContent = "";
    $("detail").hidden = false;
    Array.prototype.forEach.call(document.querySelectorAll("#devices tr"), function (tr) {
      tr.classList.remove("selected");
    });
    updateRangeButtons();
    loadMetrics();
    $("detail").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function updateRangeButtons() {
    Array.prototype.forEach.call(document.querySelectorAll("#range-buttons button"), function (b) {
      var active = b.getAttribute("data-range") === range;
      b.classList.toggle("active", active);
      b.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function loadMetrics() {
    if (selectedId === null) return;
    var id = selectedId, r = range;
    api("GET", "/api/devices/" + id + "/metrics?range=" + r)
      .then(function (m) { if (id === selectedId && r === range) drawCharts(m); })
      .catch(function () { /* keep the previous charts */ });
  }

  function drawCharts(m) {
    var to = m.server_time, from = to - m.seconds, withDate = m.range === "7d";
    $("t-latency").placeholder = "Latency limit (default " + m.default_latency_warn_ms + " ms)";
    $("t-loss").placeholder = "Loss limit (default " + m.default_loss_warn_pct + " %)";
    var common = { points: m.points, from: from, to: to, bucket: m.bucket_seconds, withDate: withDate };
    NMDCharts.lineChart($("chart-latency"), Object.assign({}, common, {
      label: "Latency and jitter", limit: m.latency_warn_ms,
      series: [
        { key: "latency_max", label: "max", unit: " ms", cls: "line-max" },
        { key: "latency_avg", label: "avg", unit: " ms", cls: "line-main" },
        { key: "jitter_ms", label: "jitter", unit: " ms", cls: "line-jitter" }
      ]
    }));
    NMDCharts.lineChart($("chart-loss"), Object.assign({}, common, {
      label: "Packet loss", yMax: 100, limit: m.loss_warn_pct,
      series: [{ key: "loss_pct", label: "loss", unit: " %", cls: "line-loss" }]
    }));
    NMDCharts.lineChart($("chart-uptime"), Object.assign({}, common, {
      label: "Uptime", yMax: 100,
      series: [{ key: "uptime_pct", label: "uptime", unit: " %", cls: "line-up" }]
    }));
  }

  Array.prototype.forEach.call(document.querySelectorAll("#range-buttons button"), function (b) {
    b.addEventListener("click", function () {
      range = b.getAttribute("data-range");
      updateRangeButtons();
      loadMetrics();
    });
  });

  $("thresholds-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var lat = $("t-latency").value.trim(), loss = $("t-loss").value.trim();
    var payload = { latency_warn_ms: lat === "" ? null : Number(lat), loss_warn_pct: loss === "" ? null : Number(loss) };
    if ((payload.latency_warn_ms !== null && isNaN(payload.latency_warn_ms)) ||
        (payload.loss_warn_pct !== null && isNaN(payload.loss_warn_pct))) {
      $("thresholds-msg").textContent = "Limits must be numbers.";
      return;
    }
    api("PUT", "/api/devices/" + selectedId + "/thresholds", payload)
      .then(function () { $("thresholds-msg").textContent = "Saved. Leave a box empty to use the default."; loadMetrics(); })
      .catch(function (e) { $("thresholds-msg").textContent = e.message; });
  });

  // ---- login, logout, add device ------------------------------------------------

  $("login-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    $("login-error").textContent = "";
    api("POST", "/api/login", { username: $("username").value, password: $("password").value })
      .then(function (data) { saveToken(data.token, data.role, data.username); showApp(); })
      .catch(function (e) { $("login-error").textContent = e.message; });
  });

  $("logout").addEventListener("click", function () { clearToken(); showLogin(); });

  $("d-type").addEventListener("change", function () {
    $("d-port").hidden = $("d-type").value !== "tcp";
    $("d-port").required = $("d-type").value === "tcp";
  });

  $("add-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    $("add-error").textContent = "";
    var type = $("d-type").value;
    var payload = { name: $("d-name").value, host: $("d-host").value, check_type: type };
    if (type === "tcp") payload.port = parseInt($("d-port").value, 10);
    api("POST", "/api/devices", payload)
      .then(function () { $("add-form").reset(); $("d-port").hidden = true; refresh(); })
      .catch(function (e) { $("add-error").textContent = e.message; });
  });

  updateRangeButtons();
  loadToken();
  if (token) { showApp(); } else { showLogin(); }
})();
