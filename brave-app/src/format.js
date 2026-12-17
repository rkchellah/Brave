// Formatting only. The bot computes every number (contract: "Who computes");
// the app formats, groups by day and converts UTC to the phone's local time.

export const money = (v, { sign = false } = {}) => {
  if (v === null || v === undefined) return '–';
  const s = `$${Math.abs(v).toFixed(2)}`;
  if (v < 0) return `-${s}`;
  return sign ? `+${s}` : s;
};

export const pct = (f, digits = 1) =>
  f === null || f === undefined ? '–' : `${(f * 100).toFixed(digits).replace(/\.0$/, '')}%`;

export const num = (v, digits = 2) => (v === null || v === undefined ? '–' : v.toFixed(digits));

export const price = (v, digits) => (v === null || v === undefined ? '–' : v.toFixed(digits));

// Times are stored as ISO UTC strings; shown in the phone's local time.
const pad2 = (n) => String(n).padStart(2, '0');
export const hm = (iso) => {
  if (!iso) return '–';
  const d = new Date(iso);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
};

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const dayMonth = (iso) => {
  const d = new Date(iso);
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
};

const localDayKey = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
export const dayKey = (iso) => localDayKey(new Date(iso));

export const dayLabel = (iso, now) => {
  const d = new Date(iso);
  const today = new Date(now);
  const yesterday = new Date(now - 86400000);
  if (localDayKey(d) === localDayKey(today)) return `Today · ${dayMonth(iso)}`;
  if (localDayKey(d) === localDayKey(yesterday)) return `Yesterday · ${dayMonth(iso)}`;
  return `${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d.getDay()]} · ${dayMonth(iso)}`;
};

export const ago = (ms) => {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s ago`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min ago`;
  return `${Math.floor(m / 60)}h ${m % 60}m ago`;
};

export const duration = (ms) => {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m < 60) return `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
};

export const until = (iso, now) => `in ${duration(new Date(iso) - now)}`;

// The phone's own UTC offset label, e.g. "UTC+2", so local times are never ambiguous.
export const localZone = () => {
  const off = -new Date().getTimezoneOffset();
  if (off === 0) return 'UTC';
  const h = Math.floor(Math.abs(off) / 60);
  const m = Math.abs(off) % 60;
  return `UTC${off > 0 ? '+' : '-'}${h}${m ? `:${pad2(m)}` : ''}`;
};

export const EXIT_LABEL = {
  take_profit: 'take-profit',
  stop_loss: 'stop-loss',
  session_close: 'Friday 17:00 UK close',
  news_exit: 'news exit',
  stop_out: 'stop-out',
  manual: 'manual',
  unknown: 'unknown',
};

export const maskAccount = (login) => {
  const s = String(login ?? '');
  return s.length > 4 ? `••••${s.slice(-4)}` : s;
};

// UK wall-clock time (Europe/London) for session-related times, shown next to
// local time when the phone is not on UK time. Falls back to UTC (= UK in winter).
export const ukHm = (iso) => {
  if (!iso) return '–';
  try {
    return new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/London', hour: '2-digit', minute: '2-digit', hour12: false })
      .format(new Date(iso));
  } catch (e) {
    return new Date(iso).toISOString().slice(11, 16);
  }
};

// "19:00 (17:00 UK)" or just "17:00" when the phone is on UK time.
export const hmUk = (iso) => {
  const l = hm(iso);
  const u = ukHm(iso);
  return l === u ? l : `${l} (${u} UK)`;
};

// Pending orders (D43): no expiry, they wait until filled. Older orders may still carry one.
export const expiry = (iso) => (iso ? `expires ${hmUk(iso)}` : 'waits until filled');
// An order can wait for days, so its placement shows the date too.
export const placedAt = (iso) => (iso ? `${dayMonth(iso)} ${hm(iso)}` : '–');
