import React from 'react';
import Constants from 'expo-constants';
import { Card, CardTitle, Pill, Row, Screen, T } from '../ui';
import { colors } from '../theme';
import { ago, maskAccount, pct } from '../format';
import { offline } from '../state';
import { ACCOUNT } from '../firebase';

const CONTRACT_VERSION = '1';

export default function Status({ d, app, now, onSignOut }) {
  const b = d.bot_status;
  const h = d.health;
  const g = d.guardrails;
  const off = offline(d, now);
  const healthy = !off && h.status === 'HEALTHY';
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
        <Row label="Firebase" value={app.firebaseConnected ? 'Connected' : 'Not connected'}
             valueColor={app.firebaseConnected ? colors.green : colors.amber} last />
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

      <Card>
        <CardTitle size={16}>This phone</CardTitle>
        <Row label="Signed in as" value={app.email ?? '–'} small />
        <Row label="Showing account" value={maskAccount(ACCOUNT)} last />
      </Card>
      <Pill label="Sign out" kind="dark" onPress={onSignOut} style={{ marginBottom: 8 }} />
    </Screen>
  );
}
