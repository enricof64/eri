/*
 * Minimal chart renderer for `chart` artifacts (SPEC §18). Runs INSIDE the
 * sandboxed artifact document: reads the validated spec from
 * <script type="application/json" id="artifact-data"> and draws an SVG into
 * #root. No dependencies, no network, text only through textContent.
 *
 * Spec (validated server-side, assist/artifacts/spec.py:check_chart):
 *   {kind: line|bar|area|pie|scatter, title?, x_label?, y_label?, unit?,
 *    labels: [..], series: [{name, values: [..], color?}], stacked?}
 */
(function () {
  'use strict';
  var NS = 'http://www.w3.org/2000/svg';
  var PALETTE = ['#2f6fdb', '#e0652b', '#1f9d74', '#c43c7c', '#8a63d2', '#c99a06',
    '#178bb0', '#7a8a2c', '#d04545', '#5b6b85', '#b5651d', '#2a9d8f'];

  function el(name, attrs, text) {
    var n = document.createElementNS(NS, name);
    for (var k in attrs) if (attrs[k] !== undefined && attrs[k] !== null) n.setAttribute(k, String(attrs[k]));
    if (text !== undefined) n.textContent = String(text);
    return n;
  }

  function niceStep(span, count) {
    var raw = span / Math.max(1, count);
    var mag = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    var norm = raw / mag;
    var step = norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10;
    return step * mag;
  }

  function ticks(min, max, count) {
    if (min === max) { min -= 1; max += 1; }
    var step = niceStep(max - min, count);
    var lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step;
    var out = [];
    for (var v = lo; v <= hi + step / 2; v += step) out.push(Math.round(v / step) * step);
    return out;
  }

  function fmt(v, unit) {
    if (v === null || v === undefined || isNaN(v)) return '–';
    var a = Math.abs(v);
    var s = a >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : a >= 1e4 ? (v / 1e3).toFixed(1) + 'k'
      : Number.isInteger(v) ? String(v) : v.toFixed(a < 1 ? 2 : 1);
    return unit ? s + ' ' + unit : s;
  }

  function color(s, i) { return s.color || PALETTE[i % PALETTE.length]; }

  function legend(svg, series, x, y, w) {
    var cx = x, cy = y;
    series.forEach(function (s, i) {
      var label = String(s.name);
      var width = 18 + label.length * 7 + 16;
      if (cx + width > x + w && cx > x) { cx = x; cy += 18; }
      svg.appendChild(el('rect', { x: cx, y: cy - 9, width: 10, height: 10, rx: 2, fill: color(s, i) }));
      svg.appendChild(el('text', { x: cx + 15, y: cy, class: 'lg' }, label));
      cx += width;
    });
    return cy + 14 - y;
  }

  function draw(spec, root) {
    root.textContent = '';
    var W = Math.max(280, root.clientWidth || 640);
    var H = Math.max(240, Math.min(560, Math.round(W * 0.6)));
    var svg = el('svg', { xmlns: NS, viewBox: '0 0 ' + W + ' ' + H, width: '100%', role: 'img' });
    var series = spec.series || [];
    var top = 12;
    if (spec.title) {
      svg.appendChild(el('text', { x: W / 2, y: 22, class: 'title', 'text-anchor': 'middle' }, spec.title));
      top = 36;
    }
    var lgH = series.length > 1 || spec.kind === 'pie' ? 0 : 0;
    root.appendChild(svg);

    if (spec.kind === 'pie') {
      var vals = series[0].values.map(function (v) { return Math.max(0, v || 0); });
      var total = vals.reduce(function (a, b) { return a + b; }, 0) || 1;
      var pieSeries = (spec.labels || []).map(function (l, i) { return { name: l, color: PALETTE[i % PALETTE.length] }; });
      var lh = legend(svg, pieSeries, 12, H - 14 - 18 * Math.ceil(pieSeries.length / Math.max(1, Math.floor(W / 140))) + 18, W - 24);
      var r = Math.max(40, Math.min(W, H - top - lh - 20) / 2 - 8);
      var cx = W / 2, cy = top + r + 6, a0 = -Math.PI / 2;
      vals.forEach(function (v, i) {
        var a1 = a0 + (v / total) * Math.PI * 2;
        var large = a1 - a0 > Math.PI ? 1 : 0;
        var d = vals.length === 1 || v >= total
          ? 'M ' + (cx - r) + ' ' + cy + ' a ' + r + ' ' + r + ' 0 1 0 ' + 2 * r + ' 0 a ' + r + ' ' + r + ' 0 1 0 ' + -2 * r + ' 0'
          : 'M ' + cx + ' ' + cy + ' L ' + (cx + r * Math.cos(a0)) + ' ' + (cy + r * Math.sin(a0)) +
            ' A ' + r + ' ' + r + ' 0 ' + large + ' 1 ' + (cx + r * Math.cos(a1)) + ' ' + (cy + r * Math.sin(a1)) + ' Z';
        var p = el('path', { d: d, fill: PALETTE[i % PALETTE.length], class: 'slice' });
        p.appendChild(el('title', {}, (spec.labels[i] || '') + ': ' + fmt(v, spec.unit) + ' (' + Math.round(v / total * 100) + '%)'));
        svg.appendChild(p);
        var mid = (a0 + a1) / 2;
        if (v / total > 0.06) {
          svg.appendChild(el('text', { x: cx + r * 0.62 * Math.cos(mid), y: cy + r * 0.62 * Math.sin(mid) + 4,
            'text-anchor': 'middle', class: 'pl' }, Math.round(v / total * 100) + '%'));
        }
        a0 = a1;
      });
      return;
    }

    var scatter = spec.kind === 'scatter';
    var stacked = !!spec.stacked && (spec.kind === 'bar' || spec.kind === 'area');
    var labels = spec.labels || [];
    var n = scatter ? 0 : labels.length;
    var ys = [], xs = [];
    if (scatter) {
      series.forEach(function (s) { s.values.forEach(function (p) { if (p[0] !== null) xs.push(p[0]); if (p[1] !== null) ys.push(p[1]); }); });
    } else if (stacked) {
      for (var i = 0; i < n; i++) {
        var pos = 0, neg = 0;
        series.forEach(function (s) { var v = s.values[i] || 0; if (v >= 0) pos += v; else neg += v; });
        ys.push(pos, neg);
      }
    } else {
      series.forEach(function (s) { s.values.forEach(function (v) { if (v !== null) ys.push(v); }); });
    }
    var ymin = Math.min.apply(null, ys.concat(spec.kind === 'line' || scatter ? [] : [0]));
    var ymax = Math.max.apply(null, ys.concat(spec.kind === 'line' || scatter ? [] : [0]));
    if (!isFinite(ymin)) { ymin = 0; ymax = 1; }
    var yt = ticks(ymin, ymax, 5);
    var y0 = yt[0], y1 = yt[yt.length - 1];
    var lgLines = series.length > 1 ? 1 + Math.floor(series.length * 120 / W) : 0;
    var left = 16 + Math.max.apply(null, yt.map(function (v) { return fmt(v).length; })) * 7 + (spec.y_label ? 16 : 0);
    var bottom = 28 + (spec.x_label ? 18 : 0) + lgLines * 18;
    var right = 14;
    var pw = W - left - right, ph = H - top - bottom;
    var Y = function (v) { return top + ph - (v - y0) / (y1 - y0) * ph; };
    var X, xt = [];
    if (scatter) {
      var xmin = Math.min.apply(null, xs), xmax = Math.max.apply(null, xs);
      xt = ticks(isFinite(xmin) ? xmin : 0, isFinite(xmax) ? xmax : 1, 6);
      X = function (v) { return left + (v - xt[0]) / (xt[xt.length - 1] - xt[0]) * pw; };
    } else {
      var band = pw / Math.max(1, n);
      X = function (i) { return left + band * (i + 0.5); };
    }
    // grid + y axis
    yt.forEach(function (v) {
      svg.appendChild(el('line', { x1: left, x2: left + pw, y1: Y(v), y2: Y(v), class: v === 0 ? 'zero' : 'grid' }));
      svg.appendChild(el('text', { x: left - 6, y: Y(v) + 4, 'text-anchor': 'end', class: 'tick' }, fmt(v)));
    });
    if (spec.y_label || spec.unit) {
      svg.appendChild(el('text', { x: 12, y: top + ph / 2, class: 'axis', 'text-anchor': 'middle',
        transform: 'rotate(-90 12 ' + (top + ph / 2) + ')' }, (spec.y_label || '') + (spec.unit ? ' (' + spec.unit + ')' : '')));
    }
    // x axis
    if (scatter) {
      xt.forEach(function (v) {
        svg.appendChild(el('text', { x: X(v), y: top + ph + 16, 'text-anchor': 'middle', class: 'tick' }, fmt(v)));
      });
    } else {
      var every = Math.max(1, Math.ceil(n * 46 / pw));
      labels.forEach(function (l, i) {
        if (i % every) return;
        svg.appendChild(el('text', { x: X(i), y: top + ph + 16, 'text-anchor': 'middle', class: 'tick' }, l));
      });
    }
    if (spec.x_label) {
      svg.appendChild(el('text', { x: left + pw / 2, y: top + ph + 34, 'text-anchor': 'middle', class: 'axis' }, spec.x_label));
    }
    // marks
    if (spec.kind === 'bar') {
      var bw = (pw / Math.max(1, n)) * 0.72;
      var base = [];
      series.forEach(function (s, si) {
        s.values.forEach(function (v, i) {
          if (v === null) return;
          var x, w, from, to;
          if (stacked) {
            var b = base[i] || [0, 0];
            from = v >= 0 ? b[0] : b[1]; to = from + v;
            if (v >= 0) b[0] = to; else b[1] = to;
            base[i] = b; w = bw; x = X(i) - bw / 2;
          } else {
            w = bw / series.length; x = X(i) - bw / 2 + w * si; from = 0; to = v;
          }
          var r = el('rect', { x: x, y: Math.min(Y(from), Y(to)), width: Math.max(1, w - 1),
            height: Math.max(1, Math.abs(Y(to) - Y(from))), fill: color(s, si), rx: 2 });
          r.appendChild(el('title', {}, s.name + ' · ' + (labels[i] || '') + ': ' + fmt(v, spec.unit)));
          svg.appendChild(r);
        });
      });
    } else if (scatter) {
      series.forEach(function (s, si) {
        s.values.forEach(function (p) {
          if (p[0] === null || p[1] === null) return;
          var c = el('circle', { cx: X(p[0]), cy: Y(p[1]), r: 4, fill: color(s, si), 'fill-opacity': 0.8 });
          c.appendChild(el('title', {}, s.name + ': ' + fmt(p[0]) + ', ' + fmt(p[1], spec.unit)));
          svg.appendChild(c);
        });
      });
    } else {
      var acc = [];
      series.forEach(function (s, si) {
        var pts = [], prev = [];
        s.values.forEach(function (v, i) {
          if (v === null) return;
          var lo = stacked ? (acc[i] || 0) : (y0 > 0 ? y0 : Math.min(0, y1));
          var hi = stacked ? lo + v : v;
          if (stacked) acc[i] = hi;
          pts.push([X(i), Y(hi)]); prev.push([X(i), Y(stacked ? lo : (y0 > 0 ? y0 : Math.max(y0, Math.min(0, y1))))]);
        });
        if (!pts.length) return;
        var d = pts.map(function (p, i) { return (i ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1); }).join(' ');
        if (spec.kind === 'area') {
          var back = prev.slice().reverse().map(function (p) { return 'L' + p[0].toFixed(1) + ' ' + p[1].toFixed(1); }).join(' ');
          svg.appendChild(el('path', { d: d + ' ' + back + ' Z', fill: color(s, si), 'fill-opacity': 0.22 }));
        }
        svg.appendChild(el('path', { d: d, fill: 'none', stroke: color(s, si), 'stroke-width': 2.2,
          'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
        var k = 0;
        s.values.forEach(function (v, i) {
          if (v === null) return;
          var p = pts[k++];
          var c = el('circle', { cx: p[0], cy: p[1], r: n > 40 ? 2 : 3.5, fill: color(s, si), class: 'pt' });
          c.appendChild(el('title', {}, s.name + ' · ' + (labels[i] || '') + ': ' + fmt(v, spec.unit)));
          svg.appendChild(c);
        });
      });
    }
    if (series.length > 1) legend(svg, series, left, H - 8 - (lgLines - 1) * 18, pw);
    void lgH;
  }

  function boot() {
    var root = document.getElementById('root');
    var spec;
    try { spec = JSON.parse(document.getElementById('artifact-data').textContent); }
    catch (e) { root.textContent = 'Invalid chart'; return; }
    draw(spec, root);
    var t = null;
    window.addEventListener('resize', function () { clearTimeout(t); t = setTimeout(function () { draw(spec, root); }, 120); });
  }
  boot();
})();
