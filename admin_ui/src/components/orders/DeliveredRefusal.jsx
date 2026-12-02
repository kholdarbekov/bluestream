import React, { useEffect, useState } from 'react';
import { Alert, Button, Popconfirm } from 'antd';
import { useTranslation } from 'react-i18next';

import { vanStockRefusalText } from '../vanStock/refusalText';
import { apiErrorCode, apiErrorDetails } from '../../utils/apiError';
import { DELIVERED_REFUSAL_CODES } from '../../utils/vanStockRefusals';

/**
 * A move to Delivered the van stock refused (spec 2026-11-18 §6.14), for the Orders page's Update Status and the
 * Delivery page's status dialog alike, so the two cannot word or decide it differently.
 *
 * `deliveredRefusalOf(t, error)`: null unless the refusal is one of `DELIVERED_REFUSAL_CODES` (the request named them
 * in `handledErrorCodes`, so this is their one message); else `{text, canOverride}`. The text is
 * `vanStockRefusalText`'s: STOCK_NOT_ON_BOARD its seeded copy for `details.reason` (`van_stock_not_on_board_<reason>`,
 * the `short` one listing `details.lines`), the override's STOCK_OVERRIDE_FORBIDDEN and `self_record` block theirs. `canOverride` is the refusal's own
 * `details.can_override` (`VanStockBooking.override_block`): the page never reads the user's role.
 *
 * `useDeliveredRefusal(status)`: the page's refusal state. `take(error, request)` keeps a Delivered refusal with the
 * request it refused (and says whether it was one); the refusal is dropped whenever the dialog's status field changes,
 * so "Mark delivered anyway" can never re-send a request the admin has moved away from.
 *
 * `<DeliveredRefusal>` shows it, with "Mark delivered anyway" only when `canOverride`, behind a confirmation that says
 * what it books (found units, a case, the office alert); only the confirmation calls `onOverride`, the page's re-send
 * of the same request with `override_missing_units: true`.
 */
export const deliveredRefusalOf = (t, error) => {
  if (!DELIVERED_REFUSAL_CODES.includes(apiErrorCode(error))) return null;
  return { text: vanStockRefusalText(t, error), canOverride: apiErrorDetails(error)?.can_override === true };
};

export const useDeliveredRefusal = (status) => {
  const { t } = useTranslation();
  const [refusal, setRefusal] = useState(null);
  useEffect(() => setRefusal(null), [status]);
  return {
    refusal,
    clear: () => setRefusal(null),
    take: (error, request) => {
      const found = deliveredRefusalOf(t, error);
      if (found) setRefusal({ ...found, request });
      return Boolean(found);
    },
  };
};

const DeliveredRefusal = ({ refusal, overriding = false, onOverride }) => {
  const { t } = useTranslation();
  if (!refusal) return null;
  return (
    <Alert
      type="error"
      showIcon
      style={{ marginBottom: 16 }}
      message={refusal.text}
      action={refusal.canOverride ? (
        <Popconfirm
          title={t(
            'staff:van_stock_mark_delivered_anyway_confirm',
            'Mark this order delivered anyway? The missing units are recorded as found, a case is opened for the delivery without recorded units, and the office is alerted.',
          )}
          okText={t('staff:van_stock_mark_delivered_anyway_ok', 'Yes, mark delivered')}
          cancelText={t('staff:van_stock_vans_cancel', 'Cancel')}
          okButtonProps={{ danger: true }}
          onConfirm={onOverride}
        >
          <Button size="small" danger loading={overriding}>
            {t('staff:van_stock_mark_delivered_anyway', 'Mark delivered anyway')}
          </Button>
        </Popconfirm>
      ) : null}
    />
  );
};

export default DeliveredRefusal;
