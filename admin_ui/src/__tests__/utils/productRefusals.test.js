import i18next from 'i18next';
import { productRefusalText } from '../../utils/productRefusals';

// The Products page words a PRODUCT_FACT_CHANGE_BLOCKED refusal by its `details.reason` (spec 2026-12-02 §5, B7).
// A contract reason names the contracts the admin must clear, from `details.contracts`. A real i18next instance with
// no resources, so the sentence is the inline English fallback with the contract numbers interpolated into it.
describe('productRefusalText', () => {
  let t;

  beforeAll(async () => {
    const instance = i18next.createInstance();
    await instance.init({ lng: 'en', resources: {}, interpolation: { escapeValue: false } });
    t = instance.t.bind(instance);
  });

  const refusal = (details) => ({
    response: { status: 409, data: { success: false, error_code: 'PRODUCT_FACT_CHANGE_BLOCKED', details } },
  });
  const contracts = [
    { id: 7, contract_number: 'C-1' },
    { id: 9, contract_number: 'C-2' },
  ];

  it('names every contract with a bank-transfer price for the product', () => {
    expect(productRefusalText(t, refusal({ reason: 'contract_bank_price', contracts }))).toBe(
      'A contract has a bank-transfer price for this product (C-1, C-2), so it cannot be made cash only or moved into Accessories. Clear that price on the contract first.',
    );
  });

  it('names every contract that pays for the product from its prepayment', () => {
    expect(productRefusalText(t, refusal({ reason: 'contract_prepayment_line', contracts }))).toBe(
      'A contract pays for this product from its prepayment (C-1, C-2), so it cannot be made cash only or moved into Accessories. Turn off prepayment for it on the contract first.',
    );
  });

  it('keeps the other reasons as they were', () => {
    expect(productRefusalText(t, refusal({ reason: 'live_subscription' }))).toBe(
      'This product is on an active, paused or trial subscription, so it cannot be made cash only or moved into Accessories.',
    );
  });

  it('answers null for a reason it does not word', () => {
    expect(productRefusalText(t, refusal({ reason: 'something_else', contracts }))).toBeNull();
  });
});
