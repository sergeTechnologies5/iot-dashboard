'use client';

import { useCallback, useEffect, useState } from 'react';
import { api, DATA_SOURCE } from '@/lib/api';
import { useStore } from '@/context/Store';
import { Icon } from '@/components/Icon';
import { useConfirm } from '@/components/overlays';

type Dev = {
  deviceId: string; firmware: string | null; ip: string | null; mac: string | null; rssi: number | null;
  registeredAt: number; lastSeen: number | null; registerCount: number;
  billiardId: string | null; billiardName: string | null; companyName: string | null;
  board: string | null;
};

const ago = (t: number | null, now: number) => {
  if (!t) return '—';
  const s = Math.max(0, Math.round((now - t) / 1000));
  return s < 60 ? `${s}s ago` : s < 3600 ? `${Math.floor(s / 60)}m ago` : s < 86400 ? `${Math.floor(s / 3600)}h ago` : `${Math.floor(s / 86400)}d ago`;
};

/** Super Admin: boards that registered themselves; assign each to a table. */
export function RegisteredDevices() {
  const { billiards, linkDevice, now } = useStore();
  const [devs, setDevs] = useState<Dev[]>([]);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [versions, setVersions] = useState<string[]>([]);
  const [fwPick, setFwPick] = useState<Record<string, string>>({});
  const [ask, confirmEl] = useConfirm();
  useEffect(() => {
    if (DATA_SOURCE === 'local') return;
    api.get<{ version: string }[]>('/firmware').then((r) => setVersions(r.map((x) => x.version))).catch(() => {});
  }, []);
  const isOnline = (d: Dev) => {
    const b = d.billiardId ? billiards.find((x) => String(x.id) === String(d.billiardId)) : undefined;
    if (b) return b.status !== 'OFFLINE';                    // live table status (same as the header badge)
    return d.lastSeen != null && now - d.lastSeen < 45_000;  // unlinked: backend marks offline after 45 s
  };
  const updateFw = async (d: Dev) => {
    if (!isOnline(d)) { setMsg(`${d.deviceId} is offline: firmware can only be pushed to an online device.`); return; }
    const v = fwPick[d.deviceId] ?? versions[0];
    if (!v || !(await ask({
      title: 'Update firmware',
      body: <>Push firmware <b className="mono">{v}</b> to <b className="mono">{d.deviceId}</b>{d.billiardName ? <> ({d.billiardName})</> : null}?<br />The controller downloads only the changed files, then reboots. It refuses while a game is in progress.</>,
      confirmLabel: 'Update firmware',
    }))) return;
    setBusy(d.deviceId); setMsg(null);
    try { await api.post(`/devices/${encodeURIComponent(d.deviceId)}/ota`, { version: v }); setMsg(`Updating ${d.deviceId} to ${v}… (progress on Device logs)`); }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };

  const load = useCallback(async () => {
    if (DATA_SOURCE === 'local') return;
    try { setDevs(await api.get<Dev[]>('/devices')); } catch (e) { setMsg((e as Error).message); }
  }, []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const freeTables = billiards.filter((b) => !b.deviceId);
  const assign = async (d: Dev) => {
    const bid = pick[d.deviceId];
    if (!bid) return;
    setBusy(d.deviceId); setMsg(null);
    if (await linkDevice(bid, d.deviceId, setMsg)) { setMsg(`${d.deviceId} assigned.`); await load(); }
    setBusy(null);
  };
  const unassign = async (d: Dev) => {
    if (!d.billiardId || !(await ask({ title: 'Unlink controller', body: <>Unlink <b className="mono">{d.deviceId}</b> from <b>{d.billiardName}</b>? The table stops taking payments until a controller is assigned.</>, confirmLabel: 'Unlink', danger: true }))) return;
    setBusy(d.deviceId);
    if (await linkDevice(d.billiardId, '', setMsg)) await load();
    setBusy(null);
  };
  const act = async (d: Dev, kind: 'forget' | 'reregister') => {
    if (kind === 'forget' && !(await ask({ title: 'Remove controller', body: <>Remove <b className="mono">{d.deviceId}</b> from the registry?</>, confirmLabel: 'Remove', danger: true }))) return;
    setBusy(d.deviceId); setMsg(null);
    try {
      if (kind === 'forget') await api.del(`/devices/${d.deviceId}`);
      else { await api.post(`/devices/${d.deviceId}/reregister`); setMsg(`Asked ${d.deviceId} to register again.`); }
      await load();
    } catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };

  const unassigned = devs.filter((d) => !d.billiardId).length;
  const onlineCount = devs.filter(isOnline).length;
  const [filter, setFilter] = useState<'all' | 'online' | 'offline'>('all');
  const shown = devs
    .filter((d) => filter === 'all' || (filter === 'online') === isOnline(d))
    .sort((a, b) => Number(isOnline(b)) - Number(isOnline(a)));

  type CleanupItem = { deviceId: string; action: 'DELETE_UNREGISTERED' | 'UNLINK_FROM_TABLE'; billiardId: string | null; billiardName: string | null };
  const [preview, setPreview] = useState<CleanupItem[] | null>(null);
  const cleanup = async (apply: boolean) => {
    setBusy('cleanup'); setMsg(null);
    try {
      const r = await api.post<CleanupItem[]>(`/devices/cleanup?dryRun=${!apply}`);
      if (apply) { setPreview(null); setMsg(`Cleaned up ${r.length} unregistered controller${r.length === 1 ? '' : 's'}.`); await load(); }
      else if (!r.length) setMsg('Nothing to clean: every linked controller is properly registered.');
      else setPreview(r);
    } catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };

  return (
    <section className="card card-pad dbg" id="registered-devices">
      {confirmEl}
      <div className="dbg-log-head">
        <div className="dbg-label">Registered controllers <span className="faint">({devs.length} · <span className="ok">{onlineCount} online</span> · <span className="bad">{devs.length - onlineCount} offline</span>{unassigned ? ` · ${unassigned} waiting for a table` : ''})</span></div>
        <div className="dbg-actions">
          <select className="input sm" id="regdev-filter" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}>
            <option value="all">All devices</option>
            <option value="online">Online only</option>
            <option value="offline">Offline only</option>
          </select>
          <button className="btn sm danger" id="regdev-cleanup" disabled={busy === 'cleanup'} onClick={() => cleanup(false)}><Icon name="trash" size={13} /> Clean up unregistered</button>
          <button className="btn sm" id="regdev-refresh" onClick={load}><Icon name="undo" size={13} /> Refresh</button>
        </div>
      </div>
      {unassigned > 0 && <div className="dbg-verdict warn"><Icon name="bolt" size={14} /> New controller{unassigned > 1 ? 's' : ''} registered. Assign {unassigned > 1 ? 'them' : 'it'} to a table to start taking payments.</div>}
      {msg && <div className="faint">{msg}</div>}
      {preview && (
        <div className="dbg-verdict bad" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
          <b>These controllers never registered and will be cleaned up:</b>
          <ul style={{ margin: '6px 0 8px 18px' }}>
            {preview.map((p) => (
              <li key={p.deviceId + p.action}>
                <span className="mono">{p.deviceId}</span> · {p.action === 'UNLINK_FROM_TABLE' ? <>unlinked from <b>{p.billiardName}</b> (the table goes unlinked until you assign a registered board)</> : 'removed from the list'}
              </li>
            ))}
          </ul>
          <div className="dbg-actions">
            <button className="btn sm danger" id="regdev-cleanup-confirm" disabled={busy === 'cleanup'} onClick={() => cleanup(true)}>Clean up {preview.length}</button>
            <button className="btn sm" onClick={() => setPreview(null)}>Cancel</button>
          </div>
        </div>
      )}
      <div className="dbg-table-wrap">
        <table className="dbg-table">
          <thead><tr><th>Device id</th><th>Firmware</th><th>Network</th><th>Registered</th><th>Last seen</th><th>Table</th><th /></tr></thead>
          <tbody>
            {devs.length === 0 && <tr><td colSpan={7} className="faint dbg-empty">No controller has registered yet. Power on a board with firmware v2.4+.</td></tr>}
            {shown.map((d) => {
              const online = isOnline(d);
              return (
                <tr key={d.deviceId} className={d.billiardId ? '' : 'sel'} style={{ cursor: 'default' }}>
                  <td><span className={`pres-dot ${online ? 'online' : 'offline'}`} style={{ width: 8, height: 8, display: 'inline-block', marginRight: 6 }} /><b className="mono">{d.deviceId}</b>{d.registerCount === 0 ? <div className="bad" style={{ fontSize: 11 }}>not registered</div> : d.registerCount > 1 && <div className="faint">registered {d.registerCount}×</div>}</td>
                  <td className="mono">{d.firmware ?? '—'}{d.board && <span className="pill pill-brass" style={{ marginLeft: 6, fontSize: 10 }} title="Board type">{d.board.toUpperCase()}</span>}</td>
                  <td className="mono">{d.ip ?? '—'}{d.rssi != null && <div className="faint">{d.rssi} dBm</div>}</td>
                  <td className="faint">{new Date(d.registeredAt).toLocaleString()}</td>
                  <td className="faint"><span className={online ? 'ok' : 'bad'}>{online ? 'Online' : 'Offline'}</span><div>{ago(d.lastSeen, now)}</div></td>
                  <td>
                    {d.billiardId ? (
                      <><b>{d.billiardName}</b>{d.companyName && <div className="faint">{d.companyName}</div>}</>
                    ) : (
                      <div className="dbg-actions">
                        <select className="input sm" id={`regdev-pick-${d.deviceId}`} value={pick[d.deviceId] ?? ''} onChange={(e) => setPick({ ...pick, [d.deviceId]: e.target.value })}>
                          <option value="">Choose table…</option>
                          {freeTables.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
                        </select>
                        <button className="btn sm primary" id={`regdev-assign-${d.deviceId}`} disabled={!pick[d.deviceId] || busy === d.deviceId} onClick={() => assign(d)}>Assign</button>
                      </div>
                    )}
                  </td>
                  <td>
                    <div className="dbg-actions">
                      {versions.length > 0 && (
                        <>
                          <select className="input sm" id={`regdev-fw-${d.deviceId}`} disabled={!online} value={fwPick[d.deviceId] ?? versions[0]} onChange={(e) => setFwPick({ ...fwPick, [d.deviceId]: e.target.value })}>
                            {versions.map((v) => <option key={v} value={v}>{v}</option>)}
                          </select>
                          <button className="btn sm" id={`regdev-ota-${d.deviceId}`} disabled={!online || busy === d.deviceId} onClick={() => updateFw(d)} title={online ? 'Push firmware over the air' : 'Device is offline: OTA needs an online device'}><Icon name="download" size={13} /> Update firmware</button>
                        </>
                      )}
                      {d.billiardId && <button className="btn sm" disabled={busy === d.deviceId} onClick={() => unassign(d)} title="Unlink from table">Unlink</button>}
                      <button className="btn sm" disabled={busy === d.deviceId} onClick={() => act(d, 'reregister')} title="Board clears its flag and registers again">Re-register</button>
                      {!d.billiardId && <button className="btn sm danger" disabled={busy === d.deviceId} onClick={() => act(d, 'forget')}><Icon name="trash" size={13} /></button>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
