'use strict';
const SA = {
  base: '', only: null, data: null, bodies: {}, waiting: {}, extra: null,
  main(d) { SA.data = d; start(); },
  chat([n, rows]) { SA.bodies[n] = rows; (SA.waiting[n] || []).forEach(f => f(rows)); delete SA.waiting[n]; },
  more(d) { SA.extra = d; },
};
const $ = id => document.getElementById(id);
const query = new URLSearchParams(location.search);
const num = n => typeof n === 'number' ? n.toLocaleString() : n;

/* Build elements without ever treating message text as HTML. */
function el(tag, props, ...kids) {
  const [name, ...cls] = tag.split('.');
  const e = document.createElement(name || 'div');
  if (cls.length) e.className = cls.join(' ');
  for (const [k, v] of Object.entries(props || {})) {
    if (k.startsWith('on')) e[k] = v;
    else if (v === true) e.setAttribute(k, '');
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  e.append(...kids.flat().filter(k => k != null && k !== false));
  return e;
}
const url = path => SA.base + path.split('/').map(encodeURIComponent).join('/');
function load(src) {
  return new Promise((ok, bad) => {
    const s = el('script', { src: SA.base + '_data/view/' + src, onload: ok, onerror: bad });
    document.head.append(s);
  });
}
function chatRows(n) {
  if (SA.bodies[n]) return Promise.resolve(SA.bodies[n]);
  return new Promise(ok => {
    if (SA.waiting[n]) return SA.waiting[n].push(ok);
    SA.waiting[n] = [ok];
    load(`chat${n}.js`);
  });
}
function length(sec) {
  if (!sec) return '';
  const s = Math.round(sec), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0');
}
const size = b => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b > 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.ceil(b / 1e3) + ' KB';
function dayName(d) {
  const [y, m, x] = d.split('-').map(Number);
  return y ? new Date(y, m - 1, x).toLocaleDateString(undefined, { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' }) : 'Unknown date';
}
function monthName(d) {
  const [y, m] = d.split('-').map(Number);
  return y ? new Date(y, m - 1, 1).toLocaleDateString(undefined, { year: 'numeric', month: 'long' }) : 'Unknown date';
}

/* ---- tabs ---- */
const TABS = { overview: ['Overview', overview], chats: ['Chats', chats], media: ['Media', media],
  stats: ['Stats', statsPage], map: ['Map', mapPage] };
let stopPage = null;
function start() {
  if (query.get('print')) return printPage();
  const tabs = Object.keys(TABS).filter(t => !SA.only || t === SA.only)
    .filter(t => t !== 'map' || SA.data.places.memories.length || SA.data.places.trail.length);
  if (tabs.length > 1) $('tabs').append(...tabs.map(t => el('button', { id: 'tab-' + t, onclick: () => go(t) }, TABS[t][0])));
  else document.querySelector('header').hidden = true;
  window.onhashchange = route;
  route();
}
function go(tab, ...rest) { location.hash = [tab, ...rest].join('/'); }
function route() {
  const [tab, ...rest] = location.hash.slice(1).split('/');
  const name = TABS[tab] && (!SA.only || tab === SA.only) ? tab : SA.only || 'overview';
  for (const b of $('tabs').children) b.toggleAttribute('aria-current', b.id === 'tab-' + name);
  if (stopPage) stopPage();
  stopPage = null;
  $('page').replaceChildren();
  $('page').scrollTop = 0;
  TABS[name][1]($('page'), rest);
}

/* ---- overview ---- */
function overview(page) {
  const d = SA.data, w = el('.wrap');
  page.append(w);
  w.append(el('h1', {}, d.name ? `${d.name}'s Snapchat archive` : 'Snapchat archive'),
    el('.dim', {}, `Updated ${d.made}. Times are ${d.timezone === 'local' ? 'in your own timezone' : 'in ' + d.timezone}.`),
    el('.tiles', {}, d.stats.tiles.map(([n, v]) => el('.card.tile', {}, el('b', {}, num(v)), el('span.dim', {}, n)))));
  if (d.chats.length) {
    w.append(el('.section', {}, el('h2', {}, 'Latest chats'), el('button', { onclick: () => go('chats') }, 'All chats')),
      el('.card', { style: 'padding:0;overflow:hidden' }, d.chats.slice(0, 6).map((c, n) => chatRow(c, n))));
  }
  const newest = d.media.map((m, n) => n).filter(n => d.media[n].type !== 'audio').slice(-12).reverse();
  if (newest.length) {
    w.append(el('.section', {}, el('h2', {}, 'Newest photos and videos'), el('button', { onclick: () => go('media') }, 'See all')),
      el('.grid', {}, newest.map(n => cell(n, newest))));
  }
  if (d.problems.length) {
    w.append(el('details.card', { style: 'margin-top:24px' },
      el('summary', {}, `${d.problems.length} file${d.problems.length > 1 ? 's' : ''} had a problem`),
      el('ul', {}, d.problems.map(p => el('li', {}, `${p.file}: ${p.problem}`)))));
  }
}

/* ---- chats ---- */
function chatRow(c, n, current) {
  return el('button.row', { onclick: () => go('chats', n), 'aria-current': current },
    el('b', {}, c.title), el('span.dim.small', {}, `${num(c.n)} message${c.n === 1 ? '' : 's'}` +
      (c.files ? `, ${num(c.files)} with media` : '') + (c.last ? ' · ' + c.last.slice(0, 10) : '')));
}
function chats(page, [which, at]) {
  const d = SA.data, single = SA.only && d.chats.length === 1;
  if (single) which = '0';
  const box = el('.chats' + (which ? '.open' : '')), talk = el('.talk');
  if (single) box.style.gridTemplateColumns = '1fr';
  page.append(box);
  if (!single) {
    const find = el('input', { type: 'search', placeholder: 'Search names and messages', 'aria-label': 'Search names and messages' });
    const rows = el('.rows');
    const showAll = () => {
      rows.replaceChildren(...d.chats.map((c, n) => chatRow(c, n, String(n) === which)));
      if (d.unplaced.length) rows.append(el('button.row', { onclick: () => go('chats', 'unplaced'), 'aria-current': which === 'unplaced' },
        el('b', {}, 'Not matched to a chat'), el('span.dim.small', {}, `${num(d.unplaced.length)} file${d.unplaced.length === 1 ? '' : 's'}`)));
      rows.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' });
    };
    let run = 0, timer;
    find.oninput = () => {
      clearTimeout(timer);
      timer = setTimeout(() => search(find.value.trim().toLowerCase(), rows, showAll, () => ++run, () => run), 250);
    };
    box.append(el('.list', {}, el('.find', {}, find), rows));
    showAll();
  }
  box.append(talk);
  if (which === 'unplaced') return unplaced(talk);
  if (which == null || !d.chats[which]) return talk.append(el('.empty', {}, d.chats.length ? 'Pick a chat on the left.' : 'This archive has no chats.'));
  chatRows(which).then(rows => conversation(talk, +which, rows, at == null ? null : +at));
}
async function search(term, rows, showAll, begin, current) {
  const mine = begin();
  if (!term) return showAll();
  rows.replaceChildren();
  const status = el('.empty.small', {}, 'Searching…');
  SA.data.chats.forEach((c, n) => { if (c.title.toLowerCase().includes(term) || c.user.toLowerCase().includes(term)) rows.append(chatRow(c, n)); });
  rows.append(status);
  let hits = 0;
  for (let n = 0; n < SA.data.chats.length && hits < 300; n++) {
    const list = await chatRows(n);
    if (current() !== mine) return;
    for (let i = list.length - 1; i >= 0 && hits < 300; i--) {
      const text = list[i].x, at = text ? text.toLowerCase().indexOf(term) : -1;
      if (at < 0) continue;
      hits++;
      const from = Math.max(0, at - 25);
      status.before(el('button.row', { onclick: () => go('chats', n, i) }, el('b', {}, SA.data.chats[n].title),
        el('span.small', {}, (from ? '…' : '') + text.slice(from, at), el('mark', {}, text.slice(at, at + term.length)), text.slice(at + term.length, at + 80)),
        el('span.dim.small', {}, list[i].t.slice(0, 16))));
    }
  }
  status.textContent = hits >= 300 ? 'Showing the first 300 messages found.' : rows.children.length > 1 ? '' : 'Nothing found.';
}
function mediaBlock(n, print) {
  const m = SA.data.media[n], src = url(m.file), box = el('.media');
  if (print && m.type !== 'audio') box.append(el('img', { src: url(m.thumb || m.file), alt: '' }));
  else if (print) box.append(el('span.snap', {}, 'Voice message'));
  else if (m.type === 'video') box.append(el('video', { src, controls: true, playsinline: true, preload: m.thumb ? 'none' : 'metadata', poster: m.thumb && url(m.thumb),
    style: m.w ? `aspect-ratio:${m.w}/${m.h};width:${Math.min(300, 420 * m.w / m.h)}px` : null }));
  else if (m.type === 'audio') box.append(el('audio', { src, controls: true, preload: 'metadata' }));
  else box.append(el('button.open', { onclick: () => view(n, [n]), 'aria-label': 'Open photo' }, el('img', { src: url(m.thumb || m.file), alt: 'Photo', loading: 'lazy' })));
  return box;
}
const GUESS = { time: 'Matched by time', day: 'Matched by day' };
const KIND = { NOTE: 'Voice message', STICKER: 'Sticker', SHARE: 'Shared a link or story', LOCATION: 'Shared a location',
  MEDIA: 'Photo or video, not in the export', 'SNAP IMAGE': 'Photo snap', 'SNAP VIDEO': 'Video snap' };
function message(m, before, print) {
  if (m.k === 'STATUS') return el('.msg.status', {}, m.x);
  const near = before && before.k !== 'STATUS' && before.w === m.w && before.t.slice(0, 10) === m.t.slice(0, 10) &&
    (new Date(m.t.replace(' ', 'T')) - new Date(before.t.replace(' ', 'T'))) < 5 * 60e3;
  const e = el('.msg' + (m.me ? '.me' : '') + (near ? '' : '.first'), { title: m.t });
  if (!near) e.append(el('.who', {}, m.me ? 'Me' : m.w || 'Unknown', el('time', {}, m.t.slice(11, 16))));
  for (const n of m.m || []) {
    const b = mediaBlock(n, print), f = SA.data.media[n];
    const notes = [length(f.dur), GUESS[m.g], f.note].filter(Boolean);
    if (notes.length) b.append(el('.under', {}, notes.join(' · ')));
    e.append(b);
  }
  if (m.x) e.append(el('.text', {}, m.x));
  else if (!m.m) e.append(el('span.snap', {}, KIND[m.k] || m.k.toLowerCase() || 'Message'));
  return e;
}
function conversation(talk, n, rows, at) {
  const STEP = 80, c = SA.data.chats[n], log = el('.log', { tabindex: 0 });
  const jump = el('input', { type: 'date', 'aria-label': 'Go to a date', title: 'Go to a date',
    min: rows.find(r => r.t)?.t.slice(0, 10), max: c.last.slice(0, 10) });
  talk.append(el('.head', {}, !SA.only && el('button.back', { onclick: () => go('chats'), 'aria-label': 'Back to all chats' }, '‹'),
    el('div', {}, el('h2', {}, c.title), el('.dim.small', {}, `${c.group || c.title === c.user ? '' : c.user + ' · '}${num(c.n)} message${c.n === 1 ? '' : 's'}`)), jump), log);
  let from = 0, to = 0;
  const node = i => {
    const out = [];
    if (!i || rows[i - 1].t.slice(0, 10) !== rows[i].t.slice(0, 10)) out.push(el('.day', {}, dayName(rows[i].t.slice(0, 10))));
    const m = message(rows[i], rows[i - 1]);
    m.dataset.i = i;
    out.push(m);
    return out;
  };
  const range = (a, b) => { const out = []; for (let i = a; i < b; i++) out.push(...node(i)); return out; };
  const older = () => { const a = Math.max(0, from - STEP), height = log.scrollHeight; log.prepend(...range(a, from)); from = a; log.scrollTop += log.scrollHeight - height; };
  const newer = () => { const b = Math.min(rows.length, to + STEP); log.append(...range(to, b)); to = b; };
  const show = (i, mark) => {
    from = Math.max(0, i - 40); to = Math.min(rows.length, i + 40);
    log.replaceChildren(...range(from, to));
    const target = log.querySelector(`[data-i="${i}"]`);
    if (mark) target.classList.add('hit');
    target.scrollIntoView({ block: mark ? 'center' : 'start' });
  };
  log.onscroll = () => {
    if (log.scrollTop < 600 && from > 0) older();
    if (log.scrollHeight - log.scrollTop - log.clientHeight < 600 && to < rows.length) newer();
  };
  jump.onchange = () => { const i = rows.findIndex(r => r.t.slice(0, 10) >= jump.value); if (jump.value && i >= 0) show(i); };
  if (!rows.length) log.append(el('.empty', {}, 'No messages.'));
  else if (at != null && rows[at]) show(at, true);
  else { from = Math.max(0, rows.length - STEP); to = rows.length; log.append(...range(from, to)); log.scrollTop = log.scrollHeight; }
}
function unplaced(talk) {
  const list = SA.data.unplaced, log = el('.log');
  talk.append(el('.head', {}, el('button.back', { onclick: () => go('chats'), 'aria-label': 'Back to all chats' }, '‹'),
    el('div', {}, el('h2', {}, 'Not matched to a chat'), el('.dim.small', {}, 'The export does not say which message these belong to.'))), log);
  gallery(log, list);
}

/* ---- photos and videos ---- */
function cell(n, list) {
  const m = SA.data.media[n], label = [{ image: 'Photo', video: 'Video', audio: 'Voice message' }[m.type], m.date, m.from].filter(Boolean).join(', ');
  const pic = m.thumb || (m.type === 'image' ? m.file : null);
  return el('button.cell', { onclick: () => view(n, list), 'aria-label': label, title: label },
    pic ? el('img', { src: url(pic), alt: '', loading: 'lazy' }) : el('span.name', {}, m.type === 'audio' ? 'Voice message' : 'No preview'),
    m.dur && el('span.badge', {}, length(m.dur)));
}
function gallery(box, list) {
  const grid = el('.grid'), end = el('div', { style: 'height:1px' });
  box.append(grid, end);
  let at = 0, month = null;
  const add = () => {
    for (const stop = Math.min(list.length, at + 120); at < stop; at++) {
      const m = (SA.data.media[list[at]].date || '').slice(0, 7);
      if (m !== month) grid.append(el('.month', {}, monthName(month = m)));
      grid.append(cell(list[at], list));
    }
    if (at >= list.length) watch.disconnect();
  };
  const watch = new IntersectionObserver(e => e.some(x => x.isIntersecting) && add(), { rootMargin: '900px' });
  add();
  watch.observe(end);
  return () => watch.disconnect();
}
function media(page) {
  const all = SA.data.media, w = el('.wrap'), box = el('div'), count = el('span.dim.small');
  const uniq = f => [...new Set(all.map(f).filter(Boolean))].sort();
  const pick = (label, options) => el('select', { 'aria-label': label, onchange: () => show() }, el('option', { value: '' }, label), options.map(([v, t]) => el('option', { value: v }, t)));
  const type = pick('All types', [['image', 'Photos'], ['video', 'Videos'], ['full', 'Rebuilt long videos'], ['audio', 'Voice messages']]);
  const source = pick('Everywhere', [['memory', 'Memories'], ['chat', 'Chats']]);
  const year = pick('All years', uniq(m => (m.date || '').slice(0, 4)).reverse().map(y => [y, y]));
  const who = pick('Everyone', uniq(m => m.from).map(p => [p, p]));
  const order = el('select', { 'aria-label': 'Order', onchange: () => show() }, el('option', { value: 'new' }, 'Newest first'), el('option', { value: 'old' }, 'Oldest first'));
  let stop = null;
  const show = () => {
    const list = [];
    all.forEach((m, n) => {
      if ((!type.value || (type.value === 'full' ? m.parts : m.type === type.value)) && (!source.value || m.source === source.value) &&
        (!year.value || (m.date || '').startsWith(year.value)) && (!who.value || m.from === who.value)) list.push(n);
    });
    if (order.value === 'new') list.reverse();
    count.textContent = `${num(list.length)} of ${num(all.length)}`;
    if (stop) stop();
    box.replaceChildren();
    if (list.length) stop = gallery(box, list);
    else box.append(el('.empty', {}, 'Nothing matches these filters.'));
  };
  w.append(el('.bar', {}, type, source, year, who, order, count), box);
  page.append(w);
  show();
  stopPage = () => stop && stop();
}
function view(n, list) {
  const box = $('viewer'), m = SA.data.media[n], at = list.indexOf(n);
  const step = by => { const next = list[at + by]; if (next != null) view(next, list); };
  const src = url(m.file);
  const stage = m.type === 'video' ? el('video', { src, controls: true, autoplay: true, playsinline: true, poster: m.thumb && url(m.thumb) })
    : m.type === 'audio' ? el('audio', { src, controls: true, autoplay: true }) : el('img', { src, alt: 'Photo' });
  const facts = [m.from && 'From ' + m.from, m.source === 'memory' ? 'Memory' : 'Chat', m.w && `${m.w}×${m.h}`, length(m.dur), m.parts && `Rebuilt from ${m.parts} parts`,
    m.codec, m.size && size(m.size), m.file, m.note].filter(Boolean).join(' · ');
  box.replaceChildren(
    el('.top', {}, el('b', {}, [m.date, m.time].filter(Boolean).join(' ') || 'Unknown date'), el('div', {},
      m.chat && el('button', { onclick: () => { box.close(); go('chats', ...m.chat); } }, 'Show in chat'), ' ',
      el('button', { onclick: () => box.close(), autofocus: true }, 'Close'))),
    el('.stage', {}, stage),
    el('.foot', {}, el('button', { onclick: () => step(-1), disabled: at <= 0 }, '‹ Previous'), el('button', { onclick: () => step(1), disabled: at >= list.length - 1 }, 'Next ›'), el('span', {}, facts)));
  box.onclose = () => box.replaceChildren();
  box.onkeydown = e => { if (e.target.tagName === 'VIDEO') return; if (e.key === 'ArrowLeft') step(-1); if (e.key === 'ArrowRight') step(1); };
  if (!box.open) box.showModal();
}

/* ---- charts ---- */
const NS = 'http://www.w3.org/2000/svg';
function svg(tag, props, text) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(props)) e.setAttribute(k, v);
  if (text != null) e.textContent = text;
  return e;
}
function ticks(max) {
  if (max <= 4) return Array.from({ length: Math.max(max, 1) + 1 }, (_, i) => i);
  const raw = max / 4, p = 10 ** Math.floor(Math.log10(raw)), step = Math.max(1, [1, 2, 5, 10].find(s => s * p >= raw) * p);
  return Array.from({ length: Math.ceil(max / step) + 1 }, (_, i) => i * step);
}
function tip(e, text) {
  const t = $('tip');
  t.style.display = text ? 'block' : 'none';
  if (!text) return;
  t.textContent = text;
  t.style.left = Math.min(e.clientX + 14, innerWidth - t.offsetWidth - 8) + 'px';
  t.style.top = Math.max(8, e.clientY - t.offsetHeight - 10) + 'px';
}
const colour = i => `var(--s${i + 1})`;
/* A column or bar with its far end rounded. */
function barPath(x, y, w, h, side) {
  const r = Math.min(4, w / 2, side ? w : h);
  return side ? `M${x},${y}h${w - r}q${r},0 ${r},${r}v${h - 2 * r}q0,${r} ${-r},${r}h${r - w}z`
    : `M${x},${y + h}v${r - h}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}v${h - r}z`;
}
function chart(t) {
  const W = 560, labels = t.labels, tipText = i => labels[i] + t.series.map(s => `\n${s.name}: ${num(s.values[i])}`).join('');
  const max = Math.max(1, ...t.series.flatMap(s => s.values));
  if (t.chart === 'bars') {
    const row = 28, left = 170, H = labels.length * row, g = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t.title });
    labels.forEach((l, i) => {
      const v = t.series[0].values[i], w = Math.max(2, v / max * (W - left - 60));
      g.append(svg('text', { x: left - 8, y: i * row + 18, 'text-anchor': 'end' }, l.length > 24 ? l.slice(0, 23) + '…' : l),
        svg('path', { d: barPath(left, i * row + 5, w, 18, true), fill: colour(0) }),
        svg('text', { x: left + w + 6, y: i * row + 18, class: 'val' }, num(v)));
      const hit = svg('rect', { x: 0, y: i * row, width: W, height: row, fill: 'transparent' });
      hit.onmousemove = e => tip(e, tipText(i)); hit.onmouseleave = () => tip();
      g.append(hit);
    });
    return g;
  }
  const H = 220, L = 46, R = 12, T = 10, B = 26, w = W - L - R, h = H - T - B;
  const g = svg('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t.title });
  const marks = ticks(max), top = marks[marks.length - 1], y = v => T + h - v / top * h;
  for (const v of marks) g.append(svg('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'axis' }), svg('text', { x: L - 7, y: y(v) + 4, 'text-anchor': 'end' }, top >= 10000 ? v / 1000 + 'K' : num(v)));
  const band = w / labels.length, line = t.chart === 'line' && labels.length > 1;
  const x = i => line ? L + i * w / (labels.length - 1) : L + (i + .5) * band;
  let last = -99;
  labels.forEach((l, i) => {
    const year = /^\d{4}-\d{2}$/.test(l), text = year && labels.length > 14 ? (l.endsWith('-01') || (!i && +l.slice(5) < 8) ? l.slice(0, 4) : null) : l;
    if (text && x(i) - last > (text.length * 7 + 10)) { g.append(svg('text', { x: x(i), y: H - 7, 'text-anchor': 'middle' }, text)); last = x(i); }
  });
  if (line) {
    const lineAt = svg('line', { y1: T, y2: T + h, stroke: 'var(--dim)', visibility: 'hidden' });
    g.append(lineAt);
    const dots = t.series.map((s, k) => {
      const d = s.values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join('');
      if (t.series.length === 1) g.append(svg('path', { d: d + `L${x(labels.length - 1)},${y(0)}L${L},${y(0)}z`, fill: colour(k), opacity: .1 }));
      g.append(svg('path', { d, fill: 'none', stroke: colour(k), 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }));
      return svg('circle', { r: 4, fill: colour(k), stroke: 'var(--card)', 'stroke-width': 2, visibility: 'hidden' });
    });
    g.append(...dots);
    const hit = svg('rect', { x: L - 6, y: 0, width: w + 12, height: H, fill: 'transparent' });
    hit.onmousemove = e => {
      const box = g.getBoundingClientRect(), i = Math.max(0, Math.min(labels.length - 1, Math.round(((e.clientX - box.left) / box.width * W - L) / w * (labels.length - 1))));
      lineAt.setAttribute('x1', x(i)); lineAt.setAttribute('x2', x(i)); lineAt.setAttribute('visibility', 'visible');
      dots.forEach((c, k) => { c.setAttribute('cx', x(i)); c.setAttribute('cy', y(t.series[k].values[i])); c.setAttribute('visibility', 'visible'); });
      tip(e, tipText(i));
    };
    hit.onmouseleave = () => { tip(); [lineAt, ...dots].forEach(c => c.setAttribute('visibility', 'hidden')); };
    g.append(hit);
  } else {
    const group = Math.min(24 * t.series.length, band - 2), bw = group / t.series.length;
    labels.forEach((l, i) => {
      t.series.forEach((s, k) => { const v = s.values[i]; if (v) g.append(svg('path', { d: barPath(x(i) - group / 2 + k * bw, y(v), bw - (t.series.length > 1 ? 2 : 0), y(0) - y(v)), fill: colour(k) })); });
      const hit = svg('rect', { x: x(i) - band / 2, y: 0, width: band, height: H, fill: 'transparent' });
      hit.onmousemove = e => tip(e, tipText(i)); hit.onmouseleave = () => tip();
      g.append(hit);
    });
  }
  return g;
}
function table(head, rows, numeric) {
  const LIMIT = 500, body = el('tbody');
  let shown = 0;
  const box = el('.scroll', {}, el('table', {}, el('thead', {}, el('tr', {}, head.map((h, i) => el('th' + (numeric && i ? '.num' : ''), {}, h)))), body));
  const more = el('button.more', { onclick: () => add() }, 'Show more');
  const add = () => {
    body.append(...rows.slice(shown, shown + LIMIT).map(r => el('tr', {}, r.map((c, i) => el('td' + (numeric && i ? '.num' : ''), {}, String(num(c)))))));
    shown += LIMIT;
    if (shown < rows.length) box.append(more); else more.remove();
  };
  add();
  return box;
}
function save(name, rows) {
  const text = '\ufeff' + rows.map(r => r.map(c => { c = String(c); if (/^[=+@-]/.test(c) && isNaN(c)) c = "'" + c; return /[",\n]/.test(c) ? `"${c.replace(/"/g, '""')}"` : c; }).join(',')).join('\r\n');
  const a = el('a', { href: URL.createObjectURL(new Blob([text], { type: 'text/csv' })), download: name + '.csv' });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function chartCard(t, print) {
  const head = [t.first, ...t.series.map(s => s.name)], rows = t.labels.map((l, i) => [l, ...t.series.map(s => s.values[i])]);
  const card = el('.card.chart'), drawing = el('div', { style: 'margin-top:12px' }, chart(t));
  if (t.series.length > 1) drawing.append(el('.legend', {}, t.series.map((s, k) => el('span', {}, el('i', { style: `background:${colour(k)}` }), s.name))));
  let numbers = null;
  const swap = el('button', { onclick: () => {
    if (numbers) { numbers.replaceWith(drawing); numbers = null; swap.textContent = 'Numbers'; }
    else { numbers = table(head, rows, true); drawing.replaceWith(numbers); swap.textContent = 'Chart'; }
  } }, 'Numbers');
  card.append(el('.title', {}, el('h2', {}, t.title), !print && el('span', {}, swap, ' ', el('button', { onclick: () => save(t.id, [head, ...rows]) }, 'CSV'))), drawing);
  return card;
}
function statsPage(page) {
  const s = SA.data.stats, w = el('.wrap');
  page.append(w);
  w.append(el('.tiles', { style: 'margin-top:0' }, s.tiles.map(([n, v]) => el('.card.tile', {}, el('b', {}, num(v)), el('span.dim', {}, n)))),
    el('.charts', {}, s.tables.map(t => chartCard(t))));
  if (SA.only) return;
  const rest = el('.card', { style: 'margin-top:14px' }, el('h2', {}, 'Everything else in your export'));
  w.append(rest);
  (SA.extra ? Promise.resolve() : load('more.js')).then(() => {
    if (!SA.extra.length) return rest.remove();
    for (const t of SA.extra) {
      const d = el('details', { ontoggle: () => { if (d.open && d.children.length === 1) d.append(el('button', { onclick: () => save(t.title, [t.head, ...t.rows]) }, 'CSV'), table(t.head, t.rows)); } },
        el('summary', {}, t.title, el('span.dim', {}, ` (${num(t.rows.length)})`)));
      rest.append(d);
    }
  });
}

/* ---- map ---- */
async function mapPage(page) {
  const { memories, trail } = SA.data.places, holder = el('div', { id: 'map' }), bar = el('.bar'), box = el('.map', {}, bar, holder);
  let gone = false, map = null, timer = null;
  stopPage = () => { gone = true; clearInterval(timer); if (map) map.remove(); };
  page.append(box);
  if (!window.L) {
    document.head.append(el('link', { rel: 'stylesheet', href: SA.base + '_data/view/leaflet/leaflet.css' }));
    await load('leaflet/leaflet.js');
  }
  if (gone) return;
  map = L.map(holder, { preferCanvas: true, worldCopyJump: true });
  const points = [...memories, ...trail].map(p => [p[0], p[1]]);
  map.fitBounds(points, { padding: [30, 30], maxZoom: 14 });
  const css = getComputedStyle(document.documentElement), c1 = css.getPropertyValue('--s1').trim(), c2 = css.getPropertyValue('--s2').trim();
  const layers = { memories: L.layerGroup(), trail: L.layerGroup() };
  const pop = m => {
    const n = m[3], f = n == null ? null : SA.data.media[n];
    return el('.pop', {}, f && f.thumb && el('button.open', { style: 'padding:0;border:0', onclick: () => view(n, [n]) }, el('img', { src: url(f.thumb), alt: 'Open' })), el('div', {}, m[2] || 'Unknown date'));
  };
  const dots = memories.map(m => [m[2], L.circleMarker([m[0], m[1]], { radius: 7, color: '#fff', weight: 2, fillColor: c1, fillOpacity: 1 }).bindPopup(() => pop(m))]);
  const path = L.polyline([], { color: c2, weight: 2, opacity: .8 }), head = L.circleMarker([0, 0], { radius: 6, color: '#fff', weight: 2, fillColor: c2, fillOpacity: 1 });
  layers.trail.addLayer(path);
  layers.memories.addTo(map);
  layers.trail.addTo(map);
  const days = [...new Set([...memories, ...trail].map(p => (p[2] || '').slice(0, 10)).filter(Boolean))].sort();
  const label = el('span.small', { style: 'min-width:170px' });
  const slider = el('input', { type: 'range', min: 0, max: Math.max(0, days.length - 1), value: days.length - 1, 'aria-label': 'Show up to this day', oninput: () => draw() });
  const draw = () => {
    const day = days[slider.value], end = +slider.value === days.length - 1;
    label.textContent = end ? 'All days' : 'Up to ' + day;
    layers.memories.clearLayers();
    for (const [d, dot] of dots) if (end || (d && d <= day)) layers.memories.addLayer(dot);
    const seen = trail.filter(p => end || p[2].slice(0, 10) <= day);
    path.setLatLngs(seen.map(p => [p[0], p[1]]));
    if (seen.length) head.setLatLng(seen[seen.length - 1].slice(0, 2)).addTo(layers.trail); else head.remove();
  };
  const play = el('button', { onclick: () => {
    if (timer) { clearInterval(timer); timer = null; play.textContent = 'Play'; return; }
    if (+slider.value === days.length - 1) slider.value = 0;
    play.textContent = 'Pause';
    timer = setInterval(() => { slider.value = +slider.value + Math.max(1, Math.round(days.length / 200)); draw(); if (+slider.value >= days.length - 1) play.click(); }, 100);
  } }, 'Play');
  const toggle = (name, text, colour) => el('label.small', {}, el('input', { type: 'checkbox', checked: true, style: 'min-height:0', onchange: e => e.target.checked ? layers[name].addTo(map) : layers[name].remove() }),
    el('i', { style: `display:inline-block;width:11px;height:11px;border-radius:6px;margin:0 5px;background:${colour}` }), text);
  const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 19, attribution: '© OpenStreetMap contributors' });
  const online = el('button', { onclick: () => { tiles.addTo(map); online.remove(); } }, 'Show street map (uses the internet)');
  bar.append(memories.length ? toggle('memories', `Memories (${num(memories.length)})`, c1) : '', trail.length ? toggle('trail', `Where you were (${num(trail.length)})`, c2) : '', play, slider, label, online);
  map.invalidateSize();
  draw();
}

/* ---- PDF pages: index.html?print=stats | media&from=&to=[&plain=1] | chat&chat=&from=&to= ---- */
async function printPage() {
  document.documentElement.classList.add('print');
  const what = query.get('print'), w = el('.wrap'), from = +query.get('from') || 0, to = query.has('to') ? +query.get('to') : Infinity;
  $('page').append(w);
  if (what === 'stats') {
    w.append(el('h1', {}, 'Statistics'), el('.tiles', {}, SA.data.stats.tiles.map(([n, v]) => el('.card.tile', {}, el('b', {}, num(v)), el('span.dim', {}, n)))),
      el('.charts', {}, SA.data.stats.tables.map(t => chartCard(t, true))));
  } else if (what === 'media') {
    const list = SA.data.media.map((m, n) => [m, n]).slice(from, to), plain = query.has('plain');
    const shown = list.filter(([m]) => m.type !== 'audio' || !plain);
    w.append(el('h1', {}, `Photos and videos, ${query.get('title') || ''}`), el('.sheet', {}, shown.map(([m]) => el('figure', {},
      m.type === 'audio' ? el('.snap', {}, 'Voice message') : el('img', { src: url(m.thumb && m.type === 'video' ? m.thumb : m.file), alt: '' }),
      el('figcaption', {}, plain ? m.date : [m.date + ' ' + (m.time || ''), m.type === 'video' ? 'Video ' + length(m.dur) : null, m.from, m.w && `${m.w}×${m.h}`, size(m.size), m.file].filter(Boolean).join(' · '))))));
  } else if (what === 'chat') {
    const n = +query.get('chat'), rows = await chatRows(n), log = el('.log');
    w.append(el('h1', {}, SA.data.chats[n].title), log);
    rows.slice(from, to).forEach((m, k) => {
      const i = from + k, before = k ? rows[i - 1] : null;
      if (!before || before.t.slice(0, 10) !== m.t.slice(0, 10)) log.append(el('.day', {}, dayName(m.t.slice(0, 10))));
      log.append(message(m, before, true));
    });
  }
  document.title = query.get('title') || document.title;
}
