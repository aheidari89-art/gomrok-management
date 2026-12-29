import { useEffect, useMemo, useState } from 'react';
import { v4 as uuid } from 'uuid';
import { addQueue, allQueue, getAllImports, getAllLocal, putImport, putLocal } from './offline/db';
import { syncPending } from './offline/sync';
import { hasToken } from './services/api';
import { formatMoney, formatNumber, formatAmountInput, parseAmount } from './services/number';
import { tr } from './services/labels';

const money = (n: number) => formatMoney(n);
const statusLabel: Record<string,string> = { PENDING_REVIEW:'در انتظار بررسی', APPROVAL_QUEUED:'در صف ثبت نهایی', APPROVED:'ثبت نهایی شد', REJECTED:'رد شده' };

export default function ImportReviewPage({ user, online, onNotice }: { user:any; online:boolean; onNotice:(s:string)=>void }) {
  const [items,setItems] = useState<any[]>([]);
  const [selected,setSelected] = useState<string[]>([]);
  const [busy,setBusy] = useState(false);
  const [editing,setEditing] = useState<string>('');
  const [error,setError] = useState('');
  const [transferPassphrase,setTransferPassphrase] = useState('');
  const canApprove = ['ADMIN','OPERATIONS_MANAGER'].includes(user?.role);
  async function refresh() { const all = await getAllImports(); setItems(all.sort((a:any,b:any)=>b.imported_at.localeCompare(a.imported_at))); }
  useEffect(()=>{ refresh(); },[]);
  const pending = useMemo(()=>items.filter(x=>x.status==='PENDING_REVIEW'),[items]);

  async function importFile(file?: File) {
    if (!file) return; setError('');
    try {
      if (file.size > 50*1024*1024) throw new Error('حداکثر حجم بسته ۵۰ مگابایت است.');
      const raw = JSON.parse(await file.text());
      const { stageDevicePackage, decryptDevicePackage } = await import('./transfer/device-package');
      if(raw?.format!=='GOMROK_ENCRYPTED_PACKAGE') throw new Error('فایل باید بسته رمزگذاری‌شده با پسوند .gtruck باشد.');
      const pkg=await decryptDevicePackage(raw,transferPassphrase);
      const result = await stageDevicePackage(pkg);
      await refresh(); onNotice(`${result.staged} پرونده وارد صف بررسی شد؛ هنوز هیچ‌کدام در دیتای اصلی ثبت نشده‌اند.`);
    } catch(e:any) { setError(e.message || 'خواندن بسته ناموفق بود.'); }
  }
  async function persistItem(next:any) { setItems(old=>old.map(x=>x.id===next.id?next:x)); await putImport(next); }
  async function updateItem(item:any, patch:any) { const next={...item,case_record:{...item.case_record,...patch}}; await persistItem(next); }
  async function reject(item:any) {
    await putImport({...item,status:'REJECTED',review_note:'رد توسط کاربر رایانه',reviewed_by:user.id,reviewed_at:new Date().toISOString()});
    await refresh(); onNotice('پرونده رد شد و وارد دیتای اصلی نشد.');
  }
  async function approve(item:any) {
    if (!canApprove) throw new Error('فقط مدیر سیستم یا مدیر عملیات مجاز به تأیید نهایی است.');
    if (!online || !hasToken()) throw new Error('برای ثبت نهایی در دیتابیس مرکزی، اتصال به سرور و ورود معتبر لازم است.');
    const c=item.case_record;
    const currentCases=await getAllLocal('cases');
    const existing=currentCases.find((x:any)=>x.id===c.id);
    const localCategories=await getAllLocal('categories');
    for (const e of item.expense_records||[]) {
      if (!e.category_id) throw new Error('یکی از هزینه‌ها دسته‌بندی ندارد.');
      if (!localCategories.some((cat:any)=>cat.id===e.category_id)) throw new Error(`دسته هزینه ${e.category_name||e.category_id} در رایانه تعریف نشده است؛ ابتدا دسته را همسان‌سازی کنید.`);
      if (!Number.isSafeInteger(Number(e.amount_rial)) || Number(e.amount_rial)<0) throw new Error('مبلغ یکی از هزینه‌ها نامعتبر است.');
    }
    let driver=item.driver_record; let owner=item.owner_record;
    if (driver?.id) {
      const localDriver=(await getAllLocal('drivers')).find((x:any)=>x.id===driver.id);
      const d={id:driver.id,full_name:driver.full_name,mobile:driver.mobile||null,national_code:driver.national_code||null,notes:driver.notes||null};
      if (!localDriver) { await putLocal('drivers',d); await addQueue('CREATE_DRIVER',d,user.id); }
      else if (localDriver.full_name!==d.full_name || localDriver.mobile!==d.mobile || localDriver.national_code!==d.national_code || localDriver.notes!==d.notes) {
        await putLocal('drivers',d); await addQueue('UPDATE_DRIVER',{id:d.id,payload:{full_name:d.full_name,mobile:d.mobile,national_code:d.national_code,notes:d.notes}},user.id);
      }
    }
    if (owner?.id) {
      const localOwner=(await getAllLocal('owners')).find((x:any)=>x.id===owner.id);
      const o={id:owner.id,name:owner.name,mobile:owner.mobile||null,economic_code:owner.economic_code||null,national_id:owner.national_id||null,notes:owner.notes||null};
      if (!localOwner) { await putLocal('owners',o); await addQueue('CREATE_OWNER',o,user.id); }
      else if (localOwner.name!==o.name || localOwner.mobile!==o.mobile || localOwner.economic_code!==o.economic_code || localOwner.national_id!==o.national_id || localOwner.notes!==o.notes) {
        await putLocal('owners',o); await addQueue('UPDATE_OWNER',{id:o.id,payload:{name:o.name,mobile:o.mobile,economic_code:o.economic_code,national_id:o.national_id,notes:o.notes}},user.id);
      }
    }
    const caseBody={id:c.id,tractor_plate:c.tractor_plate,driver_id:driver?.id||c.driver_id||null,cargo_owner_id:owner?.id||c.cargo_owner_id||null,
      entry_at:c.entry_at,declaration_number:c.declaration_number||null,cargo_description:c.cargo_description||null,notes:c.notes||null};
    if (existing) {
      const payload={version:existing.version,tractor_plate:caseBody.tractor_plate,driver_id:caseBody.driver_id,cargo_owner_id:caseBody.cargo_owner_id,
        ...(caseBody.entry_at?{entry_at:caseBody.entry_at}:{}),declaration_number:caseBody.declaration_number,cargo_description:caseBody.cargo_description,notes:caseBody.notes};
      await putLocal('cases',{...existing,...payload,sync_status:'PENDING'});
      await addQueue('UPDATE_CASE',{id:c.id,payload},user.id);
    } else {
      const local={...caseBody,case_number:c.case_number||`وارداتی-${c.id.slice(0,8)}`,status:'OPEN',version:1,created_by:user.id,
        driver:driver||undefined,cargo_owner:owner||undefined,expenses:[],attachment_count:0,sync_status:'PENDING'};
      await putLocal('cases',local); await addQueue('CREATE_CASE',caseBody,user.id);
    }
    for (const e of item.expense_records||[]) {
      const clientUuid=e.client_uuid||uuid();
      const localExpenseId=`local-${clientUuid}`;
      const body={client_uuid:clientUuid,local_expense_id:localExpenseId,truck_case_id:c.id,category_id:e.category_id,
        amount_rial:Number(e.amount_rial||0),occurred_at:e.occurred_at||c.entry_at,description:e.description||null};
      const category=localCategories.find((cat:any)=>cat.id===e.category_id);
      const exp={id:localExpenseId,...body,category_name:e.category_name||category?.name||'',expense_type:category?.expense_type||e.expense_type||e.expense_type_snapshot||'VARIABLE',sync_status:'PENDING'};
      await putLocal('expenses',exp); await addQueue('CREATE_EXPENSE',body,user.id);
    }
    for (const a of item.attachment_records||[]) if (a.blob instanceof Blob) {
      const attachmentId=a.id||uuid(); const draft={id:attachmentId,case_id:c.id,truck_case_id:c.id,expense_id:a.expense_id||null,filename:a.filename||'attachment',blob:a.blob,sync_status:'PENDING'};
      await putLocal('attachments',draft); await addQueue('UPLOAD_ATTACHMENT',{local_attachment_id:attachmentId,case_id:c.id,expense_id:a.expense_id||null,filename:draft.filename,blob:a.blob},user.id);
    }
    await putImport({...item,status:'APPROVAL_QUEUED',approved_by:user.id,approved_at:new Date().toISOString()});
    const result=await syncPending(user.id);
    const remaining=(await allQueue()).some((q:any)=>q.owner_user_id===user.id && (q.body?.id===c.id || q.body?.truck_case_id===c.id || q.body?.case_id===c.id));
    if (result.failed===0 && !remaining) await putImport({...item,status:'APPROVED',approved_by:user.id,approved_at:new Date().toISOString()});
    await refresh();
    if (result.failed || remaining) onNotice('تأیید پذیرفته شد اما بخشی از عملیات هنوز در صف ثبت نهایی است؛ با «تلاش مجدد» ادامه دهید.');
    else onNotice('پرونده و اطلاعات وابسته در دیتابیس اصلی ثبت شد.');
  }
  async function approveSelected() {
    if (!selected.length) return; setBusy(true); setError('');
    try { for (const id of selected) { const item=items.find(x=>x.id===id); if(item?.status==='PENDING_REVIEW') await approve(item); } setSelected([]); }
    catch(e:any){setError(e.message||'تأیید گروهی کامل نشد.');}
    finally{setBusy(false);}
  }
  async function retry(item:any) {
    if (!online || !hasToken()) {setError('برای ثبت نهایی اتصال به سرور لازم است.');return;}
    setBusy(true); try { const r=await syncPending(user.id); const c=item.case_record; const remaining=(await allQueue()).some((q:any)=>q.owner_user_id===user.id && (q.body?.id===c.id || q.body?.truck_case_id===c.id || q.body?.case_id===c.id)); if(!r.failed&&!remaining){await putImport({...item,status:'APPROVED'});onNotice('ارسال عملیات باقی‌مانده تکمیل شد.');} await refresh(); } catch(e:any){setError(e.message);} finally{setBusy(false);}
  }
  return <section className="content">
    <div className="page-title"><div><h1>دریافت و بررسی اطلاعات گوشی</h1><p>{tr("پرونده‌ها ابتدا در صف بررسی قرار می‌گیرند و فقط با تأیید شما به دیتای اصلی افزوده می‌شوند.")}</p></div></div>
    <div className="panel">
      <div className="panel-head"><div><h2>وارد کردن بسته انتقال</h2><p>فایل رمزگذاری‌شده گوشی با پسوند .gtruck را انتخاب کنید.</p></div></div>
      <label className="field"><span>رمز مشترک بسته</span><input type="password" value={transferPassphrase} onChange={e=>setTransferPassphrase(e.target.value)} autoComplete="off" /></label><label className="primary" style={{display:'inline-block'}}>انتخاب فایل برای Import<input type="file" accept=".gtruck,application/json" hidden onChange={e=>importFile(e.target.files?.[0])}/></label>
      <div className="warning">Import فقط پیش‌نمایش ایجاد می‌کند؛ هیچ اطلاعاتی قبل از تأیید نهایی وارد دیتابیس اصلی نمی‌شود. نسخه تأییدشده به گوشی برگردانده نخواهد شد.</div>
    </div>
    {error&&<div className="error">{error}</div>}
    <div className="panel">
      <div className="panel-head"><div><h2>{tr("صف بررسی پرونده‌ها")}</h2><p>{formatNumber(pending.length)} {tr("پرونده در انتظار بررسی؛ امکان تأیید تکی یا گروهی")}</p></div><button className="primary" disabled={!canApprove||!online||!selected.length||busy} onClick={approveSelected}>تأیید نهایی {formatNumber(selected.length)} {tr("پرونده انتخاب‌شده")}</button></div>
      {items.length===0?<div className="empty"><b>هنوز بسته‌ای وارد نشده است</b><p>{tr("پس از انتخاب فایل گوشی، پیش‌نمایش پرونده‌ها در این قسمت ظاهر می‌شود.")}</p></div>:
      <div className="table-wrap"><table><thead><tr><th><input type="checkbox" checked={pending.length>0&&selected.length===pending.length} onChange={e=>setSelected(e.target.checked?pending.map(x=>x.id):[])}/></th><th>پلاک کشنده</th><th>{tr("راننده")}</th><th>تاریخ ورود</th><th>{tr("هزینه‌ها")}</th><th>تصاویر/اسناد</th><th>وضعیت</th><th>عملیات</th></tr></thead><tbody>{items.map(item=>{const c=item.case_record;const total=(item.expense_records||[]).reduce((n:number,e:any)=>n+Number(e.amount_rial||0),0);return <tr key={item.id}>
        <td><input type="checkbox" disabled={item.status!=='PENDING_REVIEW'} checked={selected.includes(item.id)} onChange={e=>setSelected(old=>e.target.checked?[...old,item.id]:old.filter(x=>x!==item.id))}/></td>
        <td><input aria-label="پلاک کشنده" value={c.tractor_plate||''} disabled={item.status!=='PENDING_REVIEW'} onChange={e=>updateItem(item,{tractor_plate:e.target.value})} style={{width:115}}/></td>
        <td>{item.driver_record?.full_name||'—'}</td><td>{c.entry_at?new Date(c.entry_at).toLocaleString('fa-IR'):'—'}</td><td>{money(total)}</td><td>{formatNumber((item.attachment_records||[]).length)} فایل</td><td><span className="status">{statusLabel[item.status]||item.status}</span></td>
        <td><button className="small-button" onClick={()=>setEditing(editing===item.id?'':item.id)}>بررسی/اصلاح</button>{item.status==='PENDING_REVIEW'&&<><button className="small-button" disabled={!canApprove||!online||busy} onClick={async()=>{setBusy(true);try{await approve(item)}catch(e:any){setError(e.message)}finally{setBusy(false)}}}>تأیید</button><button className="small-button" onClick={()=>reject(item)}>رد</button></>}{item.status==='APPROVAL_QUEUED'&&<button className="small-button" disabled={!online||busy} onClick={()=>retry(item)}>تلاش مجدد</button>}</td>
      </tr>})}</tbody></table></div>}
      {items.filter(x=>x.id===editing).map(item=><div className="details-panel panel" key={item.id}><div className="panel-head"><h2>اصلاح اطلاعات پیش از تأیید</h2><button className="text-button" onClick={()=>setEditing('')}>بستن</button></div>
        <div className="form-grid"><label className="field"><span>{tr("شماره اظهارنامه")}</span><input value={item.case_record.declaration_number||''} onChange={e=>updateItem(item,{declaration_number:e.target.value})}/></label><label className="field"><span>شرح بار</span><input value={item.case_record.cargo_description||''} onChange={e=>updateItem(item,{cargo_description:e.target.value})}/></label><label className="field wide"><span>توضیحات</span><textarea value={item.case_record.notes||''} onChange={e=>updateItem(item,{notes:e.target.value})}/></label></div>
        {item.driver_record&&<label className="field"><span>{tr("نام راننده")}</span><input value={item.driver_record.full_name||''} onChange={e=>persistItem({...item,driver_record:{...item.driver_record,full_name:e.target.value}})}/></label>}
        {item.owner_record&&<label className="field"><span>{tr("نام صاحب بار")}</span><input value={item.owner_record.name||''} onChange={e=>persistItem({...item,owner_record:{...item.owner_record,name:e.target.value}})}/></label>}
        <div className="subhead"><h3>{tr("هزینه‌های پرونده")}</h3><span>{formatNumber((item.expense_records||[]).length)} ردیف</span></div>
        {(item.expense_records||[]).map((expense:any,index:number)=><div className="form-grid" key={expense.id||index}><label className="field"><span>{tr("شرح هزینه")}</span><input value={expense.description||expense.category_name||''} onChange={e=>{const list=[...item.expense_records];list[index]={...expense,description:e.target.value};persistItem({...item,expense_records:list})}}/></label><label className="field"><span>مبلغ (ریال)</span><input type="text" inputMode="numeric" dir="ltr" value={formatAmountInput(String(expense.amount_rial||0))} onChange={e=>{const list=[...item.expense_records];const n=parseAmount(e.target.value);list[index]={...expense,amount_rial:Number.isSafeInteger(n)?n:0};persistItem({...item,expense_records:list})}}/></label></div>)}
        <div className="subhead"><h3>اسناد پیوست</h3><span>{formatNumber((item.attachment_records||[]).length)} سند</span></div><div className="doc-list">{(item.attachment_records||[]).map((a:any)=><div className="doc-item" key={a.id}><span>▧</span>{a.filename}<small>{a.blob?.size?Math.round(a.blob.size/1024)+' KB':'بدون تصویر محلی'}</small>{a.blob&&<a href={URL.createObjectURL(a.blob)} target="_blank" rel="noreferrer">مشاهده سند</a>}</div>)}</div>
      </div>)}
    </div>
    {!online&&<div className="warning">در حالت آفلاین امکان Import و بررسی وجود دارد؛ ثبت نهایی در دیتابیس مرکزی پس از اتصال مجدد انجام می‌شود.</div>}
  </section>;
}
