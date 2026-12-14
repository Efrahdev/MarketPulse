// Relative Strength "Field" (14 Dec 2026: the owner approved it after a visual review; presentation only). The chart is the
// instrument: counts sit inside the four fields, only the Ahead · R positive field carries colour, and a readout column
// beside the chart answers "what is this name" and "where are they concentrated" without scrolling. The plain-language
// takeaway comes before the provenance, and the chart's session and the dashboard day are shown as two separate dates.
// Same chartView() contract and handlers as the chart it replaces (rs-chart.js, whose helpers it still uses).
import { h, put, derive, takeaway, focusInfo, facts, provenance, seg, createSearch, createScatter, exclusions, refusal, quadChip, QUADS, ORDER, shortName, pctS, num } from './rs-field-parts.js';

export function createField({ openStock, dashboardDay = () => null }) {
  const cache = {};
  const root = h('section', { class: 'rsx rsx-a', 'aria-labelledby': 'rsx-a-title' });
  const search = createSearch('rsx-a-search');
  const plot = createScatter({ corners: 'field', onHover: (p) => hoverInfo(p) });
  const head = h('header', { class: 'rsx-a-head' }), take = h('p', { class: 'rsx-a-take' }), meta = h('div', { class: 'rsx-a-meta' }), groupBar = h('div', { class: 'rsx-a-group' });
  const insp = h('div', { class: 'rsx-a-insp', 'aria-live': 'polite' }), conc = h('div', { class: 'rsx-a-conc' }), foot = h('footer', { class: 'rsx-a-foot' });
  const stage = h('div', { class: 'rsx-a-stage' }, h('div', { class: 'rsx-a-chart' }, groupBar, plot.root), h('div', { class: 'rsx-a-read' }, insp, conc));
  const gate = h('div', { class: 'rsx-a-gatewrap' });
  root.append(head, take, meta, gate, stage, foot);
  let V = null, D = null, hoverP = null;

  function header() {
    const controls = h('div', { class: 'rsx-a-controls' },
      seg('Show', [['sectors', 'Sectors'], ['stocks', 'Stocks']], V.scope, V.setScope, 'rsx-a-seg'),
      seg('Return horizon', [[5, '5D', '5 sessions'], [20, '20D', '20 sessions']], V.horizon, V.setHorizon, 'rsx-a-seg rsx-a-seg-hz'));
    put(head,
      h('div', { class: 'rsx-a-id' }, h('span', { class: 'rsx-a-kicker', text: 'Relative Strength' }),
        h('h2', { id: 'rsx-a-title' }, h('span', { class: 'rsx-a-scope', text: V.scope === 'stocks' ? 'Stocks' : 'Sectors' }),
          h('span', { class: 'rsx-a-axes', text: 'return vs the market, against loss resilience' }))),
      h('div', { class: 'rsx-a-tools' }, controls, search.root));
    put(meta, provenance(V, 'rsx-a-prov', dashboardDay()));
  }
  function hoverInfo(p) { hoverP = p; if (!V?.focusRec) inspector(); }

  function inspector() {
    const F = focusInfo(V, D);
    if (!F) {
      // nothing focused: the readout leads with the furthest-ahead names in the coloured field, or the hovered point
      const p = hoverP;
      if (p) {
        const k = p.kind === 'stock' ? D.stockQ.get(p.id) : null;
        put(insp, h('div', { class: 'rsx-a-insp-hover' }, h('span', { class: 'rsx-a-label', text: 'Under the pointer' }), h('strong', { text: p.kind === 'sector' ? p.name : p.id }),
          h('span', { class: 'rsx-mono', text: `${pctS(p.X)} · R ${num(p.Y)}` }), p.kind === 'stock' ? quadChip(k) : null));
        return;
      }
      const top = D.q.ar.pts.slice(0, 6);
      put(insp, h('div', { class: 'rsx-a-label', text: `Furthest ahead · R positive · ${V.horizon}D` }),
        h('ol', { class: 'rsx-a-top' }, ...top.map((p) => h('li', {}, h('button', { type: 'button', onclick: () => V.find(p.kind === 'stock' ? p.id : p.name) },
          h('span', { class: 'rsx-a-top-n', text: p.kind === 'stock' ? p.id : shortName(p.name) }), h('span', { class: 'rsx-a-top-s', text: p.kind === 'stock' ? shortName(p.sectorName || '') : '' }),
          h('span', { class: 'rsx-mono rsx-up', text: pctS(p.X) }), h('span', { class: 'rsx-mono rsx-a-top-r', text: num(p.Y) }))))),
        h('p', { class: 'rsx-a-hint', text: 'Hover or tap a point, press / to search, or pick a sector below.' }));
      return;
    }
    const f = facts(V, D, F), r = F.rec;
    const actions = [];
    if (r.kind === 'stock') {
      actions.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-primary', onclick: () => openStock(r.id, V) }, 'Open stock card'));
      if (r.sector) actions.push(h('button', { type: 'button', class: 'rsx-btn', onclick: () => V.showGroup(r.sector) }, `All of ${shortName(r.sectorName || 'its sector')}`));
    } else actions.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-primary', onclick: () => V.showGroup(r.id) }, 'Show constituents'));
    actions.push(h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet', onclick: V.clear, 'aria-label': 'Clear the focus' }, 'Clear'));
    put(insp,
      h('div', { class: 'rsx-a-insp-head' }, h('div', {}, h('strong', { class: 'rsx-a-insp-name', text: f.title }), h('span', { class: 'rsx-a-insp-sub', text: f.sub })), F.pt ? quadChip(F.k) : h('span', { class: 'rsx-qchip rsx-qchip-off', text: 'Not drawn' })),
      h('dl', { class: 'rsx-a-facts' }, ...f.rows.flatMap((x) => [h('dt', { text: x.k }), h('dd', { class: 'rsx-mono' + (x.on ? ' rsx-on' : '') + (x.tone > 0 ? ' rsx-up' : x.tone < 0 ? ' rsx-down' : ''), text: x.v })])),
      f.notes.length ? h('ul', { class: 'rsx-a-notes' }, ...f.notes.map((t) => h('li', { text: t }))) : null,
      h('div', { class: 'rsx-a-actions' }, ...actions));
  }

  function concentration() {
    const max = Math.max(1, ...D.rows.map((r) => r.n));
    const lit = V.groupId || (V.focusRec?.kind === 'sector' ? V.focusRec.id : V.focusRec?.sector);
    put(conc,
      h('div', { class: 'rsx-a-conc-head' },
        h('span', { class: 'rsx-a-label', text: `Where the ${D.totalAr} Ahead · R+ stocks sit` }),
        h('span', { class: 'rsx-a-conc-stat', title: 'Effective number of sectors = 1 / sum of squared sector shares of these stocks (inverse Herfindahl). 1 means all in one sector; 15 means spread evenly.' },
          h('b', { class: 'rsx-mono', text: D.effective ? D.effective.toFixed(1) : '–' }), ` effective sectors of ${D.sectorCount} · top 3 hold `, h('b', { class: 'rsx-mono', text: `${Math.round(100 * D.top3Share)}%` }))),
      h('div', { class: 'rsx-a-conc-key', 'aria-hidden': 'true' }, ...ORDER.map((k) => h('span', {}, h('i', { class: `rsx-sw rsx-sw-${k}` }), QUADS[k].short))),
      h('ol', { class: 'rsx-a-bars' }, ...D.rows.map((r) => {
        const btn = h('button', { type: 'button', class: 'rsx-a-bar' + (lit === r.id ? ' rsx-lit' : ''), 'aria-pressed': String(V.groupId === r.id), 'data-rail-group': null,
          'aria-label': `${r.name}: ${r.q.ar} of ${r.n} drawn stocks ahead with R positive. Show its constituents.`, onclick: () => (V.groupId === r.id ? V.clearGroup() : V.showGroup(r.id)) },
          h('span', { class: 'rsx-a-bar-name', text: shortName(r.name) }),
          h('span', { class: 'rsx-a-bar-track', style: `--w:${(100 * r.n) / max}%` }, h('span', { class: 'rsx-a-bar-fill' }, ...ORDER.map((k) => (r.q[k] ? h('i', { class: `rsx-sw-${k}`, style: `flex:${r.q[k]}` }) : null)))),
          h('span', { class: 'rsx-mono rsx-a-bar-n' }, h('b', { text: String(r.q.ar) }), `/${r.n}`),
          h('span', { class: 'rsx-mono rsx-a-bar-lift', title: 'Share of this sector’s drawn stocks that are Ahead · R+, divided by the share across all drawn stocks', text: r.lift === null ? '–' : `×${r.lift.toFixed(1)}` }));
        const members = (on) => { for (const p of D.S.points) if (p.sector === r.id) plot.highlight(p.id, on); };
        btn.addEventListener('pointerenter', () => V.scope === 'stocks' && members(true));
        btn.addEventListener('pointerleave', () => V.scope === 'stocks' && members(false));
        return h('li', {}, btn);
      })));
  }

  return {
    root,
    update(view) {
      V = view; D = V.gate.state === 'ready' ? derive(V, cache) : null;
      root.dataset.scope = V.scope;
      header(); search.update(V, D);
      if (!D) {
        take.textContent = ''; put(gate, refusal(V, 'rsx-a-gate')); stage.hidden = true; put(foot); plot.update(V, null); return;
      }
      put(gate); stage.hidden = false;
      take.textContent = takeaway(V, D);
      if (V.groupId && V.scope === 'stocks') {
        const n = V.group ? V.group.size : 0, drawn = D.L.points.filter((p) => V.group.has(p.id)).length;
        put(groupBar, h('span', { class: 'rsx-a-label', text: 'Constituents of' }), h('strong', { text: V.groupLabel }), h('span', { class: 'rsx-mono', text: `${drawn} of ${n} drawn` }),
          h('button', { type: 'button', class: 'rsx-btn rsx-btn-quiet', onclick: V.clearGroup }, 'Show all stocks'));
        groupBar.hidden = false;
      } else { put(groupBar); groupBar.hidden = true; }
      plot.update(V, D); inspector(); concentration();
      put(foot, ...exclusions(D.L, 'rsx-a'), h('span', { class: 'rsx-a-foot-note', text: 'Positions are descriptive, not signals. Only the Ahead · R+ field is coloured so it reads first.' }));
    },
    attached() { plot.attached(); },
  };
}
