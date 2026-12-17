import React, { useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { Card, Chips, Screen, T } from '../ui';
import { colors } from '../theme';
import { EXIT_LABEL, dayKey, dayLabel, expiry, hm, money, price } from '../format';

const FILTERS = [
  { key: 'all', label: 'All' }, { key: 'trades', label: 'Trades' },
  { key: 'skipped', label: 'Skipped' }, { key: 'guards', label: 'Guards' },
];
const GROUP = {
  trade_opened: 'trades', trade_closed: 'trades', trade_failed: 'trades',
  order_placed: 'trades', order_cancelled: 'trades',
  setup_blocked: 'skipped', guardrail_on: 'guards', guardrail_off: 'guards',
};
// A position still open at 00:00 UTC is shown with the guardrails (it shifts the daily baseline)
const groupOf = (e) => (e.type === 'system' && e.code === 'OPEN_AT_MIDNIGHT' ? 'guards' : GROUP[e.type]);
const side = (dir) => (dir === 'BUY' ? 'buy' : 'sell');
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

function describe(e, target) {
  const zone = e.zone
    ? `zone ${e.zone.timeframe} ${price(Math.min(e.zone.near, e.zone.far), e.digits)}–${price(Math.max(e.zone.near, e.zone.far), e.digits)}`
    : '';
  switch (e.type) {
    case 'trade_opened':
      return { title: `Opened ${e.symbol} ${side(e.direction)}`, right: e.lot == null ? '' : `${e.lot.toFixed(2)} lot`, dot: colors.pill,
        sub: `Trade ${e.trade_number} · asked ${e.asked_price ?? '–'}, filled ${e.fill_price ?? '–'} · spread ${e.spread_pips ?? '–'}` };
    case 'trade_closed':
      return { title: `Closed ${e.symbol} ${side(e.direction)}`, right: money(e.net, { sign: true }),
        rightColor: e.net >= 0 ? colors.green : colors.red, dot: e.net >= 0 ? colors.green : colors.red,
        sub: `${cap(EXIT_LABEL[e.exit_reason] ?? e.exit_reason)} · trade ${e.trade_number} of ${target} · costs ${money(e.costs)}` };
    case 'trade_failed':
      return { title: `Order rejected ${e.symbol}`, dot: colors.red, sub: e.reason };
    case 'order_placed':
      return { title: `Order placed ${e.symbol} ${side(e.direction)}`, right: price(e.price, e.digits), dot: colors.pill,
        sub: `Limit at the zone · ${zone} · ${expiry(e.expires_at)}` };
    case 'order_cancelled':
      return { title: `Order cancelled ${e.symbol} ${side(e.direction)}`, right: price(e.price, e.digits),
        dot: colors.faint, sub: e.reason };
    case 'setup_blocked':
      return { title: `Skipped ${e.symbol}`, dot: colors.faint, sub: e.reason };
    case 'guardrail_on':
      return { title: e.code === 'LOSS_STREAK_PAUSE' ? 'Paused 60 minutes' : e.code === 'HOURLY_LIMIT' ? 'Hourly limit reached' : `Guardrail: ${e.code}`,
        dot: colors.amber, sub: `${e.reason}${e.until ? ` · resumes ${hm(e.until)}` : ''}` };
    case 'guardrail_off':
      return { title: e.reason ?? `${e.code} lifted`, dot: colors.amber, sub: 'New trades allowed again' };
    case 'control':
      return { title: `${e.action === 'stop' ? 'Stopped' : 'Started'} from ${e.source === 'app' ? 'app' : 'bot PC'}`,
        dot: colors.pill, sub: `${(e.action ?? '').toUpperCase()} pressed${e.source === 'app' ? ' by you' : ''} · ${e.outcome ?? ''}` };
    case 'system':
      return { title: { BOT_STARTED: 'Bot started', BOT_STOPPED: 'Bot shut down', AUTOTRADING_OFF: 'AutoTrading off',
        LIVE_ACCOUNT_REFUSED: 'Live account refused', OPEN_AT_MIDNIGHT: 'Position open at 00:00 UTC' }[e.code] ?? e.code,
        dot: e.code === 'OPEN_AT_MIDNIGHT' ? colors.red : colors.pill, sub: e.reason };
    default:
      return { title: e.type, dot: colors.faint, sub: '' };
  }
}

export default function Activity({ d, now }) {
  const [filter, setFilter] = useState('all');
  const target = d.stats.version.trades_target;
  const events = Object.values(d.activity || {})
    .filter((e) => filter === 'all' || groupOf(e) === filter)
    .sort((a, b) => b.at.localeCompare(a.at));
  const groups = [];
  for (const e of events) {
    const k = dayKey(e.at);
    if (!groups.length || groups[groups.length - 1].key !== k) groups.push({ key: k, items: [] });
    groups[groups.length - 1].items.push(e);
  }
  return (
    <Screen title="Activity" subtitle="Last 7 days · full record in the CSV logs">
      <Chips items={FILTERS} value={filter} onChange={setFilter} />
      {groups.length === 0 && <Card><T color={colors.muted}>Nothing here in the last 7 days.</T></Card>}
      {groups.map((g) => (
        <Card key={g.key}>
          <T size={17} weight="medium" style={{ marginBottom: 6 }}>{dayLabel(g.items[0].at, now)}</T>
          {g.items.map((e, i) => {
            const x = describe(e, target);
            return (
              <View key={i} style={[st.item, i === g.items.length - 1 && st.last]}>
                <T size={12} color={colors.muted} style={{ width: 46, marginTop: 1 }}>{hm(e.at)}</T>
                <View style={[st.dot, { backgroundColor: x.dot }]} />
                <View style={{ flex: 1 }}>
                  <View style={st.between}>
                    <T size={14} weight="medium" style={{ flexShrink: 1 }}>{x.title}</T>
                    {x.right ? <T size={13} weight="medium" color={x.rightColor ?? colors.text} style={{ marginLeft: 8 }}>{x.right}</T> : null}
                  </View>
                  {x.sub ? <T size={12} color={colors.muted} style={{ marginTop: 4, lineHeight: 17 }}>{x.sub}</T> : null}
                </View>
              </View>
            );
          })}
        </Card>
      ))}
    </Screen>
  );
}

const st = StyleSheet.create({
  item: { flexDirection: 'row', paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: colors.line },
  last: { borderBottomWidth: 0, paddingBottom: 0 },
  dot: { width: 8, height: 8, borderRadius: 4, marginTop: 5, marginRight: 10 },
  between: { flexDirection: 'row', justifyContent: 'space-between' },
});
