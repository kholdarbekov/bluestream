import React from 'react';
import { Input, InputNumber, Select, Switch, TimePicker } from 'antd';
import dayjs from 'dayjs';

import { choiceOf } from './settingValues';

const { TextArea } = Input;

const INTEGER_TOKEN = /^-?\d+$/;

const timeValue = (value) => {
  const match = /^(\d{1,2}):(\d{2})$/.exec(String(value ?? ''));
  return match ? dayjs().hour(Number(match[1])).minute(Number(match[2])).second(0).millisecond(0) : null;
};

// The unfinished text of a JSON or list row (`raw`) is the page's, not the control's: a row unmounts on a group
// switch or a search, and its half-typed text (and the error that text earned) must still be there when it returns.

const JsonControl = ({ label, value, raw, onRaw, onChange, onInvalid, status, t }) => (
  <TextArea
    aria-label={label}
    value={raw ?? JSON.stringify(value ?? null, null, 2)}
    status={status}
    autoSize={{ minRows: 3, maxRows: 14 }}
    style={{ fontFamily: 'monospace', fontSize: 12 }}
    onChange={(event) => {
      onRaw(event.target.value);
      try {
        onChange(JSON.parse(event.target.value));
        onInvalid(null);
      } catch {
        onInvalid(t('settings:error.invalid_json', 'Not valid JSON'));
      }
    }}
  />
);

const ListControl = ({ setting, label, value, raw, onRaw, onChange, onInvalid, status, t }) => {
  const integers = setting.type === 'int_list';
  const tokens = raw ?? (Array.isArray(value) ? value.map(String) : []);
  return (
    <Select
      aria-label={label}
      mode="tags"
      value={tokens}
      status={status}
      open={false}
      suffixIcon={null}
      // The backend splits a list on commas only; a text item may hold spaces ("bank transfer").
      tokenSeparators={integers ? [',', ' '] : [',']}
      placeholder={t('settings:control.list_placeholder', 'Type a value and press Enter')}
      style={{ width: '100%' }}
      onChange={(next) => {
        const cleaned = next.map((token) => String(token).trim()).filter(Boolean);
        onRaw(cleaned);
        if (integers && cleaned.some((token) => !INTEGER_TOKEN.test(token))) {
          onInvalid(t('settings:error.whole_numbers', 'Whole numbers only'));
          return;
        }
        onInvalid(null);
        onChange(integers ? cleaned.map(Number) : cleaned);
      }}
    />
  );
};

/** The refusal of a number outside the def's published bounds, in the backend's words; null when it is inside. */
const outOfRange = (setting, number, t) => {
  if (setting.min !== null && setting.min !== undefined && number < Number(setting.min)) {
    return t('settings:error.at_least', 'Must be at least {{min}}', { min: setting.min });
  }
  if (setting.max !== null && setting.max !== undefined && number > Number(setting.max)) {
    return t('settings:error.at_most', 'Must be at most {{max}}', { max: setting.max });
  }
  return null;
};

/**
 * The typed control of one setting. `value` is what the row shows now (the unsaved edit, else the effective value);
 * `onChange` gets a value of the setting's type, `onInvalid` a message while the typed value cannot be saved. `label`
 * is the translated setting label (the control's accessible name); `raw`/`onRaw` carry a JSON or list row's unfinished
 * text. Bounds and choices are the backend's (`min`, `max`, `choices`); the backend validates every save again.
 */
const SettingControl = ({ setting, label, value, raw, onRaw, onChange, onInvalid, status, unitText, t }) => {
  const common = { 'aria-label': label, status };
  switch (setting.type) {
    case 'bool':
      return <Switch aria-label={label} checked={Boolean(value)} onChange={(checked) => onChange(checked)} />;
    case 'int':
    case 'float':
    case 'decimal': {
      const decimal = setting.type === 'decimal';
      const sendsString = decimal && typeof setting.effective_value === 'string';
      // No min/max on the input: it would silently clamp a typed value to the bound. The row says why instead.
      return (
        <InputNumber
          {...common}
          value={value ?? null}
          precision={setting.type === 'int' ? 0 : undefined}
          step={setting.type === 'int' ? 1 : 0.1}
          stringMode={decimal}
          addonAfter={unitText || undefined}
          style={{ width: '100%' }}
          onChange={(next) => {
            if (next === null || next === undefined || next === '') {
              onInvalid(null);
              onChange(null);
              return;
            }
            onInvalid(outOfRange(setting, Number(next), t));
            onChange(sendsString ? String(next) : Number(next));
          }}
        />
      );
    }
    case 'enum':
      return (
        <Select
          {...common}
          value={value}
          style={{ width: '100%' }}
          options={(setting.choices || []).map(choiceOf)}
          onChange={(next) => onChange(next)}
        />
      );
    case 'time_hhmm':
      return (
        <TimePicker
          {...common}
          value={timeValue(value)}
          format="HH:mm"
          minuteStep={1}
          needConfirm={false}
          style={{ width: '100%' }}
          onChange={(next) => onChange(next ? next.format('HH:mm') : null)}
        />
      );
    case 'int_list':
    case 'str_list':
      if (setting.choices) {
        // A list limited to the def's choices picks them; free tags would only be refused on save.
        return (
          <Select
            {...common}
            mode="multiple"
            value={Array.isArray(value) ? value : []}
            style={{ width: '100%' }}
            options={setting.choices.map(choiceOf)}
            onChange={(next) => onChange(next)}
          />
        );
      }
      return (
        <ListControl
          setting={setting} label={label} value={value} raw={raw} onRaw={onRaw}
          onChange={onChange} onInvalid={onInvalid} status={status} t={t}
        />
      );
    case 'json':
      return (
        <JsonControl
          label={label} value={value} raw={raw} onRaw={onRaw}
          onChange={onChange} onInvalid={onInvalid} status={status} t={t}
        />
      );
    case 'text':
      return (
        <TextArea
          {...common}
          value={value ?? ''}
          autoSize={{ minRows: 2, maxRows: 10 }}
          onChange={(event) => onChange(event.target.value)}
        />
      );
    default:
      // str, url, email
      return (
        <Input
          {...common}
          value={value ?? ''}
          type={setting.type === 'email' ? 'email' : setting.type === 'url' ? 'url' : 'text'}
          addonAfter={unitText || undefined}
          onChange={(event) => onChange(event.target.value)}
        />
      );
  }
};

export default SettingControl;
