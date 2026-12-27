import { useCallback, useEffect, useState } from 'react';
import { api } from './services/api';
import { formatJalaliDateTime } from './services/date';

type ErrorGroup = {
  id: string; source: string; message: string; path: string; occurrence_count: number;
  first_seen_at: string; last_seen_at: string; resolved: boolean; resolved_at?: string | null;
  resolution_note?: string | null; last_ref?: string | null; last_user?: string | null;
  last_device_id?: string | null; last_app_version?: string | null; last_system_info?: string | null;
};
type ErrorEvent = {
  id: string; ref: string; at: string; source: string; message: string; detail?: string;
  path: string; method?: string; status_code?: number; duration_ms?: number;
  user?: string | null; device_id?: string | null; app_version?: string | null;
  system?: string | null; user_agent?: string | null; sync_info?: string | null; context?: string | null;
};
type ErrorDetail = ErrorGroup & { events: ErrorEvent[] };
type SlowRequest = {
  id: string; ref: string; at: string; method?: string | null; path: string;
  status_code?: number | null; duration_ms?: number | null; user?: string | null; context?: string | null;
};
type SlowPath = { method?: string | null; path: string; count: number; max_duration_ms: number; avg_duration_ms: number };
type Slowest = { threshold_ms: number; window_hours?: number | null; total_slow: number; items: SlowRequest[]; by_path: SlowPath[] };
type Diagnosis = { cause: string; steps: string[]; severity: string; group_id?: string };

const SOURCES: Record<string, string> = { server: 'سرور', app: 'برنامه', sync: 'همگام‌سازی', slow: 'درخواست کند' };
const SEVERITY: Record<string, string> = { low: 'کم', medium: 'متوسط', high: 'زیاد' };

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = filename; document.body.appendChild(link); link.click(); link.remove();
  URL.revokeObjectURL(url);
}

export default function ErrorMonitorPage() {
  const [items, setItems] = useState<ErrorGroup[]>([]);
  const [source, setSource] = useState('');
  const [status, setStatus] = useState('open');
  const [query, setQuery] = useState('');
  const [applied, setApplied] = useState({ source: '', status: 'open', q: '' });
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [selected, setSelected] = useState('');
  const [detail, setDetail] = useState<ErrorDetail | null>(null);
  const [busy, setBusy] = useState('');
  const [suggestion, setSuggestion] = useState<Diagnosis | null>(null);
  const [slowest, setSlowest] = useState<Slowest | null>(null);

  const loadSlowest = useCallback(async () => {
    try { setSlowest(await api<Slowest>('/admin/errors/slowest?limit=10')); }
    catch { /* the ranking stays empty when nothing is recorded yet */ }
  }, []);

  const params = useCallback(() => {
    const p = new URLSearchParams();
    if (applied.source) p.set('source', applied.source);
    if (applied.status) p.set('status', applied.status);
    if (applied.q.trim()) p.set('q', applied.q.trim());
    return p;
  }, [applied]);

  const load = useCallback(async () => {
    setLoading(true); setMessage('');
    try {
      const p = params(); p.set('limit', '200');
      setItems(await api<ErrorGroup[]>(`/admin/errors?${p}`));
      void loadSlowest();
    } catch (e: any) { setMessage(e?.message || 'دریافت فهرست خطاها انجام نشد.'); }
    finally { setLoading(false); }
  }, [params, loadSlowest]);
  useEffect(() => { void load(); }, [load]);

  async function openDetail(item: ErrorGroup) {
    if (selected === item.id) { setSelected(''); setDetail(null); setSuggestion(null); return; }
    setSelected(item.id); setSuggestion(null); setBusy(`detail-${item.id}`); setMessage('');
    try { setDetail(await api<ErrorDetail>(`/admin/errors/${item.id}?events_limit=100`)); }
    catch (e: any) { setMessage(e?.message || 'دریافت جزئیات خطا انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function refreshDetail(id: string) {
    if (selected === id) {
      try { setDetail(await api<ErrorDetail>(`/admin/errors/${id}?events_limit=100`)); } catch { /* keep list usable */ }
    }
  }

  async function toggleResolved(item: ErrorGroup) {
    setBusy(`resolve-${item.id}`); setMessage('');
    try {
      await api(`/admin/errors/${item.id}/resolve`, { method: 'POST', body: JSON.stringify({ resolved: !item.resolved }) });
      await load(); await refreshDetail(item.id);
    } catch (e: any) { setMessage(e?.message || 'تغییر وضعیت خطا انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function exportList(format: 'csv' | 'json') {
    setBusy(`export-${format}`); setMessage('');
    try {
      const p = params(); p.set('format', format);
      downloadBlob(await api<Blob>(`/admin/errors/export?${p}`), `Gomrok-Errors.${format}`);
    } catch (e: any) { setMessage(e?.message || 'خروجی خطاها انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function askAi(item: ErrorGroup) {
    setBusy(`ai-${item.id}`); setMessage(''); setSuggestion(null);
    try { setSuggestion(await api<Diagnosis>(`/admin/errors/${item.id}/ai-suggest`, { method: 'POST' })); }
    catch (e: any) { setMessage(e?.message || 'پیشنهاد هوش مصنوعی دریافت نشد.'); }
    finally { setBusy(''); }
  }

  const openCount = items.filter(item => !item.resolved).length;
  const resolvedCount = items.filter(item => item.resolved).length;

  return <section>
    <div className="page-title"><div><h1>دیده‌بان خطا</h1>
      <p>خطاهای سرور، برنامه، همگام‌سازی و درخواست‌های کند در دیتابیس ذخیره و خطاهای تکراری گروه‌بندی می‌شوند.</p></div>
      <div className="inline-actions">
        <button className="secondary" onClick={() => { setApplied({ source, status, q: query }); }} disabled={loading}>{loading ? 'در حال دریافت…' : 'اعمال فیلتر'}</button>
        <button className="secondary" onClick={load} disabled={loading}>بازخوانی</button>
        <button className="secondary" onClick={() => exportList('csv')} disabled={!!busy}>{busy === 'export-csv' ? '…' : 'خروجی CSV'}</button>
        <button className="secondary" onClick={() => exportList('json')} disabled={!!busy}>{busy === 'export-json' ? '…' : 'خروجی JSON'}</button>
      </div></div>
    <div className="panel">
      <div className="panel-head"><div><h2>کندترین درخواست‌ها</h2>
        <p className="muted">درخواست‌های کندتر از {slowest?.threshold_ms ?? '—'} میلی‌ثانیه از دید سرور، مرتب‌شده بر اساس مدت پاسخ.</p></div>
        <button className="secondary" onClick={() => { void loadSlowest(); }}>بازخوانی</button></div>
      {slowest && slowest.items.length ? <div className="table-wrap" style={{ maxHeight: 320 }}>
        <table>
          <thead><tr><th>مدت</th><th>روش</th><th>مسیر</th><th>وضعیت</th><th>کاربر</th><th>زمان</th><th>کد پیگیری</th></tr></thead>
          <tbody>
            {slowest.items.map(item => <tr key={item.id}>
              <td className="mono">{item.duration_ms != null ? `${item.duration_ms} ms` : '—'}</td>
              <td className="mono">{item.method || '—'}</td>
              <td className="mono" title={item.context || ''}>{item.path || '—'}</td>
              <td className="mono">{item.status_code ?? '—'}</td>
              <td>{item.user || '—'}</td>
              <td>{formatJalaliDateTime(item.at)}</td>
              <td className="mono">{item.ref}</td>
            </tr>)}
          </tbody>
        </table></div> : <p className="muted">هنوز درخواست کندی ثبت نشده است.</p>}
    </div>
    <div className="panel">
      <div className="inline-actions" style={{ marginBottom: 12 }}>
        <label>منبع <select value={source} onChange={e => setSource(e.target.value)}>
          <option value="">همه</option>{Object.entries(SOURCES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>وضعیت <select value={status} onChange={e => setStatus(e.target.value)}>
          <option value="all">همه</option><option value="open">باز</option><option value="resolved">رفع‌شده</option>
        </select></label>
        <label>جست‌وجو <input value={query} onChange={e => setQuery(e.target.value)} placeholder="پیام، مسیر، کاربر، دستگاه، کد پیگیری…" onKeyDown={e => { if (e.key === 'Enter') setApplied({ source, status, q: query }); }} /></label>
        <b>{openCount} باز · {resolvedCount} رفع‌شده</b>
      </div>
      {message && <div className="error" role="alert">{message}</div>}
      <div className="table-wrap" style={{ maxHeight: 520 }}>
        <table>
          <thead><tr><th>وضعیت</th><th>منبع</th><th>تکرار</th><th>پیام و مسیر</th><th>کد پیگیری</th><th>کاربر</th><th>دستگاه</th><th>نسخه</th><th>سیستم</th><th>آخرین مشاهده</th><th></th></tr></thead>
          <tbody>
            {items.map(item => <tr key={item.id}>
              <td><span className={`follow-tag ${item.resolved ? 'paid' : 'promised'}`}>{item.resolved ? 'رفع شد' : 'باز'}</span></td>
              <td>{SOURCES[item.source] || item.source}</td>
              <td className="mono">{item.occurrence_count}</td>
              <td title={item.message}><b>{item.message}</b><small className="block-muted mono">{item.path || '—'}</small></td>
              <td className="mono">{item.last_ref || '—'}</td>
              <td>{item.last_user || '—'}</td>
              <td className="mono" title={item.last_device_id || ''}>{item.last_device_id ? item.last_device_id.slice(0, 18) : '—'}</td>
              <td className="mono">{item.last_app_version || '—'}</td>
              <td title={item.last_system_info || ''}>{item.last_system_info ? item.last_system_info.slice(0, 26) : '—'}</td>
              <td>{item.last_seen_at ? formatJalaliDateTime(item.last_seen_at) : '—'}</td>
              <td><div className="inline-actions">
                <button className="small-button" onClick={() => openDetail(item)} disabled={!!busy}>{busy === `detail-${item.id}` ? '…' : selected === item.id ? 'بستن' : 'جزئیات'}</button>
                <button className="small-button" onClick={() => toggleResolved(item)} disabled={!!busy}>{busy === `resolve-${item.id}` ? '…' : item.resolved ? 'بازکردن' : 'رفع شد'}</button>
              </div></td>
            </tr>)}
            {!items.length && !loading && <tr><td colSpan={11} className="muted">خطایی با این فیلترها ثبت نشده است.</td></tr>}
          </tbody>
        </table>
      </div>
    </div>
    {detail && <div className="panel">
      <div className="panel-head"><div><h2>جزئیات خطا: {detail.message}</h2>
        <p>مسیر: <span className="mono">{detail.path || '—'}</span> · {detail.occurrence_count} بار · اولین مشاهده {detail.first_seen_at ? formatJalaliDateTime(detail.first_seen_at) : '—'}</p></div>
        <div className="inline-actions">
          <button className="secondary" onClick={() => askAi(detail)} disabled={!!busy}>{busy === `ai-${detail.id}` ? 'در حال تحلیل…' : 'پیشنهاد راه‌حل با هوش مصنوعی'}</button>
        </div></div>
      <p className="muted">دکمه هوش مصنوعی فقط با کلیک شما متن این خطا را به سرویس پیکربندی‌شده می‌فرستد؛ هیچ کدی خودکار تغییر نمی‌کند.</p>
      {detail.resolved && <p className="muted">این خطا رفع‌شده علامت خورده است{detail.resolution_note ? ` — یادداشت: ${detail.resolution_note}` : ''}.</p>}
      {suggestion && <div className="diag-result"><b>علت احتمالی (شدت: {SEVERITY[suggestion.severity] || suggestion.severity})</b>
        <p>{suggestion.cause}</p><b>مراحل پیشنهادی</b><ol>{suggestion.steps.map((step, index) => <li key={index}>{step}</li>)}</ol></div>}
      <h3>نمونه‌های ثبت‌شده</h3>
      <div className="table-wrap" style={{ maxHeight: 420 }}>
        <table>
          <thead><tr><th>زمان</th><th>کد پیگیری</th><th>کاربر</th><th>دستگاه</th><th>نسخه</th><th>سیستم</th><th>درخواست</th><th>جزئیات</th></tr></thead>
          <tbody>
            {detail.events.map(event => <tr key={event.id}>
              <td>{formatJalaliDateTime(event.at)}</td>
              <td className="mono">{event.ref}</td>
              <td>{event.user || '—'}</td>
              <td className="mono" title={event.device_id || ''}>{event.device_id ? event.device_id.slice(0, 22) : '—'}</td>
              <td className="mono">{event.app_version || '—'}</td>
              <td>{event.system || '—'}</td>
              <td className="mono">{event.method ? `${event.method} ` : ''}{event.status_code || ''}{event.duration_ms != null ? ` · ${event.duration_ms}ms` : ''}</td>
              <td>
                {event.detail && <details><summary>متن خطا</summary><pre dir="ltr" style={{ whiteSpace: 'pre-wrap', maxHeight: 220, overflow: 'auto' }}>{event.detail}</pre></details>}
                {event.sync_info && <details><summary>اطلاعات همگام‌سازی</summary><pre dir="ltr" style={{ whiteSpace: 'pre-wrap' }}>{event.sync_info}</pre></details>}
                {event.context && <details><summary>زمینه</summary><pre dir="ltr" style={{ whiteSpace: 'pre-wrap' }}>{event.context}</pre></details>}
                {!event.detail && !event.sync_info && !event.context && <span className="muted">—</span>}
              </td>
            </tr>)}
          </tbody>
        </table>
      </div>
    </div>}
  </section>;
}
