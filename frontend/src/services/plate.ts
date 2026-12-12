import { normalizeDigits } from './date';

/** Letters used on Iranian plates. */
export const PLATE_LETTERS = ['الف','ب','پ','ت','ث','ج','د','ز','س','ش','ص','ط','ع','ف','ق','ک','گ','ل','م','ن','و','ه','ی','ژ','D','S'];
export type IranPlate = { left: string; letter: string; middle: string; code: string };
const IRAN_RE = /^(\d{2})\s*-?\s*([\u0600-\u06FFDS]{1,3})\s*-?\s*(\d{3})\s*-?\s*(?:ایران)?\s*(\d{2})$/;

/** Canonical Iranian plate string stored on the server: 12ب345-67 (logical order, ASCII digits). */
export function iranPlateToString(p: IranPlate) { return `${p.left}${p.letter}${p.middle}-${p.code}`; }

/** Reads a stored plate; older free-text entries that do not match are shown as typed. */
export function parseIranPlate(value: string): IranPlate | null {
  const v = normalizeDigits(value || '').replace(/[\u200c\u200e\u200f\u2066-\u2069|]/g, '').trim();
  const m = IRAN_RE.exec(v);
  if (m) return { left: m[1], letter: m[2], middle: m[3], code: m[4] };
  return null;
}

export function isTransitPlate(value: string) { return /^[A-Z0-9][A-Z0-9 -]*$/.test((value || '').trim()); }
export function normalizeTransitPlate(value: string) { return normalizeDigits(value).toUpperCase().replace(/[^A-Z0-9 -]/g, '').replace(/\s+/g, ' ').slice(0, 20); }

/** One-line text that keeps its order inside right-to-left text (e.g. inside a <select> option). */
export function plateText(value: string) {
  const p = parseIranPlate(value);
  const text = p ? `${p.left} ${p.letter} ${p.middle} | ایران ${p.code}` : (value || '—');
  return `\u2066${text}\u2069`;
}
