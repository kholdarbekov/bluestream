// Where the office settles each `blocks[]` code of `StaffHoldings` (business_app/services/staff_departure/holdings.py).
// `id` is the first of the block's ids: once that one is settled, the next read moves the link to the next. The ids of
// `van_stock_held` are vans, which the page has no link for.
const LINKS = new Map([
  ['stops_in_progress', { labelKey: 'link_dispatch', to: () => '/delivery/dispatch' }],
  ['claims_pending', { labelKey: 'link_expenses', to: ({ id }) => `/delivery/expenses?id=${id}` }],
  ['cash_in_hand', { labelKey: 'link_cash', to: ({ id }) => `/delivery/reports?session=${id}` }],
  ['cash_unchecked', { labelKey: 'link_cash', to: ({ id }) => `/delivery/reports?session=${id}` }],
  ['bottle_transfer_open', { labelKey: 'link_bottles', to: ({ userId }) => `/delivery/bottles?tab=transfers&driver=${userId}` }],
  ['trip_open', { labelKey: 'link_bottles', to: ({ userId }) => `/delivery/bottles?tab=sessions&driver=${userId}` }],
  ['stock_transfer_pending', { labelKey: 'link_van_stock', to: ({ id }) => `/delivery/van-stock?transfer=${id}` }],
  ['van_stock_held', { labelKey: 'link_van_stock', to: () => '/delivery/van-stock' }],
  ['recount_pending', { labelKey: 'link_van_stock', to: ({ id }) => `/delivery/van-stock?count=${id}` }],
  ['stock_case_open', { labelKey: 'link_van_stock', to: ({ id }) => `/delivery/van-stock?case=${id}` }],
  ['customer_type_linked', { labelKey: 'link_account', to: ({ id }) => `/users?user_id=${id}` }],
]);

const LINK_TEXT = new Map([
  ['link_dispatch', 'Open dispatch'],
  ['link_expenses', 'Open expenses'],
  ['link_cash', 'Open cash'],
  ['link_bottles', 'Open bottles'],
  ['link_van_stock', 'Open van stock'],
  ['link_account', 'Open the account'],
]);

/** `{ to, labelKey }` of the page that settles `block` for the person (`userId` is the users.id), or null. */
export const departureLink = (block, userId) => {
  const link = LINKS.get(block.code);
  return link ? { to: link.to({ id: block.ids[0], userId }), labelKey: link.labelKey } : null;
};

export const departureLinkText = (t, labelKey) => t(`staff:${labelKey}`, LINK_TEXT.get(labelKey));
