import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles.css';
import { ErrorBoundary, ErrorToaster } from './ErrorUi';
import { installErrorCapture } from './services/errors';

installErrorCapture();

// Service workers only work over http(s); the Electron build loads file:// and must skip it.
if ('serviceWorker' in navigator && /^https?:$/.test(window.location.protocol))
  window.addEventListener('load', () => navigator.serviceWorker.register('./sw.js').catch(console.error));

ReactDOM.createRoot(document.getElementById('root')!).render(<React.StrictMode><ErrorBoundary><App /></ErrorBoundary><ErrorToaster /></React.StrictMode>);
