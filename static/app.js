import { addDays, dateText, drawChart, drawGauge, totals } from './charts.js';

const main = document.querySelector('#main');
const notice = document.querySelector('#notice');
const syncButton = document.querySelector('#sync');
let data;
let range = '3m';

const whole = (v) => Math.round(v).toLocaleString('en-GB');
const hours = (v, axis) => {
  if (axis) return `${+v.toFixed(1)} h`;
  const min = Math.round(v * 60);
  return `${Math.floor(min / 60)}:${String(min % 60).padStart(2, '0')}`;
};
const oneDecimal = (v) => v.toFixed(1);

const SIGNALS = [
  { key: 'hrv_rmssd', name: 'Heart rate variability', tone: 'hrv_rmssd', unit: 'ms, average last night', format: whole },
  { key: 'resting_hr', name: 'Resting heart rate', tone: 'resting_hr', unit: 'beats per minute', format: whole },
  { key: 'sleep_hours', name: 'Sleep', tone: 'sleep', unit: 'hours and minutes', format: hours },
  { key: 'body_battery', name: 'Body Battery', tone: 'body_battery', unit: 'highest of the day, out of 100', format: whole, dark: true },
];
const TRENDS = [
  { name: 'Sleep', tone: 'sleep', metrics: ['sleep_hours'], kind: 'bar', unit: 'hours and minutes', format: hours, wide: true },
  { name: 'Resting heart rate', tone: 'resting_hr', metrics: ['resting_hr'], kind: 'line', unit: 'beats per minute', format: whole },
  { name: 'Heart rate variability', tone: 'hrv_rmssd', metrics: ['hrv_sdnn', 'hrv_rmssd'], kind: 'line', unit: 'ms', format: whole,
    note: 'Apple Watch and Garmin measure this differently. Compare each line only with itself.' },
  { name: 'Steps', tone: 'steps', metrics: ['steps'], kind: 'bar', unit: 'steps a day', format: whole, wide: true },
  { name: 'Weight', tone: 'weight', metrics: ['weight'], kind: 'line', unit: 'kg', format: oneDecimal, latest: true, anyDevice: true },
  { name: 'VO2 max', tone: 'vo2max', metrics: ['vo2max'], kind: 'line', unit: 'ml/kg/min', format: oneDecimal, latest: true },
];
const HRV_LABEL = { hrv_sdnn: 'Apple Watch, SDNN', hrv_rmssd: 'Garmin, RMSSD' };
// Fixed colours, in stacking order, so a sport looks the same in every period
const SPORTS = {
  Gym: '#111', Running: '#d9000f', Climbing: '#00752b', 'Cross-country skiing': '#6db7f2', Surfing: '#0a48c4',
  Cycling: '#ffd91a', Walking: '#f29bc4', Football: '#6a3fd0', 'Racket sports': '#e04a00', Other: '#a39c89',
};
const SLOWEST_PACE = 12; // min/km; slower sessions are walks or a watch left running
const DISTANCE_SPORTS = ['Running', 'Cross-country skiing'];
const VERDICT = {
  hard: ['Go hard', 'Your recovery looks normal today.'],
  steady: ['Go steady', 'One signal is off, so keep it moderate.'],
  easy: ['Go easy', 'More than one signal is off. Rest or keep it light.'],
};
const STAGES = { deep: ['Deep', '#062a78'], light: ['Light', '#7fb0f2'], rem: ['REM', '#0a48c4'], awake: ['Awake', '#ffd91a'] };
const RANGES = { '1m': ['1 month', 30], '3m': ['3 months', 91], '1y': ['1 year', 365], all: ['All', null] };

function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in el ? (el[k] = v) : el.setAttribute(k, v);
  el.append(...children.filter((c) => c != null));
  return el;
}
const day = (iso) => dateText(iso, { weekday: 'short', day: 'numeric', month: 'short' });

function setup() {
  return h('section', { className: 'grid' },
    h('div', { className: 'wide' }, h('h1', {}, 'No data yet')),
    h('div', { className: 'wide' }, h('ol', { className: 'steps-list' },
      h('li', {}, 'Copy your Garmin personal API key, then run ', h('code', {}, 'pbpaste > data/garmin_key.txt'), ' in the project folder.'),
      h('li', {}, 'Press Sync now.'),
      h('li', {}, 'For your Apple Watch history, run ', h('code', {}, 'python3 apple_health.py path/to/export.zip'), '.'))));
}

function tile({ key, name, tone, unit, format, dark }) {
  const s = data.signals[key];
  const el = h('article', { className: `tile${dark ? ' dark' : ''}` }, h('h2', {}, name));
  el.style.setProperty('--tone', `var(--${tone})`);
  if (!s) {
    el.append(h('p', { className: 'foot' }, 'No Garmin reading yet.'));
    return el;
  }
  el.append(h('p', { className: 'huge' }, format(s.value)),
    h('p', { className: 'small' }, s.day === data.today ? unit : `${unit}, ${day(s.day)}`));
  const foot = h('div', { className: 'foot' });
  if (s.low === undefined) {
    foot.append(h('p', { className: 'verdict' }, 'Learning your usual range'),
      h('p', { className: 'small' }, `${s.days} of ${s.days_needed} days collected`));
  } else {
    const verdict = s.value < s.low ? 'Below your usual range' : s.value > s.high ? 'Above your usual range' : 'Within your usual range';
    foot.append(h('p', { className: 'verdict' }, verdict), drawGauge(s),
      h('p', { className: 'small' }, `Usually ${format(s.low)} to ${format(s.high)}`));
  }
  el.append(foot);
  return el;
}

function activity(a) {
  const min = Math.round((a.duration_s ?? 0) / 60);
  const type = a.type.replaceAll('_', ' ');
  return h('li', {},
    h('strong', {}, a.name || type[0].toUpperCase() + type.slice(1)),
    h('span', {}, min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`),
    h('span', {}, a.distance_m ? `${(a.distance_m / 1000).toFixed(1)} km` : ''),
    h('span', {}, a.avg_hr ? `${whole(a.avg_hr)} bpm` : ''));
}

function readiness() {
  const { verdict, off, fine } = data.readiness;
  const [answer, meaning] = VERDICT[verdict] ?? ['Not sure yet', 'This needs at least three of today\u2019s readings, each with 14 earlier days.'];
  const reasons = SIGNALS.filter((s) => off.includes(s.key))
    .map((s) => `${s.name} is ${s.key === 'resting_hr' ? 'above' : 'below'} your usual range.`);
  const dots = h('ul', { className: 'dots' }, ...SIGNALS.map((s) => {
    const state = off.includes(s.key) ? 'off' : fine.includes(s.key) ? 'fine' : 'missing';
    const li = h('li', { className: state }, h('span', { className: 'dot' }),
      h('span', { className: 'small' }, s.name, h('br'), { off: 'Off', fine: 'Fine', missing: 'No reading' }[state]));
    li.style.setProperty('--tone', `var(--${s.tone})`);
    return li;
  }));
  return h('div', { className: 'wide verdict-row' },
    h('div', {},
      h('h2', {}, dateText(data.today, { weekday: 'long', day: 'numeric', month: 'long' })),
      h('h1', { className: 'huge' }, answer),
      h('p', {}, [meaning, ...reasons].join(' ')),
      h('p', { className: 'small muted' }, 'If you feel ill or sore, trust that over this.')),
    dots);
}

function sleepStages() {
  const s = data.sleep;
  const all = s?.stages.reduce((sum, x) => sum + x.seconds, 0);
  if (!all) return null;
  // Garmin's stage targets are shares of time asleep, so awake time is left out of the percentages
  const asleep = all - s.stages.find((x) => x.name === 'awake').seconds;
  const clock = (ms) => new Date(ms).toLocaleTimeString('en-GB', { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' });
  const facts = [s.day === data.today ? 'Last night' : day(s.day),
    s.start && s.end && `${clock(s.start)} to ${clock(s.end)}`, s.score && `sleep score ${s.score} of 100`];
  const bar = h('div', { className: 'stages', 'aria-hidden': 'true' });
  const list = h('ul', { className: 'stage-list' });
  for (const { name, seconds, target } of s.stages) {
    const [label, color] = STAGES[name];
    const piece = h('div');
    piece.style.cssText = `flex-grow:${seconds};background:${color}`;
    bar.append(piece);
    const share = Math.round(seconds / asleep * 100);
    const swatch = h('span', { className: 'swatch' });
    swatch.style.background = color;
    list.append(h('li', {}, h('h3', {}, swatch, label), h('p', { className: 'huge' }, hours(seconds / 3600)),
      h('p', { className: 'small muted' }, name === 'awake' ? 'during the night'
        : `${share}% of sleep${target[1] ? `, target ${whole(target[0])} to ${whole(target[1])}%` : ''}`)));
  }
  return h('div', { className: 'wide' }, h('h2', {}, 'Sleep stages'),
    h('p', { className: 'muted' }, facts.filter(Boolean).join(', ')), bar, list);
}

function todayPage() {
  const { activities, steps } = data.yesterday;
  return h('section', { className: 'grid' },
    readiness(),
    ...SIGNALS.map(tile),
    sleepStages(),
    h('div', { className: 'half' }, h('h2', {}, 'Yesterday'),
      h('p', { className: 'muted' }, steps == null ? 'No step count' : `${whole(steps)} steps`)),
    h('div', { className: 'half' }, activities.length
      ? h('ul', { className: 'activities' }, ...activities.map(activity))
      : h('p', { className: 'muted' }, 'No activities recorded yesterday.')));
}

function trend(t, from, step) {
  const series = t.metrics
    .map((m) => ({ points: (data.series[m] ?? []).filter(([d]) => d >= from)
      .map(([d, v, source]) => [d, v, t.anyDevice ? 'any' : source]), label: HRV_LABEL[m], faint: m === 'hrv_sdnn' }))
    .filter((s) => s.points.length);
  const el = h('article', { className: t.wide ? 'wide' : 'half' }, h('h2', {}, t.name));
  el.style.setProperty('--tone', `var(--${t.tone})`);
  if (!series.length) {
    el.append(h('p', { className: 'muted empty' }, 'No readings in this period.'));
    return el;
  }
  // The headline never mixes devices for HRV: it uses the newest series only
  const points = series.at(-1).points;
  const rest = t.latest
    ? [points.at(-1)[1], `${t.unit}, ${day(points.at(-1)[0])}`]
    : [points.reduce((sum, p) => sum + p[1], 0) / points.length, `${t.unit}, average${series.length > 1 ? ' from Garmin' : ''}`];
  const number = h('span', { className: 'huge' });
  const caption = h('span', { className: 'small muted' });
  const show = (p) => {
    number.textContent = t.format(p ? p.value : rest[0]);
    const when = p && (p.day === p.end && step === 'day' ? day(p.day)
      : step === 'month' ? `average, ${dateText(p.day, { month: 'long', year: 'numeric' })}`
      : `average, week of ${dateText(p.day, { day: 'numeric', month: 'short', year: 'numeric' })}`);
    caption.textContent = p ? `${t.unit}, ${when}` : rest[1];
  };
  show(null);
  const box = h('div', { className: 'chart' });
  el.append(h('p', { className: 'readout', 'aria-live': 'polite' }, number, caption), box);
  if (t.note && series.length > 1) el.append(h('p', { className: 'small muted' }, t.note));
  el.draw = () => drawChart(box, {
    kind: t.kind, series: series.length > 1 ? series : series.map((s) => ({ ...s, label: undefined, faint: false })),
    from, to: data.today, step, color: 'var(--tone)', format: t.format, sparse: t.latest,
    switchDay: data.switch_day, onHover: show,
    title: `${t.name}: ${t.format(rest[0])} ${rest[1]}. Use the left and right arrow keys to read values.`,
  });
  return el;
}

function trendsPage() {
  const from = rangeStart(Object.values(data.series).map((s) => s[0][0]).sort()[0]);
  const span = daysBetween(from, data.today);
  const step = span <= 100 ? 'day' : span <= 800 ? 'week' : 'month';
  return TRENDS.map((t) => trend(t, from, step));
}

const daysBetween = (a, b) => (Date.parse(b) - Date.parse(a)) / 86400000;
const rangeStart = (first) => {
  const days = RANGES[range][1];
  return days ? addDays(data.today, -days) : first;
};

// A chart whose bars are totals per week or month
function totalsCard({ name, tone, items, from, step, unit, format, wide, average }) {
  const bars = totals(items, from, data.today, step);
  const el = h('article', { className: wide ? 'wide' : 'half' }, h('h2', {}, name));
  el.style.setProperty('--tone', tone);
  const number = h('span', { className: 'huge' });
  const caption = h('span', { className: 'small muted' });
  const show = (p) => {
    number.textContent = format(p ? p.value : average);
    caption.textContent = !p ? `${unit} a week, average`
      : step === 'month' ? `${unit}, ${dateText(p.day, { month: 'long', year: 'numeric' })}`
      : `${unit}, week of ${dateText(p.day, { day: 'numeric', month: 'short', year: 'numeric' })}`;
  };
  show(null);
  const box = h('div', { className: 'chart' });
  el.append(h('p', { className: 'readout', 'aria-live': 'polite' }, number, caption), box);
  el.draw = () => drawChart(box, {
    kind: 'bar', stacks: bars, from: bars[0].day, to: bars.at(-1).day, step, format, onHover: show,
    title: `${name}: ${format(average)} ${unit} a week on average. Use the left and right arrow keys to read values.`,
  });
  return el;
}

function sportTable(sessions) {
  const by = Map.groupBy(sessions, (s) => s.sport);
  const rows = [...by].map(([name, list]) => [name, list.length, list.reduce((sum, s) => sum + s.seconds, 0) / 3600])
    .sort((a, b) => b[2] - a[2]);
  return h('article', { className: 'half' }, h('h2', {}, 'By sport'),
    h('table', {}, h('thead', {}, h('tr', {}, ...['Sport', 'Sessions', 'Hours'].map((t) => h('th', { scope: 'col' }, t)))),
      h('tbody', {}, ...rows.map(([name, count, time]) => {
        const swatch = h('span', { className: 'swatch' });
        swatch.style.background = SPORTS[name];
        return h('tr', {}, h('td', {}, swatch, name), h('td', {}, whole(count)), h('td', {}, hours(time)));
      }))));
}

function zones(sessions) {
  const el = h('article', { className: 'half' }, h('h2', {}, 'Heart rate zones'));
  const withZones = sessions.filter((s) => s.zones);
  if (!withZones.length) {
    el.append(h('p', { className: 'muted empty' }, 'No Garmin sessions in this period.'));
    return el;
  }
  const sums = [0, 1, 2, 3, 4].map((i) => withZones.reduce((sum, s) => sum + (s.zones[i] ?? 0), 0));
  const total = sums.reduce((a, b) => a + b, 0);
  const names = ['Warm up', 'Easy', 'Aerobic', 'Threshold', 'Maximum'];
  el.append(h('ul', { className: 'zones' }, ...sums.map((sec, i) => {
    const bar = h('span', { className: 'zone-bar' });
    bar.style.cssText = `width:${sec / Math.max(...sums) * 100}%;opacity:${0.35 + i * 0.1625}`;
    return h('li', {}, h('span', {}, h('strong', {}, `Zone ${i + 1}`), ` ${names[i]}`),
      h('span', { className: 'zone-track' }, bar), h('span', {}, hours(sec / 3600)), h('span', { className: 'muted' }, `${Math.round(sec / total * 100)}%`));
  })), h('p', { className: 'small muted' }, `Garmin sessions only: ${withZones.length} of ${sessions.length} in this period.`));
  return el;
}

const pace = (v) => {
  const sec = Math.round(v * 60);
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
};

function paceCard(name, runs, from) {
  const metres = runs.reduce((sum, r) => sum + r.metres, 0);
  const average = runs.reduce((sum, r) => sum + r.seconds, 0) / 60 / (metres / 1000);
  const el = h('article', { className: 'half' }, h('h2', {}, `${name} pace`));
  el.style.setProperty('--tone', SPORTS[name]);
  const number = h('span', { className: 'huge' });
  const caption = h('span', { className: 'small muted' });
  const show = (p) => {
    number.textContent = pace(p ? p.value : average);
    caption.textContent = p ? `min/km, ${dateText(p.day, { day: 'numeric', month: 'short', year: 'numeric' })}` : 'min/km, average. Higher is faster.';
  };
  show(null);
  const box = h('div', { className: 'chart' });
  el.append(h('p', { className: 'readout', 'aria-live': 'polite' }, number, caption), box);
  el.draw = () => drawChart(box, {
    kind: 'line', series: [{ points: runs.map((r) => [r.day, r.seconds / 60 / (r.metres / 1000), 'any']) }],
    from, to: data.today, step: 'day', color: 'var(--tone)', format: pace, sparse: true, invert: true, gapDays: 60, onHover: show,
    title: `${name} pace: ${pace(average)} minutes per kilometre on average. Use the left and right arrow keys to read values.`,
  });
  return el;
}

function trainingPage() {
  const from = rangeStart(data.training[0]?.day);
  const sessions = data.training.filter((s) => s.day >= from);
  if (!sessions.length) return [h('article', { className: 'wide' }, h('p', { className: 'muted empty' }, 'No sessions in this period.'))];
  const step = daysBetween(from, data.today) <= 800 ? 'week' : 'month';
  const weeks = (daysBetween(from, data.today) + 1) / 7;
  const order = Object.keys(SPORTS);
  const cards = [
    totalsCard({
      name: 'Training time', tone: 'var(--ink)', wide: true, from, step, unit: 'hours', format: hours,
      average: sessions.reduce((sum, s) => sum + s.seconds, 0) / 3600 / weeks,
      items: sessions.toSorted((a, b) => order.indexOf(a.sport) - order.indexOf(b.sport))
        .map((s) => ({ day: s.day, value: s.seconds / 3600, color: SPORTS[s.sport] })),
    }),
    sportTable(sessions), zones(sessions),
  ];
  for (const name of DISTANCE_SPORTS) {
    const runs = sessions.filter((s) => s.sport === name && s.metres > 500 && s.seconds > 0);
    if (!runs.length) continue;
    cards.push(
      totalsCard({
        name: `${name} distance`, tone: SPORTS[name], from, step, unit: 'km', format: (v) => (+v.toFixed(1)).toString(),
        average: runs.reduce((sum, r) => sum + r.metres, 0) / 1000 / weeks,
        items: runs.map((r) => ({ day: r.day, value: r.metres / 1000, color: SPORTS[name] })),
      }),
    );
    const paced = runs.filter((r) => r.seconds / 60 / (r.metres / 1000) <= SLOWEST_PACE);
    if (paced.length) cards.push(paceCard(name, paced, from));
  }
  return cards;
}

const PAGES = { trends: ['Trends', trendsPage], training: ['Training', trainingPage] };
const currentPage = () => (location.hash.slice(1) in PAGES ? location.hash.slice(1) : 'today');

function rangeControl() {
  const ranges = h('div', { className: 'ranges', role: 'group', 'aria-label': 'Period' },
    ...Object.entries(RANGES).map(([key, [label]]) =>
      h('button', { type: 'button', 'aria-pressed': String(key === range), onclick: () => setRange(key) }, label)));
  ranges.style.setProperty('--at', Object.keys(RANGES).indexOf(range));
  return ranges;
}

function setRange(key) {
  range = key;
  // Keep the control in place so its marker slides instead of being rebuilt
  const control = main.querySelector('.ranges');
  control.style.setProperty('--at', Object.keys(RANGES).indexOf(key));
  [...control.children].forEach((b, i) => b.setAttribute('aria-pressed', String(Object.keys(RANGES)[i] === key)));
  main.querySelectorAll('article').forEach((old) => old.remove());
  main.querySelector('.grid').append(...PAGES[currentPage()][1]());
  drawAll();
}

function drawAll() {
  main.querySelectorAll('article').forEach((el) => el.draw?.());
}

function render() {
  const page = currentPage();
  document.querySelectorAll('nav a').forEach((a) =>
    a.hash === `#${page}` ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  document.querySelector('#synced').textContent = data.last_sync
    ? `Synced ${new Date(data.last_sync).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}`
    : 'Never synced';
  if (!Object.keys(data.series).length) return main.replaceChildren(setup());
  if (page === 'today') return main.replaceChildren(todayPage());
  const [title, cards] = PAGES[page];
  main.replaceChildren(h('section', { className: 'grid' },
    h('div', { className: 'wide trend-head' }, h('h1', {}, title), rangeControl()), ...cards()));
  drawAll();
}

function say(...lines) {
  notice.replaceChildren(...lines.map((l) => h('p', {}, l)));
}

async function load() {
  try {
    const res = await fetch('/api/data');
    if (!res.ok) throw new Error();
    data = await res.json();
    render();
  } catch {
    say('Could not load your data. Is the server still running?');
  }
}

syncButton.addEventListener('click', async () => {
  syncButton.disabled = true;
  syncButton.textContent = 'Syncing';
  say();
  try {
    const { problems } = await (await fetch('/api/sync', { method: 'POST' })).json();
    if (problems.length) say('The sync did not finish.', ...problems);
  } catch {
    say('The sync did not finish. Is the server still running?');
  }
  syncButton.disabled = false;
  syncButton.textContent = 'Sync now';
  await load();
});
addEventListener('hashchange', () => { if (data) { render(); scrollTo(0, 0); } });
let width = innerWidth;
addEventListener('resize', () => { if (innerWidth !== width) { width = innerWidth; drawAll(); } });
load();
