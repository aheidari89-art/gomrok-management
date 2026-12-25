export const esc = (v: any) => String(v ?? '').replace(/[&<>"]/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch] as string));
export const blank = (v: any) => esc(v === null || v === undefined || v === '' ? '—' : v);

/** Opens the system print dialog for a print-ready document, using a hidden frame so the app page stays as it is. */
export function printHtmlDocument(html: string, errorMessage: string) {
  const frame = document.createElement('iframe');
  frame.setAttribute('aria-hidden', 'true');
  frame.style.cssText = 'position:fixed;width:0;height:0;border:0;right:0;bottom:0;';
  document.body.appendChild(frame);
  const win = frame.contentWindow;
  if (!win) { frame.remove(); alert(errorMessage); return; }
  win.document.open(); win.document.write(html); win.document.close();
  let removed = false;
  const cleanup = () => { if (removed) return; removed = true; frame.remove(); };
  win.addEventListener('afterprint', cleanup);
  window.setTimeout(() => { win.focus(); win.print(); }, 200);
  window.setTimeout(cleanup, 120000);
}
