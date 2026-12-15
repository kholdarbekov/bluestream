/**
 * The Orders page's edit previews (Edit Items, Change payment method) publish `blocking_reasons` and `warnings` as
 * `<code>: <names>` strings, or a bare `<code>`. The accessory ones (spec 2026-11-18 §6.5 W4/W5, §6.14, §6.20) and a
 * held agent order's (`order_awaiting_staff_approval`, owner-decisions batch O7) and an out-of-zone order's
 * (`order_address_outside_delivery_zone`, zone refusal 2026-12-14) are worded
 * here from seeded admin copy (scripts/seed_backend_translations.py, ADMIN_UI_ORDER_TRANSLATIONS), keyed by the code
 * before the colon, with what follows it as `{{names}}`. Any other reason shows as published.
 *
 * A warning `<code>_remedy: …` is the remedy of the blocking reason `<code>` (OrderEditService's
 * CASH_ONLY_NEEDS_CASH_ORDER_REMEDY): it is shown beside that reason, not among the warnings.
 *
 * A Map because the code comes off the wire (security/detect-object-injection).
 */
const EDIT_REASON_COPY = new Map([
  [
    'cash_only_needs_cash_order',
    ['ui.orders.edit_reason.cash_only_needs_cash_order', 'These items are sold for cash only, and this order is not paid in cash: {{names}}'],
  ],
  ['cash_only_needs_cash_order_remedy', ['ui.orders.edit_reason.cash_only_needs_cash_order_remedy', 'Sell them on a separate cash order.']],
  ['cash_only_items', ['ui.orders.edit_reason.cash_only_items', 'These items are sold for cash only, so this order stays on cash: {{names}}']],
  ['accessory_after_delivery', ['ui.orders.edit_reason.accessory_after_delivery', 'Accessories cannot be changed or added after delivery.']],
  ['stock_unavailable', ['ui.orders.edit_reason.stock_unavailable', 'Not enough available to sell: {{names}}']],
  ['van_short', ['ui.orders.edit_reason.van_short', "The driver's van does not have enough free units: {{names}}"]],
  [
    'order_awaiting_staff_approval',
    ['ui.orders.edit_reason.order_awaiting_staff_approval', "This order waits for a manager's approval on the Order approvals page; its payment method cannot change until then."],
  ],
  // Zone refusal (owner 2026-12-14): OrderPaymentMethodEditService.preview refuses a card rail or a business account
  // for an order whose address is outside the delivery zone.
  [
    'order_address_outside_delivery_zone',
    ['ui.orders.edit_reason.order_address_outside_delivery_zone', "This order's address is outside the delivery zone, so it cannot move to a card payment or a business account. Change the order's address first."],
  ],
]);
const REMEDY_SUFFIX = '_remedy';

const parse = (reason) => {
  const text = String(reason);
  const colon = text.indexOf(':');
  return colon < 0 ? { code: text.trim(), names: '' } : { code: text.slice(0, colon).trim(), names: text.slice(colon + 1).trim() };
};

/** One published reason or warning, in the admin's language when its code has copy, else as published. */
export const editReasonText = (t, reason) => {
  const { code, names } = parse(reason);
  const copy = EDIT_REASON_COPY.get(code);
  return copy ? t(copy[0], copy[1], { names }) : String(reason);
};

/**
 * `{reasons: [{reason, remedy}], warnings}`: each blocking reason with the `<code>_remedy` warning that goes with it
 * (or none), and the warnings no reason took.
 */
export const pairEditReasons = (blockingReasons, warnings) => {
  const published = warnings || [];
  const remedies = new Map(published.map((warning) => [parse(warning).code, warning]));
  const taken = new Set();
  const reasons = (blockingReasons || []).map((reason) => {
    const remedy = remedies.get(`${parse(reason).code}${REMEDY_SUFFIX}`);
    if (remedy !== undefined) taken.add(remedy);
    return { reason, remedy };
  });
  return { reasons, warnings: published.filter((warning) => !taken.has(warning)) };
};
