import { describe, expect, it } from 'vitest';
import { plateHtml, standardPrintDocument, textWithPlates } from './print';

function dom(html: string) {
  const host = document.createElement('div');
  host.innerHTML = html;
  return host;
}

describe('print text isolation', () => {
  it('renders an Iranian plate as isolated LTR parts in written order', () => {
    const plate = dom(plateHtml('12ب345-67')).firstElementChild!;
    expect(plate.tagName).toBe('BDI');
    expect(plate.getAttribute('dir')).toBe('ltr');
    expect(plate.classList.contains('nowrap')).toBe(true);
    expect(plate.textContent).toBe('12 ب 345 | ایران 67');
    expect([...plate.children].map(part => part.textContent)).toEqual(['12', 'ب', '345', 'ایران', '67']);
  });

  it('escapes unknown plate text and still isolates it left to right', () => {
    const unknown = dom(plateHtml('<12-345>')).firstElementChild!;
    expect(unknown.getAttribute('dir')).toBe('ltr');
    expect(unknown.textContent).toBe('<12-345>');
    expect(dom(plateHtml('')).textContent).toBe('—');
  });

  it('protects plates and hyphenated declaration numbers in free RTL text', () => {
    const host = dom(textWithPlates('پرداخت پرونده 1405-784512 بابت پلاک 12ب345-67 و 1405-999999'));
    expect(host.textContent).toBe('پرداخت پرونده 1405-784512 بابت پلاک 12 ب 345 | ایران 67 و 1405-999999');
    const isolatedCodes = [...host.querySelectorAll('bdi[dir="ltr"]:not(.nowrap)')].map(el => el.textContent);
    expect(isolatedCodes).toEqual(['1405-784512', '1405-999999']);
    expect(host.querySelector('bdi[dir="ltr"].nowrap')?.textContent).toBe('12 ب 345 | ایران 67');
  });

  it('does not split letters and digits of Latin report codes', () => {
    const text = 'بسته TR-1405-000003 مرجع TRX-1405-001 کد EX-14051008-153228-802F5D';
    expect(textWithPlates(text)).toBe(text);
  });

  it('escapes HTML in free text before isolating codes', () => {
    const html = textWithPlates('<b> 1405-784512</b>');
    expect(html).toContain('&lt;b&gt;');
    expect(html).not.toContain('<b>');
    expect(html).toContain('<bdi dir="ltr">1405-784512</bdi>');
  });
});

describe('standard print document', () => {
  it('sets page numbers with the total and supports landscape', () => {
    const portrait = standardPrintDocument('عنوان', '<p>متن</p>');
    expect(portrait).toMatch(/@page\{size:A4;/);
    expect(portrait).toContain('counter(page, persian)');
    expect(portrait).toContain('counter(pages, persian)');
    const landscape = standardPrintDocument('عنوان', '', { landscape: true });
    expect(landscape).toMatch(/@page\{size:A4 landscape;/);
  });

  it('keeps table text breakable while plates stay on one line', () => {
    const html = standardPrintDocument('عنوان', '<table><tr><td>EX-14051008-153228-802F5D</td></tr></table>');
    expect(html).toContain('dir="rtl"');
    expect(html).toMatch(/th,td\{[^}]*overflow-wrap:break-word/);
    expect(html).toMatch(/\.nowrap[^{]*\{[^}]*white-space:nowrap/);
  });

  it('escapes the title and shows details and meta lines in the header', () => {
    const html = standardPrintDocument('<خلاصه & تست>', '<p>متن</p>', {
      details: 'حساب: الف', meta: ['وضعیت: باز'],
    });
    expect(html).toContain('<title>&lt;خلاصه &amp; تست&gt;</title>');
    expect(html).toContain('<h1>&lt;خلاصه &amp; تست&gt;</h1>');
    expect(html).toContain('<small>حساب: الف</small>');
    expect(html).toContain('<small>وضعیت: باز</small>');
  });
});
