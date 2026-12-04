// A small line-chart library written for this project (SVG, no dependencies).
// Colours and line styles come from CSS classes in style.css, so the charts follow
// the light/dark theme and work with the strict Content-Security-Policy.
(function () {
  "use strict";

  var NS = "http://www.w3.org/2000/svg";
  var W = 640, H = 190, M = { l: 46, r: 14, t: 12, b: 26 };

  function node(tag, attrs, text) {
    var n = document.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }

  function pad(n) { return n < 10 ? "0" + n : "" + n; }

  function clock(t, withDate) {
    var d = new Date(t * 1000);
    var hm = pad(d.getHours()) + ":" + pad(d.getMinutes());
    return withDate ? pad(d.getDate()) + "/" + pad(d.getMonth() + 1) + " " + hm : hm;
  }

  function niceMax(v) {
    if (!(v > 0)) return 1;
    var pow = Math.pow(10, Math.floor(Math.log(v) / Math.LN10));
    var n = v / pow;
    var step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10;
    return step * pow;
  }

  function fmt(v) { return v === null || v === undefined ? "-" : String(Number(v.toFixed(1))); }

  // options:
  //   points  - array of objects with a time `t` (seconds) and one value per series key
  //   series  - [{key, label, unit, cls}] drawn in order (later ones on top)
  //   from,to - x-axis range in seconds;  bucket - spacing of the points in seconds
  //   yMax    - fixed top of the y axis (optional);  limit - warning line (optional)
  //   withDate - show the date on the x axis (for long ranges);  label - accessible name
  function lineChart(container, o) {
    container.textContent = "";
    var points = o.points || [];
    var hasData = points.some(function (p) {
      return o.series.some(function (s) { return p[s.key] !== null && p[s.key] !== undefined; });
    });
    if (!hasData) {
      var empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No data in this period yet.";
      container.appendChild(empty);
      return;
    }

    var pw = W - M.l - M.r, ph = H - M.t - M.b;
    var max = o.yMax;
    if (max === undefined || max === null) {
      max = 0;
      points.forEach(function (p) {
        o.series.forEach(function (s) { if (p[s.key] > max) max = p[s.key]; });
      });
      if (o.limit !== undefined && o.limit !== null) max = Math.max(max, o.limit * 1.2);
      max = niceMax(max * 1.05);
    }
    var span = o.to - o.from;
    function X(t) { return M.l + ((t - o.from) / span) * pw; }
    function Y(v) { return M.t + ph - (Math.min(v, max) / max) * ph; }

    var svg = node("svg", { viewBox: "0 0 " + W + " " + H, "class": "chart", role: "img",
                            "aria-label": o.label || "chart" });

    var i, y, v;
    for (i = 0; i <= 4; i++) {
      v = (max * i) / 4;
      y = Y(v);
      svg.appendChild(node("line", { x1: M.l, x2: W - M.r, y1: y, y2: y, "class": "grid" }));
      svg.appendChild(node("text", { x: M.l - 6, y: y + 4, "text-anchor": "end", "class": "axis-text" },
                           max < 10 ? String(Number(v.toFixed(1))) : String(Math.round(v))));
    }
    for (i = 0; i <= 3; i++) {
      var anchor = i === 0 ? "start" : i === 3 ? "end" : "middle";
      var t = o.from + (span * i) / 3;
      svg.appendChild(node("text", { x: X(t), y: H - 6, "text-anchor": anchor, "class": "axis-text" },
                           clock(t, o.withDate)));
    }

    if (o.limit !== undefined && o.limit !== null && o.limit <= max) {
      svg.appendChild(node("line", { x1: M.l, x2: W - M.r, y1: Y(o.limit), y2: Y(o.limit), "class": "limit" }));
    }

    var maxGap = (o.bucket || 60) * 2.5;
    o.series.forEach(function (s) {
      var segments = [], current = [], prevT = null;
      points.forEach(function (p) {
        var value = p[s.key];
        if (value === null || value === undefined) { current = []; prevT = null; return; }
        if (prevT !== null && p.t - prevT > maxGap) current = [];
        if (current.length === 0) segments.push(current);
        current.push([X(p.t), Y(value)]);
        prevT = p.t;
      });
      segments.forEach(function (seg) {
        if (seg.length === 1) {
          svg.appendChild(node("circle", { cx: seg[0][0], cy: seg[0][1], r: 2.5, "class": "dot " + s.cls }));
        } else {
          var d = seg.map(function (pt, k) { return (k ? "L" : "M") + pt[0].toFixed(1) + " " + pt[1].toFixed(1); }).join(" ");
          svg.appendChild(node("path", { d: d, "class": "line " + s.cls }));
        }
      });
    });

    // Hover readout: a vertical line and a text line with the values at that time.
    var hoverLine = node("line", { y1: M.t, y2: M.t + ph, "class": "hover-line", visibility: "hidden" });
    var readout = node("text", { x: M.l + 4, y: M.t + 11, "class": "readout" }, "");
    var overlay = node("rect", { x: M.l, y: M.t, width: pw, height: ph, "class": "overlay" });
    svg.appendChild(hoverLine);
    svg.appendChild(readout);
    svg.appendChild(overlay);

    overlay.addEventListener("pointermove", function (ev) {
      var box = svg.getBoundingClientRect();
      if (!box.width) return;
      var t = o.from + (((ev.clientX - box.left) / box.width * W - M.l) / pw) * span;
      var best = null;
      points.forEach(function (p) { if (best === null || Math.abs(p.t - t) < Math.abs(best.t - t)) best = p; });
      if (best === null) return;
      hoverLine.setAttribute("x1", X(best.t));
      hoverLine.setAttribute("x2", X(best.t));
      hoverLine.setAttribute("visibility", "visible");
      readout.textContent = clock(best.t, true) + "   " + o.series.map(function (s) {
        return s.label + " " + fmt(best[s.key]) + (best[s.key] === null || best[s.key] === undefined ? "" : s.unit);
      }).join("  ·  ");
    });
    overlay.addEventListener("pointerleave", function () {
      hoverLine.setAttribute("visibility", "hidden");
      readout.textContent = "";
    });

    container.appendChild(svg);
  }

  window.NMDCharts = { lineChart: lineChart };
})();
