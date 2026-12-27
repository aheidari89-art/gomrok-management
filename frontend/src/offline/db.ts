import { openDB, DBSchema, IDBPDatabase } from 'idb';
import type { QueueItem } from '../types';

interface LocalDB extends DBSchema {
  cases: { key: string; value: any; indexes: { 'by-entry': string } };
  drivers: { key: string; value: any; indexes: { 'by-name': string } };
  owners: { key: string; value: any; indexes: { 'by-name': string } };
  categories: { key: string; value: any; indexes: { 'by-order': number } };
  expenses: { key: string; value: any; indexes: { 'by-case': string } };
  attachments: { key: string; value: any; indexes: { 'by-case': string } };
  queue: { key: string; value: QueueItem; indexes: { 'by-created': string } };
  meta: { key: string; value: any };
  imports: { key: string; value: any; indexes: { 'by-status': string; 'by-package': string } };
}
let dbPromise: Promise<IDBPDatabase<LocalDB>> | undefined;
export function localDB() {
  if (!dbPromise) dbPromise = openDB<LocalDB>('gomrok-local-v1', 2, {
    upgrade(db, oldVersion) {
      if (oldVersion < 1) {
        const cases = db.createObjectStore('cases', { keyPath: 'id' }); cases.createIndex('by-entry', 'entry_at');
        const drivers = db.createObjectStore('drivers', { keyPath: 'id' }); drivers.createIndex('by-name', 'full_name');
        const owners = db.createObjectStore('owners', { keyPath: 'id' }); owners.createIndex('by-name', 'name');
        const cats = db.createObjectStore('categories', { keyPath: 'id' }); cats.createIndex('by-order', 'sort_order');
        const expenses = db.createObjectStore('expenses', { keyPath: 'id' }); expenses.createIndex('by-case', 'truck_case_id');
        const attachments = db.createObjectStore('attachments', { keyPath: 'id' }); attachments.createIndex('by-case', 'truck_case_id');
        const queue = db.createObjectStore('queue', { keyPath: 'id' }); queue.createIndex('by-created', 'created_at');
        db.createObjectStore('meta');
      }
      if (oldVersion < 2) {
        const imports = db.createObjectStore('imports', { keyPath: 'id' });
        imports.createIndex('by-status', 'status');
        imports.createIndex('by-package', 'package_id');
      }
    }
  });
  return dbPromise;
}
export async function putLocal(store: 'cases'|'drivers'|'owners'|'categories'|'expenses'|'attachments', value: any) {
  const db = await localDB(); await db.put(store, value);
}
export async function deleteLocal(store: 'cases'|'drivers'|'owners'|'categories'|'expenses'|'attachments', id: string) {
  const db = await localDB(); await db.delete(store, id);
}
export async function getAllLocal(store: 'cases'|'drivers'|'owners'|'categories'|'expenses'|'attachments') {
  const db = await localDB(); return db.getAll(store);
}
export async function addQueue(type: string, body: any, ownerUserId: string) {
  const db = await localDB();
  // Use strictly increasing timestamps: IndexedDB's by-created index must preserve parent-before-child order
  // even when several local operations are queued within the same millisecond.
  const last = Number((await db.get('meta', 'last_queue_time')) || 0);
  const now = Math.max(Date.now(), last + 1);
  await db.put('meta', now, 'last_queue_time');
  const item: QueueItem = { id: crypto.randomUUID(), type, body, owner_user_id: ownerUserId, status: 'PENDING', attempts: 0, created_at: new Date(now).toISOString() };
  await db.put('queue', item); return item;
}
export async function allQueue() { const db = await localDB(); return db.getAllFromIndex('queue', 'by-created'); }
export async function updateQueue(item: QueueItem) { const db = await localDB(); await db.put('queue', item); }
export async function deleteQueue(id: string) { const db = await localDB(); await db.delete('queue', id); }
export async function clearQueue() { const db = await localDB(); await db.clear('queue'); }
export async function setMeta(key: string, value: any) { const db = await localDB(); await db.put('meta', value, key); }
export async function getMeta(key: string) { const db = await localDB(); return db.get('meta', key); }
export async function countPending(ownerUserId?: string) { return (await allQueue()).filter(x => (!ownerUserId || x.owner_user_id === ownerUserId || !x.owner_user_id)).length; }

export async function clearOfflineData() {
  const db = await localDB();
  const stores = ['cases', 'drivers', 'owners', 'categories', 'expenses', 'attachments', 'queue', 'meta', 'imports'] as const;
  const tx = db.transaction(stores, 'readwrite');
  await Promise.all(stores.map((name) => tx.objectStore(name).clear()));
  await tx.done;
  // A full reset must also forget the incremental cursor and ETag; otherwise the next
  // sync would ask only for changes after an old cursor and never rebuild the cache.
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith('gm_sync_cursor_') || key.startsWith('gm_sync_etag_')) localStorage.removeItem(key);
    }
  } catch { /* storage unavailable */ }
}
export async function putImport(value: any) { const db = await localDB(); await db.put('imports', value); }
export async function getAllImports() { const db = await localDB(); return db.getAll('imports'); }
export async function deleteImport(id: string) { const db = await localDB(); await db.delete('imports', id); }
