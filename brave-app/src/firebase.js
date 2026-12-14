// The app's only connection to Firebase (contract: the bot writes, the app
// reads, and writes only `commands`). The web config below identifies the
// project; it is not a secret. Access is controlled by the database rules:
// a signed-in user can read only users/<own uid>/ and write only commands.
import { Platform } from 'react-native';
import Constants from 'expo-constants';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { getApp, getApps, initializeApp } from 'firebase/app';
import * as FirebaseAuth from 'firebase/auth';
import { getDatabase, onValue, ref, set } from 'firebase/database';

const FIREBASE_CONFIG = {
  apiKey: 'AIzaSyD-XejoT5DumL1DCM7v22CdQepJ6hbnE_M',
  authDomain: 'thunder-23e63.firebaseapp.com',
  databaseURL: 'https://thunder-23e63-default-rtdb.firebaseio.com',
  projectId: 'thunder-23e63',
  storageBucket: 'thunder-23e63.firebasestorage.app',
  messagingSenderId: '58146334585',
  appId: '1:58146334585:web:ef38eb25b1f3bc863ef1a8',
};

// The MT5 account to show (D35): app.json → expo.extra.braveAccount.
export const ACCOUNT = String(Constants.expoConfig?.extra?.braveAccount ?? '');

const app = getApps().length ? getApp() : initializeApp(FIREBASE_CONFIG);

// Stay signed in: on the phone the session is kept in AsyncStorage; on the
// web, in the browser's local storage (getAuth's default).
function makeAuth() {
  if (Platform.OS === 'web') return FirebaseAuth.getAuth(app);
  try {
    return FirebaseAuth.initializeAuth(app, {
      persistence: FirebaseAuth.getReactNativePersistence(AsyncStorage),
    });
  } catch (e) {
    return FirebaseAuth.getAuth(app);       // already initialised (fast refresh)
  }
}
export const auth = makeAuth();
const db = getDatabase(app);

export const accountPath = (uid) => `users/${uid}/accounts/${ACCOUNT}`;

export const signIn = (email, password) => FirebaseAuth.signInWithEmailAndPassword(auth, email.trim(), password);
export const signOut = () => FirebaseAuth.signOut(auth);
export const onUser = (cb) => FirebaseAuth.onAuthStateChanged(auth, cb);

// The whole account node, live. cb(value, error).
export function watchAccount(uid, cb) {
  return onValue(ref(db, accountPath(uid)), (snap) => cb(snap.val(), null), (err) => cb(null, err));
}

// Whether this device currently reaches the Firebase servers.
export function watchConnected(cb) {
  return onValue(ref(db, '.info/connected'), (snap) => cb(snap.val() === true));
}

// Phone clock minus server clock (ms). The heartbeat is a server timestamp, so
// "now" = Date.now() + offset: a wrong phone clock can't fake "offline" (contract).
export function watchServerOffset(cb) {
  return onValue(ref(db, '.info/serverTimeOffset'), (snap) => cb(Number(snap.val()) || 0));
}

// STOP / START (contract `commands`): {action, timestamp}. The bot echoes the
// timestamp string back in bot_status.control.last_command.issued_at.
export function sendCommand(uid, action) {
  const timestamp = new Date().toISOString().replace(/\.\d{3}Z$/, '+00:00');
  return set(ref(db, `${accountPath(uid)}/commands`), { action, timestamp }).then(() => timestamp);
}
