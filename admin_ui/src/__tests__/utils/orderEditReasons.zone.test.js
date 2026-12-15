/**
 * `editReasonText` words the payment-method preview's zone refusal (zone refusal, owner 2026-12-14; plan
 * docs/superpowers/plans/2026-12-14-zone-refusal-build-plan.md §4.11, Batch C).
 *
 * OrderPaymentMethodEditService.preview publishes the bare code `order_address_outside_delivery_zone` when a card rail
 * (click / card / payme) or a business account is refused for the order's address. The helper reads the seeded row
 * `ui.orders.edit_reason.order_address_outside_delivery_zone` (scripts/seed_backend_translations.py) through a real
 * i18next instance (src/testing/seededUiCatalog.js), in each language, and never shows the raw code.
 */
import { editReasonText, pairEditReasons } from '../../utils/orderEditReasons';
import { loadUiCatalog, uiT } from '../../testing/seededUiCatalog';

const CODE = 'order_address_outside_delivery_zone';
const KEY = `ui.orders.edit_reason.${CODE}`;
const CATALOG = loadUiCatalog([KEY]);

it.each(['en', 'uz', 'ru'])('returns the seeded copy, not the code (%s)', (lang) => {
  const t = uiT(CATALOG, lang);

  const text = editReasonText(t, CODE);

  expect(text).toBe(CATALOG[lang][KEY]);
  expect(text).not.toContain(CODE);
});

it('the English is the sentence the admin reads', () => {
  expect(editReasonText(uiT(CATALOG, 'en'), CODE)).toBe(
    "This order's address is outside the delivery zone, so it cannot move to a card payment or a business account. "
      + "Change the order's address first.",
  );
});

it('pairs as a blocking reason with no remedy and leaves the warnings alone', () => {
  expect(pairEditReasons([CODE], ['cod_debt_limit_bypassed'])).toEqual({
    reasons: [{ reason: CODE, remedy: undefined }],
    warnings: ['cod_debt_limit_bypassed'],
  });
});
