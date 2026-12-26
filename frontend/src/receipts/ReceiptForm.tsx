import { Field } from '../components/Fields';
import { plateText } from '../services/plate';
import type { Bank, TruckCase } from '../types';
import { ReceiptFields } from './ReceiptFields';
import { receiptFields, type ReceiptPayload } from './receiptPayload';
import { tr } from '../services/labels';

type Props = {
  cases: TruckCase[];
  banks: Bank[];
  caseId: string;
  onCaseChange: (id: string) => void;
  saving: boolean;
  onSubmit: (payload: ReceiptPayload) => void;
};

/** Create form for a receipt: rial amount, optional dollar amount and exchange rate. */
export function ReceiptForm({ cases, banks, caseId, onCaseChange, saving, onSubmit }: Props) {
  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try { onSubmit(receiptFields(new FormData(e.currentTarget))); }
    catch (err: any) { alert(tr(err.message)); }
  }
  return <form className="panel form-panel" onSubmit={submit}>
    <div className="form-grid"><Field label={tr("پرونده *")}><select name="truck_case_id" value={caseId} onChange={e=>onCaseChange(e.target.value)} required><option value="">{tr("انتخاب پرونده")}</option>{cases.filter(c=>!['EXPORTED','CLOSED'].includes(c.status)).map(c=><option key={c.id} value={c.id}>{c.case_number} — پلاک {plateText(c.tractor_plate)}</option>)}</select></Field></div>
    <ReceiptFields banks={banks}/>
    <div className="form-footer"><span className="muted">مبلغ فقط به ریال و بدون اعشار ثبت می‌شود.</span><button className="primary" type="submit" disabled={saving||!caseId}>{tr(saving?'در حال ثبت…':'ثبت واریزی')}</button></div>
    {!banks.length && <div className="warning">{tr("حساب بانکی تعریف نشده است. برای انتخاب حساب، نخست از بخش «حساب‌ها و صورتحساب» حساب بسازید.")}</div>}
  </form>;
}
