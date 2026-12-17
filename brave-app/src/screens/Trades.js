import React, { useMemo, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Card, Chips, Screen, T } from '../ui';
import { colors } from '../theme';
import { EXIT_LABEL, dayKey, dayLabel, expiry, hm, hmUk, money, placedAt, price } from '../format';

export default function Trades({ d, now, onOpen }) {
  const v = d.stats.version;
  const [filter, setFilter] = useState('all');
  const all = Object.values(d.trades || {}).filter((t) => t.strategy_version === v.strategy_version);
  const pairs = d.strategy.symbols ?? [...new Set(all.map((t) => t.symbol))];
  const chips = [
    { key: 'all', label: 'All' }, { key: 'wins', label: 'Wins' }, { key: 'losses', label: 'Losses' },
    ...pairs.map((p) => ({ key: p, label: p })),
  ];
  const pairOk = (sym) => filter === 'all' || filter === sym;
  const orders = Object.values(d.orders || {}).filter((o) => pairOk(o.symbol) && !['wins', 'losses'].includes(filter));
  const open = all.filter((t) => t.status === 'open' && pairOk(t.symbol) && !['wins', 'losses'].includes(filter));
  const closed = all
    .filter((t) => t.status === 'closed')
    .filter((t) => (filter === 'wins' ? t.net >= 0 : filter === 'losses' ? t.net < 0 : pairOk(t.symbol)))
    .sort((a, b) => b.closed_at.localeCompare(a.closed_at));
  const days = useMemo(() => {
    const m = new Map();
    for (const t of closed) {
      const k = dayKey(t.closed_at);
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(t);
    }
    return [...m.values()];
  }, [closed]);

  return (
    <Screen title="Trades" subtitle={`Version ${v.strategy_version} · every trade after costs`}>
      <View style={st.row}>
        <Small label="Trades" value={String(v.trades_closed)} />
        <Small label="Avg win" value={money(v.avg_win, { sign: true })} color={colors.green} />
        <Small label="Avg loss" value={money(v.avg_loss)} color={colors.red} last />
      </View>
      <View style={st.row}>
        <Small label="Profit factor" value={v.profit_factor === null ? '–' : v.profit_factor.toFixed(2)}
               sub={`target ${v.profit_factor_target.toFixed(2)}`} />
        <Small label="Without best trade" value={v.profit_factor_without_best === null ? '–' : v.profit_factor_without_best.toFixed(2)}
               sub={`must stay ≥ ${v.profit_factor_without_best_target.toFixed(2)}`} last />
      </View>

      <Chips items={chips} value={filter} onChange={setFilter} />

      {orders.length > 0 && (
        <Card>
          <T size={15} weight="medium" style={{ marginBottom: 6 }}>Pending orders</T>
          {orders.map((o, i) => (
            <View key={o.order_id} style={[st.item, i === orders.length - 1 && st.last]}>
              <View style={st.between}>
                <T size={14} weight="medium">{o.symbol} {o.direction === 'BUY' ? 'Buy' : 'Sell'} limit</T>
                <T size={14} weight="medium">{price(o.price, o.digits)}</T>
              </View>
              <T size={12} color={colors.muted} style={{ marginTop: 4 }}>
                Zone {o.zone.timeframe} {price(Math.min(o.zone.near, o.zone.far), o.digits)}–{price(Math.max(o.zone.near, o.zone.far), o.digits)}
              </T>
              <T size={12} color={colors.muted} style={{ marginTop: 2 }}>
                Placed {placedAt(o.placed_at)} · {expiry(o.expires_at)}
              </T>
            </View>
          ))}
        </Card>
      )}

      {open.length > 0 && (
        <Card>
          <T size={15} weight="medium" style={{ marginBottom: 6 }}>Open</T>
          {open.map((t, i) => (
            <Pressable key={t.trade_id} onPress={() => onOpen(t.trade_id)} style={[st.item, i === open.length - 1 && st.last]}>
              <View style={st.between}>
                <T size={14} weight="medium">{t.symbol} {t.direction === 'BUY' ? 'Buy' : 'Sell'}</T>
                <T size={14} weight="medium" color={colors.muted}>open</T>
              </View>
              <View style={[st.between, { marginTop: 4 }]}>
                <T size={12} color={colors.muted}>#{t.number} · {hm(t.opened_at)} · filled {price(t.fill_price, t.digits)}</T>
                <T size={12} color={colors.muted}>no result yet</T>
              </View>
            </Pressable>
          ))}
        </Card>
      )}

      {days.map((list) => {
        const dayNet = list.reduce((s, t) => s + t.net, 0);
        return (
          <Card key={dayKey(list[0].closed_at)}>
            <View style={[st.between, { marginBottom: 6 }]}>
              <T size={15} weight="medium">{dayLabel(list[0].closed_at, now)}</T>
              <T size={14} weight="medium" color={dayNet >= 0 ? colors.green : colors.red}>{money(dayNet, { sign: true })}</T>
            </View>
            {list.map((t, i) => (
              <Pressable key={t.trade_id} onPress={() => onOpen(t.trade_id)} style={[st.item, i === list.length - 1 && st.last]}>
                <View style={st.between}>
                  <T size={14} weight="medium">{t.symbol} {t.direction === 'BUY' ? 'Buy' : 'Sell'}</T>
                  <T size={14} weight="medium" color={t.net >= 0 ? colors.green : colors.red}>{money(t.net, { sign: true })}</T>
                </View>
                <View style={[st.between, { marginTop: 4 }]}>
                  <T size={12} color={colors.muted}>#{t.number} · {hm(t.closed_at)} · {EXIT_LABEL[t.exit_reason] ?? t.exit_reason}</T>
                  <T size={12} color={colors.muted}>costs {money(t.costs)}</T>
                </View>
              </Pressable>
            ))}
          </Card>
        );
      })}

      {closed.length === 0 && open.length === 0 && orders.length === 0 && (
        <Card><T size={14} color={colors.muted}>No trades in version {v.strategy_version} yet.</T></Card>
      )}
    </Screen>
  );
}

function Small({ label, value, color, sub, last }) {
  return (
    <View style={[st.small, !last && { marginRight: 10 }]}>
      <T size={12} color={colors.muted}>{label}</T>
      <T size={18} weight="medium" color={color ?? colors.text} style={{ marginTop: 8 }}>{value}</T>
      {sub ? <T size={11} color={colors.muted} style={{ marginTop: 4 }}>{sub}</T> : null}
    </View>
  );
}

const st = StyleSheet.create({
  row: { flexDirection: 'row', marginBottom: 12 },
  small: { flex: 1, backgroundColor: colors.card, borderRadius: 12, paddingVertical: 16, paddingHorizontal: 14 },
  between: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  item: { paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: colors.line },
  last: { borderBottomWidth: 0, paddingBottom: 0 },
});
