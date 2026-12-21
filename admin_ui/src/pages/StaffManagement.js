import React, { useMemo, useState } from 'react';
import {
    Card, Tabs, Row, Col, Statistic, Button, Typography, Space, Table,
    Select, message, Input, Modal, Tag,
} from 'antd';
import {
    TeamOutlined, UserOutlined, CarOutlined, LinkOutlined,
    DollarOutlined, CopyOutlined,
} from '@ant-design/icons';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router-dom';
import staffService from '../services/staffService';
import FormerStaffTab from '../components/staff/FormerStaffTab';
import RemoveFromStaffButton from '../components/staff/RemoveFromStaffButton';
import { staffRefusalText } from '../utils/staffRefusals';
import ReportRangePicker, { rangeParams } from '../components/common/ReportRangePicker';
import { fetchAllPages } from '../utils/pagination';
import { BULK_LOAD_PAGE_SIZE } from '../utils/constants';
import { usePageSize } from '../hooks/useAdminUiSettings';

const { Title, Text } = Typography;
const { TabPane } = Tabs;
const { Option } = Select;

const TABS = ['overview', 'cash', 'roles', 'former'];

const sameRoles = (a, b) => a.length === b.length && a.every((role) => b.includes(role));

const StaffManagement = () => {
  const defaultPageSize = usePageSize();
    const { t } = useTranslation(['staff', 'common']);
    const queryClient = useQueryClient();
    const navigate = useNavigate();

    // The tab lives in the URL (`?tab=former`), so another page can link to it. An unknown one opens the overview.
    const [searchParams, setSearchParams] = useSearchParams();
    const activeTab = TABS.includes(searchParams.get('tab')) ? searchParams.get('tab') : 'overview';
    const setActiveTab = (key) => setSearchParams({ tab: key });
    const [cashRange, setCashRange] = useState(null);
    const [cashPagination, setCashPagination] = useState({ page: 1, per_page: defaultPageSize });
    const [inviteUserId, setInviteUserId] = useState(undefined);
    const [inviteRole, setInviteRole] = useState('delivery_driver');
    const [inviteLink, setInviteLink] = useState('');
    const [inviteModalOpen, setInviteModalOpen] = useState(false);
    const [roleDrafts, setRoleDrafts] = useState({});

    // Queries
    const { data: overviewData, isLoading: overviewLoading } = useQuery({
        queryKey: ['staffOverview'],
        queryFn: () => staffService.getStaffOverview(),
    });

    const { data: cashData, isLoading: cashLoading, refetch: refetchCash } = useQuery({
        queryKey: ['cashReconciliation', rangeParams(cashRange), cashPagination],
        queryFn: () => staffService.getCashReconciliation({ ...rangeParams(cashRange), ...cashPagination }),
        enabled: activeTab === 'cash',
    });

    const { data: deliveryPersonsData } = useQuery({
        queryKey: ['staffInviteDeliveryPersons'],
        queryFn: () => fetchAllPages(
            (page) => staffService.getDeliveryPersons({ page, per_page: BULK_LOAD_PAGE_SIZE }),
            (resp) => resp?.data?.data?.items || [],
            BULK_LOAD_PAGE_SIZE,
        ),
    });

    const { data: operatorsData } = useQuery({
        queryKey: ['staffInviteOperators'],
        queryFn: () => fetchAllPages(
            (page) => staffService.getOperators({ page, per_page: BULK_LOAD_PAGE_SIZE }),
            (resp) => resp?.data?.data?.items || [],
            BULK_LOAD_PAGE_SIZE,
        ),
    });

    const { data: salesAgentsData } = useQuery({
        queryKey: ['staffInviteSalesAgents'],
        queryFn: () => fetchAllPages(
            (page) => staffService.getSalesAgents({ page, per_page: BULK_LOAD_PAGE_SIZE }),
            (resp) => resp?.data?.data?.items || [],
            BULK_LOAD_PAGE_SIZE,
        ),
    });

    // Mutations
    const inviteMutation = useMutation({
        mutationFn: (payload) => staffService.generateInviteLink(payload),

        onSuccess: (res) => {
            const link = res?.data?.data?.invite_link;
            if (link) {
                setInviteLink(link);
                setInviteModalOpen(true);
            }
        },

        onError: (err) => {
            const backendMessage = staffRefusalText(t, err) || err?.response?.data?.message;
            message.error(backendMessage || t('common:error_occurred'));
        },
    });

    const updateRolesMutation = useMutation({
        mutationFn: ({ userId, roles }) => staffService.updateStaffRoles(userId, roles),

        onSuccess: async (res, { roles }) => {
            if (res.data.data.changed) {
                message.success(t('staff:roles_updated', 'Roles updated'));
            } else {
                message.info(t('staff:roles_not_changed', 'Nothing changed'));
            }
            queryClient.invalidateQueries({
                queryKey: ['staffOverview'],
            });
            await Promise.all(
                ['staffInviteDeliveryPersons', 'staffInviteOperators', 'staffInviteSalesAgents']
                    .map((key) => queryClient.invalidateQueries({ queryKey: [key] })),
            );
            // The lists are in: drop the saved draft, so the row shows the backend's answer. One edited meanwhile stays.
            setRoleDrafts((prev) => Object.fromEntries(Object.entries(prev).filter(([, draft]) => draft !== roles)));
        },

        onError: (err) => {
            // The coded refusals are worded here; staffService named the codes, so api.js stayed silent: one message.
            // The draft stays: after a refused drop the Remove button is in the same row.
            const backendMessage = staffRefusalText(t, err) || err?.response?.data?.message;
            message.error(backendMessage || t('common:error_occurred'));
        },
    });

    const overview = overviewData?.data?.data?.overview || {};
    const cashReport = cashData?.data?.data?.report || [];
    const cashSessions = cashData?.data?.data?.sessions || [];
    const cashSummary = cashData?.data?.data?.summary || {};
    const cashGrandTotal = cashData?.data?.data?.grand_total_cash || 0;
    const deliveryPersons = deliveryPersonsData || [];
    const operators = operatorsData || [];
    const salesAgents = salesAgentsData || [];

    // One row per person. Every list publishes the same real roles; being on a list says nothing about a role, because
    // a profile can be left over from one.
    const inviteCandidates = useMemo(() => {
        const byUserId = new Map();
        const addPerson = (userId, row) => {
            if (!userId || byUserId.has(userId)) {
                return;
            }
            byUserId.set(userId, {
                user_id: userId,
                full_name: row.full_name || row.phone || `#${userId}`,
                phone: row.phone,
                roles: row.staff_roles || [],
                removal_refusal: row.removal_refusal,
            });
        };
        deliveryPersons.forEach((person) => addPerson(person.user_id, person));
        operators.forEach((operator) => addPerson(operator.id, operator));
        salesAgents.forEach((agent) => addPerson(agent.user_id, agent));

        return Array.from(byUserId.values()).sort((a, b) => a.full_name.localeCompare(b.full_name));
    }, [deliveryPersons, operators, salesAgents]);

    const selectedInviteCandidate = inviteCandidates.find((c) => c.user_id === inviteUserId);
    const inviteRoleOptions = selectedInviteCandidate?.roles?.length
        ? selectedInviteCandidate.roles
        : ['delivery_driver', 'operator', 'sales_agent'];

    const handleInviteUserChange = (userId) => {
        setInviteUserId(userId);
        const candidate = inviteCandidates.find((item) => item.user_id === userId);
        if (!candidate || !candidate.roles?.length) {
            setInviteRole('delivery_driver');
            return;
        }
        if (!candidate.roles.includes(inviteRole)) {
            setInviteRole(candidate.roles[0]);
        }
    };

    const handleCopyLink = () => {
        navigator.clipboard.writeText(inviteLink);
        message.success(t('staff:link_copied'));
    };

    const getDraftRoles = (row) => roleDrafts[row.user_id] || row.roles;

    const isSavingRoles = (row) => updateRolesMutation.isPending && updateRolesMutation.variables?.userId === row.user_id;

    // The published roles picked again are no edit: kept, the draft would show as one after the lists change. While the
    // row's save is being read back, `row.roles` is the old list, so picking it is an edit.
    const handleRolesChange = (row, roles) => {
        const isEdit = isSavingRoles(row) || !sameRoles(roles, row.roles);
        setRoleDrafts((prev) => ({ ...prev, [row.user_id]: isEdit ? roles : undefined }));
    };

    const saveRoles = (row) => {
        const roles = getDraftRoles(row);
        if (roles.length === 0) {
            message.warning(t('staff:select_role', 'Choose at least one role'));
            return;
        }
        updateRolesMutation.mutate({ userId: row.user_id, roles });
    };

    // Cash reconciliation table columns
    const cashColumns = [
        {
            title: t('staff:driver_name'),
            dataIndex: 'driver_name',
            key: 'driver_name',
        },
        {
            title: t('staff:phone'),
            dataIndex: 'phone',
            key: 'phone',
        },
        {
            title: t('staff:delivery_count'),
            dataIndex: 'delivery_count',
            key: 'delivery_count',
        },
        {
            title: t('staff:cash_collected'),
            dataIndex: 'total_cash_collected',
            key: 'total_cash_collected',
            render: (val) => `${(val || 0).toLocaleString()} UZS`,
        },
        {
            title: t('staff:driver_expenses_column', 'Expenses'),
            dataIndex: 'expenses_approved_total',
            key: 'expenses_approved_total',
            render: (val) => `${(val || 0).toLocaleString()} UZS`,
        },
        {
            title: t('staff:blocked_sessions', 'Blocked'),
            dataIndex: 'blocked_session_count',
            key: 'blocked_session_count',
        },
        {
            title: t('staff:mismatch_sessions', 'Mismatches'),
            dataIndex: 'mismatch_session_count',
            key: 'mismatch_session_count',
        },
        {
            title: t('staff:overdue_sessions', 'Overdue'),
            dataIndex: 'overdue_session_count',
            key: 'overdue_session_count',
        },
    ];

    const sessionColumns = [
        {
            title: t('staff:driver_name'),
            dataIndex: 'driver_name',
            key: 'driver_name',
        },
        {
            title: t('staff:session_started_at', 'Started'),
            dataIndex: 'session_started_at',
            key: 'session_started_at',
        },
        {
            title: t('staff:status', 'Status'),
            dataIndex: 'status',
            key: 'status',
            render: (value, record) => {
                let color = 'blue';
                if (record.blocked_from_cod) {
                    color = 'red';
                } else if (value === 'verified') {
                    color = 'green';
                } else if (value === 'partial') {
                    color = 'orange';
                }
                return <Tag color={color}>{value}</Tag>;
            },
        },
        {
            title: t('staff:cash_gross_collected', 'Collected (gross)'),
            dataIndex: 'expected_cash',
            key: 'expected_cash',
            render: (value) => `${(value || 0).toLocaleString()} UZS`,
        },
        {
            // What the driver must hand in: the gross minus what the office already returned from his trip.
            title: t('staff:cash_to_hand_in', 'To hand in'),
            dataIndex: 'remaining_cash_to_submit',
            key: 'remaining_cash_to_submit',
            render: (value) => `${(value || 0).toLocaleString()} UZS`,
        },
        {
            title: t('staff:driver_expenses_column', 'Expenses'),
            dataIndex: 'expenses_approved_total',
            key: 'expenses_approved_total',
            render: (value) => `${(value || 0).toLocaleString()} UZS`,
        },
        {
            title: t('staff:declared_cash', 'Declared Cash'),
            dataIndex: 'declared_cash',
            key: 'declared_cash',
            render: (value) => (value == null ? '—' : `${value.toLocaleString()} UZS`),
        },
        {
            title: t('staff:verified_cash', 'Verified Cash'),
            dataIndex: 'verified_cash',
            key: 'verified_cash',
            render: (value) => (value == null ? '—' : `${value.toLocaleString()} UZS`),
        },
        {
            title: t('staff:variance', 'Variance'),
            dataIndex: 'verified_variance',
            key: 'verified_variance',
            render: (value, record) => {
                const variance = value == null ? record.declared_variance : value;
                return `${(variance || 0).toLocaleString()} UZS`;
            },
        },
    ];

    const roleColumns = [
        {
            title: t('staff:name'),
            dataIndex: 'full_name',
            key: 'full_name',
        },
        {
            title: t('staff:phone'),
            dataIndex: 'phone',
            key: 'phone',
            render: (value) => value || '—',
        },
        {
            title: t('staff:roles'),
            key: 'roles',
            render: (_, row) => (
                <Select
                    mode="multiple"
                    style={{ minWidth: 260 }}
                    value={getDraftRoles(row)}
                    onChange={(roles) => handleRolesChange(row, roles)}
                >
                    <Option value="delivery_driver">{t('staff:delivery_driver')}</Option>
                    <Option value="operator">{t('staff:operator')}</Option>
                    <Option value="sales_agent">{t('staff:sales_agent')}</Option>
                </Select>
            ),
        },
        {
            title: t('staff:actions'),
            key: 'actions',
            render: (_, row) => (
                <Space>
                    <Button
                        type="primary"
                        onClick={() => saveRoles(row)}
                        disabled={sameRoles(getDraftRoles(row), row.roles)}
                        loading={isSavingRoles(row)}
                    >
                        {t('ui.common.save', 'Save')}
                    </Button>
                    <RemoveFromStaffButton userId={row.user_id} refusal={row.removal_refusal} />
                </Space>
            ),
        },
    ];

    return (
        <div>
            <Row justify="space-between" align="middle" style={{ marginBottom: 24 }}>
                <Col>
                    <Title level={3}>{t('staff:staff_management')}</Title>
                </Col>
                <Col>
                    <Space>
                        <Select
                            value={inviteUserId}
                            onChange={handleInviteUserChange}
                            style={{ width: 280 }}
                            placeholder={t('staff:select_staff_member')}
                            showSearch
                            optionFilterProp="children"
                        >
                            {inviteCandidates.filter((item) => item.roles.length > 0).map((item) => (
                                <Option key={item.user_id} value={item.user_id}>
                                    {item.full_name} {item.phone ? `(${item.phone})` : ''}
                                </Option>
                            ))}
                        </Select>
                        <Select value={inviteRole} onChange={setInviteRole} style={{ width: 180 }}>
                            {inviteRoleOptions.map((role) => (
                                <Option key={role} value={role}>
                                    {t(`staff:${role}`)}
                                </Option>
                            ))}
                        </Select>
                        <Button
                            type="primary"
                            icon={<LinkOutlined />}
                            onClick={() => {
                                if (!inviteUserId) {
                                    message.warning(t('staff:select_staff_member'));
                                    return;
                                }
                                inviteMutation.mutate({ user_id: inviteUserId, role: inviteRole });
                            }}
                            loading={inviteMutation.isPending}
                            disabled={!inviteUserId}
                        >
                            {t('staff:generate_invite')}
                        </Button>
                    </Space>
                </Col>
            </Row>

            <Tabs activeKey={activeTab} onChange={setActiveTab}>
                {/* Overview Tab */}
                <TabPane tab={t('staff:overview')} key="overview">
                    <Row gutter={[16, 16]}>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:total_staff')}
                                    value={overview.total_staff || 0}
                                    prefix={<TeamOutlined />}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:delivery_persons')}
                                    value={overview.total_delivery_persons || 0}
                                    prefix={<CarOutlined />}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:operators')}
                                    value={overview.total_operators || 0}
                                    prefix={<UserOutlined />}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:active_drivers')}
                                    value={overview.active_drivers || 0}
                                    valueStyle={{ color: '#52c41a' }}
                                />
                            </Card>
                        </Col>
                    </Row>

                    <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:orders_today')}
                                    value={overview.orders_today || 0}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:pending_orders')}
                                    value={overview.pending_orders || 0}
                                    valueStyle={{ color: '#faad14' }}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:active_deliveries')}
                                    value={overview.active_deliveries || 0}
                                    valueStyle={{ color: '#1890ff' }}
                                />
                            </Card>
                        </Col>
                        <Col xs={12} sm={6}>
                            <Card loading={overviewLoading}>
                                <Statistic
                                    title={t('staff:unassigned_deliveries')}
                                    value={overview.unassigned_deliveries || 0}
                                    valueStyle={{ color: overview.unassigned_deliveries > 0 ? '#ff4d4f' : undefined }}
                                />
                            </Card>
                        </Col>
                    </Row>
                </TabPane>

                {/* Cash Reconciliation Tab */}
                <TabPane tab={t('staff:cash_reconciliation')} key="cash">
                    <Card>
                        <Row gutter={[16, 16]} align="middle" style={{ marginBottom: 16 }}>
                            <Col>
                                <ReportRangePicker
                                    range={cashRange}
                                    answered={cashData?.data?.data}
                                    onChange={(value) => {
                                        setCashRange(value);
                                        setCashPagination((p) => ({ ...p, page: 1 }));
                                    }}
                                />
                            </Col>
                            <Col>
                                <Button onClick={() => refetchCash()}>
                                    {t('ui.common.refresh', 'Refresh')}
                                </Button>
                            </Col>
                            <Col>
                                <Button type="primary" onClick={() => navigate('/delivery/reports')}>
                                    {t('staff:open_reconciliation_workbench', 'Open Delivery Reports Workbench')}
                                </Button>
                            </Col>
                            <Col flex="auto" style={{ textAlign: 'right' }}>
                                <Statistic
                                    title={t('staff:grand_total')}
                                    value={cashGrandTotal}
                                    prefix={<DollarOutlined />}
                                    suffix="UZS"
                                    valueStyle={{ color: '#52c41a' }}
                                />
                            </Col>
                        </Row>

                        <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
                            <Col xs={24} sm={8} md={6}>
                                <Statistic
                                    title={t('staff:blocked_sessions', 'Blocked Sessions')}
                                    value={cashSummary.blocked_session_count || 0}
                                    valueStyle={{ color: '#ff4d4f' }}
                                />
                            </Col>
                            <Col xs={24} sm={8} md={6}>
                                <Statistic
                                    title={t('staff:mismatch_sessions', 'Mismatches')}
                                    value={cashSummary.mismatch_session_count || 0}
                                    valueStyle={{ color: '#faad14' }}
                                />
                            </Col>
                            <Col xs={24} sm={8} md={6}>
                                <Statistic
                                    title={t('staff:overdue_sessions', 'Overdue')}
                                    value={cashSummary.overdue_session_count || 0}
                                    valueStyle={{ color: '#cf1322' }}
                                />
                            </Col>
                            <Col xs={24} sm={8} md={6}>
                                <Statistic
                                    title={t('staff:open_sessions', 'Open Sessions')}
                                    value={cashSummary.open_session_count || 0}
                                />
                            </Col>
                        </Row>

                        <Table
                            columns={cashColumns}
                            dataSource={cashReport}
                            rowKey="driver_id"
                            loading={cashLoading}
                            pagination={false}
                            scroll={{ x: 900 }}
                        />

                        <Table
                            style={{ marginTop: 24 }}
                            columns={sessionColumns}
                            dataSource={cashSessions}
                            rowKey="id"
                            loading={cashLoading}
                            pagination={{
                                current: cashPagination.page,
                                pageSize: cashPagination.per_page,
                                total: cashData?.data?.data?.total || 0,
                                onChange: (page, per_page) => setCashPagination({ page, per_page }),
                                showSizeChanger: true,
                                // 100 is the backend's per_page cap.
                                pageSizeOptions: [20, 50, 100],
                            }}
                            scroll={{ x: 960 }}
                        />
                    </Card>
                </TabPane>

                <TabPane tab={t('staff:roles')} key="roles">
                    <Card>
                        <Table
                            columns={roleColumns}
                            dataSource={inviteCandidates}
                            rowKey="user_id"
                            pagination={false}
                            scroll={{ x: 760 }}
                        />
                    </Card>
                </TabPane>

                <TabPane tab={t('staff:former_staff', 'Former staff')} key="former">
                    <FormerStaffTab />
                </TabPane>
            </Tabs>

            {/* Invite Link Modal */}
            <Modal
                title={t('staff:invite_link')}
                open={inviteModalOpen}
                onCancel={() => setInviteModalOpen(false)}
                footer={[
                    <Button key="copy" type="primary" icon={<CopyOutlined />} onClick={handleCopyLink}>
                        {t('staff:copy_link')}
                    </Button>,
                    <Button key="close" onClick={() => setInviteModalOpen(false)}>
                        {t('ui.common.close', 'Close')}
                    </Button>,
                ]}
            >
                <Space direction="vertical" style={{ width: '100%' }}>
                    <Text>{t('staff:share_invite_description')}</Text>
                    <Input
                        value={inviteLink}
                        readOnly
                        addonAfter={
                            <CopyOutlined onClick={handleCopyLink} style={{ cursor: 'pointer' }} />
                        }
                    />
                </Space>
            </Modal>
        </div>
    );
};

export default StaffManagement;
