import React, { useState, useCallback } from 'react';
import {
  Layout,
  Menu,
  Avatar,
  Dropdown,
  Button,
  Typography,
  Space,
  Drawer,
  Badge,
  Spin
} from 'antd';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  DashboardOutlined,
  UserOutlined,
  ShoppingCartOutlined,
  ProductOutlined,
  TruckOutlined,
  GiftOutlined,
  BellOutlined,
  BarChartOutlined,
  TranslationOutlined,
  SettingOutlined,
  LogoutOutlined,
  MenuOutlined,
  FileTextOutlined,
  TagsOutlined,
  TeamOutlined,
  BankOutlined,
  BarcodeOutlined,
  MessageOutlined,
  ShopOutlined,
  SyncOutlined,
  ClockCircleOutlined,
  RiseOutlined,
  UserAddOutlined
} from '@ant-design/icons';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuthStore } from '../../stores/authStore';
import { useRealTimeWithFallback } from '../../hooks/useRealTimeUpdates';
import adminService from '../../services/adminService';
import salesPayService from '../../services/salesPayService';
import salesService from '../../services/salesService';
import driverExpenseService from '../../services/driverExpenseService';
import vanStockService from '../../services/vanStockService';
import useResponsive from '../../hooks/useResponsive';
import { useClientSettings } from '../../hooks/useClientSettings';
import { usePollInterval } from '../../hooks/useAdminUiSettings';
import LanguageSwitcher from '../common/LanguageSwitcher';
import { useTranslation } from 'react-i18next';
import { LAPSED_CUSTOMERS_SUMMARY_KEY, SHARED_PLACE_OPEN_COUNT_KEY } from '../../utils/constants';

const { Header, Sider, Content } = Layout;
const { Title, Text } = Typography;

const AdminLayout = ({ children }) => {
  // Load navigation namespace for ui.nav.* keys
  const { t } = useTranslation('navigation');
  const [mobileDrawerVisible, setMobileDrawerVisible] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const location = useLocation();
  const navigate = useNavigate();
  const { user, logout, hasPermission } = useAuthStore();
  const responsive = useResponsive();
  const queryClient = useQueryClient();
  // The admin panel's own settings (GET /admin/settings/client): the page below mounts only once they are in (or
  // failed), so its `useState(...)` page sizes and periods start from the saved values.
  const { settled: clientSettingsSettled } = useClientSettings();
  const navBadgePollMs = usePollInterval('ADMIN_NAV_BADGE_POLL_SECONDS');
  const backgroundRefreshMs = usePollInterval('ADMIN_BACKGROUND_REFRESH_SECONDS');
  // §6.1: the Compensation child and its badge are an admin's (C13). The badge is A1's
  // `pending_penalty_count`, read through the Months tab's own query key, so the two share one
  // cache entry; a manager never fires it.
  const canManagePay = hasPermission('can_manage_sales_pay');
  const { data: payPeriods } = useQuery({
    queryKey: ['salesPay', 'periods'],
    queryFn: () => salesPayService.getPeriods(),
    enabled: canManagePay,
    staleTime: 60_000,
  });
  const canReviewAgentOrders = hasPermission('can_review_agent_orders');
  // C14 (§6.1): OA1's `pending_count`. A held order keeps a delivery waiting, so the count
  // refreshes every ADMIN_NAV_BADGE_POLL_SECONDS while the admin UI is open. A decision on the queue page invalidates
  // `['orderApprovals']`, which this key shares.
  const { data: orderApprovalsBadge } = useQuery({
    queryKey: ['orderApprovals', 'pendingCount'],
    queryFn: () => salesService.listOrderApprovals({ status: 'pending', perPage: 1 }),
    enabled: canReviewAgentOrders,
    staleTime: 30_000,
    refetchInterval: navBadgePollMs,
  });
  const pendingApprovals = orderApprovalsBadge?.pending_count || 0;
  // Driver expenses (spec 2026-11-17 §6.8): the Delivery child counts the claims waiting for a decision (the list
  // route's `pending_count`, whatever its filters), polled like every badge (ADMIN_NAV_BADGE_POLL_SECONDS). The page's writes invalidate the
  // `['driverExpenses']` prefix this key sits under.
  const canReviewDriverExpenses = hasPermission('can_review_driver_expenses');
  const { data: driverExpensesBadge } = useQuery({
    queryKey: ['driverExpenses', 'pendingCount'],
    queryFn: () => driverExpenseService.list({ status: 'pending', perPage: 1 }),
    enabled: canReviewDriverExpenses,
    staleTime: 30_000,
    refetchInterval: navBadgePollMs,
  });
  const pendingDriverExpenses = driverExpensesBadge?.pending_count || 0;
  // Van stock (spec 2026-11-18 §6.23): the Delivery child counts the open stock cases (the Cases list's `total` for
  // `status=open`), polled like every badge. The page's writes invalidate the `['vanStock']` prefix this key sits under.
  const canManageVanStock = hasPermission('can_manage_van_stock');
  const { data: openVanStockCases } = useQuery({
    queryKey: ['vanStock', 'openCases'],
    queryFn: () => vanStockService.cases.list({ status: 'open', per_page: 1 }),
    enabled: canManageVanStock,
    staleTime: 30_000,
    refetchInterval: navBadgePollMs,
  });
  const openCases = openVanStockCases?.total || 0;
  const canManageLapsedCustomers = hasPermission('can_manage_lapsed_customers');
  const canViewEtaAccuracy = hasPermission('can_view_eta_accuracy');
  const canViewPriceChanges = hasPermission('can_view_price_changes');
  const canManageSettings = hasPermission('can_manage_settings');
  // Reorder-reminders spec §9.1: the badge is `summary.counts.follow_up`. It shares the page's
  // summary query key, so an outcome recorded there refreshes the badge too; polled like every badge.
  const { data: lapsedSummary } = useQuery({
    queryKey: LAPSED_CUSTOMERS_SUMMARY_KEY,
    queryFn: () => adminService.getReorderReminderSummary(),
    enabled: canManageLapsedCustomers,
    staleTime: 30_000,
    refetchInterval: navBadgePollMs,
  });
  const lapsedFollowUps = lapsedSummary?.counts?.follow_up || 0;
  // Shared-place spec §4.5: the Users item counts the OPEN driver reports (awaiting the driver or an
  // admin), admins only. The tab's writes invalidate the `sharedPlaceCases` prefix this key sits under.
  const canReviewSharedPlaces = hasPermission('can_review_shared_places');
  const { data: sharedPlaceOpen } = useQuery({
    queryKey: SHARED_PLACE_OPEN_COUNT_KEY,
    queryFn: () => adminService.listSharedPlaceCases({ status: 'open', perPage: 1 }),
    enabled: canReviewSharedPlaces,
    staleTime: 30_000,
    refetchInterval: navBadgePollMs,
  });
  const openSharedPlaceCases = sharedPlaceOpen?.open_count || 0;

  // Initialize real-time updates
  const { isConnected, connectionType } = useRealTimeWithFallback({
    enableWebSocket: true,
    enablePolling: true,
    pollingInterval: backgroundRefreshMs,
    queries: ['dashboard', 'orders', 'users', 'products', 'deliveries', 'translations', 'loyalty-members', 'loyalty-programs', 'loyalty-rewards', 'analytics-loyalty', 'salesAgents', 'outlets', 'visits', 'salesExceptions', 'salesPlanVsFact', 'agentMetrics', 'agentsMetrics'],
    onConnect: () => console.log('Real-time updates connected'),
    onDisconnect: () => console.log('Real-time updates disconnected'),
    onError: (error) => console.error('Real-time updates error:', error)
  });

  const openDriverReports = useCallback((event) => {
    // Not the item's own click: that one navigates to the plain /users.
    event.stopPropagation();
    navigate('/users?tab=driver-reports');
    if (responsive.shouldUseDrawerNavigation) {
      setMobileDrawerVisible(false);
    }
  }, [navigate, responsive.shouldUseDrawerNavigation]);

  // Menu configuration
  const menuItems = [
    {
      key: '/dashboard',
      icon: <DashboardOutlined />,
      label: t('ui.nav.dashboard')
    },
    {
      key: '/users',
      icon: <UserOutlined />,
      // The badge opens the Driver reports tab itself; the item (key /users) still opens the List.
      label: canReviewSharedPlaces ? (
        <Space size={6}>
          {t('ui.nav.users')}
          <Badge
            count={openSharedPlaceCases}
            size="small"
            style={{ cursor: 'pointer' }}
            onClick={openDriverReports}
          />
        </Space>
      ) : t('ui.nav.users')
    },
    // Top level, next to Users: the layout has no Customers group (spec §9.1).
    ...(canManageLapsedCustomers ? [{
      key: '/lapsed-customers',
      icon: <ClockCircleOutlined />,
      label: (
        <Space size={6}>
          {t('ui.nav.lapsed_customers', 'Lapsed customers')}
          <Badge count={lapsedFollowUps} size="small" />
        </Space>
      ),
    }] : []),
    ...(canManageLapsedCustomers ? [{
      key: '/onboarding-reminders',
      icon: <UserAddOutlined />,
      label: t('ui.nav.onboarding_reminders', 'Unfinished sign-ups'),
    }] : []),
    {
      key: '/orders',
      icon: <ShoppingCartOutlined />,
      label: t('ui.nav.orders')
    },
    {
      key: '/subscriptions',
      icon: <SyncOutlined />,
      label: t('ui.nav.subscriptions', 'Subscriptions')
    },
    {
      key: '/corporate-contracts',
      icon: <BankOutlined />,
      label: t('ui.nav.corporate_contracts', 'Corporate Contracts')
    },
    {
      key: '/products',
      icon: <ProductOutlined />,
      label: t('ui.nav.products')
    },
    ...(canViewPriceChanges ? [{
      key: '/price-changes',
      icon: <RiseOutlined />,
      label: t('ui.nav.price_changes', 'Price changes')
    }] : []),
    {
      key: '/marking-codes',
      icon: <BarcodeOutlined />,
      label: t('ui.nav.marking_codes', 'Marking Codes')
    },
    {
      key: '/product-categories',
      icon: <TagsOutlined />,
      label: t('ui.nav.categories')
    },
    {
      key: '/tryouts',
      icon: <TruckOutlined />,
      label: t('ui.nav.tryouts', 'Try-outs')
    },
    {
      key: '/delivery',
      icon: <TruckOutlined />,
      label: t('ui.nav.delivery'),
      children: [
        {
          key: '/delivery',
          label: t('ui.nav.deliveries')
        },
        {
          key: '/delivery/reports',
          label: t('ui.nav.delivery_reports', 'Reports')
        },
        ...(canViewEtaAccuracy ? [{
          key: '/delivery/eta-accuracy',
          label: t('ui.nav.eta_accuracy', 'Delivery time accuracy')
        }] : []),
        ...(canReviewDriverExpenses ? [{
          key: '/delivery/expenses',
          label: <>{t('ui.nav.driver_expenses', 'Driver expenses')} <Badge count={pendingDriverExpenses} size="small" /></>
        }] : []),
        {
          key: '/delivery/dispatch',
          label: t('ui.nav.dispatch', 'Dispatch')
        },
        {
          key: '/delivery-time-slots',
          label: t('ui.nav.time_slots')
        },
        {
          key: '/delivery/bottles',
          label: t('ui.nav.bottle_tracking', 'Bottle Tracking')
        },
        ...(canManageVanStock ? [{
          key: '/delivery/van-stock',
          label: <>{t('staff:van_stock_nav', 'Van stock')} <Badge count={openCases} size="small" /></>
        }] : [])
      ]
    },
    {
      key: '/loyalty',
      icon: <GiftOutlined />,
      label: t('ui.nav.loyalty'),
      children: [
        {
          key: '/loyalty/members',
          label: t('ui.nav.loyalty_members', { defaultValue: 'Members' })
        },
        {
          key: '/loyalty/programs',
          label: t('ui.nav.loyalty_programs', { defaultValue: 'Programs' })
        },
        {
          key: '/loyalty/rewards',
          label: t('ui.nav.loyalty_rewards', { defaultValue: 'Rewards' })
        }
      ]
    },
    {
      key: '/notifications',
      icon: <BellOutlined />,
      label: t('ui.nav.notifications')
    },
    {
      key: '/support-inbox',
      icon: <MessageOutlined />,
      label: t('ui.nav.support_inbox', { defaultValue: 'Support Inbox' })
    },
    {
      key: '/analytics',
      icon: <BarChartOutlined />,
      label: t('ui.nav.analytics')
    },
    {
      key: '/blog',
      icon: <FileTextOutlined />,
      label: t('ui.nav.blog')
    },
    {
      key: '/translations',
      icon: <TranslationOutlined />,
      label: t('ui.nav.translations')
    },
    {
      key: '/sales',
      icon: <ShopOutlined />,
      label: t('ui.nav.sales', 'Sales'),
      children: [
        {
          key: '/sales/agents',
          label: t('ui.nav.sales_agents', 'Sales Agents')
        },
        {
          key: '/sales/outlets',
          label: t('ui.nav.outlets', 'Outlets')
        },
        {
          key: '/sales/visits',
          label: t('ui.nav.visits', 'Visits')
        },
        ...(canManagePay ? [{
          key: '/sales/compensation',
          label: (
            <span>
              {t('ui.nav.sales_compensation', 'Compensation')}{' '}
              <Badge count={payPeriods?.pending_penalty_count || 0} size="small" />
            </span>
          )
        }] : []),
        // Everyone who is not a pay administrator proposes penalties here (§6.1, move M6).
        ...(canManagePay ? [] : [{
          key: '/sales/penalty-proposals',
          label: t('ui.nav.sales_penalty_proposals', 'Penalty proposals'),
        }]),
        ...(canReviewAgentOrders ? [{
          key: '/sales/order-approvals',
          label: (
            <Space size={6}>
              {t('ui.nav.sales_order_approvals', 'Order approvals')}
              <Badge count={pendingApprovals} size="small" />
            </Space>
          ),
        }] : []),
      ]
    },
    {
      key: '/staff',
      icon: <TeamOutlined />,
      label: t('ui.nav.staff'),
      children: [
        {
          key: '/staff/delivery-persons',
          label: t('ui.nav.delivery_persons')
        },
        {
          key: '/staff/operators',
          label: t('ui.nav.operators')
        },
        {
          key: '/staff/management',
          label: t('ui.nav.staff_management')
        },
        {
          key: '/staff/prepayments',
          label: t('ui.nav.prepayments', 'Customer Prepayments')
        }
      ]
    },
    // Settings spec 2026-12-13 §7: admins only (`can_manage_settings`, derived from the backend's manage_settings).
    ...(canManageSettings ? [{
      key: '/settings',
      icon: <SettingOutlined />,
      label: t('ui.nav.settings')
    }] : [])
  ];

  // User menu configuration
  const userMenuItems = [
    {
      key: 'profile',
      icon: <UserOutlined />,
      label: t('ui.user_menu.profile')
    },
    ...(canManageSettings ? [{
      key: 'settings',
      icon: <SettingOutlined />,
      label: t('ui.user_menu.settings'),
      onClick: () => navigate('/settings')
    }] : []),
    {
      type: 'divider'
    },
    {
      key: 'logout',
      icon: <LogoutOutlined />,
      label: t('ui.user_menu.logout'),
      onClick: handleLogout
    }
  ];

  // Event handlers
  const handleMenuClick = useCallback(({ key }) => {
    navigate(key);
    // Close mobile drawer after navigation
    if (responsive.shouldUseDrawerNavigation) {
      setMobileDrawerVisible(false);
    }
  }, [navigate, responsive.shouldUseDrawerNavigation]);

  function handleLogout() {
    // Review gaming F10: cached pay figures must not survive a user switch on a shared PC.
    queryClient.clear();
    logout();
    navigate('/login');
  }

  const toggleMobileDrawer = useCallback(() => {
    setMobileDrawerVisible(prev => !prev);
  }, []);

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed(prev => !prev);
  }, []);

  const closeMobileDrawer = useCallback(() => {
    setMobileDrawerVisible(false);
  }, []);

  // Get current page title
  const getPageTitle = useCallback(() => {
    const currentItem = menuItems.find((item) => (
      item.key === location.pathname
      || (item.children || []).some((child) => child.key === location.pathname)
    ));
    if (currentItem?.children?.length) {
      const child = currentItem.children.find((entry) => entry.key === location.pathname);
      return child?.label || currentItem.label;
    }
    return currentItem?.label || t('ui.nav.dashboard');
  }, [location.pathname, menuItems, t]);

  // Logo component
  const LogoComponent = ({ collapsed = false }) => (
    <div style={{
      height: 64,
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      borderBottom: '1px solid #e8e8e8',
      padding: '0 16px'
    }}>
      <Title
        level={collapsed ? 4 : 3}
        style={{
          margin: 0,
          color: '#1890ff',
          fontSize: collapsed ? '16px' : '20px'
        }}
      >
        {collapsed ? t('ui.app_name_short') : t('ui.app_name_full')}
      </Title>
    </div>
  );

  // Navigation menu (spec §6.1 note): a plain element, not a component defined in this render
  // body. `AdminLayout` now re-renders whenever `payPeriods` resolves (the Compensation badge),
  // and a locally-defined component type is a NEW type on every such render, which remounts
  // antd's <Menu> and collapses whatever submenu the admin just opened. The element below keeps
  // <Menu>'s own identity stable across re-renders, so only its props (the badge count) update.
  const navigationMenu = (
    <Menu
      mode="inline"
      selectedKeys={[location.pathname]}
      items={menuItems}
      onClick={handleMenuClick}
      style={{
        border: 'none',
        fontSize: '14px'
      }}
    />
  );

  return (
    <Layout style={{ minHeight: '100vh' }}>
      {/* Mobile Drawer - Only shown on mobile */}
      {responsive.shouldUseDrawerNavigation && (
        <Drawer
          title={<LogoComponent />}
          placement="left"
          onClose={closeMobileDrawer}
          open={mobileDrawerVisible}
          bodyStyle={{ padding: 0 }}
          headerStyle={{ padding: 0, border: 'none' }}
          width={280}
          className="mobile-navigation-drawer"
        >
          {navigationMenu}
        </Drawer>
      )}

      {/* Desktop/Tablet Sidebar - Only shown on larger screens */}
      {!responsive.shouldUseDrawerNavigation && (
        <Sider
          trigger={null}
          collapsible
          collapsed={sidebarCollapsed}
          className="admin-sider desktop-sider"
          width={280}
          collapsedWidth={80}
          style={{
            background: '#fff',
            borderRight: '1px solid #e8e8e8'
          }}
        >
          <LogoComponent collapsed={sidebarCollapsed} />
          {navigationMenu}
        </Sider>
      )}

      {/* Main Layout */}
      <Layout>
        {/* Header - Responsive for all devices */}
        <Header
          className={`admin-header ${responsive.shouldUseDrawerNavigation ? 'mobile-header' : 'desktop-header'}`}
          style={{
            padding: responsive.shouldUseDrawerNavigation
              ? responsive.getContainerPadding()
              : `0 ${responsive.getContainerPadding()}`,
            height: responsive.shouldUseDrawerNavigation ? 'auto' : '64px',
            minHeight: responsive.shouldUseDrawerNavigation ? '64px' : '64px',
            background: '#fff',
            borderBottom: '1px solid #e8e8e8',
            boxShadow: '0 2px 8px rgba(0, 0, 0, 0.06)',
            display: 'flex',
            alignItems: 'center'
          }}
        >
          <div style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            width: '100%'
          }}>
            {/* Left side */}
            <Space size={responsive.isMobileDevice ? 12 : 16}>
              {/* Menu button for mobile OR collapse button for desktop */}
              <Button
                type="text"
                icon={<MenuOutlined />}
                onClick={responsive.shouldUseDrawerNavigation ? toggleMobileDrawer : toggleSidebar}
                style={{
                  fontSize: '16px',
                  width: responsive.isTouchDevice ? '44px' : '40px',
                  height: responsive.isTouchDevice ? '44px' : '40px'
                }}
              />

              {/* Page Title - Always visible on desktop, conditional on mobile */}
              <Title
                level={responsive.isMobileDevice ? 4 : 3}
                style={{
                  margin: 0,
                  fontSize: responsive.getFontSize('16px', '18px', '20px'),
                  display: responsive.isMobile ? 'none' : 'block'
                }}
              >
                {getPageTitle()}
              </Title>
            </Space>

            {/* Right side - Proper UX alignment */}
            <div style={{
              display: 'flex',
              alignItems: 'center',
              gap: responsive.isMobileDevice ? '8px' : '16px',
              marginLeft: 'auto' // Ensures right alignment
            }}>
              {/* Connection Status - Desktop only */}
              {!responsive.isMobileDevice && (
                <Badge
                  status={isConnected ? 'processing' : 'default'}
                  text={connectionType || t('ui.status.offline')}
                  style={{ whiteSpace: 'nowrap' }}
                />
              )}

              {/* Language Switcher */}
              <LanguageSwitcher
                showSyncButton={!responsive.isMobileDevice}
                size={responsive.isMobileDevice ? 'small' : 'middle'}
              />

              {/* Notifications - Hidden on very small screens */}
              {!responsive.isMobile && (
                <Badge count={0} size="small">
                  <Button
                    type="text"
                    icon={<BellOutlined />}
                    style={{
                      width: responsive.isTouchDevice ? '44px' : '40px',
                      height: responsive.isTouchDevice ? '44px' : '40px',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center'
                    }}
                  />
                </Badge>
              )}

              {/* User Dropdown */}
              <Dropdown
                menu={{ items: userMenuItems }}
                placement="bottomRight"
                trigger={['click']}
              >
                <div style={{
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '8px',
                  padding: '4px 8px',
                  borderRadius: '6px',
                  transition: 'background-color 0.2s',
                  ':hover': {
                    backgroundColor: '#f5f5f5'
                  }
                }}>
                  <Avatar
                    icon={<UserOutlined />}
                    src={user?.avatar}
                    size={responsive.isMobileDevice ? 32 : 40}
                    style={{ backgroundColor: '#1890ff' }}
                  />
                  {!responsive.isMobileDevice && (
                    <div style={{
                      textAlign: 'left',
                      minWidth: '120px' // Prevents layout shift
                    }}>
                      <Text
                        strong
                        style={{
                          fontSize: '14px',
                          display: 'block',
                          lineHeight: '1.2',
                          whiteSpace: 'wrap',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          maxWidth: '120px'
                        }}
                      >
                        {user?.first_name} {user?.last_name}
                      </Text>
                      <Text
                        type="secondary"
                        style={{
                          fontSize: '12px',
                          lineHeight: '1.2',
                          whiteSpace: 'nowrap'
                        }}
                      >
                        {user?.role === 'super_admin' ? t('ui.role.super_admin') : t('ui.role.admin')}
                      </Text>
                    </div>
                  )}
                </div>
              </Dropdown>
            </div>
          </div>

          {/* Mobile page title below header - Only on very small screens */}
          {responsive.isMobile && (
            <div style={{
              position: 'absolute',
              bottom: '-32px',
              left: '50%',
              transform: 'translateX(-50%)',
              textAlign: 'center',
              width: '100%',
              padding: '8px 16px',
              background: '#fff',
              borderBottom: '1px solid #f0f0f0'
            }}>
              <Text
                strong
                style={{
                  fontSize: '16px',
                  color: '#262626'
                }}
              >
                {getPageTitle()}
              </Text>
            </div>
          )}
        </Header>

        {/* Content Area */}
        <Content
          className={`admin-content ${responsive.shouldUseDrawerNavigation ? 'mobile-content' : 'desktop-content'}`}
          style={{
            padding: responsive.getContainerPadding(),
            marginTop: responsive.isMobile ? '32px' : '0', // Account for mobile title
            minHeight: `calc(100vh - 64px - ${responsive.isMobile ? '32px' : '0px'})`,
            background: '#f5f5f5'
          }}
        >
          <div className="fade-in">
            {clientSettingsSettled ? children : (
              <div style={{ display: 'flex', justifyContent: 'center', padding: 48 }} data-testid="client-settings-loading">
                <Spin size="large" />
              </div>
            )}
          </div>
        </Content>
      </Layout>
    </Layout>
  );
};

export default AdminLayout;
