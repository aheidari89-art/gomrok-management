import { describe, expect, it } from 'vitest';
import { plateHtml, standardPrintDocument, textWithPlates } from './print';

describe('print text isolation', () => {
  it('renders an Iranian plate as isolated LTR parts in written order', () => {
    expect(plateHtml('12ب345-67')).toBe(
      '<bdi dir="ltr" class="nowrap"><bdi dir="auto">12</bdi> <bdi dir="auto">ب</bdi> <bdi dir="auto">345</bdi> | <bdi dir="auto">ایران</bdi> <bdi dir="auto">67</bdi></bdi>'
    );
  });

  it('escapes unknown plate text and still isolates it left to right', () => {
    expect(plateHtml('<12-345>')).toBe('<bdi dir="ltr" class="nowrap">&lt;12-345&gt;</bdi>');
    expect(plateHtml('')).toBe('<bdi dir="ltr" class="nowrap">—</bdi>');
  });

  it('protects plates and hyphenated declaration numbers in free RTL text', () => {
    const html = textWithPlates('پرداخت پرونده 1405-784512 بابت پلاک 12ب345-67 و 1405-999999');
    expect(html).toContain('<bdi dir="ltr">1405-784512</bdi>');
    expect(html).toContain('<bdi dir="ltr">1405-999999</bdi>');
    expect(html).toContain(plateHtml('12ب345-67'));
  });

  it('does not split letters and digits of Latin report codes', () => {
    const text = 'بسته TR-1405-000003 مرجع TRX-1405-001 کد EX-14051008-153228-802F5D';
    expect(textWithPlates(text)).toBe(text);
  });

  it('escapes HTML in free text before isolating codes', () => {
    expect(textWithPlates('<b> 1405-784512</b>')).toBe('&lt;b&gt; <bdi dir="ltr">1405-784512</bdi>&lt;/b&gt;');
  });

  it('keeps free text breakable while plates stay on one line in print documents', () => {
    const html = standardPrintDocument('عنوان', '<table><tr><td>EX-14051008-153228-802F5D</td></tr></table>');
    expect(html).toContain('dir="rtl"');
    expect(html).toContain('th,td{border:1px solid #999;padding:4px 6px;text-align:right;vertical-align:top;overflow-wrap:break-word}');
    expect(html).toContain('.nowrap,.mono,.money{white-space:nowrap}');
  });
});

describe('standard print document', () => {
  it('puts the page number and total page count in the page footer', () => {
    const portrait = standardPrintDocument('عنوان', '<p>متن</p>');
    expect(portrait).toContain(
      '@page{size:A4;margin:12mm 10mm 16mm;@bottom-center{content:"صفحه " counter(page, persian) " از " counter(pages, persian);'
    );
    const landscape = standardPrintDocument('عنوان', '', { landscape: true });
    expect(landscape).toContain('@page{size:A4 landscape;margin:12mm 10mm 16mm;');
  });

  it('escapes the title and shows details and meta lines in the header', () => {
    const html = standardPrintDocument('<خلاصه & تست>', '<p>متن</p>', {
      details: 'حساب: الف', meta: ['وضعیت: باز'],
    });
    expect(html).toContain('<title>&lt;خلاصه &amp; تست&gt;</title>');
    expect(html).toContain('<h1>&lt;خلاصه &amp; تست&gt;</h1>');
    expect(html).toContain('<br><small>حساب: الف</small>');
    expect(html).toContain('<small>تاریخ چاپ: ');
    expect(html).toContain('<small>وضعیت: باز</small>');
  });
});
