import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { v4 as uuid } from 'uuid';
import { api, getApiBase, hasToken, login, logout, setApiBase, serverReachable, probeServer, setSessionUser, onSessionExpired, fetchMode, localSignIn, getRefreshToken, signInWithRefreshToken, fetchSystems, getSystemSlug, getActiveSystem, type AppMode, type SystemInfo } from './services/api';
import { saveOfflineCredential, verifyOfflineLogin, offlineSessionUser } from './services/offlineAuth';
import { biometricAvailable, biometricEnrolled, disableBiometric, refreshStoredBiometricToken, unlockWithBiometric } from './services/biometric';
import { formatJalaliDate, jalaliDateTimeToIso, jalaliDateToIsoRange, currentTimeInZone, formatJalaliDateTime, tehranDateKey, timeInZone, stampedFileName, fileStamp as fileStampNow } from './services/date';
import type { CaseBreakdownReport, CaseProfitReport, DashboardCard, DashboardReport, DataHealthReport, FollowUpFields, ReceivablesAging } from './types';
import { standardizeImage } from './services/image';
import { parseIranPlate, plateText } from './services/plate';
import { PlateInput, PlateView } from './Plate';
import { caseActions, caseNextStep } from './services/caseActions';
import { type ModuleRules, canSeeModule, loadModuleRules, fetchModuleRules, AccountPage, ModulesPanel, BackupPanel, BackupSettingsPanel, AuditLogPanel, UserModulesEditor } from './AdminExtras';
import { addQueue, allQueue, clearOfflineData, countPending, deleteLocal, getAllLocal, putLocal } from './offline/db';
import { refreshLocalCache, syncPending, resolveConflict } from './offline/sync';
import type { Bank, BankLine, BankLineImportPreview, BankReconciliationExpense, BankReconciliationLine, BankReconciliationReport, Category, Driver, Expense, Owner, QueueItem, Receipt, TruckCase, User } from './types';
import { ROLE_LABELS } from './types';
import ImportReviewPage from './ImportReviewPage';
import AccountingInbox from './AccountingInbox';
import TransferPage from './TransferPage';
import DiagnosticsPage, { ConnectionDiagnostics, desktopBridge } from './DiagnosticsPage';
import ErrorMonitorPage from './ErrorMonitorPage';
import SystemsPage from './SystemsPage';
import LabelsPage from './LabelsPage';
import { fetchSystemLabels, loadCachedLabels, setActiveLabels, tr, type LabelSet } from './services/labels';
import GlobalSearchPage from './GlobalSearchPage';
import { createDevicePackage, downloadDevicePackage, encryptDevicePackage } from './transfer/device-package';
import { isNativeAndroid } from './platform/device';
import { downloadUpdateApk, installDownloadedUpdate } from './services/appUpdate';
import pkg from '../package.json';
import { formatMoney, formatNumber, parseAmount, formatAmountInput } from './services/number';
import { AmountInput, Field } from './components/Fields';
import { JalaliDateInput } from './components/JalaliDateInput';
import { ReceiptForm } from './receipts/ReceiptForm';
import { ReceiptEditForm } from './receipts/ReceiptEditForm';
import { receiptTypeNames, type ReceiptPayload } from './receipts/receiptPayload';
import { optionalNumber, optionalText } from './services/form';
import { blank, esc, printHtmlDocument } from './services/print';

const money = (value: number) => formatMoney(value);
// The number is laid out left to right, so a negative sign stays next to the digits in the RTL page.
const signedMoney = (value: number) => value < 0 ? <><bdi dir="ltr">{formatNumber(value)}</bdi> ریال</> : money(value);
const faNum = (value: string) => value.replace(/\d/g, d => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
const percentNumber = (value: number) => value.toLocaleString('fa-IR', { maximumFractionDigits: 1 });
function saveReportBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
const caseBalance = (c: TruckCase) => c.balance_rial ?? ((c.total_expenses_rial || (c.expenses || []).reduce((s, e) => s + e.amount_rial, 0)) - (c.total_receipts_rial || 0));
const isAllowedDocument = (file: File) => { const ext = file.name.toLowerCase().split('.').pop(); return ['jpg','jpeg','png','pdf'].includes(ext || '') && ['image/jpeg','image/png','application/pdf',''].includes(file.type); };
const dateText = (value?: string) => formatJalaliDateTime(value);
const statusNames: Record<string,string> = { OPEN: 'باز', IN_PROGRESS: 'در حال ترخیص', READY_FOR_ACCOUNTING: 'آماده حسابداری', EXPORTED: 'ارسال‌شده', CLOSED: 'بسته‌شده' };
const STALLED_AFTER_DAYS = 7;
const fallbackBreakdownDimensions = [{ key: 'cargo_type', label: 'نوع محموله' }, { key: 'cargo_owner', label: 'صاحب بار' }, { key: 'driver_name', label: 'راننده' }, { key: 'tractor_plate', label: 'تریلی (پلاک)' }];
type UpdateFlow = { stage: 'downloading' | 'guide' | 'error'; path?: string; sameSignature?: boolean; error?: string; needsPermission?: boolean };

export default function App() {
  const [user, setUser] = useState<User | null>(null); // always start signed out: the login screen is shown every time the app opens
  // A load that started before login finished must filter with the user signed in now, not the old empty value.
  const currentUserRef = useRef<User | null>(user);
  currentUserRef.current = user;
  const [updateInfo, setUpdateInfo] = useState<{ version: string; url: string } | null>(null);
  const [updateFlow, setUpdateFlow] = useState<UpdateFlow | null>(null);
  useEffect(() => { onSessionExpired(() => { setUser(null); setNotice(''); }); return () => onSessionExpired(null); }, []);
  useEffect(() => {
    if (!isNativeAndroid()) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch('https://api.github.com/repos/aheidari89-art/gomrok-management/releases/latest');
        if (!res.ok || cancelled) return;
        const data = await res.json();
        const remote = String(data.tag_name || '').replace(/^v/, '');
        const current = String(pkg.version || '');
        const isNewer = (a: string, b: string) => {
          const pa = a.split('.').map((n) => Number(n) || 0);
          const pb = b.split('.').map((n) => Number(n) || 0);
          for (let i = 0; i < 3; i++) {
            if ((pa[i] || 0) !== (pb[i] || 0)) return (pa[i] || 0) > (pb[i] || 0);
          }
          return false;
        };
        if (remote && isNewer(remote, current)) {
          const asset = Array.isArray(data.assets) ? data.assets.find((a: any) => /release.*\.apk$/i.test(String(a.name || ''))) : null;
          if (!cancelled) setUpdateInfo({ version: remote, url: asset?.browser_download_url || data.html_url });
        }
      } catch {
        // ignore network errors
      }
    })();
    return () => { cancelled = true; };
  }, []);
  const [view, setView] = useState('dashboard');
  const [online, setOnline] = useState(serverReachable());
  const [bioReady, setBioReady] = useState(false);
  const [bioBusy, setBioBusy] = useState(false);
  const [pending, setPending] = useState(0);
  const [cases, setCases] = useState<TruckCase[]>([]);
  const [drivers, setDrivers] = useState<Driver[]>([]);
  const [owners, setOwners] = useState<Owner[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [queue, setQueue] = useState<QueueItem[]>([]);
  const [selected, setSelected] = useState<string>('');
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNoticeValue] = useState('');
  const [, setLabels] = useState<LabelSet | null>(() => {
    const cached = loadCachedLabels();
    setActiveLabels(cached);
    return cached;
  });
  const applyLabels = useCallback((data: LabelSet | null) => { setActiveLabels(data); setLabels(data); }, []);
  function setNotice(message: string) { setNoticeValue(message ? tr(message) : ''); }
  const [loginError, setLoginError] = useState('');
  const [transferPassphrase, setTransferPassphrase] = useState('');
  const [moduleRules, setModuleRules] = useState<ModuleRules>(() => loadModuleRules());
  // Edition: the single-user edition signs the owner in by itself (unless the app lock is on).
  const [mode, setMode] = useState<AppMode | null>(null);
  const [modeLoading, setModeLoading] = useState(true);
  const [autoError, setAutoError] = useState('');
  const autoRunning = useRef(false);
  const [systems, setSystems] = useState<SystemInfo[]>([]);
  const [activeSystem, setActiveSystem] = useState<SystemInfo | null>(() => getActiveSystem());
  const singleUser = Boolean(mode?.single_user);
  useEffect(() => {
    if (!user) return;
    const cached = loadCachedLabels();
    if (cached) applyLabels(cached);
    if (!hasToken() || !serverReachable()) return;
    fetchSystemLabels().then(applyLabels).catch(() => undefined);
  }, [user, activeSystem?.slug, applyLabels]);
  const refreshMode = useCallback(async () => { const m = await fetchMode(); setMode(m); return m; }, []);
  useEffect(() => { refreshMode().finally(() => setModeLoading(false)); }, [refreshMode]);
  // Reload the public system list whenever the login screen is shown, so a system created
  // during the previous admin session is selectable right after logout.
  useEffect(() => { if (!user) fetchSystems().then(setSystems).catch(() => undefined); }, [user]);
  const handleServerChange = useCallback(async (url: string) => {
    setApiBase(url);
    try { setSystems(await fetchSystems()); } catch { setSystems([]); }
  }, []);
  useEffect(() => { if (user && hasToken() && serverReachable()) fetchModuleRules().then(setModuleRules).catch(() => undefined); }, [user]);
  const can = (key: string) => canSeeModule(user, moduleRules, key);

  const [attachments, setAttachments] = useState<any[]>([]);
  const loadLocal = useCallback(async (viewerOverride?: User | null) => {
    const viewer = viewerOverride ?? currentUserRef.current;
    let cs: any[], ds: any[], os: any[], cats: any[], exps: any[], q: QueueItem[] = [], p = 0;
    if (singleUser) {
      // Single-user edition: the dedicated database is the only copy of the data. It is read directly, so there
      // is no device cache to go stale and nothing waiting to be synchronised.
      if (!viewer || !hasToken()) return;
      try {
        const data = await api<any>('/sync/bootstrap');
        cs = (data.cases || []).map((c: any) => ({ ...c, sync_status: 'SYNCED' }));
        ds = data.drivers || []; os = data.owners || []; cats = data.categories || [];
        exps = (data.expenses || []).map((x: any) => ({ ...x, sync_status: 'SYNCED' }));
        setAttachments((data.attachments || []).map((x: any) => ({ ...x, sync_status: 'SYNCED' })));
      } catch (err: any) { setNotice(`خواندن اطلاعات از پایگاه داده انجام نشد: ${err.message}`); return; }
    } else {
      [cs, ds, os, cats, exps, q, p] = await Promise.all([
        getAllLocal('cases'), getAllLocal('drivers'), getAllLocal('owners'), getAllLocal('categories'), getAllLocal('expenses'), allQueue(), countPending(viewer?.id)
      ]);
    }
    const visibleCases = cs.filter((c: any) => viewer?.role === 'RECORDER' ? c.created_by === viewer.id : viewer?.role === 'ACCOUNTING' ? (['READY_FOR_ACCOUNTING','EXPORTED','CLOSED'].includes(c.status) || c.created_by === viewer.id) : Boolean(viewer));
    setCases(visibleCases.map((c: any) => {
      const caseExpenses = exps.filter((e: any) => e.truck_case_id === c.id && !e.is_deleted);
      const fixedTotal = caseExpenses.filter((e: any) => e.expense_type === 'FIXED').reduce((sum: number, e: any) => sum + e.amount_rial, 0);
      const variableTotal = caseExpenses.filter((e: any) => e.expense_type === 'VARIABLE').reduce((sum: number, e: any) => sum + e.amount_rial, 0);
      const totalExpenses = fixedTotal + variableTotal;
      const totalReceipts = Number(c.total_receipts_rial || 0);
      return { ...c, expenses: caseExpenses, expense_count: caseExpenses.length, fixed_total_rial: fixedTotal,
        variable_total_rial: variableTotal, total_expenses_rial: totalExpenses,
        total_receipts_rial: totalReceipts, balance_rial: totalExpenses - totalReceipts };
    }).sort((a: any,b: any) => b.entry_at.localeCompare(a.entry_at)));
    setDrivers(ds); setOwners(os); setCategories(cats); setQueue(q.filter((item: QueueItem) => item.owner_user_id === viewer?.id || !item.owner_user_id)); setPending(p);
  }, [user?.id, user?.role, singleUser]);

  const busyRef = useRef(false);
  const silentRefreshing = useRef(false);
  // Pull fresh data from the server without a notice and without sending the queue. Unsent local records are kept.
  const refreshSilently = useCallback(async () => {
    if (singleUser || busyRef.current || silentRefreshing.current || !hasToken() || !serverReachable()) return;
    silentRefreshing.current = true;
    try { await refreshLocalCache(); await loadLocal(); } catch { /* keep the local copy when the server is busy or offline */ }
    finally { silentRefreshing.current = false; }
  }, [loadLocal, singleUser]);

  const syncNow = useCallback(async (ownerUserId?: string) => {
    if (singleUser) { await loadLocal(); return; }
    const syncOwnerId = ownerUserId || user?.id;
    if (!syncOwnerId || !serverReachable() || !hasToken()) { await loadLocal(); return; }
    busyRef.current = true;
    setBusy(true);
    // Sending the queue and reading fresh data back are separate steps: a failed read must not look like a failed upload.
    let result: Awaited<ReturnType<typeof syncPending>> | null = null;
    let syncError: any = null;
    try { result = await syncPending(syncOwnerId); } catch (e: any) { syncError = e; }
    let readError: any = null;
    try { await refreshLocalCache(); } catch (e: any) { readError = e; }
    try {
      await loadLocal();
      if (syncError) { setNotice(`همگام‌سازی انجام نشد: ${syncError.message}`); return; }
      const parts: string[] = [];
      if (result?.done) parts.push(`${formatNumber(result.done)} عملیات همگام شد`);
      const queueNow = await allQueue();
      const own = queueNow.filter(item => item.owner_user_id === syncOwnerId);
      const conflicts = own.filter(item => item.status === 'CONFLICT');
      const failed = own.filter(item => item.status === 'FAILED');
      const held = own.filter(item => item.status !== 'CONFLICT' && item.status !== 'FAILED' && Boolean(item.blocked_by));
      const waiting = own.filter(item => item.status !== 'CONFLICT' && item.status !== 'FAILED' && !item.blocked_by);
      const unowned = queueNow.filter(item => !item.owner_user_id);
      if (failed.length) parts.push(`${formatNumber(failed.length)} مورد ناموفق ماند: ${failed[0].error || 'خطای همگام‌سازی'}`);
      if (conflicts.length) parts.push(`${formatNumber(conflicts.length)} مورد تعارض دارد؛ در «صف همگام‌سازی» «بررسی با سرور» یا «کنار گذاشتن» را بزنید`);
      if (held.length) parts.push(`${formatNumber(held.length)} مورد پشت تعارض مانده است`);
      if (waiting.length) parts.push(`${formatNumber(waiting.length)} مورد هنوز در صف است؛ دوباره «همگام‌سازی» را بزنید`);
      if (unowned.length) parts.push(`${formatNumber(unowned.length)} مورد قدیمی بدون کاربر در صف مانده است؛ در «صف همگام‌سازی» آن را بررسی کنید`);
      if (readError) {
        const hint = result?.done ? ' عملیات همگام‌شده روی سرور ثبت شده است.' : '';
        setNotice(`${parts.join('، ')}${parts.length ? '. ' : ''}خواندن اطلاعات تازه از سرور انجام نشد: ${readError.message}.${hint}`);
        return;
      }
      if (parts.length) setNotice(`${parts.join('، ')}.`);
      else setNotice('موردی در صف نیست؛ همه عملیات همگام شده است.');
    } finally { busyRef.current = false; setBusy(false); }
  }, [loadLocal, user?.id, singleUser]);

  useEffect(() => { loadLocal(); }, [loadLocal]);
  // Connection state comes from a real request to the server: navigator.onLine stays true in the Android WebView,
  // so the browser events never fired and the queue stayed on the phone after the network came back.
  const wasOnline = useRef(false);
  useEffect(() => {
    let stopped = false;
    const check = async () => {
      const ok = await probeServer();
      if (stopped) return;
      setOnline(ok);
      const cameBack = ok && !wasOnline.current;
      wasOnline.current = ok;
      if (!hasToken()) return;
      if (cameBack) { await syncNow(); return; }
      // Changes made on other devices show up without pressing the sync button. Unsent local work is kept.
      if (ok) await refreshSilently();
    };
    const onVisible = () => { if (document.visibilityState === 'visible') void check(); };
    // Coming back to the window (click, alt-tab, un-minimize) refreshes at once.
    const onFocus = () => { void check(); };
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('focus', onFocus);
    const timer = window.setInterval(onVisible, 15000);
    void check();
    return () => { stopped = true; window.clearInterval(timer); document.removeEventListener('visibilitychange', onVisible); window.removeEventListener('focus', onFocus); };
  }, [syncNow, refreshSilently]);
  useEffect(() => { if (user && !singleUser && hasToken() && serverReachable()) { refreshLocalCache().then(() => loadLocal()).catch(() => loadLocal()); } }, [user, loadLocal]);

  useEffect(() => {
    if (user || modeLoading || !mode?.single_user || !mode.auto_login || autoError || autoRunning.current) return;
    autoRunning.current = true;
    (async () => {
      try { const u = await localSignIn(); setUser(u); await syncNow(u.id); }
      catch (err: any) { setAutoError(err?.message || 'ورود خودکار انجام نشد.'); void refreshMode(); }
      finally { autoRunning.current = false; }
    })();
  }, [user, mode, modeLoading, autoError]);

  // An earlier multi-user desktop build could leave unsent work in its device queue. The single-user edition writes
  // straight to the database and no longer reads that queue, so say so instead of dropping it silently.
  useEffect(() => {
    if (!singleUser || !user) return;
    countPending().then(n => { if (n > 0) setNotice(`${formatNumber(n)} عملیات ارسال‌نشده از نسخه قبلی روی این رایانه مانده است و در نسخه تک‌کاربره منتقل نمی‌شود؛ موارد مربوط را دوباره ثبت کنید.`); }).catch(() => undefined);
  }, [singleUser, user?.id]);

  useEffect(() => {
    if (!user) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault(); setView('search');
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [user]);

  const selectedCase = cases.find(c => c.id === selected) || null;
  const filteredCases = useMemo(() => cases.filter(c => [c.case_number, c.tractor_plate, c.declaration_number || '', c.driver?.full_name || '', c.cargo_owner?.name || ''].join(' ').toLowerCase().includes(query.toLowerCase())), [cases, query]);
  const totals = useMemo(() => ({ today: cases.filter(c => tehranDateKey(c.entry_at) === tehranDateKey()).length, active: cases.filter(c => ['OPEN','IN_PROGRESS'].includes(c.status)).length, ready: cases.filter(c => c.status === 'READY_FOR_ACCOUNTING').length, exported: cases.filter(c => ['EXPORTED','CLOSED'].includes(c.status)).length }), [cases]);

  async function handleLogin(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); setLoginError(''); const form = new FormData(e.currentTarget);
    const username = String(form.get('username') || ''); const password = String(form.get('password') || '');
    const chosenSystem = systems.length
      ? String(form.get('system') || systems[0]?.slug || '')
      : getSystemSlug();
    try {
      setApiBase(String(form.get('server_url') || ''));
      const u = await login(username, password, chosenSystem);
      const newScope = getActiveSystem()?.slug || 'default';
      let previousScope = 'default';
      try {
        previousScope = localStorage.getItem('gm_offline_scope') || 'default';
        localStorage.setItem('gm_offline_scope', newScope);
      } catch { /* storage unavailable */ }
      if (!singleUser && previousScope !== newScope) { try { await clearOfflineData(); } catch { /* local cache unavailable */ } }
      setActiveSystem(getActiveSystem());
      setUser(u); setNotice('ورود با موفقیت انجام شد.');
      if (isNativeAndroid()) await saveOfflineCredential(username, password, u, getActiveSystem()?.slug || 'default');
      // Fetch fresh data and show it right now with the user who just signed in, before any other effect runs.
      try { await refreshLocalCache(); } catch { /* keep the local copy */ }
      await loadLocal(u);
      await syncNow(u.id); }
    catch (err: any) {
      // Offline fallback (Android only) when the server could not be reached at all. It still requires the correct password.
      if (isNativeAndroid() && !err?.status) {
        try { const u = await verifyOfflineLogin(username, password, chosenSystem || 'default'); setSessionUser(u); setUser(u); setActiveSystem(getActiveSystem()); await loadLocal(); setNotice('ورود آفلاین انجام شد.'); return; }
        catch (offlineErr: any) { setLoginError(offlineErr.message); return; }
      }
      setLoginError(err.message);
    }
  }
  async function signOut() {
    await logout();
    // Logging out ends the session on the server, so the saved fingerprint token is useless from now on.
    await disableBiometric(); setBioReady(false);
    setUser(null); setActiveSystem(null); applyLabels(null); setNotice('');
  }
  // Fingerprint sign-in is offered only when this phone has a stored, still enrolled record.
  useEffect(() => {
    if (!biometricEnrolled()) { setBioReady(false); return; }
    biometricAvailable().then(ok => setBioReady(ok)).catch(() => setBioReady(false));
  }, []);
  async function handleBiometricLogin() {
    setLoginError(''); setBioBusy(true);
    try {
      const unlock = await unlockWithBiometric();
      if (!unlock) return; // the user cancelled or the fingerprint did not match
      try {
        const u = await signInWithRefreshToken(unlock.refreshToken);
        if (!u) {
          await disableBiometric(); setBioReady(false);
          setLoginError('ورود با اثر انگشت منقضی شده است. یک بار با نام کاربری و رمز وارد شوید و دوباره روشن کنید.');
          return;
        }
        setUser(u); setNotice('ورود با اثر انگشت انجام شد.');
        await refreshStoredBiometricToken(u.username || unlock.username, getRefreshToken(), u);
        try { await refreshLocalCache(); } catch { /* keep the local copy */ }
        await loadLocal();
        await syncNow(u.id);
      } catch {
        // Server unreachable: open the local copy saved at the last password login, like the offline login does.
        const stored = unlock.user || offlineSessionUser();
        if (!stored) { setLoginError('اتصال به سرور برقرار نیست و ورود آفلاین این دستگاه آماده نیست. یک بار با اینترنت و رمز وارد شوید.'); return; }
        setSessionUser(stored); setUser(stored); await loadLocal();
        setNotice('ورود آفلاین با اثر انگشت انجام شد.');
      }
    } catch (err: any) { setLoginError(err?.message || 'ورود با اثر انگشت انجام نشد.'); }
    finally { setBioBusy(false); }
  }
  async function deleteCaseNow(c: TruckCase, reason: string) {
    try {
      if ((c as any).sync_status === 'PENDING') await syncNow();
      await api(`/cases/${c.id}/delete-now`, { method: 'POST', body: JSON.stringify({ reason }) });
      if (!singleUser) await refreshLocalCache(); setSelected(''); await loadLocal();
      setNotice(`تریلی ${plateText(c.tractor_plate)} با همه هزینه‌ها و مدارکش حذف شد.`);
    } catch (e: any) { setNotice(e.message); }
  }

  async function createCase(form: FormData) {
    const id = uuid();
    // The plate lives in a hidden field that mirrors the visible boxes. Never queue a case without a full plate:
    // the server rejects it and the failed item blocks every later sync of the same trailer.
    const plate = String(form.get('tractor_plate') || '').trim();
    if (plate.length < 3) throw new Error('پلاک کشنده را کامل وارد کنید.');
    const entry = jalaliDateTimeToIso(String(form.get('entry_date_jalali')), String(form.get('entry_time')));
    let driverId = ''; let ownerId = '';
    const driverName = String(form.get('driver_name') || '').trim();
    if (driverName) {
      const old = drivers.find(d => d.full_name.trim().toLocaleLowerCase() === driverName.toLocaleLowerCase() || (form.get('driver_mobile') && d.mobile === String(form.get('driver_mobile')).trim()));
      if (old) driverId = old.id;
      else { driverId = uuid(); const d = { id: driverId, full_name: driverName, mobile: String(form.get('driver_mobile') || '').trim() };
        if (singleUser) await api('/drivers', { method: 'POST', body: JSON.stringify(d) }); else { await putLocal('drivers', d); await addQueue('CREATE_DRIVER', d, user!.id); } }
    }
    const ownerName = String(form.get('owner_name') || '').trim();
    if (ownerName) {
      const old = owners.find(o => o.name.trim().toLocaleLowerCase() === ownerName.toLocaleLowerCase() || (form.get('owner_mobile') && o.mobile === String(form.get('owner_mobile')).trim()));
      if (old) ownerId = old.id;
      else { ownerId = uuid(); const o = { id: ownerId, name: ownerName, mobile: String(form.get('owner_mobile') || '').trim() };
        if (singleUser) await api('/owners', { method: 'POST', body: JSON.stringify(o) }); else { await putLocal('owners', o); await addQueue('CREATE_OWNER', o, user!.id); } }
    }
    const body = { id, tractor_plate: plate, driver_id: driverId || null, cargo_owner_id: ownerId || null,
      entry_at: entry, declaration_number: String(form.get('declaration_number') || '').trim() || null,
      cargo_description: String(form.get('cargo_description') || '').trim() || null, notes: String(form.get('notes') || '').trim() || null };
    if (singleUser) {
      const created = await api<any>('/cases', { method: 'POST', body: JSON.stringify(body) });
      await loadLocal(); setSelected(created.id); setView('cases'); setNotice(`تریلی ${plateText(body.tractor_plate)} ثبت شد.`);
      return;
    }
    const local = { ...body, case_number: `آفلاین-${id.slice(0,8)}`, status: 'OPEN', version: 1, created_by: user?.id, driver: driverId ? { id: driverId, full_name: driverName, mobile: String(form.get('driver_mobile') || '') } : undefined,
      cargo_owner: ownerId ? { id: ownerId, name: ownerName, mobile: String(form.get('owner_mobile') || '') } : undefined, expenses: [], attachment_count: 0, sync_status: 'PENDING' };
    await putLocal('cases', local); await addQueue('CREATE_CASE', body, user!.id); await loadLocal(); setSelected(id); setView('cases');
    if (serverReachable() && hasToken()) await syncNow(); else setNotice('پرونده روی گوشی ذخیره شد و برای بسته انتقال روزانه آماده است.');
  }

  // A trailer that has not gone to accounting yet can be corrected: plate, driver, cargo owner, declaration and notes.
  async function editCase(current: TruckCase, form: FormData): Promise<boolean> {
    if (!hasToken() || !serverReachable()) { setNotice('ویرایش پرونده فقط در حالت متصل به سرور انجام می‌شود.'); return false; }
    if (!singleUser && (current as any).sync_status === 'PENDING') { setNotice('این پرونده هنوز به سرور ارسال نشده است؛ ابتدا همگام‌سازی را انجام دهید.'); return false; }
    const text = (key: string) => String(form.get(key) || '').trim();
    const plate = text('tractor_plate');
    if (plate.length < 3) { setNotice('پلاک کشنده را کامل وارد کنید.'); return false; }
    // Drivers and cargo owners are shared records: reuse a matching one, correct the record this trailer already uses,
    // or create a new one. An exact name match always wins so typing another existing driver links that driver.
    const keepParty = async (kind: 'driver' | 'owner', name: string, mobile: string) => {
      if (!name) return null;
      const path = kind === 'driver' ? 'drivers' : 'owners';
      const store = kind === 'driver' ? ('drivers' as const) : ('owners' as const);
      const listed = (kind === 'driver' ? drivers : owners) as any[];
      const nameOf = (x: any) => String(kind === 'driver' ? x.full_name : x.name).trim().toLocaleLowerCase();
      const linkedId = kind === 'driver' ? current.driver_id : current.cargo_owner_id;
      const linked = linkedId ? listed.find((x: any) => x.id === linkedId) : undefined;
      const match = listed.find((x: any) => nameOf(x) === name.toLocaleLowerCase()) || listed.find((x: any) => mobile && x.mobile === mobile);
      const target = match || linked;
      const base = kind === 'driver'
        ? { full_name: name, mobile: mobile || null, national_code: target?.national_code || null, notes: target?.notes || null }
        : { name, mobile: mobile || null, economic_code: target?.economic_code || null, national_id: target?.national_id || null, notes: target?.notes || null };
      if (target) {
        const changed = Object.entries(base).some(([key, value]) => ((target as any)[key] ?? null) !== value);
        if (changed) {
          if (singleUser) await api(`/${path}/${target.id}`, { method: 'PATCH', body: JSON.stringify(base) });
          else {
            await putLocal(store, { ...target, ...base });
            await addQueue(kind === 'driver' ? 'UPDATE_DRIVER' : 'UPDATE_OWNER', { id: target.id, payload: base }, user!.id);
          }
        }
        return { id: target.id as string, record: { ...target, ...base } };
      }
      const id = uuid(); const record = { id, ...base };
      if (singleUser) await api(`/${path}`, { method: 'POST', body: JSON.stringify(record) });
      else { await putLocal(store, record); await addQueue(kind === 'driver' ? 'CREATE_DRIVER' : 'CREATE_OWNER', record, user!.id); }
      return { id, record };
    };
    try {
      const driver = await keepParty('driver', text('driver_name'), text('driver_mobile'));
      const owner = await keepParty('owner', text('owner_name'), text('owner_mobile'));
      const payload = { tractor_plate: plate, driver_id: driver?.id ?? null, cargo_owner_id: owner?.id ?? null,
        entry_at: jalaliDateTimeToIso(text('entry_date_jalali'), text('entry_time')),
        declaration_number: text('declaration_number') || null, cargo_description: text('cargo_description') || null, notes: text('notes') || null };
      if (singleUser) {
        await api(`/cases/${current.id}`, { method: 'PATCH', body: JSON.stringify({ ...payload, version: current.version }) });
        await loadLocal(); setNotice(`اطلاعات تریلی ${plateText(plate)} اصلاح شد.`); return true;
      }
      await putLocal('cases', { ...current, ...payload, driver: driver?.record, cargo_owner: owner?.record, sync_status: 'PENDING' });
      await addQueue('UPDATE_CASE', { id: current.id, payload: { ...payload, version: current.version } }, user!.id);
      await loadLocal(); await syncNow(); setNotice(`اطلاعات تریلی ${plateText(plate)} اصلاح شد.`);
      return true;
    } catch (err: any) {
      setNotice(err.status === 409 ? `${err.message}؛ صفحه را بازخوانی و دوباره تلاش کنید.` : err.message);
      return false;
    }
  }

  async function createExpense(form: FormData) {
    const caseId = String(form.get('truck_case_id')); const categoryId = String(form.get('category_id'));
    const category = categories.find(c => c.id === categoryId); if (!category) throw new Error('دسته هزینه انتخاب‌شده در حافظه دستگاه موجود نیست.');
    let amount = parseAmount(String(form.get('amount_rial') || '0'));
    if (category.expense_type === 'FIXED' && !category.amount_editable) amount = category.default_amount_rial || 0;
    if (!Number.isSafeInteger(amount) || amount < 0) throw new Error('مبلغ باید عدد صحیح و غیرمنفی به ریال باشد.');
    if (category.expense_type === 'FIXED' && !category.amount_editable && amount !== category.default_amount_rial) throw new Error('تغییر مبلغ این هزینه ثابت مجاز نیست.');
    const sameCase = cases.find(c => c.id === caseId);
    const duplicate = (sameCase?.expenses || []).find(e => e.category_id === category.id || e.category_name === category.name);
    if (duplicate) {
      const sameAmount = duplicate.amount_rial === amount;
      const ok = confirm(tr(`هشدار: هزینه «${category.name}» قبلاً برای این تریلی (${plateText(sameCase!.tractor_plate)}) ثبت شده است${sameAmount ? ` با همین مبلغ ${money(amount)}` : ` (مبلغ قبلی ${money(duplicate.amount_rial)})`}.\nآیا مطمئن هستید که دوباره ثبت شود؟`));
      if (!ok) throw new Error('ثبت هزینه تکراری لغو شد.');
    }
    const rawFiles = form.getAll('attachment').filter((item): item is File => item instanceof File && item.size > 0);
    const files = await Promise.all(rawFiles.map(prepareUpload));
    if (category.requires_attachment && files.length === 0) throw new Error('برای این نوع هزینه بارگذاری سند اجباری است. هزینه ثبت نشد.');
    if (files.some(file => file.size > 15 * 1024 * 1024)) throw new Error('حداکثر حجم هر سند ۱۵ مگابایت است.');
    if (files.some(file => !isAllowedDocument(file))) throw new Error('فقط فایل JPG، JPEG، PNG یا PDF قابل ثبت است.');
    const clientUuid = uuid(); const localId = `local-${clientUuid}`;
    const body = { client_uuid: clientUuid, local_expense_id: localId, truck_case_id: caseId, category_id: category.id, amount_rial: amount,
      occurred_at: jalaliDateTimeToIso(String(form.get('occurred_date_jalali')), String(form.get('occurred_time'))), description: String(form.get('description') || '').trim() || null };
    const expense = { id: localId, client_uuid: clientUuid, truck_case_id: caseId, category_id: category.id, category_name: category.name, expense_type: category.expense_type, amount_rial: amount, occurred_at: body.occurred_at, description: body.description, sync_status: 'PENDING' };
    if (singleUser) {
      const { local_expense_id: _localId, ...payload } = body;
      const created = await api<any>('/expenses', { method: 'POST', body: JSON.stringify(payload) });
      let failed = 0;
      for (const file of files) {
        try { const upload = new FormData(); upload.append('file', file, file.name); upload.append('expense_id', created.id); await api(`/cases/${caseId}/attachments`, { method: 'POST', body: upload }); }
        catch { failed += 1; }
      }
      await loadLocal();
      if (failed) throw new Error(`هزینه ثبت شد اما ${formatNumber(failed)} سند بارگذاری نشد؛ آن را از جزئیات پرونده دوباره اضافه کنید.`);
      setNotice('هزینه ثبت شد.');
      return;
    }
    await putLocal('expenses', expense); await addQueue('CREATE_EXPENSE', body, user!.id);
    for (const file of files) {
      const attachmentId = uuid(); const draft = { id: attachmentId, case_id: caseId, truck_case_id: caseId, expense_id: localId, filename: file.name, blob: file, sync_status: 'PENDING' };
      await putLocal('attachments', draft); await addQueue('UPLOAD_ATTACHMENT', { local_attachment_id: attachmentId, case_id: caseId, expense_id: localId, filename: file.name, blob: file }, user!.id);
    }
    await loadLocal(); setNotice('هزینه روی دستگاه ذخیره شد.');
    if (serverReachable() && hasToken()) await syncNow();
  }

  async function uploadCaseDocument(original: File, caseId: string) {
    if (!original) return;
    const file = await prepareUpload(original);
    if (file.size > 15 * 1024 * 1024) throw new Error('حداکثر حجم هر سند ۱۵ مگابایت است.');
    if (!isAllowedDocument(file)) throw new Error('فقط فایل JPG، JPEG، PNG یا PDF قابل ثبت است.');
    if (singleUser) {
      try { const form = new FormData(); form.append('file', file, file.name); await api(`/cases/${caseId}/attachments`, { method: 'POST', body: form }); await loadLocal(); setNotice('سند ثبت شد.'); }
      catch (err: any) { setNotice(`بارگذاری سند انجام نشد: ${err.message}`); }
      return;
    }
    const id = uuid(); await putLocal('attachments', { id, case_id: caseId, truck_case_id: caseId, filename: file.name, blob: file, sync_status: 'PENDING' });
    await addQueue('UPLOAD_ATTACHMENT', { local_attachment_id: id, case_id: caseId, filename: file.name, blob: file }, user!.id); await loadLocal();
    if (serverReachable() && hasToken()) await syncNow(); else setNotice('سند به‌صورت محلی ذخیره شد و همراه بسته انتقال ارسال خواهد شد.');
  }

  async function transitionCase(c: TruckCase, target: string) {
    if (singleUser) {
      try {
        const send = async () => { const fresh = await api<any>(`/cases/${c.id}`); return api<any>(`/cases/${c.id}/status`, { method: 'POST', body: JSON.stringify({ version: fresh.version, target, note: null, no_pending_local_operations: true }) }); };
        try { await send(); } catch (err: any) { if (err.status !== 409 || !String(err.message).includes('نسخه')) throw err; await send(); }
        await loadLocal(); setNotice('وضعیت پرونده به‌روزرسانی شد.');
      } catch (e: any) { setNotice(e.message); }
      return;
    }
    if (!hasToken() || !serverReachable()) { setNotice('تغییر وضعیت پرونده فقط پس از اتصال به سرور و احراز هویت انجام می‌شود.'); return; }
    try {
      // A case saved on this device may not be on the server yet, or its stored version may be stale; send pending work first and use the server's current version.
      if ((c as any).sync_status === 'PENDING' || (await countPending(user?.id)) > 0) await syncNow();
      const send = async () => {
        const fresh = await api<any>(`/cases/${c.id}`).catch((err: any) => { if (err.status === 404) throw new Error('این پرونده هنوز به سرور ارسال نشده است. ابتدا صف همگام‌سازی را بررسی کنید.'); throw err; });
        await putLocal('cases', { ...fresh, sync_status: 'SYNCED' });
        return api<any>(`/cases/${c.id}/status`, { method: 'POST', body: JSON.stringify({ version: fresh.version, target, note: null, no_pending_local_operations: (await countPending(user?.id)) === 0 }) });
      };
      let result;
      try { result = await send(); } catch (err: any) { if (err.status !== 409 || !String(err.message).includes('نسخه')) throw err; result = await send(); }
      result = { ...result, sync_status: 'SYNCED' };
      await putLocal('cases', result); await loadLocal(); setNotice('وضعیت پرونده به‌روزرسانی شد.');
    } catch (e: any) { setNotice(e.message); }
  }

  async function editExpense(e: Expense, amountText: string, descriptionText: string): Promise<boolean> {
    if (!serverReachable() || !hasToken()) { setNotice('اصلاح هزینه فقط در حالت متصل به سرور ممکن است.'); return false; }
    const amount = parseAmount(amountText);
    if (!Number.isSafeInteger(amount) || amount < 0) { setNotice('مبلغ باید عدد صحیح و غیرمنفی به ریال باشد.'); return false; }
    try {
      const result = await api<any>(`/expenses/${e.id}`, { method: 'PATCH', body: JSON.stringify({ amount_rial: amount, description: descriptionText.trim() || null, version: (e as any).version ?? 1 }) });
      if (!singleUser) await putLocal('expenses', { ...result, sync_status: 'SYNCED' });
      await loadLocal(); setNotice(`مبلغ هزینه به ${money(amount)} اصلاح شد.`); return true;
    } catch (err: any) { setNotice(err.status === 409 ? `${err.message}؛ ${singleUser ? 'صفحه را بازخوانی' : 'اطلاعات را همگام‌سازی'} و دوباره تلاش کنید.` : err.message); return false; }
  }

  async function deleteExpense(e: Expense) {
    if (!serverReachable() || !hasToken()) { setNotice('حذف هزینه فقط در حالت متصل به سرور ممکن است.'); return; }
    if (!confirm(tr(`هزینه «${e.category_name}» به مبلغ ${money(e.amount_rial)} حذف شود؟ این عمل در سوابق ثبت می‌شود.`))) return;
    try {
      await api(`/expenses/${e.id}`, { method: 'DELETE' });
      if (!singleUser) await deleteLocal('expenses', e.id); await loadLocal(); setNotice('هزینه حذف شد.');
    } catch (err: any) { setNotice(err.message); }
  }

  async function updateCategory(id: string, body: any) {
    if (!hasToken() || user?.role !== 'ADMIN') throw new Error('فقط مدیر سیستم می‌تواند دسته هزینه را ویرایش کند.');
    const result = await api<any>(`/categories/${id}`, { method: 'PATCH', body: JSON.stringify(body) });
    if (!singleUser) { if (result.is_active) await putLocal('categories', result); else await deleteLocal('categories', result.id); }
    await loadLocal(); setNotice(result.is_active ? 'دسته هزینه به‌روزرسانی شد.' : 'دسته هزینه غیرفعال شد.');
    return result;
  }

  async function resolveQueueItem(item: QueueItem, strategy: 'SERVER' | 'REAPPLY' | 'DISCARD') {
    if (!serverReachable() || !hasToken()) { setNotice('برای حل تعارض باید به سرور متصل و وارد سامانه باشید.'); return; }
    try {
      const message = await resolveConflict(item, strategy);
      await loadLocal(); setNotice(message);
    } catch (error: any) { setNotice(`حل تعارض انجام نشد: ${error.message}`); }
  }

  async function exportCases(ids: string[], recipientId: string, tags: string[], notes: string) {
    if (!ids.length) { setNotice('حداقل یک تریلی آماده حسابداری انتخاب کنید.'); return; }
    if (!recipientId) { setNotice('حسابدار گیرنده را انتخاب کنید.'); return; }
    // Reuse the same Idempotency-Key for the same set of cases until the export succeeds, so a retry
    // after a network drop replays the archive instead of failing with 409 (cases already EXPORTED).
    const keyName = `gm_export_key:${recipientId}:${[...ids].sort().join(',')}`;
    const key = localStorage.getItem(keyName) || uuid(); localStorage.setItem(keyName, key);
    try { const blob = await api<Blob>('/accounting/export', { method: 'POST', headers: { 'Idempotency-Key': key }, body: JSON.stringify({ case_ids: ids, recipient_id: recipientId, tags, notes: notes || null }) });
      const href = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = href; a.download = `Gomrok-Accounting-${fileStampNow()}.zip`; document.body.appendChild(a); a.click(); a.remove(); setTimeout(()=>URL.revokeObjectURL(href), 60000);
      localStorage.removeItem(keyName);
      if (!singleUser) await refreshLocalCache(); await loadLocal(); setNotice(singleUser ? `بسته حسابداری ${formatNumber(ids.length)} تریلی ساخته و دریافت شد.` : `${formatNumber(ids.length)} تریلی به صندوق حسابدار ارسال شد.`);
    } catch (e: any) { setNotice(`ساخت بسته حسابداری ناموفق بود: ${e.message || 'اتصال به سرویس داخلی برقرار نشد'}`); }
  }

  async function sendDevicePackage() {
    setBusy(true);
    try { if(transferPassphrase.length<12) throw new Error('برای حفاظت از اطلاعات، رمز بسته باید حداقل ۱۲ نویسه باشد.'); const pkg = await createDevicePackage(); const encrypted=await encryptDevicePackage(pkg,transferPassphrase); downloadDevicePackage(encrypted); setNotice(`${formatNumber(pkg.records.cases.length)} پرونده و اسناد وابسته در بسته رمزگذاری‌شده آماده شد. این ارسال یک‌طرفه است و نسخه اصلاح‌شده به گوشی بازنمی‌گردد.`); }
    catch (e:any) { setNotice(e.message || 'ساخت بسته انتقال ناموفق بود.'); }
    finally { setBusy(false); }
  }

  async function createCategory(form: FormData) {
    if (!hasToken() || user?.role !== 'ADMIN') throw new Error('فقط مدیر سیستم می‌تواند دسته هزینه تعریف کند.');
    const type = String(form.get('expense_type')); const defaultText = String(form.get('default_amount_rial') || '').trim();
    const amount = defaultText ? parseAmount(defaultText) : null;
    if (amount !== null && (!Number.isSafeInteger(amount) || amount < 0)) throw new Error('مبلغ پیش‌فرض باید عدد صحیح و غیرمنفی باشد.');
    const body = { name: String(form.get('name')).trim(), expense_type: type, default_amount_rial: amount, amount_editable: form.get('amount_editable') === 'on', requires_attachment: form.get('requires_attachment') === 'on', is_active: true, sort_order: Number(form.get('sort_order') || 0), description: String(form.get('description') || '') || null, effective_from: new Date().toISOString() };
    const result = await api<any>('/categories', { method: 'POST', body: JSON.stringify(body) }); if (!singleUser) await putLocal('categories', result); await loadLocal(); setNotice('دسته هزینه ثبت شد.');
  }

  async function startUpdateDownload() {
    if (!updateInfo || updateFlow?.stage === 'downloading') return;
    setUpdateFlow({ stage: 'downloading' });
    try {
      const result = await downloadUpdateApk(updateInfo.url);
      setUpdateFlow({ stage: 'guide', path: result.path, sameSignature: result.sameSignature });
    } catch (error: any) {
      setUpdateFlow({ stage: 'error', error: error?.message || 'دانلود بروزرسانی انجام نشد.' });
    }
  }
  async function openUpdateInstaller() {
    if (!updateInfo || !updateFlow?.path) return;
    try {
      const result = await installDownloadedUpdate(updateFlow.path);
      if (result.needsPermission) setUpdateFlow({ ...updateFlow, needsPermission: true });
      else setNotice('پنجرهٔ نصب اندروید باز شد؛ «نصب» را بزنید.');
    } catch (error: any) {
      setNotice(error?.message || 'باز کردن پنجرهٔ نصب انجام نشد.');
    }
  }
  function closeUpdate() { setUpdateInfo(null); setUpdateFlow(null); }
  function openCaseFromSearch(caseId: string) { setQuery(''); setSelected(caseId); setView('cases'); }

  if (!user) {
    // The single-user edition opens its own database; every other build waits for the server's answer, so the phone must not talk about a local database.
    if (modeLoading || (singleUser && mode?.auto_login && !autoError)) return <div className="login-screen"><div className="login-card"><div className="brand-mark big">گ</div><h1>سامانه جامع مدیریت عملیات گمرکی</h1><p>{singleUser ? 'در حال آماده‌سازی پایگاه داده اختصاصی…' : 'در حال بررسی اتصال به سرور…'}</p></div></div>;
    return <LoginScreen onSubmit={handleLogin} onServerChange={handleServerChange} systems={systems} error={loginError} online={online} mode={mode} autoError={autoError} onRetry={() => setAutoError('')} biometricReady={bioReady} biometricBusy={bioBusy} onBiometric={handleBiometricLogin} />;
  }

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark">گ</div><div><b>مدیریت عملیات گمرکی</b><small>Gomrok Management</small></div></div>
      <nav>
        {can('dashboard') && <NavButton active={view==='dashboard'} onClick={()=>setView('dashboard')} icon="dashboard" short="داشبورد">داشبورد</NavButton>}
        <NavButton active={view==='search'} onClick={()=>setView('search')} icon="search" short="جست‌وجو">جست‌وجوی سراسری</NavButton>
        {can('cases') && <NavButton active={view==='cases'} onClick={()=>setView('cases')} icon="cases" short={tr("تریلی‌ها")}>{tr("پرونده‌های تریلی")}</NavButton>}
        {can('new-case') && <NavButton active={view==='new-case'} onClick={()=>setView('new-case')} icon="new-case" short={tr("ثبت تریلی")}>{tr("ثبت تریلی جدید")}</NavButton>}
        {can('expense') && <NavButton active={view==='expense'} onClick={()=>setView('expense')} icon="expense" short={tr("هزینه")}>{tr("ثبت سریع هزینه")}</NavButton>}
        {can('receipt') && <NavButton active={view==='receipt'} onClick={()=>setView('receipt')} icon="receipt" short={tr("واریزی")}>{tr("ثبت واریزی")}</NavButton>}
        {can('banks') && <NavButton active={view==='banks'} onClick={()=>setView('banks')} icon="banks" short="حساب‌ها">حساب‌ها و صورتحساب</NavButton>}
        {can('accounting') && <NavButton active={view==='accounting'} onClick={()=>setView('accounting')} icon="accounting" short="صندوق">صندوق حسابداری</NavButton>}
        {can('transfer') && !singleUser && <NavButton active={view==='transfer'} onClick={()=>setView('transfer')} icon="transfer" short="ارسال">ارسال اطلاعات روزانه</NavButton>}
        {!singleUser && can('imports') && <NavButton active={view==='imports'} onClick={()=>setView('imports')} icon="imports" short="دریافت">دریافت و تأیید گوشی</NavButton>}
        {can('sync') && !singleUser && <NavButton active={view==='sync'} onClick={()=>setView('sync')} icon="sync" short="صف">صف همگام‌سازی</NavButton>}
        {can('reports') && <NavButton active={view==='reports'} onClick={()=>setView('reports')} icon="reports" short="گزارش">گزارش‌ها</NavButton>}
        {user.role === 'ADMIN' && !singleUser && activeSystem?.is_default !== false && <NavButton active={view==='systems'} onClick={()=>setView('systems')} icon="systems" short="سیستم‌ها">سیستم‌ها و سازمان‌ها</NavButton>}
        {['ADMIN', 'OPERATIONS_MANAGER'].includes(user.role) && <NavButton active={view==='labels'} onClick={()=>setView('labels')} icon="labels" short="عناوین">عناوین و برچسب‌ها</NavButton>}
        {user.role === 'ADMIN' && <NavButton active={view==='settings'} onClick={()=>setView('settings')} icon="settings" short="تنظیمات">{tr("تنظیمات و هزینه‌ها")}</NavButton>}
        {user.role === 'ADMIN' && !singleUser && <NavButton active={view==='users'} onClick={()=>setView('users')} icon="users" short="کاربران">کاربران و نشست‌ها</NavButton>}
        <NavButton active={view==='account'} onClick={()=>setView('account')} icon="account" short="حساب من">{singleUser ? 'حساب من و قفل برنامه' : 'حساب من / تغییر رمز'}</NavButton>
        {user.role === 'ADMIN' && can('diagnostics') && <NavButton active={view==='diagnostics'} onClick={()=>setView('diagnostics')} icon="diagnostics" short="عیب‌یابی">عیب‌یابی</NavButton>}
        {user.role === 'ADMIN' && <NavButton active={view==='errors'} onClick={()=>setView('errors')} icon="errors" short="خطاها">دیده‌بان خطا</NavButton>}
      </nav>
      <div className="sidebar-bottom"><div className="user-card"><div className="avatar">{user.full_name?.slice(0,1) || 'ک'}</div><div className="user-info"><b>{user.full_name}</b><small>{singleUser ? 'مالک · همه بخش‌ها' : `${ROLE_LABELS[user.role] || user.role}${user.user_code ? ` · ${user.user_code}` : ''}`}</small></div></div>{(!singleUser || mode?.lock_enabled) && <button className="logout" onClick={signOut}>{singleUser ? 'قفل برنامه' : 'خروج از حساب'}</button>}</div>
    </aside>
    <main className="main-area">
      {updateInfo && !updateFlow && (
        <div className="notice" role="status">
          <span>نسخهٔ تازه {updateInfo.version} برای Android موجود است.</span>
          <button className="primary" onClick={startUpdateDownload}>دانلود</button>
          <button onClick={closeUpdate}>×</button>
        </div>
      )}
      {updateInfo && updateFlow && (
        <div className="panel" style={{ margin: '14px 24px 0' }}>
          {updateFlow.stage === 'downloading' && <p style={{ margin: 0 }}>در حال دانلود بروزرسانی نسخه {updateInfo.version}…</p>}
          {updateFlow.stage === 'error' && (<>
            <p style={{ margin: 0 }}>دانلود بروزرسانی انجام نشد: {updateFlow.error}</p>
            <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
              <button className="primary" onClick={startUpdateDownload}>تلاش دوباره</button>
              <button className="secondary" onClick={() => window.open(updateInfo.url, '_system')}>دانلود در مرورگر</button>
              <button className="secondary" onClick={closeUpdate}>بستن</button>
            </div>
          </>)}
          {updateFlow.stage === 'guide' && (<>
            <h2>راهنمای نصب نسخه {updateInfo.version}</h2>
            <p className="muted">فایل بروزرسانی دانلود شد. برای نصب:</p>
            <ol style={{ margin: '8px 0', paddingInlineStart: 20, fontSize: 12, lineHeight: 2 }}>
              <li>دکمهٔ «نصب» را بزنید.</li>
              <li>اگر اندروید اجازهٔ نصب از این برنامه را خواست، آن را روشن کنید.</li>
              <li>در پنجرهٔ اندروید، «نصب» را بزنید.</li>
            </ol>
            {updateFlow.sameSignature === false && (
              <div className="warning">امضای این نسخه با نسخهٔ نصب‌شده روی گوشی یکی نیست، بنابراین نسخهٔ جدید روی اپ فعلی نصب نمی‌شود. ابتدا اپ قدیمی را حذف کنید (اطلاعات ذخیره‌شده روی سرور از بین نمی‌رود؛ اگر مورد ارسال‌نشده دارید، اول صف همگام‌سازی را خالی کنید) و سپس دکمهٔ «نصب» را بزنید. بعد از نصب، یک بار با نام کاربری و رمز وارد شوید و نشانی سرور را وارد کنید.</div>
            )}
            {updateFlow.needsPermission && (
              <div className="warning">صفحهٔ «نصب برنامه‌های ناشناس» باز شد. گزینهٔ «اجازه دادن از این منبع» را روشن کنید، به برنامه برگردید و دوباره دکمهٔ «نصب» را بزنید.</div>
            )}
            <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
              <button className="primary" onClick={openUpdateInstaller}>نصب</button>
              <button className="secondary" onClick={closeUpdate}>بستن</button>
            </div>
          </>)}
        </div>
      )}
      <header className="topbar"><div className="mobile-brand">سامانه مدیریت عملیات گمرکی</div><div className="top-status">{!singleUser && activeSystem && <span className="queue-badge">سیستم: {activeSystem.name}</span>}{singleUser ? <span className="network on"><i />نسخه تک‌کاربره · پایگاه داده اختصاصی</span> : <span className={`network ${online?'on':'off'}`}><i />{online?'متصل به اینترنت':'حالت آفلاین'}</span>}{!singleUser && <span className="queue-badge">صف همگام‌سازی: {pending}</span>}{!singleUser && <button className="sync-btn" onClick={() => syncNow()} disabled={busy || !online || !hasToken()}>{busy?'در حال همگام‌سازی…':'همگام‌سازی ↻'}</button>}</div></header>
      {notice && <div className="notice" role="status"><span>{notice}</span><button onClick={()=>setNotice('')}>×</button></div>}
      {view==='dashboard' && <Dashboard cases={cases} totals={totals} pending={pending} onGo={setView} canCreate={can('new-case')} singleUser={singleUser} />}
      {view==='search' && <GlobalSearchPage onOpenCase={openCaseFromSearch} onOpenBanks={()=>setView('banks')} />}
      {view==='cases' && <CasesPage cases={filteredCases} query={query} setQuery={setQuery} selected={selectedCase} onSelect={(c: TruckCase)=>setSelected(c.id)} onTransition={transitionCase} user={user} singleUser={singleUser} onDeleteCase={deleteCaseNow} onUpload={uploadCaseDocument} onEditCase={editCase} onEditExpense={editExpense} onDeleteExpense={deleteExpense} attachments={attachments} />}
      {view==='new-case' && can('new-case') && <NewCasePage onSubmit={createCase} drivers={drivers} owners={owners} singleUser={singleUser} />}
      {view==='expense' && can('expense') && <ExpensePage cases={cases} categories={categories} onSubmit={createExpense} singleUser={singleUser} />}
      {view==='receipt' && can('receipt') && <ReceiptPage cases={cases} onNotice={setNotice} onChanged={async()=>{ if (!singleUser) await refreshLocalCache(); await loadLocal(); }} />}
      {view==='banks' && can('banks') && <BanksPage onNotice={setNotice} user={user} />}
      {view==='accounting' && <AccountingInbox cases={cases} onExport={exportCases} user={user} singleUser={singleUser} onChanged={async()=>{ if (!singleUser) await refreshLocalCache(); await loadLocal(); }} />}
      {view==='transfer' && <TransferPage user={user} onNotice={setNotice} passphrase={transferPassphrase} setPassphrase={setTransferPassphrase} busy={busy} onSendDevicePackage={sendDevicePackage} />}
      {view==='imports' && can('imports') && <ImportReviewPage user={user} online={online} onNotice={setNotice} />}
      {view==='sync' && <SyncPage items={queue} onRefresh={loadLocal} onSync={syncNow} onResolve={resolveQueueItem} online={online} />}
      {view==='reports' && <ReportsPage user={user} />}
      {view==='labels' && ['ADMIN', 'OPERATIONS_MANAGER'].includes(user.role) && <LabelsPage onSaved={applyLabels} />}
      {view==='settings' && <SettingsPage categories={categories} onSubmit={createCategory} onUpdate={updateCategory} user={user} />}
      {view==='users' && user.role === 'ADMIN' && <AdminUsersPage moduleRules={moduleRules} onModulesSaved={setModuleRules} />}
      {view==='diagnostics' && user.role === 'ADMIN' && <DiagnosticsPage />}
      {view==='errors' && user.role === 'ADMIN' && <ErrorMonitorPage />}
      {view==='systems' && user.role === 'ADMIN' && !singleUser && activeSystem?.is_default !== false && <SystemsPage />}
      {view==='account' && <AccountPage user={user} mode={mode} onModeChange={setMode} />}
      <footer className="footer-note">واحد پول: ریال <span>•</span> تاریخ‌ها در نمایش به تقویم فارسی تبدیل می‌شوند <span>•</span> {singleUser ? 'همه اطلاعات در پایگاه داده اختصاصی همین رایانه ذخیره می‌شود؛ از بخش تنظیمات پشتیبان بگیرید.' : 'اطلاعات آفلاین تا زمان تأیید سرور فقط روی همین دستگاه در دسترس است.'}</footer>
    </main>
  </div>;
}

function LoginScreen({ onSubmit, onServerChange, systems, error, online, mode, autoError, onRetry, biometricReady, biometricBusy, onBiometric }: { onSubmit: (e: React.FormEvent<HTMLFormElement>)=>void; onServerChange?: (url: string) => void; systems: SystemInfo[]; error: string; online: boolean; mode: AppMode | null; autoError: string; onRetry: () => void; biometricReady?: boolean; biometricBusy?: boolean; onBiometric?: () => void }) {
  const single = Boolean(mode?.single_user);
  const savedSlug = getSystemSlug();
  const defaultSlug = systems.some((item) => item.slug === savedSlug)
    ? savedSlug : (systems.find((item) => item.is_default)?.slug || systems[0]?.slug || '');
  if (single && mode?.auto_login) {
    // Automatic sign-in failed (for example the built-in service stopped): show why, with the diagnostics.
    return <div className="login-screen"><div className="login-card"><div className="brand-mark big">گ</div><h1>سامانه جامع مدیریت عملیات گمرکی</h1><p>ورود خودکار انجام نشد.</p><div className="error">{autoError}</div><details><summary>عیب‌یابی اتصال</summary><ConnectionDiagnostics /></details><button className="primary full" type="button" onClick={onRetry}>تلاش دوباره</button></div></div>;
  }
  return <div className="login-screen"><form className="login-card" onSubmit={onSubmit}><div className="brand-mark big">گ</div><h1>سامانه جامع مدیریت عملیات گمرکی</h1>
    <p>{single ? 'برنامه قفل است؛ رمز عبور مالک را وارد کنید.' : 'برای ورود، نام کاربری و رمز عبور خود را وارد کنید.'}</p>
    {!online && !desktopBridge() && <div className="warning">{isNativeAndroid() ? 'سرور در دسترس نیست. اگر قبلاً با این گوشی وارد شده‌اید، با همان نام کاربری و رمز می‌توانید آفلاین وارد شوید.' : 'اتصال اینترنت برقرار نیست. برای ورود اولیه یا تمدید نشست، اتصال به سرور لازم است.'}</div>}
    {!single && systems.length > 1 && (
      <label>سیستم / سازمان
        <select key={systems.map((item) => item.slug).join(',')} name="system" defaultValue={defaultSlug}>
          {systems.map((item) => (
            <option key={item.id || item.slug} value={item.slug}>{item.name}{item.is_default ? ' (اصلی)' : ''}</option>
          ))}
        </select>
      </label>
    )}
    <label>نام کاربری<input name="username" autoComplete="username" required readOnly={single} defaultValue={single ? (mode?.owner_username || '') : ''} /></label>
    <label>رمز عبور<input name="password" type="password" autoComplete="current-password" required autoFocus={single} /></label>
    <details><summary>عیب‌یابی اتصال</summary><ConnectionDiagnostics /></details>
    {!single && <label>نشانی سرور<input name="server_url" dir="ltr" placeholder="192.168.1.10:8000" defaultValue={getApiBase()} onBlur={(event) => onServerChange?.(event.currentTarget.value)} /><small>اگر نشانی رایانهٔ سرور عوض شده است، اینجا وارد کنید.</small></label>}
    {error && <div className="error">{error}</div>}
    <button className="primary full" disabled={!online && !desktopBridge() && !isNativeAndroid()}>ورود به سامانه</button>
    {biometricReady && <button type="button" className="secondary full" onClick={onBiometric} disabled={biometricBusy}>{biometricBusy ? 'در انتظار اثر انگشت…' : 'ورود با اثر انگشت'}</button>}
    {!single && <small>ارتباط رمزگذاری‌شده در استقرار واقعی باید از طریق HTTPS انجام شود.</small>}</form></div>;
}
const NAV_ICON: Record<string, React.ReactNode> = {
  dashboard: <><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></>,
  cases: <><path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h4"/></>,
  'new-case': <><rect x="3" y="3" width="18" height="18" rx="4"/><path d="M12 8v8M8 12h8"/></>,
  expense: <><path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/></>,
  receipt: <><path d="M12 3v10"/><path d="M8 9l4 4 4-4"/><path d="M4 16v5h16v-5"/></>,
  banks: <><path d="M3 9l9-6 9 6"/><path d="M5 10v9h14v-9"/><path d="M9 19v-5h6v5"/></>,
  accounting: <><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="12" cy="12" r="3"/><path d="M12 12h.01"/></>,
  transfer: <><path d="M4 16v5h16v-5"/><path d="M12 16V4"/><path d="M7 9l5-5 5 5"/></>,
  imports: <><path d="M4 16v5h16v-5"/><path d="M12 4v11"/><path d="M7 10l5 5 5-5"/></>,
  sync: <><path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5h-5"/></>,
  reports: <><path d="M5 20V12M12 20V6M19 20v-6"/><path d="M3 20h18"/></>,
  settings: <><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9L17 7M7 17l-2.1 2.1"/></>,
  labels: <><path d="M3 12V4h8l10 10-8 8z"/><circle cx="7.5" cy="8.5" r="1.5"/></>,
  users: <><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.5 3-6 6.5-6s6.5 2.5 6.5 6"/><path d="M17 4.7a3.5 3.5 0 0 1 0 6.6"/><path d="M18.5 14.6c2 .8 3 2.8 3 5.4"/></>,
  account: <><circle cx="8" cy="15" r="4"/><path d="M11 12l9-9"/><path d="M16 4h4v4"/></>,
  systems: <><path d="M4 21V5l8-3 8 3v16"/><path d="M9 9h1M14 9h1M9 13h1M14 13h1M10 21v-4h4v4"/></>,
  diagnostics: <><path d="M2 12h4l2-5 3 10 2-5h9"/></>,
  errors: <><path d="M12 3l9 17H3z"/><path d="M12 9v5M12 17h.01"/></>,
  search: <><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></>,
};
function NavButton({ active, onClick, icon, short, children }: any) {
  const shortText = short || children;
  return <button className={`nav-button ${active?'active':''}`} onClick={onClick} title={tr(String(shortText))}>
    <span className="nav-icon"><svg viewBox="0 0 24 24" aria-hidden="true">{NAV_ICON[icon] || null}</svg></span>
    <span className="nav-text">{tr(String(children))}</span>
    <span className="nav-mini">{tr(String(shortText))}</span>
  </button>;
}
function PageTitle({ title, subtitle, action }: any) { return <div className="page-title"><div><h1>{tr(String(title || ''))}</h1>{subtitle && <p>{tr(String(subtitle))}</p>}</div>{action}</div>; }
function Dashboard({ cases, totals, pending, onGo, canCreate, singleUser }: any) {
  const [dash, setDash] = useState<DashboardReport | null>(null);
  const [dashPeriod, setDashPeriod] = useState<'month' | 'year'>('month');
  const [dashAnchor, setDashAnchor] = useState('');
  const [dashLoading, setDashLoading] = useState(false);
  const [dashDownloading, setDashDownloading] = useState('');
  const [dashError, setDashError] = useState('');
  function dashQuery(): URLSearchParams | null {
    const params = new URLSearchParams({ period: dashPeriod });
    const anchorText = dashAnchor.trim();
    if (anchorText) {
      try { params.set('anchor', jalaliDateToIsoRange(anchorText, false)); }
      catch (e: any) { setDashError(e?.message || 'تاریخ مرجع معتبر نیست.'); return null; }
    }
    return params;
  }
  async function loadDash() {
    if (!hasToken()) return;
    const params = dashQuery(); if (!params) return;
    setDashLoading(true); setDashError('');
    try { setDash(await api<DashboardReport>(`/reports/dashboard?${params}`)); }
    catch (e: any) { setDashError(e?.message || 'دریافت آمار داشبورد انجام نشد.'); } finally { setDashLoading(false); }
  }
  async function downloadDash(format: 'xlsx' | 'pdf') {
    if (!hasToken()) return;
    const params = dashQuery(); if (!params) return;
    setDashDownloading(format); setDashError('');
    try { saveReportBlob(await api<Blob>(`/reports/dashboard/export.${format}?${params}`), `Gomrok-dashboard.${format}`); }
    catch (e: any) { setDashError(e?.message || 'دریافت خروجی داشبورد انجام نشد.'); } finally { setDashDownloading(''); }
  }
  useEffect(() => { void loadDash(); }, [dashPeriod]);
  const recent = cases.slice(0,6);
  const debtors = cases.filter((c: TruckCase) => caseBalance(c) > 0).sort((a: TruckCase, b: TruckCase) => caseBalance(b) - caseBalance(a));
  const totalDebt = debtors.reduce((sum: number, c: TruckCase) => sum + caseBalance(c), 0);
  const stalled = cases.filter((c: TruckCase) => !['EXPORTED','CLOSED'].includes(c.status))
    .map((c: TruckCase) => ({ c, days: Math.floor((Date.now() - new Date(c.entry_at).getTime()) / 86400000) }))
    .filter((x: any) => x.days >= STALLED_AFTER_DAYS)
    .sort((a: any, b: any) => b.days - a.days);
  return <section className="content"><PageTitle title="داشبورد عملیاتی" subtitle="نمای کلی وضعیت ورود و ترخیص کشنده‌ها" action={canCreate ? <button className="primary" onClick={()=>onGo('new-case')}>{tr('＋ ثبت تریلی جدید')}</button> : null} />
    <div className="stats-grid"><Stat title={tr("پرونده‌های امروز")} value={totals.today} icon="▤"/><Stat title="در حال ترخیص" value={totals.active} icon="◷"/><Stat title="آماده حسابداری" value={totals.ready} icon="✓"/><Stat title="ارسال‌شده" value={totals.exported} icon="⇧"/></div>
    {hasToken() && <div className="panel">
      <div className="panel-head"><div><h2>داشبورد آماری و مقایسه دوره‌ها</h2><p>کارت‌های آماری دوره انتخابی در برابر دوره قبل، مطالبات باز و نمودار روند ۱۲ ماه اخیر؛ مبالغ به ریال.</p></div>{dash && <div className="dashboard-pair"><b>{faNum(dash.current.label)}</b><span>در برابر</span><b>{faNum(dash.previous.label)}</b></div>}</div>
      <div className="dashboard-controls">
        <Field label="دوره مقایسه"><select value={dashPeriod} onChange={e => setDashPeriod(e.target.value as 'month' | 'year')}><option value="month">ماهانه (مقایسه با ماه قبل)</option><option value="year">سالانه (مقایسه با سال قبل)</option></select></Field>
        <Field label="تاریخ مرجع (خالی = امروز)"><JalaliDateInput value={dashAnchor} onChange={setDashAnchor} placeholder="۱۴۰۵/۱۰/۰۴" /></Field>
        <div className="inline-actions">
          <button className="secondary" type="button" disabled={dashLoading || !!dashDownloading} onClick={() => loadDash()}>{dashLoading ? 'در حال محاسبه…' : 'به‌روزرسانی'}</button>
          <button className="secondary" type="button" disabled={dashLoading || !!dashDownloading} onClick={() => downloadDash('xlsx')}>{dashDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel'}</button>
          <button className="secondary" type="button" disabled={dashLoading || !!dashDownloading} onClick={() => downloadDash('pdf')}>{dashDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF'}</button>
        </div>
      </div>
      {dashError && <p className="dashboard-error" role="alert">{dashError}</p>}
      {dash ? <>
        <p className="muted dashboard-range">دوره: {faNum(dash.current.label)} ({faNum(dash.current.from_jalali)} تا {faNum(dash.current.to_jalali)}) · دوره قبل: {faNum(dash.previous.label)} ({faNum(dash.previous.from_jalali)} تا {faNum(dash.previous.to_jalali)}) · تاریخ مرجع: {faNum(dash.anchor_jalali)}</p>
        <div className="dashboard-cards">
          <DashCard title={tr("پرونده‌های دوره")} icon="▤" card={dash.cards.case_count} kind="count" />
          <DashCard title={tr("هزینه‌های دوره")} icon="◈" card={dash.cards.expenses_rial} />
          <DashCard title={tr("واریزی‌های دوره")} icon="◉" card={dash.cards.receipts_rial} />
          <DashCard title={tr("خالص واریزی منهای هزینه")} icon="Σ" card={dash.cards.balance_rial} signed />
          <DashCard title="مطالبات باز" icon="!" card={dash.cards.open_debt_rial} />
        </div>
        <h3 className="dashboard-trend-title">نمودار روند ۱۲ ماه اخیر</h3>
        <p className="muted dashboard-trend-note">{tr("ماه‌ها بر اساس تقویم شمسی؛ سبز: واریزی‌ها، قرمز: هزینه‌ها، عدد زیر هر ماه: تعداد پرونده.")}</p>
        <CashTrendChart trend={dash.trend} />
      </> : dashLoading ? <p className="muted">در حال دریافت آمار داشبورد…</p> : null}
    </div>}
    {stalled.length > 0 && <div className="panel stalled-panel"><div className="panel-head"><div><h2>{tr("هشدار پرونده‌های معطل")}</h2><p>{tr("پرونده‌هایی که بیش از")} {formatNumber(STALLED_AFTER_DAYS)} روز در جریان مانده‌اند</p></div><b className="amount-due">{formatNumber(stalled.length)} {tr("پرونده")}</b></div>
      <div className="table-wrap"><table className="stalled-table"><thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("راننده")}</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>وضعیت</th><th>مدت انتظار</th></tr></thead><tbody>{stalled.map(({ c, days }: any)=><tr key={c.id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.driver?.full_name || '—'}</td><td>{c.cargo_owner?.name || '—'}</td><td>{dateText(c.entry_at)}</td><td><Status status={c.status}/></td><td className="amount-due">{formatNumber(days)} روز</td></tr>)}</tbody></table></div>
    </div>}
    <div className="panel"><div className="panel-head"><div><h2>{tr("آخرین پرونده‌ها")}</h2><p>آخرین عملیات ثبت‌شده روی این دستگاه</p></div><button className="text-button" onClick={()=>onGo('cases')}>مشاهده همه</button></div>
      {recent.length ? <div className="table-wrap"><table className="recent-table"><thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("راننده")}</th><th>تاریخ ورود</th><th>وضعیت</th><th>{tr("جمع هزینه‌ها")}</th><th>مانده</th></tr></thead><tbody>{recent.map((c: TruckCase)=><tr key={c.id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.driver?.full_name || '—'}</td><td>{dateText(c.entry_at)}</td><td><Status status={c.status}/></td><td>{money(c.total_expenses_rial || (c.expenses||[]).reduce((s,e)=>s+e.amount_rial,0))}</td><td className={caseBalance(c) > 0 ? 'amount-due' : undefined}>{signedMoney(caseBalance(c))}</td></tr>)}</tbody></table></div> : <EmptyState title={tr("هنوز پرونده‌ای ثبت نشده است")} text="با ثبت اولین کشنده، اطلاعات عملیاتی اینجا نمایش داده می‌شود."/>}
    </div>
    <div className="panel"><div className="panel-head"><div><h2>{tr("پرونده‌های بدهکار")}</h2><p>{tr("پرونده‌هایی که واریزی آن‌ها کمتر از جمع هزینه‌هاست")}</p></div><span>{formatNumber(debtors.length)} {tr("پرونده ·")} <b className="amount-due">{money(totalDebt)}</b></span></div>
      {debtors.length ? <div className="table-wrap"><table className="debtors-table"><thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("صاحب بار")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("واریزی")}</th><th>مانده</th></tr></thead><tbody>{debtors.map((c: TruckCase)=><tr key={c.id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.cargo_owner?.name || '—'}</td><td>{money(c.total_expenses_rial || (c.expenses||[]).reduce((s,e)=>s+e.amount_rial,0))}</td><td>{money(c.total_receipts_rial || 0)}</td><td className="amount-due">{signedMoney(caseBalance(c))}</td></tr>)}</tbody></table></div> : <EmptyState title={tr("پرونده بدهکاری وجود ندارد")} text={tr("مانده همه پرونده‌ها صفر یا منفی است.")}/>}
    </div><div className="bottom-grid">{singleUser ? <div className="panel compact"><h3>آماده ارسال به حسابداری</h3><div className="sync-count">{formatNumber(totals.ready)}<small>{tr('تریلی')}</small></div><button className="secondary" onClick={()=>onGo('accounting')}>ساخت بسته حسابداری</button></div> : <div className="panel compact"><h3>وضعیت همگام‌سازی</h3><div className="sync-count">{formatNumber(pending)}<small>عملیات در صف</small></div><p className="muted">عملیات آفلاین تا دریافت تأیید سرور، همگام‌شده محسوب نمی‌شوند.</p></div>}{canCreate && <div className="panel compact"><h3>میانبرهای عملیات</h3><div className="shortcuts"><button onClick={()=>onGo('new-case')}>ثبت کشنده</button><button onClick={()=>onGo('expense')}>{tr("ثبت هزینه")}</button><button onClick={()=>onGo('accounting')}>تحویل حسابداری</button></div></div>}{!canCreate && <div className="panel compact"><h3>دسترسی حسابداری</h3><p className="muted">برای دریافت بسته‌ها و ثبت تأیید دریافت، وارد بخش تحویل به حسابداری شوید.</p><button className="secondary" onClick={()=>onGo('accounting')}>مشاهده بسته‌ها</button></div>}</div>
  </section>;
}
function Stat({ title, value, icon }: any) { return <div className="stat-card"><div className="stat-icon">{icon}</div><div><small>{tr(String(title || ''))}</small><strong>{formatNumber(value)}</strong></div></div>; }
function DashCard({ title, icon, card, kind = 'money', signed = false }: { title: string; icon: string; card: DashboardCard; kind?: 'money' | 'count'; signed?: boolean }) {
  const show = (value: number) => kind === 'count' ? formatNumber(value) : signed ? signedMoney(value) : money(value);
  const delta = card.delta_percent;
  const direction = delta === null ? '' : delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat';
  return <div className="dash-card">
    <div className="dash-card-top"><span className="stat-icon">{icon}</span><small>{tr(title)}</small></div>
    <strong className={signed && card.value < 0 ? 'amount-due' : undefined}>{show(card.value)}</strong>
    <div className="dash-card-foot">
      {card.previous !== null
        ? <>            <span>{tr('دوره قبل')}: {show(card.previous)}</span>{delta !== null ? <span className={`dash-delta ${direction}`}>{delta > 0 ? '▲' : delta < 0 ? '▼' : '•'} {percentNumber(Math.abs(delta))}٪</span> : <span className="dash-delta flat">بدون مقایسه (دوره قبل صفر)</span>}</>
        : <span>مانده فعلی مطالبات باز؛ بدون مقایسه دوره قبل</span>}
    </div>
  </div>;
}
function CashTrendChart({ trend }: { trend: DashboardReport['trend'] }) {
  const max = Math.max(1, ...trend.flatMap(m => [m.expenses_rial, m.receipts_rial]));
  const barHeight = (value: number) => value > 0 ? Math.max(3, Math.round(value / max * 120)) : 0;
  return <div className="trend-chart" role="img" aria-label={tr('نمودار روند ۱۲ ماه هزینه‌ها و واریزی‌ها')}>
    {trend.map(m => <div className="trend-col" key={m.key} title={tr(`${faNum(m.label)} — هزینه: ${money(m.expenses_rial)} — واریزی: ${money(m.receipts_rial)} — ${formatNumber(m.case_count)} پرونده`)}>
      <div className="trend-bars">
        <span className="trend-bar expense" style={{ height: barHeight(m.expenses_rial) }} />
        <span className="trend-bar receipt" style={{ height: barHeight(m.receipts_rial) }} />
      </div>
      <small className="trend-month">{faNum(m.label)}</small>
      <small className="trend-count">{formatNumber(m.case_count)} {tr("پرونده")}</small>
    </div>)}
  </div>;
}
function Status({ status }: {status:string}) { return <span className={`status status-${status}`}>{statusNames[status] || status}</span>; }
function EmptyState({ title, text }: any) { return <div className="empty"><div>▧</div><b>{tr(String(title || ''))}</b><p>{tr(String(text || ''))}</p></div>; }

function CasesPage({ cases, query, setQuery, selected, onSelect, onTransition, user, onUpload, onEditCase, onEditExpense, onDeleteExpense, singleUser, onDeleteCase, attachments }: any) {
  return <section className="content"><PageTitle title={tr("پرونده‌های تریلی")} subtitle={tr("جستجو و مشاهده پرونده‌های ورود کشنده")} />
    <div className="panel"><div className="filters"><input className="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder={tr("جستجو بر اساس پلاک، شماره پرونده، راننده یا صاحب بار…")}/><span className="muted">{formatNumber(cases.length)} {tr("پرونده")}</span></div>
    {cases.length ? <div className="table-wrap"><table className="cases-table"><thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("راننده")}</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>وضعیت</th><th>جمع کل</th><th>مانده</th><th></th></tr></thead><tbody>{cases.map((c: TruckCase)=><tr key={c.id} className={selected?.id===c.id?'selected-row':''}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.driver?.full_name || '—'}</td><td>{c.cargo_owner?.name || '—'}</td><td>{dateText(c.entry_at)}</td><td><Status status={c.status}/></td><td>{money(c.total_expenses_rial || (c.expenses||[]).reduce((s,e)=>s+e.amount_rial,0))}</td><td className={caseBalance(c) > 0 ? 'amount-due' : undefined}>{signedMoney(caseBalance(c))}</td><td>{c.sent_to_pc && user?.role !== 'OPERATIONS_MANAGER' && <small className="block-muted">فقط مطالعه</small>}<button className="small-button" onClick={()=>onSelect(c)}>جزئیات</button></td></tr>)}</tbody></table></div> : <EmptyState title={tr("پرونده‌ای پیدا نشد")} text={tr("عبارت جستجو را تغییر دهید یا یک پرونده جدید ثبت کنید.")}/>}</div>
    {selected && <CaseDetails key={selected.id} selected={selected} onTransition={onTransition} user={user} onUpload={onUpload} onEditCase={onEditCase} onEditExpense={onEditExpense} onDeleteExpense={onDeleteExpense} singleUser={singleUser} onDeleteCase={onDeleteCase} attachments={attachments}/>}
  </section>;
}
/** Opens the system print dialog with a one-page summary of the case. */
function printCaseSummary(c: TruckCase, docs: any[]) {
  const expenses = (c.expenses || []).slice().sort((a, b) => (a.occurred_at || '').localeCompare(b.occurred_at || ''));
  const fixed = expenses.filter(e => e.expense_type === 'FIXED').reduce((s, e) => s + e.amount_rial, 0);
  const variable = expenses.filter(e => e.expense_type === 'VARIABLE').reduce((s, e) => s + e.amount_rial, 0);
  const total = c.total_expenses_rial ?? (fixed + variable);
  const receipts = c.total_receipts_rial || 0;
  const balance = caseBalance(c);
  const rows = expenses.map(e => `<tr><td>${esc(e.category_name)}${e.description ? ` <small>(${esc(e.description)})</small>` : ''}</td><td>${e.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td><td>${esc(dateText(e.occurred_at))}</td><td>${esc(money(e.amount_rial))}</td></tr>`).join('');
  const docList = docs.length ? docs.map(d => `<li><bdi dir="ltr">${esc(d.filename || d.original_name || 'سند')}</bdi></li>`).join('') : '<li>سندی ثبت نشده است.</li>';
  // Each plate part is isolated, so the Persian letter and the word ایران do not push the digits out of order.
  const plate = parseIranPlate(c.tractor_plate);
  const plateHtml = plate
    ? [plate.left, plate.letter, plate.middle, '|', 'ایران', plate.code].map((part, i) => i === 3 ? '|' : `<bdi dir="auto">${esc(part)}</bdi>`).join(' ')
    : esc(c.tractor_plate || '—');
  const html = `<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>خلاصه پرونده ${esc(c.case_number)}</title><style>
    @page{size:A4;margin:14mm}
    *{box-sizing:border-box}
    body{font-family:Tahoma,'Segoe UI',sans-serif;font-size:12px;color:#111;margin:0}
    h1{font-size:18px;margin:0 0 2px} h2{font-size:13px;margin:16px 0 6px;border-bottom:1px solid #999;padding-bottom:3px;page-break-after:avoid}
    .head{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px}
    .head small{color:#555}
    .grid{display:grid;grid-template-columns:1fr 1fr;gap:4px 18px;margin-top:8px}
    .grid div{min-width:0} .grid div b{font-weight:700;overflow-wrap:anywhere} .grid div span{color:#555}
    table{width:100%;border-collapse:collapse;margin-top:4px}
    th,td{border:1px solid #999;padding:4px 6px;text-align:right;vertical-align:top;overflow-wrap:break-word}
    th{background:#eee;font-weight:700}
    thead{display:table-header-group} tr{page-break-inside:avoid}
    th:nth-child(2),td:nth-child(2),th:nth-child(3),td:nth-child(3),th:last-child,td:last-child{white-space:nowrap}
    td:last-child,th:last-child{direction:ltr;text-align:left}
    .totals{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px;page-break-inside:avoid}
    .totals span{white-space:nowrap}
    .due{color:#b00020;font-weight:700}
    ul{margin:4px 0;padding-right:18px} li{overflow-wrap:anywhere}
    .sign{margin-top:28px;display:flex;justify-content:space-between;color:#555;page-break-inside:avoid}
  </style></head><body>
  <div class="head"><div><h1>خلاصه پرونده ${esc(c.case_number)}</h1><small>سامانه جامع مدیریت عملیات گمرکی</small></div><div><small>تاریخ چاپ: ${esc(formatJalaliDateTime(new Date().toISOString()))}</small><br><small>وضعیت: ${esc(statusNames[c.status] || c.status)}</small></div></div>
  <div class="grid">
    <div><span>پلاک کشنده: </span><b dir="ltr">${plateHtml}</b></div>
    <div><span>تاریخ ورود: </span><b>${esc(dateText(c.entry_at))}</b></div>
    <div><span>راننده: </span><b>${blank(c.driver?.full_name)}</b></div>
    <div><span>موبایل راننده: </span><b dir="ltr">${blank(c.driver?.mobile)}</b></div>
    <div><span>صاحب بار: </span><b>${blank(c.cargo_owner?.name)}</b></div>
    <div><span>موبایل صاحب بار: </span><b dir="ltr">${blank(c.cargo_owner?.mobile)}</b></div>
    <div><span>شماره اظهارنامه: </span><b>${blank(c.declaration_number)}</b></div>
    <div><span>شرح کالا: </span><b>${blank(c.cargo_description)}</b></div>
    <div style="grid-column:1/-1"><span>توضیحات: </span><b>${blank(c.notes)}</b></div>
  </div>
  <h2>ریز هزینه‌ها (${formatNumber(expenses.length)} مورد)</h2>
  ${expenses.length ? `<table><thead><tr><th>عنوان</th><th>نوع</th><th>تاریخ</th><th>مبلغ</th></tr></thead><tbody>${rows}</tbody></table>` : '<p>هزینه‌ای ثبت نشده است.</p>'}
  <div class="totals"><span>ثابت: <b>${esc(money(fixed))}</b></span><span>متغیر: <b>${esc(money(variable))}</b></span><span>جمع هزینه‌ها: <b>${esc(money(total))}</b></span><span>جمع واریزی: <b>${esc(money(receipts))}</b></span><span class="${balance > 0 ? 'due' : ''}">مانده: <b>${balance < 0 ? `<bdi dir="ltr">${esc(formatNumber(balance))}</bdi> ریال` : esc(money(balance))}</b></span></div>
  <h2>مدارک و تصاویر (${formatNumber(docs.length)} سند)</h2><ul>${docList}</ul>
  <div class="sign"><span>امضای ثبت‌کننده: ............................</span><span>امضای حسابداری: ............................</span></div>
  </body></html>`;
  printHtmlDocument(tr(html), tr('چاپ خلاصه پرونده ممکن نشد.'));
}

/** Opens the system print dialog with the bank account summary and statement lines. */
function printBankReport(report: any, account: string, fromDate: string, toDate: string) {
  const amount = (v: number) => v < 0 ? `<bdi dir="ltr">${esc(formatNumber(v))}</bdi> ریال` : esc(money(v));
  const range = fromDate || toDate ? `${fromDate ? `از ${fromDate}` : ''}${fromDate && toDate ? ' ' : ''}${toDate ? `تا ${toDate}` : ''}` : 'همه تاریخ‌ها';
  const accountRows = report.accounts.map((a: any) => `<tr><td>${blank(a.account_title)}${a.is_active ? '' : ' · غیرفعال'}</td><td>${blank(a.bank_name)}</td><td class="mono">${blank(a.account_number)}</td><td class="money">${esc(money(a.opening_balance_rial))}</td><td class="money">${esc(money(a.period_credit_rial))}</td><td class="money">${esc(money(a.period_debit_rial))}</td><td class="money">${esc(money(a.closing_balance_rial))}</td><td class="money${a.balance_rial < 0 ? ' due' : ''}">${amount(a.balance_rial)}</td></tr>`).join('');
  const lineRows = report.lines.map((l: any) => `<tr><td class="nowrap">${blank(l.date_jalali)}</td><td class="nowrap">${blank(l.time)}</td><td>${blank(l.bank_account)}</td><td>${esc([l.title, l.description, l.reason].filter(Boolean).join(' — ') || '—')}</td><td class="mono">${blank(l.reference)}</td><td class="nowrap">${blank(l.tractor_plate)}</td><td>${blank(l.owner_name)}</td><td class="money">${l.debit_rial ? esc(money(l.debit_rial)) : '—'}</td><td class="money">${l.credit_rial ? esc(money(l.credit_rial)) : '—'}</td><td class="money${l.balance_after_rial < 0 ? ' due' : ''}">${amount(l.balance_after_rial)}</td><td>${blank(l.created_by_name)}</td></tr>`).join('');
  const expenseItems = report.expense_items || [];
  const expenseRows = expenseItems.map((x: any, i: number) => `<tr><td class="nowrap">${esc(formatNumber(i + 1))}</td><td class="nowrap">${blank(x.line_date_jalali)}</td><td>${blank(x.bank_account)}</td><td class="mono">${blank(x.case_number)}</td><td class="nowrap">${blank(x.tractor_plate)}</td><td>${blank(x.owner_name)}</td><td>${blank(x.category_name)}</td><td class="nowrap">${x.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td><td class="nowrap">${blank(x.expense_date_jalali)}</td><td>${blank(x.description)}</td><td class="money">${esc(money(x.amount_rial))}</td></tr>`).join('');
  const html = `<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>گزارش حساب‌های بانکی</title><style>
    @page{size:A4 landscape;margin:10mm}
    *{box-sizing:border-box}
    body{font-family:Tahoma,'Segoe UI',sans-serif;font-size:11px;color:#111;margin:0}
    h1{font-size:18px;margin:0 0 2px} h2{font-size:13px;margin:16px 0 6px;border-bottom:1px solid #999;padding-bottom:3px;page-break-after:avoid}
    .head{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px}
    .head small{color:#555}
    table{width:100%;border-collapse:collapse;margin-top:4px}
    th,td{border:1px solid #999;padding:4px 6px;text-align:right;vertical-align:top;overflow-wrap:break-word}
    th{background:#eee;font-weight:700}
    thead{display:table-header-group} tr{page-break-inside:avoid}
    .nowrap,th{white-space:nowrap} td.money{white-space:nowrap} td.mono{direction:ltr;text-align:right;white-space:nowrap}
    .totals{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px;page-break-inside:avoid}
    .totals span{white-space:nowrap} .due{color:#b00020;font-weight:700}
  </style></head><body>
  <div class="head"><div><h1>گزارش حساب‌های بانکی</h1><small>سامانه جامع مدیریت عملیات گمرکی</small><br><small>حساب: ${esc(account || 'همه حساب‌ها')} · بازه: ${esc(range)}</small></div><div><small>تاریخ چاپ: ${esc(formatJalaliDateTime(new Date().toISOString()))}</small></div></div>
  <h2>خلاصه حساب‌ها (${formatNumber(report.accounts.length)} حساب)</h2>
  <table><thead><tr><th>حساب</th><th>بانک</th><th>شماره حساب</th><th>موجودی اولیه</th><th>واریز بازه</th><th>برداشت بازه</th><th>مانده پایان بازه</th><th>مانده فعلی</th></tr></thead><tbody>${accountRows}</tbody></table>
  <div class="totals"><span>جمع مانده فعلی: <b>${amount(report.totals.balance_rial)}</b></span><span>جمع واریز بازه: <b>${esc(money(report.totals.period_credit_rial))}</b></span><span>جمع برداشت بازه: <b>${esc(money(report.totals.period_debit_rial))}</b></span><span>جمع مانده پایان بازه: <b>${esc(money(report.totals.closing_balance_rial))}</b></span></div>
  <h2>گردش حساب‌ها (${formatNumber(report.lines.length)} تراکنش)</h2>
  ${report.lines.length ? `<table><thead><tr><th>تاریخ</th><th>ساعت</th><th>حساب</th><th>شرح</th><th>مرجع</th><th>پلاک تریلی</th><th>صاحب تریلی</th><th>برداشت</th><th>واریز</th><th>مانده پس از تراکنش</th><th>ثبت‌کننده</th></tr></thead><tbody>${lineRows}</tbody></table>` : '<p>در این بازه تراکنشی ثبت نشده است.</p>'}
  <h2>جزئیات هزینه‌ها (${formatNumber(expenseItems.length)} مورد)</h2>
  ${expenseItems.length ? `<table><thead><tr><th>ردیف</th><th>تاریخ پرداخت</th><th>حساب</th><th>شماره پرونده</th><th>پلاک تریلی</th><th>صاحب تریلی</th><th>عنوان هزینه</th><th>نوع</th><th>تاریخ هزینه</th><th>توضیح</th><th>مبلغ</th></tr></thead><tbody>${expenseRows}</tbody></table>` : '<p>برای تراکنش‌های این بازه جزئیات هزینه‌ای ثبت نشده است.</p>'}
  </body></html>`;
  printHtmlDocument(tr(html), tr('چاپ گزارش بانکی ممکن نشد.'));
}
function CaseDetails({ selected, onTransition, user, onUpload, onEditCase, onEditExpense, onDeleteExpense, singleUser, onDeleteCase, attachments }: any) {
  const [localDocs, setLocalDocs] = useState<any[]>([]);
  const [editing, setEditing] = useState<{ id: string; amount: string; description: string } | null>(null);
  const [editInfo, setEditInfo] = useState(false);
  const [askDelete, setAskDelete] = useState(false);
  const [deleteReason, setDeleteReason] = useState('');
  const [sentDeleteReason, setSentDeleteReason] = useState('');
  const [sentDeleteState, setSentDeleteState] = useState<'idle' | 'asking' | 'done'>('idle');
  const [sentDeleteBusy, setSentDeleteBusy] = useState(false);
  useEffect(()=>{ if (!singleUser) getAllLocal('attachments').then((all:any[])=>setLocalDocs(all.filter(x=>x.truck_case_id===selected.id))); },[selected, singleUser]);
  const docs: any[] = singleUser ? (attachments || []).filter((x:any)=>x.truck_case_id===selected.id) : localDocs;
  async function openDocument(doc: any) {
    try {
      const blob = doc.blob instanceof Blob ? doc.blob : await api<Blob>(`/attachments/${doc.id}`);
      const url = URL.createObjectURL(blob); const a = document.createElement('a');
      a.href = url; a.download = doc.filename || doc.original_name || 'document'; a.target = '_blank';
      document.body.appendChild(a); a.click(); a.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (error: any) { alert(tr(`دریافت سند انجام نشد: ${error.message}`)); }
  }
  const expenses: Expense[] = selected.expenses || [];
  // A case sent to the desktop in a batch is read-only for everyone except the operations manager.
  const sentLocked = Boolean(selected.sent_to_pc) && user?.role !== 'OPERATIONS_MANAGER';
  const editableStatus = !sentLocked && (isManagerRole(user) ? !['CLOSED'].includes(selected.status) : ['OPEN','IN_PROGRESS'].includes(selected.status));
  const canEditExpenses = editableStatus;
  // Corrections are allowed until the trailer is sent to accounting; a ready case is manager territory.
  const canEditCaseInfo = !sentLocked && !['EXPORTED','CLOSED'].includes(selected.status) && (isManagerRole(user) || user.role === 'ACCOUNTING' || selected.status !== 'READY_FOR_ACCOUNTING');
  async function requestSentDeletion() {
    const text = sentDeleteReason.trim();
    if (text.length < 3) { alert(tr('دلیل حذف را بنویسید (حداقل ۳ نویسه).')); return; }
    if (!confirm(tr(`درخواست حذف پرونده ${selected.case_number} برای تأیید مدیر سیستم ثبت شود؟`))) return;
    setSentDeleteBusy(true);
    try {
      await api(`/cases/${selected.id}/deletion-requests`, { method: 'POST', body: JSON.stringify({ reason: text }) });
      setSentDeleteState('done'); setSentDeleteReason('');
    } catch (error: any) { alert(tr(error.message)); }
    finally { setSentDeleteBusy(false); }
  }
  const sentDeletionPending = Boolean(selected.deletion_pending) || sentDeleteState === 'done';
  const fixed = expenses.filter(e=>e.expense_type==='FIXED').reduce((s,e)=>s+e.amount_rial,0);
  const variable = expenses.filter(e=>e.expense_type==='VARIABLE').reduce((s,e)=>s+e.amount_rial,0);
  return <div className="panel details-panel"><div className="panel-head"><div><h2>{tr("جزئیات پرونده")} {selected.case_number}</h2><p><PlateView value={selected.tractor_plate} /> · {dateText(selected.entry_at)}</p></div><div className="head-actions"><Status status={selected.status}/><button className="secondary" type="button" onClick={()=>printCaseSummary(selected, docs)}>{tr("چاپ خلاصه پرونده")}</button>{canEditCaseInfo && !editInfo && <button className="secondary edit-case-button" type="button" onClick={()=>setEditInfo(true)}>{tr("✎ ویرایش اطلاعات پرونده")}</button>}</div></div>
    {editInfo
      ? <form className="form-panel" onSubmit={async (event: React.FormEvent<HTMLFormElement>) => { event.preventDefault(); if (await onEditCase(selected, new FormData(event.currentTarget))) setEditInfo(false); }}>
          <div className="form-grid">
            <div className="field wide"><span>پلاک کشنده *</span><PlateInput name="tractor_plate" initial={selected.tractor_plate} /></div>
            <Field label={tr("نام راننده")}><input name="driver_name" defaultValue={selected.driver?.full_name || ''} placeholder={tr("خالی بگذارید تا راننده از پرونده حذف شود")} /></Field>
            <Field label={tr("موبایل راننده")}><input name="driver_mobile" inputMode="tel" defaultValue={selected.driver?.mobile || ''} /></Field>
            <Field label={tr("صاحب بار")}><input name="owner_name" defaultValue={selected.cargo_owner?.name || ''} placeholder={tr("خالی بگذارید تا صاحب بار حذف شود")} /></Field>
            <Field label={tr("موبایل صاحب بار")}><input name="owner_mobile" inputMode="tel" defaultValue={selected.cargo_owner?.mobile || ''} /></Field>
            <Field label="تاریخ شمسی ورود *"><JalaliDateInput name="entry_date_jalali" required defaultValue={formatJalaliDate(new Date(selected.entry_at))} /></Field>
            <Field label="ساعت ورود *"><input name="entry_time" type="time" required defaultValue={timeInZone(selected.entry_at)} /></Field>
            <Field label={tr("شماره اظهارنامه")}><input name="declaration_number" defaultValue={selected.declaration_number || ''} /></Field>
            <Field label="شرح کالا"><input name="cargo_description" defaultValue={selected.cargo_description || ''} /></Field>
            <Field label="توضیحات" wide><textarea name="notes" rows={3} defaultValue={selected.notes || ''} /></Field>
          </div>
          <div className="inline-actions"><button className="primary" type="submit">ذخیره تغییرات</button><button className="secondary" type="button" onClick={()=>setEditInfo(false)}>انصراف</button></div>
          <small className="muted">ویرایش تا پیش از ارسال به حسابداری مجاز است و در گزارش رویدادها ثبت می‌شود.</small>
        </form>
      : <div className="details-grid"><Info label="پلاک کشنده" value={<PlateView value={selected.tractor_plate} />}/><Info label={tr("راننده")} value={selected.driver?.full_name || '—'}/><Info label={tr("صاحب بار")} value={selected.cargo_owner?.name || '—'}/><Info label={tr("شماره اظهارنامه")} value={selected.declaration_number || '—'}/><Info label="شرح کالا" value={selected.cargo_description || '—'}/><Info label="توضیحات" value={selected.notes || '—'}/></div>}
    <div className="subhead"><h3>{tr("ریز هزینه‌ها")}</h3><span>{formatNumber(expenses.length)} {tr("هزینه")}</span></div>
    {expenses.length?<div className="table-wrap"><table><thead><tr><th>عنوان</th><th>نوع</th><th>تاریخ</th><th>مبلغ</th>{!singleUser && <th>وضعیت</th>}{canEditExpenses&&<th></th>}</tr></thead><tbody>{expenses.map(e=>{ const isEditing = editing?.id === e.id; return <tr key={e.id}><td>{e.category_name}{isEditing && <input className="inline-input" value={editing!.description} onChange={ev=>setEditing({ ...editing!, description: ev.target.value })} placeholder="توضیحات" aria-label={tr("توضیحات هزینه")} maxLength={500} />}</td><td>{e.expense_type==='FIXED'?'ثابت':'متغیر'}</td><td>{dateText(e.occurred_at)}</td><td>{isEditing ? <input className="inline-input" dir="ltr" inputMode="numeric" value={editing!.amount} onChange={ev=>setEditing({ ...editing!, amount: ev.target.value })} aria-label="مبلغ جدید به ریال" /> : money(e.amount_rial)}</td>{!singleUser && <td>{e.sync_status==='SYNCED'?'همگام‌شده':'در انتظار ارسال'}</td>}{canEditExpenses&&<td>{e.sync_status==='SYNCED' && (isManagerRole(user) || (e as any).created_by===user.id) ? (isEditing ? <div className="inline-actions"><button className="small-button" type="button" onClick={async()=>{ if (await onEditExpense(e, editing!.amount, editing!.description)) setEditing(null); }}>ذخیره</button><button className="small-button" type="button" onClick={()=>setEditing(null)}>انصراف</button></div> : <div className="inline-actions"><button className="small-button" type="button" onClick={()=>setEditing({ id: e.id, amount: formatAmountInput(String(e.amount_rial)), description: e.description || '' })}>اصلاح</button><button className="small-button" type="button" onClick={()=>onDeleteExpense(e)}>حذف</button></div>) : '—'}</td>}</tr>; })}</tbody></table></div>:<p className="muted">{tr("هزینه‌ای ثبت نشده است.")}</p>}
    <div className="totals-row"><span>ثابت: <b>{money(fixed)}</b></span><span>متغیر: <b>{money(variable)}</b></span><span>جمع کل: <b>{money(fixed+variable)}</b></span></div>
    <div className="subhead"><h3>مدارک و تصاویر</h3><span>{formatNumber(docs.length)} {singleUser ? 'سند' : 'سند روی این دستگاه'}</span></div><div className="doc-list">{docs.map(d=><div className="doc-item" key={d.id}><span>▧</span><span><bdi dir="ltr">{d.filename || d.original_name}</bdi></span>{!singleUser && <small>{d.sync_status==='SYNCED'?'ارسال‌شده':'در انتظار ارسال'}</small>}<button className="small-button" type="button" onClick={()=>openDocument(d)}>{d.blob || singleUser ? 'نمایش / دریافت' : 'دریافت از سرور'}</button></div>)}</div>{!sentLocked && !['EXPORTED','CLOSED'].includes(selected.status) && <label className="attach-inline">{tr("افزودن سند پرونده")}<input type="file" accept="image/jpeg,image/png,application/pdf,.jpg,.jpeg,.png,.pdf" onChange={e=>{const f=e.target.files?.[0];if(f)onUpload(f,selected.id);e.currentTarget.value='';}} /></label>}
    {!sentLocked && caseNextStep(selected.status, singleUser) && <div className="next-step">مرحله بعد: {tr(caseNextStep(selected.status, singleUser))}</div>}
    {sentLocked && <div className="warning">{tr("این پرونده ارسال‌شده است؛ برای شما فقط مطالعه است.")}</div>}
    {user?.role === 'OPERATIONS_MANAGER' && selected.sent_to_pc && !singleUser && <div className="danger-zone">
      {sentDeletionPending ? <small className="muted">{tr("درخواست حذف این پرونده ثبت شده و منتظر تأیید مدیر سیستم است.")}</small>
        : (sentDeleteState !== 'asking' ? <button className="small-button danger" type="button" onClick={()=>setSentDeleteState('asking')}>{tr("درخواست حذف پرونده")}</button>
          : <div className="inline-actions"><input value={sentDeleteReason} onChange={e=>setSentDeleteReason(e.target.value)} maxLength={1000} placeholder="دلیل حذف (حداقل ۳ نویسه)" aria-label={tr("دلیل حذف پرونده")} />
              <button className="small-button danger" type="button" disabled={sentDeleteBusy || sentDeleteReason.trim().length < 3} onClick={requestSentDeletion}>ثبت درخواست حذف</button>
              <button className="small-button" type="button" onClick={()=>{ setSentDeleteState('idle'); setSentDeleteReason(''); }}>انصراف</button></div>)}
    </div>}
    {!sentLocked && <div className="case-actions">{caseActions(user?.role, selected.status).map(a=><button key={a.to} className={a.kind} onClick={()=>{ if (!a.confirm || confirm(tr(a.confirm))) onTransition(selected,a.to); }}>{tr(a.label)}</button>)}</div>}
    {singleUser && onDeleteCase && <div className="danger-zone">{!askDelete
      ? <button className="small-button danger" type="button" onClick={()=>setAskDelete(true)}>{tr("حذف پرونده")}</button>
      : <div className="inline-actions"><input value={deleteReason} onChange={e=>setDeleteReason(e.target.value)} maxLength={1000} placeholder="دلیل حذف (حداقل ۳ نویسه)" aria-label={tr("دلیل حذف پرونده")} />
          <button className="small-button danger" type="button" disabled={deleteReason.trim().length < 3} onClick={()=>onDeleteCase(selected, deleteReason.trim())}>تأیید حذف همیشگی</button>
          <button className="small-button" type="button" onClick={()=>{ setAskDelete(false); setDeleteReason(''); }}>انصراف</button></div>}
      {askDelete && <small className="muted">{tr("پرونده با همه هزینه‌ها و مدارکش برای همیشه حذف می‌شود و در گزارش رویدادها ثبت می‌ماند.")}</small>}</div>}
  </div>;
}
const isManagerRole = (user: any) => user?.role === 'ADMIN' || user?.role === 'OPERATIONS_MANAGER';
function Info({ label, value }: any) { return <div className="info-item"><small>{label}</small><b>{value}</b></div>; }

function NewCasePage({ onSubmit, drivers, owners, singleUser }: any) {
  const [saving,setSaving]=useState(false);
  async function submit(e: React.FormEvent<HTMLFormElement>) { e.preventDefault(); const form = e.currentTarget; setSaving(true); try { await onSubmit(new FormData(form)); form.reset(); } catch (e:any) { alert(tr(e.message)); } finally { setSaving(false); } }
  return <section className="content"><PageTitle title={tr("ثبت تریلی جدید")} subtitle={tr("هر بار ورود کشنده، یک پرونده مستقل ایجاد می‌کند.")}/><form className="panel form-panel" onSubmit={submit}><div className="form-grid">
    <div className="field wide"><span>پلاک کشنده *</span><PlateInput name="tractor_plate" /></div>
    <Field label="تاریخ شمسی ورود *"><JalaliDateInput name="entry_date_jalali" required defaultValue={formatJalaliDate()} /></Field><Field label="ساعت ورود *"><input name="entry_time" type="time" required defaultValue={currentTimeInZone()} /></Field>
    <Field label={tr("نام راننده")}><input name="driver_name" list="drivers-list" placeholder="جستجو یا ثبت نام جدید" /><datalist id="drivers-list">{drivers.map((d:Driver)=><option key={d.id} value={d.full_name}>{d.mobile || ''}</option>)}</datalist></Field>
    <Field label={tr("موبایل راننده")}><input name="driver_mobile" inputMode="tel" placeholder="شماره همراه" /></Field>
    <Field label={tr("صاحب بار")}><input name="owner_name" list="owners-list" placeholder="جستجو یا ثبت نام جدید" /><datalist id="owners-list">{owners.map((o:Owner)=><option key={o.id} value={o.name}>{o.mobile || ''}</option>)}</datalist></Field>
    <Field label={tr("موبایل صاحب بار")}><input name="owner_mobile" inputMode="tel" placeholder="شماره همراه" /></Field>
    <Field label={tr("شماره اظهارنامه")}><input name="declaration_number" /></Field>
    <Field label="شرح کالا"><input name="cargo_description" /></Field>
    <Field label="توضیحات" wide><textarea name="notes" rows={3}/></Field>
    </div><div className="form-footer"><span className="muted">{tr(singleUser ? 'پرونده در پایگاه داده همین رایانه ذخیره می‌شود.' : 'ثبت‌کننده: ذخیره محلی و سپس همگام‌سازی خودکار')}</span><button className="primary" disabled={saving}>{tr(saving?'در حال ثبت…':'ثبت پرونده')}</button></div></form></section>;
}
function ExpensePage({ cases, categories, onSubmit, singleUser }: any) {
  const [caseId,setCaseId]=useState(''); const [categoryId,setCategoryId]=useState(''); const [saving,setSaving]=useState(false); const [formKey,setFormKey]=useState(0);
  const selected = categories.find((c:Category)=>c.id===categoryId);
  async function submit(e: React.FormEvent<HTMLFormElement>) { e.preventDefault(); const form = e.currentTarget; setSaving(true); try { await onSubmit(new FormData(form)); form.reset(); setCategoryId(''); setFormKey(k=>k+1); } catch(e:any) { alert(tr(e.message)); } finally { setSaving(false); } }
  return <section className="content"><PageTitle title={tr("ثبت سریع هزینه")} subtitle={tr("هزینه به پرونده انتخاب‌شده متصل می‌شود و شناسه یکتا دارد.")}/><form className="panel form-panel" onSubmit={submit}><div className="form-grid">
    <Field label={tr("پرونده فعال *")}><select name="truck_case_id" value={caseId} onChange={e=>setCaseId(e.target.value)} required><option value="">{tr("انتخاب پرونده")}</option>{cases.filter((c:TruckCase)=>!['EXPORTED','CLOSED'].includes(c.status)).map((c:TruckCase)=><option key={c.id} value={c.id}>{c.case_number} — پلاک {plateText(c.tractor_plate)}</option>)}</select></Field>
    <Field label={tr("نوع هزینه *")}><select name="category_id" value={categoryId} onChange={e=>setCategoryId(e.target.value)} required><option value="">{tr("انتخاب دسته هزینه")}</option>{categories.filter((c:Category)=>c.is_active).map((c:Category)=><option key={c.id} value={c.id}>{c.name} ({c.expense_type==='FIXED'?'ثابت':'متغیر'})</option>)}</select></Field>
    <Field label="مبلغ (ریال) *"><AmountInput key={`amount-${formKey}-${categoryId}`} name="amount_rial" required fixedValue={selected?.expense_type==='FIXED'&&!selected.amount_editable?(selected.default_amount_rial ?? 0):undefined} initial={selected?.expense_type==='FIXED'&&selected.amount_editable&&selected.default_amount_rial!=null?selected.default_amount_rial:undefined} placeholder={selected?.expense_type==='FIXED'?'مبلغ پیش‌فرض مدیر':'مبلغ را به ریال وارد کنید'}/>{selected?.expense_type==='FIXED' && <small className="field-hint">{selected.amount_editable?'مبلغ ثابت قابل اصلاح است.':`مبلغ مصوب: ${money(selected.default_amount_rial || 0)}`}</small>}</Field>
    <Field label={tr("تاریخ شمسی هزینه *")}><JalaliDateInput name="occurred_date_jalali" required defaultValue={formatJalaliDate()} /></Field><Field label={tr("ساعت هزینه *")}><input name="occurred_time" type="time" required defaultValue={currentTimeInZone()} /></Field>
    <Field label="توضیحات" wide><textarea name="description" rows={2}/></Field>
    <Field label={`پیوست ${selected?.requires_attachment?'(اجباری)':'(اختیاری)'}`} wide><input name="attachment" type="file" multiple accept="image/jpeg,image/png,application/pdf,.jpg,.jpeg,.png,.pdf" capture="environment"/><small className="field-hint">JPG، PNG یا PDF تا ۱۵ مگابایت. در تلفن همراه، انتخاب دوربین یا گالری در اختیار مرورگر است.</small></Field>
    </div>{caseId && <CaseCostBreakdown truckCase={cases.find((c:TruckCase)=>c.id===caseId)} singleUser={singleUser} />}<div className="form-footer"><span className="muted">مبلغ فقط به ریال و بدون اعشار ثبت می‌شود.</span><button className="primary" disabled={saving||!categories.length}>{tr(saving?'در حال ثبت…':'ثبت هزینه')}</button></div>{!categories.length&&<div className="warning">{tr(singleUser ? 'هنوز دسته هزینه‌ای تعریف نشده است. از بخش «تنظیمات و هزینه‌ها» دسته‌های هزینه را تعریف کنید.' : 'دسته هزینه‌ای روی دستگاه موجود نیست. ابتدا مدیر باید دسته‌ها را تعریف و دستگاه را همگام‌سازی کند.')}</div>}</form></section>;
}
/** Cost breakdown of the selected trailer, shown under the cost entry form. */
function CaseCostBreakdown({ truckCase, singleUser = false }: { truckCase?: TruckCase; singleUser?: boolean }) {
  if (!truckCase) return null;
  const list: Expense[] = (truckCase.expenses || []).slice().sort((a, b) => (a.occurred_at || '').localeCompare(b.occurred_at || ''));
  const fixed = list.filter(e => e.expense_type === 'FIXED').reduce((s, e) => s + e.amount_rial, 0);
  const variable = list.filter(e => e.expense_type === 'VARIABLE').reduce((s, e) => s + e.amount_rial, 0);
  const counts = new Map<string, number>();
  for (const e of list) counts.set(e.category_name, (counts.get(e.category_name) || 0) + 1);
  return <div className="breakdown"><div className="subhead"><h3>{tr('ریز هزینه‌های تریلی')} <PlateView value={truckCase.tractor_plate} /> — {tr('پرونده')} {truckCase.case_number}</h3><span>{formatNumber(list.length)} {tr('هزینه')}</span></div>
    {list.length ? <div className="table-wrap"><table><thead><tr><th>عنوان</th><th>نوع</th><th>تاریخ و ساعت</th><th>مبلغ</th>{!singleUser && <th>وضعیت</th>}</tr></thead><tbody>
      {list.map(e => <tr key={e.id}><td>{e.category_name}{(counts.get(e.category_name) || 0) > 1 && <small className="block-muted">تکراری</small>}</td><td>{e.expense_type==='FIXED'?'ثابت':'متغیر'}</td><td>{dateText(e.occurred_at)}</td><td>{money(e.amount_rial)}</td>{!singleUser && <td>{e.sync_status==='SYNCED'?'همگام‌شده':'در انتظار ارسال'}</td>}</tr>)}
    </tbody></table></div> : <p className="muted">{tr('هنوز هزینه‌ای برای این تریلی ثبت نشده است.')}</p>}
    <div className="totals-row"><span>ثابت: <b>{money(fixed)}</b></span><span>متغیر: <b>{money(variable)}</b></span><span>جمع کل: <b>{money(fixed + variable)}</b></span></div>
  </div>;
}

/** Shrinks photos to the standard size and puts the date-time in the file name. */
async function prepareUpload(file: File): Promise<File> {
  const small = await standardizeImage(file);
  return new File([small], stampedFileName(small.name), { type: small.type, lastModified: small.lastModified });
}


/** Validate and read the shared statement-line fields from a form. */
function bankLineFields(data: FormData) {
  const debit = parseAmount(String(data.get('debit_rial') || '0'));
  const credit = parseAmount(String(data.get('credit_rial') || '0'));
  if (debit < 0 || credit < 0) throw new Error('مبلغ برداشت و واریز نمی‌تواند منفی باشد.');
  if (debit <= 0 && credit <= 0) throw new Error('مبلغ برداشت یا واریز را وارد کنید.');
  return { bank_account: String(data.get('bank_account')), debit_rial: debit, credit_rial: credit,
    occurred_at: jalaliDateTimeToIso(String(data.get('occurred_date_jalali')), String(data.get('occurred_time'))),
    description: optionalText(data, 'description'), reference: optionalText(data, 'reference'),
    title: optionalText(data, 'title'), reason: optionalText(data, 'reason') };
}

/** Receipts (money received) for a trailer case; they fill the Receipts sheet of the accounting export. */
function ReceiptPage({ cases, onNotice, onChanged }: any) {
  const [caseId, setCaseId] = useState('');
  const [banks, setBanks] = useState<Bank[]>([]);
  const [rows, setRows] = useState<Receipt[]>([]);
  const [saving, setSaving] = useState(false);
  const [formKey, setFormKey] = useState(0);
  const [editing, setEditing] = useState<Receipt | null>(null);
  useEffect(() => { if (hasToken() && serverReachable()) api<Bank[]>('/banks?active_only=true').then(setBanks).catch(() => setBanks([])); }, []);
  const loadRows = useCallback(async (id: string) => {
    if (!id) { setRows([]); return; }
    try { setRows(await api<Receipt[]>(`/cases/${id}/receipts`)); } catch { setRows([]); }
  }, []);
  useEffect(() => { void loadRows(caseId); }, [caseId, loadRows]);
  async function submit(payload: ReceiptPayload) {
    setSaving(true);
    try {
      await api('/receipts', { method: 'POST', body: JSON.stringify({ client_uuid: uuid(), truck_case_id: caseId, ...payload }) });
      await loadRows(caseId); setFormKey(k => k + 1); await onChanged?.(); onNotice('واریزی ثبت شد.');
    } catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function saveEdit(payload: ReceiptPayload) {
    if (!editing) return; setSaving(true);
    try {
      await api(`/receipts/${editing.id}`, { method: 'PATCH', body: JSON.stringify({ ...payload, version: editing.version }) });
      setEditing(null); await loadRows(caseId); await onChanged?.(); onNotice('واریزی اصلاح شد.');
    } catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function remove(row: Receipt) {
    if (!confirm(tr(`واریزی ${money(row.amount_rial)} حذف شود؟`))) return;
    try {       await api(`/receipts/${row.id}`, { method: 'DELETE' }); await loadRows(caseId); await onChanged?.(); onNotice('واریزی حذف شد.'); }
    catch (err: any) { alert(tr(err.message)); }
  }
  const total = rows.reduce((sum, row) => sum + (row.amount_rial || 0), 0);
  return <section className="content"><PageTitle title={tr("ثبت واریزی")} subtitle={tr("پولی که برای پرونده دریافت می‌شود؛ جمع آن در برگه واریزی‌ها و مانده پرونده می‌آید.")}/>
    <ReceiptForm key={formKey} cases={cases} banks={banks} caseId={caseId} onCaseChange={setCaseId} saving={saving} onSubmit={submit}/>
    {editing && <ReceiptEditForm key={editing.id} receipt={editing} banks={banks} saving={saving} onSubmit={saveEdit} onCancel={()=>setEditing(null)}/>}
    {caseId && <div className="panel"><div className="panel-head"><div><h2>{tr("واریزی‌های این پرونده")}</h2><p>{formatNumber(rows.length)} {tr("واریزی")}</p></div></div>
      {rows.length ? <div className="table-wrap"><table><thead><tr><th>تاریخ</th><th>نوع</th><th>حساب</th><th>مبلغ (ریال)</th><th>مبلغ (دلار)</th><th>توضیحات</th><th></th></tr></thead><tbody>{rows.map(row=><tr key={row.id}><td>{dateText(row.occurred_at)}</td><td>{receiptTypeNames[row.receipt_type] || row.receipt_type}</td><td>{row.bank_account || '—'}</td><td>{money(row.amount_rial)}</td><td>{row.amount_usd == null ? '—' : formatNumber(row.amount_usd)}</td><td>{row.description || '—'}</td><td><button className="small-button" type="button" onClick={()=>setEditing(row)}>ویرایش</button><button className="small-button" type="button" onClick={()=>remove(row)}>حذف</button></td></tr>)}</tbody></table></div> : <p className="muted">{tr("برای این پرونده واریزی ثبت نشده است.")}</p>}
      <div className="totals-row"><span>{tr("جمع واریزی‌ها:")} <b>{money(total)}</b></span></div></div>}
  </section>;
}

function BankFields({ initial }: { initial?: Bank }) {
  return <div className="form-grid">
    <Field label="نام بانک *"><input name="bank_name" required maxLength={120} defaultValue={initial?.bank_name || ''}/></Field>
    <Field label="عنوان حساب *"><input name="account_title" required maxLength={120} defaultValue={initial?.account_title || ''}/><small className="field-hint">{tr("همین عنوان در هزینه و واریزی انتخاب می‌شود.")}</small></Field>
    <Field label="شماره حساب"><input name="account_number" dir="ltr" defaultValue={initial?.account_number || ''}/></Field>
    <Field label="شبا"><input name="sheba" dir="ltr" placeholder="IR…" defaultValue={initial?.sheba || ''}/></Field>
    <Field label="شماره کارت"><input name="card_number" dir="ltr" defaultValue={initial?.card_number || ''}/></Field>
    <Field label="نوع حساب"><input name="account_type" defaultValue={initial?.account_type || ''}/></Field>
    <Field label="صاحب حساب"><input name="holder_name" defaultValue={initial?.holder_name || ''}/></Field>
    <Field label="شعبه"><input name="branch" defaultValue={initial?.branch || ''}/></Field>
    <Field label="تاریخ افتتاح (شمسی)"><JalaliDateInput name="opened_date_jalali" placeholder="۱۴۰۴/۰۱/۱۵" defaultValue={initial?.opened_date_jalali || ''}/></Field>
    <Field label="موجودی اولیه (ریال)"><AmountInput name="opening_balance_rial" initial={initial?.opening_balance_rial ?? 0}/></Field>
    <Field label="موجودی اولیه (دلار)"><input name="opening_balance_usd" dir="ltr" inputMode="decimal" defaultValue={initial?.opening_balance_usd ?? ''}/></Field>
    <Field label="یادداشت" wide><textarea name="note" rows={2} defaultValue={initial?.note || ''}/></Field>
  </div>;
}

function BankLineFields({ banks, initial, instance }: { banks: Bank[]; initial?: BankLine; instance: string }) {
  return <div className="form-grid">
    <Field label={tr("حساب بانکی *")}><select name="bank_account" required defaultValue={initial?.bank_account || ''}><option value="">انتخاب حساب</option>{banks.filter(b=>b.is_active).map(b=><option key={b.id} value={b.account_title}>{b.account_title} — {b.bank_name}</option>)}</select></Field>
    <Field label="عنوان"><input name="title" maxLength={160} defaultValue={initial?.title || ''}/></Field>
    <Field label="تاریخ شمسی *"><JalaliDateInput name="occurred_date_jalali" required defaultValue={initial ? formatJalaliDate(new Date(initial.occurred_at)) : formatJalaliDate()}/></Field>
    <Field label="ساعت *"><input name="occurred_time" type="time" required defaultValue={initial ? timeInZone(initial.occurred_at) : currentTimeInZone()}/></Field>
    <Field label="برداشت (ریال)"><AmountInput key={`debit-${instance}`} name="debit_rial" initial={initial?.debit_rial || undefined} placeholder="۰"/></Field>
    <Field label="واریز (ریال)"><AmountInput key={`credit-${instance}`} name="credit_rial" initial={initial?.credit_rial || undefined} placeholder="۰"/></Field>
    <Field label="شماره پیگیری"><input name="reference" dir="ltr" maxLength={80} defaultValue={initial?.reference || ''}/></Field>
    <Field label="توضیحات"><input name="description" defaultValue={initial?.description || ''}/></Field>
    <Field label="علت برداشت" wide><textarea name="reason" rows={2} defaultValue={initial?.reason || ''}/></Field>
  </div>;
}

function BankImportPanel({ banks, onDone }: { banks: Bank[]; onDone: (message: string) => Promise<void> | void }) {
  const [account, setAccount] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [preview, setPreview] = useState<BankLineImportPreview | null>(null);
  const [selected, setSelected] = useState<Record<number, boolean>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const activeBanks = banks.filter(bank => bank.is_active);
  async function loadPreview(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!account) { alert(tr('حساب بانکی را انتخاب کنید.')); return; }
    if (!file) { alert(tr('فایل صورت‌حساب را انتخاب کنید.')); return; }
    const body = new FormData();
    body.append('bank_account', account);
    body.append('file', file);
    setLoading(true);
    try {
      const result = await api<BankLineImportPreview>('/bank-lines/import/preview', { method: 'POST', body });
      setPreview(result);
      setSelected(Object.fromEntries(result.rows.filter(row => row.valid).map(row => [row.row, true])));
    } catch (error: any) { alert(tr(error.message)); setPreview(null); setSelected({}); }
    finally { setLoading(false); }
  }
  async function saveImport() {
    if (!preview) return;
    const rows = preview.rows.filter(row => row.valid && selected[row.row]).map(row => ({
      occurred_at: row.occurred_at, description: row.description, reference: row.reference, title: row.title,
      debit_rial: row.debit_rial, credit_rial: row.credit_rial }));
    if (!rows.length) { alert(tr('ردیف معتبری برای ایمپورت انتخاب نشده است.')); return; }
    setSaving(true);
    try {
      const result = await api<{ imported_count: number; duplicate_count: number }>('/bank-lines/import', {
        method: 'POST', body: JSON.stringify({ bank_account: preview.bank_account, file_name: preview.file_name, rows }) });
      await onDone(`ایمپورت انجام شد: ${formatNumber(result.imported_count)} ردیف ثبت شد${result.duplicate_count ? ` و ${formatNumber(result.duplicate_count)} ردیف تکراری رد شد` : ''}.`);
      setPreview(null); setFile(null); setFileKey(key => key + 1); setSelected({});
    } catch (error: any) { alert(tr(error.message)); } finally { setSaving(false); }
  }
  const selectedCount = preview ? preview.rows.filter(row => row.valid && selected[row.row]).length : 0;
  function clearPreview() { setPreview(null); setFile(null); setFileKey(key => key + 1); setSelected({}); }
  return <div className="panel" style={{ marginTop: 16 }}>
    <div className="panel-head"><div><h2>{tr("ایمپورت صورت‌حساب بانکی")}</h2><p>فایل Excel (xlsx)، CSV یا PDF متنی را انتخاب کنید. ابتدا پیش‌نمایش نمایش داده می‌شود و ردیف‌های تکراری ثبت نمی‌شوند.</p></div></div>
    <form className="inline-actions report-actions" onSubmit={loadPreview}>
      <Field label={tr("حساب بانکی *")}><select value={account} onChange={e => setAccount(e.target.value)}><option value="">انتخاب حساب</option>{activeBanks.map(bank => <option key={bank.id} value={bank.account_title}>{bank.account_title} — {bank.bank_name}</option>)}</select></Field>
      <Field label="فایل صورت‌حساب *"><input key={fileKey} type="file" accept=".xlsx,.csv,.pdf" onChange={e => { setFile(e.target.files?.[0] || null); setPreview(null); setSelected({}); }} /></Field>
      <button className="primary" type="submit" disabled={loading || saving || !activeBanks.length}>{loading ? 'در حال خواندن فایل…' : 'پیش‌نمایش فایل'}</button>
    </form>
    {preview && <>
      <p className="muted" style={{ marginBottom: 8 }}>فایل {preview.file_name} · {formatNumber(preview.total_count)} ردیف · قابل ایمپورت: {formatNumber(preview.valid_count)} · تکراری: {formatNumber(preview.duplicate_count)} · خطا: {formatNumber(preview.error_count)}</p>
      {preview.rows.length ? <div className="table-wrap"><table className="report-table">
        <thead><tr><th></th><th>ردیف فایل</th><th>تاریخ</th><th>ساعت</th><th>شرح</th><th>پیگیری</th><th>برداشت</th><th>واریز</th><th>وضعیت</th></tr></thead>
        <tbody>{preview.rows.map(row => <tr key={row.row}>
          <td><input type="checkbox" aria-label={`انتخاب ردیف ${formatNumber(row.row)}`} checked={!!selected[row.row]} disabled={!row.valid} onChange={e => setSelected(prev => ({ ...prev, [row.row]: e.target.checked }))} /></td>
          <td>{formatNumber(row.row)}</td>
          <td>{row.occurred_at_jalali || '—'}</td>
          <td>{row.time || '—'}</td>
          <td>{row.description || row.title || '—'}</td>
          <td className="mono">{row.reference || '—'}</td>
          <td>{row.debit_rial ? money(row.debit_rial) : '—'}</td>
          <td>{row.credit_rial ? money(row.credit_rial) : '—'}</td>
          <td>{row.error ? <span className="amount-due">{row.error}</span> : row.duplicate ? 'تکراری؛ قبلاً ثبت شده' : row.valid ? 'آماده ایمپورت' : '—'}</td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">ردیفی در فایل پیدا نشد.</p>}
      <div className="inline-actions report-actions" style={{ marginTop: 12 }}>
        <button className="primary" type="button" disabled={saving || !selectedCount} onClick={saveImport}>{saving ? 'در حال ثبت…' : `ثبت ${formatNumber(selectedCount)} ردیف انتخاب‌شده`}</button>
        <button className="secondary" type="button" disabled={saving} onClick={clearPreview}>پاک کردن پیش‌نمایش</button>
      </div>
    </>}
  </div>;
}

/** Bank accounts and statement lines; both sheets of the accounting export come from here. */
function BanksPage({ onNotice, user }: any) {
  const [banks, setBanks] = useState<Bank[]>([]);
  const [lines, setLines] = useState<BankLine[]>([]);
  const [editing, setEditing] = useState('');
  const [editingLine, setEditingLine] = useState<BankLine | null>(null);
  const [saving, setSaving] = useState(false);
  const [formKey, setFormKey] = useState(0);
  async function reload() {
    try { const [accounts, statement] = await Promise.all([api<Bank[]>('/banks'), api<BankLine[]>('/bank-lines')]); setBanks(accounts); setLines(statement); }
    catch (err: any) { onNotice(err.message); }
  }
  useEffect(() => { void reload(); }, []);
  function bankBody(data: FormData) {
    const rial = parseAmount(String(data.get('opening_balance_rial') || '0'));
    if (!Number.isSafeInteger(rial) || rial < 0) throw new Error('موجودی اولیه باید عدد صحیح و غیرمنفی باشد.');
    const usd = optionalNumber(data, 'opening_balance_usd');
    if (usd !== null && (!Number.isFinite(usd) || usd < 0)) throw new Error('موجودی دلاری معتبر نیست.');
    return { bank_name: String(data.get('bank_name') || '').trim(), account_title: String(data.get('account_title') || '').trim(),
      account_number: optionalText(data, 'account_number'), sheba: optionalText(data, 'sheba'), card_number: optionalText(data, 'card_number'),
      account_type: optionalText(data, 'account_type'), holder_name: optionalText(data, 'holder_name'), branch: optionalText(data, 'branch'),
      opened_date_jalali: optionalText(data, 'opened_date_jalali'), opening_balance_rial: rial, opening_balance_usd: usd, note: optionalText(data, 'note') };
  }
  async function createBank(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const form = e.currentTarget; setSaving(true);
    try { await api('/banks', { method: 'POST', body: JSON.stringify({ ...bankBody(new FormData(form)), is_active: true }) }); form.reset(); setFormKey(k=>k+1); await reload(); onNotice('حساب بانکی ثبت شد.'); }
    catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function saveBank(bank: Bank, e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); setSaving(true);
    try { await api(`/banks/${bank.id}`, { method: 'PATCH', body: JSON.stringify({ ...bankBody(new FormData(e.currentTarget)), version: bank.version }) }); setEditing(''); await reload(); onNotice('حساب بانکی اصلاح شد.'); }
    catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function toggleBank(bank: Bank) {
    try { await api(`/banks/${bank.id}`, { method: 'PATCH', body: JSON.stringify({ is_active: !bank.is_active, version: bank.version }) }); await reload(); }
    catch (err: any) { alert(tr(err.message)); }
  }
  async function createLine(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const form = e.currentTarget; setSaving(true);
    try {
      await api('/bank-lines', { method: 'POST', body: JSON.stringify(bankLineFields(new FormData(form))) });
      form.reset(); setFormKey(k=>k+1); await reload(); onNotice('ردیف صورتحساب ثبت شد.');
    } catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function saveLine(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); if (!editingLine) return; setSaving(true);
    try {
      await api(`/bank-lines/${editingLine.id}`, { method: 'PATCH', body: JSON.stringify({ ...bankLineFields(new FormData(e.currentTarget)), version: editingLine.version }) });
      setEditingLine(null); await reload(); onNotice('ردیف صورتحساب اصلاح شد.');
    } catch (err: any) { alert(tr(err.message)); } finally { setSaving(false); }
  }
  async function removeLine(line: BankLine) {
    if (!confirm(tr('این ردیف صورتحساب حذف شود؟'))) return;
    try { await api(`/bank-lines/${line.id}`, { method: 'DELETE' }); await reload(); onNotice('ردیف صورتحساب حذف شد.'); }
    catch (err: any) { alert(tr(err.message)); }
  }
  return <section className="content"><PageTitle title="حساب‌های بانکی و صورتحساب" subtitle={tr("عنوان حساب باید با حساب انتخابی در هزینه و واریزی یکی باشد.")}/>
    <div className="settings-grid"><form className="panel form-panel" onSubmit={createBank}><h2>{tr("تعریف حساب بانکی")}</h2><BankFields key={`bank-${formKey}`}/><button className="primary" type="submit" disabled={saving}>{saving?'در حال ثبت…':'ثبت حساب'}</button></form>
      <div className="panel"><div className="panel-head"><div><h2>حساب‌ها</h2><p>{formatNumber(banks.length)} حساب</p></div></div>
        {banks.length ? <div className="category-list">{banks.map(bank=><div key={bank.id} className="category-item" style={{flexWrap:'wrap', opacity: bank.is_active ? 1 : 0.6}}>
          <div><b>{bank.account_title}</b><small>{bank.bank_name}{bank.account_number ? ` · ${bank.account_number}` : ''}{bank.is_active ? '' : ' · غیرفعال'}</small></div>
          <div style={{textAlign:'left'}}><b>{money(bank.balance_rial ?? bank.opening_balance_rial)}</b><small>مانده فعلی</small>{bank.balance_rial !== undefined && bank.balance_rial !== bank.opening_balance_rial && <small>موجودی اولیه: {money(bank.opening_balance_rial)}</small>}</div>
          <div className="inline-actions"><button className="small-button" type="button" onClick={()=>setEditing(editing===bank.id?'':bank.id)}>ویرایش</button><button className="small-button" type="button" onClick={()=>toggleBank(bank)}>{bank.is_active?'غیرفعال‌سازی':'فعال‌سازی'}</button></div>
          {editing===bank.id && <form className="form-panel" style={{width:'100%'}} onSubmit={e=>saveBank(bank,e)}><BankFields initial={bank}/><div className="inline-actions"><button className="primary" type="submit" disabled={saving}>ذخیره</button><button className="secondary" type="button" onClick={()=>setEditing('')}>انصراف</button></div></form>}
        </div>)}</div> : <EmptyState title="حسابی تعریف نشده است" text={tr("نخست حساب بانکی را ثبت کنید تا در هزینه، واریزی و صورتحساب انتخاب شود.")}/>}
      </div></div>
    <form className="panel form-panel" style={{marginTop:16}} onSubmit={createLine}><h2>ثبت ردیف صورتحساب</h2><BankLineFields banks={banks} instance={`new-${formKey}`}/><button className="primary" type="submit" disabled={saving||!banks.length}>{saving?'در حال ثبت…':'ثبت ردیف'}</button></form>
    <BankImportPanel banks={banks} onDone={async (message) => { await reload(); onNotice(message); }}/>
    <div className="panel"><div className="panel-head"><div><h2>{tr("صورتحساب بانکی")}</h2><p>{formatNumber(lines.length)} ردیف</p></div></div>
        {editingLine && <form key={editingLine.id} className="form-panel" onSubmit={saveLine}><h3>ویرایش ردیف صورتحساب</h3><BankLineFields banks={banks} initial={editingLine} instance={`edit-${editingLine.id}`}/><div className="inline-actions"><button className="primary" type="submit" disabled={saving}>ذخیره تغییرات</button><button className="secondary" type="button" onClick={()=>setEditingLine(null)}>انصراف</button></div></form>}
        {lines.length ? <div className="table-wrap"><table className="bank-lines-table"><thead><tr><th>تاریخ</th><th>حساب</th><th>عنوان / توضیحات</th><th>برداشت</th><th>واریز</th><th></th></tr></thead><tbody>{lines.map(line=><tr key={line.id}><td>{dateText(line.occurred_at)}</td><td>{line.bank_account}</td><td>{line.title || line.description || '—'}{line.reference ? <small className="block-muted">{line.reference}</small> : null}</td><td>{line.debit_rial ? money(line.debit_rial) : '—'}</td><td>{line.credit_rial ? money(line.credit_rial) : '—'}</td><td>{user?.role === 'ACCOUNTING' && line.trailer_payment ? <small className="block-muted">{tr('تراکنش اعلام هزینه تریلی؛ قابل ویرایش و حذف نیست')}</small> : <><button className="small-button" type="button" onClick={()=>setEditingLine(line)}>ویرایش</button><button className="small-button" type="button" onClick={()=>removeLine(line)}>حذف</button></>}</td></tr>)}</tbody></table></div> : <p className="muted">ردیفی ثبت نشده است.</p>}
      </div></section>;
}

function SettingsPage({ categories, onSubmit, onUpdate, user }: any) {
  const [formKey, setFormKey] = useState(0);
  const [all, setAll] = useState<Category[]>([]);
  const [editing, setEditing] = useState<string>('');
  const [editKey, setEditKey] = useState(0);
  async function reloadAll() {
    if (!hasToken() || !serverReachable()) { setAll(categories); return; }
    try { setAll(await api<Category[]>('/categories?active_only=false')); } catch { setAll(categories); }
  }
  useEffect(() => { void reloadAll(); }, [categories]);
  async function submit(e: React.FormEvent<HTMLFormElement>) { e.preventDefault(); const form = e.currentTarget; try { await onSubmit(new FormData(form)); form.reset(); setFormKey(k=>k+1); } catch(e:any) { alert(tr(e.message)); } }
  function bodyFrom(c: Category, form?: FormData) {
    const defaultText = form ? String(form.get('default_amount_rial') || '').trim() : '';
    const amount = form ? (defaultText ? parseAmount(defaultText) : null) : c.default_amount_rial ?? null;
    if (amount !== null && (!Number.isSafeInteger(amount) || amount < 0)) throw new Error('مبلغ پیش‌فرض باید عدد صحیح و غیرمنفی باشد.');
    return { name: form ? String(form.get('name')).trim() : c.name, expense_type: form ? String(form.get('expense_type')) : c.expense_type,
      default_amount_rial: amount, amount_editable: form ? form.get('amount_editable') === 'on' : c.amount_editable,
      requires_attachment: form ? form.get('requires_attachment') === 'on' : c.requires_attachment, is_active: c.is_active,
      sort_order: form ? Number(form.get('sort_order') || 0) : (c as any).sort_order ?? 0,
      description: form ? (String(form.get('description') || '') || null) : (c as any).description ?? null,
      effective_from: form ? new Date().toISOString() : (c as any).effective_from ?? null };
  }
  async function saveEdit(c: Category, e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try { await onUpdate(c.id, bodyFrom(c, new FormData(e.currentTarget))); setEditing(''); await reloadAll(); } catch (err: any) { alert(tr(err.message)); }
  }
  async function toggleActive(c: Category) {
    if (c.is_active && !confirm(tr(`دسته «${c.name}» غیرفعال شود؟ هزینه‌های ثبت‌شده حفظ می‌شوند ولی هزینه جدیدی با آن ثبت نمی‌شود.`))) return;
    try { await onUpdate(c.id, { ...bodyFrom(c), is_active: !c.is_active }); await reloadAll(); } catch (err: any) { alert(tr(err.message)); }
  }
  const list = all.length ? all : categories;
  return <section className="content"><PageTitle title={tr("تنظیمات و انواع هزینه")} subtitle="تعریف، ویرایش و غیرفعال‌سازی دسته و تعرفه توسط مدیر سیستم؛ هیچ مبلغی به‌صورت پیش‌فرض تحمیل نشده است."/><div className="settings-grid"><form className="panel form-panel" onSubmit={submit}><h2>{tr("تعریف نوع هزینه")}</h2><div className="form-grid one-col"><Field label={tr("نام هزینه *")}><input name="name" required minLength={2} maxLength={160}/></Field><Field label={tr("نوع هزینه *")}><select name="expense_type"><option value="FIXED">ثابت</option><option value="VARIABLE">متغیر</option></select></Field><Field label="مبلغ پیش‌فرض (ریال)"><AmountInput key={`new-${formKey}`} name="default_amount_rial" placeholder="مثلاً 1,500,000"/></Field><Field label="ترتیب نمایش"><input name="sort_order" type="number" defaultValue="0"/></Field><Field label="توضیحات"><textarea name="description" rows={2}/></Field><label className="check"><input name="amount_editable" type="checkbox" defaultChecked/> {tr("مبلغ هزینه ثابت توسط کاربر قابل اصلاح باشد")}</label><label className="check"><input name="requires_attachment" type="checkbox"/> پیوست سند اجباری باشد</label></div><button className="primary" type="submit">{tr("ثبت دسته هزینه")}</button></form>
    <div className="panel"><div className="panel-head"><div><h2>{tr("فهرست دسته‌های هزینه")}</h2><p>{formatNumber(list.length)} دسته ثبت‌شده</p></div></div>{list.length?<div className="category-list">{list.map((c:Category)=><div key={c.id} className="category-item" style={{flexWrap:'wrap', opacity: c.is_active ? 1 : 0.6}}>
      <div><b>{c.name}</b><small>{c.expense_type==='FIXED'?'ثابت':'متغیر'}{c.requires_attachment?' · سند اجباری':''}{c.is_active?'':' · غیرفعال'}</small></div>
      <b>{c.default_amount_rial==null?'ورودی کاربر':money(c.default_amount_rial)}</b>
      {user?.role==='ADMIN' && <div className="inline-actions"><button className="small-button" type="button" onClick={()=>{ setEditing(editing===c.id?'':c.id); setEditKey(k=>k+1); }}>ویرایش</button><button className="small-button" type="button" onClick={()=>toggleActive(c)}>{c.is_active?'غیرفعال‌سازی':'فعال‌سازی'}</button></div>}
      {editing===c.id && <form key={editKey} className="form-grid one-col" style={{width:'100%'}} onSubmit={e=>saveEdit(c,e)}>
        <Field label={tr("نام هزینه *")}><input name="name" required minLength={2} maxLength={160} defaultValue={c.name}/></Field>
        <Field label={tr("نوع هزینه *")}><select name="expense_type" defaultValue={c.expense_type}><option value="FIXED">ثابت</option><option value="VARIABLE">متغیر</option></select></Field>
        <Field label="مبلغ پیش‌فرض (ریال)"><AmountInput name="default_amount_rial" initial={c.default_amount_rial}/></Field>
        <Field label="ترتیب نمایش"><input name="sort_order" type="number" defaultValue={(c as any).sort_order ?? 0}/></Field>
        <Field label="توضیحات"><textarea name="description" rows={2} defaultValue={(c as any).description || ''}/></Field>
        <label className="check"><input name="amount_editable" type="checkbox" defaultChecked={c.amount_editable}/> مبلغ قابل اصلاح باشد</label>
        <label className="check"><input name="requires_attachment" type="checkbox" defaultChecked={c.requires_attachment}/> پیوست سند اجباری باشد</label>
        <div className="inline-actions"><button className="primary" type="submit">ذخیره تغییرات</button><button className="secondary" type="button" onClick={()=>setEditing('')}>انصراف</button></div>
      </form>}
    </div>)}</div>:<EmptyState title="دسته‌ای تعریف نشده است" text="عنوان و مبالغ مصوب را مطابق دستورالعمل مجموعه ثبت کنید."/>}</div></div>
    <AuditLogPanel />
  </section>;
}

function SyncPage({ items, onRefresh, onSync, onResolve, online }: any) {
  const failed = items.filter((x:QueueItem)=>x.status==='FAILED');
  const conflicts = items.filter((x:QueueItem)=>x.status==='CONFLICT');
  return <section className="content"><PageTitle title="صف همگام‌سازی" subtitle="عملیات در انتظار، ناموفق و متعارض؛ هیچ مورد ناموفقی خودکار حذف نمی‌شود." action={<button className="primary" onClick={onSync} disabled={!online||!hasToken()}>تلاش مجدد برای همگام‌سازی</button>}/>
    <div className="stats-grid"><Stat title="در صف" value={items.length} icon="↻"/><Stat title="ناموفق" value={failed.length} icon="!"/><Stat title="دارای تعارض" value={conflicts.length} icon="⚑"/><Stat title="وضعیت اینترنت" value={online?1:0} icon="◉"/></div>
    <div className="panel"><div className="panel-head"><div><h2>جزئیات عملیات محلی</h2><p>برای بررسی خطا، نوع عملیات و پیام سرور را مشاهده کنید.</p></div><button className="text-button" onClick={onRefresh}>بازخوانی</button></div>
      {items.length?<div className="table-wrap"><table><thead><tr><th>نوع عملیات</th><th>شناسه</th><th>وضعیت</th><th>تعداد تلاش</th><th>زمان ایجاد</th><th>پیام</th><th>اقدام</th></tr></thead><tbody>{items.map((x:QueueItem)=><tr key={x.id}><td>{x.type}</td><td className="mono">{x.id.slice(0,12)}</td><td><span className={`status ${x.status==='CONFLICT'?'status-IN_PROGRESS':x.status==='FAILED'?'status-READY_FOR_ACCOUNTING':''}`}>{x.status==='PENDING'?'در انتظار':x.status==='SYNCING'?'در حال ارسال':x.status==='FAILED'?'ناموفق':'تعارض'}</span></td><td>{x.attempts}</td><td>{dateText(x.created_at)}</td><td className="error-cell">{tr(x.error || '—')}</td><td>{x.status==='CONFLICT' ? <div className="inline-actions">{x.type==='UPDATE_CASE' ? <><button className="small-button" onClick={()=>onResolve(x,'SERVER')}>پذیرش نسخه سرور</button><button className="small-button" onClick={()=>onResolve(x,'REAPPLY')}>ارسال مجدد تغییر من</button></> : <button className="small-button" onClick={()=>onResolve(x,'SERVER')}>بررسی با سرور</button>}<button className="small-button" onClick={()=>{ if (confirm(tr('این عملیات و عملیات وابسته به آن از صف کنار گذاشته شود؟ اطلاعات در سرور تغییر نمی‌کند.'))) onResolve(x,'DISCARD'); }}>کنار گذاشتن</button></div> : x.blocked_by ? <small className="block-muted">منتظر رفع مورد قبلی</small> : '—'}</td></tr>)}</tbody></table></div>:<EmptyState title="صف همگام‌سازی خالی است" text="هیچ عملیات معوقی روی این دستگاه وجود ندارد."/>}
    </div>
    {conflicts.length>0&&<div className="warning">{formatNumber(conflicts.length)} {tr("تعارض شناسایی شده است. فقط عملیات وابسته به همان پرونده/هزینه متوقف می‌شوند و بقیه صف ارسال می‌شود. برای هر تعارض «بررسی با سرور» یا «کنار گذاشتن» را انتخاب کنید.")}</div>}{items.some((x:QueueItem)=>!x.owner_user_id) && <div className="warning">برخی عملیات از نسخه قبلی هستند و شناسه مالک کاربری ندارند. برای جلوگیری از ثبت مالی به نام کاربر اشتباه، ارسال خودکار آن‌ها متوقف شده است. این موارد را حذف نکنید؛ ابتدا مالک صحیح را از روی سوابق دستگاه تعیین کنید.</div>}
  </section>;
}

function AdminUsersPage({ moduleRules, onModulesSaved }: { moduleRules: ModuleRules; onModulesSaved: (r: ModuleRules) => void }) {
  const [users, setUsers] = useState<any[]>([]);
  const [sessions, setSessions] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [passwords, setPasswords] = useState<Record<string,string>>({});
  async function reload() {
    setLoading(true);
    try {
      const [u, s] = await Promise.all([api<any[]>('/users'), api<any[]>('/auth/sessions')]);
      setUsers(u); setSessions(s);
    } catch (error: any) { setMessage(error.message); }
    finally { setLoading(false); }
  }
  useEffect(() => { void reload(); }, []);
  async function create(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault(); const formElement = e.currentTarget; const form = new FormData(formElement);
    try {
      await api('/users', { method: 'POST', body: JSON.stringify({ username: String(form.get('username')).trim().toLowerCase(),
        password: String(form.get('password')), full_name: String(form.get('full_name')).trim(),
        mobile: String(form.get('mobile') || '').trim() || null, role: String(form.get('role')) }) });
      formElement.reset(); setMessage('کاربر جدید ایجاد شد.'); await reload();
    } catch (error: any) { setMessage(error.message); }
  }
  async function update(id: string, body: any) {
    try { await api(`/users/${id}`, { method: 'PATCH', body: JSON.stringify(body) }); setMessage('اطلاعات کاربر به‌روزرسانی شد.'); await reload(); }
    catch (error: any) { setMessage(error.message); }
  }
  async function revoke(id: string) {
    if (!confirm(tr('نشست انتخاب‌شده لغو شود؟'))) return;
    try { await api(`/auth/sessions/${id}`, { method: 'DELETE' }); setMessage('نشست لغو شد.'); await reload(); }
    catch (error: any) { setMessage(error.message); }
  }
  async function resetPassword(id: string) {
    const password = passwords[id] || '';
    if (!password) { setMessage('رمز جدید را وارد کنید.'); return; }
    await update(id, { password }); setPasswords(old => ({ ...old, [id]: '' }));
  }
  return <section className="content"><PageTitle title="مدیریت کاربران و نشست‌ها" subtitle="ایجاد کاربر، تعیین نقش، غیرفعال‌سازی حساب، بازنشانی رمز و لغو نشست دستگاه‌ها" action={<button className="secondary" onClick={reload} disabled={loading}>بازخوانی</button>}/>
    {message && <div className="notice" role="status"><span>{message}</span><button onClick={()=>setMessage('')}>×</button></div>}
    <form className="panel form-panel" onSubmit={create}><h2>ایجاد کاربر جدید</h2><div className="form-grid">
      <Field label="نام کاربری *"><input name="username" required minLength={3} maxLength={80} autoComplete="off"/></Field>
      <Field label="نام و نام خانوادگی *"><input name="full_name" required minLength={2}/></Field>
      <Field label="شماره موبایل"><input name="mobile" inputMode="tel"/></Field>
      <Field label="نقش *"><select name="role" defaultValue="RECORDER">{['RECORDER','OPERATIONS_MANAGER','ACCOUNTING','ADMIN'].map(key=><option key={key} value={key}>{ROLE_LABELS[key as keyof typeof ROLE_LABELS]}</option>)}</select></Field>
      <Field label="رمز اولیه *"><input name="password" type="password" required autoComplete="new-password"/></Field>
    </div><div className="form-footer"><span className="muted">رمز عبور به‌صورت هش‌شده ذخیره می‌شود.</span><button className="primary" type="submit">ایجاد کاربر</button></div></form>
    <div className="panel"><div className="panel-head"><div><h2>کاربران سامانه</h2><p>{formatNumber(users.length)} حساب کاربری</p></div></div>
      {users.length ? <div className="table-wrap"><table><thead><tr><th>شناسه</th><th>کاربر</th><th>نام کاربری</th><th>نقش</th><th>وضعیت</th><th>بخش‌های قابل مشاهده</th><th>تعیین / تغییر رمز</th></tr></thead><tbody>{users.map(u=><tr key={u.id}><td className="mono">{u.user_code || u.id.slice(0,8)}</td><td>{u.full_name}</td><td className="mono">{u.username}</td><td><select aria-label={`نقش ${u.full_name}`} value={u.role} onChange={e=>update(u.id,{role:e.target.value})}>{Object.entries(ROLE_LABELS).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select></td><td><button className={u.is_active?'small-button':'secondary small-button'} onClick={()=>update(u.id,{is_active:!u.is_active})}>{u.is_active?'فعال · غیرفعال‌سازی':'غیرفعال · فعال‌سازی'}</button></td><td><UserModulesEditor value={u.allowed_modules ?? null} onSave={(m)=>update(u.id,{allowed_modules:m})} /></td><td><div className="inline-actions"><input type="password" placeholder="رمز جدید" value={passwords[u.id]||''} onChange={e=>setPasswords(old=>({...old,[u.id]:e.target.value}))}/><button className="small-button" onClick={()=>resetPassword(u.id)}>ثبت</button></div></td></tr>)}</tbody></table></div> : <EmptyState title="کاربری یافت نشد" text="برای شروع، یک حساب جدید ایجاد کنید."/>}
    </div>
    <ModulesPanel rules={moduleRules} users={users} onSaved={onModulesSaved} />
    <BackupPanel />
    <BackupSettingsPanel />
    <div className="panel"><div className="panel-head"><div><h2>نشست‌های فعال و غیرفعال</h2><p>نشست هر دستگاه همراه با آخرین فعالیت و امکان لغو دسترسی</p></div><b>{formatNumber(sessions.filter(s=>s.is_active).length)} فعال</b></div>
      {sessions.length ? <div className="table-wrap"><table><thead><tr><th>کاربر</th><th>دستگاه</th><th>نشانی IP</th><th>آخرین فعالیت</th><th>انقضا</th><th>وضعیت</th><th></th></tr></thead><tbody>{sessions.map(s=><tr key={s.id}><td>{s.full_name}<small className="block-muted">{s.username}</small></td><td>{s.device_id?.slice(0,12)||'نامشخص'}<small className="block-muted">{s.user_agent?.slice(0,42)||'—'}</small></td><td className="mono">{s.ip_address||'—'}</td><td>{dateText(s.last_used_at)}</td><td>{dateText(s.expires_at)}</td><td>{s.is_active?'فعال':'غیرفعال'}</td><td>{s.is_active&&<button className="small-button" onClick={()=>revoke(s.id)}>لغو نشست</button>}</td></tr>)}</tbody></table></div> : <EmptyState title="نشستی ثبت نشده است" text="پس از ورود کاربران، نشست‌های دستگاه در این قسمت نمایش داده می‌شود."/>}
    </div>
  </section>;
}

function FollowUpCell({ row }: { row: Partial<FollowUpFields> }) {
  const status = String(row.followup_status || 'new').toLowerCase();
  return <td className="follow-cell">
    <span className={`follow-tag ${status}`}>{row.followup_label || '—'}</span>
    {row.promise_date_jalali && <small>قول پرداخت: {row.promise_date_jalali}</small>}
    {row.reminder && <small>یادآور: {row.reminder}</small>}
  </td>;
}

type CaseExpenseGroup = { caseId: string; caseNumber: string; expenses: BankReconciliationExpense[]; totalRial: number };

function groupCaseExpenses(expenses: BankReconciliationExpense[]): CaseExpenseGroup[] {
  const byCase = new Map<string, BankReconciliationExpense[]>();
  for (const expense of expenses) byCase.set(expense.case_id, [...(byCase.get(expense.case_id) || []), expense]);
  return [...byCase.entries()].filter(([, items]) => items.length > 1).map(([caseId, items]) => ({
    caseId, caseNumber: items[0].case_number || '—', expenses: items,
    totalRial: items.reduce((sum, item) => sum + item.amount_rial, 0),
  }));
}

function sameExpenseIds(left: string[], right: string[]) {
  return left.length === right.length && [...left].sort().join('|') === [...right].sort().join('|');
}

function defaultMatchValue(line: BankReconciliationLine, groups: CaseExpenseGroup[]) {
  const ids = line.suggested_expense_ids || [];
  if (ids.length === 1) return `expense:${ids[0]}`;
  if (ids.length > 1) {
    const group = groups.find(item => sameExpenseIds(item.expenses.map(exp => exp.id), ids));
    return group ? `case:${group.caseId}` : 'suggested';
  }
  return '';
}

function MatchOptions({ line, expenses, groups }: { line: BankReconciliationLine; expenses: BankReconciliationExpense[]; groups: CaseExpenseGroup[] }) {
  const suggestedIds = line.suggested_expense_ids || [];
  const suggestedGroup = suggestedIds.length > 1
    ? groups.find(group => sameExpenseIds(group.expenses.map(exp => exp.id), suggestedIds)) : null;
  const suggestedSingle = suggestedIds.length === 1 ? suggestedIds[0] : null;
  const suggestedSubset = suggestedIds.length > 1 && !suggestedGroup;
  const suggestedExpenses = suggestedSubset
    ? suggestedIds.map(id => expenses.find(exp => exp.id === id)).filter((exp): exp is BankReconciliationExpense => Boolean(exp)) : [];
  const sortedExpenses = [...expenses].sort((a, b) => Number(b.amount_rial === line.debit_rial) - Number(a.amount_rial === line.debit_rial));
  const sortedGroups = [...groups].sort((a, b) => Number(b.totalRial === line.debit_rial) - Number(a.totalRial === line.debit_rial));
  return <>
    {suggestedSubset && <option value="suggested">{suggestedExpenses.length === suggestedIds.length
      ? `پیشنهاد: پرونده ${suggestedExpenses[0].case_number || '—'} · ${formatNumber(suggestedIds.length)} هزینه · جمع ${money(suggestedExpenses.reduce((sum, exp) => sum + exp.amount_rial, 0))}`
      : 'پیشنهاد تطبیق گروهی'}</option>}
    {sortedExpenses.length > 0 && <optgroup label={tr("هزینه‌های تکی")}>
      {sortedExpenses.map(exp => <option key={exp.id} value={`expense:${exp.id}`}>{exp.id === suggestedSingle ? 'پیشنهاد: ' : exp.amount_rial === line.debit_rial ? 'مبلغ برابر · ' : ''}{exp.date_jalali || '—'} · {exp.case_number || '—'} · {exp.category_name} · {money(exp.amount_rial)}</option>)}
    </optgroup>}
    {sortedGroups.length > 0 && <optgroup label={tr("همه هزینه‌های یک پرونده")}>
      {sortedGroups.map(group => <option key={group.caseId} value={`case:${group.caseId}`}>{suggestedGroup?.caseId === group.caseId ? 'پیشنهاد: ' : group.totalRial === line.debit_rial ? 'مبلغ برابر · ' : ''}{tr("پرونده")} {group.caseNumber} · {formatNumber(group.expenses.length)} {tr("هزینه · جمع")} {money(group.totalRial)}</option>)}
    </optgroup>}
  </>;
}

function BankReconciliationPanel() {
  const [account, setAccount] = useState('');
  const [fromDate, setFromDate] = useState('');
  const [toDate, setToDate] = useState('');
  const [report, setReport] = useState<BankReconciliationReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [choices, setChoices] = useState<Record<string, string>>({});
  function params() {
    const query = new URLSearchParams();
    if (fromDate) query.set('from_date', jalaliDateToIsoRange(fromDate, false));
    if (toDate) query.set('to_date', jalaliDateToIsoRange(toDate, true));
    if (account) query.set('bank_account', account);
    return query;
  }
  async function fetchReport(query = params()) {
    if (!hasToken()) { alert(tr('برای دریافت گزارش مغایرت‌گیری از سرور وارد حساب کاربری شوید.')); return; }
    setLoading(true);
    try {
      setReport(await api<BankReconciliationReport>(`/reports/bank-reconciliation?${query}`));
      setChoices({});
    } catch (error: any) { alert(tr(error.message)); } finally { setLoading(false); }
  }
  useEffect(() => { if (hasToken()) void fetchReport(); }, []);
  async function runAutoMatch() {
    if (!hasToken()) { alert(tr('برای تطبیق خودکار از سرور وارد حساب کاربری شوید.')); return; }
    setBusy('auto'); setMessage('');
    try {
      const result = await api<{ matched_count: number; unmatched_count: number }>(
        `/reports/bank-reconciliation/auto-match?${params()}`, { method: 'POST' });
      setMessage(`تطبیق خودکار انجام شد: ${formatNumber(result.matched_count)} ردیف تطبیق شد${result.unmatched_count ? ` و ${formatNumber(result.unmatched_count)} ردیف بدون صورت‌حساب ماند` : ''}.`);
      await fetchReport();
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  const caseGroups = report ? groupCaseExpenses(report.without_statement) : [];
  async function matchLine(line: BankReconciliationLine) {
    const value = choices[line.id] ?? defaultMatchValue(line, caseGroups);
    if (!value) { alert(tr('برای این ردیف یک هزینه یا پرونده انتخاب کنید.')); return; }
    let expenseIds: string[];
    if (value === 'suggested') {
      expenseIds = line.suggested_expense_ids || [];
    } else if (value.startsWith('expense:')) {
      expenseIds = [value.slice('expense:'.length)];
    } else {
      const group = caseGroups.find(item => `case:${item.caseId}` === value);
      if (!group) { alert(tr('پرونده انتخاب‌شده پیدا نشد.')); return; }
      expenseIds = group.expenses.map(exp => exp.id);
    }
    if (!expenseIds.length) { alert(tr('برای این ردیف یک هزینه یا پرونده انتخاب کنید.')); return; }
    setBusy(`match-${line.id}`); setMessage('');
    try {
      await api('/reports/bank-reconciliation/match', { method: 'POST',
        body: JSON.stringify({ bank_line_id: line.id, expense_ids: expenseIds }) });
      setMessage('تطبیق دستی ذخیره شد.');
      await fetchReport();
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  async function unmatchLine(line: BankReconciliationLine) {
    if (!confirm(tr('تطبیق این ردیف بانکی حذف شود؟'))) return;
    setBusy(`unmatch-${line.id}`); setMessage('');
    try {
      await api(`/reports/bank-reconciliation/match/${line.id}`, { method: 'DELETE' });
      setMessage('تطبیق حذف شد.');
      await fetchReport();
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  async function download(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت خروجی از سرور وارد حساب کاربری شوید.')); return; }
    setBusy(format);
    try {
      saveReportBlob(await api<Blob>(`/reports/bank-reconciliation/export.${format}?${params()}`),
        `Gomrok-bank-reconciliation.${format}`);
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  return <div className="panel">
    <div className="panel-head"><div><h2>مغایرت‌گیری بانکی</h2><p>{tr("تطبیق خودکار و دستی خطوط برداشت بانک با هزینه‌ها یا همه هزینه‌های یک پرونده؛ خطوط تطبیق‌نشده با برچسب «بدون صورت‌حساب» و هزینه‌های بدون خط بانکی نمایش داده می‌شوند؛ همراه خروجی Excel و PDF.")}</p></div><b>{report ? `${formatNumber(report.summary.unmatched_lines_count)} بدون صورت‌حساب` : '—'}</b></div>
    <div className="inline-actions report-actions">
      <Field label={tr("حساب بانکی")}><select value={account} disabled={loading || !!busy} onChange={e => setAccount(e.target.value)}><option value="">همه حساب‌ها</option>{(report?.available_accounts || []).map(item => <option key={item.id} value={item.account_title}>{item.account_title} — {item.bank_name}</option>)}</select></Field>
      <Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۹/۰۱" value={fromDate} onChange={setFromDate} /></Field>
      <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۹/۳۰" value={toDate} onChange={setToDate} /></Field>
      <button className="primary" type="button" disabled={loading || !!busy} onClick={() => { setMessage(''); void fetchReport(); }}>{loading ? 'در حال محاسبه…' : 'محاسبه مغایرت‌گیری'}</button>
      <button className="secondary" type="button" disabled={loading || !!busy} onClick={() => void runAutoMatch()}>{busy === 'auto' ? 'در حال تطبیق…' : 'تطبیق خودکار'}</button>
      <button className="secondary" type="button" disabled={!report || loading || !!busy} onClick={() => void download('xlsx')}>{busy === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel مغایرت‌گیری'}</button>
      <button className="secondary" type="button" disabled={!report || loading || !!busy} onClick={() => void download('pdf')}>{busy === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF مغایرت‌گیری'}</button>
    </div>
    {message && <p className="muted" role="status">{message}</p>}
    {report ? <>
      <p className="muted" style={{ marginBottom: 8 }}>خطوط برداشت: {formatNumber(report.summary.lines_count)} · تطبیق‌شده: {formatNumber(report.summary.matched_lines_count)} ({money(report.summary.matched_lines_total_rial)}) · بدون صورت‌حساب: {formatNumber(report.summary.unmatched_lines_count)} ({money(report.summary.unmatched_lines_total_rial)}{tr(") · هزینه‌های بدون خط بانکی:")} {formatNumber(report.summary.without_statement_count)} ({money(report.summary.without_statement_total_rial)})</p>
      <h3>خطوط برداشت بانکی ({formatNumber(report.lines.length)})</h3>
      {report.lines.length ? <div className="table-wrap"><table className="report-table">
        <thead><tr><th>تاریخ</th><th>حساب</th><th>شرح / مرجع</th><th>برداشت</th><th>وضعیت</th><th>{tr("هزینه‌های تطبیق‌شده")}</th><th></th></tr></thead>
        <tbody>{report.lines.map(line => <tr key={line.id}>
          <td>{line.date_jalali || '—'}{line.time ? <small className="block-muted">{line.time}</small> : null}</td>
          <td>{line.bank_account}</td>
          <td>{[line.title, line.description].filter(Boolean).join(' — ') || '—'}{line.reference ? <small className="block-muted">{line.reference}</small> : null}</td>
          <td>{money(line.debit_rial)}</td>
          <td>{line.expenses.length ? <><span className="follow-tag paid">{line.match_type_label ? `تطبیق‌شده · ${line.match_type_label}` : line.status_label}</span><small className="block-muted">{[line.matched_by_name, line.matched_at_jalali].filter(Boolean).join(' · ') || '—'}</small></> : <><span className="amount-due">{line.status_label}</span>{line.suggested_expense_ids?.length ? <small className="block-muted">پیشنهاد تطبیق آماده است</small> : null}</>}</td>
          <td>{line.expenses.length ? <>{line.expenses.map(exp => <div key={exp.id}>{exp.case_number || '—'} · {exp.category_name}<small className="block-muted">{[exp.tractor_plate, exp.owner_name, exp.date_jalali, money(exp.amount_rial)].filter(Boolean).join(' · ')}</small></div>)}{line.expenses.length > 1 && <small className="block-muted">جمع: {money(line.expenses.reduce((sum, exp) => sum + exp.amount_rial, 0))}</small>}</> : line.case_number ? <span className="muted">{tr("پرونده")} {line.case_number}</span> : '—'}</td>
          <td>{line.expenses.length ? <button className="small-button danger" type="button" disabled={!!busy} onClick={() => void unmatchLine(line)}>حذف تطبیق</button> : <div className="inline-actions" style={{ flexWrap: 'wrap' }}>
            <select aria-label={tr(`انتخاب هزینه یا پرونده برای ردیف ${line.date_jalali || ''}`)} value={choices[line.id] ?? defaultMatchValue(line, caseGroups)} disabled={!!busy || !report.without_statement.length} onChange={e => setChoices(prev => ({ ...prev, [line.id]: e.target.value }))}>
              <option value="">{tr("انتخاب هزینه یا پرونده…")}</option>
              <MatchOptions line={line} expenses={report.without_statement} groups={caseGroups} />
            </select>
            <button className="small-button" type="button" disabled={!!busy || !report.without_statement.length} onClick={() => void matchLine(line)}>{busy === `match-${line.id}` ? 'در حال ثبت…' : 'تطبیق دستی'}</button>
          </div>}</td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">خط برداشتی در این بازه وجود ندارد.</p>}
      <h3 style={{ marginTop: 16 }}>{tr("هزینه‌های بدون خط بانکی (")}{formatNumber(report.without_statement.length)} مورد)</h3>
      {report.without_statement.length ? <div className="table-wrap"><table className="report-table">
        <thead><tr><th>{tr("تاریخ هزینه")}</th><th>{tr("شماره پرونده")}</th><th>پلاک</th><th>{tr("صاحب بار")}</th><th>{tr("عنوان هزینه")}</th><th>نوع</th><th>حساب</th><th>توضیح</th><th>مبلغ</th></tr></thead>
        <tbody>{report.without_statement.map(exp => <tr key={exp.id}>
          <td>{exp.date_jalali || '—'}{exp.time ? <small className="block-muted">{exp.time}</small> : null}</td>
          <td className="mono">{exp.case_number || '—'}</td>
          <td>{exp.tractor_plate || '—'}</td>
          <td>{exp.owner_name || '—'}</td>
          <td>{exp.category_name}</td>
          <td>{exp.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td>
          <td>{exp.bank_account || '—'}</td>
          <td>{exp.description || '—'}</td>
          <td><b>{money(exp.amount_rial)}</b></td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">{tr("همه هزینه‌های این بازه خط بانکی دارند.")}</p>}
    </> : <p className="muted">در حال دریافت گزارش مغایرت‌گیری…</p>}
  </div>;
}

function DataHealthPanel({ user }: { user: User }) {
  const canFix = user.role === 'ADMIN';
  const [report, setReport] = useState<DataHealthReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  async function runCheck(showAlert = true) {
    if (!hasToken()) { if (showAlert) alert(tr('برای بررسی سلامت داده از سرور وارد حساب کاربری شوید.')); return; }
    setLoading(true);
    try { setReport(await api<DataHealthReport>('/reports/data-health')); }
    catch (error: any) { alert(tr(error.message)); } finally { setLoading(false); }
  }
  useEffect(() => { if (hasToken()) void runCheck(false); }, []);
  async function fixSimple() {
    const fixable = report ? report.counts.filter(item => item.fixable && item.count > 0) : [];
    const summary = fixable.map(item => `${item.label}: ${formatNumber(item.count)} مورد`).join('\n');
    if (!confirm(tr(`این موارد ساده به‌طور خودکار اصلاح شوند؟${summary ? `\n${summary}` : ''}`))) return;
    setBusy('fix'); setMessage('');
    try {
      const result = await api<{ fixed_count: number; reconciliation_links_removed: number; followups_removed: number }>(
        '/reports/data-health/fix', { method: 'POST' });
      const details = [
        result.reconciliation_links_removed ? `${formatNumber(result.reconciliation_links_removed)} تطبیق بی‌اعتبار` : '',
        result.followups_removed ? `${formatNumber(result.followups_removed)} پیگیری بدون پرونده` : '',
      ].filter(Boolean);
      setMessage(`اصلاح خودکار انجام شد: ${formatNumber(result.fixed_count)} مورد${details.length ? ` (${details.join(' · ')})` : ''}.`);
      await runCheck(false);
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  async function download(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت خروجی از سرور وارد حساب کاربری شوید.')); return; }
    setBusy(format);
    try { saveReportBlob(await api<Blob>(`/reports/data-health/export.${format}`), `Gomrok-data-health.${format}`); }
    catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  const foundKinds = report ? report.counts.filter(item => item.count > 0) : [];
  return <div className="panel">
    <div className="panel-head"><div><h2>بررسی سلامت داده</h2><p>{tr("یافتن ناسازگاری داده‌ها مثل هزینه بدون پرونده، حساب تعریف‌نشده، مانده منفی، هزینه تکراری، هزینه روی پرونده بسته، تطبیق بانکی بی‌اعتبار و پیگیری بدون پرونده؛ موارد ساده به‌طور خودکار اصلاح می‌شوند.")}</p></div><b>{report ? (report.summary.total_count ? `${formatNumber(report.summary.total_count)} مورد` : 'داده‌ها سالم است') : '—'}</b></div>
    <div className="inline-actions report-actions">
      <button className="primary" type="button" disabled={loading || !!busy} onClick={() => { setMessage(''); void runCheck(); }}>{loading ? 'در حال بررسی…' : 'بررسی مجدد'}</button>
      {canFix && <button className="secondary" type="button" disabled={!report || !report.summary.fixable_count || loading || !!busy} onClick={() => void fixSimple()}>{busy === 'fix' ? 'در حال اصلاح…' : report?.summary.fixable_count ? `اصلاح خودکار (${formatNumber(report.summary.fixable_count)} مورد)` : 'اصلاح خودکار'}</button>}
      <button className="secondary" type="button" disabled={!report || loading || !!busy} onClick={() => void download('xlsx')}>{busy === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel سلامت داده'}</button>
      <button className="secondary" type="button" disabled={!report || loading || !!busy} onClick={() => void download('pdf')}>{busy === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF سلامت داده'}</button>
    </div>
    {message && <p className="muted" role="status">{message}</p>}
    {report ? <>
      <p className="muted" style={{ marginBottom: 8 }}>زمان بررسی: {report.checked_at_jalali} · مجموع موارد: {formatNumber(report.summary.total_count)} · قابل اصلاح خودکار: {formatNumber(report.summary.fixable_count)}{foundKinds.length ? ` · ${foundKinds.map(item => `${item.label}: ${formatNumber(item.count)}`).join(' · ')}` : ''}</p>
      {report.issues.length ? <div className="table-wrap"><table className="report-table">
        <thead><tr><th>نوع مشکل</th><th>بخش</th><th>مرجع</th><th>توضیح</th><th>اصلاح خودکار</th></tr></thead>
        <tbody>{report.issues.map((issue, index) => <tr key={`${issue.kind}-${issue.entity_id}-${index}`}>
          <td><span className="amount-due">{issue.kind_label}</span></td>
          <td>{issue.entity_label}</td>
          <td className="mono">{issue.reference || '—'}</td>
          <td>{issue.message}</td>
          <td>{issue.fixable ? 'بله' : 'خیر'}</td>
        </tr>)}</tbody>
      </table></div> : <p className="muted">مشکلی پیدا نشد؛ داده‌ها سالم است.</p>}
    </> : <p className="muted">در حال دریافت نتیجه بررسی سلامت داده…</p>}
  </div>;
}

function ReportsPage({ user }: { user: User }) {
  const canViewBankReports = user.role === 'ADMIN' || user.role === 'ACCOUNTING';
  const canViewHealth = user.role === 'ADMIN' || user.role === 'OPERATIONS_MANAGER' || user.role === 'ACCOUNTING';
  const canEditAging = user.role === 'ADMIN' || user.role === 'OPERATIONS_MANAGER' || user.role === 'ACCOUNTING';
  const [groupBy,setGroupBy] = useState('category');
  const [fromDate,setFromDate] = useState('');
  const [toDate,setToDate] = useState('');
  const [rows,setRows] = useState<any[]>([]);
  const [profitRows,setProfitRows] = useState<any[]>([]);
  const [incomplete,setIncomplete] = useState<any[]>([]);
  const [loading,setLoading] = useState(false);
  const [caseRows,setCaseRows] = useState<any[]>([]);
  const [selectedCases,setSelectedCases] = useState<Record<string, boolean>>({});
  const [downloading,setDownloading] = useState('');
  const [bankAccount,setBankAccount] = useState('');
  const [bankReport,setBankReport] = useState<any | null>(null);
  const [bankDownloading,setBankDownloading] = useState('');
  const [bankLoading,setBankLoading] = useState(false);
  const [agingAsOf,setAgingAsOf] = useState('');
  const [agingOwner,setAgingOwner] = useState('');
  const [agingBucket,setAgingBucket] = useState('');
  const [agingFollowup,setAgingFollowup] = useState('');
  const [agingQuery,setAgingQuery] = useState('');
  const [agingReport,setAgingReport] = useState<ReceivablesAging | null>(null);
  const [profitOwner,setProfitOwner] = useState('');
  const [profitFrom,setProfitFrom] = useState('');
  const [profitTo,setProfitTo] = useState('');
  const [caseProfit,setCaseProfit] = useState<CaseProfitReport | null>(null);
  const [profitLoading,setProfitLoading] = useState(false);
  const [profitDownloading,setProfitDownloading] = useState('');
  const [breakdownDimension,setBreakdownDimension] = useState('cargo_type');
  const [breakdownFrom,setBreakdownFrom] = useState('');
  const [breakdownTo,setBreakdownTo] = useState('');
  const [breakdownQuery,setBreakdownQuery] = useState('');
  const [caseBreakdown,setCaseBreakdown] = useState<CaseBreakdownReport | null>(null);
  const [breakdownLoading,setBreakdownLoading] = useState(false);
  const [breakdownDownloading,setBreakdownDownloading] = useState('');
  const [followEdit,setFollowEdit] = useState<{ kind: 'case' | 'owner'; key: string; status: string; promise: string; reminder: string } | null>(null);
  const [followSaving,setFollowSaving] = useState(false);
  const [agingDownloading,setAgingDownloading] = useState('');
  const [agingLoading,setAgingLoading] = useState(false);
  function rangeParams() {
    const params = new URLSearchParams();
    if (fromDate) params.set('from_date', jalaliDateToIsoRange(fromDate, false));
    if (toDate) params.set('to_date', jalaliDateToIsoRange(toDate, true));
    return params;
  }
  function bankReportParams(account = bankAccount) {
    const params = rangeParams();
    if (account) params.set('bank_account', account);
    return params;
  }
  function profitParams() {
    const params = new URLSearchParams();
    if (profitFrom) params.set('from_date', jalaliDateToIsoRange(profitFrom, false));
    if (profitTo) params.set('to_date', jalaliDateToIsoRange(profitTo, true));
    if (profitOwner) params.set('owner_id', profitOwner);
    return params;
  }
  function breakdownParams() {
    const params = new URLSearchParams({ dimension: breakdownDimension });
    if (breakdownFrom) params.set('from_date', jalaliDateToIsoRange(breakdownFrom, false));
    if (breakdownTo) params.set('to_date', jalaliDateToIsoRange(breakdownTo, true));
    if (breakdownQuery.trim()) params.set('q', breakdownQuery.trim());
    return params;
  }
  function agingParams() {
    const params = new URLSearchParams();
    if (agingAsOf) params.set('as_of', jalaliDateToIsoRange(agingAsOf, false));
    if (agingOwner) params.set('owner_id', agingOwner);
    if (agingBucket) params.set('bucket', agingBucket);
    if (agingFollowup) params.set('followup_status', agingFollowup);
    if (agingQuery.trim()) params.set('q', agingQuery.trim());
    return params;
  }
  async function runReport() {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setLoading(true);
    try {
      const params = new URLSearchParams({ group_by: groupBy });
      const range = rangeParams();
      const from = range.get('from_date'); const to = range.get('to_date');
      if (from) params.set('from_date', from);
      if (to) params.set('to_date', to);
      const bankReq = canViewBankReports ? api<any>(`/reports/bank-accounts?${bankReportParams()}`) : Promise.resolve(null);
      const [data, profit, docs, caseData, bankData, agingData, caseProfitData, breakdownData] = await Promise.all([
        api<any[]>(`/reports/expense-summary?${params}`),
        api<any[]>(`/reports/owner-profit?${range}`),
        api<any[]>('/reports/incomplete-documents'),
        api<any[]>(`/reports/cases?${range}`),
        bankReq,
        api<ReceivablesAging>(`/reports/receivables-aging?${agingParams()}`),
        api<CaseProfitReport>(`/reports/case-profit?${profitParams()}`),
        api<CaseBreakdownReport>(`/reports/case-breakdown?${breakdownParams()}`),
      ]);
      setRows(data); setProfitRows(profit); setIncomplete(docs);
      setCaseRows(caseData); setSelectedCases({});
      setAgingReport(agingData);
      setCaseProfit(caseProfitData);
      setCaseBreakdown(breakdownData);
      if (canViewBankReports) setBankReport(bankData);
    } catch(e:any) { alert(tr(e.message)); } finally { setLoading(false); }
  }
  async function changeBankAccount(account: string) {
    setBankAccount(account);
    if (!hasToken() || !canViewBankReports) return;
    setBankLoading(true);
    try { setBankReport(await api<any>(`/reports/bank-accounts?${bankReportParams(account)}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setBankLoading(false); }
  }
  async function downloadBankReport(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setBankDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/bank-accounts/export.${format}?${bankReportParams()}`), `Gomrok-bank-accounts-report.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setBankDownloading(''); }
  }
  async function runAging() {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setAgingLoading(true);
    try { setAgingReport(await api<ReceivablesAging>(`/reports/receivables-aging?${agingParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setAgingLoading(false); }
  }
  async function downloadAging(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setAgingDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/receivables-aging/export.${format}?${agingParams()}`), `Gomrok-receivables-aging.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setAgingDownloading(''); }
  }
  function startFollowEdit(kind: 'case' | 'owner', key: string, row: Pick<FollowUpFields, 'followup_status' | 'promise_date_jalali' | 'reminder'>) {
    setFollowEdit({ kind, key, status: row.followup_status, promise: row.promise_date_jalali || '', reminder: row.reminder || '' });
  }
  async function saveFollowUp() {
    if (!followEdit) return;
    setFollowSaving(true);
    try {
      const path = followEdit.kind === 'case' ? `/reports/receivables-aging/follow-up/${followEdit.key}` : `/reports/receivables-aging/owner-follow-up/${followEdit.key}`;
      await api<FollowUpFields>(
        path, { method: 'PUT', body: JSON.stringify({ status: followEdit.status, promise_date_jalali: followEdit.promise || null, reminder: followEdit.reminder || null }) });
      setFollowEdit(null);
      // Reload with active filters so rows that no longer match the follow-up status disappear.
      await runAging();
    } catch(e:any) { alert(tr(e.message)); } finally { setFollowSaving(false); }
  }
  async function runCaseProfit() {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setProfitLoading(true);
    try { setCaseProfit(await api<CaseProfitReport>(`/reports/case-profit?${profitParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setProfitLoading(false); }
  }
  async function downloadCaseProfit(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setProfitDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/case-profit/export.${format}?${profitParams()}`), `Gomrok-case-profit.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setProfitDownloading(''); }
  }
  async function runCaseBreakdown() {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setBreakdownLoading(true);
    try { setCaseBreakdown(await api<CaseBreakdownReport>(`/reports/case-breakdown?${breakdownParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setBreakdownLoading(false); }
  }
  async function downloadCaseBreakdown(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    setBreakdownDownloading(format);
    try {
      saveReportBlob(await api<Blob>(`/reports/case-breakdown/export.${format}?${breakdownParams()}`), `Gomrok-case-breakdown.${format}`);
    } catch(e:any) { alert(tr(e.message)); } finally { setBreakdownDownloading(''); }
  }
  async function downloadExpenses() {
    if (!hasToken()) return;
    const params = new URLSearchParams({ report_type: 'expenses' });
    for (const [key, value] of rangeParams()) params.set(key, value);
    try { saveReportBlob(await api<Blob>(`/reports/export.xlsx?${params}`), 'Gomrok-expenses-report.xlsx'); }
    catch(e:any) { alert(tr(e.message)); }
  }
  const chosenIds = caseRows.filter(c => selectedCases[c.id]).map(c => c.id);
  const allSelected = caseRows.length > 0 && chosenIds.length === caseRows.length;
  function toggleAll(checked: boolean) {
    setSelectedCases(checked ? Object.fromEntries(caseRows.map(c => [c.id, true])) : {});
  }
  async function downloadSelected(format: 'xlsx'|'pdf') {
    if (!hasToken()) { alert(tr('برای دریافت گزارش از سرور وارد حساب کاربری شوید.')); return; }
    if (!chosenIds.length) { alert(tr('حداقل یک پرونده انتخاب کنید.')); return; }
    const params = new URLSearchParams();
    if (format === 'xlsx') params.set('report_type', 'cases');
    for (const [key, value] of rangeParams()) params.set(key, value);
    params.set('case_ids', chosenIds.join(','));
    setDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/export.${format}?${params}`), `Gomrok-cases-report.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setDownloading(''); }
  }
  useEffect(()=>{ if(hasToken()) runReport(); },[]);
  const totalProfit = profitRows.reduce((sum,x)=>sum+x.profit_rial,0);
  const marginText = (value: number | null) => value === null ? '—' : `${percentNumber(value)}٪`;
  const followForm = followEdit && <div className="inline-actions">
    <Field label="وضعیت پیگیری"><select value={followEdit.status} onChange={e => setFollowEdit({ ...followEdit, status: e.target.value })}>{(agingReport?.followup_statuses || []).map(s => <option key={s.key} value={s.key}>{s.label}</option>)}</select></Field>
    <Field label="تاریخ قول پرداخت"><JalaliDateInput value={followEdit.promise} onChange={value => setFollowEdit({ ...followEdit, promise: value })} /></Field>
    <Field label="یادآور"><input value={followEdit.reminder} onChange={e => setFollowEdit({ ...followEdit, reminder: e.target.value })} placeholder="یادآور پیگیری…" /></Field>
    <button className="primary" type="button" disabled={followSaving} onClick={saveFollowUp}>{followSaving ? 'در حال ذخیره…' : 'ذخیره پیگیری'}</button>
    <button className="secondary" type="button" onClick={() => setFollowEdit(null)}>انصراف</button>
  </div>;
  const followTitle = followEdit?.kind === 'case'
    ? `پرونده ${agingReport?.cases.find(c => c.case_id === followEdit.key)?.case_number || ''}`
    : agingReport?.owners.find(o => (o.owner_id || 'none') === followEdit?.key)?.owner_name || 'صاحب بار';
  const followEditor = (kind: 'case' | 'owner') => canEditAging && followEdit?.kind === kind
    ? <div className="follow-editor"><b>ثبت پیگیری برای {tr(followTitle)}</b>{followForm}</div> : null;
  return <section className="content"><PageTitle title="گزارش‌ها" subtitle={tr("گزارش هزینه بر اساس دسته، نوع، صاحب بار یا کاربر؛ گزارش پرونده‌ها با بازه زمانی و خروجی Excel و PDF؛ سود صاحب بار؛ گزارش حساب‌های بانکی برای حسابدار.")} />
    <div className="panel report-filter"><Field label="گروه‌بندی"><select value={groupBy} onChange={e=>setGroupBy(e.target.value)}><option value="category">{tr("نوع هزینه")}</option><option value="type">ثابت / متغیر</option><option value="owner">{tr("صاحب بار")}</option><option value="user">کاربر ثبت‌کننده</option></select></Field><Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۰۱" value={fromDate} onChange={setFromDate} /></Field><Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۳۰" value={toDate} onChange={setToDate} /></Field><button className="primary" onClick={runReport} disabled={loading}>{loading?'در حال دریافت…':'اجرای گزارش'}</button><div className="export-actions"><button className="secondary" onClick={downloadExpenses}>{tr("خروجی هزینه‌ها Excel")}</button></div></div>
    {canViewBankReports && <div className="panel">
      <div className="panel-head"><div><h2>گزارش حساب‌های بانکی</h2><p>{tr('مانده واقعی، واریز و برداشت هر حساب در بازه زمانی و گردش تراکنش‌ها با پلاک و صاحب تریلی و جزئیات هزینه‌ها؛ همراه خروجی Excel و PDF و چاپ گزارش.')}</p></div><b>{bankReport ? money(bankReport.totals?.balance_rial || 0) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label={tr("حساب بانکی گزارش")}><select value={bankAccount} disabled={bankLoading} onChange={e => void changeBankAccount(e.target.value)}><option value="">همه حساب‌ها</option>{(bankReport?.available_accounts || []).map((b:any) => <option key={b.id} value={b.account_title}>{b.account_title} — {b.bank_name}</option>)}</select></Field>
        <button className="secondary" type="button" disabled={!bankReport?.accounts?.length || bankLoading || !!bankDownloading} onClick={() => downloadBankReport('xlsx')}>{bankDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel گزارش بانکی'}</button>
        <button className="secondary" type="button" disabled={!bankReport?.accounts?.length || bankLoading || !!bankDownloading} onClick={() => downloadBankReport('pdf')}>{bankDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF گزارش بانکی'}</button>
        <button className="secondary" type="button" disabled={!bankReport?.accounts?.length || bankLoading} onClick={() => bankReport && printBankReport(bankReport, bankAccount, fromDate, toDate)}>چاپ گزارش بانکی</button>
      </div>
      {bankReport ? bankReport.accounts.length ? <>
        <div className="table-wrap"><table>
          <thead><tr><th>حساب</th><th>بانک</th><th>شماره حساب</th><th>موجودی اولیه</th><th>واریز بازه</th><th>برداشت بازه</th><th>مانده پایان بازه</th><th>مانده فعلی</th></tr></thead>
          <tbody>{bankReport.accounts.map((a:any) => <tr key={a.id}><td>{a.account_title}{a.is_active ? '' : ' · غیرفعال'}</td><td>{a.bank_name}</td><td className="mono">{a.account_number || '—'}</td><td>{money(a.opening_balance_rial)}</td><td>{money(a.period_credit_rial)}</td><td>{money(a.period_debit_rial)}</td><td>{money(a.closing_balance_rial)}</td><td className={a.balance_rial < 0 ? 'amount-due' : undefined}><b>{signedMoney(a.balance_rial)}</b></td></tr>)}</tbody>
        </table></div>
        <p className="muted" style={{ marginTop: 8 }}>جمع مانده فعلی: {money(bankReport.totals.balance_rial)} · جمع واریز بازه: {money(bankReport.totals.period_credit_rial)} · جمع برداشت بازه: {money(bankReport.totals.period_debit_rial)} · جمع مانده پایان بازه: {money(bankReport.totals.closing_balance_rial)}</p>
        <h3 style={{ marginTop: 16 }}>گردش حساب‌ها ({formatNumber(bankReport.lines.length)} تراکنش)</h3>
        {bankReport.lines.length ? <div className="table-wrap"><table>
          <thead><tr><th>تاریخ</th><th>ساعت</th><th>حساب</th><th>شرح</th><th>مرجع</th><th>{tr('پلاک تریلی')}</th><th>{tr('صاحب تریلی')}</th><th>برداشت</th><th>واریز</th><th>مانده پس از تراکنش</th><th>ثبت‌کننده</th></tr></thead>
          <tbody>{bankReport.lines.map((l:any) => <tr key={l.id}><td>{l.date_jalali}</td><td>{l.time}</td><td>{l.bank_account}</td><td>{[l.title, l.description, l.reason].filter(Boolean).join(' — ') || '—'}</td><td className="mono">{l.reference || '—'}</td><td>{l.tractor_plate || '—'}</td><td>{l.owner_name || '—'}</td><td>{l.debit_rial ? money(l.debit_rial) : '—'}</td><td>{l.credit_rial ? money(l.credit_rial) : '—'}</td><td className={l.balance_after_rial < 0 ? 'amount-due' : undefined}>{signedMoney(l.balance_after_rial)}</td><td>{l.created_by_name || '—'}</td></tr>)}</tbody>
        </table></div> : <p className="muted">در این بازه تراکنشی ثبت نشده است.</p>}
        <h3 style={{ marginTop: 16 }}>{tr("جزئیات هزینه‌ها (")}{formatNumber((bankReport.expense_items || []).length)} مورد)</h3>
        {(bankReport.expense_items || []).length ? <div className="table-wrap"><table>
          <thead><tr><th>تاریخ پرداخت</th><th>حساب</th><th>{tr('شماره پرونده')}</th><th>{tr('پلاک تریلی')}</th><th>{tr('صاحب تریلی')}</th><th>{tr('عنوان هزینه')}</th><th>نوع</th><th>{tr('تاریخ هزینه')}</th><th>توضیح</th><th>مبلغ</th></tr></thead>
          <tbody>{bankReport.expense_items.map((x:any, i:number) => <tr key={`${x.case_number}-${x.category_name}-${i}`}><td>{x.line_date_jalali || '—'}</td><td>{x.bank_account}</td><td className="mono">{x.case_number || '—'}</td><td>{x.tractor_plate || '—'}</td><td>{x.owner_name || '—'}</td><td>{x.category_name || '—'}</td><td>{x.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td><td>{x.expense_date_jalali || '—'}</td><td>{x.description || '—'}</td><td>{money(x.amount_rial)}</td></tr>)}</tbody>
        </table></div> : <p className="muted">{tr("برای تراکنش‌های این بازه جزئیات هزینه‌ای ثبت نشده است.")}</p>}
      </> : <p className="muted">{tr("حساب بانکی تعریف نشده است.")}</p> : <p className="muted">در حال دریافت گزارش حساب‌های بانکی…</p>}
    </div>}
    {canViewBankReports && <BankReconciliationPanel />}
    {canViewHealth && <DataHealthPanel user={user} />}
    <div className="panel">
      <div className="panel-head"><div><h2>گزارش سن بدهی و مطالبات</h2><p>{tr("مانده بدهی پرونده‌های بدهکار تا تاریخ انتخابی، به تفکیک صاحب بار و چهار بازه سنی؛ فقط‌خواندنی، همراه خروجی Excel و PDF.")}</p></div><b>{agingReport ? money(agingReport.totals.debt_rial) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۱۰/۰۴" value={agingAsOf} onChange={setAgingAsOf} /></Field>
        <Field label={tr("صاحب بار")}><select value={agingOwner} onChange={e => setAgingOwner(e.target.value)}><option value="">همه صاحبان بار</option>{(agingReport?.available_owners || []).map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
        <Field label="بازه سن بدهی"><select value={agingBucket} onChange={e => setAgingBucket(e.target.value)}><option value="">همه بازه‌ها</option>{(agingReport?.buckets || []).map(b => <option key={b.key} value={b.key}>{b.label}</option>)}</select></Field>
        <Field label="وضعیت پیگیری"><select value={agingFollowup} onChange={e => setAgingFollowup(e.target.value)}><option value="">همه وضعیت‌ها</option>{(agingReport?.followup_statuses || []).map(s => <option key={s.key} value={s.key}>{s.label}</option>)}</select></Field>
        <Field label={tr("شماره پرونده یا پلاک")}><input value={agingQuery} onChange={e => setAgingQuery(e.target.value)} placeholder="جست‌وجو…" /></Field>
        <button className="primary" type="button" onClick={runAging} disabled={agingLoading}>{agingLoading ? 'در حال محاسبه…' : 'محاسبه سن بدهی'}</button>
        <button className="secondary" type="button" disabled={!agingReport || agingLoading || !!agingDownloading} onClick={() => downloadAging('xlsx')}>{agingDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel سن بدهی'}</button>
        <button className="secondary" type="button" disabled={!agingReport || agingLoading || !!agingDownloading} onClick={() => downloadAging('pdf')}>{agingDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF سن بدهی'}</button>
      </div>
      {agingReport ? <>
        <p className="muted" style={{ marginBottom: 8 }}>تا تاریخ {agingReport.as_of_jalali} · بدهی بیش از {formatNumber(agingReport.due_days)} روز سررسید گذشته است · {formatNumber(agingReport.totals.case_count)} {tr("پرونده · جمع مطالبات:")} {money(agingReport.totals.debt_rial)} · سررسید گذشته: {money(agingReport.totals.overdue_rial)}{agingReport.filters.followup_status ? ` · وضعیت پیگیری: ${agingReport.filters.followup_label || agingReport.filters.followup_status}` : ''}</p>
        {agingReport.owners.length ? <>
          <div className="table-wrap"><table className="report-table">
            <thead><tr><th>{tr("صاحب بار")}</th><th>{tr("تعداد پرونده")}</th><th>جمع بدهی</th>{agingReport.buckets.map(b => <th key={b.key}>{b.label}</th>)}<th>سررسید گذشته</th><th>قدیمی‌ترین (روز)</th><th>پیگیری</th>{canEditAging && <th></th>}</tr></thead>
            <tbody>
              {agingReport.owners.map(o => <tr key={o.owner_id || o.owner_name}><td>{o.owner_name}</td><td>{formatNumber(o.case_count)}</td><td><b>{money(o.debt_rial)}</b></td>{agingReport.buckets.map(b => <td key={b.key}>{money(o.buckets[b.key] || 0)}</td>)}<td className={o.overdue_rial > 0 ? 'amount-due' : undefined}>{money(o.overdue_rial)}</td><td>{formatNumber(o.oldest_days)}</td><FollowUpCell row={o} />{canEditAging && <td><button className="small-button" type="button" onClick={() => startFollowEdit('owner', o.owner_id || 'none', o)}>ثبت پیگیری</button></td>}</tr>)}
            </tbody>
            <tfoot><tr><th>جمع</th><th>{formatNumber(agingReport.owner_totals.case_count)}</th><th>{money(agingReport.owner_totals.debt_rial)}</th>{agingReport.buckets.map(b => <th key={b.key}>{money(agingReport.owner_totals.buckets[b.key] || 0)}</th>)}<th>{money(agingReport.owner_totals.overdue_rial)}</th><th></th><th></th>{canEditAging && <th></th>}</tr></tfoot>
          </table></div>
          {followEditor('owner')}
        </> : <p className="muted">{tr("صاحب باری با این فیلترها وجود ندارد.")}</p>}
        <h3 style={{ marginTop: 16 }}>{tr("پرونده‌های بدهکار (")}{formatNumber(agingReport.cases.length)} مورد)</h3>
        {agingReport.cases.length ? <>
          <div className="table-wrap"><table className="report-table">
            <thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>سن (روز)</th><th>بازه سنی</th><th>{tr("هزینه‌ها")}</th><th>{tr("واریزی‌ها")}</th><th>بدهی</th><th>پیگیری</th>{canEditAging && <th></th>}</tr></thead>
            <tbody>
              {agingReport.cases.map(c => <tr key={c.case_id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.owner_name}</td><td>{c.entry_date_jalali || '—'}</td><td>{c.age_days === null ? '—' : formatNumber(c.age_days)}</td><td>{agingReport.buckets.find(b => b.key === c.bucket)?.label || '—'}</td><td>{money(c.expenses_rial)}</td><td>{money(c.receipts_rial)}</td><td className={c.overdue ? 'amount-due' : undefined}><b>{money(c.debt_rial)}</b></td><FollowUpCell row={c} />{canEditAging && <td><button className="small-button" type="button" onClick={() => startFollowEdit('case', c.case_id, c)}>ثبت پیگیری</button></td>}</tr>)}
            </tbody>
          </table></div>
          {followEditor('case')}
        </> : <p className="muted">{tr("پرونده بدهکاری با این فیلترها وجود ندارد.")}</p>}
        {!agingReport.owners.length && !agingReport.cases.length && <p className="muted">{tr("در این تاریخ پرونده بدهکاری وجود ندارد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش سن بدهی…</p>}
    </div>
    <div className="panel">
      <div className="panel-head"><div><h2>{tr("گزارش تفکیکی پرونده‌ها")}</h2><p>{tr('تفکیک پرونده‌ها بر اساس نوع محموله، صاحب بار، راننده یا تریلی در بازه تاریخ ورود؛ تعداد پرونده، جمع هزینه‌ها، جمع واریزی‌ها، مانده و میانگین هزینه هر گروه با خروجی Excel (چهار برگه) و PDF.')}</p></div><b className={caseBreakdown && caseBreakdown.totals.balance_rial < 0 ? 'amount-due' : undefined}>{caseBreakdown ? signedMoney(caseBreakdown.totals.balance_rial) : '—'}</b></div>
      <div className="breakdown-actions">
        <div className="inline-actions breakdown-filters">
          <Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۰۱" value={breakdownFrom} onChange={setBreakdownFrom} /></Field>
          <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۱۰/۰۴" value={breakdownTo} onChange={setBreakdownTo} /></Field>
          <Field label="تفکیک بر اساس"><select value={breakdownDimension} onChange={e => setBreakdownDimension(e.target.value)}>{(caseBreakdown?.dimensions || fallbackBreakdownDimensions).map(d => <option key={d.key} value={d.key}>{tr(d.label)}</option>)}</select></Field>
          <Field label="جست‌وجوی گروه"><input value={breakdownQuery} onChange={e => setBreakdownQuery(e.target.value)} placeholder="بخشی از نام گروه…" onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void runCaseBreakdown(); } }} /></Field>
        </div>
        <div className="inline-actions">
          <button className="primary" type="button" onClick={runCaseBreakdown} disabled={breakdownLoading}>{breakdownLoading ? 'در حال محاسبه…' : 'محاسبه گزارش تفکیکی'}</button>
          <button className="secondary" type="button" disabled={!caseBreakdown || breakdownLoading || !!breakdownDownloading} onClick={() => downloadCaseBreakdown('xlsx')}>{breakdownDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel (چهار برگه)'}</button>
          <button className="secondary" type="button" disabled={!caseBreakdown || breakdownLoading || !!breakdownDownloading} onClick={() => downloadCaseBreakdown('pdf')}>{breakdownDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF تفکیکی'}</button>
        </div>
      </div>
      {caseBreakdown ? <>
        <p className="muted" style={{ marginBottom: 8 }}>تفکیک بر اساس: {tr(caseBreakdown.dimension_label)} · بازه: {caseBreakdown.range_label} · {formatNumber(caseBreakdown.totals.group_count)} گروه · {formatNumber(caseBreakdown.totals.case_count)} {tr("پرونده · جمع هزینه‌ها:")} {money(caseBreakdown.totals.expenses_rial)} {tr("· جمع واریزی‌ها:")} {money(caseBreakdown.totals.receipts_rial)} · مانده: {signedMoney(caseBreakdown.totals.balance_rial)} {tr("· میانگین هزینه هر پرونده:")} {money(caseBreakdown.totals.avg_expense_rial)}{caseBreakdown.filters.q ? ` · جست‌وجو: ${caseBreakdown.filters.q}` : ''}</p>
        {caseBreakdown.groups.length ? <div className="table-wrap"><table className="report-table">
          <thead><tr><th>{caseBreakdown.dimension_label}</th><th>{tr("تعداد پرونده")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("جمع واریزی‌ها")}</th><th>مانده</th><th>{tr("میانگین هزینه هر پرونده")}</th></tr></thead>
          <tbody>{caseBreakdown.groups.map(group => <tr key={group.label}><td>{caseBreakdown.dimension === 'tractor_plate' ? <PlateView value={group.label} /> : group.label}</td><td>{formatNumber(group.case_count)}</td><td>{money(group.expenses_rial)}</td><td>{money(group.receipts_rial)}</td><td className={group.balance_rial < 0 ? 'amount-due' : undefined}><b>{signedMoney(group.balance_rial)}</b></td><td>{money(group.avg_expense_rial)}</td></tr>)}</tbody>
          <tfoot><tr><th>جمع</th><th>{formatNumber(caseBreakdown.totals.case_count)}</th><th>{money(caseBreakdown.totals.expenses_rial)}</th><th>{money(caseBreakdown.totals.receipts_rial)}</th><th>{signedMoney(caseBreakdown.totals.balance_rial)}</th><th>{money(caseBreakdown.totals.avg_expense_rial)}</th></tr></tfoot>
        </table></div> : <p className="muted">{tr("پرونده‌ای برای این تفکیک پیدا نشد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش تفکیکی…</p>}
    </div>
    <div className="panel">
      <div className="panel-head"><div><h2>{tr("گزارش سود و زیان پرونده‌ها")}</h2><p>{tr("هزینه ثابت، هزینه متغیر، جمع هزینه‌ها، واریزی‌ها، مانده نهایی و درصد حاشیه سود هر پرونده با فیلتر صاحب بار و بازه تاریخ ورود؛ همراه خروجی Excel و PDF.")}</p></div><b className={caseProfit && caseProfit.totals.balance_rial < 0 ? 'amount-due' : undefined}>{caseProfit ? signedMoney(caseProfit.totals.balance_rial) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۰۱" value={profitFrom} onChange={setProfitFrom} /></Field>
        <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۱۰/۰۴" value={profitTo} onChange={setProfitTo} /></Field>
        <Field label={tr("صاحب بار")}><select value={profitOwner} onChange={e => setProfitOwner(e.target.value)}><option value="">همه صاحبان بار</option>{(caseProfit?.available_owners || []).map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
        <button className="primary" type="button" onClick={runCaseProfit} disabled={profitLoading}>{profitLoading ? 'در حال محاسبه…' : 'محاسبه سود و زیان'}</button>
        <button className="secondary" type="button" disabled={!caseProfit || profitLoading || !!profitDownloading} onClick={() => downloadCaseProfit('xlsx')}>{profitDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel سود و زیان'}</button>
        <button className="secondary" type="button" disabled={!caseProfit || profitLoading || !!profitDownloading} onClick={() => downloadCaseProfit('pdf')}>{profitDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF سود و زیان'}</button>
      </div>
      {caseProfit ? <>
        <p className="muted" style={{ marginBottom: 8 }}>بازه: {caseProfit.range_label} · {formatNumber(caseProfit.totals.case_count)} {tr("پرونده (سودده")} {formatNumber(caseProfit.totals.profit_case_count)}، زیان‌ده {formatNumber(caseProfit.totals.loss_case_count)}، تسویه {formatNumber(caseProfit.totals.settled_case_count)}{tr(") · جمع هزینه‌ها:")} {money(caseProfit.totals.expenses_rial)} {tr("· جمع واریزی‌ها:")} {money(caseProfit.totals.receipts_rial)} · مانده نهایی: {signedMoney(caseProfit.totals.balance_rial)} · حاشیه سود: {marginText(caseProfit.totals.margin_percent)}</p>
        {caseProfit.cases.length ? <div className="table-wrap"><table className="report-table">
          <thead><tr><th>{tr("شماره پرونده")}</th><th>پلاک</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>{tr("هزینه ثابت")}</th><th>{tr("هزینه متغیر")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("واریزی‌ها")}</th><th>مانده نهایی</th><th>حاشیه سود</th><th>وضعیت</th><th>پیگیری</th></tr></thead>
          <tbody>{caseProfit.cases.map(c => <tr key={c.case_id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.owner_name}</td><td>{c.entry_date_jalali || '—'}</td><td>{money(c.fixed_rial)}</td><td>{money(c.variable_rial)}</td><td>{money(c.expenses_rial)}</td><td>{money(c.receipts_rial)}</td><td className={c.balance_rial < 0 ? 'amount-due' : undefined}><b>{signedMoney(c.balance_rial)}</b></td><td>{marginText(c.margin_percent)}</td><td>{c.status_label}</td><FollowUpCell row={c} /></tr>)}</tbody>
          <tfoot><tr><th>جمع</th><th></th><th></th><th></th><th>{money(caseProfit.totals.fixed_rial)}</th><th>{money(caseProfit.totals.variable_rial)}</th><th>{money(caseProfit.totals.expenses_rial)}</th><th>{money(caseProfit.totals.receipts_rial)}</th><th>{signedMoney(caseProfit.totals.balance_rial)}</th><th>{marginText(caseProfit.totals.margin_percent)}</th><th></th><th></th></tr></tfoot>
        </table></div> : <p className="muted">{tr("در این بازه پرونده‌ای وجود ندارد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش سود و زیان…</p>}
    </div>
    <div className="panel">
      <div className="panel-head"><div><h2>{tr("گزارش پرونده‌ها و هزینه‌ها")}</h2><p>{tr("بازه زمانی را در بالای صفحه وارد کنید و «اجرای گزارش» را بزنید. پرونده‌ها را یک‌به‌یک یا با «انتخاب همه» انتخاب کنید.")}</p></div><b>{formatNumber(chosenIds.length)} از {formatNumber(caseRows.length)} انتخاب شده</b></div>
      {caseRows.length ? <>
        <div className="table-wrap"><table>
          <thead><tr>
            <th><label className="check" style={{ whiteSpace: 'nowrap' }}><input type="checkbox" aria-label="انتخاب همه" checked={allSelected} ref={el => { if (el) el.indeterminate = chosenIds.length > 0 && !allSelected; }} onChange={e => toggleAll(e.target.checked)} /> انتخاب همه</label></th>
            <th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>تاریخ ورود</th><th>{tr("راننده")}</th><th>{tr("صاحب بار")}</th><th>وضعیت</th><th>{tr("تعداد هزینه")}</th><th>{tr("جمع هزینه‌ها")}</th>
          </tr></thead>
          <tbody>{caseRows.map((c:any) => <tr key={c.id}>
            <td><input type="checkbox" aria-label={tr(`انتخاب پرونده ${c.case_number}`)} checked={!!selectedCases[c.id]} onChange={e => setSelectedCases(old => ({ ...old, [c.id]: e.target.checked }))} /></td>
            <td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.date_jalali || '—'}</td>
            <td>{c.driver_name || '—'}</td><td>{c.owner_name || '—'}</td><td><Status status={c.status} /></td>
            <td>{formatNumber(c.expense_count)}</td><td>{money(c.total_expenses_rial || 0)}</td>
          </tr>)}</tbody>
        </table></div>
        <div className="inline-actions" style={{ marginTop: 12, flexWrap: 'wrap' }}>
          <button className="secondary" type="button" disabled={!chosenIds.length || !!downloading} onClick={() => downloadSelected('xlsx')}>{downloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel پرونده‌های انتخاب‌شده'}</button>
          <button className="secondary" type="button" disabled={!chosenIds.length || !!downloading} onClick={() => downloadSelected('pdf')}>{downloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF پرونده‌های انتخاب‌شده'}</button>
        </div>
        <p className="muted" style={{ marginTop: 8 }}>{tr("خروجی شامل اطلاعات پرونده‌ها و تمام هزینه‌های هر پرونده است.")}</p>
      </> : <p className="muted">{tr("در این بازه زمانی پرونده‌ای وجود ندارد.")}</p>}
    </div>
    <div className="panel"><div className="panel-head"><div><h2>{tr("خلاصه هزینه‌ها")}</h2><p>{formatNumber(rows.length)} گروه</p></div><b>{money(rows.reduce((sum,x)=>sum+x.amount_rial,0))}</b></div>{rows.length?<div className="table-wrap"><table><thead><tr><th>گروه</th><th>مبلغ (ریال)</th></tr></thead><tbody>{rows.map(x=><tr key={x.group}><td>{x.group}</td><td>{money(x.amount_rial)}</td></tr>)}</tbody></table></div>:<EmptyState title="داده‌ای برای گزارش وجود ندارد" text={tr("پس از ثبت هزینه‌ها، گزارش در این بخش نمایش داده می‌شود.")}/>}</div>
    <div className="panel"><div className="panel-head"><div><h2>{tr("سود صاحب بار")}</h2><p>{tr("جمع واریزی‌ها منهای جمع هزینه‌ها برای هر صاحب بار")}</p></div><b className={totalProfit < 0 ? 'amount-due' : undefined}><span className="muted">جمع سود: </span>{signedMoney(totalProfit)}</b></div>{profitRows.length?<div className="table-wrap"><table className="profit-table"><thead><tr><th>{tr("صاحب بار")}</th><th>{tr("تعداد پرونده")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("جمع واریزی")}</th><th>سود</th></tr></thead><tbody>{profitRows.map(x=><tr key={x.owner}><td>{x.owner}</td><td>{formatNumber(x.case_count)}</td><td>{money(x.expenses_rial)}</td><td>{money(x.receipts_rial)}</td><td className={x.profit_rial < 0 ? 'amount-due' : undefined}>{signedMoney(x.profit_rial)}</td></tr>)}</tbody></table></div>:<EmptyState title="داده‌ای برای گزارش وجود ندارد" text={tr("پس از ثبت پرونده، هزینه و واریزی، سود هر صاحب بار اینجا نمایش داده می‌شود.")}/>}</div>
    <div className="panel"><div className="panel-head"><div><h2>{tr("هزینه‌های فاقد سند اجباری")}</h2><p>مواردی که پیش از آماده‌سازی حسابداری باید تکمیل شوند.</p></div><b>{formatNumber(incomplete.length)} مورد</b></div>{incomplete.length?<div className="table-wrap"><table><thead><tr><th>{tr("پرونده")}</th><th>{tr("هزینه")}</th><th>مبلغ</th></tr></thead><tbody>{incomplete.map(x=><tr key={x.expense_id}><td>{x.case_number}</td><td>{x.category}</td><td>{money(x.amount_rial)}</td></tr>)}</tbody></table></div>:<p className="muted">مورد ناقصی در محدوده قابل مشاهده وجود ندارد.</p>}</div>
  </section>;
}
