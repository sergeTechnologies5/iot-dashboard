'use client';

import { useRef, useState } from 'react';

type Pt = { at: number; rssi: number };

const label = (r: number) =>
  r >= -60 ? { l: 'Excellent', c: 'var(--felt-2, #3fbf7f)' } : r >= -70 ? { l: 'Good', c: 'var(--felt-2, #3fbf7f)' }
    : r >= -78 ? { l: 'Weak', c: 'var(--amber, #f4a42c)' } : { l: 'Very weak', c: 'var(--danger, #e5484d)' };
const fmt = (t: number) => new Date(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });

/** Wi-Fi signal over time; hover/touch shows the nearest reading with time, dBm and quality. */
export function RssiChart({ points, from, to }: { points: Pt[]; from: number; to: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ p: Pt; x: number; y: number } | null>(null);
  const lo = Math.min(-95, ...points.map((p) => p.rssi));
  const hi = Math.max(-40, ...points.map((p) => p.rssi));
  const span = Math.max(1, to - from);
  const X = (t: number) => ((t - from) / span) * 100;
  const Y = (r: number) => ((hi - r) / (hi - lo)) * 40;
  const pts = points.map((p) => `${X(p.at)},${Y(p.rssi)}`).join(' ');
  const weak = Y(-75);
  const avg = Math.round(points.reduce((s, p) => s + p.rssi, 0) / points.length);

  const move = (clientX: number) => {
    const el = ref.current;
    if (!el) return;
    const box = el.getBoundingClientRect();
    const t = from + ((clientX - box.left) / box.width) * span;
    let best = points[0];
    for (const p of points) if (Math.abs(p.at - t) < Math.abs(best.at - t)) best = p;
    setHover({ p: best, x: X(best.at), y: Y(best.rssi) });
  };

  const q = hover ? label(hover.p.rssi) : null;
  return (
    <div className="rssi-chart">
      <div
        ref={ref}
        className="rssi-plot"
        onMouseMove={(e) => move(e.clientX)}
        onMouseLeave={() => setHover(null)}
        onTouchStart={(e) => move(e.touches[0].clientX)}
        onTouchMove={(e) => move(e.touches[0].clientX)}
        onTouchEnd={() => setHover(null)}
        role="img"
        aria-label={`Wi-Fi signal, average ${avg} dBm`}
      >
        <svg className="dbg-rssi" viewBox="0 0 100 40" preserveAspectRatio="none">
          <rect x="0" y={weak} width="100" height={40 - weak} className="weak" />
          <line x1="0" x2="100" y1={Y(avg)} y2={Y(avg)} className="rssi-avg" vectorEffect="non-scaling-stroke" />
          <polyline points={pts} vectorEffect="non-scaling-stroke" />
          {hover && <line x1={hover.x} x2={hover.x} y1="0" y2="40" className="rssi-cross" vectorEffect="non-scaling-stroke" />}
        </svg>
        {hover && q && (
          <>
            <span className="rssi-dot" style={{ left: `${hover.x}%`, top: `${(hover.y / 40) * 100}%`, background: q.c }} />
            <div className={`rssi-tip ${hover.x > 70 ? 'left' : ''}`} style={{ left: `${hover.x}%` }}>
              <b style={{ color: q.c }}>{hover.p.rssi} dBm</b> · {q.l}
              <div className="faint">{fmt(hover.p.at)}</div>
            </div>
          </>
        )}
      </div>
      <div className="dbg-axis"><span>{hi} dBm</span><span className="faint">dashed = average ({avg}) · shaded = weak (below -75) · hover for details</span><span>{lo} dBm</span></div>
    </div>
  );
}
