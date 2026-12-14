import React, { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Card, Screen, T, Tag } from '../ui';
import { colors } from '../theme';
import { ago, duration, hm, localZone } from '../format';

export default function News({ d, now }) {
  const n = d.news;
  const cal = n.calendar;
  const next = cal.events_today.find((e) => !e.done);
  const [expanded, setExpanded] = useState({});

  return (
    <Screen title="News" subtitle={`Updated ${ago(now - Date.parse(n.updated_at))} · times in your time (${localZone()})`}>
      {!cal.ok ? (
        <Card tone="amber">
          <T size={15} weight="medium" color={colors.amber}>Calendar unavailable</T>
          <T size={13} style={{ marginTop: 8, lineHeight: 20 }}>
            Brave is not opening trades until the economic calendar loads again. Open trades keep their stop and target.
          </T>
        </Card>
      ) : (
        <Card>
          <T size={17} weight="medium" style={{ marginBottom: 12 }}>Today · high impact</T>
          {cal.events_today.length === 0 && <T size={13} color={colors.muted}>No high-impact events today.</T>}
          {cal.events_today.map((e) => {
            const isNext = next && e.time === next.time && e.currency === next.currency;
            const right = e.done ? 'Done' : isNext ? `In ${duration(Date.parse(e.time) - now)}` : 'Later';
            return (
              <View key={e.time + e.currency} style={[st.event, isNext && st.eventNext]}>
                <T size={13} weight="medium" color={isNext ? colors.amber : colors.text} style={{ width: 50 }}>{hm(e.time)}</T>
                <T size={13} color={isNext ? colors.amber : colors.muted} style={{ width: 40 }}>{e.currency}</T>
                <T size={13} style={{ flex: 1 }} numberOfLines={1}>{e.title}</T>
                <T size={12} weight="medium" color={isNext ? colors.amber : colors.muted} style={{ marginLeft: 10 }}>{right}</T>
              </View>
            );
          })}
          <T size={12} color={colors.muted} style={{ marginTop: 12, lineHeight: 18 }}>
            Brave makes no new trades {cal.pause_before_min} min before to {cal.pause_after_min} min after, and closes
            open trades {cal.news_exit_min} min before. New entries only in UK session hours
            {' '}{d.bot_status.session?.hours_uk ?? '08:00–12:00 and 13:00–17:00'} (Europe/London).
          </T>
        </Card>
      )}

      {Object.entries(n.headlines.by_currency).map(([ccy, h]) => {
        const open = expanded[ccy];
        const list = open ? h.headlines : h.headlines.slice(0, 3);
        return (
          <Card key={ccy}>
            <View style={st.between}>
              <T size={17} weight="medium">{ccy}</T>
              <Tag>{h.count_today} today</Tag>
            </View>
            {list.map((x, i) => (
              <View key={i} style={st.headline}>
                <T size={14}>{x.headline}</T>
                <T size={11} color={colors.muted} style={{ marginTop: 4 }}>
                  {x.source} · {hm(new Date(x.datetime * 1000).toISOString())}
                </T>
              </View>
            ))}
            {h.count_today > 3 && (
              <Pressable onPress={() => setExpanded({ ...expanded, [ccy]: !open })} style={{ marginTop: 12 }}>
                <T size={13} weight="medium">{open ? 'Show fewer ‹' : `Show all ${h.count_today} ›`}</T>
              </Pressable>
            )}
            <T size={11} color={colors.muted} style={{ marginTop: 6 }}>Matched by: {h.keywords.join(', ')}</T>
          </Card>
        );
      })}
    </Screen>
  );
}

const st = StyleSheet.create({
  between: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 },
  event: { flexDirection: 'row', alignItems: 'center', paddingVertical: 9, paddingHorizontal: 8, marginHorizontal: -8, borderRadius: 8 },
  eventNext: { backgroundColor: colors.amberBg },
  headline: { paddingVertical: 12, borderBottomWidth: 1, borderBottomColor: colors.line },
});
