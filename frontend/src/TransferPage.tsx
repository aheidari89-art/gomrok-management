import { useEffect, useState } from 'react';
import { api, hasToken, serverReachable } from './services/api';
import { formatJalaliDateTime } from './services/date';
import { formatNumber } from './services/number';
import { tr } from './services/labels';

type TransferBatch = {
  id: string; batch_number: string; sender_name?: string; recipient_name?: string; case_count: number;
  acknowledged_at?: string; acknowledged_by_name?: string;
  transferred_at?: string; transferred_by_name?: string;
  pc_acknowledged_at?: string; pc_acknowledged_by_name?: string;
};

const canSendToPc = (role?: string) => ['ACCOUNTING', 'OPERATIONS_MANAGER', 'ADMIN'].includes(role || '');
const stamp = (iso?: string, name?: string) => iso ? `${formatJalaliDateTime(iso)}${name ? ` · ${name}` : ''}` : '—';

/** Daily data transfer: new phone cases, and delivery status of acknowledged accounting batches. */
export default function TransferPage({ user, onNotice, passphrase, setPassphrase, busy, onSendDevicePackage, canSection }: any) {
  const show = (key: string) => canSection?.('transfer', key) ?? true;
  const [batches, setBatches] = useState<TransferBatch[]>([]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [working, setWorking] = useState(false);
  const online = hasToken() && serverReachable();
  const canSend = canSendToPc(user?.role);
  const canResend = user?.role === 'OPERATIONS_MANAGER';
  const chosen = batches.filter(b => selected[b.id]).map(b => b.id);
  const chosenHasSent = batches.some(b => selected[b.id] && b.transferred_at);

  async function reload() {
    if (!online || !canSend) return;
    try { setBatches(await api<TransferBatch[]>('/transfer/batches')); }
    catch (error: any) { onNotice(error.message); }
  }
  useEffect(() => { void reload(); }, [user?.id]);

  async function deliver(resend: boolean) {
    if (!chosen.length) return;
    if (resend && !confirm('بسته‌های انتخاب‌شده قبلاً تحویل رایانه شده‌اند. ارسال مجدد انجام شود؟')) return;
    setWorking(true);
    try {
      await api('/transfer/batches/send', { method: 'POST', body: JSON.stringify({ batch_ids: chosen, resend }) });
      onNotice(`وضعیت تحویل ${formatNumber(chosen.length)} بسته به رایانه ثبت شد${resend ? ' (ارسال مجدد)' : ''}.`);
      setSelected({});
      await reload();
    } catch (error: any) { onNotice(error.message || 'ثبت تحویل بسته‌ها ناموفق بود.'); }
    finally { setWorking(false); }
  }

  return <section className="content">
    <div className="page-title"><div><h1>ارسال اطلاعات روزانه</h1><p>{tr("پرونده‌های جدید گوشی را به رایانه بفرستید و وضعیت تحویل بسته‌های حسابداری را ثبت کنید.")}</p></div></div>

    {canResend && <div className="panel"><div className="warning">
      {tr("پیام به مدیر عملیات: پرونده‌های بسته‌های حسابداری باید اطلاعات کامل خودرو، صاحب کالا، حساب بانکی و شماره حساب پرداخت‌شده، ثبت‌کننده و تأییدکننده را داشته باشند. پس از تحویل، تغییر این پرونده‌ها فقط با مجوز مدیر عملیات ممکن است و دیگران فقط مطالعه می‌کنند.")}
    </div></div>}

    {canSend && show('receive') && <div className="panel">
      <div className="panel-head"><div><h2>بسته‌های دریافتی تأییدشده صندوق حسابداری</h2>
        <p>{user?.role === 'ACCOUNTING' ? 'بسته‌های صندوق حسابداری شما که دریافتشان تأیید شده است.' : 'بسته‌های تأییدشده حسابداران برای تحویل به رایانه.'}</p></div>
        <button className="secondary" onClick={reload} disabled={!online}>بازخوانی</button></div>
      {batches.length ? <div className="table-wrap"><table><thead><tr>
        <th></th><th>شماره بسته</th><th>فرستنده</th><th>حسابدار</th><th>{tr("تعداد تریلی")}</th><th>تأیید صندوق حسابداری</th><th>تحویل به رایانه</th><th>دریافت رایانه</th>
      </tr></thead><tbody>{batches.map(b => <tr key={b.id}>
        <td><input type="checkbox" aria-label={`انتخاب بسته ${b.batch_number}`} checked={!!selected[b.id]} onChange={e => setSelected(old => ({ ...old, [b.id]: e.target.checked }))} /></td>
        <td className="mono">{b.batch_number}</td><td>{b.sender_name || '—'}</td><td>{b.recipient_name || '—'}</td><td>{formatNumber(b.case_count)}</td>
        <td>{stamp(b.acknowledged_at, b.acknowledged_by_name)}</td>
        <td>{b.transferred_at ? stamp(b.transferred_at, b.transferred_by_name) : 'تحویل نشده'}</td>
        <td>{stamp(b.pc_acknowledged_at, b.pc_acknowledged_by_name)}</td>
      </tr>)}</tbody></table></div> : <p className="muted">بسته تأییدشده‌ای برای تحویل وجود ندارد.</p>}
      <div className="inline-actions" style={{ marginTop: 10 }}>
        <button className="primary" disabled={!online || !chosen.length || working || (chosenHasSent && !canResend)} onClick={() => deliver(false)}>{working ? 'در حال ثبت…' : `تحویل به رایانه (${formatNumber(chosen.length)})`}</button>
        {canResend && <button className="secondary" disabled={!online || !chosen.length || working} onClick={() => deliver(true)}>ارسال مجدد</button>}
      </div>
      {!canResend && <p className="muted">{chosenHasSent ? 'بسته‌های انتخاب‌شده قبلاً تحویل رایانه شده‌اند. ' : ''}ارسال مجدد اطلاعات فقط با مجوز مدیر عملیات امکان‌پذیر است.</p>}
      <div className="field-hint">کاربر رایانه فایل ZIP و Excel بسته را از صندوق حسابداری دریافت می‌کند و دریافت آن را همان‌جا تأیید می‌کند.</div>
    </div>}

    {show('send') && <div className="panel"><h2>ساخت بسته انتقال برای رایانه</h2>
      <p className="muted">اطلاعات در یک فایل رمزگذاری‌شده با AES-GCM آماده می‌شود. فایل را با اینترنت یا به‌صورت آفلاین به رایانه منتقل کنید. رمز را جداگانه و از مسیر امن به کاربر رایانه بدهید.</p>
      <label className="field"><span>رمز مشترک بسته (حداقل ۱۲ نویسه)</span><input type="password" value={passphrase} onChange={e => setPassphrase(e.target.value)} autoComplete="new-password" /></label>
      <button className="primary" disabled={busy} onClick={onSendDevicePackage}>{busy ? 'در حال آماده‌سازی…' : 'ساخت فایل و ارسال اطلاعات'}</button>
      <div className="warning">{tr("فقط پرونده‌های جدیدِ ارسال‌نشده به همراه راننده، صاحب بار، هزینه‌ها و اسناد وابسته بسته‌بندی می‌شوند. فایل اصلی روی گوشی حذف نمی‌شود.")}</div>
    </div>}
  </section>;
}
