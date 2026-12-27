import { api, getSystemSlug } from './api';

export type LabelItem = { key: string; value: string; default_value: string; customized: boolean };
export type LabelSet = { labels: Record<string, string>; defaults: Record<string, string>; items: LabelItem[] };

const CACHE_PREFIX = 'gm_system_labels:';
let current: LabelSet | null = null;
let pattern: RegExp | null = null;
let replacements: Record<string, string> = {};

function escapeRegExp(value: string) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function rebuild() {
  if (!current) { pattern = null; replacements = {}; return; }
  const { labels, defaults } = current;
  const pairs = Object.keys(defaults)
    .filter(key => labels[key] && labels[key] !== defaults[key])
    .map(key => [defaults[key], labels[key]] as const);
  const all: Record<string, string> = {};
  for (const [from, to] of pairs) all[from] = to;
  // Keep custom titles that contain a default title, so tr(tr(text)) stays stable.
  const defaultValueList = Object.values(defaults);
  for (const [, to] of pairs) {
    if (!(to in all) && defaultValueList.some(value => to.includes(value))) all[to] = to;
  }
  const tokens = Object.keys(all).sort((a, b) => b.length - a.length);
  replacements = all;
  pattern = tokens.length ? new RegExp(tokens.map(escapeRegExp).join('|'), 'g') : null;
}

function escapeHtml(value: string) {
  return value.replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch] ?? ch));
}

/** Replace default titles with this system's titles in one pass. Safe when called twice. */
export function tr(text: string): string {
  if (!text || !pattern) return text;
  return text.replace(pattern, match => replacements[match] ?? match);
}

/** Localize print HTML: replacement titles are escaped so a custom title cannot inject markup. */
export function trHtml(text: string): string {
  if (!text || !pattern) return text;
  return text.replace(pattern, match => escapeHtml(replacements[match] ?? match));
}

export function setActiveLabels(data: LabelSet | null, slug?: string) {
  current = data;
  rebuild();
  if (!data) return;
  try { localStorage.setItem(`${CACHE_PREFIX}${slug || getSystemSlug() || 'default'}`, JSON.stringify(data)); } catch { /* storage unavailable */ }
}

export function loadCachedLabels(slug?: string): LabelSet | null {
  try {
    const raw = localStorage.getItem(`${CACHE_PREFIX}${slug || getSystemSlug() || 'default'}`);
    if (!raw) return null;
    const data = JSON.parse(raw);
    return data && data.labels && data.defaults ? data : null;
  } catch { return null; }
}

export async function fetchSystemLabels(): Promise<LabelSet> {
  return api<LabelSet>('/system/labels');
}

export async function saveSystemLabels(labels: Record<string, string>): Promise<LabelSet & { message?: string }> {
  return api<LabelSet & { message?: string }>('/system/labels', { method: 'PUT', body: JSON.stringify({ labels }) });
}
