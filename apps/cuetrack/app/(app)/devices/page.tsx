'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { api, DATA_SOURCE } from '@/lib/api';
import { useStore } from '@/context/Store';
import { Icon } from '@/components/Icon';
import { DeviceDebugPanel } from '@/components/DeviceDebugPanel';
import { RegisteredDevices } from '@/components/RegisteredDevices';

type Health = {
  billiardId: string; billiardName: string; companyName: string | null; deviceId: string | null; firmware: string | null;
  status: string; lastSeen: number | null; rssi: number | null; uptimePct: number; disconnects: number;
  longestOutageMs: number; avgRssi: number | null; lastReset: string | null; reconnects: number | null; wifiDrops: number | null;
};
type LogRow = { id: string; billiardId: string; type: string; message: string | null; rssi: number | null; details: string | null; at: number };

const RANGES = [{ h: 1, l: '1h' }, { h: 6, l: '6h' }, { h: 24, l: '24h' }, { h: 168, l: '7d' }, { h: 720, l: '30d' }];
const TONE: Record<string, [string, string]> = {
  CONNECTED: ['Connected', 'ok'], BACK_ONLINE: ['Back online', 'ok'], LWT_DISCONNECT: ['Dropped (broker)', 'bad'],
  HEARTBEAT_TIMEOUT: ['Heartbeat timeout', 'bad'], DIAG: ['Diagnostics', 'info'], HEARTBEAT: ['Heartbeat', 'mute'],
  PING_OK: ['Ping OK', 'ok'], PING_FAIL: ['Ping failed', 'warn'], ACK: ['Release ACK', 'info'], END: ['Game end', 'info'],
  LINKED: ['Link change', 'info'], REGISTERED: ['Registered', 'info'], MESSAGE: ['Message', 'mute'], COMMAND: ['Command', 'info'],
  LOG_FATAL: ['Crash', 'bad'], LOG_ERROR: ['Error', 'bad'], LOG_WARN: ['Warning', 'warn'], LOG_INFO: ['Info', 'mute'], LOG_DEBUG: ['Debug', 'mute'],
};
const dur = (ms: number) => {
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};
const time = (t: number) => new Date(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });

export default function DeviceLogsPage() {
  const { billiards, now, companyFilter, user } = useStore();
  const co = companyFilter && companyFilter !== 'ALL' ? `&companyId=${companyFilter}` : '';
  const [hours, setHours] = useState(24);
  const [type, setType] = useState('');
  const [device, setDevice] = useState('');
  const [health, setHealth] = useState<Health[]>([]);
  const [rows, setRows] = useState<LogRow[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (DATA_SOURCE === 'local') { setLoading(false); return; }
    try {
      const q = `hours=${hours}${type ? `&type=${type}` : ''}${device ? `&billiardId=${device}` : ''}&limit=1000${co}`;
      const [h, l] = await Promise.all([
        api.get<Health[]>(`/device-logs/overview?hours=${hours}${co}`),
        api.get<LogRow[]>(`/device-logs?${q}`),
      ]);
      setHealth(h); setRows(l); setErr(null);
    } catch (e) { setErr((e as Error).message); }
    setLoading(false);
  }, [hours, type, device, co]);

  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const names = useMemo(() => Object.fromEntries(billiards.map((b) => [b.id, b.name])), [billiards]);
  const selected = device ? billiards.find((b) => b.id === device) : undefined;
  const totals = useMemo(() => ({
    online: health.filter((h) => h.status !== 'OFFLINE').length,
    drops: health.reduce((s, h) => s + h.disconnects, 0),
    unstable: health.filter((h) => h.disconnects >= 3 || h.uptimePct < 98).length,
  }), [health]);

  const exportCsv = () => {
    const lines = [['time', 'table', 'type', 'message', 'rssi', 'details'].join(',')].concat(rows.map((r) =>
      [new Date(r.at).toISOString(), names[r.billiardId] ?? r.billiardId, r.type, r.message ?? '', r.rssi ?? '', r.details ?? '']
        .map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
    a.download = `device_logs_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
  };

  return (
    <div className="dbg-page">
      <header className="page-head">
        <div>
          <h1>Device logs</h1>
          <p className="faint">Connection health and events for every table controller.</p>
        </div>
        <div className="dbg-actions">
          <div className="seg dbg-seg">
            {RANGES.map((r) => <button key={r.h} id={`devlogs-range-${r.l}`} className={hours === r.h ? 'active' : ''} onClick={() => setHours(r.h)}>{r.l}</button>)}
          </div>
          <button className="btn sm" id="devlogs-export" onClick={exportCsv} disabled={!rows.length}><Icon name="download" size={13} /> CSV</button>
        </div>
      </header>

      {DATA_SOURCE === 'local' && <div className="dbg-verdict warn">Device logs need the live backend.</div>}
      {err && <div className="dbg-verdict bad">{err}</div>}

      <div className="dbg-kpis">
        <div className="dbg-kpi"><span>Controllers</span><b>{health.length}</b><i>reporting</i></div>
        <div className="dbg-kpi"><span>Online now</span><b className={totals.online === health.length ? 'ok' : 'warn'}>{totals.online}/{health.length}</b><i>live</i></div>
        <div className="dbg-kpi"><span>Disconnects</span><b className={totals.drops ? 'bad' : 'ok'}>{totals.drops}</b><i>all tables · {RANGES.find((r) => r.h === hours)?.l}</i></div>
        <div className="dbg-kpi"><span>Unstable</span><b className={totals.unstable ? 'warn' : 'ok'}>{totals.unstable}</b><i>≥3 drops or &lt;98% up</i></div>
      </div>

      {user?.role === 'SUPER_ADMIN' && <RegisteredDevices />}

      <section className="card card-pad dbg">
        <div className="dbg-label">Hardware health <span className="faint">· worst first · click a row to debug</span></div>
        <div className="dbg-table-wrap">
          <table className="dbg-table">
            <thead>
              <tr><th>Table</th><th>Controller</th><th>Status</th><th>Uptime</th><th>Drops</th><th>Longest outage</th><th>Signal</th><th>Last reset</th><th>Reconnects / Wi-Fi drops</th><th>Last seen</th></tr>
            </thead>
            <tbody>
              {loading && <tr><td colSpan={10} className="faint dbg-empty">Loading…</td></tr>}
              {!loading && health.length === 0 && <tr><td colSpan={10} className="faint dbg-empty">No controllers linked yet.</td></tr>}
              {health.map((h) => (
                <tr key={h.billiardId} className={device === h.billiardId ? 'sel' : ''} onClick={() => setDevice(device === h.billiardId ? '' : h.billiardId)} id={`devlogs-row-${h.billiardId}`}>
                  <td><b>{h.billiardName}</b>{h.companyName && <div className="faint">{h.companyName}</div>}</td>
                  <td className="mono">{h.deviceId ?? '—'}{h.firmware && <div className="faint">{h.firmware}</div>}</td>
                  <td><span className={`dbg-pill ${h.status === 'OFFLINE' ? 'bad' : 'ok'}`}>{h.status === 'OFFLINE' ? 'Offline' : 'Online'}</span></td>
                  <td className={`mono ${h.uptimePct >= 99 ? 'ok' : h.uptimePct >= 95 ? 'warn' : 'bad'}`}>{h.uptimePct}%</td>
                  <td className={`mono ${h.disconnects ? 'bad' : 'ok'}`}>{h.disconnects}</td>
                  <td className="mono">{h.longestOutageMs ? dur(h.longestOutageMs) : '—'}</td>
                  <td className={`mono ${h.avgRssi == null ? '' : h.avgRssi >= -70 ? 'ok' : h.avgRssi >= -78 ? 'warn' : 'bad'}`}>{h.avgRssi ?? h.rssi ?? '—'}{(h.avgRssi ?? h.rssi) != null && ' dBm'}</td>
                  <td className={h.lastReset === 'brownout' || h.lastReset === 'wdt' ? 'bad' : ''}>{h.lastReset ?? '—'}</td>
                  <td className="mono">{h.reconnects ?? '—'} / {h.wifiDrops ?? '—'}</td>
                  <td className="faint">{h.lastSeen ? `${dur(Math.max(0, now - h.lastSeen))} ago` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {selected && (
        <div className="dbg-selected">
          <div className="dbg-log-head">
            <div className="dbg-label">Debugging {selected.name}</div>
            <div className="dbg-actions">
              <Link className="btn sm" href={`/billiards/${selected.id}`} id="devlogs-open-table"><Icon name="table" size={13} /> Open table</Link>
              <button className="btn sm" onClick={() => setDevice('')} id="devlogs-clear"><Icon name="x" size={13} /> Close</button>
            </div>
          </div>
          <DeviceDebugPanel b={selected} />
        </div>
      )}

      <section className="card card-pad dbg">
        <div className="dbg-log-head">
          <div className="dbg-label">All events <span className="faint">({rows.length}{!type ? ', heartbeats hidden' : ''})</span></div>
          <div className="dbg-actions">
            <select id="devlogs-device" className="input sm" value={device} onChange={(e) => setDevice(e.target.value)}>
              <option value="">All tables</option>
              {health.map((h) => <option key={h.billiardId} value={h.billiardId}>{h.billiardName}</option>)}
            </select>
            <select id="devlogs-type" className="input sm" value={type} onChange={(e) => setType(e.target.value)}>
              <option value="">All events</option>
              {Object.entries(TONE).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </div>
        </div>
        <div className="dbg-log">
          {rows.length === 0 && <div className="faint dbg-empty">No events in this range.</div>}
          {rows.map((r) => {
            const [label, tone] = TONE[r.type] ?? [r.type, 'mute'];
            return (
              <div key={r.id} className={`dbg-row dbg-row-fleet ${tone}`}>
                <span className="dbg-time mono">{time(r.at)}</span>
                <Link href={`/billiards/${r.billiardId}`} className="dbg-table-name" onClick={(e) => e.stopPropagation()}>{names[r.billiardId] ?? `#${r.billiardId}`}</Link>
                <span className={`dbg-pill ${tone}`}>{label}</span>
                <span className="dbg-msg">{r.message}{r.rssi != null ? <span className="faint"> · {r.rssi} dBm</span> : null}</span>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
