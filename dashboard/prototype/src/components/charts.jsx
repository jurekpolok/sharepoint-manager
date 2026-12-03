// Charts: hand-built SVG/HTML so they take the theme's variables directly. HeroUI has no charts.
// Rules (dataviz skill): thin marks, 4px rounded data ends, 2px surface gaps, one axis,
// hover/focus tooltips that never gate a value (every chart has a legend, labels or a table twin).

import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react';
import { bytes, dayOfMonth, decimal, fmtDate, fmtMonth, pct } from '../lib/format.js';

/* ---------- tooltip: its own tiny store, so moving the pointer doesn't re-render the app ---------- */

let tip = null;
const tipListeners = new Set();
function setTip(next) {
  tip = next;
  for (const l of tipListeners) l();
}
export const hideTip = () => { if (tip) setTip(null); };
const showTip = (x, y, title, rows) => setTip({ x, y, title, rows });

export function ChartTooltip() {
  const t = useSyncExternalStore((l) => { tipListeners.add(l); return () => tipListeners.delete(l); }, () => tip);
  const ref = useRef(null);
  const [pos, setPos] = useState({ left: -9999, top: -9999 });
  useEffect(() => {
    if (!t || !ref.current) return;
    const box = ref.current.getBoundingClientRect();
    let left = t.x + 14;
    let top = t.y + 14;
    if (left + box.width > innerWidth - 8) left = t.x - box.width - 14;
    if (top + box.height > innerHeight - 8) top = t.y - box.height - 14;
    setPos({ left: Math.max(8, left), top: Math.max(8, top) });
  }, [t]);
  // The first scroll while a tooltip shows hides it; nothing listens otherwise.
  const shown = Boolean(t);
  useEffect(() => {
    if (!shown) return undefined;
    document.addEventListener('scroll', hideTip, { passive: true, once: true });
    return () => document.removeEventListener('scroll', hideTip);
  }, [shown]);
  if (!t) return null;
  return (
    <div ref={ref} className="spm-tooltip" role="tooltip" style={pos}>
      {t.title ? <div className="tt-title">{t.title}</div> : null}
      {t.rows.map((r, i) => (
        <div className="tt-row" key={i}>
          <span className={`tt-key ${r.kind || 'line'}`} style={{ background: r.color || 'transparent' }} />
          <span className="tt-val">{r.value}</span>
          <span className="tt-lab">{r.label ?? ''}</span>
        </div>
      ))}
    </div>
  );
}

// Pointer and keyboard focus both show the tooltip, so no value hides behind a hover. Entering shows it as well as
// moving: going straight from one mark to the next, the old mark's leave can come after the new one's move.
function hoverProps(content) {
  const show = (e) => { const c = content(); showTip(e.clientX, e.clientY, c.title, c.rows); };
  return {
    onPointerEnter: show,
    onPointerMove: show,
    onPointerLeave: hideTip,
    onFocus: (e) => { const r = e.currentTarget.getBoundingClientRect(); const c = content(); showTip(r.left + r.width / 2, r.bottom, c.title, c.rows); },
    onBlur: hideTip,
  };
}

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

function niceStep(raw) {
  const pow = 10 ** Math.floor(Math.log10(raw));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * pow >= raw) return m * pow;
  return 10 * pow;
}

function niceScale(max, count = 4) {
  if (max <= 0) return { max: 1, ticks: [0, 1] };
  const step = niceStep(max / count);
  const top = Math.ceil(max / step) * step;
  const ticks = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(v);
  return { max: top, ticks };
}

// Byte axes tick in whole TB or GB so the labels stay round.
const byteUnit = (max) => (max >= 1024 ** 4 ? { div: 1024 ** 4, suffix: 'TB' } : { div: 1024 ** 3, suffix: 'GB' });

function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/* ---------- storage strata: the signature mark ---------- */

// A meter: rounded segments with gaps, and the legend as chips under it. Pointing at a segment or a chip lights
// that kind and dims the rest. `used` is the total the shares are of; it defaults to the sum of the segments.
export function Strata({ segments, capacity, used: usedTotal, markers = [], size = 'lg', label }) {
  const [lit, setLit] = useState(null);
  const used = segments.reduce((a, d) => a + d.value, 0);
  const basis = capacity || used || 1;
  const free = capacity ? Math.max(capacity - used, 0) : 0;
  const focusable = size === 'lg' ? 0 : undefined;
  const shareOf = usedTotal || used;
  const light = (key, tip) => ({
    ...tip,
    onPointerEnter: (e) => { tip.onPointerEnter(e); setLit(key); },
    onPointerLeave: () => { tip.onPointerLeave(); setLit(null); },
    onFocus: (e) => { tip.onFocus(e); setLit(key); },
    onBlur: () => { tip.onBlur(); setLit(null); },
  });
  const chip = (key) => ({ className: `legend-chip ${lit === key ? 'lit' : ''}`, onPointerEnter: () => setLit(key), onPointerLeave: () => setLit(null) });
  const bar = useRef(null);
  // A flag hanging to the right of a line near the end would stick out past the bar: slide it back inside.
  useLayoutEffect(() => {
    const el = bar.current;
    if (!el || !markers.length) return undefined;
    const fit = () => {
      const edge = el.getBoundingClientRect().right;
      for (const label of el.querySelectorAll('.strata-marker-label.start')) {
        label.style.removeProperty('transform');
        const over = label.getBoundingClientRect().right - edge;
        label.classList.toggle('shifted', over > 0);
        if (over > 0) label.style.transform = `translateX(${-Math.ceil(over)}px)`;
      }
    };
    fit();
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    return () => ro.disconnect();
  }, [markers.map((m) => m.label).join('|')]);
  return (
    <div className={`strata strata-${size} ${lit ? 'has-lit' : ''}`}>
      <div className="strata-bar" ref={bar}>
        <div className="strata-track" role="img" aria-label={label}>
          {segments.filter((s) => s.value > 0).map((s) => (
            <div key={s.label} className={`strata-seg ${lit === s.label ? 'lit' : ''}`} tabIndex={focusable} style={{ flexGrow: (s.value / basis) * 1000, background: s.color }}
              {...light(s.label, hoverProps(() => ({ title: s.label, rows: [{ color: s.color, kind: 'rect', value: bytes(s.value), label: `${pct(s.value / used)} of used` }] })))} />
          ))}
          {free > 0 ? (
            <div className={`strata-seg headroom ${lit === 'Headroom' ? 'lit' : ''}`} tabIndex={focusable} style={{ flexGrow: (free / basis) * 1000 }}
              {...light('Headroom', hoverProps(() => ({ title: 'Headroom', rows: [{ color: 'var(--spm-headroom)', kind: 'rect', value: bytes(free), label: 'before the quota' }] })))} />
          ) : null}
        </div>
        {markers.map((m) => (
          <div key={m.label} className={`strata-marker ${m.tone ? `tone-${m.tone}` : ''}`} style={{ left: `${m.at * 100}%` }}>
            <span className={`strata-marker-label ${m.align || ''}`}>{m.label}</span>
          </div>
        ))}
      </div>
      <ul className="legend legend-chips">
        {segments.map((d) => (
          <li key={d.label} {...chip(d.label)}>
            <span className="swatch" style={{ background: d.color }} />
            <span className="legend-label">{d.label}</span>
            <span className="legend-value num">{bytes(d.value)}</span>
            {shareOf ? <span className="legend-share num">{pct(d.value / shareOf)}</span> : null}
          </li>
        ))}
        {capacity ? (
          <li {...chip('Headroom')}>
            <span className="swatch headroom" />
            <span className="legend-label">Headroom</span>
            <span className="legend-value num">{bytes(free)}</span>
          </li>
        ) : null}
      </ul>
    </div>
  );
}

/* ---------- forecast: today, the 90% alert and full, on a time line at the current growth rate ---------- */

// alertAt is where the 90% date falls between today (0) and full (1). Its label sits above the line, so it can't run
// into the labels below when the date is close to today.
// Tenant storage against the quota as a ring: one arc per kind in the meter's colours, the headroom in grey, small
// gaps between them, and ticks at the warning and alert lines. The figure sits in the middle (`children`); the legend
// under the ring lists each kind, and pointing at an arc or a row lights both.
export function StorageRing({ segments, capacity, ticks = [], tone, label, children }) {
  const [lit, setLit] = useState(null);
  const used = segments.reduce((a, d) => a + d.value, 0);
  const free = Math.max(capacity - used, 0);
  const basis = Math.max(capacity, used) || 1;
  const size = 220, stroke = 20, r = (size - stroke) / 2, c = size / 2, len = 2 * Math.PI * r, gap = 3;
  const parts = [...segments.filter((s) => s.value > 0), ...(free > 0 ? [{ label: 'Headroom', value: free, headroom: true }] : [])];
  let at = 0;
  const arcs = parts.map((s) => {
    const full = (s.value / basis) * len;
    const arc = { ...s, start: at, draw: Math.max(full - gap, 1.5) };
    at += full;
    return arc;
  });
  const tick = (share) => {
    const a = share * 2 * Math.PI - Math.PI / 2;
    const p = (rad) => [c + rad * Math.cos(a), c + rad * Math.sin(a)];
    const [x1, y1] = p(r - stroke / 2 - 4), [x2, y2] = p(r + stroke / 2 + 4);
    return { x1, y1, x2, y2 };
  };
  const tip = (s) => hoverProps(() => (s.headroom
    ? { title: 'Headroom', rows: [{ color: 'var(--spm-headroom)', kind: 'rect', value: bytes(s.value), label: 'before the quota' }] }
    : { title: s.label, rows: [{ color: s.color, kind: 'rect', value: bytes(s.value), label: `${pct(s.value / used)} of used` }] }));
  const light = (key, s) => {
    const t = tip(s);
    return { ...t, onPointerEnter: (e) => { t.onPointerEnter(e); setLit(key); }, onPointerLeave: () => { t.onPointerLeave(); setLit(null); } };
  };
  return (
    <div className={`storage-ring tone-${tone} ${lit ? 'has-lit' : ''}`}>
      <div className="storage-ring-figure" role="img" aria-label={label}>
        <svg viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
          <g transform={`rotate(-90 ${c} ${c})`}>
            {arcs.map((s) => (
              <circle key={s.label} className={`storage-ring-arc ${s.headroom ? 'headroom' : ''} ${lit === s.label ? 'lit' : ''}`}
                cx={c} cy={c} r={r} strokeWidth={stroke} style={s.headroom ? undefined : { stroke: s.color }}
                strokeDasharray={`${s.draw} ${len}`} strokeDashoffset={-s.start} {...light(s.label, s)} />
            ))}
          </g>
          {ticks.map((t) => <line key={t.at} className={`storage-ring-tick tone-${t.tone}`} {...tick(t.at)} />)}
        </svg>
        <div className="storage-ring-centre" aria-hidden="true">{children}</div>
      </div>
      <ul className="storage-ring-legend">
        {parts.map((s) => (
          <li key={s.label} className={lit === s.label ? 'lit' : ''} onPointerEnter={() => setLit(s.label)} onPointerLeave={() => setLit(null)}>
            <span className={`swatch ${s.headroom ? 'headroom' : ''}`} style={s.headroom ? undefined : { background: s.color }} />
            <span className="legend-label">{s.label}</span>
            <span className="legend-value num">{bytes(s.value)}</span>
            <span className="legend-share num">{s.headroom ? '' : pct(s.value / used)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// Pointing at a segment shows the meter's popup. The segments don't take focus (most rows are links or buttons);
// the row's text and the aria-label carry the same figures. `shareOf` names what the share is of ("the site").
export function MiniStrata({ segments, max, label, shareOf }) {
  const total = segments.reduce((a, d) => a + d.value, 0);
  const width = max ? clamp((total / max) * 100, total > 0 ? 1.5 : 0, 100) : 100;
  return (
    <div className="mini-strata" role="img" aria-label={label}>
      <div className="mini-strata-track" style={{ width: `${width}%` }}>
        {segments.filter((d) => d.value > 0).map((d) => (
          <div key={d.label} className="mini-strata-seg" style={{ flexGrow: (d.value / (total || 1)) * 1000, background: d.color }}
            {...hoverProps(() => ({ title: d.label, rows: [{ color: d.color, kind: 'rect', value: bytes(d.value), label: shareOf ? `${pct(d.value / total)} of ${shareOf}` : '' }] }))} />
        ))}
      </div>
    </div>
  );
}

export function InlineLegend({ segments, className = '' }) {
  return (
    <ul className={`legend legend-inline ${className}`}>
      {segments.map((d) => (
        <li key={d.label}><span className="swatch" style={{ background: d.color }} /><span className="legend-label">{d.label}</span></li>
      ))}
    </ul>
  );
}

/* ---------- area chart with crosshair ---------- */

export function AreaChart({ dates, series, refLines = [], height = 240, label, stacked = true, format = bytes }) {
  const [ref, W] = useWidth();
  const [active, setActive] = useState(null);
  const svgRef = useRef(null);
  const H = height;
  const m = { l: 52, r: 14, t: 18, b: 26 };
  const n = dates.length;
  const iw = Math.max(W - m.l - m.r, 1);
  const ih = H - m.t - m.b;
  const x = (i) => m.l + (n === 1 ? 0 : (i / (n - 1)) * iw);

  const bands = [];
  let prev = new Array(n).fill(0);
  for (const se of series) {
    const hi = se.values.map((v, i) => (stacked ? prev[i] : 0) + v);
    bands.push({ se, lo: stacked ? prev : new Array(n).fill(0), hi });
    prev = hi;
  }
  const peak = Math.max(...bands.flatMap((b) => b.hi), ...refLines.map((r) => r.value));
  const unit = byteUnit(peak);
  const scale = niceScale((peak * 1.04) / unit.div);
  const yMax = scale.max * unit.div;
  const y = (v) => m.t + ih - (v / yMax) * ih;

  const pick = (i, cx, cy) => {
    setActive(i);
    const rows = series.map((se) => ({ color: se.color, value: format(se.values[i]), label: se.label })).reverse();
    if (stacked && series.length > 1) rows.push({ value: format(bands.at(-1).hi[i]), label: 'Total' });
    const box = svgRef.current.getBoundingClientRect();
    showTip(cx ?? box.left + x(i), cy ?? box.top + y(bands.at(-1).hi[i]), fmtDate(dates[i]), rows);
  };
  const clear = () => { setActive(null); hideTip(); };

  let lastLabelX = -Infinity;
  const monthLabels = [];
  dates.forEach((d, i) => {
    const day = dayOfMonth(d);
    if (day !== 1 || x(i) - lastLabelX < 48) return;
    lastLabelX = x(i);
    monthLabels.push(<text key={i} x={x(i)} y={H - 6} className="tick" textAnchor="middle">{fmtMonth(d)}</text>);
  });
  const pts = (arr) => arr.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`);

  return (
    <figure className="chart">
      <div ref={ref} className="chart-plot" style={{ height }}>
        {W ? (
          <svg ref={svgRef} width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="chart-svg" tabIndex={0} role="img" aria-label={label}
            onFocus={() => pick(active ?? n - 1)} onBlur={clear}
            onKeyDown={(e) => {
              if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                e.preventDefault();
                pick(clamp((active ?? n - 1) + (e.key === 'ArrowRight' ? 1 : -1), 0, n - 1));
              } else if (e.key === 'Escape') clear();
            }}>
            {scale.ticks.map((t) => {
              const v = t * unit.div;
              return (
                <g key={t}>
                  <line x1={m.l} x2={W - m.r} y1={y(v)} y2={y(v)} className={t === 0 ? 'axis' : 'gridline'} />
                  <text x={m.l - 8} y={y(v)} className="tick" textAnchor="end" dominantBaseline="middle">{t === 0 ? '0' : `${decimal(t)} ${unit.suffix}`}</text>
                </g>
              );
            })}
            {monthLabels}
            {bands.map(({ se, lo, hi }) => (
              <path key={`a-${se.label}`} d={`M${pts(hi).join('L')}L${pts(lo).reverse().join('L')}Z`} className={stacked ? 'area band' : 'area'} style={{ fill: se.color }} />
            ))}
            {bands.map(({ se, hi }) => <path key={`e-${se.label}`} d={`M${pts(hi).join('L')}`} className="edge" style={{ stroke: se.color }} />)}
            {refLines.map((r) => (
              <g key={r.label}>
                <line x1={m.l} x2={W - m.r} y1={y(r.value)} y2={y(r.value)} className={`ref ${r.tone ? `tone-${r.tone}` : ''}`} />
                <text x={W - m.r} y={y(r.value) - 6} textAnchor="end" className={`ref-label ${r.tone ? `tone-${r.tone}` : ''}`}>{r.label}</text>
              </g>
            ))}
            {active != null ? (
              <g>
                <line x1={x(active)} x2={x(active)} y1={m.t} y2={m.t + ih} className="crosshair" />
                {bands.map(({ se, hi }) => <circle key={se.label} r={4} cx={x(active)} cy={y(hi[active])} className="dot" style={{ fill: se.color }} />)}
              </g>
            ) : null}
            <rect x={m.l} y={m.t} width={iw} height={ih} fill="transparent" className="overlay"
              onPointerMove={(e) => {
                const box = svgRef.current.getBoundingClientRect();
                pick(clamp(Math.round(((e.clientX - box.left - m.l) / iw) * (n - 1)), 0, n - 1), e.clientX, e.clientY);
              }}
              onPointerLeave={clear} />
          </svg>
        ) : null}
      </div>
    </figure>
  );
}

/* ---------- horizontal bar list ---------- */

export function BarList({ items, max, format = bytes, label, onSelect }) {
  const peak = max ?? Math.max(...items.map((d) => d.value), 1);
  return (
    <ol className="barlist" aria-label={label}>
      {items.map((d) => {
        const Tag = onSelect ? 'button' : 'div';
        const color = d.color || 'var(--spm-series)';
        return (
          <li key={d.key ?? d.label}>
            <Tag className="barlist-row" type={onSelect ? 'button' : undefined} onClick={onSelect ? () => onSelect(d) : undefined}
              {...hoverProps(() => ({ title: d.label, rows: [{ color, kind: 'rect', value: d.display ?? format(d.value), label: d.tip ?? '' }] }))}>
              <span className="barlist-label">
                <span className="barlist-name">{d.label}</span>
                {d.sub ? <span className="barlist-sub">{d.sub}</span> : null}
              </span>
              <span className="barlist-track">
                <span className="barlist-bar" style={{ '--frac': String(clamp(d.value / peak, 0.004, 1)), background: color }} />
                <span className="barlist-val num">{d.display ?? format(d.value)}</span>
              </span>
            </Tag>
          </li>
        );
      })}
    </ol>
  );
}

/* ---------- column chart (scanner run durations) ---------- */

// Ticks on whole multiples of `unit` (e.g. 60 s), so a duration axis reads 0 / 2 / 4 min.
function unitScale(max, unit, count = 3) {
  const step = Math.max(unit, Math.ceil(max / count / unit) * unit);
  const ticks = [];
  for (let v = 0; v < max + step; v += step) ticks.push(v);
  return { max: ticks.at(-1), ticks };
}

export function ColumnChart({ items, height = 150, label, tickFormat = (v) => String(v), tickUnit }) {
  const [ref, W] = useWidth();
  const [hot, setHot] = useState(null);
  const H = height;
  const m = { l: 44, r: 8, t: 12, b: 24 };
  const iw = Math.max(W - m.l - m.r, 1);
  const ih = H - m.t - m.b;
  const n = items.length;
  const step = iw / n;
  const bw = clamp(step - 3, 3, 24);
  const peak = Math.max(...items.map((d) => d.value)) * 1.05;
  const scale = tickUnit ? unitScale(peak, tickUnit) : niceScale(peak, 3);
  const y = (v) => m.t + ih - (v / scale.max) * ih;
  const base = y(0);
  return (
    <figure className="chart">
      <div ref={ref} className="chart-plot" style={{ height }}>
        {W ? (
          <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="chart-svg" role="img" aria-label={label}>
            {scale.ticks.map((t) => (
              <g key={t}>
                <line x1={m.l} x2={W - m.r} y1={y(t)} y2={y(t)} className={t === 0 ? 'axis' : 'gridline'} />
                <text x={m.l - 8} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">{tickFormat(t)}</text>
              </g>
            ))}
            {items.map((d, i) => {
              const x0 = m.l + i * step + (step - bw) / 2;
              const y0 = y(d.value);
              const r = Math.min(4, bw / 2, base - y0);
              return (
                <g key={i}>
                  <path d={`M${x0},${base}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}H${x0 + bw - r}Q${x0 + bw},${y0} ${x0 + bw},${y0 + r}V${base}Z`}
                    className={`col${hot === i ? ' is-active' : ''}`} style={{ fill: d.color || 'var(--spm-series)' }} />
                  <rect x={m.l + i * step} y={m.t} width={step} height={ih} fill="transparent" tabIndex={0} className="hit"
                    {...hoverProps(() => d.tip)} onPointerEnter={(e) => { setHot(i); showTip(e.clientX, e.clientY, d.tip.title, d.tip.rows); }}
                    onPointerLeave={() => { setHot(null); hideTip(); }} />
                  {d.xLabel ? <text x={x0 + bw / 2} y={H - 6} className="tick" textAnchor="middle">{d.xLabel}</text> : null}
                </g>
              );
            })}
          </svg>
        ) : null}
      </div>
    </figure>
  );
}

/* ---------- sparkline ---------- */

export function Sparkline({ values, width = 84, height = 24, label }) {
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min;
  const pts = values.map((v, i) => [(i / (values.length - 1)) * (width - 6) + 2, span ? height - 4 - ((v - min) / span) * (height - 8) : height / 2]);
  const end = pts.at(-1);
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="spark" role="img" aria-label={label}>
      <polyline points={pts.map((p) => p.map((c) => c.toFixed(1)).join(',')).join(' ')} className="spark-line" />
      <circle cx={end[0]} cy={end[1]} r={2.5} className="spark-dot" />
    </svg>
  );
}
