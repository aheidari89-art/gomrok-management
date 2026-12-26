import { useEffect, useMemo, useRef, useState } from 'react';
import { api, hasToken } from './services/api';
import { formatMoney, formatNumber, parseAmount } from './services/number';
import { Field } from './components/Fields';
import { JalaliDateInput } from './components/JalaliDateInput';
import type { GlobalSearchResponse, SavedSearchFilter, SearchFilters } from './types';
import { tr } from './services/labels';

type FilterState = {
  q: string; scope: string; case_number: string; plate: string; owner: string; account: string;
  date_from: string; date_to: string; amount_min: string; amount_max: string;
};

const EMPTY_FILTERS: FilterState = {
  q: '', scope: 'all', case_number: '', plate: '', owner: '', account: '',
  date_from: '', date_to: '', amount_min: '', amount_max: '',
};

const DEFAULT_SCOPES = [
  { key: 'all', label: 'همه بخش‌ها' },
  { key: 'cases', label: 'پرونده‌ها' },
  { key: 'expenses', label: 'هزینه‌ها' },
  { key: 'receipts', label: 'واریزی‌ها' },
  { key: 'bank-lines', label: 'صورتحساب بانکی' },
  { key: 'bank-accounts', label: 'حساب‌های بانکی' },
];

function parseFilterAmount(text: string, label: string): number | null {
  const trimmed = text.trim();
  if (!trimmed) return null;
  const value = parseAmount(trimmed);
  if (!Number.isSafeInteger(value) || value < 0) throw new Error(`${label} باید عدد صحیح و غیرمنفی باشد.`);
  return value;
}

function toPayload(state: FilterState): SearchFilters {
  return {
    q: state.q.trim(), scope: state.scope, case_number: state.case_number.trim(),
    plate: state.plate.trim(), owner: state.owner.trim(), account: state.account.trim(),
    date_from: state.date_from.trim() || null, date_to: state.date_to.trim() || null,
    amount_min: parseFilterAmount(state.amount_min, 'کمینه مبلغ'),
    amount_max: parseFilterAmount(state.amount_max, 'بیشینه مبلغ'),
  };
}

function toParams(state: FilterState): URLSearchParams {
  const payload = toPayload(state);
  const params = new URLSearchParams();
  if (payload.q) params.set('q', payload.q);
  if (payload.scope) params.set('scope', payload.scope);
  for (const key of ['case_number', 'plate', 'owner', 'account'] as const) {
    if (payload[key]) params.set(key, payload[key]);
  }
  if (payload.date_from) params.set('date_from', payload.date_from);
  if (payload.date_to) params.set('date_to', payload.date_to);
  if (payload.amount_min !== null) params.set('amount_min', String(payload.amount_min));
  if (payload.amount_max !== null) params.set('amount_max', String(payload.amount_max));
  return params;
}

function filtersFromSaved(saved: SearchFilters): FilterState {
  return {
    q: saved.q || '', scope: saved.scope || 'all', case_number: saved.case_number || '',
    plate: saved.plate || '', owner: saved.owner || '', account: saved.account || '',
    date_from: saved.date_from || '', date_to: saved.date_to || '',
    amount_min: saved.amount_min === null || saved.amount_min === undefined ? '' : String(saved.amount_min),
    amount_max: saved.amount_max === null || saved.amount_max === undefined ? '' : String(saved.amount_max),
  };
}

function hasAdvancedFilters(state: FilterState): boolean {
  return Boolean(state.case_number || state.plate || state.owner || state.account ||
    state.date_from || state.date_to || state.amount_min || state.amount_max);
}

export default function GlobalSearchPage({ onOpenCase, onOpenBanks }: {
  onOpenCase: (caseId: string) => void; onOpenBanks: () => void;
}) {
  const [filters, setFilters] = useState<FilterState>(EMPTY_FILTERS);
  const [result, setResult] = useState<GlobalSearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [saved, setSaved] = useState<SavedSearchFilter[]>([]);
  const [selectedSaved, setSelectedSaved] = useState('');
  const [saveName, setSaveName] = useState('');
  const [saving, setSaving] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  const scopes = result?.scopes?.length ? result.scopes : DEFAULT_SCOPES;
  const summary = useMemo(() => {
    if (!result) return '';
    return Object.entries(result.counts).filter(([, count]) => count > 0)
      .map(([kind, count]) => `${result.kind_labels?.[kind] || kind}: ${formatNumber(count)}`).join(' · ');
  }, [result]);

  useEffect(() => { inputRef.current?.focus(); }, []);
  useEffect(() => {
    if (!hasToken()) return;
    let cancelled = false;
    (async () => {
      try {
        const rows = await api<SavedSearchFilter[]>('/search/saved-filters');
        if (!cancelled) setSaved(rows);
      } catch (e: any) {
        if (!cancelled) setMessage(`خواندن فیلترهای ذخیره‌شده انجام نشد: ${e?.message || 'خطای نامشخص'}`);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  function update(key: keyof FilterState, value: string) {
    setFilters(prev => ({ ...prev, [key]: value }));
  }

  async function runSearch(override?: FilterState) {
    if (!hasToken()) { setMessage('برای جست‌وجو باید به سرور متصل و وارد حساب کاربری شوید.'); return; }
    setMessage('');
    let params: URLSearchParams;
    try { params = toParams(override ?? filters); }
    catch (e: any) { setMessage(e.message || 'فیلترهای جست‌وجو معتبر نیستند.'); return; }
    setLoading(true);
    try {
      const data = await api<GlobalSearchResponse>(`/search?${params}`);
      setResult(data);
    } catch (e: any) {
      setResult(null);
      setMessage(e?.message || 'جست‌وجو انجام نشد.');
    } finally { setLoading(false); }
  }

  function resetFilters() {
    setFilters(EMPTY_FILTERS);
    setResult(null);
    setMessage('');
    setSelectedSaved('');
    setShowAdvanced(false);
    inputRef.current?.focus();
  }

  function applySaved() {
    const item = saved.find(entry => entry.id === selectedSaved);
    if (!item) { setMessage('یک فیلتر ذخیره‌شده انتخاب کنید.'); return; }
    const next = filtersFromSaved(item.filters);
    setFilters(next);
    setShowAdvanced(hasAdvancedFilters(next));
    void runSearch(next);
  }

  async function saveFilter() {
    const name = saveName.trim();
    if (!name) { setMessage('نام فیلتر را وارد کنید.'); return; }
    if (!hasToken()) { setMessage('برای ذخیره فیلتر باید به سرور متصل و وارد حساب کاربری شوید.'); return; }
    let payload: SearchFilters;
    try { payload = toPayload(filters); }
    catch (e: any) { setMessage(e.message || 'فیلترهای جست‌وجو معتبر نیستند.'); return; }
    setSaving(true);
    setMessage('');
    try {
      const item = await api<SavedSearchFilter>('/search/saved-filters', {
        method: 'POST', body: JSON.stringify({ name, filters: payload }),
      });
      setSaved(prev => [...prev.filter(entry => entry.id !== item.id && entry.name !== item.name), item]
        .sort((a, b) => a.name.localeCompare(b.name, 'fa')));
      setSelectedSaved(item.id);
      setSaveName('');
      setMessage(`فیلتر «${item.name}» ذخیره شد.`);
    } catch (e: any) {
      setMessage(e?.message || 'ذخیره فیلتر انجام نشد.');
    } finally { setSaving(false); }
  }

  async function deleteSaved() {
    const item = saved.find(entry => entry.id === selectedSaved);
    if (!item) { setMessage('یک فیلتر ذخیره‌شده انتخاب کنید.'); return; }
    if (!confirm(tr(`فیلتر «${item.name}» حذف شود؟`))) return;
    setSaving(true);
    setMessage('');
    try {
      await api(`/search/saved-filters/${item.id}`, { method: 'DELETE' });
      setSaved(prev => prev.filter(entry => entry.id !== item.id));
      setSelectedSaved('');
      setMessage(`فیلتر «${item.name}» حذف شد.`);
    } catch (e: any) {
      setMessage(e?.message || 'حذف فیلتر انجام نشد.');
    } finally { setSaving(false); }
  }

  return <section className="content">
    <div className="page-title">
      <div>
        <h1>جست‌وجوی سراسری</h1>
        <p>{tr("جست‌وجو در پرونده‌ها، هزینه‌ها، واریزی‌ها، صورتحساب بانکی و حساب‌ها؛ همراه فیلترهای پیشرفته و فیلترهای ذخیره‌شده. برای باز کردن سریع Ctrl+K را بزنید.")}</p>
      </div>
    </div>
    <div className="panel search-panel">
      <div className="search-main">
        <input ref={inputRef} className="search" value={filters.q}
          onChange={e => update('q', e.target.value)}
          onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void runSearch(); } }}
          placeholder={tr("جست‌وجو بر اساس پلاک، شماره پرونده، صاحب بار، شرح، مبلغ…")} />
        <button className="primary" type="button" disabled={loading} onClick={() => void runSearch()}>{loading ? 'در حال جست‌وجو…' : 'جست‌وجو'}</button>
        <button className="secondary" type="button" disabled={loading} onClick={resetFilters}>پاک‌کردن</button>
        <button className="secondary" type="button" aria-expanded={showAdvanced} onClick={() => setShowAdvanced(value => !value)}>{showAdvanced ? 'بستن فیلترها' : 'فیلترهای پیشرفته'}</button>
      </div>
      <div className="inline-actions search-scope-row">
        <Field label="بخش">
          <select value={filters.scope} onChange={e => update('scope', e.target.value)}>
            {scopes.map(scope => <option key={scope.key} value={scope.key}>{scope.label}</option>)}
          </select>
        </Field>
        <span className="muted">عبارت جست‌وجو با حروف عربی/فارسی، نیم‌فاصله و اعداد فارسی هم تطبیق داده می‌شود.</span>
      </div>

      {showAdvanced && <div className="search-filters">
        <Field label={tr("شماره پرونده")}><input value={filters.case_number} onChange={e => update('case_number', e.target.value)} placeholder="مثلاً TR-1405-0001" /></Field>
        <Field label="پلاک"><input value={filters.plate} onChange={e => update('plate', e.target.value)} placeholder="بخشی از پلاک…" /></Field>
        <Field label={tr("صاحب بار")}><input list="global-search-owners" value={filters.owner} onChange={e => update('owner', e.target.value)} placeholder={tr("نام صاحب بار…")} /></Field>
        <Field label={tr("حساب بانکی")}><input list="global-search-accounts" value={filters.account} onChange={e => update('account', e.target.value)} placeholder="عنوان حساب یا بانک…" /></Field>
        <Field label="از تاریخ شمسی"><JalaliDateInput value={filters.date_from} onChange={value => update('date_from', value)} /></Field>
        <Field label="تا تاریخ شمسی"><JalaliDateInput value={filters.date_to} onChange={value => update('date_to', value)} /></Field>
        <Field label="کمینه مبلغ (ریال)"><input dir="ltr" inputMode="numeric" value={filters.amount_min} onChange={e => update('amount_min', e.target.value)} placeholder="۰" /></Field>
        <Field label="بیشینه مبلغ (ریال)"><input dir="ltr" inputMode="numeric" value={filters.amount_max} onChange={e => update('amount_max', e.target.value)} placeholder="بدون سقف" /></Field>
        <div className="search-filter-actions">
          <button className="primary" type="button" disabled={loading} onClick={() => void runSearch()}>اعمال فیلترها</button>
          <button className="secondary" type="button" onClick={() => setFilters(prev => ({ ...EMPTY_FILTERS, q: prev.q, scope: prev.scope }))}>پاک‌کردن فیلترها</button>
        </div>
      </div>}

      <div className="saved-filters-row">
        <Field label="فیلتر ذخیره‌شده">
          <select value={selectedSaved} onChange={e => setSelectedSaved(e.target.value)}>
            <option value="">{saved.length ? 'انتخاب فیلتر…' : 'فیلتری ذخیره نشده است'}</option>
            {saved.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </Field>
        <button className="secondary" type="button" disabled={!selectedSaved || loading} onClick={applySaved}>اعمال فیلتر</button>
        <button className="secondary" type="button" disabled={!selectedSaved || saving} onClick={() => void deleteSaved()}>حذف فیلتر</button>
        <Field label="نام فیلتر جدید">
          <input value={saveName} onChange={e => setSaveName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); void saveFilter(); } }} placeholder={tr("مثلاً هزینه‌های آبان")} />
        </Field>
        <button className="primary" type="button" disabled={saving || !saveName.trim()} onClick={() => void saveFilter()}>{saving ? 'در حال ذخیره…' : 'ذخیره فیلتر'}</button>
      </div>
      {message && <p className="muted" role="status">{message}</p>}
      <datalist id="global-search-owners">{(result?.available_owners || []).map(name => <option key={name} value={name} />)}</datalist>
      <datalist id="global-search-accounts">{(result?.available_accounts || []).map(name => <option key={name} value={name} />)}</datalist>
    </div>

    {result && <div className="panel">
      <div className="panel-head">
        <div>
          <h2>نتیجه‌های جست‌وجو</h2>
          <p>{summary || 'موردی با این فیلترها پیدا نشد.'}{result.truncated ? ` · حداکثر ${formatNumber(result.limit)} مورد اول نمایش داده می‌شود؛ فیلترها را محدودتر کنید.` : ''}</p>
        </div>
        <b>{formatNumber(result.total_count)} مورد</b>
      </div>
      {result.results.length ? <div className="table-wrap">
        <table className="report-table search-results-table">
          <thead><tr><th>بخش</th><th>عنوان و مرجع</th><th>جزئیات</th><th>تاریخ</th><th>مبلغ</th><th>وضعیت</th><th></th></tr></thead>
          <tbody>
            {result.results.map(item => <tr key={`${item.kind}-${item.id}`}>
              <td><span className="follow-tag">{item.kind_label}</span></td>
              <td><b>{item.title}</b><small className="block-muted">{item.reference || '—'}</small></td>
              <td>{item.subtitle}{item.snippet && <small className="block-muted">{item.snippet}</small>}</td>
              <td>{item.date_jalali ? `${item.date_jalali}${item.time ? ` ${item.time}` : ''}` : '—'}</td>
              <td>{item.amount_rial !== null && item.amount_rial !== undefined ? formatMoney(item.amount_rial) : '—'}</td>
              <td>{item.status_label ? <span className="follow-tag">{item.status_label}</span> : '—'}</td>
              <td>
                {item.case_id && <button className="small-button" type="button" onClick={() => onOpenCase(item.case_id!)}>{tr("نمایش پرونده")}</button>}
                {(item.kind === 'BANK_ACCOUNT' || (item.kind === 'BANK_LINE' && !item.case_id)) &&
                  <button className="small-button" type="button" onClick={onOpenBanks}>حساب‌ها</button>}
              </td>
            </tr>)}
          </tbody>
        </table>
      </div> : <p className="muted">نتیجه‌ای با این عبارت یا فیلترها پیدا نشد. عبارت را کوتاه‌تر کنید یا فیلترها را بردارید.</p>}
    </div>}
  </section>;
}
