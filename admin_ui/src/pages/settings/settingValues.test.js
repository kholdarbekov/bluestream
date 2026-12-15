import { formatValue, matchesSearch, sectionSlug, settingErrorsFrom, valuesEqual } from './settingValues';

const t = (key, fallback) => fallback;
const refusal = (body) => ({ response: { status: 400, data: body } });

describe('settingErrorsFrom', () => {
  const keys = ['MIN_ORDER_AMOUNT', 'PAYMENT_TIMEOUT_MINUTES'];

  it('reads an errors object at the top of the body or under data', () => {
    expect(settingErrorsFrom(refusal({ errors: { MIN_ORDER_AMOUNT: 'Too big' } }), keys)).toEqual({ MIN_ORDER_AMOUNT: 'Too big' });
    expect(settingErrorsFrom(refusal({ data: { errors: { PAYMENT_TIMEOUT_MINUTES: ['Too small', 'Whole minutes'] } } }), keys))
      .toEqual({ PAYMENT_TIMEOUT_MINUTES: 'Too small Whole minutes' });
  });

  it('reads the "KEY: message" list error_response flattens a dict into, ignoring lines of no known key', () => {
    expect(settingErrorsFrom(refusal({ errors: ['MIN_ORDER_AMOUNT: Too big', 'changes: Field required', 'plain'] }), keys))
      .toEqual({ MIN_ORDER_AMOUNT: 'Too big' });
  });

  it('answers nothing for a refusal without per-key errors', () => {
    expect(settingErrorsFrom(refusal({ message: 'Forbidden' }), keys)).toEqual({});
    expect(settingErrorsFrom(new Error('Network Error'), keys)).toEqual({});
  });
});

describe('valuesEqual', () => {
  it('compares decimals by number and lists and objects by content', () => {
    expect(valuesEqual('decimal', '1.50', 1.5)).toBe(true);
    expect(valuesEqual('decimal', '1.5', '1.6')).toBe(false);
    expect(valuesEqual('int_list', [1, 2], [1, 2])).toBe(true);
    expect(valuesEqual('json', { a: 1 }, { a: 2 })).toBe(false);
    expect(valuesEqual('str', null, undefined)).toBe(true);
  });
});

describe('formatValue', () => {
  it('words empty, bool, enum, list and unit values', () => {
    expect(formatValue({ type: 'str' }, '', t)).toBe('(empty)');
    expect(formatValue({ type: 'bool' }, false, t)).toBe('Off');
    expect(formatValue({ type: 'enum', choices: [{ value: 'here', label: 'HERE' }] }, 'here', t)).toBe('HERE');
    expect(formatValue({ type: 'enum', choices: ['osrm'] }, 'osrm', t)).toBe('osrm');
    expect(formatValue({ type: 'int_list' }, [1, 3], t)).toBe('1, 3');
    expect(formatValue({ type: 'int' }, 60, t, 'minutes')).toBe('60 minutes');
    expect(formatValue({ type: 'json' }, { a: 1 }, t)).toBe('{"a":1}');
  });
});

describe('matchesSearch and sectionSlug', () => {
  it('matches the key, the English and the translated words, case-insensitively', () => {
    const setting = { key: 'MIN_ORDER_AMOUNT', label: 'Minimum order', description: 'Smallest total' };
    expect(matchesSearch(setting, 'min_order', '', '')).toBe(true);
    expect(matchesSearch(setting, 'SMALLEST', '', '')).toBe(true);
    expect(matchesSearch(setting, 'buyurtma', 'Eng kam buyurtma', '')).toBe(true);
    expect(matchesSearch(setting, 'payme', '', '')).toBe(false);
  });

  it('slugs a section name for its translation key', () => {
    expect(sectionSlug('Payment timeouts & reconcile')).toBe('payment_timeouts_reconcile');
    expect(sectionSlug('')).toBe('general');
  });
});
