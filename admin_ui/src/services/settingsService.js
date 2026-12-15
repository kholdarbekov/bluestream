import api from './api';

/**
 * Admin Settings (spec 2026-12-13 §6): the Settings page's calls, one per route of business_app/api/admin_settings.py.
 * The backend publishes every setting's type, bounds, choices, default and effective value, so the page never
 * re-decides a rule the backend owns. Every call answers the route's payload (the `data` of the envelope).
 */
const unwrap = (response) => {
  const body = response?.data;
  return body && typeof body === 'object' && !Array.isArray(body) && 'data' in body ? body.data : body;
};

// A refused save (`SettingsValidationError`) answers 400 with this code and `data.errors = {KEY: message}`; the page
// shows each message on its row, so api.js does not toast it as well.
export const SETTINGS_HANDLED_CODES = ['SETTINGS_INVALID'];
const WRITE = { handledErrorCodes: SETTINGS_HANDLED_CODES };

export const SETTINGS_QUERY_KEY = ['adminSettings'];
export const CLIENT_SETTINGS_QUERY_KEY = ['adminSettings', 'client'];

const settingsService = {
  // `{groups: [{id, label, description, related_pages: [{slug, label, path}]}], settings: [{key, group, section, type, ..., effective_value, source}]}`.
  list: async () => unwrap(await api.get('/admin/settings')),
  // `changes`: `{KEY: value}`, all or nothing. Answers the list payload plus `changed: [KEY]` and
  // `restart_required: [service]`; a refusal is a 400 whose body names the refused keys (`settingErrorsFrom`).
  update: async (changes) => unwrap(await api.patch('/admin/settings', { changes }, WRITE)),
  // Deletes the overrides of `keys`; answers the list payload (plus `restart_required`).
  reset: async (keys) => unwrap(await api.post('/admin/settings/reset', { keys }, WRITE)),
  // `{KEY: value}` of the settings the admin UI itself reads (`client=True` defs).
  client: async () => unwrap(await api.get('/admin/settings/client')),
};

export default settingsService;
