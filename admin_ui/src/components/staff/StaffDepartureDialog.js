import React, { useId, useState } from 'react';
import {
  Alert, Button, Checkbox, DatePicker, Form, Input, Modal, Select, Space, Spin, Typography, message,
} from 'antd';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import dayjs from 'dayjs';

import staffService from '../../services/staffService';
import { apiErrorCode, apiErrorDetails } from '../../utils/apiError';
import { formatMoneyUZS } from '../../utils/formatMoney';
import { invalidateStaffQueries } from '../../utils/staffQueries';
import { departureRefusalText, removalRefusalText } from '../../utils/staffRefusals';
import { roleNames } from '../../utils/staffRoles';
import { dateLabel } from '../sales/pay/payFormat';
import { HoldingsRows, isKnownBlock } from './HoldingsWarning';
import { departureLink } from './departureLinks';

const { Text } = Typography;

// `StaffDepartureCreate` (business_app/serializers/staff_departure_serializers.py): the trimmed reason, 3 to 500
// characters.
const REASON_MIN = 3;
const REASON_MAX = 500;
// The Select's value for "No agent": an option cannot hold null.
const NO_AGENT = 'no_agent';

// The `settles[]` and `notes[]` codes of `StaffHoldings` and their English, the seeded `staff:settle_<code>` and
// `staff:note_<code>` byte for byte (tests/unit/test_ui_staff_translations_seed.py).
const SETTLE_TEXT = new Map([
  ['stops_assigned', 'Stops not picked up, back to the pool: {{n}}'],
  ['tryout_tasks', 'Try-out tasks, opened to all drivers: {{n}}'],
  ['co_trip', 'They leave a colleague\'s trip'],
  ['cash_session_empty', 'The empty cash session is closed'],
  ['open_visit', 'The open shop visit is ended'],
  ['outlets', 'Shops to hand over: {{n}}'],
  ['employment', 'Sales pay ends on the last working day'],
  ['profiles', 'Work profiles are switched off and kept'],
]);
const NOTE_TEXT = new Map([
  ['pay_owed_to_them', 'Pay we owe them: {{amount}}'],
  ['pay_owed_by_them', 'They owe us: {{amount}}'],
  ['penalties_undecided', 'Penalties to decide: {{n}}'],
  ['agent_orders_waiting', 'Orders waiting for approval: {{n}}'],
  ['stock_answers_waiting', 'Van counts and loads waiting for their answer: {{n}}'],
]);

// A code this page has no words for is not shown.
const settleText = (t, { code, count }) => (
  SETTLE_TEXT.has(code) ? t(`staff:settle_${code}`, SETTLE_TEXT.get(code), { n: count }) : null
);
// Pay that is owed is one code, and the sign says by whom.
const noteCode = ({ code, amount }) => {
  if (code !== 'pay_owed') return code;
  if (amount > 0) return 'pay_owed_to_them';
  return amount < 0 ? 'pay_owed_by_them' : null;
};
const noteText = (t, note) => {
  const code = noteCode(note);
  return NOTE_TEXT.has(code)
    ? t(`staff:note_${code}`, NOTE_TEXT.get(code), { n: note.count, amount: formatMoneyUZS(Math.abs(note.amount)) })
    : null;
};

const Section = ({ title, children }) => (
  <div>
    <Text strong>{title}</Text>
    {children}
  </div>
);

const TextList = ({ title, lines }) => {
  const known = lines.filter(Boolean);
  if (known.length === 0) return null;
  return (
    <Section title={title}>
      <ul style={{ margin: 0, paddingInlineStart: 20 }}>
        {known.map((line) => <li key={line}>{line}</li>)}
      </ul>
    </Section>
  );
};

/** What the account is once the person is no longer staff. */
const Afterwards = ({ preview, t }) => {
  const { user, customer_type_after: after, status_after: statusAfter } = preview;
  const details = [after.company_name, after.tax_id].filter(Boolean).join(', ');
  return (
    <div>
      <div>
        {after.user_type === 'entity'
          ? t('staff:after_entity', 'Afterwards: an ordinary customer (company).')
          : t('staff:after_individual', 'Afterwards: an ordinary customer (individual).')}
      </div>
      <div>{t('staff:after_keeps', 'Their logins end now. Orders, AquaCoins and history stay.')}</div>
      {details && (
        <div>
          {t('staff:after_legal_data', 'This account has company details ({{details}}). The next edit of an individual customer clears them. A copy stays in the removal record.', { details })}
        </div>
      )}
      {statusAfter === 'active' && user.status !== 'active' && (
        <div>{t('staff:after_reactivated', 'The account is inactive now and becomes active, so they can order.')}</div>
      )}
      {statusAfter === 'banned' && (
        <div>{t('staff:after_banned', 'The account is banned and stays banned.')}</div>
      )}
    </div>
  );
};

/**
 * Removing a person from staff (spec 2026-12-16 §6.7). `userId` is the users.id, never a profile id. Everything shown
 * is published by GET /admin/staff/users/<id>/departure: the codes, the numbers, who may do it and which days can be
 * chosen. Mount it only while it is open: each opening reads the preview again and starts with an empty form.
 *
 * `onRemoved` runs after the person is removed and the staff lists are told to read again, which can take away the row
 * this dialog was opened from. So when shops were left without an agent, both wait until the admin closes the answer.
 */
const StaffDepartureDialog = ({
  userId, open, onClose, onRemoved,
}) => {
  const { t } = useTranslation(['staff', 'common']);
  const queryClient = useQueryClient();
  const id = useId().replace(/:/g, '');
  const [reason, setReason] = useState('');
  const [stopReminders, setStopReminders] = useState(true);
  const [outletsTo, setOutletsTo] = useState();
  const [pickedDay, setPickedDay] = useState();
  const [refusal, setRefusal] = useState(null);
  const [sending, setSending] = useState(false);
  const [shopsLeft, setShopsLeft] = useState(0);

  const queryKey = ['staffDeparture', userId];
  const {
    data: preview, isPending, isFetching, isError, refetch,
  } = useQuery({
    queryKey,
    queryFn: async () => (await staffService.getStaffDeparture(userId)).data.data,
    enabled: open,
  });

  const name = preview?.user.name;
  const refused = Boolean(preview?.refusal);
  const showsForm = Boolean(preview) && !refused;
  const trimmed = reason.trim();
  const tooShort = trimmed.length < REASON_MIN;

  const lastDay = preview?.last_working_day;
  const day = pickedDay === undefined && lastDay?.default ? dayjs(lastDay.default) : pickedDay;
  const isOutside = (value) => (
    value.isBefore(dayjs(lastDay.earliest), 'day') || value.isAfter(dayjs(lastDay.default), 'day')
  );
  const dayMissing = Boolean(lastDay?.needed) && (!day || isOutside(day));

  const hasShops = preview?.outlets.count > 0;
  const shopOptions = [
    ...(preview?.outlets.agents ?? []).map((agent) => ({ value: agent.user_id, label: agent.name })),
    { value: NO_AGENT, label: t('staff:outlets_to_nobody', 'No agent') },
  ];
  // An agent who is no longer offered after a new read has to be chosen again.
  const shopsChoice = shopOptions.some(({ value }) => value === outletsTo) ? outletsTo : undefined;

  const canSend = showsForm && preview.can_remove && !isFetching && !isError
    && !tooShort && !dayMissing && !(hasShops && shopsChoice === undefined);

  const finish = () => {
    invalidateStaffQueries(queryClient);
    onRemoved();
  };

  const refresh = () => {
    setRefusal(null);
    refetch();
  };

  const submit = async () => {
    // Plain state, not a mutation: the click itself draws it, so the second click of a double click finds it set.
    if (sending) return;
    setSending(true);
    setRefusal(null);
    let released;
    try {
      const response = await staffService.removeFromStaff(userId, {
        reason: trimmed,
        stop_reminders: stopReminders,
        ...(lastDay.needed ? { last_working_day: day.format('YYYY-MM-DD') } : {}),
        ...(hasShops ? { outlets_to: shopsChoice === NO_AGENT ? null : shopsChoice } : {}),
      });
      released = response.data.data.departure.settled.released_outlet_ids.length;
    } catch (error) {
      setSending(false);
      setRefusal(departureRefusalText(t, error));
      const code = apiErrorCode(error);
      if (code === 'STAFF_DEPARTURE_BLOCKED') {
        queryClient.setQueryData(queryKey, apiErrorDetails(error).departure);
      } else if (code !== 'STAFF_DEPARTURE_BUSY') {
        refetch();
      }
      return;
    }
    setSending(false);
    if (released > 0) {
      setShopsLeft(released);
      return;
    }
    message.success(t('staff:removed', '{{name}} is no longer staff', { name }));
    finish();
  };

  const close = () => {
    // Not while the request runs: its answer must land in the box it was sent from.
    if (sending) return;
    if (shopsLeft > 0) finish();
    else onClose();
  };

  const title = name
    ? t('staff:remove_title', 'Remove {{name}} from staff', { name })
    : t('staff:remove_from_staff', 'Remove from staff');

  if (shopsLeft > 0) {
    return (
      <Modal
        open={open}
        title={title}
        onCancel={close}
        footer={<Button onClick={close}>{t('ui.common.close', 'Close')}</Button>}
      >
        <Alert
          type="success"
          showIcon
          message={t('staff:removed', '{{name}} is no longer staff', { name })}
          description={(
            <>
              <div>{t('staff:removed_shops_left', 'Shops left without an agent: {{n}}', { n: shopsLeft })}</div>
              <Link to="/sales/outlets?no_agent=true" target="_blank" rel="noreferrer">
                {t('staff:removed_shops_link', 'Show these shops')}
              </Link>
            </>
          )}
        />
      </Modal>
    );
  }

  // What the account is refused for now stands in for the refusal of the request that has just met it.
  const alertText = refused ? removalRefusalText(t, preview.refusal) : refusal;
  const blocks = preview?.blocks.filter(isKnownBlock) ?? [];
  return (
    <Modal
      open={open}
      title={title}
      onCancel={close}
      footer={(
        <>
          <Button onClick={close} disabled={sending}>{t('ui.common.cancel', 'Cancel')}</Button>
          {!refused && (
            <Button type="primary" danger disabled={!canSend} loading={sending} onClick={submit}>
              {t('staff:remove_from_staff', 'Remove from staff')}
            </Button>
          )}
        </>
      )}
    >
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <Text type="secondary">{roleNames(t, preview?.user.roles ?? [])}</Text>
          <Button type="link" size="small" disabled={isFetching || sending} onClick={refresh}>
            {t('staff:remove_refresh', 'Refresh')}
          </Button>
        </div>
        {isError && !isFetching && (
          <Alert type="error" showIcon message={t('staff:remove_load_failed', 'Could not load what they hold')} />
        )}
        {alertText && <Alert type="error" showIcon message={alertText} />}
        {isPending && isFetching && <Spin />}
        {showsForm && (
          <>
            {blocks.length > 0 && (
              <Section title={t('staff:remove_blocks_title', 'Settle these first')}>
                <HoldingsRows blocks={blocks} t={t} linkFor={(block) => departureLink(block, userId)} />
              </Section>
            )}
            <TextList
              title={t('staff:remove_settles_title', 'Happens automatically')}
              lines={preview.settles.map((settle) => settleText(t, settle))}
            />
            <TextList
              title={t('staff:remove_notes_title', 'Also open, does not block')}
              lines={preview.notes.map((note) => noteText(t, note))}
            />
            <Afterwards preview={preview} t={t} />
            <Form layout="vertical" component="div">
              {lastDay.needed && (
                <Form.Item label={t('staff:last_working_day', 'Last working day')} htmlFor={`last-day-${id}`} required>
                  <DatePicker
                    id={`last-day-${id}`}
                    format="DD.MM.YYYY"
                    allowClear={false}
                    style={{ width: '100%' }}
                    value={day}
                    onChange={setPickedDay}
                    disabledDate={isOutside}
                  />
                </Form.Item>
              )}
              {lastDay.kept && (
                <p>{t('staff:last_working_day_kept', 'Their employment already ended on {{date}}.', { date: dateLabel(lastDay.kept) })}</p>
              )}
              {lastDay.clears_start && (
                <p>{t('staff:last_working_day_future', 'Their start date ({{date}}) is cleared, so no day is paid.', { date: dateLabel(lastDay.clears_start) })}</p>
              )}
              {hasShops && (
                <Form.Item label={t('staff:outlets_to', 'Give their shops to')} htmlFor={`shops-${id}`} required>
                  <Select
                    id={`shops-${id}`}
                    placeholder={t('staff:outlets_to_required', 'Choose an agent, or No agent')}
                    value={shopsChoice}
                    onChange={setOutletsTo}
                    options={shopOptions}
                  />
                </Form.Item>
              )}
              <Form.Item>
                <Checkbox checked={stopReminders} onChange={(event) => setStopReminders(event.target.checked)}>
                  {t('staff:stop_reminders', 'Don\'t send customer reminders')}
                </Checkbox>
              </Form.Item>
              <Form.Item
                label={t('staff:reason', 'Reason')}
                htmlFor={`reason-${id}`}
                extra={tooShort ? t('staff:office_reason_short', 'Write at least 3 characters') : null}
              >
                <Input.TextArea
                  id={`reason-${id}`}
                  rows={2}
                  maxLength={REASON_MAX}
                  showCount
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                />
              </Form.Item>
            </Form>
          </>
        )}
      </Space>
    </Modal>
  );
};

export default StaffDepartureDialog;
