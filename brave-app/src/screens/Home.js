import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Card, Dot, Pill, Row, Screen, T, Tag } from '../ui';
import { colors } from '../theme';
import { ago, duration, expiry, hm, hmUk, money, pct, placedAt, price } from '../format';
import { halted, offline, sending, notConfirmed } from '../state';

const HALT_TEXT = {
  DAILY_LOSS: 'Daily loss limit reached',
  DRAWDOWN_HALT: 'Drawdown limit reached',
  STATE_UNREADABLE: 'Guardrail file unreadable',
  TRADE_LOG_UNREADABLE: 'Trade log unreadable',
  NO_ACCOUNT: 'No account information',
};

function statusLine(d, app, now) {
  const b = d.bot_status;
  if (offline(d, now)) return { dot: colors.dot.warn, text: `Offline since ${hm(new Date(b.heartbeat_at).toISOString())}` };
  const upd = `updated ${ago(now - b.heartbeat_at)}`;
  if (sending(d, app)) return { dot: colors.dot.warn, text: `Sending ${app.pendingCommand.action}… · ${upd}` };
  if (halted(d)) return { dot: colors.dot.warn, text: `Halted · ${upd}` };
  if (b.control.state === 'stopped') return { dot: colors.dot.off, text: `Stopped · ${upd}` };
  if (d.guardrails.blocked) return { dot: colors.dot.warn, text: `Paused · ${upd}` };
  if (b.observe_only) return { dot: colors.dot.off, text: `Observing · no new trades · ${upd}` };
  return { dot: colors.dot.ok, text: `Running · ${upd}` };
}

export default function Home({ d, app, now, onStop, onStart, onSeeTrades }) {
  const b = d.bot_status;
  const g = d.guardrails;
  const v = d.stats.version;
  const t = d.stats.today;
  const off = offline(d, now);
  const line = statusLine(d, app, now);
  const orders = Object.values(d.orders || {}).sort((a, c) => a.placed_at.localeCompare(c.placed_at));
  const sinceStart = v.start_balance ? (b.account.balance - v.start_balance) / v.start_balance : null;
  const progress = Math.min(1, v.trades_closed / v.trades_target);

  const header = (
    <View style={{ marginBottom: 4 }}>
      <View style={st.titleRow}>
        <T size={26} weight="medium" color={colors.onDark}>Brave</T>
        <View style={{ marginLeft: 10 }}><Tag>{b.account.mode}</Tag></View>
      </View>
      <View style={st.statusRow}>
        <Dot color={line.dot} />
        <T size={13} color={colors.onDarkMuted}>{line.text}</T>
      </View>
    </View>
  );

  return (
    <Screen header={header}>
      {off && (
        <Card tone="amber">
          <T size={15} weight="medium" color={colors.amber}>Bot offline for {duration(now - b.heartbeat_at)}</T>
          <T size={13} style={{ marginTop: 8, lineHeight: 20 }}>
            Numbers below are from {hm(new Date(b.heartbeat_at).toISOString())} and may be out of date.
            Check the bot PC: power, internet and MT5. The Stop and Start controls return when the bot is back.
          </T>
        </Card>
      )}

      <Card dim={off}>
        <View style={st.between}>
          <T size={13} color={colors.muted}>Version {v.strategy_version} test</T>
          <T size={13} color={colors.muted}>Decision at {v.trades_target}</T>
        </View>
        <T size={24} weight="medium" style={{ marginTop: 12 }}>Trade {v.trades_closed} of {v.trades_target}</T>
        <View style={st.progressRow}>
          <View style={st.track}><View style={[st.fill, { flex: progress }]} /><View style={{ flex: 1 - progress }} /></View>
          <T size={12} color={colors.muted} style={{ marginLeft: 10 }}>{Math.round(progress * 100)}%</T>
        </View>
        <View style={st.hr} />
        <View style={st.three}>
          <Stat label="Net" value={money(v.net, { sign: true })} valueColor={v.net >= 0 ? colors.green : colors.red}
                sub="after costs" />
          <Stat label="Profit factor" value={v.profit_factor === null ? '–' : v.profit_factor.toFixed(2)}
                sub={`target ${v.profit_factor_target.toFixed(2)}`} subColor={colors.amber} />
          <Stat label="Drawdown" value={pct(g.drawdown_pct)} sub={`limit ${pct(g.drawdown_limit_pct, 0)}`} />
        </View>
      </Card>

      <View style={st.twoCards}>
        <Card dim={off} style={{ flex: 1, marginRight: 12 }}>
          <T size={13} color={colors.muted}>Balance</T>
          <T size={20} weight="medium" style={{ marginTop: 10 }}>{money(b.account.balance)}</T>
          <T size={11} color={colors.muted} style={{ marginTop: 8 }}>
            {sinceStart === null ? '–' : `${sinceStart >= 0 ? '+' : ''}${pct(sinceStart)} since start`}
          </T>
        </Card>
        <Card dim={off} style={{ flex: 1 }}>
          <T size={13} color={colors.muted}>Equity</T>
          <T size={20} weight="medium" style={{ marginTop: 10 }}>{money(b.account.equity)}</T>
          <T size={11} color={colors.muted} style={{ marginTop: 8 }}>
            {b.account.open_trades} open · {b.account.pending_orders ?? 0} pending
          </T>
        </Card>
      </View>

      <Card dim={off}>
        <View style={st.between}>
          <T size={17} weight="medium">Today</T>
          <Pressable onPress={onSeeTrades}><T size={13} weight="medium">See trades ›</T></Pressable>
        </View>
        <View style={[st.three, { marginTop: 16 }]}>
          <Stat label="Trades" value={String(t.trades_closed)} />
          <Stat label="Won" value={`${t.wins} of ${t.trades_closed}`} />
          <Stat label="Net" value={money(t.net, { sign: true })} valueColor={t.net >= 0 ? colors.green : colors.red} />
        </View>
      </Card>

      {orders.length > 0 && (
        <Card dim={off}>
          <View style={st.between}>
            <T size={17} weight="medium">Pending orders</T>
            <T size={13} color={colors.muted}>{orders.length} waiting</T>
          </View>
          {orders.map((o, i) => (
            <View key={o.order_id} style={[st.order, i === orders.length - 1 && { borderBottomWidth: 0, paddingBottom: 0 }]}>
              <View style={st.between}>
                <T size={14} weight="medium">{o.symbol} {o.direction === 'BUY' ? 'Buy' : 'Sell'} limit</T>
                <T size={14} weight="medium">{price(o.price, o.digits)}</T>
              </View>
              <T size={12} color={colors.muted} style={{ marginTop: 4 }}>
                Zone {o.zone.timeframe} {price(Math.min(o.zone.near, o.zone.far), o.digits)}–{price(Math.max(o.zone.near, o.zone.far), o.digits)}
              </T>
              <T size={12} color={colors.muted} style={{ marginTop: 2 }}>Placed {placedAt(o.placed_at)} · {expiry(o.expires_at)}</T>
            </View>
          ))}
        </Card>
      )}

      <SessionCard d={d} dim={off} />

      {d.news.calendar.next_blackout && (
        <Card tone="amber" dim={off}>
          <View style={st.between}>
            <T size={14} weight="medium" color={colors.amber}>Next news blackout</T>
            <T size={13} weight="medium" color={colors.amber}>in {duration(new Date(d.news.calendar.next_blackout.time) - now)}</T>
          </View>
          <T size={14} style={{ marginTop: 10, lineHeight: 21 }}>
            {d.news.calendar.next_blackout.currency} event at {hm(d.news.calendar.next_blackout.time)}. No new trades{' '}
            {hm(d.news.calendar.next_blackout.window_start)} to {hm(d.news.calendar.next_blackout.window_end)}.
          </T>
        </Card>
      )}

      <Control d={d} app={app} now={now} onStop={onStop} onStart={onStart} />
      {app.sendError && <T size={12} color={colors.red} style={st.caption}>{app.sendError}</T>}
    </Screen>
  );
}

function SessionCard({ d, dim }) {
  const s = d.bot_status.session;
  if (!s) return null;
  return (
    <Card dim={dim}>
      <Row label="Entry window" value={s.open ? `Open · ${s.name}` : 'Closed'}
           valueColor={s.open ? colors.green : colors.muted} />
      <Row label={s.open ? 'New entries until' : 'Next opens'} value={hmUk(s.open ? s.until : s.next_open)} />
      <T size={11} color={colors.muted}>UK session hours {s.hours_uk} (Europe/London). Orders are placed only in these hours and wait until price reaches them, whatever the day. A filled trade runs to its stop or target; open trades close Friday 17:00 UK.</T>
    </Card>
  );
}

function Control({ d, app, now, onStop, onStart }) {
  const g = d.guardrails;
  const c = d.bot_status.control;
  if (offline(d, now)) {
    return <T size={12} color={colors.onDarkMuted} style={st.caption}>Bot offline · no controls until it reports again.</T>;
  }
  if (halted(d)) {
    const resume = g.blocked_code === 'DRAWDOWN_HALT'
      ? `Version ${d.stats.version.strategy_version} has ended. Only a new strategy version clears this.`
      : g.blocked_until
        ? `Trading resumes ${hm(g.blocked_until)} (${new Date(g.blocked_until).toISOString().slice(11, 16)} UTC).`
        : 'No automatic resume: check the bot PC.';
    return (
      <Card>
        <T size={15} weight="medium" color={colors.red}>{HALT_TEXT[g.blocked_code] ?? g.blocked_code}</T>
        <T size={13} style={{ marginTop: 8, lineHeight: 20 }}>{g.blocked_reason}</T>
        <T size={13} weight="medium" style={{ marginTop: 8, lineHeight: 20 }}>{resume}</T>
        <T size={11} color={colors.muted} style={{ marginTop: 10 }}>
          Start from the app cannot clear this. Open trades keep their stop and target.
        </T>
      </Card>
    );
  }
  const note = g.blocked && !g.halt ? (
    <Card tone="amber">
      <T size={14} weight="medium" color={colors.amber}>Paused until {hm(g.blocked_until)}</T>
      <T size={13} style={{ marginTop: 6 }}>{g.blocked_reason}. Stop and Start work as normal.</T>
    </Card>
  ) : null;
  if (sending(d, app)) {
    const late = notConfirmed(app, now);
    const label = app.pendingCommand.action === 'stop' ? 'Sending stop…' : 'Sending start…';
    return (
      <View>
        {note}
        {late ? (
          <>
            <Pill label={app.pendingCommand.action === 'stop' ? 'Stop bot' : 'Start bot'}
                  kind={app.pendingCommand.action === 'stop' ? 'light' : 'dark'}
                  onPress={app.pendingCommand.action === 'stop' ? onStop : onStart} />
            <T size={12} color={colors.onDarkMuted} style={st.caption}>
              Not confirmed after 30 s. The bot may be busy or offline; check Status, then try again.
            </T>
          </>
        ) : (
          <>
            <Pill label={label} kind="light" disabled />
            <T size={12} color={colors.onDarkMuted} style={st.caption}>Waiting for the bot to confirm…</T>
          </>
        )}
      </View>
    );
  }
  if (c.state === 'stopped') {
    return (
      <View>
        {note}
        <Pill label="Start bot" kind="dark" onPress={onStart} />
        <T size={12} color={colors.onDarkMuted} style={st.caption}>
          Stopped {c.stopped_by === 'app' ? 'from the app' : 'on the bot PC'} at {hm(c.stopped_at)}. Open trades keep their stop and target.
        </T>
      </View>
    );
  }
  return (
    <View>
      {note}
      <Pill label="Stop bot" kind="light" onPress={onStop} />
      <T size={12} color={colors.onDarkMuted} style={st.caption}>Stops new trades. Open trades keep their stop and target.</T>
    </View>
  );
}

function Stat({ label, value, valueColor, sub, subColor }) {
  return (
    <View style={{ flex: 1, paddingRight: 8 }}>
      <T size={12} color={colors.muted} numberOfLines={1}>{label}</T>
      <T size={20} weight="medium" color={valueColor ?? colors.text} style={{ marginTop: 8 }}>{value}</T>
      {sub ? <T size={11} color={subColor ?? colors.muted} style={{ marginTop: 6 }}>{sub}</T> : null}
    </View>
  );
}

const st = StyleSheet.create({
  titleRow: { flexDirection: 'row', alignItems: 'center' },
  statusRow: { flexDirection: 'row', alignItems: 'center', marginTop: 10 },
  between: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  progressRow: { flexDirection: 'row', alignItems: 'center', marginTop: 18 },
  track: { flex: 1, height: 6, borderRadius: 3, backgroundColor: colors.line, flexDirection: 'row', overflow: 'hidden' },
  fill: { backgroundColor: colors.pill, borderRadius: 3 },
  hr: { height: 1, backgroundColor: colors.line, marginVertical: 16 },
  three: { flexDirection: 'row' },
  twoCards: { flexDirection: 'row' },
  order: { paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: colors.line },
  caption: { textAlign: 'center', marginTop: 10, marginBottom: 4 },
});
