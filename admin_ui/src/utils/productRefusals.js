import { apiErrorCode, apiErrorDetails } from './apiError';

// The coded refusals of a product save (`ProductService.check_product_save`, spec 2026-11-18 §6.8, §6.22), each worded
// by the Products page's own seeded `ui.products.error.*` row (scripts/seed_backend_translations.py), never by the
// backend's English sentence. The inline English is the seeded `en`, byte for byte.
const PRODUCT_SAVE_COPY = {
  PRODUCT_STOCK_NOT_ZERO: [
    'ui.products.error.stock_not_zero',
    'Set the stock to 0 and close its open orders before moving a product into Accessories. Record a receipt on the Van stock page afterwards.',
  ],
  PRODUCT_NAMED_BY_REWARD: [
    'ui.products.error.named_by_reward',
    'An active free-product reward gives this product away, so it cannot be moved into Accessories. Switch the reward off or give it another product first.',
  ],
  PRODUCT_STOCK_MANAGED_BY_VAN_STOCK: [
    'ui.products.error.stock_managed_by_van_stock',
    'An accessory\'s stock is managed on the Van stock page. Record a receipt, a load or a count there.',
  ],
  PRODUCT_ACCESSORY_TRYOUT: [
    'ui.products.error.accessory_tryout',
    'An accessory cannot be a try-out product.',
  ],
  PRODUCT_ACCESSORY_RETURNABLE: [
    'ui.products.error.accessory_returnable',
    'An accessory cannot track returnable bottles.',
  ],
  PRODUCT_COUNTED_TWICE: [
    'ui.products.error.counted_twice',
    'An accessory is counted on the van, so it cannot also be counted on the driver\'s trip.',
  ],
};

// PRODUCT_FACT_CHANGE_BLOCKED is worded by its `details.reason`; a contract reason names the contracts the admin must
// clear (`details.contracts`, interpolated as {{contracts}}).
const FACT_CHANGE_COPY = {
  live_subscription: [
    'ui.products.error.fact_change_blocked.live_subscription',
    'This product is on an active, paused or trial subscription, so it cannot be made cash only or moved into Accessories.',
  ],
  contract_bank_price: [
    'ui.products.error.fact_change_blocked.contract_bank_price',
    'A contract has a bank-transfer price for this product ({{contracts}}), so it cannot be made cash only or moved into Accessories. Clear that price on the contract first.',
  ],
  contract_prepayment_line: [
    'ui.products.error.fact_change_blocked.contract_prepayment_line',
    'A contract pays for this product from its prepayment ({{contracts}}), so it cannot be made cash only or moved into Accessories. Turn off prepayment for it on the contract first.',
  ],
  open_non_cash_order: [
    'ui.products.error.fact_change_blocked.open_non_cash_order',
    'This product is on an open order that is not paid in cash, so it cannot be made cash only or moved into Accessories.',
  ],
  pending_price_change: [
    'ui.products.error.fact_change_blocked.pending_price_change',
    'A scheduled price change holds this product, so it cannot be made cash only or moved into Accessories.',
  ],
  fiscalization_off: [
    'ui.products.error.fact_change_blocked.fiscalization_off',
    'Cash only can be switched off only once fiscalization is on for this product.',
  ],
};

const FACT_CHANGE_BLOCKED = 'PRODUCT_FACT_CHANGE_BLOCKED';

// The codes the Products page explains itself, so api.js does not toast the backend's sentence beside its message.
export const PRODUCT_SAVE_REFUSAL_CODES = [...Object.keys(PRODUCT_SAVE_COPY), FACT_CHANGE_BLOCKED];

// eslint-disable-next-line security/detect-object-injection
const own = (table, key) => (Object.hasOwn(table, key ?? '') ? table[key] : null);

// The page's sentence for a coded product-save refusal, or null when the refusal carries none of these codes.
export const productRefusalText = (t, error) => {
  const code = apiErrorCode(error);
  const details = apiErrorDetails(error);
  const entry = code === FACT_CHANGE_BLOCKED
    ? own(FACT_CHANGE_COPY, details?.reason)
    : own(PRODUCT_SAVE_COPY, code);
  if (!entry) return null;
  if (code === FACT_CHANGE_BLOCKED && Array.isArray(details?.contracts)) {
    const contracts = details.contracts.map((contract) => contract.contract_number).join(', ');
    return t(entry[0], { defaultValue: entry[1], contracts });
  }
  return t(entry[0], entry[1]);
};
