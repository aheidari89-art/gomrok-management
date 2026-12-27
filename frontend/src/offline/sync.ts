import { api, apiConditional, serverReachable } from '../services/api';
import { clientErrorContext } from '../services/errorContext';
import { getSyncIdentity } from '../services/session';
import { allQueue, deleteQueue, deleteLocal, getAllLocal, putLocal, updateQueue } from './db';
import type { QueueItem } from '../types';

/** Record a failed queue item in the server error monitor without slowing or breaking sync. */
function reportSyncFailure(item: QueueItem, error: any) {
  if (!serverReachable()) return;
  try {
    const raw = error?.message || 'خطای همگام‌سازی';
    void api('/errors/client', {
      method: 'POST',
      body: JSON.stringify({
        message: String(raw).slice(0, 500), source: 'sync', path: `/sync/${item.type}`,
        detail: (error?.body ? JSON.stringify(error.body) : (error?.stack || '')).slice(0, 4000),
        sync_info: JSON.stringify({ queue_id: item.id, type: item.type, attempts: item.attempts, status: item.status,
          server_detail: item.server_detail ?? error?.body?.detail ?? null, error: item.error ?? null }).slice(0, 4000),
        ...clientErrorContext(),
      }),
    }).catch(() => {});
  } catch { /* monitoring must never break sync */ }
}

/** Entity ids an operation touches or depends on; a blocked id holds back every later item that shares it. */
export function queueItemKeys(item: QueueItem): string[] {
  const b = item.body || {};
  const keys = [b.id, b.truck_case_id, b.case_id, b.local_expense_id, b.expense_id, b.client_uuid,
    b.driver_id, b.cargo_owner_id, b.payload?.driver_id, b.payload?.cargo_owner_id, b.local_attachment_id];
  return keys.filter((k): k is string => typeof k === 'string' && k.length > 0);
}

type SyncResult = { done: number; failed: number; offline: boolean };
// One run per user in this window; a second caller waits for the same run instead of
// reading the same PENDING items and sending them again.
const activeSync = new Map<string, Promise<SyncResult>>();

/** Serialize sync across browser tabs too, when the Web Locks API is available. */
async function withSyncLock<T>(ownerUserId: string, task: () => Promise<T>): Promise<T> {
  const locks = (globalThis as any).navigator?.locks as
    { request?: <R>(name: string, callback: () => Promise<R>) => Promise<R> } | undefined;
  if (locks && typeof locks.request === 'function') return locks.request(`gomrok-sync-${ownerUserId}`, task);
  return task();
}

export async function syncPending(ownerUserId: string, onProgress?: (done: number, total: number) => void): Promise<SyncResult> {
  const running = activeSync.get(ownerUserId);
  if (running) return running;
  const run = withSyncLock(ownerUserId, () => runSync(ownerUserId, onProgress));
  activeSync.set(ownerUserId, run);
  try {
    return await run;
  } finally {
    if (activeSync.get(ownerUserId) === run) activeSync.delete(ownerUserId);
  }
}

async function runSync(ownerUserId: string, onProgress?: (done: number, total: number) => void): Promise<SyncResult> {
  if (!serverReachable()) return { done: 0, failed: 0, offline: true };
  if (!ownerUserId) throw new Error('شناسه کاربر برای همگام‌سازی مشخص نیست.');
  const ordered = (await allQueue()).filter(item => item.owner_user_id === ownerUserId).sort((a,b) => a.created_at.localeCompare(b.created_at));
  // A tab/process may have closed while an operation was in flight. All writes are idempotent,
  // so a stale SYNCING item is safely returned to PENDING on the next run.
  for (const item of ordered) if (item.status === 'SYNCING') { item.status = 'PENDING'; await updateQueue(item); }
  // A conflict or failure only holds back operations that depend on the same records (same case,
  // expense, driver, owner …). Unrelated work keeps flowing, so one 409 can no longer lock the queue.
  const blocked = new Map<string, string>();
  const block = (item: QueueItem) => { for (const k of queueItemKeys(item)) if (!blocked.has(k)) blocked.set(k, item.id); };
  let done = 0, failed = 0;
  const total = ordered.filter(x => x.status !== 'CONFLICT').length;
  for (const item of ordered) {
    if (item.status === 'CONFLICT') { block(item); continue; }
    const blocker = queueItemKeys(item).map(k => blocked.get(k)).find(Boolean);
    if (blocker) {
      if (item.blocked_by !== blocker) { item.blocked_by = blocker; await updateQueue(item); }
      block(item); continue;
    }
    item.status = 'SYNCING'; item.attempts += 1; item.blocked_by = undefined; await updateQueue(item); onProgress?.(done, total);
    try {
      if (item.type === 'CREATE_DRIVER') {
        const result = await api<any>('/drivers', { method: 'POST', body: JSON.stringify(item.body) }); await putLocal('drivers', result);
      } else if (item.type === 'CREATE_OWNER') {
        const result = await api<any>('/owners', { method: 'POST', body: JSON.stringify(item.body) }); await putLocal('owners', result);
      } else if (item.type === 'UPDATE_DRIVER') {
        const result = await api<any>(`/drivers/${item.body.id}`, { method: 'PATCH', body: JSON.stringify(item.body.payload) }); await putLocal('drivers', result);
      } else if (item.type === 'UPDATE_OWNER') {
        const result = await api<any>(`/owners/${item.body.id}`, { method: 'PATCH', body: JSON.stringify(item.body.payload) }); await putLocal('owners', result);
      } else if (item.type === 'CREATE_CASE') {
        const result = await api<any>('/cases', { method: 'POST', body: JSON.stringify(item.body) }); await putLocal('cases', { ...result, sync_status: 'SYNCED' });
      } else if (item.type === 'CREATE_EXPENSE') {
        const { local_expense_id: _local, category_name: _name, ...payload } = item.body;
        const result = await api<any>('/expenses', { method: 'POST', body: JSON.stringify(payload) });
        await putLocal('expenses', { ...result, sync_status: 'SYNCED' });
        if (item.body.local_expense_id) await deleteLocal('expenses', item.body.local_expense_id);
        // Repoint any not-yet-uploaded document from its local expense reference to the server expense ID.
        const pending = await allQueue();
        for (const next of pending) if (next.owner_user_id === ownerUserId && next.type === 'UPLOAD_ATTACHMENT' && next.body.expense_id === item.body.local_expense_id) {
          next.body.expense_id = result.id; await updateQueue(next);
          const inMemory = ordered.find(x => x.id === next.id); if (inMemory) inMemory.body.expense_id = result.id;
        }
        const localDocs = await getAllLocal('attachments');
        for (const doc of localDocs as any[]) if (doc.expense_id === item.body.local_expense_id) {
          await putLocal('attachments', { ...doc, expense_id: result.id });
        }
      } else if (item.type === 'UPLOAD_ATTACHMENT') {
        const form = new FormData(); form.append('file', item.body.blob, item.body.filename);
        if (item.body.expense_id) form.append('expense_id', item.body.expense_id);
        const result = await api<any>(`/cases/${item.body.case_id}/attachments`, { method: 'POST', body: form });
        // The documents list and the by-case index filter on truck_case_id, so the stored record must carry it.
        await putLocal('attachments', { ...item.body, id: result.id, truck_case_id: item.body.case_id,
          expense_id: result.expense_id || item.body.expense_id || null,
          original_name: result.original_name || item.body.filename, filename: item.body.filename, sync_status: 'SYNCED' });
        if (item.body.local_attachment_id && item.body.local_attachment_id !== result.id) await deleteLocal('attachments', item.body.local_attachment_id);
      } else if (item.type === 'UPDATE_CASE') {
        const result = await api<any>(`/cases/${item.body.id}`, { method: 'PATCH', body: JSON.stringify(item.body.payload) }); await putLocal('cases', { ...result, sync_status: 'SYNCED' });
      }
      await deleteQueue(item.id); done += 1;
    } catch (error: any) {
      if (error instanceof TypeError || !serverReachable()) {
        // Network dropped: keep the item for the next run and stop; nothing later can succeed either.
        item.status = 'FAILED'; item.error = 'اتصال به سرور قطع شد'; await updateQueue(item); failed += 1;
        reportSyncFailure(item, error); break;
      }
      if (error.status === 429) {
        // The server rate-limited this client. Keep the item and stop the run so later
        // operations stay PENDING instead of failing one by one.
        item.status = 'FAILED'; item.error = 'سرور درخواست‌های زیاد را موقتاً محدود کرد؛ کمی بعد دوباره تلاش کنید';
        await updateQueue(item); failed += 1; reportSyncFailure(item, error); break;
      }
      item.status = error.status === 409 ? 'CONFLICT' : 'FAILED'; item.error = error.message || 'خطای همگام‌سازی';
      item.server_detail = error.body?.detail || null; await updateQueue(item); failed += 1;
      reportSyncFailure(item, error);
      // Preserve ordering for dependants only: block the records this item touches.
      block(item);
    }
  }
  onProgress?.(total, total);
  return { done, failed, offline: false };
}

export async function refreshLocalCache(): Promise<boolean> {
  const identity = getSyncIdentity();
  const scope = `${identity.userId || 'anon'}_${identity.apiBase}${identity.systemSlug ? `_${identity.systemSlug}` : ''}`;
  const cursorKey = `gm_sync_cursor_${scope}`;
  const etagKey = `gm_sync_etag_${scope}`;
  let cursor = '', etag = '';
  try { cursor = localStorage.getItem(cursorKey) || ''; etag = localStorage.getItem(etagKey) || ''; } catch { /* storage unavailable */ }
  const response = await apiConditional<any>(`/sync/bootstrap${cursor ? `?since=${encodeURIComponent(cursor)}` : ''}`,
    { etag: etag || null });
  if (response.notModified) {
    if (response.etag) { try { localStorage.setItem(etagKey, response.etag); } catch { /* storage unavailable */ } }
    return false;
  }
  const data = response.data || {};
  if (response.etag) {
    try { localStorage.setItem(etagKey, response.etag); } catch { /* storage unavailable */ }
  } else {
    try { localStorage.removeItem(etagKey); } catch { /* storage unavailable */ }
  }
  if (data.server_time) {
    try { localStorage.setItem(cursorKey, data.server_time); } catch { /* storage unavailable */ }
  }
  // Records with changes made on this device that are not sent yet must stay as they are.
  // A server refresh must not overwrite them with an older server copy, so their data is not lost.
  const unsent = new Set<string>();
  for (const item of await allQueue()) {
    const body = item.body || {};
    if (['CREATE_CASE', 'UPDATE_CASE', 'CREATE_DRIVER', 'UPDATE_DRIVER', 'CREATE_OWNER', 'UPDATE_OWNER'].includes(item.type) && body.id) {
      unsent.add(body.id);
    }
  }
  for (const c of (await getAllLocal('cases')) as any[]) if (c.sync_status === 'PENDING') unsent.add(c.id);
  for (const e of (await getAllLocal('expenses')) as any[]) if (e.sync_status === 'PENDING') unsent.add(e.id);
  // Trailers deleted on the server (approved deletion request) are removed from this device too.
  const removed = new Set<string>(data.deleted_case_ids || []);
  if (removed.size) {
    for (const id of removed) if (!unsent.has(id)) await deleteLocal('cases', id);
    for (const e of await getAllLocal('expenses')) if (removed.has((e as any).truck_case_id) && !unsent.has((e as any).id)) await deleteLocal('expenses', (e as any).id);
    for (const d of await getAllLocal('attachments')) if (removed.has((d as any).truck_case_id)) await deleteLocal('attachments', (d as any).id);
  }
  for (const id of data.deleted_expense_ids || []) if (!unsent.has(id)) await deleteLocal('expenses', id);
  for (const id of data.deleted_category_ids || []) await deleteLocal('categories', id);
  for (const x of data.cases || []) {
    if (unsent.has(x.id)) continue;
    await putLocal('cases', { ...x, sync_status: 'SYNCED' });
  }
  for (const x of data.drivers || []) { if (!unsent.has(x.id)) await putLocal('drivers', x); }
  for (const x of data.owners || []) { if (!unsent.has(x.id)) await putLocal('owners', x); }
  for (const x of data.categories || []) await putLocal('categories', x);
  for (const x of data.expenses || []) {
    if (unsent.has(x.id)) continue;
    await putLocal('expenses', { ...x, sync_status: 'SYNCED' });
  }
  const localDocs = await getAllLocal('attachments');
  for (const x of data.attachments || []) {
    const old = localDocs.find((item: any) => item.id === x.id);
    if (old?.sync_status === 'PENDING') continue;
    await putLocal('attachments', { ...old, ...x, filename: old?.filename || x.original_name, blob: old?.blob, sync_status: 'SYNCED' });
  }
  return true;
}


/**
 * Removes an item. When the item would have created a case or an expense, the later queued
 * operations that need that new record (its expenses / documents) are removed too, because they
 * could never succeed without it. Discarding an update, upload, driver or owner removes only itself.
 */
async function discardWithDependants(item: QueueItem) {
  const created = new Set<string>();
  if (item.type === 'CREATE_CASE' && item.body.id) created.add(item.body.id);
  if (item.type === 'CREATE_EXPENSE') { if (item.body.local_expense_id) created.add(item.body.local_expense_id); if (item.body.client_uuid) created.add(item.body.client_uuid); }
  let removed = 1;
  await deleteQueue(item.id);
  if (item.type === 'CREATE_EXPENSE' && item.body.local_expense_id) await deleteLocal('expenses', item.body.local_expense_id);
  if (item.type === 'UPLOAD_ATTACHMENT' && item.body.local_attachment_id) await deleteLocal('attachments', item.body.local_attachment_id);
  if (!created.size) return removed;
  const later = (await allQueue()).filter(x => x.owner_user_id === item.owner_user_id && x.created_at > item.created_at)
    .sort((a, b) => a.created_at.localeCompare(b.created_at));
  for (const next of later) {
    const b = next.body || {};
    const dependsOnCreated = [b.id, b.truck_case_id, b.case_id, b.expense_id].some(k => typeof k === 'string' && created.has(k));
    if (!dependsOnCreated) continue;
    if (next.type === 'CREATE_EXPENSE' && b.local_expense_id) { created.add(b.local_expense_id); await deleteLocal('expenses', b.local_expense_id); }
    if (next.type === 'UPLOAD_ATTACHMENT' && b.local_attachment_id) await deleteLocal('attachments', b.local_attachment_id);
    await deleteQueue(next.id); removed += 1;
  }
  return removed;
}

export async function resolveConflict(item: QueueItem, strategy: 'SERVER' | 'REAPPLY' | 'DISCARD') {
  if (strategy === 'DISCARD') {
    const removed = await discardWithDependants(item);
    return `${removed} عملیات از صف کنار گذاشته شد؛ اطلاعات سرور تغییری نکرد.`;
  }
  if (item.type === 'UPDATE_CASE') {
    const server = await api<any>(`/cases/${item.body.id}`);
    if (strategy === 'SERVER') {
      await putLocal('cases', { ...server, sync_status: 'SYNCED' });
      await deleteQueue(item.id);
      return 'نسخه سرور انتخاب شد؛ عملیات محلی متعارض کنار گذاشته شد.';
    }
    const retry = { ...item, status: 'PENDING' as const, error: undefined, server_detail: undefined,
      body: { ...item.body, payload: { ...item.body.payload, version: server.version } } };
    await putLocal('cases', { ...server, ...retry.body.payload, sync_status: 'PENDING' });
    await updateQueue(retry);
    return 'تغییر محلی با نسخه جدید سرور هم‌نسخه شد و برای ارسال مجدد آماده است.';
  }
  if (item.type === 'CREATE_CASE') {
    try {
      const server = await api<any>(`/cases/${item.body.id}`);
      await putLocal('cases', { ...server, sync_status: 'SYNCED' });
      await deleteQueue(item.id);
      return 'پرونده در سرور موجود بود؛ عملیات تکراری حذف شد.';
    } catch (error: any) {
      if (error.status !== 404) throw error;
      await updateQueue({ ...item, status: 'PENDING', error: undefined, server_detail: undefined });
      return 'پرونده در سرور موجود نبود؛ ارسال مجدد آماده شد.';
    }
  }
  if (item.type === 'CREATE_EXPENSE') {
    const existing = await api<any[]>(`/cases/${item.body.truck_case_id}/expenses`);
    const found = existing.find(x => x.client_uuid === item.body.client_uuid);
    if (found) {
      await putLocal('expenses', { ...found, sync_status: 'SYNCED' });
      if (item.body.local_expense_id) await deleteLocal('expenses', item.body.local_expense_id);
      await deleteQueue(item.id);
      return 'هزینه با همان شناسه قبلاً در سرور ثبت شده بود؛ مورد تکراری حذف شد.';
    }
    const serverCase = await api<any>(`/cases/${item.body.truck_case_id}`);
    if (['READY_FOR_ACCOUNTING', 'EXPORTED', 'CLOSED'].includes(serverCase.status)) {
      // Resending would hit the same 409. Keep the item and tell the user exactly what to do.
      await updateQueue({ ...item, status: 'CONFLICT', error: 'پرونده در سرور بسته/آماده حسابداری است؛ مدیر عملیات باید پرونده را به «در حال ترخیص» برگرداند یا این هزینه را کنار بگذارید.' });
      return 'ثبت این هزینه ممکن نیست چون پرونده در سرور بسته یا آماده حسابداری است. مدیر عملیات پرونده را برگرداند و دوباره «بررسی با سرور» را بزنید، یا هزینه را کنار بگذارید.';
    }
    await updateQueue({ ...item, status: 'PENDING', error: undefined, server_detail: undefined });
    return 'هزینه در سرور یافت نشد؛ ارسال مجدد آماده شد.';
  }
  if (item.type === 'UPLOAD_ATTACHMENT' || item.type === 'CREATE_DRIVER' || item.type === 'CREATE_OWNER' || item.type === 'UPDATE_DRIVER' || item.type === 'UPDATE_OWNER') {
    // Upload conflicts (e.g. closed case) and driver/owner id collisions cannot be fixed by resending
    // the same request; offer a retry once so a transient state is cleared, otherwise discard.
    if (item.attempts < 3) {
      await updateQueue({ ...item, status: 'PENDING', error: undefined, server_detail: undefined });
      return 'عملیات برای ارسال مجدد آماده شد. اگر دوباره تعارض داد، آن را کنار بگذارید.';
    }
    throw new Error('این عملیات چند بار با تعارض روبه‌رو شده است؛ «کنار گذاشتن» را انتخاب کنید تا بقیه صف ادامه یابد.');
  }
  throw new Error('برای این نوع تعارض، حل خودکار امن تعریف نشده است؛ اطلاعات حفظ شده و بررسی مدیر لازم است.');
}
