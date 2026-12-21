import { Modal, Typography } from 'antd';
import { useTranslation } from 'react-i18next';

const sum = (rows, read) => rows.reduce((total, row) => total + Number(read(row) || 0), 0);

/**
 * What is still open on a contract the save would end (plan 2026-12-21 Phase 3, O1c). The backend's end preview
 * decides whether the save ends it and lists what is open; this only words the lists. The save waits for Confirm.
 */
const ContractEndPreview = ({ preview, open, confirmLoading, onCancel, onConfirm }) => {
  const { t } = useTranslation(['navigation', 'common']);
  if (!preview) {
    return null;
  }

  const openOrders = preview.open_orders || [];
  const openReserves = preview.open_reserves || [];
  const boundAddressIds = preview.bound_address_ids || [];
  const subscriptions = preview.bank_transfer_subscriptions || [];
  // The backend publishes what each figure means (prepaid or taken on debt, owed or credit); this only words them.
  const prepaidUnits = preview.prepaid_units || [];
  const debtUnits = preview.debt_units || [];
  const shown = (amount) => amount !== null && amount !== undefined && Number(amount) > 0;

  const lines = [
    openOrders.length > 0 && t('ui.corporate.ending.open_orders', 'Open orders: {{count}} ({{ids}})', {
      count: openOrders.length, ids: openOrders.map((order) => order.id).join(', '),
    }),
    openReserves.length > 0 && t('ui.corporate.ending.open_reserves', 'Units reserved for open orders: {{units}}', {
      units: sum(openReserves, (reserve) => reserve.units),
    }),
    boundAddressIds.length > 0 && t(
      'ui.corporate.ending.bound_addresses',
      "Addresses it covers: {{count}}. They stay on it; unbind them in Choose addresses when the place is no longer the company's.",
      { count: boundAddressIds.length },
    ),
    subscriptions.length > 0 && t(
      'ui.corporate.ending.bt_subscriptions',
      'Bank Transfer subscriptions at its addresses: {{count}}. Their next delivery will be skipped: move them to cash first.',
      { count: subscriptions.length },
    ),
    prepaidUnits.length > 0 && t('ui.corporate.ending.prepaid_units', 'Prepaid units left: {{units}}', {
      units: sum(prepaidUnits, (balance) => balance.units),
    }),
    debtUnits.length > 0 && t('ui.corporate.ending.debt_units', 'Units taken on debt: {{units}}', {
      units: sum(debtUnits, (balance) => balance.units),
    }),
    shown(preview.amount_owed) && t('ui.corporate.ending.amount_owed', 'Money owed on the contract: {{amount}}', {
      amount: Number(preview.amount_owed).toLocaleString(),
    }),
    shown(preview.amount_credit) && t(
      'ui.corporate.ending.amount_credit',
      'Customer credit on the contract: {{amount}}',
      { amount: Number(preview.amount_credit).toLocaleString() },
    ),
  ].filter(Boolean);

  return (
    <Modal
      title={t('ui.corporate.ending.title', 'End this contract?')}
      open={open}
      okText={t('ui.corporate.ending.confirm', 'End contract')}
      okButtonProps={{ danger: true }}
      confirmLoading={confirmLoading}
      onCancel={onCancel}
      onOk={onConfirm}
      destroyOnHidden
    >
      <Typography.Paragraph>
        {t('ui.corporate.ending.intro', 'After saving, this contract applies to no new order. Check what is still open:')}
      </Typography.Paragraph>
      {lines.length > 0 ? (
        <ul>
          {lines.map((line) => <li key={line}>{line}</li>)}
        </ul>
      ) : (
        <Typography.Paragraph>{t('ui.corporate.ending.nothing_open', 'Nothing is open on this contract.')}</Typography.Paragraph>
      )}
    </Modal>
  );
};

export default ContractEndPreview;
