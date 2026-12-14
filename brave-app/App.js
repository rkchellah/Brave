// Brave app v4: monitor + STOP/START, built from brave-design-files/*.png
// against docs/firebase-contract.md. This build runs on MOCK DATA only
// (src/mock.js); it does not connect to Firebase.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { BackHandler, Platform, StyleSheet, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import {
  useFonts, SourceCodePro_400Regular, SourceCodePro_500Medium, SourceCodePro_600SemiBold,
} from '@expo-google-fonts/source-code-pro';
import { colors } from './src/theme';
import { SHOT, Sheet, TabBar } from './src/ui';
import { MOCK_NOW, STATES, buildMock } from './src/mock';
import Home from './src/screens/Home';
import Trades from './src/screens/Trades';
import TradeDetail from './src/screens/TradeDetail';
import News from './src/screens/News';
import Activity from './src/screens/Activity';
import Status from './src/screens/Status';

// Web only: ?state=offline&tab=home&trade=70000063&sheet=stop&shot=1
const params = (() => {
  if (Platform.OS !== 'web' || typeof window === 'undefined') return {};
  return Object.fromEntries(new URLSearchParams(window.location.search));
})();

// Web: paint the page background so long pages are dark all the way down.
if (Platform.OS === 'web' && typeof document !== 'undefined') {
  document.documentElement.style.backgroundColor = colors.bg;
  document.body.style.backgroundColor = colors.bg;
}

const BOT_ACK_MS = 2500; // mock bot answers a command after 2.5 s

export default function App() {
  const [fontsLoaded] = useFonts({ SourceCodePro_400Regular, SourceCodePro_500Medium, SourceCodePro_600SemiBold });
  const initialState = STATES.some((s) => s.key === params.state) ? params.state : 'running';
  const [stateKey, setStateKey] = useState(initialState);
  const [mock, setMock] = useState(() => buildMock(initialState));
  const [tab, setTab] = useState(params.tab ?? 'home');
  const [tradeId, setTradeId] = useState(params.trade ?? null);
  const [sheet, setSheet] = useState(params.sheet ?? null);
  const loadedAt = useRef(Date.now());
  const [now, setNow] = useState(MOCK_NOW);

  // Mock clock: starts at MOCK_NOW and runs (frozen in screenshot mode).
  useEffect(() => {
    if (SHOT) return undefined;
    const id = setInterval(() => setNow(MOCK_NOW + (Date.now() - loadedAt.current)), 1000);
    return () => clearInterval(id);
  }, []);

  const chooseState = useCallback((key) => {
    setStateKey(key);
    setMock(buildMock(key));
    loadedAt.current = Date.now();
    setNow(MOCK_NOW);
  }, []);

  // Android back: close the sheet, then the trade detail.
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (sheet) { setSheet(null); return true; }
      if (tradeId) { setTradeId(null); return true; }
      return false;
    });
    return () => sub.remove();
  }, [sheet, tradeId]);

  // Writing a command (mock): the app shows "sending…" until the bot's
  // last_command.issued_at equals the timestamp written (contract).
  const send = (action) => {
    setSheet(null);
    const timestamp = new Date(now).toISOString().replace(/\.\d{3}Z$/, '+00:00');
    setMock((m) => ({ ...m, app: { ...m.app, pendingCommand: { action, timestamp, sentAt: now } } }));
    setTimeout(() => {
      setMock((m) => {
        if (m.app.pendingCommand?.timestamp !== timestamp) return m;
        const d = JSON.parse(JSON.stringify(m.data));
        const c = d.bot_status.control;
        c.state = action === 'stop' ? 'stopped' : 'running';
        c.stopped_by = action === 'stop' ? 'app' : null;
        c.stopped_at = action === 'stop' ? timestamp : null;
        c.last_command = { action, issued_at: timestamp, outcome: action === 'stop' ? 'halted' : 'started', handled_at: timestamp };
        d.activity[`-mockcmd${Date.now()}`] = { type: 'control', at: timestamp, action, source: 'app', outcome: c.last_command.outcome };
        return { data: d, app: { ...m.app, pendingCommand: null } };
      });
    }, BOT_ACK_MS);
  };

  if (!fontsLoaded) return <View style={{ flex: 1, backgroundColor: colors.bg }} />;
  const { app } = mock;
  // Mock heartbeat follows the mock clock (12 s behind), except in the offline state.
  const d = stateKey === 'offline'
    ? mock.data
    : { ...mock.data, bot_status: { ...mock.data.bot_status, heartbeat_at: now - 12000 } };

  let screen;
  if (tab === 'trades' && tradeId) {
    screen = <TradeDetail d={d} id={tradeId} onBack={() => setTradeId(null)} />;
  } else if (tab === 'trades') {
    screen = <Trades d={d} now={now} onOpen={setTradeId} />;
  } else if (tab === 'news') {
    screen = <News d={d} now={now} />;
  } else if (tab === 'activity') {
    screen = <Activity d={d} now={now} />;
  } else if (tab === 'status') {
    screen = <Status d={d} app={app} now={now} stateKey={stateKey} onState={chooseState} />;
  } else {
    screen = <Home d={d} app={app} now={now} onStop={() => setSheet('stop')} onStart={() => setSheet('start')}
                   onSeeTrades={() => setTab('trades')} />;
  }

  return (
    <SafeAreaProvider>
      <SafeAreaView style={[st.root, SHOT && st.shotRoot]} edges={['top', 'bottom']}>
        <StatusBar style="light" />
        <View style={SHOT ? null : { flex: 1 }}>{screen}</View>
        <TabBar tab={tab} onChange={(t) => { setTab(t); setTradeId(null); }} />
        {sheet === 'stop' && (
          <Sheet title="Stop the bot?" confirmLabel="Stop bot" onCancel={() => setSheet(null)} onConfirm={() => send('stop')}
                 body="Brave stops opening new trades. Open trades stay protected by their stop-loss and target. You can start it again from here or from the bot PC."
                 note="This is logged in Activity with the time." />
        )}
        {sheet === 'start' && (
          <Sheet title="Start the bot?" confirmLabel="Start bot" onCancel={() => setSheet(null)} onConfirm={() => send('start')}
                 body="Brave starts looking for setups again and may place orders during UK session hours (08:00–12:00 and 13:00–17:00 UK). Guardrail halts are not cleared by this."
                 note="This is logged in Activity with the time." />
        )}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const st = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  shotRoot: { flex: 0, minHeight: '100%' },
});
