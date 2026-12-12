import React, { useEffect, useState } from 'react';
import { api } from './services/api';
import { type AppError, clearDeviceErrors, deviceErrors, onAppError, reportAppError } from './services/errors';
import { formatJalaliDateTime } from './services/date';

/** Banner at the top of the app showing the latest unexpected error. */
export function ErrorToaster() {
  const [err, setErr] = useState<AppError | null>(null);
  useEffect(() => onAppError(setErr), []);
  if (!err) return null;
  return <div className="error-toast" role="alert"><b>خطا:</b> <span>{err.message}</span><button onClick={() => setErr(null)} aria-label="بستن">×</button></div>;
}

/** Keeps a crash in one screen from blanking the whole app. */
export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { reportAppError(error); }
  render() {
    if (!this.state.error) return this.props.children;
    return <div className="panel" style={{ margin: 24 }}><h2>این صفحه با خطا روبه‌رو شد</h2><p>{this.state.error.message}</p>
      <p className="muted">خطا در گزارش خطاها ثبت شد و مدیر سیستم آن را می‌بیند.</p>
      <button className="primary" onClick={() => location.reload()}>بارگذاری دوباره</button></div>;
  }
}

/** Admin list of server and app errors with tracking codes. */
export function ErrorsPanel() {
  const [server, setServer] = useState<any[]>([]); const [local, setLocal] = useState<AppError[]>(deviceErrors()); const [message, setMessage] = useState('');
  async function load() { setLocal(deviceErrors()); try { setServer(await api<any[]>('/admin/errors?limit=200')); setMessage(''); } catch (e: any) { setMessage(e.message); } }
  useEffect(() => { void load(); }, []);
  return <div className="panel"><div className="panel-head"><div><h2>گزارش خطاهای برنامه</h2><p>خطاهای سرور و برنامه کاربران با تاریخ، ساعت و کد پیگیری. کاربر کد پیگیری را می‌بیند و به شما اعلام می‌کند.</p></div>
    <div className="inline-actions"><button className="secondary" onClick={load}>بازخوانی</button><button className="secondary" onClick={() => { clearDeviceErrors(); setLocal([]); }}>پاک کردن خطاهای این دستگاه</button></div></div>
    {message && <p className="muted">{message}</p>}
    <div className="table-wrap" style={{ maxHeight: 360 }}><table><thead><tr><th>تاریخ و ساعت</th><th>منبع</th><th>کد پیگیری</th><th>کاربر</th><th>صفحه</th><th>پیام</th></tr></thead><tbody>
      {server.map(r => <tr key={r.ref}><td>{formatJalaliDateTime(r.at)}</td><td>{r.source === 'server' ? 'سرور' : 'برنامه'}</td><td className="mono">{r.ref}</td><td>{r.user || '—'}</td><td className="mono">{r.path}</td><td title={r.detail}>{r.message}</td></tr>)}
      {local.map((r, i) => <tr key={`l${i}`}><td>{formatJalaliDateTime(r.at)}</td><td>این دستگاه</td><td>—</td><td>—</td><td className="mono">{r.path}</td><td title={r.detail}>{r.message}</td></tr>)}
      {!server.length && !local.length && <tr><td colSpan={6} className="muted">خطایی ثبت نشده است.</td></tr>}
    </tbody></table></div></div>;
}
