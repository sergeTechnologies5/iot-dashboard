'use client';

import { useCallback, useEffect, useState } from 'react';
import { api, DATA_SOURCE } from '@/lib/api';
import { useStore } from '@/context/Store';
import { Icon } from '@/components/Icon';
import { useConfirm } from '@/components/overlays';

type FwFile = { name: string; size: number; sha256: string };
type Release = { version: string; notes: string | null; createdAt: number | null; files: FwFile[] };

const kb = (n: number) => (n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`);

/** Super Admin: upload CueTrack firmware bundles (.mpy files) for OTA updates. */
export default function FirmwarePage() {
  const { user } = useStore();
  const [rels, setRels] = useState<Release[]>([]);
  const [version, setVersion] = useState('');
  const [notes, setNotes] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const isSuper = user?.role === 'SUPER_ADMIN';
  const [ask, confirmEl] = useConfirm();

  const load = useCallback(async () => {
    if (DATA_SOURCE === 'local' || !isSuper) return;
    try { setRels(await api.get<Release[]>('/firmware')); } catch (e) { setMsg((e as Error).message); }
  }, [isSuper]);
  useEffect(() => { load(); }, [load]);

  const upload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!version.trim() || !files.length) return;
    const fd = new FormData();
    fd.append('version', version.trim());
    fd.append('notes', notes);
    files.forEach((f) => fd.append('files', f, f.name));
    setBusy(true); setMsg(null);
    try {
      await api.upload<Release>('/firmware', fd);
      setMsg(`Release ${version.trim()} uploaded.`);
      setVersion(''); setNotes(''); setFiles([]);
      const inp = document.getElementById('fw-files') as HTMLInputElement | null;
      if (inp) inp.value = '';
      await load();
    } catch (err) { setMsg((err as Error).message); }
    setBusy(false);
  };

  const remove = async (v: string) => {
    if (!(await ask({ title: 'Delete firmware', body: <>Delete release <b className="mono">{v}</b> and all its files? Controllers already running it are not affected.</>, confirmLabel: 'Delete', danger: true }))) return;
    setMsg(null);
    try { await api.del(`/firmware/${encodeURIComponent(v)}`); await load(); } catch (e) { setMsg((e as Error).message); }
  };

  return (
    <div className="dbg-page">
      {confirmEl}
      <header className="page-head">
        <div>
          <h1>Firmware</h1>
          <p className="faint">Upload CueTrack firmware bundles. Controllers download only files whose SHA-256 changed.</p>
        </div>
      </header>
      {!isSuper ? <div className="dbg-verdict warn">Only Super Admins can manage firmware.</div> : (
        <>
          <section className="card card-pad dbg">
            <div className="dbg-label">New release</div>
            <form onSubmit={upload} className="dbg-actions" style={{ flexWrap: 'wrap', gap: 8, marginTop: 8 }}>
              <input id="fw-version" className="input sm" placeholder="Version e.g. 2.5.1" value={version} onChange={(e) => setVersion(e.target.value)} required />
              <input id="fw-notes" className="input sm" placeholder="Notes" value={notes} onChange={(e) => setNotes(e.target.value)} style={{ minWidth: 240 }} />
              <input id="fw-files" type="file" accept=".mpy,.py" multiple onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
              <button id="fw-upload" className="btn sm" type="submit" disabled={busy || !version.trim() || !files.length}>
                <Icon name="plus" size={13} /> {busy ? 'Uploading…' : 'Upload'}
              </button>
            </form>
            {files.length > 0 && <div className="faint" style={{ marginTop: 6 }}>{files.map((f) => `${f.name} (${kb(f.size)})`).join(', ')}</div>}
            {msg && <div className="dbg-verdict" style={{ marginTop: 8 }}>{msg}</div>}
          </section>

          <section className="card card-pad dbg">
            <div className="dbg-label">Releases</div>
            <div className="dbg-table-wrap">
              <table className="dbg-table">
                <thead><tr><th>Version</th><th>Files</th><th>Total</th><th>Notes</th><th>Uploaded</th><th></th></tr></thead>
                <tbody>
                  {rels.length === 0 && <tr><td colSpan={6} className="faint dbg-empty">No firmware uploaded yet.</td></tr>}
                  {rels.map((r) => (
                    <tr key={r.version}>
                      <td className="mono"><b>{r.version}</b></td>
                      <td>{r.files.map((f) => (
                        <div key={f.name} className="mono">{f.name} <span className="faint">{kb(f.size)} · {f.sha256.slice(0, 10)}</span></div>
                      ))}</td>
                      <td className="mono">{kb(r.files.reduce((s, f) => s + f.size, 0))}</td>
                      <td>{r.notes || <span className="faint">—</span>}</td>
                      <td className="faint">{r.createdAt ? new Date(r.createdAt).toLocaleString() : '—'}</td>
                      <td><button className="btn sm" id={`fw-del-${r.version}`} onClick={() => remove(r.version)}><Icon name="trash" size={13} /> Delete</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
