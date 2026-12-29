import { useEffect, useState } from 'react';
import { api, hasToken } from './services/api';
import { jalaliDateToIsoRange } from './services/date';
import { formatNumber } from './services/number';
import { money, percentNumber, saveReportBlob, signedMoney } from './services/display';
import { tr, trHtml } from './services/labels';
import { blank, esc, plateHtml, printHtmlDocument, standardPrintDocument, textWithPlates } from './services/print';
import { Field } from './components/Fields';
import { JalaliDateInput } from './components/JalaliDateInput';
import { PlateView } from './Plate';
import { VirtualTable } from './components/VirtualTable';
import type { CaseBreakdownReport, CaseProfitReport, DataHealthReport, FollowUpFields, ReceivablesAging, BankReconciliationExpense, BankReconciliationLine, BankReconciliationReport, User } from './types';

const statusNames: Record<string, string> = { OPEN: 'باز', IN_PROGRESS: 'در حال ترخیص', READY_FOR_ACCOUNTING: 'آماده حسابداری', EXPORTED: 'ارسال‌شده', CLOSED: 'بسته‌شده' };
const fallbackBreakdownDimensions = [{ key: 'cargo_type', label: 'نوع محموله' }, { key: 'cargo_owner', label: 'صاحب بار' }, { key: 'driver_name', label: 'راننده' }, { key: 'tractor_plate', label: 'تریلی (پلاک)' }];
function PageTitle({ title, subtitle }: { title: string; subtitle?: string }) {
  return <div className="page-title"><div><h1>{tr(title)}</h1>{subtitle && <p>{tr(subtitle)}</p>}</div></div>;
}
function Status({ status }: { status: string }) { return <span className={`status status-${status}`}>{statusNames[status] || status}</span>; }
function EmptyState({ title, text }: { title: string; text: string }) { return <div className="empty"><div>▧</div><b>{tr(title)}</b><p>{tr(text)}</p></div>; }

/** Opens the system print dialog with the bank account summary and statement lines. */
function printBankReport(report: any, account: string, fromDate: string, toDate: string) {
  const amount = (v: number) => v < 0 ? `<bdi dir="ltr">${esc(formatNumber(v))}</bdi> ریال` : esc(money(v));
  const range = fromDate || toDate ? `${fromDate ? `از ${fromDate}` : ''}${fromDate && toDate ? ' ' : ''}${toDate ? `تا ${toDate}` : ''}` : 'همه تاریخ‌ها';
  const accountRows = report.accounts.map((a: any) => `<tr><td>${blank(a.account_title)}${a.is_active ? '' : ' · غیرفعال'}</td><td>${blank(a.bank_name)}</td><td class="mono">${blank(a.account_number)}</td><td class="money">${esc(money(a.opening_balance_rial))}</td><td class="money">${esc(money(a.period_credit_rial))}</td><td class="money">${esc(money(a.period_debit_rial))}</td><td class="money">${esc(money(a.closing_balance_rial))}</td><td class="money${a.balance_rial < 0 ? ' due' : ''}">${amount(a.balance_rial)}</td></tr>`).join('');
  const lineRows = report.lines.map((l: any) => `<tr><td class="nowrap">${blank(l.date_jalali)}</td><td class="nowrap">${blank(l.time)}</td><td class="nowrap">${blank(l.bank_account)}</td><td>${textWithPlates([l.title, l.description, l.reason].filter(Boolean).join(' — ') || '—')}</td><td class="mono">${blank(l.reference)}</td><td>${plateHtml(l.tractor_plate)}</td><td>${blank(l.owner_name)}</td><td class="money">${l.debit_rial ? esc(money(l.debit_rial)) : '—'}</td><td class="money">${l.credit_rial ? esc(money(l.credit_rial)) : '—'}</td><td class="money${l.balance_after_rial < 0 ? ' due' : ''}">${amount(l.balance_after_rial)}</td><td class="nowrap">${blank(l.created_by_name)}</td></tr>`).join('');
  const expenseItems = report.expense_items || [];
  const expenseRows = expenseItems.map((x: any, i: number) => `<tr><td class="nowrap">${esc(formatNumber(i + 1))}</td><td class="nowrap">${blank(x.line_date_jalali)}</td><td>${blank(x.bank_account)}</td><td class="mono">${blank(x.case_number)}</td><td>${plateHtml(x.tractor_plate)}</td><td>${blank(x.owner_name)}</td><td>${blank(x.category_name)}</td><td class="nowrap">${x.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td><td class="nowrap">${blank(x.expense_date_jalali)}</td><td>${textWithPlates(x.description || '—')}</td><td class="money">${esc(money(x.amount_rial))}</td></tr>`).join('');
  const html = standardPrintDocument('گزارش حساب‌های بانکی', `
  <h2>خلاصه حساب‌ها (${formatNumber(report.accounts.length)} حساب)</h2>
  <table><thead><tr><th>حساب</th><th>بانک</th><th>شماره حساب</th><th>موجودی اولیه</th><th>واریز بازه</th><th>برداشت بازه</th><th>مانده پایان بازه</th><th>مانده فعلی</th></tr></thead><tbody>${accountRows}</tbody></table>
  <div class="totals"><span>جمع مانده فعلی: <b>${amount(report.totals.balance_rial)}</b></span><span>جمع واریز بازه: <b>${esc(money(report.totals.period_credit_rial))}</b></span><span>جمع برداشت بازه: <b>${esc(money(report.totals.period_debit_rial))}</b></span><span>جمع مانده پایان بازه: <b>${esc(money(report.totals.closing_balance_rial))}</b></span></div>
  <h2>گردش حساب‌ها (${formatNumber(report.lines.length)} تراکنش)</h2>
  ${report.lines.length ? `<table><thead><tr><th>تاریخ</th><th>ساعت</th><th>حساب</th><th>شرح</th><th>مرجع</th><th>پلاک تریلی</th><th>صاحب تریلی</th><th>برداشت</th><th>واریز</th><th>مانده پس از تراکنش</th><th>ثبت‌کننده</th></tr></thead><tbody>${lineRows}</tbody></table>` : '<p>در این بازه تراکنشی ثبت نشده است.</p>'}
  <h2>جزئیات هزینه‌ها (${formatNumber(expenseItems.length)} مورد)</h2>
  ${expenseItems.length ? `<table><thead><tr><th>ردیف</th><th>تاریخ پرداخت</th><th>حساب</th><th>شماره پرونده</th><th>پلاک تریلی</th><th>صاحب تریلی</th><th>عنوان هزینه</th><th>نوع</th><th>تاریخ هزینه</th><th>توضیح</th><th>مبلغ</th></tr></thead><tbody>${expenseRows}</tbody></table>` : '<p>برای تراکنش‌های این بازه جزئیات هزینه‌ای ثبت نشده است.</p>'}
  `, {
    landscape: true,
    details: `حساب: ${esc(account || 'همه حساب‌ها')} · بازه: ${esc(range)}`,
  });
  printHtmlDocument(trHtml(html), 'چاپ گزارش بانکی ممکن نشد.');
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
    if (!hasToken()) { alert('برای دریافت گزارش مغایرت‌گیری از سرور وارد حساب کاربری شوید.'); return; }
    setLoading(true);
    try {
      setReport(await api<BankReconciliationReport>(`/reports/bank-reconciliation?${query}`));
      setChoices({});
    } catch (error: any) { alert(tr(error.message)); } finally { setLoading(false); }
  }
  useEffect(() => { if (hasToken()) void fetchReport(); }, []);
  async function runAutoMatch() {
    if (!hasToken()) { alert('برای تطبیق خودکار از سرور وارد حساب کاربری شوید.'); return; }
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
    if (!confirm('تطبیق این ردیف بانکی حذف شود؟')) return;
    setBusy(`unmatch-${line.id}`); setMessage('');
    try {
      await api(`/reports/bank-reconciliation/match/${line.id}`, { method: 'DELETE' });
      setMessage('تطبیق حذف شد.');
      await fetchReport();
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  async function download(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert('برای دریافت خروجی از سرور وارد حساب کاربری شوید.'); return; }
    setBusy(format);
    try {
      saveReportBlob(await api<Blob>(`/reports/bank-reconciliation/export.${format}?${params()}`),
        `Gomrok-bank-reconciliation.${format}`);
    } catch (error: any) { alert(tr(error.message)); } finally { setBusy(''); }
  }
  return <div className="panel">
    <div className="panel-head"><div><h2>مغایرت‌گیری بانکی</h2><p>{tr("تطبیق خودکار و دستی خطوط برداشت بانک با هزینه‌ها یا همه هزینه‌های یک پرونده؛ خطوط تطبیق‌نشده با برچسب «بدون صورت‌حساب» و هزینه‌های بدون خط بانکی نمایش داده می‌شوند؛ همراه خروجی Excel و PDF.")}</p></div><b>{report ? `${formatNumber(report.summary.unmatched_lines_count)} بدون صورت‌حساب` : '—'}</b></div>
    <div className="inline-actions report-actions">
      <Field label="حساب بانکی"><select value={account} disabled={loading || !!busy} onChange={e => setAccount(e.target.value)}><option value="">همه حساب‌ها</option>{(report?.available_accounts || []).map(item => <option key={item.id} value={item.account_title}>{item.account_title} — {item.bank_name}</option>)}</select></Field>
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
      {report.without_statement.length ? <VirtualTable rows={report.without_statement} rowKey={(exp: BankReconciliationExpense) => exp.id} className="report-table" colSpan={9} ariaLabel={tr('هزینه‌های بدون خط بانکی')}
        columns={<><th>{tr("تاریخ هزینه")}</th><th>{tr("شماره پرونده")}</th><th>پلاک</th><th>{tr("صاحب بار")}</th><th>{tr("عنوان هزینه")}</th><th>نوع</th><th>حساب</th><th>توضیح</th><th>مبلغ</th></>}
        renderRow={(exp: BankReconciliationExpense) => <tr key={exp.id}>
          <td>{exp.date_jalali || '—'}</td>
          <td className="mono">{exp.case_number || '—'}</td>
          <td>{exp.tractor_plate || '—'}</td>
          <td>{exp.owner_name || '—'}</td>
          <td>{exp.category_name}</td>
          <td>{exp.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td>
          <td>{exp.bank_account || '—'}</td>
          <td>{exp.description || '—'}</td>
          <td><b>{money(exp.amount_rial)}</b></td>
        </tr>} /> : <p className="muted">{tr("همه هزینه‌های این بازه خط بانکی دارند.")}</p>}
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
    if (!hasToken()) { if (showAlert) alert('برای بررسی سلامت داده از سرور وارد حساب کاربری شوید.'); return; }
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
    if (!hasToken()) { alert('برای دریافت خروجی از سرور وارد حساب کاربری شوید.'); return; }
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
      {report.issues.length ? <VirtualTable rows={report.issues} rowKey={(issue, index) => `${issue.kind}-${issue.entity_id}-${index}`} className="report-table" colSpan={5} ariaLabel="فهرست مشکلات سلامت داده"
        columns={<><th>نوع مشکل</th><th>بخش</th><th>مرجع</th><th>توضیح</th><th>اصلاح خودکار</th></>}
        renderRow={(issue, index) => <tr key={`${issue.kind}-${issue.entity_id}-${index}`}>
          <td><span className="amount-due">{issue.kind_label}</span></td>
          <td>{issue.entity_label}</td>
          <td className="mono">{issue.reference || '—'}</td>
          <td>{issue.message}</td>
          <td>{issue.fixable ? 'بله' : 'خیر'}</td>
        </tr>} /> : <p className="muted">مشکلی پیدا نشد؛ داده‌ها سالم است.</p>}
    </> : <p className="muted">در حال دریافت نتیجه بررسی سلامت داده…</p>}
  </div>;
}

function ReportsPage({ user, canSection }: { user: User; canSection?: (moduleKey: string, sectionKey: string) => boolean }) {
  const show = (key: string) => canSection?.('reports', key) ?? true;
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
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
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
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    setBankDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/bank-accounts/export.${format}?${bankReportParams()}`), `Gomrok-bank-accounts-report.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setBankDownloading(''); }
  }
  async function runAging() {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    setAgingLoading(true);
    try { setAgingReport(await api<ReceivablesAging>(`/reports/receivables-aging?${agingParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setAgingLoading(false); }
  }
  async function downloadAging(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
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
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    setProfitLoading(true);
    try { setCaseProfit(await api<CaseProfitReport>(`/reports/case-profit?${profitParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setProfitLoading(false); }
  }
  async function downloadCaseProfit(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    setProfitDownloading(format);
    try { saveReportBlob(await api<Blob>(`/reports/case-profit/export.${format}?${profitParams()}`), `Gomrok-case-profit.${format}`); }
    catch(e:any) { alert(tr(e.message)); } finally { setProfitDownloading(''); }
  }
  async function runCaseBreakdown() {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    setBreakdownLoading(true);
    try { setCaseBreakdown(await api<CaseBreakdownReport>(`/reports/case-breakdown?${breakdownParams()}`)); }
    catch(e:any) { alert(tr(e.message)); } finally { setBreakdownLoading(false); }
  }
  async function downloadCaseBreakdown(format: 'xlsx' | 'pdf') {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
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
  async function downloadExpensesPdf() {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    const params = new URLSearchParams({ group_by: groupBy });
    for (const [key, value] of rangeParams()) params.set(key, value);
    try { saveReportBlob(await api<Blob>(`/reports/expense-summary/export.pdf?${params}`), 'Gomrok-expense-summary.pdf'); }
    catch(e:any) { alert(tr(e.message)); }
  }
  async function downloadOwnerProfitPdf() {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    try { saveReportBlob(await api<Blob>(`/reports/owner-profit/export.pdf?${rangeParams()}`), 'Gomrok-owner-profit.pdf'); }
    catch(e:any) { alert(tr(e.message)); }
  }
  async function downloadIncompletePdf() {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
    try { saveReportBlob(await api<Blob>('/reports/incomplete-documents/export.pdf'), 'Gomrok-incomplete-documents.pdf'); }
    catch(e:any) { alert(tr(e.message)); }
  }
  const chosenIds = caseRows.filter(c => selectedCases[c.id]).map(c => c.id);
  const allSelected = caseRows.length > 0 && chosenIds.length === caseRows.length;
  function toggleAll(checked: boolean) {
    setSelectedCases(checked ? Object.fromEntries(caseRows.map(c => [c.id, true])) : {});
  }
  async function downloadSelected(format: 'xlsx'|'pdf') {
    if (!hasToken()) { alert('برای دریافت گزارش از سرور وارد حساب کاربری شوید.'); return; }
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
  return <section className="content"><PageTitle title="گزارش‌ها" subtitle="گزارش هزینه بر اساس دسته، نوع، صاحب بار یا کاربر؛ گزارش پرونده‌ها با بازه زمانی و خروجی Excel و PDF؛ سود صاحب بار؛ گزارش حساب‌های بانکی برای حسابدار." />
    <div className="panel report-filter"><Field label="گروه‌بندی"><select value={groupBy} onChange={e=>setGroupBy(e.target.value)}><option value="category">{tr("نوع هزینه")}</option><option value="type">ثابت / متغیر</option><option value="owner">{tr("صاحب بار")}</option><option value="user">کاربر ثبت‌کننده</option></select></Field><Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۰۱" value={fromDate} onChange={setFromDate} /></Field><Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۳۰" value={toDate} onChange={setToDate} /></Field><button className="primary" onClick={runReport} disabled={loading}>{loading?'در حال دریافت…':'اجرای گزارش'}</button>    {show('expenses') && <div className="export-actions"><button className="secondary" onClick={downloadExpenses}>{tr("خروجی هزینه‌ها Excel")}</button><button className="secondary" type="button" onClick={downloadExpensesPdf}>خروجی PDF هزینه‌ها</button></div>}</div>
    {canViewBankReports && show('bank') && <div className="panel">
      <div className="panel-head"><div><h2>گزارش حساب‌های بانکی</h2><p>{tr('مانده واقعی، واریز و برداشت هر حساب در بازه زمانی و گردش تراکنش‌ها با پلاک و صاحب تریلی و جزئیات هزینه‌ها؛ همراه خروجی Excel و PDF و چاپ گزارش.')}</p></div><b>{bankReport ? money(bankReport.totals?.balance_rial || 0) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label="حساب بانکی گزارش"><select value={bankAccount} disabled={bankLoading} onChange={e => void changeBankAccount(e.target.value)}><option value="">همه حساب‌ها</option>{(bankReport?.available_accounts || []).map((b:any) => <option key={b.id} value={b.account_title}>{b.account_title} — {b.bank_name}</option>)}</select></Field>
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
        {bankReport.lines.length ? <VirtualTable rows={bankReport.lines} rowKey={(l:any) => l.id} className="report-table" colSpan={11} ariaLabel="گردش حساب‌ها"
          columns={<><th>تاریخ</th><th>ساعت</th><th>حساب</th><th>شرح</th><th>مرجع</th><th>{tr('پلاک تریلی')}</th><th>{tr('صاحب تریلی')}</th><th>برداشت</th><th>واریز</th><th>مانده پس از تراکنش</th><th>ثبت‌کننده</th></>}
          renderRow={(l:any) => <tr key={l.id}><td>{l.date_jalali}</td><td>{l.time}</td><td>{l.bank_account}</td><td>{[l.title, l.description, l.reason].filter(Boolean).join(' — ') || '—'}</td><td className="mono">{l.reference || '—'}</td><td>{l.tractor_plate || '—'}</td><td>{l.owner_name || '—'}</td><td>{l.debit_rial ? money(l.debit_rial) : '—'}</td><td>{l.credit_rial ? money(l.credit_rial) : '—'}</td><td className={l.balance_after_rial < 0 ? 'amount-due' : undefined}>{signedMoney(l.balance_after_rial)}</td><td>{l.created_by_name || '—'}</td></tr>} /> : <p className="muted">در این بازه تراکنشی ثبت نشده است.</p>}
        <h3 style={{ marginTop: 16 }}>{tr("جزئیات هزینه‌ها (")}{formatNumber((bankReport.expense_items || []).length)} مورد)</h3>
        {(bankReport.expense_items || []).length ? <VirtualTable rows={bankReport.expense_items || []} rowKey={(x:any, i:number) => `${x.case_number}-${x.category_name}-${i}`} className="report-table" colSpan={10} ariaLabel={tr('جزئیات هزینه‌ها')}
          columns={<><th>تاریخ پرداخت</th><th>حساب</th><th>{tr('شماره پرونده')}</th><th>{tr('پلاک تریلی')}</th><th>{tr('صاحب تریلی')}</th><th>{tr('عنوان هزینه')}</th><th>نوع</th><th>{tr('تاریخ هزینه')}</th><th>توضیح</th><th>مبلغ</th></>}
          renderRow={(x:any, i:number) => <tr key={`${x.case_number}-${x.category_name}-${i}`}><td>{x.line_date_jalali || '—'}</td><td>{x.bank_account}</td><td className="mono">{x.case_number || '—'}</td><td>{x.tractor_plate || '—'}</td><td>{x.owner_name || '—'}</td><td>{x.category_name || '—'}</td><td>{x.expense_type === 'FIXED' ? 'ثابت' : 'متغیر'}</td><td>{x.expense_date_jalali || '—'}</td><td>{x.description || '—'}</td><td>{money(x.amount_rial)}</td></tr>} /> : <p className="muted">{tr("برای تراکنش‌های این بازه جزئیات هزینه‌ای ثبت نشده است.")}</p>}
      </> : <p className="muted">{tr("حساب بانکی تعریف نشده است.")}</p> : <p className="muted">در حال دریافت گزارش حساب‌های بانکی…</p>}
    </div>}
    {canViewBankReports && show('reconciliation') && <BankReconciliationPanel />}
    {canViewHealth && show('health') && <DataHealthPanel user={user} />}
    {show('aging') && <div className="panel">
      <div className="panel-head"><div><h2>گزارش سن بدهی و مطالبات</h2><p>{tr("مانده بدهی پرونده‌های بدهکار تا تاریخ انتخابی، به تفکیک صاحب بار و چهار بازه سنی؛ فقط‌خواندنی، همراه خروجی Excel و PDF.")}</p></div><b>{agingReport ? money(agingReport.totals.debt_rial) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۱۰/۰۴" value={agingAsOf} onChange={setAgingAsOf} /></Field>
        <Field label="صاحب بار"><select value={agingOwner} onChange={e => setAgingOwner(e.target.value)}><option value="">همه صاحبان بار</option>{(agingReport?.available_owners || []).map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
        <Field label="بازه سن بدهی"><select value={agingBucket} onChange={e => setAgingBucket(e.target.value)}><option value="">همه بازه‌ها</option>{(agingReport?.buckets || []).map(b => <option key={b.key} value={b.key}>{b.label}</option>)}</select></Field>
        <Field label="وضعیت پیگیری"><select value={agingFollowup} onChange={e => setAgingFollowup(e.target.value)}><option value="">همه وضعیت‌ها</option>{(agingReport?.followup_statuses || []).map(s => <option key={s.key} value={s.key}>{s.label}</option>)}</select></Field>
        <Field label="شماره پرونده یا پلاک"><input value={agingQuery} onChange={e => setAgingQuery(e.target.value)} placeholder="جست‌وجو…" /></Field>
        <button className="primary" type="button" onClick={runAging} disabled={agingLoading}>{agingLoading ? 'در حال محاسبه…' : 'محاسبه سن بدهی'}</button>
        <button className="secondary" type="button" disabled={!agingReport || agingLoading || !!agingDownloading} onClick={() => downloadAging('xlsx')}>{agingDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel سن بدهی'}</button>
        <button className="secondary" type="button" disabled={!agingReport || agingLoading || !!agingDownloading} onClick={() => downloadAging('pdf')}>{agingDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF سن بدهی'}</button>
      </div>
      {agingReport ? <>
        <p className="muted" style={{ marginBottom: 8 }}>تا تاریخ {agingReport.as_of_jalali} · بدهی بیش از {formatNumber(agingReport.due_days)} روز سررسید گذشته است · {formatNumber(agingReport.totals.case_count)} {tr("پرونده · جمع مطالبات:")} {money(agingReport.totals.debt_rial)} · سررسید گذشته: {money(agingReport.totals.overdue_rial)}{agingReport.filters.followup_status ? ` · وضعیت پیگیری: ${agingReport.filters.followup_label || agingReport.filters.followup_status}` : ''}</p>
        {agingReport.owners.length ? <>
          <VirtualTable rows={agingReport.owners} rowKey={(o:any) => o.owner_id || o.owner_name} className="report-table" colSpan={7 + agingReport.buckets.length + (canEditAging ? 1 : 0)} ariaLabel={tr('مطالبات به تفکیک صاحب بار')}
            columns={<><th>{tr("صاحب بار")}</th><th>{tr("تعداد پرونده")}</th><th>جمع بدهی</th>{agingReport.buckets.map(b => <th key={b.key}>{b.label}</th>)}<th>سررسید گذشته</th><th>قدیمی‌ترین (روز)</th><th>پیگیری</th>{canEditAging && <th></th>}</>}
            renderRow={(o:any) => <tr key={o.owner_id || o.owner_name}><td>{o.owner_name}</td><td>{formatNumber(o.case_count)}</td><td><b>{money(o.debt_rial)}</b></td>{agingReport.buckets.map(b => <td key={b.key}>{money(o.buckets[b.key] || 0)}</td>)}<td className={o.overdue_rial > 0 ? 'amount-due' : undefined}>{money(o.overdue_rial)}</td><td>{formatNumber(o.oldest_days)}</td><FollowUpCell row={o} />{canEditAging && <td><button className="small-button" type="button" onClick={() => startFollowEdit('owner', o.owner_id || 'none', o)}>ثبت پیگیری</button></td>}</tr>}
            footer={<tr><th>جمع</th><th>{formatNumber(agingReport.owner_totals.case_count)}</th><th>{money(agingReport.owner_totals.debt_rial)}</th>{agingReport.buckets.map(b => <th key={b.key}>{money(agingReport.owner_totals.buckets[b.key] || 0)}</th>)}<th>{money(agingReport.owner_totals.overdue_rial)}</th><th></th><th></th>{canEditAging && <th></th>}</tr>} />
          {followEditor('owner')}
        </> : <p className="muted">{tr("صاحب باری با این فیلترها وجود ندارد.")}</p>}
        <h3 style={{ marginTop: 16 }}>{tr("پرونده‌های بدهکار (")}{formatNumber(agingReport.cases.length)} مورد)</h3>
        {agingReport.cases.length ? <>
          <VirtualTable rows={agingReport.cases} rowKey={(c:any) => c.case_id} className="report-table" colSpan={canEditAging ? 11 : 10} ariaLabel={tr('پرونده‌های بدهکار')}
            columns={<><th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>سن (روز)</th><th>بازه سنی</th><th>{tr("هزینه‌ها")}</th><th>{tr("واریزی‌ها")}</th><th>بدهی</th><th>پیگیری</th>{canEditAging && <th></th>}</>}
            renderRow={(c:any) => <tr key={c.case_id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.owner_name}</td><td>{c.entry_date_jalali || '—'}</td><td>{c.age_days === null ? '—' : formatNumber(c.age_days)}</td><td>{agingReport.buckets.find(b => b.key === c.bucket)?.label || '—'}</td><td>{money(c.expenses_rial)}</td><td>{money(c.receipts_rial)}</td><td className={c.overdue ? 'amount-due' : undefined}><b>{money(c.debt_rial)}</b></td><FollowUpCell row={c} />{canEditAging && <td><button className="small-button" type="button" onClick={() => startFollowEdit('case', c.case_id, c)}>ثبت پیگیری</button></td>}</tr>} />
          {followEditor('case')}
        </> : <p className="muted">{tr("پرونده بدهکاری با این فیلترها وجود ندارد.")}</p>}
        {!agingReport.owners.length && !agingReport.cases.length && <p className="muted">{tr("در این تاریخ پرونده بدهکاری وجود ندارد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش سن بدهی…</p>}
    </div>}
    {show('breakdown') && <div className="panel">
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
        {caseBreakdown.groups.length ? <VirtualTable rows={caseBreakdown.groups} rowKey={(group:any) => group.label} className="report-table" colSpan={6} ariaLabel={tr('گزارش تفکیکی پرونده‌ها')}
          columns={<><th>{caseBreakdown.dimension_label}</th><th>{tr("تعداد پرونده")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("جمع واریزی‌ها")}</th><th>مانده</th><th>{tr("میانگین هزینه هر پرونده")}</th></>}
          renderRow={(group:any) => <tr key={group.label}><td>{caseBreakdown.dimension === 'tractor_plate' ? <PlateView value={group.label} /> : group.label}</td><td>{formatNumber(group.case_count)}</td><td>{money(group.expenses_rial)}</td><td>{money(group.receipts_rial)}</td><td className={group.balance_rial < 0 ? 'amount-due' : undefined}><b>{signedMoney(group.balance_rial)}</b></td><td>{money(group.avg_expense_rial)}</td></tr>}
          footer={<tr><th>جمع</th><th>{formatNumber(caseBreakdown.totals.case_count)}</th><th>{money(caseBreakdown.totals.expenses_rial)}</th><th>{money(caseBreakdown.totals.receipts_rial)}</th><th>{signedMoney(caseBreakdown.totals.balance_rial)}</th><th>{money(caseBreakdown.totals.avg_expense_rial)}</th></tr>} /> : <p className="muted">{tr("پرونده‌ای برای این تفکیک پیدا نشد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش تفکیکی…</p>}
    </div>}
    {show('profit') && <div className="panel">
      <div className="panel-head"><div><h2>{tr("گزارش سود و زیان پرونده‌ها")}</h2><p>{tr("هزینه ثابت، هزینه متغیر، جمع هزینه‌ها، واریزی‌ها، مانده نهایی و درصد حاشیه سود هر پرونده با فیلتر صاحب بار و بازه تاریخ ورود؛ همراه خروجی Excel و PDF.")}</p></div><b className={caseProfit && caseProfit.totals.balance_rial < 0 ? 'amount-due' : undefined}>{caseProfit ? signedMoney(caseProfit.totals.balance_rial) : '—'}</b></div>
      <div className="inline-actions report-actions">
        <Field label="از تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۰۸/۰۱" value={profitFrom} onChange={setProfitFrom} /></Field>
        <Field label="تا تاریخ شمسی"><JalaliDateInput placeholder="۱۴۰۵/۱۰/۰۴" value={profitTo} onChange={setProfitTo} /></Field>
        <Field label="صاحب بار"><select value={profitOwner} onChange={e => setProfitOwner(e.target.value)}><option value="">همه صاحبان بار</option>{(caseProfit?.available_owners || []).map(o => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
        <button className="primary" type="button" onClick={runCaseProfit} disabled={profitLoading}>{profitLoading ? 'در حال محاسبه…' : 'محاسبه سود و زیان'}</button>
        <button className="secondary" type="button" disabled={!caseProfit || profitLoading || !!profitDownloading} onClick={() => downloadCaseProfit('xlsx')}>{profitDownloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel سود و زیان'}</button>
        <button className="secondary" type="button" disabled={!caseProfit || profitLoading || !!profitDownloading} onClick={() => downloadCaseProfit('pdf')}>{profitDownloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF سود و زیان'}</button>
      </div>
      {caseProfit ? <>
        <p className="muted" style={{ marginBottom: 8 }}>بازه: {caseProfit.range_label} · {formatNumber(caseProfit.totals.case_count)} {tr("پرونده (سودده")} {formatNumber(caseProfit.totals.profit_case_count)}، زیان‌ده {formatNumber(caseProfit.totals.loss_case_count)}، تسویه {formatNumber(caseProfit.totals.settled_case_count)}{tr(") · جمع هزینه‌ها:")} {money(caseProfit.totals.expenses_rial)} {tr("· جمع واریزی‌ها:")} {money(caseProfit.totals.receipts_rial)} · مانده نهایی: {signedMoney(caseProfit.totals.balance_rial)} · حاشیه سود: {marginText(caseProfit.totals.margin_percent)}</p>
        {caseProfit.cases.length ? <VirtualTable rows={caseProfit.cases} rowKey={(c:any) => c.case_id} className="report-table" colSpan={12} ariaLabel={tr('گزارش سود و زیان پرونده‌ها')}
          columns={<><th>{tr("شماره پرونده")}</th><th>پلاک</th><th>{tr("صاحب بار")}</th><th>تاریخ ورود</th><th>{tr("هزینه ثابت")}</th><th>{tr("هزینه متغیر")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("واریزی‌ها")}</th><th>مانده نهایی</th><th>حاشیه سود</th><th>وضعیت</th><th>پیگیری</th></>}
          renderRow={(c:any) => <tr key={c.case_id}><td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.owner_name}</td><td>{c.entry_date_jalali || '—'}</td><td>{money(c.fixed_rial)}</td><td>{money(c.variable_rial)}</td><td>{money(c.expenses_rial)}</td><td>{money(c.receipts_rial)}</td><td className={c.balance_rial < 0 ? 'amount-due' : undefined}><b>{signedMoney(c.balance_rial)}</b></td><td>{marginText(c.margin_percent)}</td><td>{c.status_label}</td><FollowUpCell row={c} /></tr>}
          footer={<tr><th>جمع</th><th></th><th></th><th></th><th>{money(caseProfit.totals.fixed_rial)}</th><th>{money(caseProfit.totals.variable_rial)}</th><th>{money(caseProfit.totals.expenses_rial)}</th><th>{money(caseProfit.totals.receipts_rial)}</th><th>{signedMoney(caseProfit.totals.balance_rial)}</th><th>{marginText(caseProfit.totals.margin_percent)}</th><th></th><th></th></tr>} /> : <p className="muted">{tr("در این بازه پرونده‌ای وجود ندارد.")}</p>}
      </> : <p className="muted">در حال دریافت گزارش سود و زیان…</p>}
    </div>}
    {show('cases') && <div className="panel">
      <div className="panel-head"><div><h2>{tr("گزارش پرونده‌ها و هزینه‌ها")}</h2><p>{tr("بازه زمانی را در بالای صفحه وارد کنید و «اجرای گزارش» را بزنید. پرونده‌ها را یک‌به‌یک یا با «انتخاب همه» انتخاب کنید.")}</p></div><b>{formatNumber(chosenIds.length)} از {formatNumber(caseRows.length)} انتخاب شده</b></div>
      {caseRows.length ? <>
        <VirtualTable rows={caseRows} rowKey={(c:any) => c.id} colSpan={9} ariaLabel={tr('گزارش پرونده‌ها و هزینه‌ها')}
          columns={<><th><label className="check" style={{ whiteSpace: 'nowrap' }}><input type="checkbox" aria-label="انتخاب همه" checked={allSelected} ref={el => { if (el) el.indeterminate = chosenIds.length > 0 && !allSelected; }} onChange={e => toggleAll(e.target.checked)} /> انتخاب همه</label></th>
            <th>{tr("شماره پرونده")}</th><th>پلاک کشنده</th><th>تاریخ ورود</th><th>{tr("راننده")}</th><th>{tr("صاحب بار")}</th><th>وضعیت</th><th>{tr("تعداد هزینه")}</th><th>{tr("جمع هزینه‌ها")}</th></>}
          renderRow={(c:any) => <tr key={c.id}>
            <td><input type="checkbox" aria-label={tr(`انتخاب پرونده ${c.case_number}`)} checked={!!selectedCases[c.id]} onChange={e => setSelectedCases(old => ({ ...old, [c.id]: e.target.checked }))} /></td>
            <td className="mono">{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.date_jalali || '—'}</td>
            <td>{c.driver_name || '—'}</td><td>{c.owner_name || '—'}</td><td><Status status={c.status} /></td>
            <td>{formatNumber(c.expense_count)}</td><td>{money(c.total_expenses_rial || 0)}</td>
          </tr>} />
        <div className="inline-actions" style={{ marginTop: 12, flexWrap: 'wrap' }}>
          <button className="secondary" type="button" disabled={!chosenIds.length || !!downloading} onClick={() => downloadSelected('xlsx')}>{downloading === 'xlsx' ? 'در حال ساخت Excel…' : 'خروجی Excel پرونده‌های انتخاب‌شده'}</button>
          <button className="secondary" type="button" disabled={!chosenIds.length || !!downloading} onClick={() => downloadSelected('pdf')}>{downloading === 'pdf' ? 'در حال ساخت PDF…' : 'خروجی PDF پرونده‌های انتخاب‌شده'}</button>
        </div>
        <p className="muted" style={{ marginTop: 8 }}>{tr("خروجی شامل اطلاعات پرونده‌ها و تمام هزینه‌های هر پرونده است.")}</p>
      </> : <p className="muted">{tr("در این بازه زمانی پرونده‌ای وجود ندارد.")}</p>}
    </div>}
    {show('expenses') && <div className="panel"><div className="panel-head"><div><h2>{tr("خلاصه هزینه‌ها")}</h2><p>{formatNumber(rows.length)} گروه</p></div><b>{money(rows.reduce((sum,x)=>sum+x.amount_rial,0))}</b></div>{rows.length?<VirtualTable rows={rows} rowKey={(x:any) => x.group} colSpan={2} ariaLabel={tr('خلاصه هزینه‌ها')} columns={<><th>گروه</th><th>مبلغ (ریال)</th></>} renderRow={(x:any)=><tr key={x.group}><td>{x.group}</td><td>{money(x.amount_rial)}</td></tr>} />:<EmptyState title="داده‌ای برای گزارش وجود ندارد" text="پس از ثبت هزینه‌ها، گزارش در این بخش نمایش داده می‌شود."/>}</div>}
    {show('owner-profit') && <div className="panel"><div className="panel-head"><div><h2>{tr("سود صاحب بار")}</h2><p>{tr("جمع واریزی‌ها منهای جمع هزینه‌ها برای هر صاحب بار")}</p></div><b className={totalProfit < 0 ? 'amount-due' : undefined}><span className="muted">جمع سود: </span>{signedMoney(totalProfit)}</b></div><div className="inline-actions report-actions"><button className="secondary" type="button" onClick={downloadOwnerProfitPdf}>خروجی PDF سود صاحب بار</button></div>{profitRows.length?<VirtualTable rows={profitRows} rowKey={(x:any) => x.owner} className="profit-table" colSpan={5} ariaLabel={tr('سود صاحب بار')} columns={<><th>{tr("صاحب بار")}</th><th>{tr("تعداد پرونده")}</th><th>{tr("جمع هزینه‌ها")}</th><th>{tr("جمع واریزی")}</th><th>سود</th></>} renderRow={(x:any)=><tr key={x.owner}><td>{x.owner}</td><td>{formatNumber(x.case_count)}</td><td>{money(x.expenses_rial)}</td><td>{money(x.receipts_rial)}</td><td className={x.profit_rial < 0 ? 'amount-due' : undefined}>{signedMoney(x.profit_rial)}</td></tr>} />:<EmptyState title="داده‌ای برای گزارش وجود ندارد" text="پس از ثبت پرونده، هزینه و واریزی، سود هر صاحب بار اینجا نمایش داده می‌شود."/>}</div>}
    {show('incomplete') && <div className="panel"><div className="panel-head"><div><h2>{tr("هزینه‌های فاقد سند اجباری")}</h2><p>مواردی که پیش از آماده‌سازی حسابداری باید تکمیل شوند.</p></div><b>{formatNumber(incomplete.length)} مورد</b></div><div className="inline-actions report-actions"><button className="secondary" type="button" onClick={downloadIncompletePdf}>خروجی PDF هزینه‌های فاقد سند</button></div>{incomplete.length?<VirtualTable rows={incomplete} rowKey={(x:any) => x.expense_id} colSpan={3} ariaLabel={tr('هزینه‌های فاقد سند اجباری')} columns={<><th>{tr("پرونده")}</th><th>{tr("هزینه")}</th><th>مبلغ</th></>} renderRow={(x:any)=><tr key={x.expense_id}><td>{x.case_number}</td><td>{x.category}</td><td>{money(x.amount_rial)}</td></tr>} />:<p className="muted">مورد ناقصی در محدوده قابل مشاهده وجود ندارد.</p>}</div>}
  </section>;
}
export default ReportsPage;
