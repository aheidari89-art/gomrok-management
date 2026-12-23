import { useCallback, useEffect, useState } from 'react';
import { api, getApiBase } from './services/api';

type DesktopDiag = { edition?: string; backendExe?: string; backendExists?: boolean; running?: boolean; startupError?: string; logPath?: string; logTail?: string; databasePath?: string; dataFolder?: string };
type DesktopBridge = { platform?: string; backendOrigin?: string; edition?: string; diagnostics?: () => Promise<DesktopDiag> };
type Check = { key: string; label: string; ok: boolean | null; detail: string; fix?: string };
type Diagnosis = { cause: string; steps: string[]; severity: string };

export function desktopBridge(): DesktopBridge | undefined {
  return (window as unknown as { gomrokDesktop?: DesktopBridge }).gomrokDesktop;
}

/** Local checks that work without signing in: bundled service file, service process and API connection. */
export async function runConnectionChecks(): Promise<{ checks: Check[]; log: string }> {
  const checks: Check[] = [];
  let log = '';
  const desktop = desktopBridge();
  const single = desktop?.edition === 'single';
  if (single && desktop?.diagnostics) {
    try {
      const d = await desktop.diagnostics();
      log = d.logTail || '';
      checks.push({ key: 'exe', label: 'فایل سرویس داخلی', ok: Boolean(d.backendExists), detail: d.backendExe || '',
        fix: 'برنامه را حذف و نصب‌کننده جدید را دوباره نصب کنید. اگر آنتی‌ویروس فایل gomrok-backend.exe را حذف کرده، آن را در فهرست مجاز قرار دهید.' });
      checks.push({ key: 'proc', label: 'اجرای سرویس داخلی', ok: Boolean(d.running), detail: d.startupError || (d.running ? 'سرویس در حال اجراست' : 'سرویس اجرا نمی‌شود'),
        fix: `برنامه را کامل ببندید و دوباره باز کنید. اگر درگاه 8765 را برنامه دیگری گرفته، آن را ببندید. گزارش: ${d.logPath || ''}` });
      if (d.databasePath) checks.push({ key: 'db', label: 'پایگاه داده اختصاصی (تک‌کاربره)', ok: true, detail: d.databasePath,
        fix: `برای نگهداری اطلاعات از این پوشه نسخه پشتیبان بگیرید: ${d.dataFolder || ''}` });
    } catch (e) {
      checks.push({ key: 'bridge', label: 'ارتباط با بخش دسکتاپ', ok: false, detail: String(e), fix: 'برنامه را دوباره نصب کنید.' });
    }
  }
  const base = getApiBase().replace(/\/api$/, '');
  try {
    const started = performance.now();
    const response = await fetch(`${base}/ready`, { cache: 'no-store' });
    const ms = Math.round(performance.now() - started);
    checks.push({ key: 'api', label: 'اتصال برنامه به سرویس', ok: response.ok, detail: `${base} — ${response.ok ? `پاسخ در ${ms} میلی‌ثانیه` : `کد ${response.status}`}`,
      fix: 'سرویس پاسخ داد اما آماده نیست؛ چند ثانیه صبر کنید و دوباره بررسی کنید. اگر ادامه داشت، گزارش سرویس را تحلیل کنید.' });
  } catch {
    checks.push({ key: 'api', label: 'اتصال برنامه به سرویس', ok: false, detail: `${base} در دسترس نیست`,
      fix: single ? 'سرویس داخلی اجرا نشده یا فایروال ویندوز ارتباط محلی را بسته است. برنامه را دوباره باز کنید.' : 'نشانی سرور را در صفحه ورود بررسی کنید و مطمئن شوید سرور روشن است و در یک شبکه هستید.' });
  }
  return { checks, log };
}

function CheckList({ checks }: { checks: Check[] }) {
  return <div className="diag-list">{checks.map(c => <div key={c.key} className={`diag-item ${c.ok ? 'ok' : 'bad'}`}>
    <b>{c.ok ? '✔' : '✖'} {c.label}</b><small dir="auto">{c.detail}</small>{!c.ok && c.fix && <p>راهکار: {c.fix}</p>}
  </div>)}</div>;
}

export function ConnectionDiagnostics() {
  const [checks, setChecks] = useState<Check[]>([]);
  const [busy, setBusy] = useState(false);
  const run = useCallback(async () => { setBusy(true); try { setChecks((await runConnectionChecks()).checks); } finally { setBusy(false); } }, []);
  useEffect(() => { void run(); }, [run]);
  return <div className="diag-box"><CheckList checks={checks} /><button type="button" className="secondary" onClick={run} disabled={busy}>{busy ? 'در حال بررسی…' : 'بررسی دوباره'}</button></div>;
}

export default function DiagnosticsPage() {
  const [local, setLocal] = useState<Check[]>([]);
  const [server, setServer] = useState<Check[]>([]);
  const [info, setInfo] = useState('');
  const [log, setLog] = useState('');
  const [context, setContext] = useState('');
  const [token, setToken] = useState('');
  const [result, setResult] = useState<Diagnosis | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');

  const refresh = useCallback(async () => {
    setBusy('check'); setError('');
    try {
      const r = await runConnectionChecks(); setLocal(r.checks); if (r.log) setLog(prev => prev || r.log);
      try {
        const d = await api<any>('/admin/diagnostics');
        setInfo(`نسخه ${d.version} — ${d.os}`);
        const labels: Record<string, string> = { database: 'دیتابیس', uploads: 'پوشه اسناد', exports: 'پوشه خروجی', log: 'فایل گزارش سرویس', ai: 'کلید تحلیل هوشمند' };
        setServer(d.checks.map((c: any) => ({ key: c.key, label: labels[c.key] || c.key, ok: c.ok, detail: c.detail,
          fix: c.key === 'ai' ? 'کلید سرویس هوش مصنوعی را پایین همین صفحه وارد کنید.' : c.key === 'log' ? 'سرویس هنوز گزارشی ننوشته یا جداگانه اجرا شده است؛ متن خطا را دستی وارد کنید.' : 'دسترسی نوشتن پوشه را بررسی کنید یا برنامه را با کاربر دیگری اجرا کنید.' })));
      } catch (e: any) { setServer([{ key: 'srv', label: 'بررسی‌های سرویس', ok: false, detail: e.message }]); }
    } finally { setBusy(''); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  async function loadLog() {
    setBusy('log'); setError('');
    try { const r = await api<{ exists: boolean; text: string }>('/admin/service-log?lines=300'); setLog(r.exists ? r.text : ''); if (!r.exists) setError('فایل گزارش سرویس پیدا نشد؛ متن خطا را دستی وارد کنید.'); }
    catch (e: any) { setError(e.message); } finally { setBusy(''); }
  }
  async function saveToken() {
    setBusy('token'); setError('');
    try { await api('/admin/ai-settings', { method: 'POST', body: JSON.stringify({ token }) }); setToken(''); await refresh(); }
    catch (e: any) { setError(e.message); } finally { setBusy(''); }
  }
  async function analyze() {
    setBusy('ai'); setError(''); setResult(null);
    try { setResult(await api<Diagnosis>('/admin/ai-diagnose', { method: 'POST', body: JSON.stringify({ log: log.slice(-20000), context }) })); }
    catch (e: any) { setError(e.message); } finally { setBusy(''); }
  }
  const severity: Record<string, string> = { low: 'کم', medium: 'متوسط', high: 'زیاد' };

  return <section>
    <div className="page-title"><div><h1>عیب‌یابی</h1><p>{info || (desktopBridge()?.edition === 'single' ? 'بررسی سرویس داخلی، اتصال و تحلیل گزارش خطا' : 'بررسی اتصال به سرور و تحلیل گزارش خطا')}</p></div>
      <button className="secondary" onClick={refresh} disabled={busy === 'check'}>{busy === 'check' ? 'در حال بررسی…' : 'بررسی دوباره'}</button></div>
    <div className="panel"><h3>نصب و اتصال</h3><CheckList checks={local} /></div>
    <div className="panel"><h3>وضعیت سرویس</h3><CheckList checks={server} /></div>
    <div className="panel diag-ai">
      <h3>تحلیل هوشمند گزارش خطا</h3>
      <p className="muted">متن خطا را بچسبانید یا گزارش سرویس را بارگذاری کنید. برای تحلیل، اتصال اینترنت لازم است و متن گزارش به سرویس هوش مصنوعی فرستاده می‌شود.</p>
      <div className="actions"><button className="secondary" onClick={loadLog} disabled={!!busy}>{busy === 'log' ? '…' : 'بارگذاری گزارش سرویس'}</button></div>
      <label>متن گزارش خطا<textarea dir="ltr" rows={10} value={log} onChange={e => setLog(e.target.value)} placeholder="Traceback ..." /></label>
      <label>توضیح شما (اختیاری)<input value={context} onChange={e => setContext(e.target.value)} placeholder="مثلاً: بعد از نصب، صفحه سفید ماند" /></label>
      <button className="primary" onClick={analyze} disabled={!log.trim() || !!busy}>{busy === 'ai' ? 'در حال تحلیل…' : 'تحلیل با هوش مصنوعی'}</button>
      {error && <div className="error">{error}</div>}
      {result && <div className="diag-result"><b>علت احتمالی (شدت: {severity[result.severity] || result.severity})</b><p>{result.cause}</p><b>مراحل رفع مشکل</b><ol>{result.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></div>}
      <details><summary>کلید سرویس هوش مصنوعی</summary>
        <label>کلید<input type="password" dir="ltr" value={token} onChange={e => setToken(e.target.value)} autoComplete="off" /></label>
        <button className="secondary" onClick={saveToken} disabled={token.length < 8 || !!busy}>ذخیره کلید</button></details>
    </div>
  </section>;
}
