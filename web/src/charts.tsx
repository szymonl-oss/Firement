import React, { useEffect, useRef, useState } from "react";

function useWidth(initial = 560): [React.RefObject<HTMLDivElement>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(initial);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver((e) => setW(Math.max(240, Math.round(e[0].contentRect.width))));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}
import { fmt } from "./api";

/* Lekkie wykresy SVG: cienkie znaczniki, przyciemnione osie, tooltip po najechaniu. */

type Series = { key: string; label: string; color: string };

export function BarChart({ data, x, series, height = 180, stacked = true, yLabel }: {
  data: any[]; x: string; series: Series[]; height?: number; stacked?: boolean; yLabel?: string;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [ref, W] = useWidth();
  const H = height, P = { l: 44, r: 8, t: 10, b: 22 };
  const totals = data.map((d) => (stacked ? series.reduce((s, k) => s + (+d[k.key] || 0), 0) : Math.max(...series.map((k) => +d[k.key] || 0))));
  const max = Math.max(1, ...totals);
  const bw = (W - P.l - P.r) / Math.max(1, data.length);
  const y = (v: number) => H - P.b - (v / max) * (H - P.t - P.b);
  const ticks = niceTicks(max);
  return (
    <div className="chart" ref={ref}>
      {series.length > 1 && <Legend series={series} />}
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={yLabel}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={P.l} x2={W - P.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={P.l - 6} y={y(t) + 3} className="tick" textAnchor="end">{fmt(t)}</text>
          </g>
        ))}
        {data.map((d, i) => {
          let acc = 0;
          const bx = P.l + i * bw + bw * 0.15;
          const w = Math.max(2, bw * 0.7);
          return (
            <g key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={P.l + i * bw} y={P.t} width={bw} height={H - P.t - P.b} fill="transparent" />
              {series.map((s, si) => {
                const v = +d[s.key] || 0;
                const y0 = stacked ? acc : 0;
                acc += v;
                const top = y(y0 + v), bottom = y(y0);
                const h = Math.max(0, bottom - top - (stacked && si > 0 ? 2 : 0));
                const sw = stacked ? w : w / series.length;
                const sx = stacked ? bx : bx + si * sw;
                return <rect key={s.key} x={sx} y={top} width={Math.max(1, sw - (stacked ? 0 : 2))} height={h}
                  rx={si === series.length - 1 || !stacked ? 2 : 0} fill={s.color} opacity={hover === null || hover === i ? 1 : 0.45} />;
              })}
              {(data.length <= 16 || i % Math.ceil(data.length / 14) === 0) && (
                <text x={P.l + i * bw + bw / 2} y={H - 6} className="tick" textAnchor="middle">{d[x]}</text>
              )}
            </g>
          );
        })}
        <line x1={P.l} x2={W - P.r} y1={H - P.b} y2={H - P.b} className="axis" />
      </svg>
      {hover !== null && (
        <div className="tooltip">
          <b>{data[hover][x]}</b>
          {series.map((s) => (
            <div key={s.key}><i style={{ background: s.color }} />{s.label}: {fmt(+data[hover][s.key], 1)}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export function LineChart({ data, x, series, height = 160, xFormat, refLines = [] }: {
  data: any[]; x: string; series: Series[]; height?: number; xFormat?: (v: any) => string;
  refLines?: { y: number; label: string }[];
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [ref, W] = useWidth();
  const H = height, P = { l: 40, r: 10, t: 10, b: 22 };
  const vals = data.flatMap((d) => series.map((s) => +d[s.key]).filter((v) => !isNaN(v)));
  const max = Math.max(1, ...vals, ...refLines.map((r) => r.y));
  const n = Math.max(1, data.length - 1);
  const xp = (i: number) => P.l + (i / n) * (W - P.l - P.r);
  const y = (v: number) => H - P.b - (v / max) * (H - P.t - P.b);
  const ticks = niceTicks(max);
  return (
    <div className="chart" ref={ref} onMouseLeave={() => setHover(null)}>
      {series.length > 1 && <Legend series={series} />}
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H}
        onMouseMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const px = ((e.clientX - r.left) / r.width) * W;
          setHover(Math.max(0, Math.min(data.length - 1, Math.round(((px - P.l) / (W - P.l - P.r)) * n))));
        }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={P.l} x2={W - P.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={P.l - 6} y={y(t) + 3} className="tick" textAnchor="end">{fmt(t)}</text>
          </g>
        ))}
        {refLines.map((r) => (
          <g key={r.label}>
            <line x1={P.l} x2={W - P.r} y1={y(r.y)} y2={y(r.y)} className="ref" />
            <text x={W - P.r} y={y(r.y) - 3} className="tick" textAnchor="end">{r.label}</text>
          </g>
        ))}
        {series.map((s) => (
          <path key={s.key} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round"
            d={data.map((d, i) => `${i ? "L" : "M"}${xp(i)},${y(+d[s.key] || 0)}`).join("")} />
        ))}
        {data.map((d, i) =>
          (data.length <= 14 || i % Math.ceil(data.length / 8) === 0) ? (
            <text key={i} x={xp(i)} y={H - 6} className="tick" textAnchor="middle">{xFormat ? xFormat(d[x]) : d[x]}</text>
          ) : null)}
        {hover !== null && (
          <g>
            <line x1={xp(hover)} x2={xp(hover)} y1={P.t} y2={H - P.b} className="crosshair" />
            {series.map((s) => (
              <circle key={s.key} cx={xp(hover)} cy={y(+data[hover][s.key] || 0)} r={4} fill={s.color} stroke="#111317" strokeWidth={2} />
            ))}
          </g>
        )}
        <line x1={P.l} x2={W - P.r} y1={H - P.b} y2={H - P.b} className="axis" />
      </svg>
      {hover !== null && (
        <div className="tooltip">
          <b>{xFormat ? xFormat(data[hover][x]) : data[hover][x]}</b>
          {series.map((s) => (
            <div key={s.key}><i style={{ background: s.color }} />{s.label}: {fmt(+data[hover][s.key], 1)}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export function HBar({ rows, label, value, color = "#338ced", format = (v: number) => fmt(v) }: {
  rows: any[]; label: string; value: string; color?: string; format?: (v: number) => string;
}) {
  const max = Math.max(1e-9, ...rows.map((r) => +r[value]));
  return (
    <div className="hbars">
      {rows.map((r, i) => (
        <div className="hbar" key={i} title={`${r[label]}: ${format(+r[value])}`}>
          <span className="hbar-label">{r[label]}</span>
          <span className="hbar-track"><span style={{ width: `${(+r[value] / max) * 100}%`, background: color }} /></span>
          <span className="hbar-val">{format(+r[value])}</span>
        </div>
      ))}
    </div>
  );
}

function Legend({ series }: { series: Series[] }) {
  return (
    <div className="legend">
      {series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}
    </div>
  );
}

function niceTicks(max: number): number[] {
  const step = Math.pow(10, Math.floor(Math.log10(max)));
  const m = max / step;
  const s = m > 5 ? 2 * step : m > 2 ? step : step / 2;
  const out = [];
  for (let v = 0; v <= max + 1e-9; v += s) out.push(+v.toFixed(6));
  return out;
}
