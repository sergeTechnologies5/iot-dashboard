'use client';

import { useCallback, useEffect, useState } from 'react';
import { api, DATA_SOURCE } from '@/lib/api';
import { useStore } from '@/context/Store';
import { Icon } from '@/components/Icon';
import { useConfirm } from '@/components/overlays';

type Release = { version: string };
type Dev = { deviceId: string; firmware: string | null; billiardId: string | null; billiardName: string | null; lastSeen: number | null };
type Job = {
  id: number; billiardId: number | null; billiardName: string | null; deviceId: string; version: string; fromVersion: string | null;
  state: 'PENDING' | 'DOWNLOADING' | 'INSTALLING' | 'DONE' | 'FAILED' | 'CANCELLED'; pct: number; error: string | null;
  createdAt: number | null; updatedAt: number | null;
};
const ACTIVE = ['PENDING', 'DOWNLOADING', 'INSTALLING'];
const TONE: Record<string, string> = { DONE: 'ok', FAILED: 'bad', CANCELLED: 'mute', PENDING: 'info', DOWNLOADING: 'info', INSTALLING: 'warn' };

/** Super Admin: OTA firmware updates per table and fleet-wide, with live job progress. */
export function OtaPanel() {
  const { billiards, now } = useStore();
  const [versions, setVersions] = useState<string[]>([]);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [all, setAll] = useState('');
  const [jobs, setJobs] = useState<Job[]>([]);
  const [devs, setDevs] = useState<Dev[]>([]);
  const [dev, setDev] = useState('');
  const [devVer, setDevVer] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [ask, confirmEl] = useConfirm();
  const tables = billiards.filter((b) => b.deviceId);
  const onlineTables = tables.filter((b) => b.status !== 'OFFLINE');
  const devOnline = (d: Dev) => {
    const b = d.billiardId ? billiards.find((x) => String(x.id) === String(d.billiardId)) : undefined;
    if (b) return b.status !== 'OFFLINE';
    return d.lastSeen != null && now - d.lastSeen < 45_000;
  };

  useEffect(() => {
    if (DATA_SOURCE === 'local') return;
    const loadDevs = () => api.get<Dev[]>('/devices').then(setDevs).catch(() => {});
    loadDevs();
    const t = setInterval(loadDevs, 15000);
    api.get<Release[]>('/firmware').then((r) => { setVersions(r.map((x) => x.version)); setAll(r[0]?.version ?? ''); }).catch((e) => setMsg((e as Error).message));
    return () => clearInterval(t);
  }, []);
  const loadJobs = useCallback(async () => {
    if (DATA_SOURCE === 'local') return;
    try { setJobs(await api.get<Job[]>('/ota/jobs')); } catch { /* keep last */ }
  }, []);
  useEffect(() => { loadJobs(); const t = setInterval(loadJobs, 2000); return () => clearInterval(t); }, [loadJobs]);

  const run = async (key: string, fn: () => Promise<unknown>, ok?: string) => {
    setBusy(key); setMsg(null);
    try { await fn(); if (ok) setMsg(ok); await loadJobs(); } catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };
  const NOTE = <>The controller downloads only the changed files, then reboots. It refuses while a game is in progress or the table is locked.</>;
  const update = async (id: string, name: string) => {
    const v = pick[id] ?? versions[0];
    const t = tables.find((b) => b.id === id);
    if (!v || !(await ask({
      title: 'Update firmware',
      body: <>Update <b>{name}</b>{t?.deviceId ? <> (<span className="mono">{t.deviceId}</span>)</> : null} from <b className="mono">{t?.firmware || '?'}</b> to <b className="mono">{v}</b>?<br />{NOTE}</>,
      confirmLabel: 'Update firmware',
    }))) return;
    run(`t-${id}`, () => api.post(`/billiards/${id}/ota`, { version: v }), `Updating ${name} to ${v}…`);
  };
  const pushAll = async () => {
    if (!all || !(await ask({
      title: 'Push firmware to all online tables',
      body: <>Push firmware <b className="mono">{all}</b> to the <b>{onlineTables.length}</b> online table{onlineTables.length === 1 ? '' : 's'}?<br />Offline tables are skipped; tables in a game will refuse (busy).</>,
      confirmLabel: `Push to ${onlineTables.length}`,
    }))) return;
    run('all', async () => {
      const r = await api.post<Job[]>('/ota/rollout', { version: all, billiardIds: onlineTables.map((b) => Number(b.id)) });
      setMsg(`Started ${r.length} update${r.length === 1 ? '' : 's'}.`);
    });
  };
  const updateDevice = async () => {
    const v = devVer || versions[0];
    const d = devs.find((x) => x.deviceId === dev);
    if (!dev || !v || !(await ask({
      title: 'Update firmware',
      body: <>Update <b className="mono">{dev}</b>{d?.billiardName ? <> ({d.billiardName})</> : <> (unlinked)</>} from <b className="mono">{d?.firmware || '?'}</b> to <b className="mono">{v}</b>?<br />{NOTE}</>,
      confirmLabel: 'Update firmware',
    }))) return;
    run('dev', () => api.post(`/devices/${encodeURIComponent(dev)}/ota`, { version: v }), `Updating ${dev} to ${v}…`);
  };
  const cancelJob = async (j: Job) => {
    if (!(await ask({
      title: 'Cancel update',
      body: <>Cancel job <b className="mono">#{j.id}</b> ({j.billiardName ?? j.deviceId} → <span className="mono">{j.version}</span>)?<br />The controller deletes the partial download and keeps its current firmware.{j.state === 'INSTALLING' ? <> It may already be installing; in that case it finishes anyway.</> : null}</>,
      confirmLabel: 'Cancel update',
      danger: true,
    }))) return;
    run(`c-${j.id}`, () => api.post(`/ota/jobs/${j.id}/cancel`));
  };
  const devBusy = (id: string) => jobs.some((j) => j.deviceId === id && ACTIVE.includes(j.state));
  const activeFor = (id: string) => jobs.find((j) => String(j.billiardId) === id && ACTIVE.includes(j.state));

  return (
    <section className="card card-pad dbg" id="ota-panel">
      {confirmEl}
      <div className="dbg-log-head">
        <div className="dbg-label">Firmware updates (OTA)</div>
        <div className="dbg-actions">
          <select id="ota-all-version" className="input sm" value={all} onChange={(e) => setAll(e.target.value)}>
            {versions.length === 0 && <option value="">No firmware</option>}
            {versions.map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
          <button id="ota-push-all" className="btn sm" disabled={!all || busy === 'all' || !onlineTables.length} onClick={pushAll}>
            <Icon name="download" size={13} /> Push to all online ({onlineTables.length})
          </button>
        </div>
      </div>
      {msg && <div className="dbg-verdict">{msg}</div>}
      <div className="dbg-actions" style={{ flexWrap: 'wrap', gap: 8, margin: '8px 0' }}>
        <span className="faint">Any device:</span>
        <select id="ota-device" className="input sm" value={dev} onChange={(e) => setDev(e.target.value)}>
          <option value="">Choose device…</option>
          {[...devs].sort((a, b) => Number(devOnline(b)) - Number(devOnline(a))).map((d) => {
            const on = devOnline(d);
            return <option key={d.deviceId} value={d.deviceId} disabled={!on}>{on ? '●' : '○'} {d.deviceId} · {d.billiardName ?? 'unlinked'} · {d.firmware ?? 'fw ?'}{on ? '' : ' · offline'}</option>;
          })}
        </select>
        <select id="ota-device-version" className="input sm" value={devVer || versions[0] || ''} onChange={(e) => setDevVer(e.target.value)}>
          {versions.map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
        <button id="ota-device-update" className="btn sm" disabled={!dev || !versions.length || busy === 'dev' || devBusy(dev) || !devs.some((d) => d.deviceId === dev && devOnline(d))} onClick={updateDevice}>
          <Icon name="download" size={13} /> Update
        </button>
      </div>
      <div className="dbg-table-wrap">
        <table className="dbg-table">
          <thead><tr><th>Table</th><th>Controller</th><th>Current fw</th><th>Update to</th><th></th></tr></thead>
          <tbody>
            {tables.length === 0 && <tr><td colSpan={5} className="faint dbg-empty">No controllers linked yet.</td></tr>}
            {tables.map((b) => {
              const act = activeFor(b.id);
              const off = b.status === 'OFFLINE';
              return (
                <tr key={b.id}>
                  <td><span className={`pres-dot ${off ? 'offline' : 'online'}`} style={{ width: 8, height: 8, display: 'inline-block', marginRight: 6 }} /><b>{b.name}</b>{off && <div className="bad" style={{ fontSize: 11 }}>offline</div>}</td>
                  <td className="mono">{b.deviceId}</td>
                  <td className="mono">{b.firmware || '—'}</td>
                  <td>
                    <select id={`ota-version-${b.id}`} className="input sm" disabled={off} value={pick[b.id] ?? versions[0] ?? ''} onChange={(e) => setPick({ ...pick, [b.id]: e.target.value })}>
                      {versions.map((v) => <option key={v} value={v}>{v}</option>)}
                    </select>
                  </td>
                  <td>
                    <button id={`ota-update-${b.id}`} className="btn sm" disabled={off || !versions.length || !!act || busy === `t-${b.id}`} title={off ? 'Table is offline: OTA needs an online device' : undefined} onClick={() => update(b.id, b.name)}>
                      <Icon name="download" size={13} /> {act ? act.state.toLowerCase() : off ? 'Offline' : 'Update'}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="dbg-label" style={{ marginTop: 16 }}>Jobs</div>
      <div className="dbg-table-wrap">
        <table className="dbg-table">
          <thead><tr><th>#</th><th>Table</th><th>Version</th><th>State</th><th>Progress</th><th>Error</th><th>Updated</th><th></th></tr></thead>
          <tbody>
            {jobs.length === 0 && <tr><td colSpan={8} className="faint dbg-empty">No OTA jobs yet.</td></tr>}
            {jobs.map((j) => (
              <tr key={j.id}>
                <td className="mono">{j.id}</td>
                <td><b>{j.billiardName ?? j.deviceId}</b>{j.billiardName && j.billiardName !== j.deviceId && <div className="faint mono">{j.deviceId}</div>}</td>
                <td className="mono">{j.fromVersion ?? '?'} → {j.version}</td>
                <td><span className={`dbg-pill ${TONE[j.state] ?? 'mute'}`}>{j.state}</span></td>
                <td style={{ minWidth: 120 }}>
                  <div style={{ background: 'rgba(127,127,127,.2)', borderRadius: 4, height: 6, overflow: 'hidden' }}>
                    <div style={{ width: `${j.pct}%`, height: '100%', background: j.state === 'FAILED' ? 'var(--bad, #e5484d)' : 'var(--brass, #c9a227)', transition: 'width .4s' }} />
                  </div>
                  <span className="faint mono">{j.pct}%</span>
                </td>
                <td className={j.error ? 'bad' : 'faint'}>{j.error ?? '—'}</td>
                <td className="faint">{j.updatedAt ? new Date(j.updatedAt).toLocaleTimeString() : '—'}</td>
                <td>{ACTIVE.includes(j.state) && (
                  <button id={`ota-cancel-${j.id}`} className="btn sm" disabled={busy === `c-${j.id}`} onClick={() => cancelJob(j)}>
                    <Icon name="x" size={13} /> Cancel
                  </button>
                )}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
