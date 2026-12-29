import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';
import { ErrorBoundary, ErrorToaster } from './ErrorUi';
import { installErrorCapture } from './services/errors';

const sentryDsn = import.meta.env.VITE_SENTRY_DSN;
if (sentryDsn) {
  // Keep the error SDK out of the initial bundle; it loads only on deployments that configure Sentry.
  void import('@sentry/react').then(Sentry => {
    Sentry.init({ dsn: sentryDsn, environment: import.meta.env.MODE, tracesSampleRate: 0 });
  }).catch(() => undefined);
}

installErrorCapture();

// The Windows desktop build uses softer, translucent surfaces. Web and Android keep the plain theme.
if ((window as unknown as { gomrokDesktop?: unknown }).gomrokDesktop) document.documentElement.classList.add('desktop-ui');

// Service workers only work over http(s); the Electron build loads file:// and must skip it.
if ('serviceWorker' in navigator && /^https?:$/.test(window.location.protocol))
  window.addEventListener('load', () => navigator.serviceWorker.register('./sw.js').catch(console.error));

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><ErrorBoundary><App /></ErrorBoundary><ErrorToaster /></React.StrictMode>);
