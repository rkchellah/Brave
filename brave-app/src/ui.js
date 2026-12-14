import React from 'react';
import { Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Feather } from '@expo/vector-icons';
import { colors, font, radius, pad, gap, chipHeight } from './theme';

// Web screenshot mode (?shot=1): screens render at full height so a
// full-page capture shows everything, like the design PNGs.
export const SHOT =
  Platform.OS === 'web' && typeof window !== 'undefined' && /[?&]shot=1/.test(window.location.search);

export function T({ style, weight = 'regular', size = 14, color = colors.text, children, ...rest }) {
  return (
    <Text style={[{ fontFamily: font[weight], fontSize: size, color }, style]} {...rest}>
      {children}
    </Text>
  );
}

export function Screen({ title, subtitle, header, children, footer }) {
  const Body = SHOT ? View : ScrollView;
  const bodyProps = SHOT ? { style: s.shotBody } : { style: s.scroll, contentContainerStyle: s.scrollContent };
  return (
    <View style={SHOT ? s.shotScreen : s.screen}>
      <Body {...bodyProps}>
        {SHOT && <View style={s.shotPad} />}
        {header}
        {title ? <T size={26} weight="medium" color={colors.onDark}>{title}</T> : null}
        {subtitle ? <T size={12} color={colors.onDarkMuted} style={{ marginTop: 6 }}>{subtitle}</T> : null}
        <View style={{ height: title || header ? 18 : 0 }} />
        {children}
        {footer}
        <View style={{ height: 12 }} />
      </Body>
    </View>
  );
}

export function Card({ children, style, dim, tone }) {
  return (
    <View style={[s.card, tone === 'amber' && s.amberCard, style]}>
      {children}
      {dim ? <View pointerEvents="none" style={s.dim} /> : null}
    </View>
  );
}

export function CardTitle({ children, right, size = 18 }) {
  return (
    <View style={s.cardTitle}>
      <T size={size} weight="medium">{children}</T>
      {right}
    </View>
  );
}

export function Row({ label, value, valueColor, bold, last, small }) {
  return (
    <View style={[s.row, last && { marginBottom: 0 }]}>
      <T size={small ? 12 : 14} color={colors.muted} style={{ flexShrink: 1, marginRight: 12 }}>{label}</T>
      <T size={small ? 12 : 14} weight={bold ? 'semibold' : 'medium'} color={valueColor ?? colors.text}
         style={{ textAlign: 'right', flexShrink: 1 }}>{value}</T>
    </View>
  );
}

export const Divider = ({ style }) => <View style={[s.divider, style]} />;

export function Tag({ children, dark }) {
  return (
    <View style={[s.tag, dark && { backgroundColor: colors.pill }]}>
      <T size={11} weight="medium" color={dark ? colors.onDark : colors.text}>{children}</T>
    </View>
  );
}

export function Dot({ color }) {
  return <View style={[s.dot, { backgroundColor: color }]} />;
}

// Pill buttons: "dark" (filled #3A3C40), "light" (white), "outline".
export function Pill({ label, onPress, kind = 'light', disabled, style }) {
  const bg = kind === 'dark' ? colors.pill : colors.card;
  const fg = kind === 'dark' ? colors.onDark : colors.text;
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      style={({ pressed }) => [
        s.pill, { backgroundColor: bg },
        kind === 'outline' && s.outline,
        (pressed || disabled) && { opacity: 0.6 },
        style,
      ]}
    >
      <T size={15} weight="medium" color={fg}>{label}</T>
    </Pressable>
  );
}

// Outline chips, 44 px tall, in a row that scrolls sideways.
export function Chips({ items, value, onChange }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={s.chipsScroll}
                contentContainerStyle={{ paddingRight: 16 }}>
      {items.map((it) => {
        const on = it.key === value;
        return (
          <Pressable key={it.key} onPress={() => onChange(it.key)}
                     style={[s.chip, on && { backgroundColor: colors.pill, borderColor: colors.pill }]}>
            <T size={14} weight="medium" color={on ? colors.onDark : colors.text}>{it.label}</T>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

// Confirm sheet over the dimmed screen behind it.
export function Sheet({ title, body, note, confirmLabel, onConfirm, onCancel }) {
  return (
    <View style={s.sheetLayer}>
      <Pressable style={s.scrim} onPress={onCancel} />
      <View style={s.sheet}>
        <T size={20} weight="medium">{title}</T>
        <T size={14} style={{ marginTop: 16, lineHeight: 21 }}>{body}</T>
        {note ? <T size={12} color={colors.muted} style={{ marginTop: 16 }}>{note}</T> : null}
        <View style={s.sheetButtons}>
          <Pill label="Cancel" kind="outline" onPress={onCancel} style={{ flex: 1, marginRight: 12 }} />
          <Pill label={confirmLabel} kind="dark" onPress={onConfirm} style={{ flex: 1 }} />
        </View>
      </View>
    </View>
  );
}

const TABS = [
  { key: 'home', label: 'Home', icon: 'bar-chart-2' },
  { key: 'trades', label: 'Trades', icon: 'trending-up' },
  { key: 'news', label: 'News', icon: 'file-text' },
  { key: 'activity', label: 'Activity', icon: 'activity' },
  { key: 'status', label: 'Status', icon: 'alert-circle' },
];

export function TabBar({ tab, onChange }) {
  return (
    <View style={s.tabWrap}>
      <View style={s.tabBar}>
        {TABS.map((t) => {
          const on = t.key === tab;
          return (
            <Pressable key={t.key} onPress={() => onChange(t.key)} style={[s.tab, on && s.tabOn]}>
              <Feather name={t.icon} size={18} color={on ? colors.onDark : colors.muted} />
              <T size={11} color={on ? colors.onDark : colors.muted} style={{ marginTop: 4 }}>{t.label}</T>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  screen: { flex: 1 },
  scroll: { flex: 1 },
  scrollContent: { paddingHorizontal: 16, paddingTop: 24 },
  shotScreen: {},
  shotBody: { paddingHorizontal: 16 },
  shotPad: { height: 24 },
  card: { backgroundColor: colors.card, borderRadius: radius, padding: pad, marginBottom: gap, overflow: 'hidden' },
  amberCard: { backgroundColor: colors.amberBg },
  dim: { ...StyleSheet.absoluteFillObject, backgroundColor: 'rgba(39,42,43,0.45)' },
  cardTitle: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 14 },
  row: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 10 },
  divider: { height: 1, backgroundColor: colors.line, marginVertical: 12 },
  tag: { backgroundColor: colors.tagBg, borderRadius: 6, paddingHorizontal: 8, paddingVertical: 3 },
  dot: { width: 8, height: 8, borderRadius: 4, marginRight: 8 },
  pill: { height: 48, borderRadius: 24, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 20 },
  outline: { borderWidth: 1, borderColor: colors.text },
  chipsScroll: { flexGrow: 0, marginBottom: gap },
  chip: {
    height: chipHeight, borderRadius: chipHeight / 2, borderWidth: 1, borderColor: colors.line,
    backgroundColor: colors.card, paddingHorizontal: 18, justifyContent: 'center', marginRight: 8,
  },
  sheetLayer: { ...StyleSheet.absoluteFillObject, justifyContent: 'flex-end', zIndex: 10 },
  scrim: { ...StyleSheet.absoluteFillObject, backgroundColor: colors.scrim },
  sheet: {
    backgroundColor: colors.card, borderTopLeftRadius: 16, borderTopRightRadius: 16,
    paddingHorizontal: pad, paddingTop: 28, paddingBottom: 32,
  },
  sheetButtons: { flexDirection: 'row', marginTop: 24 },
  tabWrap: { paddingHorizontal: 16, paddingBottom: 16, paddingTop: 4, backgroundColor: colors.bg },
  tabBar: {
    flexDirection: 'row', backgroundColor: colors.card, borderRadius: radius, padding: 8,
    justifyContent: 'space-between',
  },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 8, borderRadius: 10 },
  tabOn: { backgroundColor: colors.pill },
});
