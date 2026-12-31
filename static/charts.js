// Charts drawn straight to SVG, following the diagram-design line and bar rules:
// bars start at zero, lines are never smoothed, gaps in the data stay gaps.

const NS = 'http://www.w3.org/2000/svg';
const DAY = 86400000;

export const toDate = (iso) => new Date(iso + 'T12:00:00Z');
const toIso = (d) => d.toISOString().slice(0, 10);
export const addDays = (iso, n) => toIso(new Date(+toDate(iso) + n * DAY));
export const dateText = (iso, opts) =>
  toDate(iso).toLocaleDateString('en-GB', { timeZone: 'UTC', ...opts });
const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;

function svg(tag, attrs = {}, text) {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  if (text !== undefined) el.textContent = text;
  return el;
}

// Weeks start on Monday; each source is averaged on its own so devices never blend
export function bucket(points, step) {
  if (step === 'day') return points.map(([day, value, source]) => ({ day, end: day, value, source }));
  const groups = new Map();
  for (const [day, value, source] of points) {
    const start = bucketStart(day, step);
    const key = start + source;
    if (!groups.has(key)) groups.set(key, { day: start, end: day, source, values: [] });
    const g = groups.get(key);
    g.values.push(value);
    g.end = day;
  }
  return [...groups.values()].map(({ values, ...g }) => ({ ...g, value: mean(values) }));
}

export function rolling(points, days = 7) {
  return points.map((p) => {
    const from = addDays(p.day, 1 - days);
    const near = points.filter((q) => q.source === p.source && q.day >= from && q.day <= p.day);
    return { ...p, value: mean(near.map((q) => q.value)) };
  });
}

const monday = (day) => addDays(day, -((toDate(day).getUTCDay() + 6) % 7));
const bucketStart = (day, step) => (step === 'month' ? day.slice(0, 7) + '-01' : monday(day));

// Totals per week or month, with empty periods kept as zero
export function totals(items, from, to, step) {
  const bars = new Map();
  for (let d = bucketStart(from, step); d <= to; d = bucketStart(addDays(d, step === 'month' ? 32 : 7), step)) {
    bars.set(d, { day: d, end: '', value: 0, parts: [] });
  }
  for (const { day, value, color } of items) {
    const bar = bars.get(bucketStart(day, step));
    if (!bar) continue;
    bar.value += value;
    const part = bar.parts.find((p) => p.color === color);
    part ? (part.value += value) : bar.parts.push({ value, color });
  }
  return [...bars.values()];
}

function ticks(min, max, count = 4) {
  const rough = (max - min || 1) / count;
  const mag = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= rough);
  const out = [];
  for (let v = Math.floor(min / step) * step; v < max + step; v += step) out.push(+v.toFixed(6));
  return out;
}

function dateTicks(from, to, width) {
  const span = (toDate(to) - toDate(from)) / DAY;
  const room = Math.max(2, Math.floor(width / 85));
  if (span <= 100) {
    const every = Math.max(1, Math.ceil(span / room / 7)) * 7;
    const out = [];
    for (let d = to; d >= from; d = addDays(d, -every)) out.unshift([d, dateText(d, { day: 'numeric', month: 'short' })]);
    return out;
  }
  const months = Math.ceil(span / 30.4);
  const every = [1, 2, 3, 6, 12, 24, 60].find((m) => months / m <= room) ?? 120;
  const out = [];
  let [y, m] = from.split('-').map(Number);
  for (m += 1; ; m += 1) {
    if (m > 12) { m = 1; y += 1; }
    const d = `${y}-${String(m).padStart(2, '0')}-01`;
    if (d > to) return out;
    if ((y * 12 + m - 1) % every === 0) {
      out.push([d, every >= 12 ? String(y) : dateText(d, { month: 'short', ...(m === 1 || span > 400 ? { year: '2-digit' } : {}) })]);
    }
  }
}

/**
 * series: [{ points: [[day, value, source]], label? }]
 * stacks: ready-made bars instead of series: [{ day, end, value, parts: [{ value, color }] }]
 * onHover(point | null) receives the bucket under the pointer.
 */
export function drawChart(box, { kind, series = [], stacks, from, to, step, color, format, switchDay, title, onHover, sparse, invert, gapDays }) {
  const width = box.clientWidth;
  const height = Math.min(320, Math.max(220, width * 0.34));
  const m = { top: 26, right: 12, bottom: 28, left: 48 };
  const lines = series.map((s) => ({ ...s, points: bucket(s.points, step) }));
  const all = stacks ?? lines.flatMap((s) => s.points).sort((a, b) => (a.day < b.day ? -1 : 1));
  const values = all.map((p) => p.value);
  const scale = ticks(kind === 'bar' ? 0 : Math.min(...values), Math.max(...values));
  const [lo, hi] = [scale[0], scale.at(-1)];
  const t0 = +toDate(from), t1 = +toDate(to);
  const stepDays = { day: 1, week: 7, month: 30.4 }[step];
  const slot = stepDays * (width - m.left - m.right) / ((t1 - t0) / DAY + stepDays);
  const x = (day) => m.left + slot / 2 + (Math.max(+toDate(day), t0) - t0) / (t1 - t0 || 1) * (width - m.left - m.right - slot);
  const y = (v) => {
    const share = (v - lo) / (hi - lo);
    return height - m.bottom - (invert ? 1 - share : share) * (height - m.top - m.bottom);
  };

  const root = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'img', tabindex: 0, 'aria-label': title });
  for (const v of scale) {
    root.append(
      svg('line', { x1: m.left, x2: width - m.right, y1: y(v), y2: y(v), stroke: 'var(--ink)', 'stroke-opacity': v === 0 && kind === 'bar' ? 1 : 0.13 }),
      svg('text', { x: m.left - 10, y: y(v) + 4, 'text-anchor': 'end' }, format(v, true)));
  }
  for (const [day, text] of dateTicks(from, to, width - m.left)) {
    const at = x(day);
    root.append(svg('text', { x: at, y: height - 8, 'text-anchor': at > width - 40 ? 'end' : 'middle' }, text));
  }

  if (kind === 'bar') {
    const w = Math.max(1, slot * 0.72);
    for (const p of all) {
      let below = 0;
      for (const part of p.parts ?? [{ value: p.value, color }]) {
        root.append(svg('rect', {
          x: x(p.day) - w / 2, y: y(below + part.value), width: w, height: Math.max(0, y(below) - y(below + part.value)), fill: part.color,
        }));
        below += part.value;
      }
    }
  } else {
    const maxGap = gapDays ?? (sparse ? Infinity : { day: 7, week: 21, month: 62 }[step]);
    for (const s of lines) {
      const smooth = step === 'day' && !sparse;
      if (smooth) {
        for (const p of s.points) root.append(svg('circle', { cx: x(p.day), cy: y(p.value), r: 2.5, fill: color, 'fill-opacity': 0.35 }));
      }
      const path = smooth ? rolling(s.points) : s.points;
      const runs = [];
      path.forEach((p, i) => {
        const prev = path[i - 1];
        if (!prev || prev.source !== p.source || (toDate(p.day) - toDate(prev.day)) / DAY > maxGap) runs.push([]);
        runs.at(-1).push(p);
      });
      for (const run of runs) {
        root.append(svg('polyline', {
          points: run.map((p) => `${x(p.day)},${y(p.value)}`).join(' '), fill: 'none', stroke: color,
          'stroke-width': 5, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', ...(s.faint ? { 'stroke-opacity': 0.45 } : {}),
        }));
        if (run.length === 1) root.append(svg('circle', { cx: x(run[0].day), cy: y(run[0].value), r: 4, fill: color }));
      }
      const last = path.at(-1);
      if (last && s.label) {
        // Older device on the left, newer on the right, so the two never collide
        root.append(svg('text', { class: 'strong', x: s.faint ? m.left : width - m.right, y: 14, 'text-anchor': s.faint ? 'start' : 'end' }, s.label));
      }
      if (last && !s.faint) root.append(svg('circle', { cx: x(last.day), cy: y(last.value), r: 7, fill: 'var(--ink)' }));
    }
  }

  if (switchDay && switchDay > from && switchDay <= to && all.some((p) => p.source === 'apple')) {
    const at = x(switchDay) - slot / 2;
    root.append(svg('line', { x1: at, x2: at, y1: 20, y2: height - m.bottom, stroke: 'var(--ink)', 'stroke-dasharray': '3 3' }));
    if (!series.some((s) => s.label)) {
      const flip = at > width / 2;
      root.append(svg('text', { class: 'strong', x: flip ? Math.min(at + 4, width - m.right) : at, y: 14, 'text-anchor': flip ? 'end' : 'start' },
        `Garmin from ${dateText(switchDay, { day: 'numeric', month: 'short' })}`));
    }
  }

  const cursor = svg('line', { y1: m.top, y2: height - m.bottom, stroke: 'var(--ink)', 'stroke-width': 2, visibility: 'hidden' });
  root.append(cursor);
  let index = null;
  const select = (i) => {
    index = i;
    if (i === null) cursor.setAttribute('visibility', 'hidden');
    else {
      const at = x(all[i].day);
      cursor.setAttribute('visibility', 'visible');
      cursor.setAttribute('x1', at);
      cursor.setAttribute('x2', at);
    }
    onHover(i === null ? null : all[i]);
  };
  const track = (e) => {
    const px = e.clientX - root.getBoundingClientRect().left;
    let best = 0;
    all.forEach((p, i) => { if (Math.abs(x(p.day) - px) < Math.abs(x(all[best].day) - px)) best = i; });
    if (best !== index) select(best);
  };
  root.addEventListener('pointerdown', track);
  root.addEventListener('pointermove', track);
  root.addEventListener('pointerleave', () => select(null));
  root.addEventListener('blur', () => select(null));
  root.addEventListener('keydown', (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!move) return;
    e.preventDefault();
    select(Math.min(all.length - 1, Math.max(0, (index ?? all.length - (move < 0 ? 0 : 1)) + move)));
  });
  box.replaceChildren(root);
}

// One thick line with a dot, like a stop on a subway map. The shaded stretch is the usual range.
export function drawGauge({ value, low, high, min, max }) {
  const a = Math.min(min, value, low), b = Math.max(max, value, high);
  const at = (v) => 14 + (v - a) / (b - a || 1) * 272;
  const root = svg('svg', { viewBox: '0 0 300 40', preserveAspectRatio: 'xMidYMid meet', 'aria-hidden': 'true' });
  root.append(
    svg('rect', { x: 0, y: 6, width: 300, height: 28, rx: 14, fill: 'var(--paper)' }),
    svg('rect', { x: at(low), y: 6, width: at(high) - at(low), height: 28, fill: 'var(--tone)', 'fill-opacity': 0.45 }),
    svg('circle', { cx: at(value), cy: 20, r: 11, fill: 'var(--ink)' }));
  return root;
}
