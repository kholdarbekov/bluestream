import React, { useRef, useState } from 'react';
import { Alert, Button, Descriptions, Form, Input, Modal, Radio, message } from 'antd';
import { useTranslation } from 'react-i18next';
import staffService from '../../services/staffService';
import CustomerSearchSelect from '../common/CustomerSearchSelect';
import MoneyInput from '../common/MoneyInput';
import { formatMoneyUZS } from '../../utils/formatMoney';

const SOURCE_OFFICE_CASH = 'standalone_meeting';
const SOURCE_CARD_TRANSFER = 'personal_card_transfer';

/**
 * Record money a customer pays ahead: step 1 the form, step 2 the backend's split. Delivered debts are paid first and
 * only the rest becomes prepayment (owner rule 2026-12-24), so the admin confirms the split, not just the amount.
 *
 * Mount it only while open: the idempotency key is made once per mount, so a double click or a retry replays.
 * A refusal is toasted by api.js; nothing is toasted here a second time.
 *
 * @param {{onClose: () => void, onDone: () => void}} props
 */
const NewPrepaymentModal = ({ onClose, onDone }) => {
  const { t } = useTranslation('common');
  const [form] = Form.useForm();
  const idempotencyKey = useRef(crypto.randomUUID());
  const [pending, setPending] = useState(null); // validated values, kept while step 1 is hidden
  const [plan, setPlan] = useState(null);
  const [busy, setBusy] = useState(false);

  const handlePreview = async (values) => {
    setBusy(true);
    try {
      const resp = await staffService.previewCashCollection({
        customer_id: values.customer_id,
        amount: values.amount,
      });
      setPending(values);
      setPlan(resp.data.data);
    } catch (_err) {
      // api.js named the refusal; the form stays as typed.
    } finally {
      setBusy(false);
    }
  };

  const handleRecord = async () => {
    setBusy(true);
    try {
      await staffService.recordCashCollection({
        ...pending,
        notes: pending.notes.trim(),
        proof_data: { channel: 'admin_ui_prepayments' },
        idempotency_key: idempotencyKey.current,
      });
      message.success(t('ui.prepayments.new_success', 'Payment recorded'));
      onDone();
      onClose();
    } catch (_err) {
      // api.js named the refusal; the admin can go back or try again with the same key.
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      title={t('ui.prepayments.new_button', 'New prepayment')}
      onCancel={onClose}
      footer={null}
      maskClosable={false}
    >
      {/* Hidden, not unmounted, in step 2: Back returns to the form as it was typed. */}
      <Form
        form={form}
        layout="vertical"
        initialValues={{ source: SOURCE_OFFICE_CASH }}
        onFinish={handlePreview}
        style={plan ? { display: 'none' } : undefined}
      >
        <Form.Item
          name="customer_id"
          label={t('ui.prepayments.customer', 'Customer')}
          rules={[{ required: true, message: t('ui.prepayments.new_customer_required', 'Pick the customer') }]}
        >
          <CustomerSearchSelect />
        </Form.Item>
        <Form.Item
          name="amount"
          label={t('ui.prepayments.new_amount', 'Amount received')}
          rules={[{
            validator: (_rule, value) => (Number(value) > 0
              ? Promise.resolve()
              : Promise.reject(new Error(t('ui.prepayments.return_amount_required', 'Enter an amount above 0')))),
          }]}
        >
          <MoneyInput addonAfter="UZS" />
        </Form.Item>
        <Form.Item name="source" label={t('ui.prepayments.new_source', 'How it was received')}>
          <Radio.Group>
            <Radio value={SOURCE_OFFICE_CASH}>{t('ui.prepayments.new_source_cash', 'Cash at the office')}</Radio>
            <Radio value={SOURCE_CARD_TRANSFER}>
              {t('ui.prepayments.new_source_card', 'Personal card transfer')}
            </Radio>
          </Radio.Group>
        </Form.Item>
        <Form.Item
          name="notes"
          label={t('ui.prepayments.new_notes', 'Note')}
          rules={[{
            required: true, whitespace: true, message: t('ui.prepayments.new_notes_required', 'Add a note'),
          }]}
        >
          <Input.TextArea rows={2} />
        </Form.Item>
        <div style={{ textAlign: 'right' }}>
          <Button onClick={onClose} style={{ marginRight: 8 }}>{t('ui.common.cancel', 'Cancel')}</Button>
          <Button type="primary" htmlType="submit" loading={busy}>
            {t('ui.prepayments.return_preview', 'Preview')}
          </Button>
        </div>
      </Form>

      {plan && (
        <div>
          <Descriptions column={1} size="small" bordered style={{ marginBottom: 12 }}>
            <Descriptions.Item label={t('ui.prepayments.new_amount', 'Amount received')}>
              {formatMoneyUZS(plan.amount)}
            </Descriptions.Item>
            {plan.debt_allocations.map((debt) => (
              <Descriptions.Item
                key={debt.order_id}
                label={t('ui.prepayments.new_pays_debt', 'Pays the debt on {{order_number}}', {
                  order_number: debt.order_number,
                })}
              >
                {formatMoneyUZS(debt.amount)}
              </Descriptions.Item>
            ))}
            <Descriptions.Item label={t('ui.prepayments.new_becomes_prepayment', 'Becomes prepayment')}>
              <strong>{formatMoneyUZS(plan.becomes_prepayment)}</strong>
            </Descriptions.Item>
            {plan.held_for_upcoming_orders > 0 && (
              <Descriptions.Item label={t('ui.prepayments.new_held', 'Of this, held for upcoming orders')}>
                {formatMoneyUZS(plan.held_for_upcoming_orders)}
              </Descriptions.Item>
            )}
          </Descriptions>
          {plan.becomes_prepayment === 0 && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={t(
                'ui.prepayments.new_all_to_debts',
                'All of this money goes to unpaid delivered orders. No prepayment will be left.',
              )}
            />
          )}
          <div style={{ textAlign: 'right' }}>
            <Button onClick={() => setPlan(null)} disabled={busy} style={{ marginRight: 8 }}>
              {t('ui.common.back', 'Back')}
            </Button>
            <Button type="primary" loading={busy} onClick={handleRecord}>
              {t('ui.prepayments.new_record', 'Record payment')}
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
};

export default NewPrepaymentModal;
