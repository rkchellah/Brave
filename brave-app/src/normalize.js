// Firebase does not store null values or empty objects/lists: a field the bot
// writes as null (e.g. control.stopped_at) or an empty node (trades, orders
// before the first one) is simply absent. The screens are written against
// docs/firebase-contract.md, where those fields are null / {} / []. This puts
// them back, so every screen sees the contract's shape.

const ACCOUNT = {
  mode: null, login: null, server: null, type: null, leverage: null, currency: null,
  balance: null, equity: null, floating: null, open_trades: 0, pending_orders: 0,
};

const SKELETON = {
  bot_status: {
    heartbeat_at: null, bot_online: null, bot_version: null, contract_version: null, observe_only: false,
    control: { state: 'running', stopped_by: null, stopped_at: null, last_command: null },
    trading_active: false, markets_open: 0,
    session: { open: false, name: null, until: null, next_open: null, hours_uk: null },
    account: ACCOUNT, last_cycle_at: null,
  },
  guardrails: {
    blocked: false, blocked_code: null, blocked_reason: null, blocked_until: null, halt: false,
    daily_loss_pct: null, daily_loss_limit_pct: null, day_start_equity: null,
    drawdown_pct: null, drawdown_limit_pct: null, peak_equity: null,
    trades_this_hour: 0, max_trades_per_hour: null, losses_in_a_row: 0, loss_streak_limit: null,
    loss_pause_until: null, max_spread_pips: null, min_tp_spread_ratio: null,
    max_positions_per_pair: null, cooldown_min: null, updated_at: null,
  },
  stats: {
    version: {
      strategy_version: null, fingerprint: null, started_at: null, start_balance: null,
      trades_closed: 0, trades_target: 100, wins: 0, losses: 0, net: 0,
      profit_factor: null, profit_factor_target: 1.3, profit_factor_without_best: null,
      profit_factor_without_best_target: 1.0, avg_win: null, avg_loss: null,
      max_drawdown_pct: null, expectancy_r: null, verdict: 'collecting',
    },
    today: { date: null, trades_closed: 0, wins: 0, net: 0 },
  },
  trades: {},
  orders: {},
  activity: {},
  news: {
    calendar: {
      ok: false, events_today: [], next_blackout: null,
      pause_before_min: null, pause_after_min: null, news_exit_min: null,
    },
    headlines: { ok: false, source: null, by_currency: {} },
    updated_at: null,
  },
  health: {
    status: 'DEGRADED', mt5_connected: false, mt5_connected_to_broker: false,
    terminal_autotrading_enabled: false, account_trade_allowed: false, account_mode: null, checked_at: null,
  },
  strategy: { name: null, version: null, fingerprint: null, params: {}, exit_rules: {}, risk: {}, symbols: [] },
};

const TRADE = {
  trade_id: null, status: null, strategy_version: null, fingerprint: null, number: null, pair_number: null,
  symbol: null, direction: null, digits: 5, lot: null, opened_at: null, closed_at: null,
  asked_price: null, fill_price: null, slippage_pips: null, sl: null, tp: null, exit_price: null,
  exit_reason: null, profit: null, commission: null, swap: null, fee: null, net: null, costs: null,
  estimates: { spread: null, slippage: null }, r_multiple: null, floating: null,
  entry: { session: null, spread_pips: null, spread_pips_at_send: null, zone: null, news_state: null },
  signal_id: null, order_id: null,
};

const ORDER = {
  order_id: null, symbol: null, direction: null, type: 'limit', digits: 5, lot: null,
  price: null, sl: null, tp: null, zone: null, placed_at: null, expires_at: null, expires_reason: null,
};

const HEADLINES = { keywords: [], count_today: 0, headlines: [] };

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

// Contract fields from the skeleton, then anything else the bot sent.
function fill(skel, value) {
  if (Array.isArray(skel)) return Array.isArray(value) ? value : Object.values(isObj(value) ? value : {});
  if (!isObj(skel)) return value === undefined ? skel : value;
  if (!isObj(value)) return Object.keys(skel).length ? fill(skel, {}) : {};
  if (!Object.keys(skel).length) return value;          // a map ({id: record}) — records filled below
  const out = { ...value };
  for (const k of Object.keys(skel)) out[k] = fill(skel[k], value[k]);
  return out;
}

const mapRecords = (m, skel) => Object.fromEntries(Object.entries(m).map(([k, v]) => [k, fill(skel, v)]));

export function normalize(raw) {
  const d = fill(SKELETON, raw || {});
  d.trades = mapRecords(d.trades, TRADE);
  d.orders = mapRecords(d.orders, ORDER);
  d.news.headlines.by_currency = mapRecords(d.news.headlines.by_currency, HEADLINES);
  return d;
}

// The bot has published at least once under this account.
export const hasData = (raw) => isObj(raw) && isObj(raw.bot_status) && raw.bot_status.heartbeat_at != null;
