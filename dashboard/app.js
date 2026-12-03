// Dashboard logic. All text from the server is inserted with textContent,
// never innerHTML, so a device name cannot inject HTML or script.
(function () {
  "use strict";

  var REFRESH_MS = 5000;
  var token = null, role = null, timer = null;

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
      if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("signed out"); }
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
    $("app-view").hidden = true;
    $("login-view").hidden = false;
    $("password").value = "";
  }

  function showApp() {
    $("login-view").hidden = true;
    $("app-view").hidden = false;
    var isAdmin = role === "admin";
    Array.prototype.forEach.call(document.querySelectorAll(".admin-only"), function (n) { n.hidden = !isAdmin; });
    var name = ""; try { name = sessionStorage.getItem("nmd_user") || ""; } catch (e) { /* ignore */ }
    $("who").textContent = name + (role ? " (" + role + ")" : "");
    refresh();
    clearInterval(timer);
    timer = setInterval(refresh, REFRESH_MS);
  }

  function refresh() {
    Promise.all([api("GET", "/api/summary"), api("GET", "/api/devices"), api("GET", "/api/incidents?limit=15")])
      .then(function (r) { renderSummary(r[0]); renderDevices(r[1]); renderIncidents(r[2]); })
      .catch(function () { /* a failed refresh keeps the last data on screen */ });
  }

  function renderSummary(s) {
    $("n-up").textContent = s.up; $("n-down").textContent = s.down; $("n-unknown").textContent = s.unknown;
    $("updated").textContent = "Updated " + new Date().toLocaleTimeString();
  }

  function renderDevices(devices) {
    var body = $("devices");
    body.textContent = "";
    $("no-devices").hidden = devices.length > 0;
    devices.forEach(function (d) {
      var tr = document.createElement("tr");
      var badge = el("span", null, "badge " + d.status);
      badge.appendChild(el("span", null, "dot"));
      badge.appendChild(document.createTextNode(d.status === "unknown" ? "pending" : d.status));
      var statusCell = document.createElement("td"); statusCell.appendChild(badge);
      tr.appendChild(statusCell);
      tr.appendChild(el("td", d.name));
      tr.appendChild(el("td", d.host));
      tr.appendChild(el("td", d.check_type === "tcp" ? "TCP " + d.port : "Ping"));
      tr.appendChild(el("td", d.latency_ms == null ? "-" : d.latency_ms.toFixed(1) + " ms"));
      tr.appendChild(el("td", d.uptime_24h == null ? "-" : d.uptime_24h + " %"));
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
      body.appendChild(tr);
    });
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

  loadToken();
  if (token) { showApp(); } else { showLogin(); }
})();
