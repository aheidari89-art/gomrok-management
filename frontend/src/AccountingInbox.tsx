import { useEffect, useMemo, useState } from 'react';
import { api, hasToken, serverReachable } from './services/api';
import { PlateView } from './Plate';
import { plateText } from './services/plate';
import { formatMoney, formatNumber } from './services/number';
import type { TruckCase, User } from './types';

type Batch = { id: string; batch_number: string; status: string; recipient_id?: string; recipient_name?: string; sender_name?: string;
  tags: string[]; notes?: string; case_count: number; date_jalali: string; time: string; cases?: any[] };
type DeletionRequest = { id: string; truck_case_id: string; case_number: string; tractor_plate: string; requested_by_name?: string;
  reason: string; status: 'PENDING'|'APPROVED'|'REJECTED'; decided_by_name?: string; decision_note?: string; date_jalali: string; time: string };
type Recipient = { id: string; full_name: string; user_code?: string };

const requestStatus: Record<string, string> = { PENDING: 'منتظر تأیید مدیر', APPROVED: 'تأیید و حذف شد', REJECTED: 'رد شد' };
const batchStatus = (s: string) => s === 'ACKNOWLEDGED' ? 'دریافت تأیید شد' : s === 'DELIVERED' ? 'جدید' : s;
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
  const online = hasToken() && serverReachable();
  const ready = useMemo(() => cases.filter(c => c.status === 'READY_FOR_ACCOUNTING'), [cases]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [recipientId, setRecipientId] = useState('');
  const [tagText, setTagText] = useState('');
  const [notes, setNotes] = useState('');
  const [batches, setBatches] = useState<Batch[]>([]);
  const [filterTag, setFilterTag] = useState('');
  const [filterRecipient, setFilterRecipient] = useState('');
  const [open, setOpen] = useState<Batch | null>(null);
  const [requests, setRequests] = useState<DeletionRequest[]>([]);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  // window.prompt() does not work in Electron, so the reason is asked for with an inline field.
  const [ask, setAsk] = useState<{ kind: 'delete' | 'reject'; id: string; plate: string } | null>(null);
  const [reasonText, setReasonText] = useState('');

  async function reload() {
    if (!online) return;
    try {
      setBatches(await api<Batch[]>('/accounting/batches'));
      if (canSend) setRecipients(await api<Recipient[]>('/accounting/recipients'));
      if (isAdmin || isAccountant) setRequests(await api<DeletionRequest[]>('/deletion-requests'));
    } catch (error: any) { setMessage(error.message); }
  }
  useEffect(() => { void reload(); }, []);
  // One person is sender and receiver: their own inbox is the only recipient, so it is picked for them.
  useEffect(() => { if (singleUser && recipients.length === 1) setRecipientId(recipients[0].id); }, [singleUser, recipients]);
  useEffect(() => { setSelected(Object.fromEntries(ready.map(c => [c.id, true]))); }, [ready.length]);

  const chosen = ready.filter(c => selected[c.id]).map(c => c.id);
  const allTags = useMemo(() => [...new Set(batches.flatMap(b => b.tags))], [batches]);
  const shown = batches.filter(b => (!filterTag || b.tags.includes(filterTag)) && (!filterRecipient || b.recipient_id === filterRecipient));
  const pending = requests.filter(r => r.status === 'PENDING');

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
  const acknowledge = (b: Batch) => run(b.id, async () => {
    if (!confirm(`دریافت بسته ${b.batch_number} تأیید شود؟`)) return;
    await api(`/accounting/batches/${b.id}/acknowledge`, { method: 'POST', body: JSON.stringify({ notes: 'دریافت از صندوق حسابداری' }) });
    setMessage('دریافت بسته تأیید شد.'); await reload();
  });
  const requestDeletion = (c: any) => { setReasonText(''); setAsk({ kind: 'delete', id: c.id, plate: c.tractor_plate }); };
  const decide = (r: DeletionRequest, approve: boolean) => {
    if (!approve) { setReasonText(''); setAsk({ kind: 'reject', id: r.id, plate: r.tractor_plate }); return; }
    void run(r.id, async () => {
      if (!confirm(`تریلی ${plateText(r.tractor_plate)} (${r.case_number}) با همه هزینه‌ها و اسنادش برای همیشه حذف شود؟`)) return;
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
      <p>{isAccountant ? 'تریلی‌هایی که برای شما ارسال شده‌اند، با برچسب و امکان درخواست حذف.' : singleUser ? 'تریلی‌های آماده را در یک بسته Excel + ZIP بسازید؛ همه بسته‌ها اینجا نگه‌داری می‌شوند.' : 'ارسال تریلی‌های آماده به صندوق حسابدار مربوط، با برچسب.'}</p></div>
      <button className="secondary" onClick={reload} disabled={!online}>بازخوانی</button></div>
    {message && <div className="notice" role="status"><span>{message}</span><button onClick={() => setMessage('')}>×</button></div>}
    {ask && <div className="panel">
      <div className="panel-head"><div><h2>{ask.kind === 'delete' ? `دلیل درخواست حذف تریلی ${plateText(ask.plate)}` : `دلیل رد درخواست حذف تریلی ${plateText(ask.plate)}`}</h2>
        <p>{ask.kind === 'delete' ? 'دلیل برای مدیر سیستم ثبت می‌شود.' : 'این توضیح اختیاری است و برای درخواست‌کننده نمایش داده می‌شود.'}</p></div></div>
      <label className="field"><span>دلیل</span><input autoFocus value={reasonText} maxLength={1000} onChange={e => setReasonText(e.target.value)} placeholder={ask.kind === 'delete' ? 'مثلاً: اشتباه ثبت شده است' : 'دلیل رد (اختیاری)'} /></label>
      <div className="inline-actions" style={{ marginTop: 12 }}>
        <button className="primary" disabled={busy === 'reason'} onClick={submitAsk}>{ask.kind === 'delete' ? 'ثبت درخواست حذف' : 'رد درخواست'}</button>
        <button className="secondary" disabled={busy === 'reason'} onClick={() => { setAsk(null); setReasonText(''); }}>انصراف</button>
      </div>
    </div>}

    {isAdmin && pending.length > 0 && <div className="panel"><div className="panel-head"><div><h2>درخواست‌های حذف منتظر تأیید</h2><p>با تأیید شما، تریلی و همه هزینه‌ها و اسناد آن حذف می‌شود.</p></div><b>{formatNumber(pending.length)} درخواست</b></div>
      <div className="table-wrap"><table><thead><tr><th>پلاک</th><th>شماره</th><th>درخواست‌کننده</th><th>دلیل</th><th>تاریخ</th><th>ساعت</th><th>عملیات</th></tr></thead><tbody>
        {pending.map(r => <tr key={r.id}><td><PlateView value={r.tractor_plate} /></td><td>{r.case_number}</td><td>{r.requested_by_name}</td><td>{r.reason}</td><td>{r.date_jalali}</td><td>{r.time}</td>
          <td><div className="inline-actions"><button className="small-button danger" disabled={busy === r.id} onClick={() => decide(r, true)}>تأیید و حذف</button><button className="small-button" disabled={busy === r.id} onClick={() => decide(r, false)}>رد درخواست</button></div></td></tr>)}
      </tbody></table></div></div>}

    {canSend && <div className="panel"><div className="panel-head"><div><h2>{singleUser ? 'ساخت بسته حسابداری' : 'ارسال به حسابدار'}</h2><p>{singleUser ? 'تریلی‌ها را انتخاب کنید و در صورت نیاز برچسب بگذارید.' : 'تریلی‌ها را انتخاب کنید، حسابدار گیرنده و برچسب‌ها را مشخص کنید.'}</p></div><b>{formatNumber(chosen.length)} از {formatNumber(ready.length)} انتخاب شده</b></div>
      {ready.length ? <>
        <div className="table-wrap"><table><thead><tr><th></th><th>شماره</th><th>پلاک</th><th>تعداد هزینه</th><th>جمع هزینه</th></tr></thead><tbody>
          {ready.map(c => <tr key={c.id}><td><input type="checkbox" aria-label={`انتخاب ${c.case_number}`} checked={!!selected[c.id]} onChange={e => setSelected(s => ({ ...s, [c.id]: e.target.checked }))} /></td><td>{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{formatNumber(c.expense_count ?? c.expenses?.length ?? 0)}</td><td>{formatMoney(c.total_expenses_rial || 0)}</td></tr>)}
        </tbody></table></div>
        <div className="form-grid send-form">
          {!singleUser && <label className="field"><span>حسابدار گیرنده</span><select value={recipientId} onChange={e => setRecipientId(e.target.value)}><option value="">انتخاب کنید…</option>{recipients.map(r => <option key={r.id} value={r.id}>{r.full_name}{r.user_code ? ` (${r.user_code})` : ''}</option>)}</select>
            {online && !recipients.length && <small className="field-hint">هنوز کاربری با نقش حسابداری تعریف نشده است.</small>}</label>}
          <label className="field"><span>برچسب‌ها</span><input value={tagText} onChange={e => setTagText(e.target.value)} placeholder="مثلاً: ترانزیت، آذر، فوری" /><small className="field-hint">برچسب‌ها را با ویرگول جدا کنید.</small></label>
          <label className="field wide"><span>توضیح برای حسابدار</span><input value={notes} onChange={e => setNotes(e.target.value)} maxLength={1000} /></label>
        </div>
        <button className="primary" disabled={!online || !chosen.length || !recipientId || busy === 'send'} onClick={send}>{singleUser ? 'ساخت و دریافت بسته' : 'ارسال به صندوق حسابدار'} ({formatNumber(chosen.length)})</button>
      </> : <div className="empty"><div>▧</div><b>تریلی آماده ارسال وجود ندارد</b><p>پس از آماده‌شدن پرونده برای حسابداری، اینجا نمایش داده می‌شود.</p></div>}
    </div>}

    <div className="panel"><div className="panel-head"><div><h2>{isAccountant ? 'بسته‌های دریافتی' : 'بسته‌های ارسال‌شده'}</h2><p>برای محدود کردن فهرست روی یک برچسب بزنید.</p></div>
      {!isAccountant && !singleUser && recipients.length > 0 && <select className="search" aria-label="فیلتر حسابدار" value={filterRecipient} onChange={e => setFilterRecipient(e.target.value)}><option value="">همه حسابداران</option>{recipients.map(r => <option key={r.id} value={r.id}>{r.full_name}</option>)}</select>}</div>
      {allTags.length > 0 && <div className="tag-filter"><button type="button" className={`tag-chip ${!filterTag ? 'active' : ''}`} onClick={() => setFilterTag('')}>همه</button><Tags tags={allTags} active={filterTag} onPick={t => setFilterTag(filterTag === t ? '' : t)} /></div>}
      {shown.length ? <div className="table-wrap"><table><thead><tr><th>شماره بسته</th>{!isAccountant && !singleUser && <th>گیرنده</th>}<th>فرستنده</th><th>برچسب‌ها</th><th>تعداد تریلی</th><th>تاریخ</th><th>ساعت</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>
        {shown.map(b => <tr key={b.id} className={b.status === 'DELIVERED' ? 'unread' : ''}><td className="mono">{b.batch_number}</td>{!isAccountant && !singleUser && <td>{b.recipient_name || '—'}</td>}<td>{b.sender_name || '—'}</td><td><Tags tags={b.tags} active={filterTag} onPick={t => setFilterTag(filterTag === t ? '' : t)} /></td><td>{formatNumber(b.case_count)}</td><td>{b.date_jalali}</td><td>{b.time}</td><td>{batchStatus(b.status)}</td>
          <td><div className="inline-actions"><button className="small-button" disabled={!online || busy === b.id} onClick={() => view(b)}>مشاهده تریلی‌ها</button><button className="small-button" disabled={!online || busy === b.id} onClick={() => download(b)}>دریافت ZIP</button>
            {(isAccountant || isAdmin) && b.status !== 'ACKNOWLEDGED' && <button className="small-button" disabled={!online || busy === b.id} onClick={() => acknowledge(b)}>تأیید دریافت</button>}</div></td></tr>)}
      </tbody></table></div> : <div className="empty"><div>▧</div><b>بسته‌ای برای نمایش وجود ندارد</b><p>{isAccountant ? 'هنوز چیزی برای شما ارسال نشده است.' : 'پس از ارسال، بسته‌ها اینجا دیده می‌شوند.'}</p></div>}
    </div>

    {open && <div className="panel"><div className="panel-head"><div><h2>تریلی‌های بسته <span className="mono">{open.batch_number}</span></h2><p>{open.notes || 'بدون توضیح'}</p></div><button className="secondary" onClick={() => setOpen(null)}>بستن</button></div>
      {open.cases?.length ? <div className="table-wrap"><table><thead><tr><th>شماره</th><th>پلاک</th><th>راننده</th><th>تعداد هزینه</th><th>جمع هزینه</th>{(isAccountant || (isAdmin && !singleUser)) && <th>حذف</th>}</tr></thead><tbody>
        {open.cases.map((c: any) => <tr key={c.id}><td>{c.case_number}</td><td><PlateView value={c.tractor_plate} /></td><td>{c.driver?.full_name || '—'}</td><td>{formatNumber(c.expense_count || 0)}</td><td>{formatMoney(c.total_expenses_rial || 0)}</td>
          {(isAccountant || (isAdmin && !singleUser)) && <td>{c.deletion_pending ? <span className="muted">منتظر تأیید مدیر</span> : <button className="small-button danger" disabled={busy === c.id} onClick={() => requestDeletion(c)}>درخواست حذف</button>}</td>}</tr>)}
      </tbody></table></div> : <div className="empty"><div>▧</div><b>تریلی‌ای در این بسته باقی نمانده است</b><p>تریلی‌های این بسته حذف شده‌اند.</p></div>}
    </div>}

    {(isAdmin || isAccountant) && requests.length > 0 && <div className="panel"><div className="panel-head"><div><h2>سابقه درخواست‌های حذف</h2><p>{isAccountant ? 'درخواست‌های شما و نتیجه بررسی مدیر.' : 'همه درخواست‌ها و نتیجه آن‌ها.'}</p></div></div>
      <div className="table-wrap"><table><thead><tr><th>پلاک</th><th>شماره</th>{isAdmin && <th>درخواست‌کننده</th>}<th>دلیل</th><th>تاریخ</th><th>وضعیت</th><th>توضیح مدیر</th></tr></thead><tbody>
        {requests.map(r => <tr key={r.id}><td><PlateView value={r.tractor_plate} /></td><td>{r.case_number}</td>{isAdmin && <td>{r.requested_by_name}</td>}<td>{r.reason}</td><td>{r.date_jalali} {r.time}</td><td>{requestStatus[r.status]}</td><td>{r.decision_note || '—'}</td></tr>)}
      </tbody></table></div></div>}
  </section>;
}
