import { useEffect, useState } from 'react';
import { api, getRefreshToken, serverReachable, type AppMode } from './services/api';
import { biometricAvailable, biometricEnrolled, biometricSupported, disableBiometric, enrollBiometric } from './services/biometric';
import { fileStamp, formatJalaliDateTime } from './services/date';
import { formatNumber } from './services/number';
import type { User } from './types';
import { tr } from './services/labels';
import { MODULES, canSeeModule, canSeeSection, compactAllowedModules, expandAllowedModules, fetchModuleRules, loadModuleRules, moduleSectionKey, type ModuleDefinition, type ModuleRule, type ModuleRules } from './services/modules';

export { MODULES, canSeeModule, canSeeSection, fetchModuleRules, loadModuleRules };
export type { ModuleDefinition, ModuleRule, ModuleRules };

function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export function UserModulesEditor({ value, onSave }: { value: string[] | null; onSave: (m: string[] | null) => void }) {
  const [open, setOpen] = useState(false);
  const [all, setAll] = useState(value === null);
  const [picked, setPicked] = useState<string[]>(() => expandAllowedModules(value));
  useEffect(() => { setAll(value === null); setPicked(expandAllowedModules(value)); }, [value]);
  const keysOf = (m: ModuleDefinition) => [m.key, ...(m.sections || []).map(s => moduleSectionKey(m.key, s.key))];
  function toggleModule(m: ModuleDefinition, checked: boolean) {
    const keys = keysOf(m);
    setPicked(p => checked ? [...new Set([...p, ...keys])] : p.filter(x => !keys.includes(x)));
  }
  function toggleSection(key: string, checked: boolean) {
    setPicked(p => checked ? [...new Set([...p, key])] : p.filter(x => x !== key));
  }
  const moduleCount = value === null ? 0 : value.filter(k => MODULES.some(m => m.key === k)).length;
  return <div>
    <button className="small-button" type="button" onClick={() => setOpen(!open)}>{value === null ? 'همه بخش‌ها' : `${formatNumber(moduleCount)} بخش`} ▾</button>
    {open && <div className="module-card" style={{ marginTop: 6, whiteSpace: 'normal', minWidth: 240 }}>
      <label className="check"><input type="checkbox" checked={all} onChange={e => { setAll(e.target.checked); setPicked(expandAllowedModules(e.target.checked ? null : value)); }} /> همه بخش‌های مجاز نقش</label>
      <div className="module-tree">
        {MODULES.map(m => {
          const parentChecked = all || picked.includes(m.key);
          return <div key={m.key} className="module-tree-group">
            <label className="check"><input type="checkbox" disabled={all} checked={parentChecked} onChange={e => toggleModule(m, e.target.checked)} /> {tr(m.label)}</label>
            {parentChecked && m.sections?.length ? <div className="module-tree-children">
              {m.sections.map(s => { const key = moduleSectionKey(m.key, s.key); return <label key={key} className="check">
                <input type="checkbox" disabled={all} checked={all || picked.includes(key)} onChange={e => toggleSection(key, e.target.checked)} /> {tr(s.label)}
              </label>; })}
            </div> : null}
          </div>;
        })}
      </div>
      <button className="small-button" type="button" onClick={() => { onSave(all ? null : compactAllowedModules(picked)); setOpen(false); }}>ذخیره</button>
    </div>}
  </div>;
}

export function ModulesPanel({ rules, users, onSaved }: { rules: ModuleRules; users: any[]; onSaved: (r: ModuleRules) => void }) {
  const [draft, setDraft] = useState<ModuleRules>(rules);
  const [message, setMessage] = useState('');
  useEffect(() => setDraft(rules), [rules]);
  const rule = (k: string): ModuleRule => draft[k] || { enabled: true, users: null };
  const set = (k: string, r: Partial<ModuleRule>) => setDraft(d => ({ ...d, [k]: { ...rule(k), ...r } }));
  async function save() {
    try { await api('/settings/modules', { method: 'PUT', body: JSON.stringify({ modules: draft }) }); onSaved(await fetchModuleRules()); setMessage('تنظیمات نمایش بخش‌ها ذخیره شد.'); }
    catch (e: any) { setMessage(e.message); }
  }
  return <div className="panel"><div className="panel-head"><div><h2>نمایش بخش‌ها و افزونه‌ها</h2><p>هر بخش را برای همه خاموش کنید یا فقط برای کاربران انتخاب‌شده نمایش دهید. «کاربران» و «تنظیمات» همیشه برای مدیر می‌ماند.</p></div><button className="primary" onClick={save}>ذخیره</button></div>
    {message && <p className="muted">{message}</p>}
    <div className="module-grid">{MODULES.map(m => { const r = rule(m.key); return <div key={m.key} className="module-card">
      <label className="check"><input type="checkbox" checked={r.enabled} onChange={e => set(m.key, { enabled: e.target.checked })} /> <b>{tr(m.label)}</b></label>
      {r.enabled && <><label className="check"><input type="checkbox" checked={r.users === null} onChange={e => set(m.key, { users: e.target.checked ? null : [] })} /> برای همه کاربران</label>
        {r.users !== null && <select multiple aria-label={tr(`کاربران مجاز برای ${m.label}`)} value={r.users} onChange={e => set(m.key, { users: Array.from(e.target.selectedOptions).map(o => o.value) })}>
          {users.filter(u => u.role !== 'ADMIN').map(u => <option key={u.id} value={u.id}>{u.user_code || ''} {u.full_name}</option>)}</select>}</>}
    </div>; })}</div></div>;
}

export function BackupPanel() {
  const [busy, setBusy] = useState(false); const [restoreBusy, setRestoreBusy] = useState(false);
  const [file, setFile] = useState<File | null>(null); const [message, setMessage] = useState('');
  async function run() {
    const password = window.prompt('رمز عبور برای فایل ZIP (خالی = بدون رمزگذاری):') || '';
    setBusy(true);
    try {
      const headers = password ? { 'X-Backup-Password': password } : undefined;
      const blob = await api<Blob>('/admin/backup', { headers });
      downloadBlob(blob, `Gomrok-Backup-${fileStamp()}.zip`);
      setMessage(password ? 'نسخه پشتیبان رمزگذاری‌شده ساخته و دریافت شد.' : 'نسخه پشتیبان ساخته و دریافت شد.');
    } catch (e: any) { setMessage(e.message); } finally { setBusy(false); }
  }
  async function restore() {
    if (!file) { setMessage('ابتدا فایل ZIP نسخه پشتیبان را انتخاب کنید.'); return; }
    const password = window.prompt('رمز عبور فایل پشتیبان (خالی = بدون رمز):') || '';
    if (!window.confirm('داده‌ها، اسناد و خروجی‌های سیستم‌های داخل این پشتیبان جایگزین می‌شوند. ادامه می‌دهید؟')) return;
    setRestoreBusy(true);
    try {
      const form = new FormData(); form.append('file', file);
      const headers = password ? { 'X-Backup-Password': password } : undefined;
      const result = await api<any>('/admin/backup/restore', { method: 'POST', body: form, headers });
      setMessage(`${result.message || 'بازیابی انجام شد.'} برای دیدن داده‌های بازیابی‌شده صفحه را بازخوانی کنید.`);
      setFile(null);
    } catch (e: any) { setMessage(e.message); } finally { setRestoreBusy(false); }
  }
  return <div className="panel"><div className="panel-head"><div><h2>نسخه پشتیبان</h2><p>پشتیبان کامل دیتابیس، اسناد و خروجی‌ها؛ مدیر سیستم اصلی همه سیستم‌ها را یک‌جا و مدیر هر سیستم فقط پشتیبان سیستم خود را می‌گیرد.</p></div><button className="primary" disabled={busy || !serverReachable()} onClick={run}>{busy ? 'در حال ساخت…' : 'ساخت نسخه پشتیبان'}</button></div>
    <div className="inline-actions" style={{ marginTop: 8, flexWrap: 'wrap' }}>
      <input type="file" accept=".zip,application/zip" aria-label="فایل نسخه پشتیبان" onChange={e => setFile(e.target.files?.[0] || null)} />
      <button className="secondary" disabled={restoreBusy || !file || !serverReachable()} onClick={restore}>{restoreBusy ? 'در حال بازیابی…' : 'بازیابی از فایل پشتیبان'}</button>
    </div>
    {message && <p className="muted">{message}</p>}</div>;
}

type BackupSettings = { auto_enabled: boolean; interval_hours: number; keep_count: number; folder: string; mirror_folder: string; include_documents: boolean; last_auto_at?: string | null; last_auto_mirror_saved?: boolean | null };

/** Admin settings for automatic backups: folder, how often, how many to keep. */
export function BackupSettingsPanel() {
  const [cfg, setCfg] = useState<BackupSettings | null>(null); const [files, setFiles] = useState<any[]>([]); const [message, setMessage] = useState(''); const [busy, setBusy] = useState(false);
  const apply = (d: any) => { setCfg(d.settings); setFiles(d.backups || []); };
  useEffect(() => { api('/settings/backup').then(apply).catch((e: any) => setMessage(e.message)); }, []);
  async function save() {
    if (!cfg) return; setBusy(true);
    try { const { last_auto_at, last_auto_mirror_saved, ...body } = cfg; apply(await api('/settings/backup', { method: 'PUT', body: JSON.stringify(body) })); setMessage('تنظیمات پشتیبان ذخیره شد.'); }
    catch (e: any) { setMessage(e.message); } finally { setBusy(false); }
  }
  async function runNow() {
    const password = window.prompt('رمز عبور برای فایل ZIP ذخیره‌شده (خالی = بدون رمزگذاری):') || '';
    setBusy(true);
    try {
      const headers = password ? { 'X-Backup-Password': password } : undefined;
      const r = await api<any>('/admin/backups/run', { method: 'POST', headers }); setFiles(r.backups || []); setMessage(`نسخه پشتیبان در پوشه ذخیره شد: ${r.folder}${r.mirror_folder ? ` و کپی دوم در: ${r.mirror_folder}` : ''}`);
    }
    catch (e: any) { setMessage(e.message); } finally { setBusy(false); }
  }
  async function restoreStored(name: string) {
    const password = window.prompt('رمز عبور فایل پشتیبان (خالی = بدون رمز):') || '';
    if (!window.confirm(`داده‌ها، اسناد و خروجی‌های داخل «${name}» جایگزین می‌شوند. ادامه می‌دهید؟`)) return;
    setBusy(true);
    try {
      const query = new URLSearchParams({ filename: name });
      const headers = password ? { 'X-Backup-Password': password } : undefined;
      const r = await api<any>(`/admin/backups/restore?${query.toString()}`, { method: 'POST', headers });
      setMessage(`${r.message || 'بازیابی انجام شد.'} برای دیدن داده‌های بازیابی‌شده صفحه را بازخوانی کنید.`);
    }
    catch (e: any) { setMessage(e.message); } finally { setBusy(false); }
  }
  if (!cfg) return <div className="panel"><h2>تنظیمات پشتیبان‌گیری</h2><p className="muted">{message || 'در حال بارگذاری…'}</p></div>;
  const set = (p: Partial<BackupSettings>) => setCfg({ ...cfg, ...p });
  return <div className="panel"><div className="panel-head"><div><h2>تنظیمات پشتیبان‌گیری</h2><p>پشتیبان خودکار از دیتابیس، اسناد و خروجی‌ها؛ هر سیستم پشتیبان جداگانه دارد و نام فایل تاریخ و ساعت شمسی دارد.</p></div>
    <div className="inline-actions"><button className="secondary" disabled={busy} onClick={runNow}>پشتیبان در پوشه، همین حالا</button><button className="primary" disabled={busy} onClick={save}>ذخیره تنظیمات</button></div></div>
    {message && <p className="muted">{message}</p>}
    <div className="form-grid">
      <label className="check"><input type="checkbox" checked={cfg.auto_enabled} onChange={e => set({ auto_enabled: e.target.checked })} /> پشتیبان‌گیری خودکار فعال باشد</label>
      <label className="field"><span>هر چند ساعت یک‌بار</span><input type="number" min={1} max={720} value={cfg.interval_hours} onChange={e => set({ interval_hours: Number(e.target.value) })} /></label>
      <label className="field"><span>تعداد نسخه‌های نگه‌داشته‌شده</span><input type="number" min={1} max={365} value={cfg.keep_count} onChange={e => set({ keep_count: Number(e.target.value) })} /></label>
      <label className="field"><span>پوشه ذخیره (روی رایانه سرور)</span><input dir="ltr" value={cfg.folder} onChange={e => set({ folder: e.target.value })} /></label>
      <label className="field"><span>پوشه دوم (کپی اضافه، مثلاً حافظه جدا — خالی = بدون کپی)</span><input dir="ltr" value={cfg.mirror_folder} onChange={e => set({ mirror_folder: e.target.value })} placeholder="E:\Gomrok-Backups" /></label>
      <label className="check"><input type="checkbox" checked={cfg.include_documents} onChange={e => set({ include_documents: e.target.checked })} /> اسناد و تصاویر هم در پشتیبان باشد</label>
    </div>
    <p className="muted">آخرین پشتیبان خودکار: {cfg.last_auto_at ? formatJalaliDateTime(cfg.last_auto_at) : 'هنوز انجام نشده'}</p>
    <p className="muted">کپی دوم آخرین پشتیبان خودکار: {!cfg.last_auto_at ? 'هنوز پشتیبان خودکاری ساخته نشده' : !cfg.mirror_folder.trim() ? 'پوشه دوم تنظیم نشده' : cfg.last_auto_mirror_saved ? <b style={{ color: '#16794c' }}>ذخیره شد ({cfg.mirror_folder})</b> : <b style={{ color: '#b42318' }}>ذخیره نشد — پوشه دوم در دسترس نیست</b>}</p>
    {files.length > 0 && <div className="table-wrap" style={{ maxHeight: 240 }}><table><thead><tr><th>فایل</th><th>حجم</th><th>تاریخ</th><th>بازیابی</th></tr></thead><tbody>
      {files.map(f => <tr key={f.name}><td className="mono">{f.name}</td><td>{(f.size / 1048576).toFixed(1)} MB</td><td>{formatJalaliDateTime(new Date(f.modified_at * 1000).toISOString())}</td><td><button className="small-button" disabled={busy} onClick={() => restoreStored(f.name)}>بازیابی</button></td></tr>)}
    </tbody></table></div>}
  </div>;
}

const ACTIONS: Record<string, string> = { LOGIN: 'ورود', LOGIN_FAILED: 'ورود ناموفق', LOGOUT: 'خروج', PASSWORD_CHANGE: 'تغییر رمز', CREATE: 'ایجاد', UPDATE: 'ویرایش',
  DELETE: 'حذف', UPDATE_AMOUNT: 'اصلاح مبلغ', STATUS_CHANGE: 'تغییر وضعیت', UPLOAD: 'بارگذاری سند', EXPORTED: 'ارسال حسابداری', REQUEST_DELETE: 'درخواست حذف تریلی', DELETE_CASE: 'حذف تریلی', REJECT_DELETE: 'رد درخواست حذف', CREATE_EXPORT: 'ساخت بسته',
  UPDATE_TARIFF: 'تغییر تعرفه', UPDATE_MODULES: 'تغییر نمایش بخش‌ها', UPDATE_BACKUP_SETTINGS: 'تغییر تنظیمات پشتیبان', BACKUP: 'پشتیبان‌گیری', RESTORE_BACKUP: 'بازیابی پشتیبان', ACCOUNTING_ACK: 'تأیید دریافت',
  EXPORT_AUDIT: 'خروجی گزارش ممیزی', UPDATE_AUDIT_RETENTION: 'تغییر سیاست نگهداری ممیزی' };

export function AuditLogPanel() {
  const [rows, setRows] = useState<any[]>([]); const [action, setAction] = useState(''); const [message, setMessage] = useState('');
  const [status, setStatus] = useState<any>(null); const [days, setDays] = useState(730);
  async function load() {
    try { setRows(await api<any[]>(`/audit-logs?limit=300${action ? `&action=${action}` : ''}`)); } catch (e: any) { setMessage(e.message); }
  }
  async function loadStatus() {
    try { const r = await api<any>('/audit-logs/retention'); setStatus(r.status); setDays(r.settings.retention_days); } catch (e: any) { setMessage(e.message); }
  }
  useEffect(() => { void load(); void loadStatus(); }, [action]);
  async function exportLogs(format: 'csv' | 'json') {
    try {
      const blob = await api<Blob>(`/audit-logs/export?format=${format}${action ? `&action=${action}` : ''}`);
      downloadBlob(blob, `Gomrok-Audit-${fileStamp()}.${format}`);
      setMessage('خروجی گرفته شد. فایل را در محل امن نگه دارید.');
      // The export is itself an audit row, so refresh both the table and the counts.
      void load(); void loadStatus();
    } catch (e: any) { setMessage(e.message); }
  }
  async function saveRetention() {
    try {
      const r = await api<any>('/audit-logs/retention', { method: 'PUT', body: JSON.stringify({ retention_days: Number(days) }) });
      setStatus(r.status); setDays(r.settings.retention_days); setMessage('سیاست نگهداری ذخیره شد.'); void load();
    } catch (e: any) { setMessage(e.message); }
  }
  return <div className="panel"><div className="panel-head"><div><h2>گزارش ورودها و تغییرات سامانه</h2><p>هر ورود، خروج و تغییر با کاربر، تاریخ و ساعت ثبت می‌شود و قابل حذف نیست.</p></div>
    <div className="inline-actions"><select aria-label="نوع رویداد" value={action} onChange={e => setAction(e.target.value)}><option value="">همه رویدادها</option>{Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{tr(v)}</option>)}</select><button className="secondary" onClick={load}>بازخوانی</button><button className="secondary" onClick={() => exportLogs('csv')}>خروجی CSV</button><button className="secondary" onClick={() => exportLogs('json')}>خروجی JSON</button></div></div>
    {message && <p className="muted">{message}</p>}
    <div className="inline-actions" style={{ marginBottom: 8 }}>
      <label className="field" style={{ maxWidth: 200 }}><span>نگهداری در دیتابیس (روز)</span><input type="number" min={30} max={3650} value={days} onChange={e => setDays(Number(e.target.value))} /></label>
      <button className="secondary" onClick={saveRetention}>ذخیره سیاست</button>
    </div>
    {status && <p className="muted">سیاست نگهداری: {formatNumber(status.retention_days)} روز · کل رکوردها: {formatNumber(status.total)} · قدیمی‌تر از سیاست: {formatNumber(status.older_than_policy)}. حذف خودکار انجام نمی‌شود؛ برای نگهداری بلندمدت خروجی بگیرید.</p>}
    <div className="table-wrap" role="region" aria-label="جدول گزارش ورودها و تغییرات" tabIndex={0} style={{ maxHeight: 420 }}><table className="audit-table"><thead><tr><th>تاریخ و ساعت</th><th>کاربر</th><th>رویداد</th><th>بخش</th><th>جزئیات</th></tr></thead><tbody>
      {rows.map(r => <tr key={r.id}><td>{formatJalaliDateTime(r.created_at)}</td><td>{r.full_name || r.username || '—'}</td><td>{tr(ACTIONS[r.action] || r.action)}</td><td>{r.entity_type}</td><td className="mono" title={r.new_value || ''}>{(r.new_value || '').slice(0, 70)}</td></tr>)}
    </tbody></table></div></div>;
}

export function AccountPage({ user, mode, onModeChange }: { user: User; mode?: AppMode | null; onModeChange?: (m: AppMode) => void }) {
  const [message, setMessage] = useState('');
  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const el = e.currentTarget; const f = new FormData(el);
    const next = String(f.get('new_password')); if (next !== String(f.get('confirm'))) { setMessage('تکرار رمز جدید یکسان نیست.'); return; }
    if (!next) { setMessage('رمز جدید را وارد کنید.'); return; }
    try { await api('/auth/change-password', { method: 'POST', body: JSON.stringify({ current_password: String(f.get('current_password')), new_password: next }) }); el.reset(); setMessage('رمز عبور شما تغییر کرد.'); }
    catch (err: any) { setMessage(err.message); }
  }
  return <section className="content"><div className="page-title"><div><h1>حساب من</h1><p>شناسه کاربری: <b className="mono">{user.user_code || user.id.slice(0, 8)}</b> · نام کاربری: <b className="mono">{user.username}</b></p></div></div>
    {message && <div className="notice" role="status"><span>{message}</span><button onClick={() => setMessage('')}>×</button></div>}
    <form className="panel form-panel" onSubmit={submit}><h2>تغییر رمز عبور</h2><div className="form-grid">
      <label className="field"><span>رمز فعلی *</span><input name="current_password" type="password" required autoComplete="current-password" /></label>
      <label className="field"><span>رمز جدید *</span><input name="new_password" type="password" required autoComplete="new-password" /></label>
      <label className="field"><span>تکرار رمز جدید *</span><input name="confirm" type="password" required autoComplete="new-password" /></label>
    </div><div className="form-footer"><span className="muted">پس از تغییر، با رمز جدید وارد شوید.</span><button className="primary" type="submit">ثبت رمز جدید</button></div></form>
    <BiometricPanel user={user} />
    {mode?.single_user && onModeChange && <SingleUserLockPanel mode={mode} onChanged={onModeChange} />}</section>;
}

/** Fingerprint sign-in is a phone feature: it stores a refresh token in the Android Keystore. */
function BiometricPanel({ user }: { user: User }) {
  const [available, setAvailable] = useState<boolean | null>(null);
  const [on, setOn] = useState(biometricEnrolled());
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (biometricSupported()) biometricAvailable().then(setAvailable).catch(() => setAvailable(false)); }, []);
  if (!biometricSupported() || available === null) return null;
  if (!available) return <div className="panel form-panel"><h2>ورود با اثر انگشت (خاموش)</h2>
    <div className="notice" role="status"><span>این گوشی اثر انگشت ندارد یا هنوز اثر انگشتی در آن ثبت نشده است. برای استفاده از این گزینه، اول در تنظیمات گوشی اثر انگشت ثبت کنید.</span></div>
    <p className="muted">تا آن زمان با نام کاربری و رمز عبور وارد شوید.</p></div>;
  async function toggle() {
    setBusy(true); setMessage('');
    try {
      if (on) { await disableBiometric(); setOn(false); setMessage('ورود با اثر انگشت خاموش شد.'); }
      else if (await enrollBiometric(user.username, getRefreshToken(), user)) { setOn(true); setMessage('ورود با اثر انگشت روشن شد. دفعه بعد می‌توانید بدون رمز وارد شوید.'); }
      else setMessage('تأیید اثر انگشت انجام نشد. دوباره تلاش کنید.');
    } catch { setMessage('انجام نشد. دوباره تلاش کنید.'); }
    finally { setBusy(false); }
  }
  return <div className="panel form-panel"><h2>ورود با اثر انگشت {on ? '(روشن)' : '(خاموش)'}</h2>
    <p className="muted">با روشن بودن این گزینه، در صفحهٔ ورود می‌توانید با اثر انگشت گوشی وارد شوید. اگر اینترنت نباشد، برنامه با اطلاعات ذخیره‌شدهٔ همین گوشی باز می‌شود. با «خروج از حساب» این گزینه خاموش می‌شود.</p>
    {message && <div className="notice" role="status"><span>{message}</span><button type="button" onClick={() => setMessage('')}>×</button></div>}
    <div className="form-footer"><span className="muted">فقط روی همین گوشی کار می‌کند.</span><button type="button" className={on ? 'secondary' : 'primary'} onClick={toggle} disabled={busy}>{busy ? 'در حال بررسی…' : on ? 'خاموش‌کردن' : 'روشن‌کردن'}</button></div></div>;
}

/** Optional app lock for the single-user edition: when on, the app asks for the owner's password at every start. */
function SingleUserLockPanel({ mode, onChanged }: { mode: AppMode; onChanged: (m: AppMode) => void }) {
  const [password, setPassword] = useState('');
  const [message, setMessage] = useState('');
  async function toggle(e: React.FormEvent) {
    e.preventDefault();
    try {
      const next = await api<AppMode>('/single-user/lock', { method: 'PUT', body: JSON.stringify({ enabled: !mode.lock_enabled, current_password: password }) });
      setPassword(''); onChanged(next);
      setMessage(next.lock_enabled ? 'قفل برنامه روشن شد؛ دفعه بعد که برنامه باز شود رمز عبور خواسته می‌شود.' : 'قفل برنامه خاموش شد؛ برنامه بدون رمز باز می‌شود.');
    } catch (err: any) { setMessage(err.message); }
  }
  return <form className="panel form-panel" onSubmit={toggle}>
    <h2>قفل برنامه {mode.lock_enabled ? '(روشن)' : '(خاموش)'}</h2>
    <p className="muted">قفل به‌صورت پیش‌فرض روشن است و هر بار که برنامه باز شود رمز عبور مالک خواسته می‌شود. با خاموش کردن آن، برنامه بدون رمز باز می‌شود.</p>
    {message && <div className="notice" role="status"><span>{message}</span><button type="button" onClick={() => setMessage('')}>×</button></div>}
    <div className="form-grid"><label className="field"><span>رمز عبور فعلی *</span><input type="password" required value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" /></label></div>
    <div className="form-footer"><span className="muted">رمز را فراموش نکنید؛ بدون آن نمی‌توان وارد برنامه شد.</span><button className={mode.lock_enabled ? 'secondary' : 'primary'} type="submit">{mode.lock_enabled ? 'خاموش‌کردن قفل' : 'روشن‌کردن قفل'}</button></div>
  </form>;
}
