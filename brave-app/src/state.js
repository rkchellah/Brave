// Derived display states (contract "Screens: Home"). Formatting logic only.
export const OFFLINE_AFTER_MS = 120000;
export const CONFIRM_TIMEOUT_MS = 30000;

export const offline = (d, now) =>
  d.bot_status.bot_online === false || now - d.bot_status.heartbeat_at > OFFLINE_AFTER_MS;

export const halted = (d) => d.guardrails.blocked && d.guardrails.halt === true;

// "sending…" until the bot's last_command.issued_at equals what the app wrote.
export const sending = (d, app) =>
  !!app.pendingCommand && d.bot_status.control.last_command?.issued_at !== app.pendingCommand.timestamp;

export const notConfirmed = (app, now) =>
  !!app.pendingCommand && now - app.pendingCommand.sentAt > CONFIRM_TIMEOUT_MS;
