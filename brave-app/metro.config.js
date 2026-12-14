// Firebase JS SDK on Expo SDK 53: with package "exports" on, Metro can load the
// browser and React Native builds of @firebase/auth side by side ("Component
// auth has not been registered yet"). Off, it uses each package's
// "react-native" field, so auth is the RN build with AsyncStorage persistence.
const { getDefaultConfig } = require('expo/metro-config');

const config = getDefaultConfig(__dirname);
config.resolver.sourceExts.push('cjs');
config.resolver.unstable_enablePackageExports = false;

module.exports = config;
