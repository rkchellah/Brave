// Where the app's data comes from. 'mock' = src/mock.js (no network at all).
// When Firebase is connected this becomes 'firebase', and everything that
// exists only for previewing (the MOCK DATA tag, the Preview states card)
// disappears, because those are rendered only when MOCK is true.
export const DATA_SOURCE = 'mock';
export const MOCK = DATA_SOURCE === 'mock';
