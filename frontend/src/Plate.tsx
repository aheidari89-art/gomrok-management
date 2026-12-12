import { useState } from 'react';
import { PLATE_LETTERS, iranPlateToString, normalizeTransitPlate, parseIranPlate } from './services/plate';
import { normalizeDigits } from './services/date';

/** Shows a plate in a fixed left-to-right layout, so Persian letters never shuffle the order. */
export function PlateView({ value }: { value: string }) {
  const p = parseIranPlate(value);
  if (!p) return <bdi dir="ltr" className="plate-latin">{value || '—'}</bdi>;
  return <span className="plate-box" dir="ltr"><span className="plate-iran"><small>ایران</small>{p.code}</span><span>{p.middle}</span><span className="plate-letter">{p.letter}</span><span>{p.left}</span></span>;
}

/** Plate entry: Iranian plates in separate boxes (Persian letter from a list); transit plates as Latin text. */
export function PlateInput({ name, initial = '' }: { name: string; initial?: string }) {
  // Editing an existing case starts from its stored plate; anything unreadable is kept as typed so nothing is lost.
  const parsed = parseIranPlate(initial);
  const [kind, setKind] = useState<'IR' | 'TRANSIT'>(!parsed && initial ? 'TRANSIT' : 'IR');
  const [left, setLeft] = useState(parsed?.left || ''); const [letter, setLetter] = useState(parsed?.letter || 'ب');
  const [middle, setMiddle] = useState(parsed?.middle || ''); const [code, setCode] = useState(parsed?.code || '');
  const [transit, setTransit] = useState(parsed ? '' : initial);
  const digitsOnly = (v: string, n: number) => normalizeDigits(v).replace(/\D/g, '').slice(0, n);
  const complete = left.length === 2 && middle.length === 3 && code.length === 2;
  const value = kind === 'IR' ? (complete ? iranPlateToString({ left, letter, middle, code }) : '') : transit.trim();
  return <div className="plate-input">
    <div className="plate-kind">
      <label className="check"><input type="radio" checked={kind==='IR'} onChange={()=>setKind('IR')} /> پلاک ایرانی (فارسی)</label>
      <label className="check"><input type="radio" checked={kind==='TRANSIT'} onChange={()=>setKind('TRANSIT')} /> پلاک ترانزیت / خارجی (لاتین)</label>
    </div>
    {kind === 'IR' ? <div className="plate-boxes" dir="ltr">
      <input aria-label="دو رقم اول" inputMode="numeric" value={left} onChange={e=>setLeft(digitsOnly(e.target.value,2))} placeholder="12" className="w2" />
      <select aria-label="حرف پلاک" value={letter} onChange={e=>setLetter(e.target.value)} dir="rtl">{PLATE_LETTERS.map(l=><option key={l} value={l}>{l}</option>)}</select>
      <input aria-label="سه رقم" inputMode="numeric" value={middle} onChange={e=>setMiddle(digitsOnly(e.target.value,3))} placeholder="345" className="w3" />
      <span className="plate-sep">ایران</span>
      <input aria-label="کد ایران" inputMode="numeric" value={code} onChange={e=>setCode(digitsOnly(e.target.value,2))} placeholder="67" className="w2" />
    </div> : <input aria-label="پلاک لاتین" dir="ltr" value={transit} onChange={e=>setTransit(normalizeTransitPlate(e.target.value))} placeholder="AB 1234 TR" />}
    {/* The visible boxes are not submitted; this field carries the standard plate text. */}
    <input type="text" name={name} value={value} required readOnly tabIndex={-1} className="plate-hidden"
      onInvalid={e=>(e.target as HTMLInputElement).setCustomValidity(kind==='IR'?'پلاک را کامل وارد کنید: ۲ رقم، حرف، ۳ رقم و کد ایران.':'پلاک لاتین را وارد کنید.')}
      onInput={e=>(e.target as HTMLInputElement).setCustomValidity('')} />
    {value && <small className="field-hint">پلاک ثبت‌شده: <PlateView value={value} /></small>}
  </div>;
}
