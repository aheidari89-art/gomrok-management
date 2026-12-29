import React, { useEffect, useState } from 'react';
import { type AppError, onAppError, reportAppError } from './services/errors';

/** Banner at the top of the app showing the latest unexpected error. */
export function ErrorToaster() {
  const [err, setErr] = useState<AppError | null>(null);
  useEffect(() => onAppError(setErr), []);
  if (!err) return null;
  return <div className="error-toast" role="alert"><b>خطا:</b> <span>{err.message}</span><button onClick={() => setErr(null)} aria-label="بستن">×</button></div>;
}

/** Keeps a crash in one screen from blanking the whole app. */
export class ErrorBoundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { reportAppError(error); }
  render() {
    if (!this.state.error) return this.props.children;
    return <div className="panel" style={{ margin: 24 }}><h2>این صفحه با خطا روبه‌رو شد</h2><p>{this.state.error.message}</p>
      <p className="muted">خطا در دیده‌بان خطا ثبت شد و مدیر سیستم آن را می‌بیند.</p>
      <button className="primary" onClick={() => location.reload()}>بارگذاری دوباره</button></div>;
  }
}
