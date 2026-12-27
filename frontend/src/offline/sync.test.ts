import { beforeEach, describe, expect, it, vi } from 'vitest';
// Installs the IndexedDB globals (IDBRequest, IDBKeyRange, …) that idb and jsdom need.
import 'fake-indexeddb/auto';
import { IDBFactory } from 'fake-indexeddb';

// The sync engine talks to the server only through services/api. Mock it so the queue,
// ordering and conflict rules can be stressed without a real network.
const mocks = vi.hoisted(() => ({ api: vi.fn(), apiConditional: vi.fn(), reachable: vi.fn(() => true) }));
vi.mock('../services/api', () => ({ api: mocks.api, apiConditional: mocks.apiConditional, serverReachable: mocks.reachable }));

type DB = typeof import('./db');
type Sync = typeof import('./sync');
let db: DB;
let sync: Sync;

function httpError(status: number, detail = 'server said no') {
  return Object.assign(new Error(detail), { status, body: { detail } });
}

/** A tiny routed fake server; the handler maps a path prefix to one response. */
function serve(handler: (path: string, options: RequestInit) => unknown) {
  mocks.api.mockImplementation((path: string, options: RequestInit) => {
    try {
      return Promise.resolve(handler(path, options));
    } catch (error) {
      return Promise.reject(error);
    }
  });
}

beforeEach(async () => {
  vi.resetModules();
  mocks.api.mockReset();
  mocks.apiConditional.mockReset();
  mocks.apiConditional.mockImplementation(async (path: string, options: any) => {
    const data = await mocks.api(path, options);
    return { notModified: false, data, etag: 'W/"test-etag"' };
  });
  mocks.reachable.mockReset().mockReturnValue(true);
  try { localStorage.clear(); } catch { /* storage unavailable */ }
  // A fresh IndexedDB per test: the module caches one connection, so reset it too.
  (globalThis as any).indexedDB = new IDBFactory();
  if (!(globalThis as any).crypto?.randomUUID) {
    (globalThis as any).crypto = { randomUUID: () => `${Date.now()}-${Math.random()}` };
  }
  db = await import('./db');
  sync = await import('./sync');
});

describe('offline queue', () => {
  it('keeps strict creation order when many writes are queued quickly', async () => {
    const ids: string[] = [];
    for (let i = 0; i < 300; i += 1) ids.push((await db.addQueue('CREATE_DRIVER', { full_name: `d${i}` }, 'u1')).id);

    const queued = await db.allQueue();
    expect(queued).toHaveLength(300);
    expect(queued.map(x => x.id)).toEqual(ids);
    const times = queued.map(x => Date.parse(x.created_at));
    expect(times.every((t, i) => i === 0 || t > times[i - 1])).toBe(true);
  });

  it('counts only the owner items and still counts unowned ones', async () => {
    await db.addQueue('CREATE_DRIVER', {}, 'u1');
    await db.addQueue('CREATE_DRIVER', {}, 'u2');
    const unowned = await db.addQueue('CREATE_DRIVER', {}, '');

    expect(await db.countPending('u1')).toBe(2); // own + unowned
    expect(await db.countPending('u2')).toBe(2);
    expect(await db.countPending('u3')).toBe(1); // unowned only
    expect(unowned.owner_user_id).toBe('');
  });
});

describe('sync ordering', () => {
  it('uploads a case before its expense and clears the queue', async () => {
    await db.addQueue('CREATE_CASE', { id: 'case1', case_number: 'TR-1' }, 'u1');
    await db.addQueue('CREATE_EXPENSE', { local_expense_id: 'loc1', truck_case_id: 'case1', client_uuid: 'cu1', amount_rial: 10 }, 'u1');
    serve((path) => {
      if (path === '/cases') return { id: 'case1', version: 1 };
      if (path === '/expenses') return { id: 'exp1', truck_case_id: 'case1', client_uuid: 'cu1', amount_rial: 10 };
      throw new Error(`unexpected ${path}`);
    });

    const result = await sync.syncPending('u1');

    expect(result).toEqual({ done: 2, failed: 0, offline: false });
    expect(mocks.api.mock.calls.map(c => c[0])).toEqual(['/cases', '/expenses']);
    expect(await db.allQueue()).toHaveLength(0);
    expect((await db.getAllLocal('expenses'))[0]).toMatchObject({ id: 'exp1', sync_status: 'SYNCED' });
  });

  it('returns a leftover SYNCING item to the queue and sends it again', async () => {
    const item = await db.addQueue('CREATE_DRIVER', { id: 'd1', full_name: 'Driver' }, 'u1');
    await db.updateQueue({ ...item, status: 'SYNCING' });
    serve(() => ({ id: 'd1', full_name: 'Driver' }));

    const result = await sync.syncPending('u1');

    expect(result.done).toBe(1);
    expect(await db.allQueue()).toHaveLength(0);
    expect((await db.getAllLocal('drivers'))[0]).toMatchObject({ id: 'd1' });
  });
});

describe('two sync runs at once', () => {
  it('sends each queued operation to the server only once', async () => {
    for (let i = 0; i < 25; i += 1) await db.addQueue('CREATE_DRIVER', { id: `d${i}`, full_name: `D${i}` }, 'u1');
    const sent: string[] = [];
    serve(async (path, options) => {
      // Keep each request in flight so both callers would overlap without a guard.
      await new Promise(resolve => setTimeout(resolve, 2));
      if (path !== '/drivers') throw new Error(`unexpected ${path}`);
      const body = JSON.parse(String(options.body));
      sent.push(body.id);
      return body;
    });

    const [first, second] = await Promise.all([sync.syncPending('u1'), sync.syncPending('u1')]);

    expect(sent).toHaveLength(25);
    expect(new Set(sent).size).toBe(25);
    expect(first.done).toBe(25);
    expect(second.done).toBe(25);
    expect(await db.allQueue()).toHaveLength(0);
  });
});

describe('conflict handling under load', () => {
  it('blocks only the records a 409 touches and keeps unrelated work moving', async () => {
    const bad = await db.addQueue('CREATE_EXPENSE', { local_expense_id: 'locA', truck_case_id: 'caseA', client_uuid: 'cuA' }, 'u1');
    await db.addQueue('UPDATE_CASE', { id: 'caseA', payload: { notes: 'blocked' } }, 'u1');
    await db.addQueue('CREATE_EXPENSE', { local_expense_id: 'locB', truck_case_id: 'caseB', client_uuid: 'cuB' }, 'u1');
    await db.addQueue('CREATE_DRIVER', { id: 'driverX', full_name: 'X' }, 'u1');
    serve((path, options) => {
      if (path === '/expenses') {
        const body = JSON.parse(String(options.body));
        if (body.truck_case_id === 'caseA') throw httpError(409, 'case is closed');
        return { id: 'expB', truck_case_id: 'caseB', client_uuid: 'cuB' };
      }
      if (path === '/drivers') return { id: 'driverX', full_name: 'X' };
      throw new Error(`unexpected ${path}`);
    });

    const result = await sync.syncPending('u1');

    expect(result).toEqual({ done: 2, failed: 1, offline: false });
    const remaining = await db.allQueue();
    expect(remaining).toHaveLength(2);
    expect(remaining.find(x => x.id === bad.id)).toMatchObject({ status: 'CONFLICT' });
    const blocked = remaining.find(x => x.type === 'UPDATE_CASE')!;
    expect(blocked.status).toBe('PENDING');
    expect(blocked.blocked_by).toBe(bad.id);
    expect(mocks.api.mock.calls.map(c => c[0])).not.toContain('/cases/caseA');
  });

  it('finishes 120 independent writes while one bad case holds 30 dependants', async () => {
    await db.addQueue('CREATE_CASE', { id: 'badCase', case_number: 'BAD' }, 'u1');
    for (let i = 0; i < 30; i += 1) await db.addQueue('UPDATE_CASE', { id: 'badCase', payload: { notes: `n${i}` } }, 'u1');
    for (let i = 0; i < 120; i += 1) await db.addQueue('CREATE_DRIVER', { id: `driver${i}`, full_name: `D${i}` }, 'u1');
    serve((path, options) => {
      if (path === '/cases') throw httpError(409, 'duplicate case');
      if (path === '/drivers') { const body = JSON.parse(String(options.body)); return { id: body.id, full_name: body.full_name }; }
      throw new Error(`unexpected ${path}`);
    });

    const result = await sync.syncPending('u1');

    expect(result.done).toBe(120);
    expect(result.failed).toBe(1);
    expect(await db.allQueue()).toHaveLength(31); // 1 conflict + 30 held back
    expect(await db.getAllLocal('drivers')).toHaveLength(120);
  });

  it('stops the run on a network drop and keeps the rest for the next run', async () => {
    await db.addQueue('CREATE_DRIVER', { id: 'd1' }, 'u1');
    await db.addQueue('CREATE_DRIVER', { id: 'd2' }, 'u1');
    serve(() => { throw new TypeError('Failed to fetch'); });

    const result = await sync.syncPending('u1');

    expect(result.done).toBe(0);
    expect(result.failed).toBe(1);
    const remaining = await db.allQueue();
    expect(remaining).toHaveLength(2);
    expect(remaining[0].status).toBe('FAILED');
    expect(remaining[0].error).toContain('اتصال');
  });
});

describe('server rate limit', () => {
  it('keeps the queue and stops the run when the server answers 429', async () => {
    await db.addQueue('CREATE_DRIVER', { id: 'd1' }, 'u1');
    await db.addQueue('CREATE_DRIVER', { id: 'd2' }, 'u1');
    serve(() => { throw httpError(429, 'too many requests'); });

    const result = await sync.syncPending('u1');

    expect(result.done).toBe(0);
    expect(result.failed).toBe(1);
    const remaining = await db.allQueue();
    expect(remaining).toHaveLength(2); // later items stay PENDING for a later run
    expect(remaining[0].status).toBe('FAILED');
    expect(remaining[0].error).toContain('محدود');
    expect(remaining[1].status).toBe('PENDING');
  });
});

describe('conflict resolution', () => {
  it('REAPPLY moves a case update to the server version for a clean retry', async () => {
    const item = await db.addQueue('UPDATE_CASE', { id: 'c1', payload: { notes: 'local' } }, 'u1');
    await db.updateQueue({ ...item, status: 'CONFLICT' });
    serve((path) => {
      if (path === '/cases/c1') return { id: 'c1', version: 7, notes: 'server' };
      throw new Error(`unexpected ${path}`);
    });

    const message = await sync.resolveConflict({ ...item, status: 'CONFLICT' }, 'REAPPLY');

    expect(message).toContain('ارسال مجدد');
    const [retry] = await db.allQueue();
    expect(retry.status).toBe('PENDING');
    expect(retry.body.payload.version).toBe(7);
    expect((await db.getAllLocal('cases'))[0]).toMatchObject({ id: 'c1', version: 7 });
  });

  it('DISCARD removes the created case and every queued operation that depends on it', async () => {
    const created = await db.addQueue('CREATE_CASE', { id: 'c9' }, 'u1');
    await db.addQueue('CREATE_EXPENSE', { local_expense_id: 'l9', truck_case_id: 'c9', client_uuid: 'x9' }, 'u1');
    await db.addQueue('UPLOAD_ATTACHMENT', { case_id: 'c9', local_attachment_id: 'a9' }, 'u1');
    await db.addQueue('CREATE_DRIVER', { id: 'd9' }, 'u1'); // not related; must stay

    const message = await sync.resolveConflict(created, 'DISCARD');

    expect(message).toContain('3');
    const remaining = await db.allQueue();
    expect(remaining).toHaveLength(1);
    expect(remaining[0].type).toBe('CREATE_DRIVER');
  });
});

describe('automatic server refresh', () => {
  it('takes server changes but keeps an unsent local case and its pending update', async () => {
    await db.putLocal('cases', { id: 'local1', case_number: 'آفلاین-1', status: 'OPEN', version: 1, sync_status: 'PENDING', entry_at: '2026-12-20T09:00:00+03:30' });
    await db.addQueue('CREATE_CASE', { id: 'local1', tractor_plate: '11-222ب33' }, 'u1');
    await db.putLocal('cases', { id: 'remote1', case_number: 'TR-1', status: 'OPEN', version: 1, sync_status: 'SYNCED', entry_at: '2026-12-18T09:00:00+03:30' });
    await db.addQueue('UPDATE_CASE', { id: 'remote1', payload: { notes: 'محلی' } }, 'u1');
    serve(() => ({
      cases: [
        { id: 'local1', case_number: 'TR-LOCAL', status: 'IN_PROGRESS', version: 5 },
        { id: 'remote1', case_number: 'TR-1', status: 'IN_PROGRESS', version: 2 },
        { id: 'remote2', case_number: 'TR-2', status: 'OPEN', version: 1 },
      ],
      drivers: [], owners: [], categories: [], expenses: [], attachments: [], deleted_case_ids: [],
    }));

    await sync.refreshLocalCache();

    const cases = await db.getAllLocal('cases');
    expect(cases.find(c => c.id === 'local1')).toMatchObject({ case_number: 'آفلاین-1', status: 'OPEN', version: 1, sync_status: 'PENDING' });
    expect(cases.find(c => c.id === 'remote1')).toMatchObject({ status: 'OPEN', version: 1, sync_status: 'SYNCED' });
    expect(cases.find(c => c.id === 'remote2')).toMatchObject({ status: 'OPEN', version: 1, sync_status: 'SYNCED' });
    expect(await db.allQueue()).toHaveLength(2);
  });

  it('keeps a driver with a pending update and a pending expense while other server rows come in', async () => {
    await db.putLocal('drivers', { id: 'd1', full_name: 'نام محلی' });
    await db.addQueue('UPDATE_DRIVER', { id: 'd1', payload: { full_name: 'نام محلی' } }, 'u1');
    await db.putLocal('expenses', { id: 'loc-exp', truck_case_id: 'c1', amount_rial: 500, sync_status: 'PENDING' });
    await db.addQueue('CREATE_EXPENSE', { local_expense_id: 'loc-exp', truck_case_id: 'c1', client_uuid: 'cu1', amount_rial: 500 }, 'u1');
    serve(() => ({
      cases: [], deleted_case_ids: [],
      drivers: [{ id: 'd1', full_name: 'نام سرور' }, { id: 'd2', full_name: 'راننده تازه' }],
      owners: [{ id: 'o1', full_name: 'مالک تازه' }],
      categories: [], attachments: [],
      expenses: [{ id: 'exp1', truck_case_id: 'c1', amount_rial: 900 }, { id: 'loc-exp', truck_case_id: 'c1', amount_rial: 1 }],
    }));

    await sync.refreshLocalCache();

    const drivers = await db.getAllLocal('drivers');
    expect(drivers.find((d: any) => d.id === 'd1')?.full_name).toBe('نام محلی');
    expect(drivers.find((d: any) => d.id === 'd2')?.full_name).toBe('راننده تازه');
    expect((await db.getAllLocal('owners')).some((o: any) => o.id === 'o1')).toBe(true);
    const expenses = await db.getAllLocal('expenses');
    expect(expenses.find((e: any) => e.id === 'loc-exp')).toMatchObject({ amount_rial: 500, sync_status: 'PENDING' });
    expect(expenses.find((e: any) => e.id === 'exp1')).toMatchObject({ amount_rial: 900, sync_status: 'SYNCED' });
    expect(await db.allQueue()).toHaveLength(2);
  });

  it('sends the saved cursor and ETag, and applies 304 without rewriting local data', async () => {
    await db.putLocal('cases', { id: 'c1', case_number: 'TR-1', status: 'OPEN', version: 1, sync_status: 'SYNCED' });
    serve(() => ({
      cases: [{ id: 'c2', case_number: 'TR-2', status: 'OPEN', version: 1 }],
      deleted_case_ids: [], deleted_expense_ids: [], deleted_category_ids: [],
      drivers: [], owners: [], categories: [], expenses: [], attachments: [], incremental: false,
      server_time: '2026-12-27T10:00:00+00:00',
    }));

    expect(await sync.refreshLocalCache()).toBe(true);
    expect(mocks.apiConditional).toHaveBeenCalledWith('/sync/bootstrap', { etag: null });
    const cursorKey = Object.keys(localStorage).find(k => k.startsWith('gm_sync_cursor_'))!;
    const etagKey = Object.keys(localStorage).find(k => k.startsWith('gm_sync_etag_'))!;
    expect(localStorage.getItem(cursorKey)).toBe('2026-12-27T10:00:00+00:00');
    expect(localStorage.getItem(etagKey)).toBe('W/"test-etag"');

    mocks.apiConditional.mockReset();
    mocks.apiConditional.mockResolvedValueOnce({ notModified: true, data: null, etag: 'W/"test-etag"' });
    expect(await sync.refreshLocalCache()).toBe(false);
    expect(mocks.apiConditional).toHaveBeenCalledWith('/sync/bootstrap?since=2026-12-27T10%3A00%3A00%2B00%3A00',
      { etag: 'W/"test-etag"' });
    expect(localStorage.getItem(cursorKey)).toBe('2026-12-27T10:00:00+00:00');
    expect((await db.getAllLocal('cases')).map((x: any) => x.id).sort()).toEqual(['c1', 'c2']);
  });

  it('removes deleted cases, expenses and categories from the local cache', async () => {
    await db.putLocal('cases', { id: 'c1', case_number: 'TR-1', sync_status: 'SYNCED' });
    await db.putLocal('cases', { id: 'c2', case_number: 'TR-2', sync_status: 'SYNCED' });
    await db.putLocal('expenses', { id: 'e1', truck_case_id: 'c1', sync_status: 'SYNCED' });
    await db.putLocal('expenses', { id: 'e2', truck_case_id: 'c2', sync_status: 'SYNCED' });
    await db.putLocal('attachments', { id: 'a1', truck_case_id: 'c1' });
    await db.putLocal('categories', { id: 'cat1', name: 'old' });
    await db.putLocal('categories', { id: 'cat2', name: 'current' });
    mocks.apiConditional.mockResolvedValueOnce({
      notModified: false, etag: 'W/"etag-2"',
      data: { cases: [], drivers: [], owners: [], categories: [], expenses: [], attachments: [],
        deleted_case_ids: ['c1'], deleted_expense_ids: ['e1'], deleted_receipt_ids: ['r1'],
        deleted_category_ids: ['cat1'], incremental: true, server_time: '2026-12-27T10:05:00+00:00' },
    });

    expect(await sync.refreshLocalCache()).toBe(true);

    expect((await db.getAllLocal('cases')).map((x: any) => x.id)).toEqual(['c2']);
    expect((await db.getAllLocal('expenses')).map((x: any) => x.id)).toEqual(['e2']);
    expect((await db.getAllLocal('attachments')).map((x: any) => x.id)).toEqual([]);
    expect((await db.getAllLocal('categories')).map((x: any) => x.id)).toEqual(['cat2']);
  });
});

describe('cache reset', () => {
  it('clears the saved sync cursor and ETag with the offline cache', async () => {
    localStorage.setItem('gm_sync_cursor_u1_http://server/api', '2026-12-27T10:00:00+00:00');
    localStorage.setItem('gm_sync_etag_u1_http://server/api', 'W/"etag"');
    localStorage.setItem('unrelated', 'keep');

    await db.clearOfflineData();

    expect(localStorage.getItem('gm_sync_cursor_u1_http://server/api')).toBeNull();
    expect(localStorage.getItem('gm_sync_etag_u1_http://server/api')).toBeNull();
    expect(localStorage.getItem('unrelated')).toBe('keep');
  });
});
