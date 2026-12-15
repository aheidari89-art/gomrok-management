import { useEffect, useRef, useState } from 'react';
import { toGregorian, isValidJalaaliDate, jalaaliMonthLength } from 'jalaali-js';
import { formatJalaliDate, normalizeDigits } from '../services/date';

const MONTHS = ['فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند'];
const WEEKDAYS = ['ش','ی','د','س','چ','پ','ج'];

type JDate = { jy: number; jm: number; jd: number };

function parseJalali(text: string): JDate | null {
  const m = /^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$/.exec(normalizeDigits(text).trim());
  if (!m) return null;
  const jy = Number(m[1]), jm = Number(m[2]), jd = Number(m[3]);
  return isValidJalaaliDate(jy, jm, jd) ? { jy, jm, jd } : null;
}

function todayJalali(): JDate {
  return parseJalali(formatJalaliDate()) || { jy: 1404, jm: 1, jd: 1 };
}

function faDigits(value: string | number) {
  return String(value).replace(/\d/g, d => '۰۱۲۳۴۵۶۷۸۹'[Number(d)]);
}

function toText(j: JDate) {
  return `${j.jy}/${String(j.jm).padStart(2, '0')}/${String(j.jd).padStart(2, '0')}`;
}

type Props = {
  name?: string;
  defaultValue?: string;
  value?: string;
  onChange?: (value: string) => void;
  required?: boolean;
  placeholder?: string;
};

/** Jalali date box with a Persian calendar popup. It works inside a form (name) or as a controlled input (value/onChange). */
export function JalaliDateInput({ name, defaultValue = '', value, onChange, required, placeholder = '۱۴۰۵/۰۸/۱۷' }: Props) {
  const [text, setText] = useState(defaultValue);
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<{ jy: number; jm: number }>(() => parseJalali(value ?? defaultValue) || todayJalali());
  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const shown = value !== undefined ? value : text;
  const today = todayJalali();
  const selected = parseJalali(shown);

  useEffect(() => {
    const form = inputRef.current?.form;
    if (!form) return;
    const onReset = () => { if (value === undefined) setText(defaultValue); setOpen(false); };
    form.addEventListener('reset', onReset);
    return () => form.removeEventListener('reset', onReset);
  }, [defaultValue, value]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  function update(next: string) {
    if (value === undefined) setText(next);
    onChange?.(next);
    if (open) {
      const parsed = parseJalali(next);
      if (parsed) setView({ jy: parsed.jy, jm: parsed.jm });
    }
  }

  function toggleCalendar() {
    if (!open) {
      const basis = selected || today;
      setView({ jy: basis.jy, jm: basis.jm });
    }
    setOpen(o => !o);
  }

  function shiftMonth(delta: number) {
    const index = view.jy * 12 + (view.jm - 1) + delta;
    setView({ jy: Math.floor(index / 12), jm: (index % 12 + 12) % 12 + 1 });
  }

  function pick(jy: number, jm: number, jd: number) {
    update(toText({ jy, jm, jd }));
    setOpen(false);
  }

  const length = jalaaliMonthLength(view.jy, view.jm);
  const first = toGregorian(view.jy, view.jm, 1);
  const offset = (new Date(first.gy, first.gm - 1, first.gd).getDay() + 1) % 7;
  const days: (number | null)[] = [...Array.from({ length: offset }, () => null), ...Array.from({ length }, (_, i) => i + 1)];

  return <div className="jalali-field" ref={rootRef} onKeyDown={e => { if (e.key === 'Escape') setOpen(false); }}>
    <input ref={inputRef} name={name} dir="ltr" required={required} placeholder={placeholder} autoComplete="off"
      value={shown} onChange={e => update(e.target.value)} />
    <button type="button" className="jalali-toggle" onClick={toggleCalendar} aria-label="انتخاب از تقویم شمسی" title="تقویم شمسی" aria-expanded={open}>📅</button>
    {open && <div className="jalali-pop" role="dialog" aria-label="تقویم شمسی">
      <div className="jalali-head">
        <button type="button" onClick={() => shiftMonth(-12)} title="سال قبل" aria-label="سال قبل">«</button>
        <button type="button" onClick={() => shiftMonth(-1)} title="ماه قبل" aria-label="ماه قبل">‹</button>
        <b>{MONTHS[view.jm - 1]} {faDigits(view.jy)}</b>
        <button type="button" onClick={() => shiftMonth(1)} title="ماه بعد" aria-label="ماه بعد">›</button>
        <button type="button" onClick={() => shiftMonth(12)} title="سال بعد" aria-label="سال بعد">»</button>
      </div>
      <div className="jalali-grid jalali-week">{WEEKDAYS.map(w => <span key={w}>{w}</span>)}</div>
      <div className="jalali-grid">
        {days.map((day, i) => day === null ? <span key={`e${i}`} /> : <button type="button" key={day}
          className={`jalali-day${selected && selected.jy === view.jy && selected.jm === view.jm && selected.jd === day ? ' selected' : ''}${today.jy === view.jy && today.jm === view.jm && today.jd === day ? ' today' : ''}`}
          onClick={() => pick(view.jy, view.jm, day)}>{faDigits(day)}</button>)}
      </div>
      <div className="jalali-foot">
        <button type="button" className="small-button" onClick={() => pick(today.jy, today.jm, today.jd)}>امروز</button>
        {!required && shown && <button type="button" className="small-button" onClick={() => { update(''); setOpen(false); }}>پاک کردن</button>}
      </div>
    </div>}
  </div>;
}
