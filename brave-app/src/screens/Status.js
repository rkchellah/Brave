import React from 'react';
import { StyleSheet, View } from 'react-native';
import Constants from 'expo-constants';
import { Card, CardTitle, Chips, Pill, Row, Screen, T } from '../ui';
import { colors } from '../theme';
import { ago, maskAccount, pct } from '../format';
import { offline } from '../state';
import { STATES } from '../mock';
import { MOCK } from '../dataSource';

const CONTRACT_VERSION = '1';

export default function Status({ d, app, now, stateKey, onState }) {
  const b = d.bot_status;
  const h = d.health;
  const g = d.guardrails;
  const off = offline(d, now);
  const healthy = !off && h.status === 'HEALTHY';
  const idx = Math.max(0, STATES.findIndex((s) => s.key === stateKey));
  const next = STATES[(idx + 1) % STATES.length];
  const yes = (v) => (v ? { value: 'Yes', color: colors.green } : { value: 'No', color: colors.red });
  const mt5 = yes(h.mt5_connected_to_broker);
  const auto = h.terminal_autotrading_enabled ? { value: 'On', color: colors.green } : { value: 'Off', color: colors.red };

  return (
    <Screen title="Status" subtitle="Read-only · changes happen on the bot PC">
      <Card>
        <CardTitle right={<T size={14} weight="medium" color={healthy ? colors.green : colors.amber}>
          {off ? 'Offline' : healthy ? 'Healthy' : 'Degraded'}</T>}>Health</CardTitle>
        <Row label="Heartbeat" value={ago(now - b.heartbeat_at)} valueColor={off ? colors.amber : undefined} />
        <Row label="MT5 connected" value={mt5.value} valueColor={mt5.color} />
        <Row label="AutoTrading" value={auto.value} valueColor={auto.color} />
        <Row label="Firebase" value={MOCK ? 'Mock data (not connected)' : app.firebaseConnected ? 'Connected' : 'Not connected'}
             valueColor={!MOCK && app.firebaseConnected ? colors.green : colors.amber} last />
      </Card>

      <Card>
        <CardTitle>Account</CardTitle>
        <Row label="Account" value={`${maskAccount(b.account.login)} · ${b.account.type} · ${b.account.mode}`} />
        <Row label="Leverage" value={`1:${b.account.leverage}`} />
        <Row label="Currency" value={b.account.currency} last />
      </Card>

      <Card>
        <CardTitle>Guardrails</CardTitle>
        <Row label="Daily loss" value={`${pct(g.daily_loss_pct)} / ${pct(g.daily_loss_limit_pct, 0)}`} />
        <Row label="Trades this hour" value={`${g.trades_this_hour} / ${g.max_trades_per_hour}`} />
        <Row label="Losses in a row" value={`${g.losses_in_a_row} / ${g.loss_streak_limit}`} />
        <Row label="Drawdown" value={`${pct(g.drawdown_pct)} / ${pct(g.drawdown_limit_pct, 0)}`} />
        <Row label="Spread cap" value={`${g.max_spread_pips} pips`} />
        <Row label="Per pair" value={`${g.max_positions_per_pair} position at a time`} />
        <Row label="Pair cooldown" value={`${g.cooldown_min} min after an entry`} last />
      </Card>

      <Card>
        <CardTitle>Versions</CardTitle>
        <Row label="Strategy" value={`v${d.strategy.version} · ${d.strategy.fingerprint}`} />
        <Row label="Bot" value={b.bot_version} />
        <Row label="Data contract" value={`v${b.contract_version}`}
             valueColor={b.contract_version !== CONTRACT_VERSION ? colors.red : undefined} />
        <Row label="App" value={Constants.expoConfig?.version ?? '–'} last />
      </Card>

      {MOCK && (
      <Card style={st.mock}>
        <CardTitle size={16}>Preview states (mock data)</CardTitle>
        <T size={12} color={colors.muted} style={{ marginBottom: 12 }}>
          Every number in this build is mock data. Pick a state to see how each screen shows it.
        </T>
        <Row label="Showing" value={`${idx + 1}/${STATES.length} · ${STATES[idx].label}`} />
        <Pill label={`Next: ${next.label} ›`} kind="dark" onPress={() => onState(next.key)} style={{ marginTop: 6, marginBottom: 14 }} />
        <Chips items={STATES} value={stateKey} onChange={onState} />
      </Card>
      )}
    </Screen>
  );
}

const st = StyleSheet.create({
  mock: { borderWidth: 2, borderColor: colors.amber },
});
