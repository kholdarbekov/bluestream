import { useState } from 'react';
import { Alert, Button, Checkbox, List, Modal, Space, Spin, Typography, message } from 'antd';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import adminService from '../../services/adminService';
import { apiErrorCode, extractApiErrorMessage } from '../../utils/apiError';

/**
 * Refusal code -> [translation key, English fallback]. PUT /admin/corporate/contracts/<id>/addresses answers these in
 * `data.error_code`; the request names them in `handledErrorCodes`, so the window says them inline. The overlap's own
 * message names the other contract, so it is shown as the backend words it when present.
 */
export const ADDRESS_ERROR_COPY = new Map([
  ['CONTRACT_ADDRESS_OVERLAP', ['ui.corporate.addresses.error_overlap', 'Another contract already covers this address for an overlapping period.']],
  ['CONTRACT_ADDRESS_FOREIGN', ['ui.corporate.addresses.error_foreign', 'A contract can only cover its own customer\'s addresses.']],
]);

// Every cached screen a change of the contract's addresses makes wrong.
const INVALIDATED_KEYS = [['corporate-contracts'], ['corporate-contract-detail'], ['corporate-contract-addresses'],
  ['corporate-contracts-unbound']];

const addressLine = (address) => [address.title, address.full_address].filter(Boolean).join(': ');

const RefusalAlert = ({ error }) => {
  const { t } = useTranslation(['navigation', 'common']);
  const code = apiErrorCode(error);
  const known = code ? ADDRESS_ERROR_COPY.get(code) : null;
  const backend = extractApiErrorMessage(error, '');
  const text = code === 'CONTRACT_ADDRESS_OVERLAP' && backend ? backend
    : known ? t(known[0], known[1])
      : backend || t('ui.common.error_occurred', 'An error occurred');
  return <Alert type="error" showIcon style={{ marginBottom: 12 }} message={text} />;
};

const AddressesForm = ({ contractId, data, onClose }) => {
  const { t } = useTranslation(['navigation', 'common']);
  const queryClient = useQueryClient();
  const [checked, setChecked] = useState(() => data.addresses.filter((a) => a.bound).map((a) => a.id));

  const mutation = useMutation({
    mutationFn: (addressIds) => adminService.setCorporateContractAddresses(contractId, addressIds),
    onSuccess: () => {
      message.success(t('ui.corporate.addresses.saved', 'Contract addresses saved'));
      INVALIDATED_KEYS.forEach((queryKey) => queryClient.invalidateQueries({ queryKey }));
      onClose();
    },
  });

  const toggle = (id, on) => setChecked((ids) => (on ? [...ids, id] : ids.filter((x) => x !== id)));
  const offContract = data.bank_transfer_subscriptions_off_contract || [];

  return (
    <div>
      <Typography.Paragraph type="secondary">
        {t('ui.corporate.addresses.hint', 'The contract prices and pays only for deliveries to the addresses ticked here. Orders already placed keep the contract they were placed under.')}
      </Typography.Paragraph>
      {mutation.error ? <RefusalAlert error={mutation.error} /> : null}
      {data.addresses.length === 0 ? (
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message={t('ui.corporate.addresses.none', 'This customer has no saved address yet.')} />
      ) : (
        <List
          size="small"
          bordered
          dataSource={data.addresses}
          renderItem={(address) => (
            <List.Item>
              <Checkbox checked={checked.includes(address.id)} onChange={(e) => toggle(address.id, e.target.checked)}>
                {addressLine(address)}
              </Checkbox>
              {address.open_orders_count > 0 ? (
                <Typography.Text type="secondary">
                  {t('ui.corporate.addresses.open_orders', '{{count}} open orders', { count: address.open_orders_count })}
                </Typography.Text>
              ) : null}
            </List.Item>
          )}
        />
      )}
      {offContract.length > 0 ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginTop: 12 }}
          message={t('ui.corporate.addresses.subscriptions_off_contract', 'Bank Transfer subscriptions at an address the contract does not cover: their next delivery will be skipped')}
          description={(
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {offContract.map((subscription) => (
                <li key={subscription.id}>
                  {t('ui.corporate.addresses.subscription_line', 'Subscription #{{id}}', { id: subscription.id })}
                  {subscription.next_delivery_date ? ` · ${subscription.next_delivery_date}` : ''}
                </li>
              ))}
            </ul>
          )}
        />
      ) : null}
      <div style={{ marginTop: 16, textAlign: 'right' }}>
        <Space>
          <Button onClick={onClose}>{t('ui.common.cancel', 'Cancel')}</Button>
          <Button type="primary" loading={mutation.isPending} onClick={() => mutation.mutate([...checked].sort((a, b) => a - b))}>
            {t('ui.common.save', 'Save')}
          </Button>
        </Space>
      </div>
    </div>
  );
};

const AddressesBody = ({ contractId, onClose }) => {
  const query = useQuery({
    queryKey: ['corporate-contract-addresses', contractId],
    queryFn: () => adminService.getCorporateContractAddresses(contractId),
    staleTime: 0,
    gcTime: 0,
    refetchOnWindowFocus: false,
    retry: false,
  });
  if (!query.isFetchedAfterMount) return <div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>;
  if (query.isError || !query.data?.data) return <RefusalAlert error={query.error} />;
  return <AddressesForm key={query.dataUpdatedAt} contractId={contractId} data={query.data.data} onClose={onClose} />;
};

/**
 * The "choose addresses" window of a contract (spec 2026-12-07 §6): every saved address of its customer, ticked when
 * the contract covers it. The backend decides everything shown; the body re-reads on every open.
 */
const ContractAddressesModal = ({ contractId, open, onClose }) => {
  const { t } = useTranslation(['navigation', 'common']);
  return (
    <Modal title={t('ui.corporate.addresses.title', 'Addresses this contract covers')} open={open}
      onCancel={onClose} footer={null} width={620} destroyOnClose>
      {open && contractId != null ? <AddressesBody contractId={contractId} onClose={onClose} /> : null}
    </Modal>
  );
};

export default ContractAddressesModal;
