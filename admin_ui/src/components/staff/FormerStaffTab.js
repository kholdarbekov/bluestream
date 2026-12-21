import React, { useState } from 'react';
import {
  Button, Card, Input, Space, Table, Tooltip, Typography,
} from 'antd';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Link, useNavigate } from 'react-router-dom';

import { usePageSize } from '../../hooks/useAdminUiSettings';
import staffService from '../../services/staffService';
import { useAuthStore } from '../../stores/authStore';
import { returnRefusalText } from '../../utils/staffRefusals';
import { roleNames } from '../../utils/staffRoles';
import { dateLabel } from '../sales/pay/payFormat';
import { HoldingsRows } from './HoldingsWarning';
import StaffReturnDialog from './StaffReturnDialog';
import { departureLink } from './departureLinks';

const { Text } = Typography;

// The route's own cap (`_MAX_FORMER_PER_PAGE`, business_app/api/admin_staff_departure.py).
const MAX_PER_PAGE = 50;

/**
 * The pages that keep what the person did. A new tab each: the admin comes back to the same list. A function, not a
 * component: `Space` puts its gap between its own children, and a component would be one child.
 */
const historyLinks = (person, t) => {
  const links = [
    [`/users?user_id=${person.user_id}`, t('staff:former_link_customer', 'Customer page')],
    person.roles_before.includes('delivery_driver')
      && [`/delivery/bottles?tab=sessions&driver=${person.user_id}`, t('staff:former_link_trips', 'Trips')],
    person.has_agent_profile
      && [`/sales/visits?agent_id=${person.user_id}`, t('staff:former_link_visits', 'Visits')],
    person.released_outlets > 0
      && ['/sales/outlets?no_agent=true', t('staff:former_link_shops', 'Shops without an agent')],
  ].filter(Boolean);
  return links.map(([to, label]) => (
    <Link key={to} to={to} target="_blank" rel="noreferrer">{label}</Link>
  ));
};

/**
 * Who left staff, and the way back (spec 2026-12-16 §5.8, §5.9, §6.7). Everything shown is published by
 * GET /admin/staff/former: what is open in their name again, whether this admin may return them, and which roles they
 * may give.
 */
const FormerStaffTab = () => {
  const { t } = useTranslation(['staff', 'common']);
  const navigate = useNavigate();
  const canManagePay = useAuthStore().hasPermission('can_manage_sales_pay');
  const perPage = Math.min(usePageSize(), MAX_PER_PAGE);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [returning, setReturning] = useState(null);

  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ['staffFormer', page, perPage, search],
    queryFn: async () => (
      await staffService.getFormerStaff({ page, per_page: perPage, search: search || undefined })
    ).data,
    placeholderData: keepPreviousData,
  });
  const people = data?.data.items ?? [];

  const onReturned = () => {
    setReturning(null);
    // The person is off the list: the last page may have nobody left on it.
    if (people.length === 1 && page > 1) setPage(page - 1);
  };

  const columns = [
    {
      title: t('staff:name', 'Name'),
      key: 'name',
      render: (_, person) => (
        <>
          <div>{person.name}</div>
          {person.phone && person.phone !== person.name && <Text type="secondary">{person.phone}</Text>}
        </>
      ),
    },
    {
      title: t('staff:former_roles', 'Roles held'),
      key: 'roles',
      render: (_, person) => roleNames(t, person.roles_before),
    },
    {
      title: t('staff:former_left', 'Left'),
      key: 'left',
      render: (_, person) => (
        <>
          <div>{dateLabel(person.left_at)}</div>
          <Text type="secondary">{t('staff:former_left_by', 'by {{name}}', { name: person.left_by.name })}</Text>
        </>
      ),
    },
    { title: t('staff:reason', 'Reason'), dataIndex: 'reason', key: 'reason' },
    {
      title: t('staff:last_working_day', 'Last working day'),
      dataIndex: 'last_working_day',
      key: 'last_working_day',
      render: dateLabel,
    },
    {
      title: t('staff:former_open_items', 'Still open'),
      key: 'open_items',
      render: (_, person) => (person.open_items.length > 0
        ? <HoldingsRows blocks={person.open_items} t={t} linkFor={(block) => departureLink(block, person.user_id)} />
        : '—'),
    },
    {
      title: t('staff:actions', 'Actions'),
      key: 'actions',
      render: (_, person) => (
        <Space wrap>
          <Tooltip title={returnRefusalText(t, person.return_refusal)}>
            {/* The span takes the hover: a disabled button gives none. */}
            <span>
              <Button type="primary" size="small" disabled={!person.can_return} onClick={() => setReturning(person)}>
                {t('staff:return_to_staff', 'Return to staff')}
              </Button>
            </span>
          </Tooltip>
          {historyLinks(person, t)}
          {person.has_agent_profile && canManagePay && (
            // The agent goes in the router state, which a new tab would not get.
            <Button
              type="link"
              size="small"
              onClick={() => navigate('/sales/agents', {
                state: { payAgent: { user_id: person.user_id, full_name: person.name } },
              })}
            >
              {t('staff:former_link_pay', 'Pay')}
            </Button>
          )}
        </Space>
      ),
    },
  ];

  return (
    <Card>
      <Input.Search
        placeholder={t('staff:former_search', 'Search by name or phone')}
        allowClear
        style={{ maxWidth: 360, marginBottom: 16 }}
        onSearch={(value) => {
          setSearch(value.trim());
          setPage(1);
        }}
      />
      <Table
        columns={columns}
        dataSource={people}
        rowKey="user_id"
        loading={isLoading || isPlaceholderData}
        locale={{ emptyText: t('staff:former_empty', 'No former staff') }}
        pagination={{
          current: page, pageSize: perPage, total: data?.meta.total ?? 0, onChange: setPage, showSizeChanger: false,
        }}
        scroll={{ x: 1100 }}
      />
      {returning && (
        <StaffReturnDialog
          person={returning}
          assignableRoles={data.meta.assignable_roles}
          onClose={() => setReturning(null)}
          onReturned={onReturned}
        />
      )}
    </Card>
  );
};

export default FormerStaffTab;
