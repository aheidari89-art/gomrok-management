import { useEffect, useMemo, useState } from 'react';
import { api, hasToken, serverReachable } from './services/api';
import { PlateView } from './Plate';
import { plateText } from './services/plate';
import { formatMoney, formatNumber } from './services/number';
import { formatJalaliDateTime } from './services/date';
import { blank, esc, printHtmlDocument } from './services/print';
import type { Bank, TruckCase, User } from './types';
import { tr, trHtml } from './services/labels';

type Batch = { id: string; batch_number: string; status: string; recipient_id?: string; recipient_name?: string; sender_name?: string;
  tags: string[]; notes?: string; case_count: number; date_jalali: string; time: string; cases?: any[];
  transferred_at?: string; transferred_by_name?: string; pc_acknowledged_at?: string; pc_acknowledged_by_name?: string };
type DeletionRequest = { id: string; truck_case_id: string; case_number: string; tractor_plate: string; requested_by_name?: string;
  reason: string; status: 'PENDING'|'APPROVED'|'REJECTED'; decided_by_name?: string; decision_note?: string; date_jalali: string; time: string };
type Recipient = { id: string; full_name: string; user_code?: string };

const requestStatus: Record<string, string> = { PENDING: 'منتظر تأیید مدیر', APPROVED: 'تأیید و حذف شد', REJECTED: 'رد شد' };
const batchStatus = (s: string) => s === 'ACKNOWLEDGED' ? 'دریافت تأیید شد' : s === 'DELIVERED' ? 'جدید' : s;
function printBatchSummary(batch: Batch) {
  const cases = batch.cases || [];
  const total = cases.reduce((sum: number, c: any) => sum + (c.total_expenses_rial || 0), 0);
  const rows = cases.map((c: any) => `<tr><td class="mono">${blank(c.case_number)}</td><td>${blank(plateText(c.tractor_plate))}</td><td>${blank(c.driver?.full_name)}</td><td>${formatNumber(c.expense_count || 0)}</td><td class="money">${esc(formatMoney(c.total_expenses_rial || 0))}</td><td>${blank(c.bank_account)}</td></tr>`).join('');
  const html = `<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>خلاصه بسته ${esc(batch.batch_number)}</title><style>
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
    th,td.money,td.mono{white-space:nowrap} td.mono{direction:ltr;text-align:right} td.money{direction:ltr;text-align:left}
    .totals{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px;page-break-inside:avoid} .totals span{white-space:nowrap}
    .sign{margin-top:28px;display:flex;justify-content:space-between;color:#555;page-break-inside:avoid}
  </style></head><body>
  <div class="head"><div><h1>خلاصه بسته حسابداری ${esc(batch.batch_number)}</h1><small>سامانه جامع مدیریت عملیات گمرکی</small></div><div><small>تاریخ چاپ: ${esc(formatJalaliDateTime(new Date().toISOString()))}</small><br><small>وضعیت: ${esc(batchStatus(batch.status))}</small></div></div>
  <div class="grid">
    <div><span>فرستنده: </span><b>${blank(batch.sender_name)}</b></div>
    <div><span>گیرنده: </span><b>${blank(batch.recipient_name)}</b></div>
    <div><span>تاریخ ارسال: </span><b>${blank(batch.date_jalali)}</b></div>
    <div><span>ساعت ارسال: </span><b>${blank(batch.time)}</b></div>
    <div><span>برچسب‌ها: </span><b>${blank((batch.tags || []).join('، '))}</b></div>
    <div><span>توضیح: </span><b>${blank(batch.notes)}</b></div>
  </div>
  <h2>تریلی‌های بسته (${formatNumber(cases.length)} تریلی)</h2>
  <table><thead><tr><th>شماره</th><th>پلاک</th><th>راننده</th><th>تعداد هزینه</th><th>جمع هزینه</th><th>حساب بانکی پرداخت</th></tr></thead><tbody>${rows}</tbody></table>
  <div class="totals"><span>جمع هزینه‌ها: <b>${esc(formatMoney(total))}</b></span><span>تعداد تریلی: <b>${formatNumber(cases.length)}</b></span></div>
  <div class="sign"><span>امضای حسابدار: ............................</span></div>
  </body></html>`;
  printHtmlDocument(trHtml(html), tr('چاپ خلاصه بسته ممکن نشد.'));
}
export const parseTags = (text: string) => [...new Set(text.split(/[,،\n]/).map(t => t.trim()).filter(Boolean))];

function Tags({ tags, active, onPick }: { tags: string[]; active?: string; onPick?: (t: string) => void }) {
  if (!tags.length) return <span className="muted">—</span>;
  return <span className="tag-list">{tags.map(t => <button type="button" key={t} className={`tag-chip ${active === t ? 'active' : ''}`} onClick={() => onPick?.(t)}>{t}</button>)}</span>;
}

export default function AccountingInbox({ cases, onExport, onChanged, user, singleUser = false }: { cases: TruckCase[]; user: User; singleUser?: boolean;
  onExport: (ids: string[], recipientId: string, tags: string[], notes: string) => Promise<void>; onChanged: () => Promise<void> }) {
  const isAdmin = user.role === 'ADMIN';
  const isAccountant = user.role === 'ACCOUNTING';
  const canSend = ['ADMIN', 'OPERATIONS_MANAGER', 'RECORDER'].includes(user.role);
  const isOpsManager = user.role === 'OPERATIONS_MANAGER';
  const canAcknowledge = isAdmin || isAccountant;
  const canSeeRequests = isAdmin || isAccountant || isOpsManager;
  const bankBalance = (bank: Bank) => bank.balance_rial ?? bank.opening_balance_rial;
  const online = hasToken() && serverReachable();
  const ready = useMemo(() => cases.filter(c => c.status === 'READY_FOR_ACCOUNTING'), [cases]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [recipientId, setRecipientId] = useState('');
  const [tagText, setTagText] = useState('');
  const [notes, setNotes] = useState('');
  const [batches, setBatches] = useState<Batch[]>([]);
  const [banks, setBanks] = useState<Bank[]>([]);
  const [filterTag, setFilterTag] = useState('');
  const [filterRecipient, setFilterRecipient] = useState('');
  const [open, setOpen] = useState<Batch | null>(null);
  // Acknowledge panel: one bank account per truck with expenses, and the planned deduction per account.
  const [ackBatch, setAckBatch] = useState<Batch | null>(null);
  const [payments, setPayments] = useState<Record<string, string>>({});
  const [requests, setRequests] = useState<DeletionRequest[]>([]);
  const [busy, setBusy] = useState('');
  const [message, setMessageValue] = useState('');
  const setMessage = (value: string) => setMessageValue(value ? tr(value) : '');
  // window.prompt() does not work in Electron, so the reason is asked for with an inline field.
  const [ask, setAsk] = useState<{ kind: 'delete' | 'reject'; id: string; plate: string } | null>(null);
  const [reasonText, setReasonText] = useState('');

  async function reload() {
    if (!online) return;
    try {
      setBatches(await api<Batch[]>('/accounting/batches'));
      if (canSend) setRecipients(await api<Recipient[]>('/accounting/recipients'));
      if (canSeeRequests) setRequests(await api<DeletionRequest[]>('/deletion-requests'));
      if (canAcknowledge) setBanks(await api<Bank[]>('/banks?active_only=true'));
    } catch (error: any) { setMessage(error.message); }
  }
  useEffect(() => { void reload(); }, []);
  // One person is sender and receiver: their own inbox is the only recipient, so it is picked for them.
  useEffect(() => { if (singleUser && recipients.length === 1) setRecipientId(recipients[0].id); }, [singleUser, recipients]);
  useEffect(() => { setSelected(Object.fromEntries(ready.map(c => [c.id, true]))); }, [ready.length]);
  const ackTotals = useMemo(() => {
    const totals: Record<string, number> = {};
    for (const c of ackBatch?.cases || []) {
      const amount = c.total_expenses_rial || 0;
      const account = payments[c.id];
      if (amount > 0 && account) totals[account] = (totals[account] || 0) + amount;
    }
    return totals;
  }, [ackBatch, payments]);

  const chosen = ready.filter(c => selected[c.id]).map(c => c.id);
  const allTags = useMemo(() => [...new Set(batches.flatMap(b => b.tags))], [batches]);
  const shown = batches.filter(b => (!filterTag || b.tags.includes(filterTag)) && (!filterRecipient || b.recipient_id === filterRecipient));
  const pending = requests.filter(r => r.status === 'PENDING');
  const ackCases = (ackBatch?.cases || []).filter((c: any) => (c.total_expenses_rial || 0) > 0);
  const ackMissing = ackCases.filter((c: any) => !payments[c.id]);
  const ackShortfalls = ackBatch ? banks.filter(b => (ackTotals[b.account_title] || 0) > bankBalance(b)) : [];
  const showOpenBankAccount = open?.status === 'ACKNOWLEDGED';

  async function run(key: string, work: () => Promise<void>) {
    setBusy(key);
    try { await work(); } catch (error: any) { setMessage(error.message); } finally { setBusy(''); }
  }
  const send = () => run('send', async () => { await onExport(chosen, recipientId, parseTags(tagText), notes.trim()); setTagText(''); setNotes(''); await reload(); });
  const view = (b: Batch) => run(b.id, async () => { setOpen(await api<Batch>(`/accounting/batches/${b.id}`)); });
  const download = (b: Batch) => run(b.id, async () => {
    const blob = await api<Blob>(`/accounting/batches/${b.id}/download`);
    const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = `${b.batch_number}.zip`; a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  });
  const closeAck = () => { setAckBatch(null); setPayments({}); };
  const openAck = (b: Batch) => run(`ack-${b.id}`, async () => {
    setMessage('');
    setAckBatch(await api<Batch>(`/accounting/batches/${b.id}`));
    setPayments({});
  });
  const confirmAck = () => {
    if (!ackBatch) return;
    const batchId = ackBatch.id;
    void run(`ack-${batchId}`, async () => {
      const paymentList = ackCases.map((c: any) => ({ case_id: c.id, bank_account: payments[c.id] }));
      await api(`/accounting/batches/${batchId}/acknowledge`, { method: 'POST', body: JSON.stringify({ notes: 'دریافت از صندوق حسابداری', payments: paymentList }) });
      setMessage('دریافت بسته تأیید شد و هزینه تریلی‌ها از حساب‌های بانکی انتخاب‌شده برداشت شد.');
      closeAck();
      await reload();
    });
  };
  const canConfirmPcReceipt = ['ADMIN', 'OPERATIONS_MANAGER'].includes(user.role);
  const confirmPcReceipt = (b: Batch) => run(`pc-${b.id}`, async () => {
    await api('/transfer/batches/acknowledge', { method: 'POST', body: JSON.stringify({ batch_ids: [b.id] }) });
    setMessage('دریافت بسته در رایانه تأیید شد.');
    await reload();
  });
  const requestDeletion = (c: any) => { setReasonText(''); setAsk({ kind: 'delete', id: c.id, plate: c.tractor_plate }); };
  const decide = (r: DeletionRequest, approve: boolean) => {
    if (!approve) { setReasonText(''); setAsk({ kind: 'reject', id: r.id, plate: r.tractor_plate }); return; }
    void run(r.id, async () => {
      if (!confirm(tr(`تریلی ${plateText(r.tractor_plate)} (${r.case_number}) با همه هزینه‌ها و اسنادش برای همیشه حذف شود؟`))) return;
      await api(`/deletion-requests/${r.id}/decide`, { method: 'POST', body: JSON.stringify({ approve: true, note: null }) });
      setMessage('تریلی حذف شد.');
      setOpen(null); await reload(); await onChanged();
    });
  };
  const submitAsk = () => run('reason', async () => {
    if (!ask) return;
    const text = reasonText.trim();
    if (ask.kind === 'delete') {
      if (text.length < 3) throw new Error('دلیل حذف را بنویسید (حداقل ۳ نویسه).');
      await api(`/cases/${ask.id}/deletion-requests`, { method: 'POST', body: JSON.stringify({ reason: text, batch_id: open?.id }) });
      setMessage('درخواست حذف ثبت شد و پس از تأیید مدیر سیستم انجام می‌شود.');
      if (open) setOpen(await api<Batch>(`/accounting/batches/${open.id}`));
    } else {
      await api(`/deletion-requests/${ask.id}/decide`, { method: 'POST', body: JSON.stringify({ approve: false, note: text || null }) });
      setMessage('درخواست حذف رد شد.');
      setOpen(null);
    }
    setAsk(null); setReasonText('');
    await reload();
  });

  return <section className="content">
    <div className="page-title"><div><h1>{isAccountant ? 'صندوق دریافت من' : 'صندوق حسابداری'}</h1>
      <p>{tr(isAccountant ? 'تریلی‌هایی که برای شما ارسال شده‌اند، با برچسب و امکان درخواست حذف.' : singleUser ? 'تریلی‌های آماده را در یک بسته Excel + ZIP بسازید؛ همه بسته‌ها اینجا نگه‌داری می‌شوند.' : 'ارسال تریلی‌های آماده به صندوق حسابدار مربوط، با برچسب.')}</p></div>
      <button className="secondary" onClick={reload} disabled={!online}>بازخوانی</button></div>
    {message && <div className="notice" role="status"><span>{message}</span><button onClick={() => setMessage('')}>×</button></div>}
    {ask && <div className="panel">
      <div className="panel-head"><div><h2>{tr(ask.kind === 'delete' ? `دلیل درخواست حذف تریلی ${plateText(ask.plate)}` : `دلیل رد درخواست حذف تریلی ${plateText(ask.plate)}`)}</h2>
        <p>{ask.kind === 'delete' ? 'دلیل برای مدیر سیستم ثبت می‌شود.' : 'این توضیح اختیاری است و برای درخواست‌کننده نمایش داده می‌شود.'}</p></div></div>
      <label className="field"><span>دلیل</span><input autoFocus value={reasonText} maxLength={1000} onChange={e => setReasonText(e.target.value)} placeholder={ask.kind === 'delete' ? 'مثلاً: اشتباه ثبت شده است' : 'دلیل رد (اختیاری)'} /></label>
      <div className="inline-actions" style={{ marginTop: 12 }}>
        <button className="primary" disabled={busy === 'reason'} onClick={submitAsk}>{ask.kind === 'delete' ? 'ثبت درخواست حذف' : 'رد درخواست'}</button>
        <button className="secondary" disabled={busy === 'reason'} onClick={() => { setAsk(null); setReasonText(''); }}>انصراف</button>
      </div>
    </div>}

    {isAdmin && pending.length > 0 && <div className="panel"><div className="panel-head"><div><h2>درخواست‌های حذف منتظر تأیید</h2><p>{tr('با تأیید شما، تریلی و همه هزینه‌ها و اسناد آن حذف می‌شود.')}</p></div><b>{formatNumber(pending.length)} درخواست</b></div>
      <div className="table-wrap"><table><thead><tr><th>پلاک</th><th>شماره</th><th>درخواست‌کننده</th><th>دلیل</th><th>تاریخ</th><th>ساعت</th><th>عملیات</th></tr></thead><tbody>
        {pending.map(r => <tr key={r.id}><td><PlateView value={r.tractor_plate} /></td><td>{r.case_number}</td><td>{r.requested_by_name}</td><td>{r.reason}</td><td>{r.date_jalali}</td><td>{r.time}</td>
          <td><div className="inline-actions"><button className="small-button danger" disabled={busy === r.id} onClick={() => decide(r, true)}>تأیید و حذف</button><button className="small-button" disabled={busy === r.id} onClick={() => decide(r, false)}>رد درخواست</button></div></td></tr>)}
      </tbody></table></div></div>}

    {canSend && <div className="panel"><div className="panel-head"><div><h2>{singleUser ? 'ساخت بسته حسابداری' : 'ارسال به حسابدار'}</h2><p>{tr(singleUser ? 'تریلی‌ها را انتخاب کنید و در صورت نیاز برچسب بگذارید.' : 'تریلی‌ها را انتخاب کنید، حسابدار گیرنده و برچسب‌ها را مشخص کنید.')}</p></div><b>{formatNumber(chosen.length)} از {formatNumber(ready.length)} انتخاب شده</b></div>
      {ready.length ? <>
        <div className="table-wrap"><table><thead><tr><th></th><th>شماره</th><th>پلاک</th><th>{tr("تعداد هزینه")}</th><th>{tr("جمع هزینه")}</th></tr></thead><tbody>
          {ready.map(c => <tr key={c.id}><td><input type="checkbox" aria-label={`انتخاب ${c.case_number}`} checked={!!selected[c.id]} onChange={e => setSelected(s => ({ ...s, [c.id]: e.target.checked }))} /></td><td>{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{formatNumber(c.expense_count ?? c.expenses?.length ?? 0)}</td><td>{formatMoney(c.total_expenses_rial || 0)}</td></tr>)}
        </tbody></table></div>
        <div className="form-grid send-form">
          {!singleUser && <label className="field"><span>حسابدار گیرنده</span><select value={recipientId} onChange={e => setRecipientId(e.target.value)}><option value="">انتخاب کنید…</option>{recipients.map(r => <option key={r.id} value={r.id}>{r.full_name}{r.user_code ? ` (${r.user_code})` : ''}</option>)}</select>
            {online && !recipients.length && <small className="field-hint">هنوز کاربری با نقش حسابداری تعریف نشده است.</small>}</label>}
          <label className="field"><span>برچسب‌ها</span><input value={tagText} onChange={e => setTagText(e.target.value)} placeholder="مثلاً: ترانزیت، آذر، فوری" /><small className="field-hint">برچسب‌ها را با ویرگول جدا کنید.</small></label>
          <label className="field wide"><span>توضیح برای حسابدار</span><input value={notes} onChange={e => setNotes(e.target.value)} maxLength={1000} /></label>
        </div>
        <button className="primary" disabled={!online || !chosen.length || !recipientId || busy === 'send'} onClick={send}>{singleUser ? 'ساخت و دریافت بسته' : 'ارسال به صندوق حسابدار'} ({formatNumber(chosen.length)})</button>
      </> : <div className="empty"><div>▧</div><b>{tr('تریلی آماده ارسال وجود ندارد')}</b><p>{tr('پس از آماده‌شدن پرونده برای حسابداری، اینجا نمایش داده می‌شود.')}</p></div>}
    </div>}

    <div className="panel"><div className="panel-head"><div><h2>{isAccountant ? 'بسته‌های دریافتی' : 'بسته‌های ارسال‌شده'}</h2><p>برای محدود کردن فهرست روی یک برچسب بزنید.</p></div>
      {!isAccountant && !singleUser && recipients.length > 0 && <select className="search" aria-label="فیلتر حسابدار" value={filterRecipient} onChange={e => setFilterRecipient(e.target.value)}><option value="">همه حسابداران</option>{recipients.map(r => <option key={r.id} value={r.id}>{r.full_name}</option>)}</select>}</div>
      {allTags.length > 0 && <div className="tag-filter"><button type="button" className={`tag-chip ${!filterTag ? 'active' : ''}`} onClick={() => setFilterTag('')}>همه</button><Tags tags={allTags} active={filterTag} onPick={t => setFilterTag(filterTag === t ? '' : t)} /></div>}
      {shown.length ? <div className="table-wrap"><table><thead><tr><th>شماره بسته</th>{!isAccountant && !singleUser && <th>گیرنده</th>}<th>فرستنده</th><th>برچسب‌ها</th><th>{tr('تعداد تریلی')}</th><th>تاریخ</th><th>ساعت</th><th>وضعیت</th><th>تحویل به رایانه</th><th>دریافت رایانه</th><th>عملیات</th></tr></thead><tbody>
        {shown.map(b => <tr key={b.id} className={b.status === 'DELIVERED' ? 'unread' : ''}><td className="mono">{b.batch_number}</td>{!isAccountant && !singleUser && <td>{b.recipient_name || '—'}</td>}<td>{b.sender_name || '—'}</td><td><Tags tags={b.tags} active={filterTag} onPick={t => setFilterTag(filterTag === t ? '' : t)} /></td><td>{formatNumber(b.case_count)}</td><td>{b.date_jalali}</td><td>{b.time}</td><td>{batchStatus(b.status)}</td>
          <td>{b.transferred_at ? `${formatJalaliDateTime(b.transferred_at)}${b.transferred_by_name ? ` · ${b.transferred_by_name}` : ''}` : '—'}</td>
          <td>{b.pc_acknowledged_at ? `${formatJalaliDateTime(b.pc_acknowledged_at)}${b.pc_acknowledged_by_name ? ` · ${b.pc_acknowledged_by_name}` : ''}` : '—'}</td>
          <td><div className="inline-actions"><button className="small-button" disabled={!online || busy === b.id} onClick={() => view(b)}>{tr('مشاهده تریلی‌ها')}</button><button className="small-button" disabled={!online || busy === b.id} onClick={() => download(b)}>دریافت ZIP</button>
            {canAcknowledge && b.status !== 'ACKNOWLEDGED' && <button className="small-button" disabled={!online || busy === b.id || busy === `ack-${b.id}`} onClick={() => openAck(b)}>تأیید دریافت</button>}
            {canConfirmPcReceipt && b.transferred_at && !b.pc_acknowledged_at && <button className="small-button" disabled={!online || busy === `pc-${b.id}`} onClick={() => confirmPcReceipt(b)}>تأیید دریافت رایانه</button>}</div></td></tr>)}
      </tbody></table></div> : <div className="empty"><div>▧</div><b>بسته‌ای برای نمایش وجود ندارد</b><p>{isAccountant ? 'هنوز چیزی برای شما ارسال نشده است.' : 'پس از ارسال، بسته‌ها اینجا دیده می‌شوند.'}</p></div>}
    </div>

    {ackBatch && <div className="panel"><div className="panel-head"><div><h2>تأیید دریافت بسته <span className="mono">{ackBatch.batch_number}</span></h2>
      <p>{tr('برای هر تریلی حساب بانکی پرداخت هزینه را انتخاب کنید. مانده حساب پس از تأیید نباید منفی شود.')}</p></div><button className="secondary" type="button" disabled={busy === `ack-${ackBatch.id}`} onClick={closeAck}>بستن</button></div>
      <div className="panel" style={{ marginBottom: 12 }}><b>مانده واقعی حساب‌ها</b>
        <div className="tag-list" style={{ marginTop: 8 }}>
          {banks.length ? banks.map(b => { const balance = bankBalance(b); const after = balance - (ackTotals[b.account_title] || 0); return <span key={b.id} className="tag-chip" style={after < 0 ? { borderColor: '#dc2626', color: '#dc2626' } : undefined}>{b.account_title}: {formatMoney(balance)}{ackTotals[b.account_title] ? ` · پس از تأیید: ${formatMoney(after)}` : ''}</span>; }) : <span className="muted">{tr("حساب بانکی فعالی تعریف نشده است.")}</span>}
        </div>
      </div>
      {ackCases.length ? <div className="table-wrap"><table><thead><tr><th>شماره</th><th>پلاک</th><th>{tr("جمع هزینه")}</th><th>{tr('حساب بانکی پرداخت')}</th><th>مانده فعلی حساب</th></tr></thead><tbody>
        {ackCases.map((c: any) => { const selectedBank = banks.find(b => b.account_title === payments[c.id]); return <tr key={c.id}><td>{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{formatMoney(c.total_expenses_rial || 0)}</td>
          <td><select aria-label={tr(`حساب بانکی تریلی ${c.case_number}`)} value={payments[c.id] || ''} onChange={e => setPayments(old => ({ ...old, [c.id]: e.target.value }))}><option value="">انتخاب حساب…</option>{banks.map(b => <option key={b.id} value={b.account_title}>{b.account_title} — {b.bank_name} (مانده: {formatMoney(bankBalance(b))})</option>)}</select></td>
          <td>{selectedBank ? formatMoney(bankBalance(selectedBank)) : '—'}</td></tr>; })}
      </tbody></table></div> : <p className="muted">{tr('هزینه‌ای در تریلی‌های این بسته ثبت نشده است؛ تأیید دریافت بدون برداشت بانکی انجام می‌شود.')}</p>}
      {!banks.length && ackCases.length > 0 && <div className="warning">{tr("حساب بانکی فعالی تعریف نشده است. نخست در بخش «حساب‌های بانکی» حساب بسازید.")}</div>}
      {ackMissing.length > 0 && <p className="muted">{tr('حساب بانکی پرداخت این تریلی‌ها هنوز انتخاب نشده است:')} {ackMissing.map((c: any) => c.case_number).join('، ')}</p>}
      {ackShortfalls.length > 0 && <div className="warning" role="alert">با تأیید این بسته مانده بانک منفی می‌شود: {ackShortfalls.map(b => `${b.account_title} (کسری ${formatMoney((ackTotals[b.account_title] || 0) - bankBalance(b))})`).join('؛ ')}. حساب دیگری انتخاب کنید.</div>}
      <div className="inline-actions" style={{ marginTop: 12 }}>
        <button className="primary" disabled={!online || busy === `ack-${ackBatch.id}` || ackMissing.length > 0 || ackShortfalls.length > 0 || (ackCases.length > 0 && !banks.length)} onClick={confirmAck}>ثبت تأیید دریافت</button>
      </div>
    </div>}

    {open && <div className="panel"><div className="panel-head"><div><h2>{tr('تریلی‌های بسته')} <span className="mono">{open.batch_number}</span></h2><p>{open.notes || 'بدون توضیح'}</p></div><div className="inline-actions">{showOpenBankAccount && open.cases?.length ? <button className="secondary" type="button" onClick={() => printBatchSummary(open)}>چاپ خلاصه بسته</button> : null}<button className="secondary" onClick={() => setOpen(null)}>بستن</button></div></div>
      {open.cases?.length ? <div className="table-wrap"><table><thead><tr><th>شماره</th><th>پلاک</th><th>{tr('راننده')}</th><th>{tr("تعداد هزینه")}</th><th>{tr("جمع هزینه")}</th>{showOpenBankAccount && <th>{tr('حساب بانکی پرداخت')}</th>}{(isAccountant || ((isAdmin || isOpsManager) && !singleUser)) && <th>حذف</th>}</tr></thead><tbody>
        {open.cases.map((c: any) => <tr key={c.id}><td>{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.driver?.full_name || '—'}</td><td>{formatNumber(c.expense_count || 0)}</td><td>{formatMoney(c.total_expenses_rial || 0)}</td>
          {showOpenBankAccount && <td>{c.bank_account || '—'}</td>}
          {(isAccountant || ((isAdmin || isOpsManager) && !singleUser)) && <td>{c.sent_to_pc && !isOpsManager ? <span className="muted">فقط مدیر عملیات می‌تواند درخواست حذف دهد</span> : c.deletion_pending ? <span className="muted">منتظر تأیید مدیر سیستم</span> : <button className="small-button danger" disabled={busy === c.id} onClick={() => requestDeletion(c)}>درخواست حذف</button>}</td>}</tr>)}
      </tbody></table></div> : <div className="empty"><div>▧</div><b>{tr('تریلی‌ای در این بسته باقی نمانده است')}</b><p>{tr('تریلی‌های این بسته حذف شده‌اند.')}</p></div>}
    </div>}

    {canSeeRequests && requests.length > 0 && <div className="panel"><div className="panel-head"><div><h2>سابقه درخواست‌های حذف</h2><p>{isAccountant ? 'درخواست‌های شما و نتیجه بررسی مدیر.' : 'همه درخواست‌ها و نتیجه آن‌ها.'}</p></div></div>
      <div className="table-wrap"><table><thead><tr><th>پلاک</th><th>شماره</th>{(isAdmin || isOpsManager) && <th>درخواست‌کننده</th>}<th>دلیل</th><th>تاریخ</th><th>وضعیت</th><th>توضیح مدیر</th></tr></thead><tbody>
        {requests.map(r => <tr key={r.id}><td><PlateView value={r.tractor_plate} /></td><td>{r.case_number}</td>{(isAdmin || isOpsManager) && <td>{r.requested_by_name}</td>}<td>{r.reason}</td><td>{r.date_jalali} {r.time}</td><td>{requestStatus[r.status]}</td><td>{r.decision_note || '—'}</td></tr>)}
      </tbody></table></div></div>}
  </section>;
}
