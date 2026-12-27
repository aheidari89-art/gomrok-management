import { api } from './api';
import type { User } from '../types';

/** Menu sections the admin can show or hide, globally and per user. */
export const MODULES: { key: string; label: string }[] = [
  { key: 'dashboard', label: 'داشبورد' }, { key: 'cases', label: 'پرونده‌های تریلی' }, { key: 'new-case', label: 'ثبت تریلی جدید' },
  { key: 'expense', label: 'ثبت سریع هزینه' }, { key: 'receipt', label: 'ثبت واریزی' }, { key: 'banks', label: 'حساب‌های بانکی و صورتحساب' }, { key: 'accounting', label: 'صندوق حسابداری' }, { key: 'transfer', label: 'ارسال اطلاعات روزانه' },
  { key: 'imports', label: 'دریافت و تأیید گوشی' }, { key: 'sync', label: 'صف همگام‌سازی' }, { key: 'reports', label: 'گزارش‌ها' },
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
