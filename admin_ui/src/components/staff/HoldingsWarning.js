import React, { useEffect, useState } from 'react';
import { Alert, Spin } from 'antd';
import { Link } from 'react-router-dom';

import staffService from '../../services/staffService';
import { formatMoneyUZS } from '../../utils/formatMoney';
import { departureLinkText } from './departureLinks';

// The `blocks[]` codes of `StaffHoldings` (business_app/services/staff_departure/holdings.py) and their English, the
// seeded `staff:holding_<code>` byte for byte (tests/unit/test_ui_staff_translations_seed.py).
const BLOCK_TEXT = new Map([
  ['stops_in_progress', 'Stops under way: {{n}}'],
  ['claims_pending', 'Expense claims to decide: {{n}}'],
  ['cash_in_hand', 'Cash not settled: {{amount}}'],
  ['cash_unchecked', 'Cash hand-ins to check: {{n}}'],
  ['bottle_transfer_open', 'Unfinished bottle transfers: {{n}}'],
  ['trip_open', 'Open bottle trips: {{n}}'],
  ['stock_transfer_pending', 'Unfinished van-stock transfers: {{n}}'],
  ['van_stock_held', 'Goods are still on a van they answer for'],
  ['recount_pending', 'Van recounts to do: {{n}}'],
  ['stock_case_open', 'Open stock cases: {{n}}'],
  ['customer_type_linked', 'The account is linked to other customer accounts'],
]);

/** Whether this page has words for the block. */
export const isKnownBlock = ({ code }) => BLOCK_TEXT.has(code);

const blockText = (t, { code, count, amount }) => {
  // The session is still open, but nothing is owed on it: nothing left to hand in, or too much handed in.
  if (code === 'cash_in_hand' && amount === 0) {
    return t('staff:cash_nothing_to_hand_in', 'Cash session still open, nothing left to hand in');
  }
  if (code === 'cash_in_hand' && amount < 0) {
    return t('staff:cash_handed_in_over', 'Handed in {{amount}} more than owed', { amount: formatMoneyUZS(-amount) });
  }
  return t(`staff:holding_${code}`, BLOCK_TEXT.get(code) ?? code, { n: count, amount: formatMoneyUZS(amount) });
};

// A new tab: what the admin has typed here must survive the trip to the other page.
const BlockLink = ({ link, t }) => (
  <>
    {' '}
    <Link to={link.to} target="_blank" rel="noreferrer">{departureLinkText(t, link.labelKey)}</Link>
  </>
);

/**
 * One line per published block, in the backend's order. `linkFor(block)`, when given, is the page that settles the
 * block: `{ to, labelKey }` (departureLinks.js), or null.
 */
export const HoldingsRows = ({ blocks, t, linkFor }) => (
  <ul style={{ margin: 0, paddingInlineStart: 20 }}>
    {blocks.map((block) => {
      const link = linkFor?.(block);
      return (
        <li key={block.code}>
          {blockText(t, block)}
          {link && <BlockLink link={link} t={t} />}
        </li>
      );
    })}
  </ul>
);

/**
 * What the person (`userId` is the users.id, never a profile id) still holds, for a dialog that asks before switching
 * them off (spec 2026-12-16 R3). It only warns. Nothing is drawn when there are no blocks, and it never says that they
 * hold nothing: stops not picked up yet are not blocks. `Modal.confirm` draws it outside the app's providers, so it
 * reads in an effect instead of `useQuery` and takes `t` from the page.
 */
const HoldingsWarning = ({ userId, t }) => {
  const [blocks, setBlocks] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let current = true;
    setBlocks(null);
    setFailed(false);
    const load = async () => {
      try {
        const response = await staffService.getStaffHoldings(userId);
        if (current) setBlocks(response.data.data.blocks);
      } catch {
        if (current) setFailed(true);
      }
    };
    load();
    return () => { current = false; };
  }, [userId]);

  if (failed) {
    return (
      <Alert type="warning" showIcon message={t('staff:holdings_unavailable', 'Could not check what they still hold')} />
    );
  }
  if (blocks === null) return <Spin size="small" />;
  if (blocks.length === 0) return null;
  return (
    <Alert
      type="warning"
      message={t('staff:holdings_title', 'Still in their name')}
      description={<HoldingsRows blocks={blocks} t={t} />}
    />
  );
};

export default HoldingsWarning;
