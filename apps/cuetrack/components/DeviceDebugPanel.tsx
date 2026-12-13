'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, DATA_SOURCE } from '@/lib/api';
import { useStore } from '@/context/Store';
import { Icon } from '@/components/Icon';
import { useConfirm } from '@/components/overlays';
import type { Billiard } from '@/lib/types';

type LogRow = { id: string; type: string; message: string | null; rssi: number | null; details: string | null; at: number };
type Segment = { from: number; to: number; online: boolean };
type Stats = {
  hours: number; uptimePct: number; disconnects: number; lwtDrops: number; timeoutDrops: number;
  longestOutageMs: number; totalOfflineMs: number; avgRssi: number | null; minRssi: number | null;
  lastHeartbeat: string | null; lastHeartbeatAt: number | null; lastDiag: string | null; lastDiagAt: number | null;
  segments: Segment[]; rssi: { at: number; rssi: number }[];
};

const RANGES = [{ h: 1, l: '1h' }, { h: 6, l: '6h' }, { h: 24, l: '24h' }, { h: 168, l: '7d' }, { h: 720, l: '30d' }];
const TYPES: Record<string, { label: string; tone: string }> = {
  CONNECTED: { label: 'Connected', tone: 'ok' },
  BACK_ONLINE: { label: 'Back online', tone: 'ok' },
  LWT_DISCONNECT: { label: 'Dropped (broker)', tone: 'bad' },
  HEARTBEAT_TIMEOUT: { label: 'Heartbeat timeout', tone: 'bad' },
  DIAG: { label: 'Diagnostics', tone: 'info' },
  HEARTBEAT: { label: 'Heartbeat', tone: 'mute' },
  PING_OK: { label: 'Ping OK', tone: 'ok' },
  PING_FAIL: { label: 'Ping failed', tone: 'warn' },
  ACK: { label: 'Release ACK', tone: 'info' },
  END: { label: 'Game end', tone: 'info' },
  LINKED: { label: 'Link change', tone: 'info' },
  MESSAGE: { label: 'Message', tone: 'mute' },
  COMMAND: { label: 'Command', tone: 'info' },
  REGISTERED: { label: 'Registered', tone: 'info' },
  LOG_FATAL: { label: 'Crash', tone: 'bad' },
  LOG_ERROR: { label: 'Error', tone: 'bad' },
  LOG_WARN: { label: 'Warning', tone: 'warn' },
  LOG_INFO: { label: 'Info', tone: 'mute' },
  LOG_DEBUG: { label: 'Debug', tone: 'mute' },
};

const dur = (ms: number) => {
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
};
const time = (t: number) => new Date(t).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
const parse = (j: string | null): Record<string, unknown> | null => { try { return j ? JSON.parse(j) : null; } catch { return null; } };
const signal = (r: number | null | undefined) =>
  r == null ? { l: '—', t: 'mute' } : r >= -60 ? { l: 'Excellent', t: 'ok' } : r >= -70 ? { l: 'Good', t: 'ok' } : r >= -78 ? { l: 'Weak', t: 'warn' } : { l: 'Very weak', t: 'bad' };

/** Explains the most likely cause from the numbers, in plain language. */
function verdict(s: Stats): { tone: string; text: string } {
  const hb = parse(s.lastHeartbeat);
  const rst = String(hb?.rst ?? parse(s.lastDiag)?.rst ?? '');
  if (rst === 'brownout') return { tone: 'bad', text: 'Last reboot was a brownout: the power supply dips (often when the servo moves). Use a separate 5 V supply for the servo or add a 470–1000 µF capacitor.' };
  if (rst === 'wdt') return { tone: 'bad', text: 'The watchdog rebooted the board because it hung. Check the time of the reboot against the log below.' };
  if (s.disconnects === 0) return { tone: 'ok', text: `Stable: no disconnects in the last ${s.hours >= 24 ? s.hours / 24 + ' day(s)' : s.hours + 'h'}.` };
  if ((s.minRssi ?? 0) < -78 || (s.avgRssi ?? 0) < -75) return { tone: 'warn', text: 'Weak Wi-Fi signal. Move the router closer, add a repeater, or use an external antenna.' };
  if (Number(hb?.wd ?? 0) > 0) return { tone: 'warn', text: 'Wi-Fi itself is dropping (Wi-Fi drop counter is rising). Check the router and interference.' };
  if (s.lwtDrops >= s.timeoutDrops) return { tone: 'warn', text: 'Wi-Fi stays up but the internet path stalls (broker timed the device out). Usually the 4G router / ISP: try another SIM/router or a wired link.' };
  return { tone: 'warn', text: 'Heartbeats stop arriving without a clean drop: the device may be freezing or the link is very lossy.' };
}

export function DeviceDebugPanel({ b }: { b: Billiard }) {
  const { now, user } = useStore();
  const [busy, setBusy] = useState<string | null>(null);
  const [cmdMsg, setCmdMsg] = useState<string | null>(null);
  const [hours, setHours] = useState(24);
  const [type, setType] = useState('');
  const [hideHb, setHideHb] = useState(true);
  const [stats, setStats] = useState<Stats | null>(null);
  const [rows, setRows] = useState<LogRow[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [ask, confirmEl] = useConfirm();

  const load = useCallback(async () => {
    if (DATA_SOURCE === 'local') return;
    try {
      const [s, l] = await Promise.all([
        api.get<Stats>(`/billiards/${b.id}/device-logs/stats?hours=${hours}`),
        api.get<LogRow[]>(`/billiards/${b.id}/device-logs?hours=${hours}&limit=500${type ? `&type=${type}` : ''}`),
      ]);
      setStats(s); setRows(l); setErr(null);
    } catch (e) { setErr((e as Error).message); }
  }, [b.id, hours, type]);

  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);
  // refresh right away on a connect/drop (presence updates come over the live socket)
  useEffect(() => { load(); }, [b.status, load]);

  const send = async (command: string) => {
    if (command === 'REBOOT' && !(await ask({
      title: 'Reboot controller',
      body: <>Reboot the controller of <b>{b.name}</b>{b.deviceId ? <> (<span className="mono">{b.deviceId}</span>)</> : null}?<br />It goes offline for about 20 seconds. A game in progress keeps its state on the server.</>,
      confirmLabel: 'Reboot',
      danger: true,
    }))) return;
    setBusy(command); setCmdMsg(null);
    try {
      await api.post(`/billiards/${b.id}/device-command`, { command });
      setCmdMsg(`${command} sent. Replies appear in the log within a few seconds.`);
      setTimeout(load, 3000);
    } catch (e) { setCmdMsg((e as Error).message); }
    setBusy(null);
  };

  const shown = useMemo(() => rows.filter((r) => !(hideHb && !type && r.type === 'HEARTBEAT')), [rows, hideHb, type]);
  const hb = parse(stats?.lastHeartbeat ?? null);
  const sig = signal(stats?.avgRssi);

  const exportCsv = () => {
    const lines = [['time', 'type', 'message', 'rssi', 'details'].join(',')]
      .concat(rows.map((r) => [new Date(r.at).toISOString(), r.type, r.message ?? '', r.rssi ?? '', r.details ?? ''].map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')));
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/csv' }));
    a.download = `${b.name.replace(/\s+/g, '_')}_device_log.csv`;
    a.click();
  };

  if (DATA_SOURCE === 'local') return null;
  const w0 = stats ? stats.segments[0]?.from ?? 0 : 0;
  const w1 = stats ? stats.segments[stats.segments.length - 1]?.to ?? 1 : 1;
  const v = stats ? verdict(stats) : null;

  return (
    <section className="card card-pad dbg" id={`device-debug-${b.id}`}>
      {confirmEl}
      <div className="dbg-head">
        <div>
          <h3><Icon name="cpu" size={16} /> Hardware debug</h3>
          <p className="faint">{b.deviceId ? <>Controller <b className="mono">{b.deviceId}</b>{b.firmware ? <> · firmware <b className="mono">{b.firmware}</b></> : null}</> : 'No controller linked'}</p>
        </div>
        <div className="dbg-actions">
          <div className="seg">
            {RANGES.map((r) => (
              <button key={r.h} id={`dbg-range-${r.l}`} className={hours === r.h ? 'active' : ''} onClick={() => setHours(r.h)}>{r.l}</button>
            ))}
          </div>
          <button className="btn sm" id="dbg-refresh" onClick={load}><Icon name="undo" size={13} /> Refresh</button>
          <button className="btn sm" id="dbg-export" onClick={exportCsv} disabled={!rows.length}><Icon name="download" size={13} /> CSV</button>
        </div>
      </div>

      {err && <div className="dbg-verdict bad">{err}</div>}

      {user?.role === 'SUPER_ADMIN' && b.deviceId && (
        <div className="dbg-cmds">
          <span className="dbg-label">Remote debug</span>
          <button className="btn sm" id="dbg-cmd-dumplog" disabled={!!busy} onClick={() => send('DUMPLOG')}><Icon name="download" size={13} /> Fetch stored errors</button>
          <select className="input sm" id="dbg-cmd-level" disabled={!!busy} defaultValue="" onChange={(e) => { if (e.target.value) send(`LOGLEVEL:${e.target.value}`); e.target.value = ''; }}>
            <option value="">Log level…</option>
            <option value="D">Debug (verbose)</option>
            <option value="I">Info (default)</option>
            <option value="W">Warnings</option>
            <option value="E">Errors only</option>
          </select>
          <button className="btn sm danger" id="dbg-cmd-reboot" disabled={!!busy} onClick={() => send('REBOOT')}><Icon name="bolt" size={13} /> Reboot controller</button>
          {cmdMsg && <span className="faint">{cmdMsg}</span>}
        </div>
      )}

      {stats && (
        <>
          {v && <div className={`dbg-verdict ${v.tone}`}><Icon name={v.tone === 'ok' ? 'check' : 'bolt'} size={14} /> {v.text}</div>}

          <div className="dbg-kpis">
            <div className="dbg-kpi"><span>Uptime</span><b className={stats.uptimePct >= 99 ? 'ok' : stats.uptimePct >= 95 ? 'warn' : 'bad'}>{stats.uptimePct}%</b><i>{dur(stats.totalOfflineMs)} offline</i></div>
            <div className="dbg-kpi"><span>Disconnects</span><b className={stats.disconnects ? 'bad' : 'ok'}>{stats.disconnects}</b><i>{stats.lwtDrops} broker · {stats.timeoutDrops} timeout</i></div>
            <div className="dbg-kpi"><span>Longest outage</span><b>{stats.longestOutageMs ? dur(stats.longestOutageMs) : '—'}</b><i>in range</i></div>
            <div className="dbg-kpi"><span>Signal</span><b className={sig.t}>{stats.avgRssi ?? '—'}{stats.avgRssi != null && <small> dBm</small>}</b><i>{sig.l}{stats.minRssi != null ? ` · worst ${stats.minRssi}` : ''}</i></div>
          </div>

          <div className="dbg-label">Connection timeline</div>
          <div className="dbg-timeline" role="img" aria-label="Online and offline periods">
            {stats.segments.map((s, i) => (
              <span key={i} className={s.online ? 'on' : 'off'} style={{ left: `${((s.from - w0) / (w1 - w0)) * 100}%`, width: `${Math.max(0.3, ((s.to - s.from) / (w1 - w0)) * 100)}%` }}
                title={`${s.online ? 'Online' : 'Offline'} · ${time(s.from)} → ${time(s.to)} (${dur(s.to - s.from)})`} />
            ))}
          </div>
          <div className="dbg-axis"><span>{time(w0)}</span><span>now</span></div>

          {stats.rssi.length > 1 && (() => {
            const lo = Math.min(-95, ...stats.rssi.map((p) => p.rssi)), hi = Math.max(-40, ...stats.rssi.map((p) => p.rssi));
            const pts = stats.rssi.map((p) => `${((p.at - w0) / (w1 - w0)) * 100},${((hi - p.rssi) / (hi - lo)) * 40}`).join(' ');
            const weak = ((hi - -75) / (hi - lo)) * 40;
            return (
              <>
                <div className="dbg-label">Wi-Fi signal (dBm)</div>
                <svg className="dbg-rssi" viewBox="0 0 100 40" preserveAspectRatio="none">
                  <rect x="0" y={weak} width="100" height={40 - weak} className="weak" />
                  <polyline points={pts} vectorEffect="non-scaling-stroke" />
                </svg>
                <div className="dbg-axis"><span>{hi} dBm</span><span className="faint">shaded = weak (below -75)</span><span>{lo} dBm</span></div>
              </>
            );
          })()}

          <div className="dbg-label">Latest device report {stats.lastHeartbeatAt && <span className="faint">· {time(stats.lastHeartbeatAt)}</span>}</div>
          <div className="dbg-diag">
            {[
              ['Uptime', hb?.up != null ? dur(Number(hb.up) * 1000) : '—'],
              ['Last reset', String(hb?.rst ?? '—')],
              ['MQTT reconnects', String(hb?.rc ?? '—')],
              ['Wi-Fi drops', String(hb?.wd ?? '—')],
              ['Free memory', hb?.heap != null ? `${Math.round(Number(hb.heap) / 1024)} KB` : '—'],
              ['Last seen', b.lastSeen ? `${Math.max(0, Math.round((now - b.lastSeen) / 1000))}s ago` : '—'],
            ].map(([k, val]) => <div key={k}><span>{k}</span><b className="mono">{val}</b></div>)}
          </div>
          {!hb?.rc && hb && <p className="faint dbg-note">Older firmware: update the controller (v2.1+) for reset reason, reconnect and memory stats.</p>}
        </>
      )}

      <div className="dbg-log-head">
        <div className="dbg-label">Event log <span className="faint">({shown.length})</span></div>
        <div className="dbg-actions">
          <select id="dbg-type" className="input sm" value={type} onChange={(e) => setType(e.target.value)}>
            <option value="">All events</option>
            {Object.entries(TYPES).map(([k, t]) => <option key={k} value={k}>{t.label}</option>)}
          </select>
          {!type && <label className="dbg-check"><input type="checkbox" checked={hideHb} onChange={(e) => setHideHb(e.target.checked)} /> Hide heartbeats</label>}
        </div>
      </div>
      <div className="dbg-log">
        {shown.length === 0 && <div className="faint dbg-empty">No events in this range yet.</div>}
        {shown.map((r) => {
          const t = TYPES[r.type] ?? { label: r.type, tone: 'mute' };
          return (
            <div key={r.id} className={`dbg-row ${t.tone}`} onClick={() => setOpen(open === r.id ? null : r.id)}>
              <span className="dbg-time mono">{time(r.at)}</span>
              <span className={`dbg-pill ${t.tone}`}>{t.label}</span>
              <span className="dbg-msg">{r.message}{r.rssi != null && r.type !== 'HEARTBEAT' ? <span className="faint"> · {r.rssi} dBm</span> : null}</span>
              {open === r.id && r.details && <pre className="dbg-json mono">{JSON.stringify(parse(r.details) ?? r.details, null, 2)}</pre>}
            </div>
          );
        })}
      </div>
    </section>
  );
}
