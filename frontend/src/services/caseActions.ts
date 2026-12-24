/** Which status actions a user may run on a trailer file, and who acts next. One place so every section shows the same buttons. */
export type CaseAction = { to: string; label: string; kind: 'primary' | 'secondary'; confirm?: string };

const MANAGERS = ['ADMIN', 'OPERATIONS_MANAGER'];

const BY_STATUS: Record<string, CaseAction[]> = {
  OPEN: [{ to: 'IN_PROGRESS', label: 'شروع عملیات', kind: 'secondary' }],
  IN_PROGRESS: [
    { to: 'READY_FOR_ACCOUNTING', label: 'آماده حسابداری', kind: 'primary' },
    { to: 'OPEN', label: 'بازگشت به باز', kind: 'secondary', confirm: 'پرونده به وضعیت «باز» برگردد؟' },
  ],
  READY_FOR_ACCOUNTING: [{ to: 'IN_PROGRESS', label: 'بازگشت به در حال ترخیص', kind: 'secondary', confirm: 'پرونده از «آماده حسابداری» به «در حال ترخیص» برگردد تا اصلاح شود؟' }],
  EXPORTED: [{ to: 'CLOSED', label: 'بستن پرونده', kind: 'secondary' }],
  CLOSED: [],
};

const NEXT_STEP: Record<string, string> = {
  OPEN: 'ثبت‌کننده ورود ثبت شده است؛ ثبت‌کننده یا مدیر عملیات می‌تواند «شروع عملیات» را بزند.',
  IN_PROGRESS: 'کاربر محوطه هزینه‌ها را ثبت می‌کند؛ سپس ثبت‌کننده یا مدیر عملیات پرونده را «آماده حسابداری» می‌کند.',
  READY_FOR_ACCOUNTING: 'حسابداری اسناد را تأیید و در بخش «صندوق حسابداری» برای حسابدار مربوط ارسال می‌شود.',
  EXPORTED: 'به حسابداری ارسال شد؛ مدیر عملیات می‌تواند پرونده را ببندد.',
  CLOSED: 'پرونده بسته شده و کاری باقی نمانده است.',
};

export function caseActions(role: string | undefined, status: string): CaseAction[] {
  if (role === 'RECORDER') {
    if (status === 'OPEN') return BY_STATUS.OPEN;
    if (status === 'IN_PROGRESS') return BY_STATUS.IN_PROGRESS.filter(a => a.to === 'READY_FOR_ACCOUNTING');
    return [];
  }
  if (role === 'ACCOUNTING') return status === 'READY_FOR_ACCOUNTING' || status === 'EXPORTED' ? (BY_STATUS[status] || []) : [];
  if (!role || !MANAGERS.includes(role)) return [];
  return BY_STATUS[status] || [];
}

// Single-user edition: one person does every step, so the hints name the action, not the role.
const NEXT_STEP_SINGLE: Record<string, string> = {
  OPEN: 'ورود ثبت شده است؛ با «شروع عملیات» ترخیص را آغاز کنید.',
  IN_PROGRESS: 'هزینه‌ها و مدارک را ثبت کنید؛ سپس پرونده را «آماده حسابداری» کنید.',
  READY_FOR_ACCOUNTING: 'در بخش «صندوق حسابداری» بسته Excel + ZIP را بسازید.',
  EXPORTED: 'بسته حسابداری ساخته شد؛ در پایان می‌توانید پرونده را ببندید.',
  CLOSED: 'پرونده بسته شده و کاری باقی نمانده است.',
};

export function caseNextStep(status: string, singleUser = false): string { return (singleUser ? NEXT_STEP_SINGLE : NEXT_STEP)[status] || ''; }
