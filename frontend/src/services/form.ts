/** Trimmed text from a form field, or null when it is empty. */
export const optionalText = (form: FormData, key: string) => String(form.get(key) || '').trim() || null;

/** Number from a form field (commas allowed), or null when it is empty. */
export const optionalNumber = (form: FormData, key: string) => { const text = String(form.get(key) || '').trim(); return text ? Number(text.replace(/,/g, '')) : null; };
