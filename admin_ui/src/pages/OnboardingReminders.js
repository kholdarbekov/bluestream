import { Alert, Card, Descriptions, Space, Spin, Table, Typography } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import adminService from '../services/adminService';
import { extractApiErrorMessage } from '../utils/apiError';

const { Title } = Typography;

const DASH = '—';
const hasNumber = (value) => typeof value === 'number' && Number.isFinite(value);
const count = (value) => (hasNumber(value) ? String(value) : DASH);
// "<delivered> of <episodes>": the episodes are the matured ones, so a figure reads against its own denominator.
const ofEpisodes = (delivered, episodes) => `${count(delivered)} / ${count(episodes)}`;

// Reads a published figure group by a code without a dynamic property access.
const pick = (group, code) => (group ? new Map(Object.entries(group)).get(code) : undefined);

// The rows and columns are the codes the backend publishes (the keys of each figure group), never a list kept here.
// What is kept here per code is only its label's English fallback (the label itself is
// t('ui.onboarding_reminders.<family>.<code>'), seeded), and that map's order is the display order. A code the
// backend publishes that is not in a map still renders, after the known ones, labelled by its seeded key.
const KIND_FALLBACKS = new Map([
  ['registration', 'Sign-up (bot)'],
  ['address_form', 'Address form (bot)'],
  ['registration_closed', 'Sign-up, last nudge'],
  ['address', 'Address'],
  ['cart', 'Checkout'],
]);
const STEP_FALLBACKS = new Map([
  ['phone', 'Phone'],
  ['address', 'Address'],
  ['checkout', 'Checkout'],
]);
const REASON_FALLBACKS = new Map([
  ['price', 'Price'],
  ['delivery_time', 'Delivery time'],
  ['payment', 'Payment'],
  ['phone_or_location', 'Phone or location'],
  ['just_looking', 'Just looking'],
  ['later', 'Later'],
]);

// The published codes of `groups` (their keys, unioned), the known ones in their fallback map's order first.
const codesOf = (fallbacks, ...groups) => {
  const published = new Set(groups.flatMap((group) => Object.keys(group || {})));
  const known = [...fallbacks.keys()].filter((code) => published.has(code));
  return [...known, ...[...published].filter((code) => !fallbacks.has(code))];
};

const OnboardingReminders = () => {
  const { t } = useTranslation('common');

  const { data: summary, isLoading, error } = useQuery({
    queryKey: ['onboardingRemindersSummary'],
    queryFn: () => adminService.getOnboardingRemindersSummary(),
  });

  const label = (family, fallbacks, code) => t(`ui.onboarding_reminders.${family}.${code}`, fallbacks.get(code) || code);

  const recoveredColumns = [
    { title: '', dataIndex: 'label' },
    { title: t('ui.onboarding_reminders.treated', 'Reminded'), dataIndex: 'treated' },
    { title: t('ui.onboarding_reminders.holdout', 'Holdout'), dataIndex: 'holdout' },
  ];

  // One render function for both sets, so the live and the dry-run section can never read different keys.
  const renderSet = (testId, title, figures) => {
    const steps = codesOf(STEP_FALLBACKS, ...Object.values(figures.open || {}));
    const openColumns = [
      { title: '', dataIndex: 'label' },
      {
        title: t('ui.onboarding_reminders.open', 'Open'),
        children: steps.map((step) => ({
          title: label('step', STEP_FALLBACKS, step),
          dataIndex: ['open', step],
          render: count,
        })),
      },
      { title: t('ui.onboarding_reminders.sent', 'Sent'), dataIndex: 'sent', render: count },
    ];
    const openRows = codesOf(KIND_FALLBACKS, figures.open, figures.sent).map((kind) => ({
      key: kind,
      label: label('kind', KIND_FALLBACKS, kind),
      open: pick(figures.open, kind) || {},
      sent: pick(figures.sent, kind),
    }));
    const recoveredRows = codesOf(KIND_FALLBACKS, figures.recovered_7d).map((kind) => {
      const row = pick(figures.recovered_7d, kind) || {};
      return {
        key: kind,
        label: label('kind', KIND_FALLBACKS, kind),
        treated: ofEpisodes(row.treated, row.treated_episodes),
        holdout: ofEpisodes(row.holdout, row.holdout_episodes),
      };
    });
    return (
      <Card title={title} data-testid={testId}>
        <Space direction="vertical" size="middle" style={{ width: '100%' }}>
          <div data-testid={`${testId}-open`}>
            <Table size="small" pagination={false} columns={openColumns} dataSource={openRows} />
          </div>
          <div data-testid={`${testId}-recovered`}>
            <Title level={5}>{t('ui.onboarding_reminders.recovered', 'Delivered within 7 days')}</Title>
            <Table size="small" pagination={false} columns={recoveredColumns} dataSource={recoveredRows} />
          </div>
          <Descriptions size="small" column={1} bordered>
            <Descriptions.Item label={t('ui.onboarding_reminders.blocks_72h', 'Blocked the bot within 72 h')}>
              {count(figures.blocks_72h)}
            </Descriptions.Item>
            <Descriptions.Item label={t('ui.onboarding_reminders.stop_taps', 'Stop taps')}>
              {count(figures.stop_taps)}
            </Descriptions.Item>
            <Descriptions.Item label={t('ui.onboarding_reminders.help_requests', 'Help requests')}>
              {count(figures.help_requests)}
            </Descriptions.Item>
          </Descriptions>
          <Descriptions
            size="small"
            column={1}
            bordered
            title={t('ui.onboarding_reminders.reasons', 'What stopped them')}
          >
            {codesOf(REASON_FALLBACKS, figures.reasons).map((code) => (
              <Descriptions.Item key={code} label={label('reason', REASON_FALLBACKS, code)}>
                {count(pick(figures.reasons, code))}
              </Descriptions.Item>
            ))}
          </Descriptions>
        </Space>
      </Card>
    );
  };

  return (
    <Space direction="vertical" size="large" style={{ width: '100%' }}>
      <Title level={3} style={{ margin: 0 }}>
        {t('ui.onboarding_reminders.title', 'Unfinished sign-ups and checkouts')}
      </Title>
      {isLoading && <Spin />}
      {error && (
        <Alert type="error" showIcon message={extractApiErrorMessage(error, t('ui.common.error_occurred', 'An error occurred'))} />
      )}
      {summary && renderSet('onboarding-live', t('ui.onboarding_reminders.live', 'Live'), summary.live)}
      {summary && renderSet(
        'onboarding-dry-run',
        t('ui.onboarding_reminders.dry_run', 'Dry run (nothing sent)'),
        summary.dry_run,
      )}
    </Space>
  );
};

export default OnboardingReminders;
