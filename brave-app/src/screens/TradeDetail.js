import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Card, Divider, Row, Screen, T, Tag } from '../ui';
import { colors } from '../theme';
import { EXIT_LABEL, dayMonth, hm, money, price } from '../format';

export default function TradeDetail({ d, id, onBack }) {
  const t = d.trades?.[id];
  const back = (
    <Pressable onPress={onBack} style={{ marginBottom: 18 }}>
      <T size={15} weight="medium" color={colors.onDark}>‹ Trades</T>
    </Pressable>
  );
  if (!t) return <Screen header={back}><Card><T>Trade not found.</T></Card></Screen>;
  const open = t.status === 'open';
  const target = d.stats.version.trades_target;
  const exit = open ? 'Open' : (EXIT_LABEL[t.exit_reason] ?? t.exit_reason);
  const gain = !open && t.net > 0 && t.costs !== null ? ` (${Math.round((t.costs / (t.net + t.costs)) * 100)}% of gain)` : '';

  return (
    <Screen header={back}>
      <Card>
        <View style={st.between}>
          <T size={13} color={colors.muted}>Trade {t.number} of {target}</T>
          <Tag>{exit.charAt(0).toUpperCase() + exit.slice(1)}</Tag>
        </View>
        <T size={22} weight="medium" style={{ marginTop: 10 }}>{t.symbol} {t.direction === 'BUY' ? 'Buy' : 'Sell'}</T>
        {open ? (
          <T size={28} weight="medium" color={colors.muted} style={{ marginTop: 8 }}>Open</T>
        ) : (
          <T size={28} weight="medium" color={t.net >= 0 ? colors.green : colors.red} style={{ marginTop: 8 }}>
            {money(t.net, { sign: true })}
          </T>
        )}
        <T size={12} color={colors.muted} style={{ marginTop: 8 }}>
          {open
            ? `opened ${dayMonth(t.opened_at)}, ${hm(t.opened_at)} · result after it closes`
            : `after ${money(t.costs)} costs · ${dayMonth(t.opened_at)}, ${hm(t.opened_at)} to ${hm(t.closed_at)}`}
        </T>
      </Card>

      <Card>
        <T size={15} weight="medium" style={{ marginBottom: 14 }}>Prices</T>
        <Row label="Asked" value={price(t.asked_price, t.digits)} />
        <Row label="Filled" value={price(t.fill_price, t.digits)} />
        <Row label="Slippage" value={t.slippage_pips === null ? '–' : `${t.slippage_pips.toFixed(1)} pips`} />
        <Row label="Stop / target" value={`${price(t.sl, t.digits)} / ${price(t.tp, t.digits)}`} />
        {!open && <Row label="Exit" value={price(t.exit_price, t.digits)} />}
        <Row label="Lot size" value={t.lot.toFixed(2)} last />
      </Card>

      <Card>
        <T size={15} weight="medium" style={{ marginBottom: 14 }}>Costs</T>
        <Row label="Commission" value={money(t.commission === null ? null : Math.abs(t.commission))} />
        <Row label="Swap" value={t.swap === null ? '–' : money(Math.abs(t.swap))} />
        <Divider style={{ marginTop: 2 }} />
        <Row label="Total" value={t.costs === null ? 'after close' : `${money(t.costs)}${gain}`} bold />
        <T size={13} weight="medium" style={{ marginTop: 14, marginBottom: 10 }}>Included in price (estimates)</T>
        <Row label="Spread" value={money(t.estimates?.spread)} />
        <Row label="Slippage" value={money(t.estimates?.slippage)} last />
        <T size={11} color={colors.muted} style={{ marginTop: 10 }}>
          Spread and slippage are already in the fill price; they are shown, never subtracted again.
        </T>
      </Card>

      <Card>
        <T size={15} weight="medium" style={{ marginBottom: 14 }}>At entry</T>
        <Row label="Session" value={t.entry.session} />
        <Row label="Spread" value={`${t.entry.spread_pips} / ${t.entry.spread_pips_at_send} pips`} />
        <Row label="Zone" value={t.entry.zone
          ? `${t.entry.zone.timeframe} ${price(Math.min(t.entry.zone.near, t.entry.zone.far), t.digits)}–${price(Math.max(t.entry.zone.near, t.entry.zone.far), t.digits)}`
          : '–'} />
        <Row label="News" value={t.entry.news_state === 'CLEAR' ? 'No blackout' : t.entry.news_state} />
        <Row label="Strategy" value={`v${t.strategy_version} · ${t.fingerprint}`} last />
        <T size={11} color={colors.muted} style={{ marginTop: 10 }}>Spread: at signal / at send.</T>
      </Card>
    </Screen>
  );
}

const st = StyleSheet.create({
  between: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
});
