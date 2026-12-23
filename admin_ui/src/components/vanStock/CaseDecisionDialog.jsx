import React, { useEffect, useState } from 'react';
import {
  Alert, Button, Descriptions, Form, Input, InputNumber, Modal, Radio, Select, Space, Tag, Typography, message,
} from 'antd';
import { useMutation, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService from '../../services/vanStockService';
import { formatDateTime } from '../../utils/dateUtils';
import { formatMoney } from '../../utils/formatMoney';
import {
  caseDrivers, casePlace, caseQuery, deadlineText, publishesDecision,
} from './caseParts';
import { stockReasonText } from './reasonText';
import { vanStockBlockText, vanStockRefusalText } from './refusalText';
import { stockWord } from './stockWords';

const { Text, Paragraph } = Typography;

// What a decision does to the balances, worded from the case row's `decision_effects` (`{warehouse, vans}`, signed;
// `VanStockService.decision_effects`). Null when the row publishes none (Correct to N: its N is still to be typed).
const effectText = (t, effect) => {
  if (!effect) return null;
  const { warehouse, vans } = effect;
  if (vans > 0 && warehouse < 0) {
    return t('staff:van_stock_effect_warehouse_to_van', 'Moves {{n}} from the warehouse to the van. The total stays the same', { n: vans });
  }
  if (vans > 0) {
    return t('staff:van_stock_effect_van_added', 'Adds {{n}} to the van and to the total. Nothing is taken from the warehouse', { n: vans });
  }
  if (warehouse > 0) {
    return t('staff:van_stock_effect_warehouse_added', 'Adds {{n}} to the warehouse and to the total', { n: warehouse });
  }
  if (warehouse < 0) {
    return t('staff:van_stock_effect_warehouse_taken', 'Takes {{n}} off the warehouse and the total', { n: -warehouse });
  }
  return t('staff:van_stock_effect_none', 'The stock on record does not change');
};

const Explanation = ({ name, text, at }) => {
  const { t } = useTranslation();
  return (
    <div>
      {name && <Text type="secondary">{name}: </Text>}
      {text
        ? <><Text>{text}</Text> <Text type="secondary">({formatDateTime(at)})</Text></>
        : <Text type="secondary">{t('staff:van_stock_decide_no_explanation', 'No written explanation yet')}</Text>}
    </div>
  );
};

// What a decided (or superseded) case records: the decision, its reason, any charge, who decided and when, the note.
const Decided = ({ row }) => {
  const { t } = useTranslation();
  return (
    <div data-testid="van-stock-case-decided" style={{ marginTop: 12 }}>
      {row.status === 'superseded' && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message={t('staff:van_stock_cases_superseded_text', 'Closed by itself: the driver disagreed with the count, so its units went back on the van and the recount decides')} />
      )}
      <Descriptions size="small" column={1} bordered>
        <Descriptions.Item label={t('staff:van_stock_decide_decision', 'Decision')}>
          <Space size={4} wrap>
            <Text>{stockWord(t, 'decision', row.decision)}</Text>
            {row.flagged_self && <Tag color="orange">{t('staff:van_stock_cases_flagged_self', 'Decided by someone the case names: flagged')}</Tag>}
          </Space>
        </Descriptions.Item>
        {row.decision_reason && (
          <Descriptions.Item label={t('staff:van_stock_col_reason', 'Reason')}>{stockReasonText(t, row.decision_reason)}</Descriptions.Item>
        )}
        {row.charge_amount != null && (
          <Descriptions.Item label={t('staff:van_stock_decide_charge_amount', 'Charged')}>{formatMoney(row.charge_amount)}</Descriptions.Item>
        )}
        {row.witness_note && (
          <Descriptions.Item label={t('staff:van_stock_decide_witness', 'Witness of the refusal')}>{row.witness_note}</Descriptions.Item>
        )}
        {row.decided_at && (
          <Descriptions.Item label={t('staff:van_stock_decide_decided_by', 'Decided by')}>
            {`${row.decided_by_name ?? '—'} · ${formatDateTime(row.decided_at)}`}
          </Descriptions.Item>
        )}
        {row.notes && <Descriptions.Item label={t('staff:van_stock_col_note', 'Note')}>{row.notes}</Descriptions.Item>}
      </Descriptions>
    </div>
  );
};

/**
 * A stock case and its decision (spec 2026-11-18 §6.16). Everything is the case row's (`VanStockService.case_rows`):
 * the facts a decision rests on (the driver's explanation, the day's unit price and the value, when it was found, the
 * charge deadline and the lawyer line, `lawyer_note`) and the decisions this admin may take (`case_rules`: the allowed
 * ones, and each blocked one drawn disabled with its `block_code`'s copy), each with what it does to the warehouse, the
 * van and the total (`decision_effects`). The dialog decides nothing: it sends
 * `StockCaseDecide`'s body (a note always; a write-off's reason from the overview's `write_off_reasons`; Correct to N's
 * N; a charge's witness when one is typed: whether a charge has its evidence is the backend's
 * `STOCK_CHARGE_EVIDENCE_REQUIRED`), and the backend's refusal is worded by `vanStockRefusalText`. After a refusal the
 * case is read again, so the decisions drawn are its rules now.
 */
const CaseDecisionDialog = ({ caseRow, writeOffReasons = [], noteMaxLength, onClose, onDone }) => {
  const { t } = useTranslation();
  const [form] = Form.useForm();
  const [refusal, setRefusal] = useState(null);
  const decision = Form.useWatch('decision', form);
  const fresh = useQuery({ ...caseQuery(caseRow.id), enabled: false });
  const row = fresh.data?.items?.[0] ?? caseRow;
  const allowed = row.case_rules?.allowed_decisions;

  // A decision the fresh rules no longer allow is unpicked: its radio is now drawn disabled with its reason.
  useEffect(() => {
    if (decision && allowed && !allowed.includes(decision)) form.setFieldValue('decision', undefined);
  }, [allowed, decision, form]);
  const rules = row.case_rules || { can_decide: false, allowed_decisions: [], blocked_decisions: [] };
  const open = row.decision == null;
  const offersCharge = publishesDecision(row, 'charge');

  const save = useMutation({
    mutationFn: (body) => vanStockService.cases.decide(row.id, body),
    onSuccess: () => {
      message.success(t('staff:van_stock_decided', 'Decision saved'));
      onDone?.();
      onClose();
    },
    onError: (error) => {
      setRefusal(vanStockRefusalText(t, error));
      fresh.refetch();
    },
  });

  const finish = (values) => {
    setRefusal(null);
    const body = { decision: values.decision, note: values.note };
    if (values.decision === 'write_off') body.reason = values.reason;
    if (values.decision === 'corrected') body.quantity = values.quantity;
    if (values.decision === 'charge' && values.witness_note?.trim()) body.witness_note = values.witness_note;
    save.mutate(body);
  };

  const effects = new Map(Object.entries(row.decision_effects || {}));
  const choices = [
    ...rules.allowed_decisions.map((value) => ({ value, block: null })),
    ...rules.blocked_decisions.map((blocked) => ({ value: blocked.decision, block: blocked.block_code })),
  ];
  const footer = open
    ? [
      <Button key="cancel" onClick={onClose}>{t('staff:van_stock_vans_cancel', 'Cancel')}</Button>,
      <Button key="save" type="primary" loading={save.isPending} disabled={!rules.can_decide} onClick={() => form.submit()}>
        {t('staff:van_stock_decide_save', 'Save decision')}
      </Button>,
    ]
    : [<Button key="close" type="primary" onClick={onClose}>{t('staff:van_stock_close', 'Close')}</Button>];

  return (
    <Modal
      open
      width={640}
      title={t('staff:van_stock_decide_title', 'Case #{{id}} · {{kind}}', { id: row.id, kind: stockWord(t, 'caseKind', row.kind) })}
      onCancel={onClose}
      footer={footer}
    >
      <Descriptions data-testid="van-stock-case-facts" size="small" column={1} bordered>
        <Descriptions.Item label={t('staff:van_stock_col_product', 'Product')}>
          {`${row.product_name ?? `#${row.product_id}`} × ${row.quantity}`}
        </Descriptions.Item>
        <Descriptions.Item label={t('staff:van_stock_col_van', 'Van')}>{casePlace(t, row)}</Descriptions.Item>
        <Descriptions.Item label={t('staff:van_stock_cases_col_driver', 'Driver')}>{caseDrivers(row)}</Descriptions.Item>
        <Descriptions.Item label={t('staff:van_stock_cases_col_discovered', 'Discovered')}>{formatDateTime(row.discovered_at)}</Descriptions.Item>
        <Descriptions.Item label={t('staff:van_stock_decide_opened_by', 'Opened by')}>{row.opened_by_name ?? '—'}</Descriptions.Item>
        {row.driver_id != null && (
          <Descriptions.Item label={t('staff:van_stock_decide_explanation', 'Explanation')}>
            <Explanation name={row.second_driver_id != null ? row.driver_name : null} text={row.explanation} at={row.explained_at} />
            {row.second_driver_id != null && (
              <Explanation name={row.second_driver_name} text={row.second_explanation} at={row.second_explained_at} />
            )}
          </Descriptions.Item>
        )}
        <Descriptions.Item label={t('staff:van_stock_decide_unit_price', 'Unit price on the day found')}>{formatMoney(row.unit_price)}</Descriptions.Item>
        <Descriptions.Item label={t('staff:van_stock_cases_col_value', 'Value')}>{formatMoney(row.value)}</Descriptions.Item>
        {row.charge_deadline && (
          <Descriptions.Item label={t('staff:van_stock_cases_col_deadline', 'Charge deadline')}>{deadlineText(t, row)}</Descriptions.Item>
        )}
      </Descriptions>
      {offersCharge && (
        <div style={{ marginTop: 12 }}>
          <Paragraph type="secondary" style={{ marginBottom: 4 }}>
            {t('staff:van_stock_decide_salary_cap', 'The accountant applies the one-month-salary limit when taking this from pay.')}
          </Paragraph>
          {row.lawyer_note && (
            <Alert type="warning" showIcon message={t('staff:van_stock_decide_lawyer', 'Over one month since discovery: check with the lawyer before recovering by order.')} />
          )}
        </div>
      )}
      {!open && <Decided row={row} />}
      {open && (
        <Form form={form} layout="vertical" onFinish={finish} style={{ marginTop: 16 }}>
          {refusal && <Alert type="error" showIcon message={refusal} style={{ marginBottom: 12 }} />}
          <Form.Item
            name="decision"
            label={t('staff:van_stock_decide_decision', 'Decision')}
            rules={[{ required: true, message: t('staff:van_stock_decide_pick', 'Choose the decision') }]}
          >
            <Radio.Group>
              <Space direction="vertical">
                {choices.map(({ value, block }) => (
                  <Radio key={value} value={value} disabled={Boolean(block)}>
                    {stockWord(t, 'decision', value)}
                    {effects.has(value) && (
                      <div><Text type="secondary">{effectText(t, effects.get(value))}</Text></div>
                    )}
                    {block && (
                      <div>
                        <Text type="secondary">
                          {vanStockBlockText(t, 'STOCK_CASE_DECISION_BLOCKED', block, t('staff:van_stock_decide_blocked', 'Not possible now'))}
                        </Text>
                      </div>
                    )}
                  </Radio>
                ))}
              </Space>
            </Radio.Group>
          </Form.Item>
          {decision === 'write_off' && (
            <Form.Item
              name="reason"
              label={t('staff:van_stock_col_reason', 'Reason')}
              rules={[{ required: true, message: t('staff:van_stock_pick_reason', 'Choose the reason') }]}
            >
              <Select options={writeOffReasons.map((value) => ({ value, label: stockReasonText(t, value) }))} />
            </Form.Item>
          )}
          {decision === 'corrected' && (
            <Form.Item
              name="quantity"
              label={t('staff:van_stock_decide_quantity', 'The right number')}
              rules={[{ required: true, message: t('staff:van_stock_decide_quantity_required', 'Type the right number') }]}
            >
              <InputNumber min={0} precision={0} style={{ width: 160 }} />
            </Form.Item>
          )}
          {decision === 'charge' && (
            <Form.Item
              name="witness_note"
              label={t('staff:van_stock_decide_witness', 'Witness of the refusal')}
              extra={t('staff:van_stock_decide_witness_hint', 'Only when the driver gave no written explanation: name who witnessed that he refused to give one.')}
            >
              <Input.TextArea rows={2} maxLength={noteMaxLength} />
            </Form.Item>
          )}
          <Form.Item
            name="note"
            label={t('staff:van_stock_col_note', 'Note')}
            rules={[{ required: true, whitespace: true, message: t('staff:van_stock_decide_note_required', 'Write a note: every decision needs one') }]}
          >
            <Input.TextArea rows={2} maxLength={noteMaxLength} />
          </Form.Item>
        </Form>
      )}
    </Modal>
  );
};

export default CaseDecisionDialog;
