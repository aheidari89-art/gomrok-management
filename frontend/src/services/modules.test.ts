import { describe, expect, it } from 'vitest';
import type { User } from '../types';
import {
  allModuleSelections, canSeeModule, canSeeSection, compactAllowedModules, expandAllowedModules,
  moduleSectionKey, type ModuleRules,
} from './modules';

const rules: ModuleRules = {};
const baseUser: User = { id: 'u1', username: 'user1', full_name: 'کاربر', role: 'RECORDER' };

describe('module sub-sections', () => {
  it('shows every sub-section when the user has no per-user restriction', () => {
    expect(canSeeSection({ ...baseUser, allowed_modules: null }, rules, 'reports', 'bank')).toBe(true);
    expect(canSeeSection(baseUser, rules, 'reports', 'aging')).toBe(true);
  });

  it('keeps legacy module-only values showing all of that module', () => {
    const user = { ...baseUser, allowed_modules: ['reports'] };
    expect(canSeeSection(user, rules, 'reports', 'bank')).toBe(true);
    expect(canSeeSection(user, rules, 'reports', 'aging')).toBe(true);
    expect(canSeeSection(user, rules, 'banks', 'accounts')).toBe(false);
    expect(canSeeModule(user, rules, 'reports')).toBe(true);
  });

  it('limits a module to its selected sub-sections', () => {
    const user = { ...baseUser, allowed_modules: ['reports', 'reports:bank'] };
    expect(canSeeSection(user, rules, 'reports', 'bank')).toBe(true);
    expect(canSeeSection(user, rules, 'reports', 'aging')).toBe(false);
  });

  it('applies the global module rule to sub-sections', () => {
    const user = { ...baseUser, allowed_modules: ['reports', 'reports:bank'] };
    expect(canSeeSection(user, { reports: { enabled: false, users: null } }, 'reports', 'bank')).toBe(false);
    expect(canSeeSection(user, { reports: { enabled: true, users: ['someone-else'] } }, 'reports', 'bank')).toBe(false);
  });

  it('always shows sub-sections to an admin when the module is visible', () => {
    const admin: User = { ...baseUser, role: 'ADMIN', allowed_modules: ['reports'] };
    expect(canSeeSection(admin, rules, 'reports', 'bank')).toBe(true);
  });

  it('expands legacy values and compacts all-selected modules back to the module key', () => {
    const expanded = expandAllowedModules(['reports']);
    expect(expanded).toContain(moduleSectionKey('reports', 'bank'));
    expect(expanded).toContain(moduleSectionKey('reports', 'aging'));
    expect(expandAllowedModules(null).sort()).toEqual(allModuleSelections().sort());

    const full = compactAllowedModules(expandAllowedModules(['reports']));
    expect(full).toEqual(['reports']);

    const partial = compactAllowedModules(expandAllowedModules(['reports', 'reports:bank']));
    expect(partial).toEqual(['reports', 'reports:bank']);
  });

  it('drops a module when none of its sub-sections are selected', () => {
    const selected = expandAllowedModules(['reports']).filter(k => !k.startsWith('reports:'));
    expect(compactAllowedModules(selected)).toEqual([]);
  });
});
