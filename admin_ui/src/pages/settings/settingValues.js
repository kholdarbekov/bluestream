/**
 * Pure helpers of the Settings page: how a value is compared, shown and matched, and how a refusal's per-key errors
 * are read. No rule the backend owns (bounds, choices, coercion) is restated here; the page shows what the backend
 * publishes and the backend validates every save.
 */

/** A map's own entry, or undefined (never one of Object.prototype's). */
// eslint-disable-next-line security/detect-object-injection
export const own = (map, key) => (Object.prototype.hasOwnProperty.call(map, key) ? map[key] : undefined);

/** A copy of `map` with `key` set to `value`. */
export const withKey = (map, key, value) => ({ ...map, ...Object.fromEntries([[key, value]]) });

/** A copy of `map` without `key` (the same object when it has no such key). */
export const withoutKey = (map, key) => (
  Object.prototype.hasOwnProperty.call(map, key)
    ? Object.fromEntries(Object.entries(map).filter(([entry]) => entry !== key))
    : map
);

export const NUMBER_TYPES = ['int', 'float', 'decimal'];
export const LIST_TYPES = ['int_list', 'str_list'];

// The services a restart-bound setting names, in English: the fallback of `settings:service.<name>`.
export const SERVICE_LABELS = new Map([
  ['business_app', 'Backend'],
  ['celery_worker', 'Celery worker'],
  ['celery_beat', 'Celery beat'],
  ['telegram_bot', 'Customer bot'],
  ['staff_bot', 'Staff bot'],
  ['admin_ui', 'Admin UI'],
]);

const normalise = (type, value) => {
  if (value === undefined) return null;
  if (type === 'decimal' || type === 'float') {
    if (value === null || value === '') return null;
    const number = Number(value);
    return Number.isNaN(number) ? value : number;
  }
  return value;
};

/** Whether two values of one setting are the same (a decimal's `"1.50"` equals `1.5`). */
export const valuesEqual = (type, a, b) => (
  JSON.stringify(normalise(type, a)) === JSON.stringify(normalise(type, b))
);

/** The stable key of a section name, for `settings:section.<group>.<slug>`. */
export const sectionSlug = (section) => String(section || 'general')
  .toLowerCase()
  .replace(/[^a-z0-9]+/g, '_')
  .replace(/^_+|_+$/g, '') || 'general';

/** A choice of a def, whether the backend published `value`, `[value, label]` or `{value, label}`. */
export const choiceOf = (choice) => {
  if (Array.isArray(choice)) return { value: choice[0], label: String(choice[1] ?? choice[0]) };
  if (choice && typeof choice === 'object' && 'value' in choice) {
    return { value: choice.value, label: choice.label ?? String(choice.value) };
  }
  return { value: choice, label: String(choice) };
};

/**
 * A value as one line of text. `t` words the empty and on/off values; `unitText` is the already translated unit.
 */
export const formatValue = (setting, value, t, unitText) => {
  if (value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) {
    return t('settings:value.empty', '(empty)');
  }
  if (setting.type === 'bool') {
    return value ? t('settings:value.on', 'On') : t('settings:value.off', 'Off');
  }
  if (setting.type === 'enum') {
    const match = (setting.choices || []).map(choiceOf).find((choice) => choice.value === value);
    return match ? match.label : String(value);
  }
  if (Array.isArray(value)) {
    const choices = (setting.choices || []).map(choiceOf);
    return value.map((item) => choices.find((choice) => choice.value === item)?.label ?? item).join(', ');
  }
  if (setting.type === 'json' || typeof value === 'object') return JSON.stringify(value);
  return unitText ? `${value} ${unitText}` : String(value);
};

/** Whether a setting matches the search text, by its key, its label or its description (English and translated). */
export const matchesSearch = (setting, query, label, description) => {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [setting.key, setting.label, setting.description, label, description]
    .filter(Boolean)
    .some((text) => String(text).toLowerCase().includes(needle));
};

const isPlainObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

/**
 * The per-key messages of a refused save: `{KEY: message}`. Reads `errors` as an object at the top of the body or
 * under `data`/`details`, or the `["KEY: message", ...]` list `error_response` flattens an errors dict into.
 */
export const settingErrorsFrom = (error, knownKeys) => {
  const body = error?.response?.data;
  if (!body) return {};
  const candidates = [body.errors, body.data?.errors, body.details?.errors, body.data?.details?.errors];
  const asObject = candidates.find(isPlainObject);
  if (asObject) {
    return Object.fromEntries(
      Object.entries(asObject).map(([key, message]) => [key, Array.isArray(message) ? message.join(' ') : String(message)]),
    );
  }
  const asList = candidates.find(Array.isArray);
  if (!asList) return {};
  const known = new Set(knownKeys);
  const errors = new Map();
  asList.forEach((line) => {
    const text = String(line);
    const separator = text.indexOf(':');
    if (separator <= 0) return;
    const key = text.slice(0, separator).trim();
    if (!known.has(key)) return;
    const said = text.slice(separator + 1).trim();
    errors.set(key, errors.has(key) ? `${errors.get(key)} ${said}` : said);
  });
  return Object.fromEntries(errors);
};
