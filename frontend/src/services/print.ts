import vazirmatnRegular from '../assets/fonts/Vazirmatn-Regular.ttf?inline';
import vazirmatnBold from '../assets/fonts/Vazirmatn-Bold.ttf?inline';
import { formatJalaliDateTime } from './date';
import { parseIranPlate } from './plate';

const htmlEscapes: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' };
export const esc = (v: unknown) => String(v ?? '').replace(/[&<>"]/g, ch => htmlEscapes[ch] ?? ch);
export const blank = (v: unknown) => esc(v == null || v === '' ? '—' : v);

/** Plate for print: an LTR block of isolated parts, so the Persian letter and the word ایران never push the digits out of order. */
export function plateHtml(value: string) {
  const p = parseIranPlate(value);
  if (!p) return `<bdi dir="ltr" class="nowrap">${esc(value || '—')}</bdi>`;
  const parts = [p.left, p.letter, p.middle, '|', 'ایران', p.code]
    .map((part, i) => i === 3 ? '|' : `<bdi dir="auto">${esc(part)}</bdi>`).join(' ');
  return `<bdi dir="ltr" class="nowrap">${parts}</bdi>`;
}

const IRAN_PLATE_RE = /(?<![0-9])(\d{2}(?:الف|[بپتثجدزسشصطعفقکگلمنوهیژDS])\d{3}-\d{2})(?![0-9])/g;
const NUMERIC_CODE_RE = /(?<![0-9A-Za-z-])[0-9]{2,}(?:-[0-9]{2,})+(?![0-9A-Za-z])/g;

/** Escaped free text with each Iranian plate and hyphenated code kept in written order. */
export function textWithPlates(value: unknown) {
  return esc(value)
    .replace(IRAN_PLATE_RE, plate => plateHtml(plate))
    .replace(NUMERIC_CODE_RE, code => `<bdi dir="ltr">${code}</bdi>`);
}

/** Complete Persian print document with embedded fonts, a shared header, print date and page numbers. */
export function standardPrintDocument(title: string, body: string, options: {
  details?: string; meta?: string[]; landscape?: boolean;
} = {}) {
  const orientation = options.landscape ? ' landscape' : '';
  const details = options.details ? `<br><small>${options.details}</small>` : '';
  const meta = [`تاریخ چاپ: ${esc(formatJalaliDateTime(new Date().toISOString()))}`, ...(options.meta || [])]
    .filter(Boolean).map(line => `<small>${line}</small>`).join('<br>');
  return `<!doctype html><html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>${esc(title)}</title><style>
    @font-face{font-family:Vazirmatn;font-style:normal;font-weight:400;src:url('${vazirmatnRegular}') format('truetype')}
    @font-face{font-family:Vazirmatn;font-style:normal;font-weight:700;src:url('${vazirmatnBold}') format('truetype')}
    @page{size:A4${orientation};margin:12mm 10mm 16mm;@bottom-center{content:"صفحه " counter(page, persian) " از " counter(pages, persian);font-family:Vazirmatn,Tahoma,sans-serif;font-size:9px;color:#666}}
    *{box-sizing:border-box}html,body{direction:rtl}body{font-family:Vazirmatn,Tahoma,'Segoe UI',sans-serif;font-size:12px;line-height:1.7;color:#111;margin:0}
    h1{font-size:18px;margin:0 0 2px}h2{font-size:13px;margin:16px 0 6px;border-bottom:1px solid #999;padding-bottom:3px;page-break-after:avoid}
    .head{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px;padding-bottom:7px;border-bottom:2px solid #1e3a8a}.head small{color:#555}
    .grid{display:grid;grid-template-columns:1fr 1fr;gap:4px 18px;margin-top:8px}.grid div{min-width:0}.grid div b{overflow-wrap:anywhere}.grid div span{color:#555}
    table{width:100%;border-collapse:collapse;margin-top:4px}th,td{border:1px solid #999;padding:4px 6px;text-align:right;vertical-align:top;overflow-wrap:break-word}th{background:#eee;font-weight:700}
    thead{display:table-header-group}tr{page-break-inside:avoid}.nowrap,.mono,.money{white-space:nowrap}.ltr,.mono{direction:ltr;unicode-bidi:isolate}
    .totals{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px;page-break-inside:avoid}.totals span{white-space:nowrap}.due{color:#b00020;font-weight:700}
    ul{margin:4px 0;padding-right:18px}li{overflow-wrap:anywhere}.sign{margin-top:28px;display:flex;justify-content:space-between;color:#555;page-break-inside:avoid}
  </style></head><body>
    <div class="head"><div><h1>${esc(title)}</h1><small>سامانه جامع مدیریت عملیات گمرکی</small>${details}</div><div>${meta}</div></div>
    ${body}
  </body></html>`;
}

/** Opens the system print dialog for a print-ready document, using a hidden frame so the app page stays as it is. */
export function printHtmlDocument(html: string, errorMessage: string) {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText = 'position:fixed;width:0;height:0;border:0;right:0;bottom:0;';
  document.body.appendChild(frame);
  const win = frame.contentWindow;
  if (!win) { frame.remove(); alert(errorMessage); return; }
  win.document.open(); win.document.write(html); win.document.close();
  let timer = 0;
  const cleanup = () => { window.clearTimeout(timer); frame.remove(); };
  win.addEventListener('afterprint', cleanup);
  const fontsReady = win.document.fonts ? win.document.fonts.ready : Promise.resolve();
  void fontsReady.then(() => window.setTimeout(() => { win.focus(); win.print(); }, 200));
  timer = window.setTimeout(cleanup, 120000);
}
