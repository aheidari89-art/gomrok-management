import { api } from './api';
import type { User } from '../types';

export type ModuleSection = { key: string; label: string };
export type ModuleDefinition = { key: string; label: string; sections?: ModuleSection[] };

/** Menu sections and their inner sub-sections; the admin can show or hide each one globally and per user. */
export const MODULES: ModuleDefinition[] = [
  { key: 'dashboard', label: 'داشبورد', sections: [
    { key: 'summary', label: 'کارت‌های آماری و مقایسه دوره‌ها' },
    { key: 'trend', label: 'نمودار روند ۱۲ ماه اخیر' },
    { key: 'stalled', label: 'هشدار پرونده‌های معطل' },
    { key: 'recent', label: 'آخرین پرونده‌ها' },
    { key: 'debtors', label: 'پرونده‌های بدهکار' },
    { key: 'shortcuts', label: 'میانبرها و وضعیت صف' },
  ] },
  { key: 'cases', label: 'پرونده‌های تریلی' },
  { key: 'new-case', label: 'ثبت تریلی جدید' },
  { key: 'expense', label: 'ثبت سریع هزینه', sections: [
    { key: 'breakdown', label: 'ریز هزینه‌های تریلی' },
  ] },
  { key: 'receipt', label: 'ثبت واریزی', sections: [
    { key: 'history', label: 'واریزی‌های این پرونده' },
  ] },
  { key: 'banks', label: 'حساب‌های بانکی و صورتحساب', sections: [
    { key: 'accounts', label: 'حساب‌های بانکی' },
    { key: 'lines', label: 'ثبت و مدیریت صورتحساب' },
    { key: 'import', label: 'ایمپورت صورت‌حساب بانکی' },
  ] },
  { key: 'accounting', label: 'صندوق حسابداری', sections: [
    { key: 'send', label: 'ارسال به حسابدار / ساخت بسته' },
    { key: 'batches', label: 'بسته‌های حسابداری' },
    { key: 'ack', label: 'تأیید دریافت بسته' },
    { key: 'requests', label: 'درخواست‌های حذف' },
  ] },
  { key: 'transfer', label: 'ارسال اطلاعات روزانه', sections: [
    { key: 'receive', label: 'بسته‌های دریافتی صندوق حسابداری' },
    { key: 'send', label: 'ساخت بسته انتقال برای رایانه' },
  ] },
  { key: 'imports', label: 'دریافت و تأیید گوشی' },
  { key: 'sync', label: 'صف همگام‌سازی' },
  { key: 'reports', label: 'گزارش‌ها', sections: [
    { key: 'expenses', label: 'خلاصه هزینه‌ها' },
    { key: 'cases', label: 'گزارش پرونده‌ها و هزینه‌ها' },
    { key: 'owner-profit', label: 'سود صاحب بار' },
    { key: 'incomplete', label: 'هزینه‌های فاقد سند اجباری' },
    { key: 'bank', label: 'گزارش حساب‌های بانکی' },
    { key: 'reconciliation', label: 'مغایرت‌گیری بانکی' },
    { key: 'health', label: 'سلامت داده' },
    { key: 'aging', label: 'سن بدهی و مطالبات' },
    { key: 'breakdown', label: 'گزارش تفکیکی پرونده‌ها' },
    { key: 'profit', label: 'گزارش سود و زیان پرونده‌ها' },
  ] },
  { key: 'diagnostics', label: 'عیب‌یابی' },
];

export type ModuleRule = { enabled: boolean; users: string[] | null };
export type ModuleRules = Record<string, ModuleRule>;
const RULES_KEY = 'gm_module_rules';

export function loadModuleRules(): ModuleRules {
  try { return JSON.parse(localStorage.getItem(RULES_KEY) || '{}'); } catch { return {}; }
}

export async function fetchModuleRules(): Promise<ModuleRules> {
  const data = await api<{ modules: ModuleRules }>('/settings/modules');
  localStorage.setItem(RULES_KEY, JSON.stringify(data.modules));
  return data.modules;
}

export function moduleSectionKey(moduleKey: string, sectionKey: string): string {
  return `${moduleKey}:${sectionKey}`;
}

/** Every module and sub-section key; used when a user is allowed to see all sections. */
export function allModuleSelections(): string[] {
  return MODULES.flatMap(m => [m.key, ...(m.sections || []).map(s => moduleSectionKey(m.key, s.key))]);
}

/** Expand a saved value so every visible sub-section has its own key. Null, or a module key without sub-keys, means all. */
export function expandAllowedModules(value: string[] | null): string[] {
  if (value === null) return allModuleSelections();
  const selected = new Set(value);
  for (const mod of MODULES) {
    if (!mod.sections?.length || !selected.has(mod.key)) continue;
    const hasOwnSections = mod.sections.some(s => selected.has(moduleSectionKey(mod.key, s.key)));
    if (!hasOwnSections) mod.sections.forEach(s => selected.add(moduleSectionKey(mod.key, s.key)));
  }
  return [...selected];
}

/**
 * Compact a selection before saving: choosing every sub-section keeps only the module key, and a module
 * with no chosen sub-section is dropped (it has nothing visible to show).
 */
export function compactAllowedModules(values: string[]): string[] {
  const selected = new Set(values);
  const result: string[] = [];
  for (const mod of MODULES) {
    if (!selected.has(mod.key)) continue;
    if (!mod.sections?.length) { result.push(mod.key); continue; }
    const chosen = mod.sections.filter(s => selected.has(moduleSectionKey(mod.key, s.key)));
    if (!chosen.length) continue;
    result.push(mod.key);
    if (chosen.length < mod.sections.length) chosen.forEach(s => result.push(moduleSectionKey(mod.key, s.key)));
  }
  return result;
}

/** Admin rules decide which sections show: a section can be off for everyone, limited to chosen users, or limited per user. */
export function canSeeModule(user: User | null, rules: ModuleRules, key: string): boolean {
  if (!user) return false;
  if (key === 'users' || key === 'settings') return user.role === 'ADMIN';
  const rule = rules[key];
  if (rule && rule.enabled === false) return false;
  if (user.role === 'ADMIN') return true;
  if (rule?.users && !rule.users.includes(user.id)) return false;
  if (user.allowed_modules && !user.allowed_modules.includes(key)) return false;
  return true;
}

/** A sub-section shows only when its module shows and the user's selection includes it. */
export function canSeeSection(user: User | null, rules: ModuleRules, moduleKey: string, sectionKey: string): boolean {
  if (!canSeeModule(user, rules, moduleKey) || !user) return false;
  if (user.role === 'ADMIN' || !user.allowed_modules) return true;
  const full = moduleSectionKey(moduleKey, sectionKey);
  const restricted = user.allowed_modules.some(key => key.startsWith(`${moduleKey}:`));
  return restricted ? user.allowed_modules.includes(full) : true;
}
