import { useState } from 'react';
import { formatAmountInput } from '../services/number';
import { tr } from '../services/labels';

/** Label wrapper used by every form. */
export function Field({ label, children, wide }: any) { return <label className={`field ${wide?'wide':''}`}><span>{tr(String(label || ''))}</span>{children}</label>; }

/** Amount box that groups digits in threes with a comma while typing (e.g. 1,500,000). */
export function AmountInput({ name, fixedValue, initial, placeholder, required }: { name: string; fixedValue?: number; initial?: number | null; placeholder?: string; required?: boolean }) {
  const [text, setText] = useState(initial != null ? formatAmountInput(String(initial)) : '');
  const readOnly = fixedValue !== undefined;
  const shown = readOnly ? formatAmountInput(String(fixedValue)) : text;
  return <input name={name} type="text" inputMode="numeric" dir="ltr" autoComplete="off" required={required} readOnly={readOnly} value={shown}
    onChange={e => { if (!readOnly) setText(formatAmountInput(e.target.value)); }} placeholder={placeholder} />;
}
