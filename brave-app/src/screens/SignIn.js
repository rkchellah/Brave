import React, { useState } from 'react';
import { KeyboardAvoidingView, Platform, StyleSheet, TextInput, View } from 'react-native';
import { Card, Pill, T, Tag } from '../ui';
import { colors, font } from '../theme';
import { signIn } from '../firebase';

// Firebase error codes → a sentence for people. Anything else shows its code.
const MESSAGES = {
  'auth/invalid-email': 'That is not a valid email address.',
  'auth/invalid-credential': 'Email or password is wrong.',
  'auth/wrong-password': 'Email or password is wrong.',
  'auth/user-not-found': 'Email or password is wrong.',
  'auth/user-disabled': 'This account is disabled.',
  'auth/too-many-requests': 'Too many attempts. Wait a few minutes, then try again.',
  'auth/network-request-failed': 'No connection. Check the phone is online.',
};

export default function SignIn() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const submit = async () => {
    if (!email.trim() || !password) { setError('Enter your email and password.'); return; }
    setBusy(true);
    setError(null);
    try {
      await signIn(email, password);          // App switches screens on the auth change
    } catch (e) {
      setError(MESSAGES[e?.code] ?? `Sign-in failed (${e?.code ?? 'unknown error'}).`);
      setBusy(false);
    }
  };

  return (
    <KeyboardAvoidingView style={st.root} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <View style={st.titleRow}>
        <T size={26} weight="medium" color={colors.onDark}>Brave</T>
        <View style={{ marginLeft: 10 }}><Tag>DEMO</Tag></View>
      </View>
      <T size={13} color={colors.onDarkMuted} style={{ marginTop: 10, marginBottom: 24 }}>
        Sign in with the account the bot publishes to. You stay signed in on this phone.
      </T>
      <Card>
        <T size={13} color={colors.muted}>Email</T>
        <TextInput style={st.input} value={email} onChangeText={setEmail} autoCapitalize="none"
                   autoCorrect={false} keyboardType="email-address" textContentType="username"
                   autoComplete="email" editable={!busy} placeholder="you@example.com"
                   placeholderTextColor={colors.faint} />
        <T size={13} color={colors.muted} style={{ marginTop: 16 }}>Password</T>
        <TextInput style={st.input} value={password} onChangeText={setPassword} secureTextEntry
                   textContentType="password" autoComplete="password" editable={!busy}
                   onSubmitEditing={submit} returnKeyType="go" />
        {error && <T size={13} color={colors.red} style={{ marginTop: 14, lineHeight: 19 }}>{error}</T>}
      </Card>
      <Pill label={busy ? 'Signing in…' : 'Sign in'} kind="light" disabled={busy} onPress={submit} />
    </KeyboardAvoidingView>
  );
}

const st = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg, padding: 24, justifyContent: 'center' },
  titleRow: { flexDirection: 'row', alignItems: 'center' },
  input: {
    marginTop: 8, borderWidth: 1, borderColor: colors.line, borderRadius: 8, paddingHorizontal: 12,
    paddingVertical: 10, fontFamily: font.regular, fontSize: 15, color: colors.text,
  },
});
