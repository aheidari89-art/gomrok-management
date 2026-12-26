import { useEffect, useState } from 'react';
import { fetchSystemLabels, saveSystemLabels, type LabelSet } from './services/labels';

/** Per-system editable titles used in screens, messages, Excel and PDF outputs. */
export default function LabelsPage({ onSaved }: { onSaved: (data: LabelSet) => void }) {
  const [data, setData] = useState<LabelSet | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    fetchSystemLabels()
      .then(result => {
        if (cancelled) return;
        setData(result); setDraft({ ...result.labels }); onSaved(result);
      })
      .catch((err: any) => { if (!cancelled) setError(err.message || 'خواندن عناوین انجام نشد.'); });
    return () => { cancelled = true; };
  }, []);

  async function save() {
    setBusy(true); setError(''); setMessage('');
    try {
      const result = await saveSystemLabels(draft);
      setData(result); setDraft({ ...result.labels }); onSaved(result);
      setMessage('عناوین ذخیره شد و در همه بخش‌ها اعمال می‌شود.');
    } catch (err: any) {
      setError(err.message || 'ذخیره عناوین انجام نشد.');
    } finally { setBusy(false); }
  }

  const resetOne = (key: string, defaultValue: string) => setDraft(old => ({ ...old, [key]: defaultValue }));
  const resetAll = () => { if (data) setDraft({ ...data.defaults }); };

  return <section className="content">
    <div className="page-title">
      <div><h1>عناوین و برچسب‌ها</h1>
        <p>عنوان‌های این سیستم را تغییر دهید؛ مثلاً «تریلی» را به نام پروژه خود عوض کنید. همین عنوان‌ها در صفحه‌ها، پیام‌ها، Excel و PDF استفاده می‌شوند.</p></div>
      <div className="inline-actions">
        <button className="secondary" type="button" onClick={resetAll} disabled={!data || busy}>بازگشت همه به پیش‌فرض</button>
        <button className="primary" type="button" onClick={save} disabled={!data || busy}>{busy ? 'در حال ذخیره…' : 'ذخیره عناوین'}</button>
      </div>
    </div>
    {message && <div className="notice" role="status"><span>{message}</span><button type="button" onClick={() => setMessage('')}>×</button></div>}
    {error && <div className="error" role="alert">{error}</div>}
    <div className="panel">
      <div className="panel-head"><div><h2>عنوان‌های قابل تغییر این سیستم</h2>
        <p>هر سیستم عنوان‌های مستقل خودش را دارد. مدیر سیستم و مدیر عملیات می‌توانند آن‌ها را تغییر دهند.</p></div></div>
      {!data && !error ? <p className="muted">در حال بارگذاری…</p> : data ? <div className="table-wrap"><table>
        <thead><tr><th>عنوان پیش‌فرض</th><th>عنوان فعلی</th><th>وضعیت</th><th></th></tr></thead>
        <tbody>{data.items.map(item => <tr key={item.key}>
          <td><b>{item.default_value}</b></td>
          <td><input aria-label={`عنوان ${item.default_value}`} value={draft[item.key] ?? ''} maxLength={120}
            onChange={e => setDraft(old => ({ ...old, [item.key]: e.target.value }))}
            placeholder={item.default_value} style={{ width: '100%' }} /></td>
          <td>{item.customized ? 'تغییر‌یافته' : 'پیش‌فرض'}</td>
          <td><button className="small-button" type="button" disabled={busy || draft[item.key] === item.default_value}
            onClick={() => resetOne(item.key, item.default_value)}>بازگشت به پیش‌فرض</button></td>
        </tr>)}</tbody>
      </table></div> : null}
      {data && <p className="muted" style={{ marginTop: 10 }}>خالی گذاشتن هر عنوان، آن را به مقدار پیش‌فرض برمی‌گرداند. این تغییرها فقط روی همین سیستم اعمال می‌شود.</p>}
    </div>
  </section>;
}
