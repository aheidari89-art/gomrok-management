import { getLocalDeviceId } from '../platform/device';
import { getAllLocal, localDB } from '../offline/db';

export type EncryptedDevicePackage = { format: 'GOMROK_ENCRYPTED_PACKAGE'; schema_version: 1; kdf: 'PBKDF2-SHA256'; iterations: number; salt: string; iv: string; ciphertext: string; created_at: string };

export type DevicePackage = {
  format: 'GOMROK_DEVICE_PACKAGE';
  schema_version: 1;
  package_id: string;
  source_device_id: string;
  created_at: string;
  records: Record<string, any[]>;
  attachments: Array<{ id: string; blob_base64: string; mime_type: string; filename: string }>;
};

const STORES = ['cases', 'drivers', 'owners', 'categories', 'expenses', 'attachments'] as const;
const MAX_PACKAGE_BYTES = 50 * 1024 * 1024;

function bytesToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer); let binary = '';
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}
function base64ToBlob(value: string, type: string): Blob {
  const binary = atob(value); const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

export async function createDevicePackage(): Promise<DevicePackage> {
  const all: Record<string, any[]> = {};
  for (const store of STORES) all[store] = await getAllLocal(store);
  // End-of-day handoff contains only locally-created, not-yet-synced truck cases and their dependencies.
  const cases = all.cases.filter((c: any) => c.sync_status === 'PENDING' || String(c.case_number || '').startsWith('آفلاین-'));
  const caseIds = new Set(cases.map((c: any) => c.id));
  const driverIds = new Set(cases.map((c: any) => c.driver_id).filter(Boolean));
  const ownerIds = new Set(cases.map((c: any) => c.cargo_owner_id).filter(Boolean));
  const records: Record<string, any[]> = {
    cases,
    drivers: all.drivers.filter((x: any) => driverIds.has(x.id)),
    owners: all.owners.filter((x: any) => ownerIds.has(x.id)),
    expenses: all.expenses.filter((x: any) => caseIds.has(x.truck_case_id) && !x.is_deleted),
    attachments: all.attachments.filter((x: any) => caseIds.has(x.truck_case_id || x.case_id)),
    categories: all.categories.filter((x: any) => all.expenses.some((e: any) => caseIds.has(e.truck_case_id) && e.category_id === x.id))
  };
  if (!cases.length) throw new Error('پرونده جدیدِ ارسال‌نشده‌ای برای ساخت بسته وجود ندارد.');
  const attachments: DevicePackage['attachments'] = [];
  for (const item of records.attachments || []) if (item.blob instanceof Blob) attachments.push({
    id: item.id, blob_base64: bytesToBase64(await item.blob.arrayBuffer()),
    mime_type: item.blob.type || 'application/octet-stream', filename: item.filename || item.original_name || 'attachment'
  });
  return { format: 'GOMROK_DEVICE_PACKAGE', schema_version: 1, package_id: crypto.randomUUID(),
    source_device_id: getLocalDeviceId(), created_at: new Date().toISOString(), records, attachments };
}

export function downloadDevicePackage(pkg: EncryptedDevicePackage) {
  const blob = new Blob([JSON.stringify(pkg)], { type: 'application/vnd.gomrok.encrypted-device-package+json' });
  const url = URL.createObjectURL(blob); const a = document.createElement('a');
  a.href = url; a.download = `gomrok-transfer-${pkg.created_at.slice(0, 10)}.gtruck`;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1500);
}


function toBase64(bytes: Uint8Array): string {
  let binary=''; for(let i=0;i<bytes.length;i+=0x8000) binary+=String.fromCharCode(...bytes.subarray(i,i+0x8000));
  return btoa(binary);
}
function fromBase64(value: string): Uint8Array {
  const binary=atob(value); const out=new Uint8Array(binary.length);
  for(let i=0;i<binary.length;i++) out[i]=binary.charCodeAt(i);
  return out;
}
async function deriveTransferKey(passphrase: string, salt: Uint8Array, iterations: number) {
  const material=await crypto.subtle.importKey('raw',new TextEncoder().encode(passphrase),'PBKDF2',false,['deriveKey']);
  return crypto.subtle.deriveKey({name:'PBKDF2',salt:salt as BufferSource,iterations,hash:'SHA-256'},material,{name:'AES-GCM',length:256},false,['encrypt','decrypt']);
}
export async function encryptDevicePackage(pkg: DevicePackage, passphrase: string): Promise<EncryptedDevicePackage> {
  if(passphrase.length<12) throw new Error('رمز بسته باید حداقل ۱۲ نویسه باشد.');
  const salt=crypto.getRandomValues(new Uint8Array(16)); const iv=crypto.getRandomValues(new Uint8Array(12)); const iterations=310000;
  const key=await deriveTransferKey(passphrase,salt,iterations);
  const plaintext=new TextEncoder().encode(JSON.stringify(pkg));
  const ciphertext=await crypto.subtle.encrypt({name:'AES-GCM',iv:iv as BufferSource},key,plaintext);
  return {format:'GOMROK_ENCRYPTED_PACKAGE',schema_version:1,kdf:'PBKDF2-SHA256',iterations,salt:toBase64(salt),iv:toBase64(iv),ciphertext:toBase64(new Uint8Array(ciphertext)),created_at:new Date().toISOString()};
}
export async function decryptDevicePackage(envelope: EncryptedDevicePackage, passphrase: string): Promise<DevicePackage> {
  if(!envelope || envelope.format!=='GOMROK_ENCRYPTED_PACKAGE' || envelope.schema_version!==1 || envelope.kdf!=='PBKDF2-SHA256' || envelope.iterations!==310000) throw new Error('قالب رمزگذاری‌شده پشتیبانی نمی‌شود.');
  if(passphrase.length<12) throw new Error('رمز بسته را وارد کنید (حداقل ۱۲ نویسه).');
  try {
    const key=await deriveTransferKey(passphrase,fromBase64(envelope.salt),envelope.iterations);
    const clear=await crypto.subtle.decrypt({name:'AES-GCM',iv:fromBase64(envelope.iv) as BufferSource},key,fromBase64(envelope.ciphertext) as BufferSource);
    return JSON.parse(new TextDecoder().decode(clear)) as DevicePackage;
  } catch { throw new Error('رمز بسته اشتباه است یا فایل دستکاری/خراب شده است.'); }
}

/** Stage only: no operational store is changed until an authorized desktop user approves a record. */
export async function stageDevicePackage(pkg: DevicePackage) {
  if (!pkg || pkg.format !== 'GOMROK_DEVICE_PACKAGE' || pkg.schema_version !== 1 || !pkg.package_id || !pkg.records || !Array.isArray(pkg.records.cases)) {
    throw new Error('قالب بسته اطلاعات معتبر نیست یا نسخه آن پشتیبانی نمی‌شود.');
  }
  if (new Blob([JSON.stringify(pkg)]).size > MAX_PACKAGE_BYTES) throw new Error('حجم بسته بیشتر از ۵۰ مگابایت است.');
  const db = await localDB();
  const already = await db.get('meta', `imported_package:${pkg.package_id}`);
  if (already) throw new Error('این بسته قبلاً وارد سامانه شده است.');
  const blobMap = new Map<string, Blob>();
  for (const a of pkg.attachments || []) {
    if (!a.id || typeof a.blob_base64 !== 'string') throw new Error('پیوست بسته ساختار معتبر ندارد.');
    blobMap.set(a.id, base64ToBlob(a.blob_base64, a.mime_type || 'application/octet-stream'));
  }
  const existingImports = await db.getAll('imports');
  const seenCaseIds = new Set(existingImports.filter((x: any) => x.status !== 'REJECTED').map((x: any) => x.case_record?.id));
  const incomingIds = pkg.records.cases.filter((x:any)=>x?.id).map((x:any)=>x.id);
  const duplicateId = incomingIds.find((id:string,index:number)=>incomingIds.indexOf(id)!==index || seenCaseIds.has(id));
  if (duplicateId) throw new Error(`پرونده با شناسه ${duplicateId} قبلاً وارد یا بررسی شده است؛ از ارسال مجدد همان پرونده خودداری کنید.`);
  const drivers = pkg.records.drivers || []; const owners = pkg.records.owners || [];
  const expenses = pkg.records.expenses || []; const attachments = pkg.records.attachments || [];
  const tx = db.transaction('imports', 'readwrite');
  let staged = 0;
  for (const c of pkg.records.cases) {
    if (!c?.id) continue;
    const item = {
      id: `${pkg.package_id}:${c.id}`, package_id: pkg.package_id, source_device_id: pkg.source_device_id,
      package_created_at: pkg.created_at, imported_at: new Date().toISOString(), status: 'PENDING_REVIEW',
      case_record: structuredClone(c),
      driver_record: drivers.find((x: any) => x.id === c.driver_id) || c.driver || null,
      owner_record: owners.find((x: any) => x.id === c.cargo_owner_id) || c.cargo_owner || null,
      expense_records: expenses.filter((x: any) => x.truck_case_id === c.id || x.case_id === c.id).map((x: any) => structuredClone(x)),
      attachment_records: attachments.filter((x: any) => x.truck_case_id === c.id || x.case_id === c.id).map((x: any) => ({
        ...structuredClone(x), blob: blobMap.get(x.id) || null, filename: x.filename || x.original_name || 'attachment'
      })),
      review_note: '', approved_at: null, approved_by: null
    };
    await tx.store.put(item); staged++;
  }
  await tx.done;
  await db.put('meta', { imported_at: new Date().toISOString(), staged }, `imported_package:${pkg.package_id}`);
  return { staged, packageId: pkg.package_id };
}

export function parseDevicePackage(text: string): DevicePackage {
  let value: any;
  try { value = JSON.parse(text); } catch { throw new Error('فایل انتخاب‌شده JSON معتبر نیست.'); }
  return value as DevicePackage;
}
