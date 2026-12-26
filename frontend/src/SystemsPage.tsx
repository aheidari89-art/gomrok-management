import { useCallback, useEffect, useState } from 'react';
import { api } from './services/api';

type SystemRow = {
  id: string; slug: string; name: string; is_active: boolean; is_default: boolean;
  member_count: number; database_type?: string; created_at?: string;
};
type MemberRow = {
  id: string; system_id: string; user_id: string; username: string; full_name: string;
  role: string; is_active: boolean;
};
type UserRow = { id: string; username: string; full_name: string; role: string; is_active: boolean };

const ROLE_NAMES: Record<string, string> = {
  ADMIN: 'مدیر سیستم', OPERATIONS_MANAGER: 'مدیر عملیات', RECORDER: 'ثبت‌کننده', ACCOUNTING: 'حسابداری',
};

export default function SystemsPage() {
  const [systems, setSystems] = useState<SystemRow[]>([]);
  const [users, setUsers] = useState<UserRow[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [members, setMembers] = useState<MemberRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [systemList, userList] = await Promise.all([
        api<SystemRow[]>('/systems'), api<UserRow[]>('/users'),
      ]);
      setSystems(systemList);
      setUsers(userList);
      setSelectedId((previous) => previous || systemList.find((item) => item.is_default)?.id || systemList[0]?.id || '');
    } catch (error: any) {
      setMessage(error?.message || 'دریافت فهرست سیستم‌ها انجام نشد.');
    } finally { setLoading(false); }
  }, []);

  const loadMembers = useCallback(async (systemId: string) => {
    if (!systemId) { setMembers([]); return; }
    try { setMembers(await api<MemberRow[]>(`/systems/${systemId}/members`)); }
    catch (error: any) { setMessage(error?.message || 'دریافت اعضای سیستم انجام نشد.'); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadMembers(selectedId); }, [selectedId, loadMembers]);

  async function createSystem(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const formData = new FormData(form);
    const body: any = {
      name: String(formData.get('name') || '').trim(),
      slug: String(formData.get('slug') || '').trim() || undefined,
    };
    const adminUserId = String(formData.get('admin_user_id') || '');
    if (adminUserId) body.admin_user_id = adminUserId;
    setBusy('create'); setMessage('');
    try {
      const created = await api<SystemRow>('/systems', { method: 'POST', body: JSON.stringify(body) });
      form.reset();
      await load();
      setSelectedId(created.id);
      setMessage(`سیستم «${created.name}» با دیتابیس مستقل ساخته شد. برای ورود به آن از حساب خارج شوید و در صفحه ورود همین سیستم را انتخاب کنید.`);
    } catch (error: any) { setMessage(error?.message || 'ساخت سیستم انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function toggleSystem(system: SystemRow) {
    setBusy(system.id); setMessage('');
    try {
      await api(`/systems/${system.id}`, { method: 'PATCH', body: JSON.stringify({ is_active: !system.is_active }) });
      await load();
      setMessage(system.is_active ? 'سیستم غیرفعال شد و ورود به آن بسته شد.' : 'سیستم دوباره فعال شد.');
    } catch (error: any) { setMessage(error?.message || 'تغییر وضعیت سیستم انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function assignMember(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedId) return;
    const form = event.currentTarget;
    const formData = new FormData(form);
    const userId = String(formData.get('user_id') || '');
    const role = String(formData.get('role') || '');
    if (!userId) { setMessage('یک کاربر را برای تخصیص انتخاب کنید.'); return; }
    setBusy('assign'); setMessage('');
    try {
      await api(`/systems/${selectedId}/members`, {
        method: 'POST', body: JSON.stringify({ user_id: userId, ...(role ? { role } : {}) }),
      });
      form.reset();
      await Promise.all([load(), loadMembers(selectedId)]);
      setMessage('کاربر به این سیستم تخصیص یافت و می‌تواند با همان نام کاربری و رمز وارد شود.');
    } catch (error: any) { setMessage(error?.message || 'تخصیص کاربر انجام نشد.'); }
    finally { setBusy(''); }
  }

  async function removeMember(member: MemberRow) {
    if (!selectedId) return;
    setBusy(member.user_id); setMessage('');
    try {
      await api(`/systems/${selectedId}/members/${member.user_id}`, { method: 'DELETE' });
      await Promise.all([load(), loadMembers(selectedId)]);
      setMessage('عضویت کاربر حذف شد و حساب او در این سیستم غیرفعال شد.');
    } catch (error: any) { setMessage(error?.message || 'حذف عضویت انجام نشد.'); }
    finally { setBusy(''); }
  }

  const selected = systems.find((item) => item.id === selectedId) || null;
  const assignable = users.filter((user) => !members.some((member) => member.user_id === user.id));

  return (
    <section className="content">
      <div className="page-title">
        <div>
          <h1>سیستم‌ها و سازمان‌ها</h1>
          <p>هر سیستم داده‌های مستقل خود را در دیتابیس جداگانه نگه می‌دارد؛ کاربران را از این بخش به سیستم‌ها تخصیص دهید.</p>
        </div>
        <button className="secondary" onClick={() => void load()} disabled={loading}>بازخوانی</button>
      </div>
      {message && <div className="notice" role="status">{message}</div>}

      <div className="settings-grid">
        <form className="panel form-panel" onSubmit={createSystem}>
          <h2>ساخت سیستم جدید</h2>
          <div className="form-grid one-col">
            <label>نام سیستم / سازمان *
              <input name="name" required minLength={2} maxLength={160} placeholder="مثلاً شرکت حمل‌ونقل آقای حیدری" />
            </label>
            <label>شناسه انگلیسی (اختیاری)
              <input name="slug" dir="ltr" maxLength={40} placeholder="مثلاً heydari" pattern="[a-z0-9][a-z0-9_-]{0,39}" />
              <small>در صورت خالی گذاشتن، شناسه خودکار ساخته می‌شود. برای ورود، همین شناسه در صفحه ورود نمایش داده می‌شود.</small>
            </label>
            <label>مدیر سیستم جدید
              <select name="admin_user_id" defaultValue="">
                <option value="">خودم (مدیر فعلی)</option>
                {users.filter((user) => user.is_active).map((user) => (
                  <option key={user.id} value={user.id}>{user.full_name} ({user.username})</option>
                ))}
              </select>
              <small>حساب انتخاب‌شده با همان نام کاربری و رمز فعلی به‌عنوان مدیر سیستم جدید ساخته می‌شود.</small>
            </label>
          </div>
          <button className="primary" type="submit" disabled={busy === 'create'}>
            {busy === 'create' ? 'در حال ساخت پایگاه داده…' : 'ساخت سیستم'}
          </button>
        </form>

        <div className="panel">
          <div className="panel-head">
            <div><h2>فهرست سیستم‌ها</h2><p>{systems.length} سیستم ثبت شده است</p></div>
          </div>
          {systems.length ? (
            <div className="table-wrap">
              <table>
                <thead><tr><th>نام سیستم</th><th>شناسه</th><th>دیتابیس</th><th>اعضا</th><th>وضعیت</th><th></th></tr></thead>
                <tbody>
                  {systems.map((system) => (
                    <tr key={system.id}>
                      <td>{system.name}{system.is_default && <small className="block-muted">سیستم اصلی</small>}</td>
                      <td className="mono" dir="ltr">{system.slug}</td>
                      <td>{system.database_type === 'postgresql' ? 'PostgreSQL' : system.database_type === 'sqlite' ? 'SQLite' : system.database_type || '—'}</td>
                      <td>{system.member_count}</td>
                      <td>{system.is_active ? 'فعال' : 'غیرفعال'}</td>
                      <td>
                        <button type="button" className="small-button" onClick={() => setSelectedId(system.id)}>اعضا</button>
                        {!system.is_default && (
                          <button type="button" className="small-button" disabled={busy === system.id}
                            onClick={() => void toggleSystem(system)}>
                            {system.is_active ? 'غیرفعال‌سازی' : 'فعال‌سازی'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="muted">{loading ? 'در حال بارگذاری…' : 'سیستمی ثبت نشده است.'}</p>}
        </div>
      </div>

      {selected && (
        <div className="panel" style={{ marginTop: 16 }}>
          <div className="panel-head">
            <div><h2>اعضای «{selected.name}»</h2><p>کاربران این سیستم و نقش آن‌ها در همین دیتابیس مستقل ذخیره می‌شود.</p></div>
          </div>
          <form className="inline-actions" onSubmit={assignMember} style={{ marginBottom: 14, flexWrap: 'wrap' }}>
            <select name="user_id" defaultValue="" aria-label="کاربر">
              <option value="">انتخاب کاربر برای تخصیص</option>
              {assignable.map((user) => (
                <option key={user.id} value={user.id}>{user.full_name} ({user.username}) — {ROLE_NAMES[user.role] || user.role}</option>
              ))}
            </select>
            <select name="role" defaultValue="" aria-label="نقش">
              <option value="">نقش فعلی کاربر</option>
              {Object.entries(ROLE_NAMES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <button className="primary" type="submit" disabled={busy === 'assign' || !assignable.length}>
              {busy === 'assign' ? 'در حال تخصیص…' : 'تخصیص به سیستم'}
            </button>
            {!assignable.length && <small className="muted">کاربر تازه‌ای برای تخصیص نیست؛ ابتدا در بخش «کاربران و نشست‌ها» کاربر بسازید.</small>}
          </form>
          {members.length ? (
            <div className="table-wrap">
              <table>
                <thead><tr><th>کاربر</th><th>نام کاربری</th><th>نقش</th><th>وضعیت</th><th></th></tr></thead>
                <tbody>
                  {members.map((member) => (
                    <tr key={member.id}>
                      <td>{member.full_name}</td>
                      <td dir="ltr">{member.username}</td>
                      <td>{ROLE_NAMES[member.role] || member.role}</td>
                      <td>{member.is_active ? 'فعال' : 'غیرفعال'}</td>
                      <td>
                        <button type="button" className="small-button danger" disabled={busy === member.user_id}
                          onClick={() => void removeMember(member)}>حذف عضویت</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="muted">عضوی برای این سیستم ثبت نشده است.</p>}
        </div>
      )}
    </section>
  );
}
