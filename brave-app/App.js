// Brave app v4: monitor + STOP/START, built from brave-design-files/*.png
// against docs/firebase-contract.md. Reads users/<uid>/accounts/<account>/
// from Firebase (account from app.json → extra.braveAccount) and writes only
// `commands`. No mock data in this build.
import React, { useEffect, useState } from 'react';
import { ActivityIndicator, BackHandler, Platform, StyleSheet, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import {
  useFonts, SourceCodePro_400Regular, SourceCodePro_500Medium, SourceCodePro_600SemiBold,
} from '@expo-google-fonts/source-code-pro';
import { colors } from './src/theme';
import { Card, Pill, Sheet, T, TabBar } from './src/ui';
import { ACCOUNT, accountPath, onUser, sendCommand, signOut, watchAccount, watchConnected, watchServerOffset } from './src/firebase';
import { hasData, normalize } from './src/normalize';
import SignIn from './src/screens/SignIn';
import Home from './src/screens/Home';
import Trades from './src/screens/Trades';
import TradeDetail from './src/screens/TradeDetail';
import News from './src/screens/News';
import Activity from './src/screens/Activity';
import Status from './src/screens/Status';

// Web: paint the page background so long pages are dark all the way down.
if (Platform.OS === 'web' && typeof document !== 'undefined') {
  document.documentElement.style.backgroundColor = colors.bg;
  document.body.style.backgroundColor = colors.bg;
}

export default function App() {
  const [fontsLoaded] = useFonts({ SourceCodePro_400Regular, SourceCodePro_500Medium, SourceCodePro_600SemiBold });
  const [user, setUser] = useState(undefined);       // undefined = still restoring the saved session
  const [raw, setRaw] = useState(undefined);         // undefined = first read not back yet
  const [readError, setReadError] = useState(null);
  const [connected, setConnected] = useState(false);
  const [pendingCommand, setPendingCommand] = useState(null);
  const [sendError, setSendError] = useState(null);
  const [tab, setTab] = useState('home');
  const [tradeId, setTradeId] = useState(null);
  const [sheet, setSheet] = useState(null);
  const [offset, setOffset] = useState(0);
  const [now, setNow] = useState(Date.now());

  useEffect(() => onUser((u) => setUser(u ?? null)), []);

  useEffect(() => {
    setRaw(undefined);
    setReadError(null);
    setPendingCommand(null);
    if (!user) return undefined;
    const stopData = watchAccount(user.uid, (value, err) => {
      if (err) { setReadError(err); return; }
      setReadError(null);
      setRaw(value);
    });
    const stopConn = watchConnected(setConnected);
    const stopOffset = watchServerOffset(setOffset);
    return () => { stopData(); stopConn(); stopOffset(); };
  }, [user]);

  useEffect(() => {
    setNow(Date.now() + offset);
    const id = setInterval(() => setNow(Date.now() + offset), 1000);
    return () => clearInterval(id);
  }, [offset]);

  // Android back: close the sheet, then the trade detail.
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (sheet) { setSheet(null); return true; }
      if (tradeId) { setTradeId(null); return true; }
      return false;
    });
    return () => sub.remove();
  }, [sheet, tradeId]);

  const d = raw && hasData(raw) ? normalize(raw) : null;

  // The bot confirmed: last_command.issued_at equals the timestamp written (contract).
  const ackedAt = d?.bot_status.control.last_command?.issued_at;
  useEffect(() => {
    if (pendingCommand && ackedAt === pendingCommand.timestamp) setPendingCommand(null);
  }, [ackedAt, pendingCommand]);

  const send = async (action) => {
    setSheet(null);
    setSendError(null);
    try {
      const timestamp = await sendCommand(user.uid, action);
      setPendingCommand({ action, timestamp, sentAt: Date.now() });
    } catch (e) {
      setSendError(`Could not send ${action}: ${e?.code ?? e?.message ?? 'unknown error'}`);
    }
  };

  if (!fontsLoaded || user === undefined) return <Splash />;
  if (!user) return <Shell><SignIn /></Shell>;
  if (!ACCOUNT) return <Shell><Notice title="No account configured" body="app.json → expo.extra.braveAccount is empty." /></Shell>;
  if (readError) {
    return (
      <Shell>
        <Notice title="Cannot read the bot's data"
                body={`${readError.code ?? readError.message}. Signed in as ${user.email}. The database rules allow only your own users/<uid>/ path.`}
                onSignOut={signOut} />
      </Shell>
    );
  }
  if (raw === undefined) return <Splash />;
  if (!d) {
    return (
      <Shell>
        <Notice title="Waiting for the bot"
                body={`Nothing published yet for account ${ACCOUNT} (${accountPath('<uid>')}). Start the bot on the PC; this screen updates by itself.`}
                onSignOut={signOut} />
      </Shell>
    );
  }

  const app = { firebaseConnected: connected, pendingCommand, sendError, email: user.email };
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
    screen = <Status d={d} app={app} now={now} onSignOut={signOut} />;
  } else {
    screen = <Home d={d} app={app} now={now} onStop={() => setSheet('stop')} onStart={() => setSheet('start')}
                   onSeeTrades={() => setTab('trades')} />;
  }

  return (
    <Shell>
      <View style={{ flex: 1 }}>{screen}</View>
      <TabBar tab={tab} onChange={(t) => { setTab(t); setTradeId(null); }} />
      {sheet === 'stop' && (
        <Sheet title="Stop the bot?" confirmLabel="Stop bot" onCancel={() => setSheet(null)} onConfirm={() => send('stop')}
               body="Brave stops placing new orders. Pending orders stay at the broker and can still fill; open trades keep their stop-loss and target. To remove a pending order, delete it in MT5. You can start Brave again from here or from the bot PC."
               note="This is logged in Activity with the time." />
      )}
      {sheet === 'start' && (
        <Sheet title="Start the bot?" confirmLabel="Start bot" onCancel={() => setSheet(null)} onConfirm={() => send('start')}
               body="Brave starts looking for setups again and may place orders during UK session hours (08:00–12:00 and 13:00–17:00 UK). Guardrail halts are not cleared by this."
               note="This is logged in Activity with the time." />
      )}
    </Shell>
  );
}

function Shell({ children }) {
  return (
    <SafeAreaProvider>
      <SafeAreaView style={st.root} edges={['top', 'bottom']}>
        <StatusBar style="light" />
        {children}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

function Splash() {
  return (
    <View style={[st.root, st.center]}>
      <ActivityIndicator color={colors.onDark} />
    </View>
  );
}

function Notice({ title, body, onSignOut }) {
  return (
    <View style={[st.root, { padding: 24, justifyContent: 'center' }]}>
      <T size={26} weight="medium" color={colors.onDark} style={{ marginBottom: 20 }}>Brave</T>
      <Card>
        <T size={17} weight="medium">{title}</T>
        <T size={13} style={{ marginTop: 10, lineHeight: 20 }}>{body}</T>
      </Card>
      {onSignOut && <Pill label="Sign out" kind="dark" onPress={onSignOut} />}
    </View>
  );
}

const st = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  center: { alignItems: 'center', justifyContent: 'center' },
});
