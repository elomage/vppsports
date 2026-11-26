'use strict';
/* SYNC pogas spiedienu adatas kartē — kopīgas lapām Ieraksti un Karte.
   Spiedieni tuvāk par GAP_S = viena grupa (tāpat kā detect.py press_gap_s). Katra grupa = liela adata ar grupas numuru,
   katrs spiediens = maza adata ar spiediena numuru (#seq); otra sensora (XDK) spiedieni = zilgani punkti.
   Adatas liek uz katras dotās līnijas (Receiver, Kalman/IMU sapludināšana, ...); adatas, kas ekrānā sakrīt, apvieno ("1·2").
   Maza adata, kas sakrīt ar lielo, netiek zīmēta — tās numurs ir lielās adatas paskaidrē. */
const PressPins = (() => {
  const GAP_S = 15, MERGE_PX = 26, SMALL_MERGE_PX = 18;
  const fmt = s => new Date(s * 1000).toISOString().slice(11, 21);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const uniq = a => [...new Set(a)];

  /* list: [{seq, utc (s), paired, partner}] -> [{n, start, end, items, paired}] */
  function groups(list) {
    const pts = (list || []).filter(p => p.utc != null).slice().sort((a, b) => a.utc - b.utc);
    const out = [];
    for (const p of pts) {
      const g = out[out.length - 1];
      if (g && p.utc - g.end <= GAP_S) { g.items.push(p); g.end = p.utc; } else out.push({ start: p.utc, end: p.utc, items: [p] });
    }
    out.forEach((g, i) => { g.n = i + 1; g.paired = g.items.filter(p => p.paired).length; });
    return out;
  }

  /* sources: posAt funkcija vai [{posAt(utc s) -> [lat, lng] | null, label?, color?}] — viena katrai līnijai.
     opts: side ('GNSS'), pairs (XDK pāru skaits), extra (otra sensora spiedieni kā punkti),
     onPick(groups) — klikšķis uz grupas adatas, onPickTime(utc s) — klikšķis uz spiediena adatas, onHover(groupNumbers[], on).
     Atgriež L.layerGroup (vēl nepievienotu kartei). */
  function layer(map, gs, sources, opts = {}) {
    if (typeof sources === 'function') sources = [{ posAt: sources }];
    const { side = 'GNSS', pairs = 0, extra = [], extraLabel = 'XDK', onPick, onPickTime, onHover } = opts;
    const grp = L.layerGroup(), big = [], small = [];
    const px = ll => map.latLngToLayerPoint(ll);
    const merge = (list, ll, entry, lim) => {
      const p = px(ll), near = list.find(q => px(q.ll).distanceTo(p) < lim);
      if (near) near.entries.push(entry); else list.push({ ll, entries: [entry] });
    };
    const srcNote = srcs => {
      const names = srcs.map(s => s.label).filter(Boolean);
      return names.length ? `<br><small>${names.slice(0, 5).map(esc).join('<br>')}${names.length > 5 ? `<br>+ vēl ${names.length - 5} līnijas` : ''}</small>` : '';
    };
    const pressLine = p => `${side} spiediens #${p.seq} · ${fmt(p.utc)} UTC${p.paired && p.partner != null ? ` · pāris ar ${extraLabel} #${p.partner}` : ''}`;
    const pin = (cls, label, ring, size) => L.divIcon({ className: cls, html: `<span${ring ? ` style="border-color:${esc(ring)}"` : ''}><b>${label}</b></span>`,
      iconSize: size, iconAnchor: [size[0] / 2, size[1] - 2], tooltipAnchor: [0, -(size[1] - 6)] });

    for (const src of sources) {
      for (const p of extra) {  // otra sensora spiedieni: tikai punkts
        const ll = src.posAt(p.utc); if (!ll) continue;
        L.circleMarker(ll, { radius: 4, color: src.color || '#fff', weight: 1.5, fillColor: '#0891b2', fillOpacity: 1 })
          .bindTooltip(`${extraLabel} spiediens #${p.seq} · ${fmt(p.utc)} UTC` + (src.label ? `<br><small>${esc(src.label)}</small>` : '')).addTo(grp);
      }
      for (const g of gs) {
        const ll = src.posAt(g.start);
        if (ll) merge(big, ll, { g, src }, MERGE_PX);
        for (const p of g.items) { const pl = src.posAt(p.utc); if (pl) small.push({ ll: pl, p, g, src }); }
      }
    }
    // spiedienu adatas: ja sakrīt ar grupas adatu — tikai paskaidrē; citādi apvieno savā starpā
    const smallPins = [];
    for (const s of small) {
      const b = big.find(q => px(q.ll).distanceTo(px(s.ll)) < SMALL_MERGE_PX);
      if (b) (b.presses ||= []).push(s.p); else merge(smallPins, s.ll, s, SMALL_MERGE_PX);
    }

    for (const { ll, entries, presses = [] } of big) {
      const pg = uniq(entries.map(e => e.g)).sort((a, b) => a.n - b.n), srcs = uniq(entries.map(e => e.src));
      const ns = pg.map(g => g.n), paired = pg.some(g => g.paired), ring = srcs.length === 1 && srcs[0].color;
      const here = uniq(presses).sort((a, b) => a.utc - b.utc);
      const tip = pg.map(g => `<b>SYNC poga — grupa ${g.n}</b><br>${fmt(g.start)}${g.end > g.start ? '–' + fmt(g.end) : ''} UTC · `
        + `${g.items.length} spiedien${g.items.length === 1 ? 's' : 'i'} (${side})` + (pairs ? `, pāroti ar ${extraLabel}: ${g.paired}` : '')).join('<br>')
        + (here.length ? '<br>' + here.map(pressLine).join('<br>') : '') + srcNote(srcs);
      const m = L.marker(ll, { icon: pin('press-pin' + (paired || !pairs ? '' : ' unpaired') + (ns.length > 1 ? ' multi' : ''), ns.join('·'), ring, [28, 36]),
        zIndexOffset: 1000, riseOnHover: true }).bindTooltip(tip, { direction: 'top' }).addTo(grp);
      if (onPick) m.on('click', () => onPick(pg));
      if (onHover) m.on('mouseover', () => onHover(ns, true)).on('mouseout', () => onHover(ns, false));
    }
    for (const { ll, entries } of smallPins) {
      const ps = uniq(entries.map(e => e.p)).sort((a, b) => a.utc - b.utc), srcs = uniq(entries.map(e => e.src));
      const ns = uniq(entries.map(e => e.g.n)), paired = ps.some(p => p.paired), ring = srcs.length === 1 && srcs[0].color;
      const tip = `<b>SYNC spiediens</b> (grupa ${ns.join(', ')})<br>` + ps.map(pressLine).join('<br>') + srcNote(srcs);
      const m = L.marker(ll, { icon: pin('press-pin sm' + (paired || !pairs ? '' : ' unpaired') + (ps.length > 1 ? ' multi' : ''), ps.map(p => p.seq).join('·'), ring, [20, 26]),
        zIndexOffset: 900, riseOnHover: true }).bindTooltip(tip, { direction: 'top' }).addTo(grp);
      if (onPickTime) m.on('click', () => onPickTime(ps[0].utc));
      if (onHover) m.on('mouseover', () => onHover(ns, true)).on('mouseout', () => onHover(ns, false));
    }
    return grp;
  }
  return { GAP_S, fmt, groups, layer };
})();
