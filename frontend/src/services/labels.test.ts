import { afterEach, describe, expect, it } from 'vitest';
import { loadCachedLabels, setActiveLabels, tr, trHtml, type LabelSet } from './labels';

const defaults = { truck: 'تریلی', case: 'پرونده' };

function labelSet(truck: string): LabelSet {
  return { labels: { ...defaults, truck }, defaults, items: [] };
}

afterEach(() => {
  setActiveLabels(null);
  localStorage.clear();
});

describe('per-system label cache', () => {
  it('stores labels under the given slug and clears active labels without dropping the cache', () => {
    localStorage.setItem('gm_system_slug', 'org-b');
    setActiveLabels(labelSet('پروژه الف'), 'org-a');
    expect(loadCachedLabels('org-a')?.labels.truck).toBe('پروژه الف');
    expect(loadCachedLabels('org-b')).toBeNull();
    expect(tr('تریلی')).toBe('پروژه الف');

    setActiveLabels(null);
    expect(tr('تریلی')).toBe('تریلی');
    expect(loadCachedLabels('org-a')?.labels.truck).toBe('پروژه الف');
  });

  it('keeps cached titles separate for each system slug', () => {
    setActiveLabels(labelSet('پروژه الف'), 'org-a');
    setActiveLabels(labelSet('پروژه ب'), 'org-b');
    expect(loadCachedLabels('org-a')?.labels.truck).toBe('پروژه الف');
    expect(loadCachedLabels('org-b')?.labels.truck).toBe('پروژه ب');
  });

  it('escapes custom titles when localizing print HTML', () => {
    setActiveLabels(labelSet('<img src=x onerror=alert(1)>&"'), 'org-x');
    expect(trHtml('<p>تریلی و پرونده</p>')).toBe('<p>&lt;img src=x onerror=alert(1)&gt;&amp;&quot; و پرونده</p>');
    expect(tr('تریلی')).toBe('<img src=x onerror=alert(1)>&"');
  });
});
