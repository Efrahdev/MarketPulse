// The masthead search (1 Dec 2026, Arhaan): one small box for every stock the app knows. Type one or two letters and
// the matches drop down (symbol first, then company); a click, or Enter, opens that stock's card. "/" jumps to it.
// Data: /api/symbols (sdash/scan.py), read once.
import { api, h, openStock, code, icon, ICON, state } from './core.js';

let LIST = null, loading = null;
function load() {
  if (LIST || loading) return loading;
  loading = api('/api/symbols').then((j) => { LIST = (j.symbols || []).map((x) => ({ ...x, k: x.sym.toUpperCase(), c: (x.co || '').toUpperCase() })); })
    .catch(() => { LIST = []; }).finally(() => { loading = null; });
  return loading;
}

/** Best matches for q: symbol starts with q, then a word of the company starts with q, then the symbol holds q. */
function find(q) {
  const Q = q.trim().toUpperCase().replace(/^NSE:/, '');
  if (!Q || !LIST) return [];
  const a = [], b = [], c = [];
  for (const x of LIST) {
    if (x.k.startsWith(Q)) a.push(x);
    else if (x.c.split(/[^A-Z0-9&]+/).some((w) => w.startsWith(Q))) b.push(x);
    else if (x.k.includes(Q)) c.push(x);
  }
  a.sort((p, r) => p.k.length - r.k.length || p.k.localeCompare(r.k));
  return [...a, ...b, ...c].slice(0, 8);
}

export function mountSearch(host) {
  if (!host) return;
  let hits = [], at = 0;
  const input = h('input', { type: 'search', class: 'ms-in', placeholder: 'Search', autocomplete: 'off', spellcheck: 'false',
    'aria-label': 'Search any stock', role: 'combobox', 'aria-expanded': 'false', 'aria-controls': 'msList', 'aria-autocomplete': 'list' });
  const list = h('div', { class: 'ms-list', id: 'msList', role: 'listbox', hidden: true });
  const box = h('label', { class: 'ms-box' }, icon(ICON.search, 13), input, h('kbd', { class: 'ms-k', 'aria-hidden': 'true', text: '/' }));
  host.replaceChildren(box, list);

  const close = () => { list.hidden = true; input.setAttribute('aria-expanded', 'false'); };
  const pick = (x) => { if (!x) return; input.value = ''; close(); input.blur(); openStock(x.sym); };
  const mark = (t) => {
    const Q = input.value.trim().toUpperCase(), i = Q ? t.toUpperCase().indexOf(Q) : -1;
    return i < 0 ? [t] : [t.slice(0, i), h('mark', { text: t.slice(i, i + Q.length) }), t.slice(i + Q.length)];
  };
  const paint = () => {
    hits = find(input.value);
    at = Math.min(at, Math.max(0, hits.length - 1));
    if (!input.value.trim()) { close(); return; }
    const inDay = state.day && state.day.stockBy ? state.day.stockBy : {};
    list.replaceChildren(...(hits.length ? hits.map((x, i) => h('div', {
      class: 'ms-o' + (i === at ? ' on' : ''), role: 'option', id: 'mso' + i, 'aria-selected': String(i === at),
      onpointerdown: (e) => { e.preventDefault(); pick(x); }, onpointermove: () => { if (at !== i) { at = i; paint(); } } },
    h('b', { class: 'ms-s' }, ...mark(x.sym)),
    h('span', { class: 'ms-c' }, ...mark(x.co || '')),
    h('span', { class: 'ms-sec', title: x.sec, text: code(x.sec) }),
    inDay[x.sym] ? null : h('span', { class: 'ms-eod', title: 'No scan on the day in view: opens the side card', text: 'EOD' })))
      : [h('div', { class: 'ms-none', text: 'No stock matches' })]));
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    input.setAttribute('aria-activedescendant', hits.length ? 'mso' + at : '');
  };
  const ready = () => (LIST ? paint() : (load() || Promise.resolve()).then(paint));
  input.addEventListener('focus', ready);
  input.addEventListener('input', () => { at = 0; ready(); });
  input.addEventListener('blur', () => setTimeout(close, 120));
  input.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'ArrowDown') { e.preventDefault(); if (hits.length) { at = (at + 1) % hits.length; paint(); } }
    else if (e.key === 'ArrowUp') { e.preventDefault(); if (hits.length) { at = (at - 1 + hits.length) % hits.length; paint(); } }
    else if (e.key === 'Enter') { e.preventDefault(); pick(hits[at]); }
    else if (e.key === 'Escape') { e.preventDefault(); input.value = ''; close(); input.blur(); }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target.closest && e.target.closest('input, textarea, select, [contenteditable]')) return;
    e.preventDefault(); input.focus();
  });
}
