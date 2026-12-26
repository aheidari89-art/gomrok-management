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

const ROLE_NAMES: Record<string, string> = {
  ADMIN: 'مدیر سیستم', OPERATIONS_MANAGER: 'مدیر عملیات', RECORDER: 'ثبت‌کننده', ACCOUNTING: 'حسابداری',
};

export default function SystemsPage() {
  const [systems, setSystems] = useState<SystemRow[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [members, setMembers] = useState<MemberRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const systemList = await api<SystemRow[]>('/systems');
      setSystems(systemList);
      setSelectedId((previous) => previous || systemList.find((item) => item.is_default)?.id || systemList[0]?.id || '');
    } catch (error: any) {
      setMessage(error?.message || 'دریافت فهرست سیستم‌ها انجام نشد.');
    } finally { setLoading(false); }
  }, []);

  const loadMembers = useCallback(async (systemId: string) => {
    if (!systemId) { setMembers([]); return; }
    try { setMembers(await api<MemberRow[]>(`/systems/${systemId}/members`)); }
    catch (error: any) { setMessage(error?.message || 'دریافت کاربران سیستم انجام نشد.'); }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { void loadMembers(selectedId); }, [selectedId, loadMembers]);

  async function createSystem(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const formData = new FormData(form);
    const body = {
      name: String(formData.get('name') || '').trim(),
      slug: String(formData.get('slug') || '').trim() || undefined,
      admin_full_name: String(formData.get('admin_full_name') || '').trim(),
      admin_username: String(formData.get('admin_username') || '').trim().toLowerCase(),
      admin_password: String(formData.get('admin_password') || ''),
    };
    setBusy('create'); setMessage('');
    try {
      const created = await api<SystemRow>('/systems', { method: 'POST', body: JSON.stringify(body) });
      form.reset();
      await load();
      setSelectedId(created.id);
      setMessage(`سیستم «${created.name}» با دیتابیس و حساب مدیر مستقل ساخته شد. برای مدیریت آن از حساب خارج شوید و در صفحه ورود همین سیستم را با حساب مدیر جدید انتخاب کنید.`);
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

  async function saveMember(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedId) return;
    const form = event.currentTarget;
    const formData = new FormData(form);
    const username = String(formData.get('username') || '').trim().toLowerCase();
    const role = String(formData.get('role') || '');
    const password = String(formData.get('password') || '');
    const fullName = String(formData.get('full_name') || '').trim();
    if (!username) { setMessage('نام کاربری را وارد کنید.'); return; }
    setBusy('member'); setMessage('');
    try {
      await api(`/systems/${selectedId}/members`, {
        method: 'POST',
        body: JSON.stringify({
          username, full_name: fullName || undefined, role: role || undefined,
          password: password || undefined,
        }),
      });
      form.reset();
      await Promise.all([load(), loadMembers(selectedId)]);
      setMessage('حساب کاربری در این سیستم ذخیره شد. این کاربر فقط به همین سیستم دسترسی دارد.');
    } catch (error: any) { setMessage(error?.message || 'ذخیره کاربر انجام نشد.'); }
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

  return (
    <section className="content systems-page">
      <div className="page-title">
        <div>
          <h1>سیستم‌ها و سازمان‌ها</h1>
          <p>هر سیستم دیتابیس و کاربران مستقل خود را دارد؛ هر کاربر فقط به یک سیستم تعلق دارد و بین سیستم‌ها مشترک نیست.</p>
        </div>
        <button className="secondary" onClick={() => void load()} disabled={loading}>بازخوانی</button>
      </div>
      {message && <div className="notice" role="status">{message}</div>}

      <div className="settings-grid">
        <form className="panel form-panel" onSubmit={createSystem}>
          <h2>ساخت سیستم جدید</h2>
          <div className="form-grid one-col">
            <label>نام سیستم / سازمان *
              <input name="name" required minLength={2} maxLength={160} placeholder="مثلاً شرکت ساختمانی آقای حیدری" />
            </label>
            <label>شناسه انگلیسی (اختیاری)
              <input name="slug" dir="ltr" maxLength={40} placeholder="مثلاً building" pattern="[a-z0-9][a-z0-9_\-]{0,39}" />
              <small>در صورت خالی گذاشتن، شناسه خودکار ساخته می‌شود. برای ورود، همین سیستم در صفحه ورود انتخاب می‌شود.</small>
            </label>
            <label>نام کامل مدیر این سیستم *
              <input name="admin_full_name" required minLength={2} maxLength={160} placeholder="مثلاً آقای حیدری" />
            </label>
            <label>نام کاربری مدیر این سیستم *
              <input name="admin_username" dir="ltr" required minLength={3} maxLength={80} placeholder="heydari-admin" pattern="[a-z0-9_\-]{3,80}" />
              <small>این نام کاربری فقط در همین سیستم ثبت می‌شود و در سیستم دیگری قابل استفاده نیست.</small>
            </label>
            <label>رمز عبور مدیر این سیستم *
              <input name="admin_password" type="password" required autoComplete="new-password" />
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
                <thead><tr><th>نام سیستم</th><th>شناسه</th><th>دیتابیس</th><th>کاربران</th><th>وضعیت</th><th></th></tr></thead>
                <tbody>
                  {systems.map((system) => (
                    <tr key={system.id} className={system.id === selectedId ? 'selected-row' : undefined}>
                      <td>{system.name}{system.is_default && <small className="block-muted">سیستم اصلی</small>}</td>
                      <td className="mono" dir="ltr">{system.slug}</td>
                      <td>{system.database_type === 'postgresql' ? 'PostgreSQL' : system.database_type === 'sqlite' ? 'SQLite' : system.database_type || '—'}</td>
                      <td>{system.member_count}</td>
                      <td>{system.is_active ? 'فعال' : 'غیرفعال'}</td>
                      <td>
                        <button type="button" className="small-button" onClick={() => setSelectedId(system.id)}>کاربران</button>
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
            <div><h2>کاربران «{selected.name}»</h2><p>حساب‌های کاربری این سیستم فقط در دیتابیس همین سیستم ساخته می‌شوند و با سیستم‌های دیگر مشترک نیستند.</p></div>
          </div>
          <form className="form-grid members-form" onSubmit={saveMember} style={{ marginBottom: 14 }}>
            <label>نام کامل {selected.is_default ? '' : 'کاربر جدید'}
              <input name="full_name" maxLength={160} placeholder="نام و نام خانوادگی" />
            </label>
            <label>نام کاربری *
              <input name="username" dir="ltr" required minLength={3} maxLength={80} placeholder="username" pattern="[a-z0-9_\-]{3,80}" />
            </label>
            <label>رمز عبور
              <input name="password" type="password" autoComplete="new-password" placeholder="برای کاربر جدید الزامی است" />
            </label>
            <label>نقش
              <select name="role" defaultValue="RECORDER">
                {Object.entries(ROLE_NAMES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
            </label>
            <div className="form-actions">
              <button className="primary" type="submit" disabled={busy === 'member'}>
                {busy === 'member' ? 'در حال ذخیره…' : 'ساخت / ویرایش کاربر'}
              </button>
            </div>
          </form>
          <p className="muted">برای ویرایش نقش یا تغییر رمز یک کاربر همین سیستم، نام کاربری او را دوباره وارد کنید. نام کاربری تکراری در سیستم دیگر پذیرفته نمی‌شود.</p>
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
          ) : <p className="muted">کاربری برای این سیستم ثبت نشده است.</p>}
        </div>
      )}
    </section>
  );
}
