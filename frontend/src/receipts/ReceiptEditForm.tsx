import type { Bank, Receipt } from '../types';
import { ReceiptFields } from './ReceiptFields';
import { receiptFields, type ReceiptPayload } from './receiptPayload';
import { tr } from '../services/labels';

type Props = {
  receipt: Receipt;
  banks: Bank[];
  saving: boolean;
  onSubmit: (payload: ReceiptPayload) => void;
  onCancel: () => void;
};

/** Edit form for a saved receipt; it starts with the saved values. */
export function ReceiptEditForm({ receipt, banks, saving, onSubmit, onCancel }: Props) {
  function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    try { onSubmit(receiptFields(new FormData(e.currentTarget))); }
    catch (err: any) { alert(tr(err.message)); }
  }
  return <form className="panel form-panel" onSubmit={submit}><h2>{tr("ویرایش واریزی")}</h2>
    <ReceiptFields banks={banks} receipt={receipt}/>
    <div className="inline-actions"><button className="primary" type="submit" disabled={saving}>ذخیره تغییرات</button><button className="secondary" type="button" onClick={onCancel}>انصراف</button></div>
  </form>;
}
