// Refusal codes the admin pages word with the backend's own sentence. Here, not in adminService.js: the page tests
// auto-mock that module, and Vitest's automock empties exported arrays (precedent `productRefusals.js`,
// `staffRefusals.js`).
export const USER_TYPE_CONTRACT_CODES = ['USER_TYPE_CONTRACT_CONFLICT'];
// A contract save's refusals the Contracts page shows as the backend words them: its customer and number are locked
// once it exists (O4, O7), and its legal details are checked by `shared/contract_legal.py` (O1a).
export const CONTRACT_UPDATE_ERROR_CODES = ['CONTRACT_CONTACT_LOCKED', 'CONTRACT_NUMBER_LOCKED', 'CONTRACT_LEGAL_INVALID'];
