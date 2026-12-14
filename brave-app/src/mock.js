// Mock data for the app, shaped exactly like the Firebase contract
// (docs/firebase-contract.md), i.e. what will later be read from
// users/{uid}/accounts/{account}/. Nothing here is real: prices, headlines
// and results are made up so every screen and state can be seen.
//
// The mock clock is fixed so screenshots are repeatable: Monday 14 Dec 2026,
// 13:10 UTC (13:10 UK, inside the 13:00-17:00 UK entry window).

export const MOCK_NOW = Date.parse('2026-12-14T13:10:00Z');

export const STATES = [
  { key: 'running', label: 'Running' },
  { key: 'sending_stop', label: 'Sending stop…' },
  { key: 'stopped', label: 'Stopped' },
  { key: 'sending_start', label: 'Sending start…' },
  { key: 'not_confirmed', label: 'Command not confirmed' },
  { key: 'paused', label: 'Loss-streak pause' },
  { key: 'halt_daily', label: 'Halt: daily loss' },
  { key: 'halt_drawdown', label: 'Halt: drawdown' },
  { key: 'halt_unreadable', label: 'Halt: file unreadable' },
  { key: 'offline', label: 'Bot offline' },
  { key: 'calendar_down', label: 'Calendar down' },
  { key: 'fresh', label: 'New version, no trades' },
  { key: 'observe', label: 'Observe only' },
];

const iso = (ms) => new Date(ms).toISOString().replace('.000Z', '+00:00');
const at = (hhmm, dayOffset = 0) => {
  const [h, m] = hhmm.split(':').map(Number);
  const d = new Date(MOCK_NOW);
  d.setUTCHours(h, m, 0, 0);
  return iso(d.getTime() + dayOffset * 86400000);
};
const minsAgo = (m) => iso(MOCK_NOW - m * 60000);
const inMins = (m) => iso(MOCK_NOW + m * 60000);

// ── trades ────────────────────────────────────────────────────────────
function closedTrade(n, symbol, direction, open, close, exit, net, commission, extra = {}) {
  const digits = symbol.endsWith('JPY') ? 3 : 5;
  const swap = extra.swap ?? 0;
  const profit = +(net - commission - swap).toFixed(2);
  return {
    trade_id: String(70000000 + n), status: 'closed', strategy_version: '1', fingerprint: 'a3f9c2',
    number: n, pair_number: Math.ceil(n / 4), symbol, direction, digits, lot: 0.01,
    opened_at: open, closed_at: close,
    asked_price: extra.asked ?? 1.08419, fill_price: extra.fill ?? 1.08421, slippage_pips: extra.slip ?? 0.2,
    sl: extra.sl ?? 1.08318, tp: extra.tp ?? 1.08556, exit_price: extra.exit ?? 1.08556,
    exit_reason: exit, profit, commission, swap, net, costs: +(-(commission + swap)).toFixed(2),
    estimates: { spread: extra.spreadEst ?? 0.01, slippage: extra.slipEst ?? 0.02 },
    r_multiple: extra.r ?? (net > 0 ? 1.6 : -1.0),
    entry: {
      session: extra.session ?? 'UK afternoon', spread_pips: 0.1, spread_pips_at_send: 0.2,
      zone: { timeframe: 'M5', near: extra.fill ?? 1.08421, far: extra.sl ? extra.sl + 0.00012 : 1.08330 },
      news_state: 'CLEAR',
    },
    signal_id: `s${n}`,
  };
}

function baseTrades() {
  const t = [
    closedTrade(63, 'EURUSD', 'BUY', at('12:05'), at('12:32'), 'take_profit', 1.24, -0.04,
      { session: 'UK morning' }),
    closedTrade(62, 'GBPUSD', 'SELL', at('11:20'), at('11:41'), 'stop_loss', -1.12, -0.04,
      { asked: 1.29102, fill: 1.29100, sl: 1.29188, tp: 1.28968, exit: 1.29190, session: 'UK morning' }),
    closedTrade(61, 'USDJPY', 'BUY', at('10:02'), at('10:20'), 'take_profit', 0.96, -0.04,
      { asked: 161.212, fill: 161.214, sl: 161.098, tp: 161.390, exit: 161.390, session: 'UK morning' }),
    closedTrade(60, 'EURUSD', 'SELL', at('09:12'), at('11:05'), 'news_exit', 0.31, -0.04,
      { asked: 1.08470, fill: 1.08468, sl: 1.08540, tp: 1.08330, exit: 1.08440, session: 'UK morning' }),
    closedTrade(59, 'USDJPY', 'SELL', at('08:30'), at('08:47'), 'stop_loss', -1.07, -0.04,
      { asked: 161.402, fill: 161.401, sl: 161.520, tp: 161.215, exit: 161.522, session: 'UK morning' }),
    closedTrade(58, 'EURUSD', 'BUY', at('15:40', -3), at('17:00', -3), 'session_close', 0.42, -0.04,
      { exit: 1.08460 }),
    closedTrade(57, 'EURUSD', 'SELL', at('14:10', -3), at('14:52', -3), 'stop_loss', -1.16, -0.04,
      { asked: 1.08390, fill: 1.08392, sl: 1.08480, tp: 1.08250, exit: 1.08482 }),
    closedTrade(56, 'USDJPY', 'BUY', at('13:20', -3), at('13:40', -3), 'take_profit', 0.92, -0.04,
      { asked: 161.010, fill: 161.011, sl: 160.905, tp: 161.180, exit: 161.180 }),
  ];
  const open = {
    ...closedTrade(64, 'EURUSD', 'BUY', at('12:58'), null, null, null, null),
    status: 'open', closed_at: null, exit_price: null, exit_reason: null, profit: null,
    commission: -0.02, swap: null, net: null, costs: null, r_multiple: null,
    fill_price: 1.08402, asked_price: 1.08402, slippage_pips: 0.0, sl: 1.08310, tp: 1.08545,
    floating: 0.37,
  };
  const out = {};
  for (const x of [open, ...t]) out[x.trade_id] = x;
  return out;
}

// ── pending limit orders (new node, contract step 9) ──────────────────
function baseOrders() {
  return {
    '81000012': {
      order_id: '81000012', symbol: 'GBPUSD', direction: 'SELL', type: 'limit', digits: 5, lot: 0.01,
      price: 1.29120, sl: 1.29180, tp: 1.28990,
      zone: { timeframe: 'M5', near: 1.29120, far: 1.29165 },
      placed_at: at('12:45'), expires_at: at('17:00'), expires_reason: 'entry window ends 17:00 UK',
    },
    '81000013': {
      order_id: '81000013', symbol: 'USDJPY', direction: 'BUY', type: 'limit', digits: 3, lot: 0.01,
      price: 161.120, sl: 161.065, tp: 161.300,
      zone: { timeframe: 'M5', near: 161.120, far: 161.080 },
      placed_at: at('13:02'), expires_at: at('17:00'), expires_reason: 'entry window ends 17:00 UK',
    },
  };
}

// ── activity ──────────────────────────────────────────────────────────
function baseActivity() {
  const a = [
    { type: 'order_placed', at: at('13:02'), symbol: 'USDJPY', direction: 'BUY', price: 161.120, digits: 3,
      zone: { timeframe: 'M5', near: 161.120, far: 161.080 }, expires_at: at('17:00') },
    { type: 'trade_opened', at: at('12:58'), symbol: 'EURUSD', direction: 'BUY', trade_number: 64, lot: 0.01,
      asked_price: 1.08402, fill_price: 1.08402, spread_pips: 0.1 },
    { type: 'order_placed', at: at('12:45'), symbol: 'GBPUSD', direction: 'SELL', price: 1.29120, digits: 5,
      zone: { timeframe: 'M5', near: 1.29120, far: 1.29165 }, expires_at: at('17:00') },
    { type: 'trade_closed', at: at('12:32'), symbol: 'EURUSD', direction: 'BUY', trade_number: 63,
      exit_reason: 'take_profit', net: 1.24, costs: 0.04 },
    { type: 'order_cancelled', at: at('12:00'), symbol: 'AUDUSD', direction: 'BUY', price: 0.65040, digits: 5,
      reason: 'Entry window ended (12:00 UK)' },
    { type: 'order_cancelled', at: at('11:52'), symbol: 'USDCAD', direction: 'SELL', price: 1.44010, digits: 5,
      reason: 'Zone failed: price closed beyond its far edge' },
    { type: 'setup_blocked', at: at('11:30'), symbol: 'USDJPY', blocked_by: 'risk',
      reason: 'Stop 9.2 pips needs more than 0.5% at 0.01 lot', spread_pips: 0.2 },
    { type: 'trade_closed', at: at('11:41'), symbol: 'GBPUSD', direction: 'SELL', trade_number: 62,
      exit_reason: 'stop_loss', net: -1.12, costs: 0.04 },
    { type: 'guardrail_on', at: at('10:50'), code: 'HOURLY_LIMIT', reason: '6 trades in the last hour',
      until: at('11:12') },
    { type: 'guardrail_off', at: at('11:12'), code: 'HOURLY_LIMIT', reason: 'Hourly limit lifted' },
    { type: 'setup_blocked', at: at('09:55'), symbol: 'EURUSD', blocked_by: 'news',
      reason: 'News blackout · high-impact EUR event' },
    { type: 'control', at: at('08:10'), action: 'start', source: 'app', outcome: 'started' },
    { type: 'control', at: at('07:55'), action: 'stop', source: 'app', outcome: 'halted' },
    { type: 'system', at: at('07:30'), code: 'BOT_STARTED', reason: 'Brave v4.0 on account ••••2577' },
    { type: 'trade_closed', at: at('17:00', -3), symbol: 'EURUSD', direction: 'BUY', trade_number: 58,
      exit_reason: 'session_close', net: 0.42, costs: 0.04 },
    { type: 'order_cancelled', at: at('16:30', -3), symbol: 'GBPUSD', direction: 'SELL', price: 1.29400,
      digits: 5, reason: 'News blackout began (USD event 17:00)' },
  ];
  const out = {};
  a.forEach((x, i) => { out[`-mock${String(100 - i).padStart(3, '0')}`] = x; });
  return out;
}

// ── news ──────────────────────────────────────────────────────────────
function headlines(ccy, n, words) {
  return {
    keywords: words, count_today: n,
    headlines: Array.from({ length: Math.min(n, 30) }, (_, i) => ({
      headline: `Mock headline ${i + 1} for ${ccy} (sample text)`,
      source: 'Mock source', url: 'https://example.com', datetime: (MOCK_NOW - (i + 1) * 23 * 60000) / 1000,
    })),
  };
}

function baseNews() {
  return {
    calendar: {
      ok: true,
      events_today: [
        { time: at('08:00'), currency: 'GBP', title: 'Mock event: GDP m/m', window_start: at('07:30'),
          window_end: at('08:30'), in_blackout: false, done: true },
        { time: at('15:30'), currency: 'USD', title: 'Mock event: CPI y/y', window_start: at('15:00'),
          window_end: at('16:00'), in_blackout: false, done: false },
        { time: at('19:00'), currency: 'USD', title: 'Mock event: Fed speaker', window_start: at('18:30'),
          window_end: at('19:30'), in_blackout: false, done: false },
      ],
      next_blackout: { time: at('15:30'), currency: 'USD', title: 'Mock event: CPI y/y',
        window_start: at('15:00'), window_end: at('16:00') },
      pause_before_min: 30, pause_after_min: 30, news_exit_min: 10,
    },
    headlines: {
      ok: true, source: 'Finnhub',
      by_currency: {
        USD: headlines('USD', 14, ['USD', 'Fed', 'dollar']),
        EUR: headlines('EUR', 9, ['EUR', 'ECB', 'euro']),
        GBP: headlines('GBP', 5, ['GBP', 'BoE', 'sterling']),
        JPY: headlines('JPY', 6, ['JPY', 'BoJ', 'yen']),
        CAD: headlines('CAD', 2, ['CAD', 'BoC', 'loonie']),
      },
    },
    updated_at: minsAgo(6),
  };
}

// ── the account node ──────────────────────────────────────────────────
function base() {
  return {
    bot_status: {
      heartbeat_at: MOCK_NOW - 12000, bot_online: true, bot_version: 'Brave v4.0', contract_version: '1',
      control: { state: 'running', stopped_by: null, stopped_at: null,
        last_command: { action: 'start', issued_at: at('08:10'), outcome: 'started', handled_at: at('08:10') } },
      trading_active: true, observe_only: false, markets_open: 8,
      session: { open: true, name: 'UK afternoon', until: at('17:00'), next_open: null,
        hours_uk: '08:00–12:00 and 13:00–17:00' },
      account: { login: 67322577, server: 'RoboForex-ECN', type: 'ECN', mode: 'DEMO', currency: 'USD',
        leverage: 100, balance: 106.62, equity: 106.99, floating: 0.37, open_trades: 1, pending_orders: 2 },
      last_cycle_at: minsAgo(0.3),
    },
    guardrails: {
      blocked: false, blocked_code: null, blocked_reason: null, blocked_until: null, halt: false,
      daily_loss_pct: 0.009, daily_loss_limit_pct: 0.03, day_start_equity: 107.58,
      drawdown_pct: 0.038, drawdown_limit_pct: 0.10, peak_equity: 110.83,
      trades_this_hour: 1, max_trades_per_hour: 6, losses_in_a_row: 0, loss_streak_limit: 4,
      loss_pause_until: null, max_positions_per_pair: 1, cooldown_min: 15, max_spread_pips: 1.5,
      min_tp_spread_ratio: 4,
      updated_at: minsAgo(0.3),
    },
    stats: {
      version: {
        strategy_version: '1', fingerprint: 'a3f9c2', started_at: at('08:15', -20), start_balance: 100.0,
        trades_closed: 63, trades_target: 100, wins: 36, losses: 27, net: 6.62,
        profit_factor: 1.22, profit_factor_target: 1.3, profit_factor_without_best: 1.04,
        avg_win: 0.98, avg_loss: -1.14, max_drawdown_pct: 0.052, expectancy_r: 0.11, verdict: 'collecting',
      },
      today: { date: '2026-12-14', trades_closed: 5, wins: 3, net: 0.32 },
    },
    trades: baseTrades(),
    orders: baseOrders(),
    activity: baseActivity(),
    news: baseNews(),
    health: { status: 'HEALTHY', mt5_connected: true, mt5_connected_to_broker: true,
      terminal_autotrading_enabled: true, account_trade_allowed: true, account_mode: 'DEMO',
      checked_at: minsAgo(0.5) },
    strategy: {
      name: 'JeaFx structure + supply/demand zones', version: '1', fingerprint: 'a3f9c2',
      exit_rules: { stop: 'zone far edge + max(1 pip, spread)', target: 'nearer of swing or opposing zone, >= 1.5R',
        session_close_uk: '17:00', news_exit_min: 10 },
      symbols: ['EURUSD', 'USDJPY', 'GBPUSD', 'USDCAD'],
    },
  };
}

// App-side state that is not in Firebase: the command the app wrote and is
// waiting for (contract: "sending…" until last_command.issued_at matches).
export function buildMock(key) {
  const d = base();
  const app = { firebaseConnected: true, pendingCommand: null };
  const g = d.guardrails;
  const c = d.bot_status.control;
  const stop = () => {
    c.state = 'stopped'; c.stopped_by = 'app'; c.stopped_at = minsAgo(4);
    c.last_command = { action: 'stop', issued_at: minsAgo(4), outcome: 'halted', handled_at: minsAgo(4) };
    d.bot_status.trading_active = false;
  };
  switch (key) {
    case 'sending_stop':
      app.pendingCommand = { action: 'stop', timestamp: minsAgo(0.05), sentAt: MOCK_NOW - 3000 };
      break;
    case 'stopped':
      stop();
      break;
    case 'sending_start':
      stop();
      app.pendingCommand = { action: 'start', timestamp: minsAgo(0.05), sentAt: MOCK_NOW - 3000 };
      break;
    case 'not_confirmed':
      app.pendingCommand = { action: 'stop', timestamp: minsAgo(0.6), sentAt: MOCK_NOW - 36000 };
      break;
    case 'paused':
      Object.assign(g, { blocked: true, blocked_code: 'LOSS_STREAK_PAUSE', halt: false, losses_in_a_row: 4,
        blocked_reason: '4 losses in a row — paused for 60 minutes', blocked_until: inMins(42),
        loss_pause_until: inMins(42) });
      d.bot_status.trading_active = false;
      break;
    case 'halt_daily':
      Object.assign(g, { blocked: true, blocked_code: 'DAILY_LOSS', halt: true, daily_loss_pct: 0.031,
        blocked_reason: 'Today: -3.1% of day-start equity (limit 3%)', blocked_until: at('00:00', 1) });
      d.bot_status.trading_active = false;
      d.bot_status.account.balance = 104.25; d.bot_status.account.equity = 104.25;
      d.bot_status.account.open_trades = 0; d.bot_status.account.pending_orders = 0;
      d.stats.today = { date: '2026-12-14', trades_closed: 6, wins: 1, net: -3.33 };
      d.orders = {};
      break;
    case 'halt_drawdown':
      Object.assign(g, { blocked: true, blocked_code: 'DRAWDOWN_HALT', halt: true, drawdown_pct: 0.101,
        blocked_reason: '10.1% below peak equity (limit 10%)', blocked_until: null });
      d.stats.version.verdict = 'halted';
      d.bot_status.trading_active = false;
      d.orders = {};
      break;
    case 'halt_unreadable':
      Object.assign(g, { blocked: true, blocked_code: 'STATE_UNREADABLE', halt: true,
        blocked_reason: 'Guardrail file unreadable', blocked_until: null });
      d.bot_status.trading_active = false;
      d.orders = {};
      break;
    case 'offline':
      d.bot_status.heartbeat_at = MOCK_NOW - (93 * 60000);
      d.health.status = 'DEGRADED';
      break;
    case 'calendar_down':
      d.news.calendar.ok = false;
      d.news.calendar.events_today = [];
      d.news.calendar.next_blackout = null;
      d.bot_status.trading_active = false;
      break;
    case 'fresh':
      Object.assign(d.stats.version, { strategy_version: '2', fingerprint: 'b71d04', trades_closed: 0, wins: 0,
        losses: 0, net: 0, profit_factor: null, profit_factor_without_best: null, avg_win: null,
        avg_loss: null, max_drawdown_pct: 0, expectancy_r: null, start_balance: 106.62, started_at: null });
      d.stats.today = { date: '2026-12-14', trades_closed: 0, wins: 0, net: 0 };
      Object.assign(g, { drawdown_pct: 0, daily_loss_pct: 0, trades_this_hour: 0 });
      d.trades = {}; d.orders = {};
      Object.assign(d.bot_status.account, { balance: 106.62, equity: 106.62, floating: 0, open_trades: 0,
        pending_orders: 0 });
      d.strategy.version = '2'; d.strategy.fingerprint = 'b71d04';
      break;
    case 'observe':
      d.bot_status.observe_only = true;
      d.bot_status.trading_active = false;
      d.orders = {};
      d.bot_status.account.pending_orders = 0;
      d.activity.mn = { type: 'system', at: at('00:00'), code: 'OPEN_AT_MIDNIGHT',
        reason: '1 position open at 00:00 UTC: EURUSD #81234 (manual)' };
      break;
    default:
      break;
  }
  return { data: d, app };
}
