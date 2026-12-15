import React from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import { Layout } from 'antd';
import AdminLayout from './components/layout/AdminLayout';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';
import Users from './pages/Users';
import Orders from './pages/Orders';
import CorporateContracts from './pages/CorporateContracts';
import Products from './pages/Products';
import ProductCategories from './pages/ProductCategories';
import Delivery from './pages/Delivery';
import DeliveryReports from './pages/DeliveryReports';
import EtaAccuracy from './pages/EtaAccuracy';
import DriverExpenses from './pages/DriverExpenses';
import Dispatch from './pages/Dispatch';
import Tryouts from './pages/Tryouts';
import BottleTracking from './pages/BottleTracking';
import VanStock from './pages/VanStock';
import Loyalty from './pages/Loyalty';
import LoyaltyMembers from './pages/LoyaltyMembers';
import LoyaltyPrograms from './pages/LoyaltyPrograms';
import LoyaltyRewards from './pages/LoyaltyRewards';
import Notifications from './pages/Notifications';
import Analytics from './pages/Analytics';
import Translations from './pages/Translations';
import SettingsPage from './pages/settings/SettingsPage';
import Blog from './pages/Blog';
import TimeSlots from './pages/TimeSlots';
import DeliveryPersons from './pages/DeliveryPersons';
import Operators from './pages/Operators';
import SalesAgents from './pages/SalesAgents';
import Outlets from './pages/Outlets';
import Visits from './pages/Visits';
import SalesCompensation from './pages/SalesCompensation';
import PenaltyProposals from './pages/PenaltyProposals';
import SalesOrderApprovals from './pages/SalesOrderApprovals';
import LapsedCustomers from './pages/LapsedCustomers';
import OnboardingReminders from './pages/OnboardingReminders';
import PriceChanges from './pages/PriceChanges';
import StaffManagement from './pages/StaffManagement';
import Prepayments from './pages/Prepayments';
import MarkingCodeOperations from './pages/MarkingCodeOperations';
import SupportInbox from './pages/SupportInbox';
import Subscriptions from './pages/Subscriptions';
import { useAuthStore } from './stores/authStore';
import ProtectedRoute from './components/common/ProtectedRoute';
import PermissionGuard from './components/common/PermissionGuard';

function App() {
  const { isAuthenticated } = useAuthStore();

  return (
    <Layout className="admin-layout">
      <Routes>
        <Route
          path="/login"
          element={!isAuthenticated ? <Login /> : <Navigate to="/dashboard" />}
        />
        <Route
          path="/*"
          element={(
            <ProtectedRoute>
              <AdminLayout>
                <Routes>
                  <Route path="/" element={<Navigate to="/dashboard" />} />
                  <Route path="/dashboard" element={<Dashboard />} />
                  <Route path="/users" element={<Users />} />
                  {/* Reorder-reminders spec §9.1: admins and managers (`can_manage_lapsed_customers`).
                      The path is the one the morning digest's link names (digest.WORKLIST_PATH). */}
                  <Route
                    path="/lapsed-customers"
                    element={(
                      <PermissionGuard permission="can_manage_lapsed_customers" fallback={<Navigate to="/dashboard" replace />}>
                        <LapsedCustomers />
                      </PermissionGuard>
                    )}
                  />
                  <Route
                    path="/onboarding-reminders"
                    element={(
                      <PermissionGuard permission="can_manage_lapsed_customers" fallback={<Navigate to="/dashboard" replace />}>
                        <OnboardingReminders />
                      </PermissionGuard>
                    )}
                  />
                  <Route path="/orders" element={<Orders />} />
                  <Route path="/subscriptions" element={<Subscriptions />} />
                  <Route path="/corporate-contracts" element={<CorporateContracts />} />
                  <Route path="/products" element={<Products />} />
                  <Route
                    path="/price-changes"
                    element={(
                      <PermissionGuard permission="can_view_price_changes" fallback={<Navigate to="/dashboard" replace />}>
                        <PriceChanges />
                      </PermissionGuard>
                    )}
                  />
                  <Route path="/product-categories" element={<ProductCategories />} />
                  <Route path="/delivery" element={<Delivery />} />
                  <Route path="/delivery/reports" element={<DeliveryReports />} />
                  {/* Honest-ETA Phase 2 (R16): admins and managers (`can_view_eta_accuracy`). */}
                  <Route
                    path="/delivery/eta-accuracy"
                    element={(
                      <PermissionGuard permission="can_view_eta_accuracy" fallback={<Navigate to="/dashboard" replace />}>
                        <EtaAccuracy />
                      </PermissionGuard>
                    )}
                  />
                  {/* Driver cash expenses (spec 2026-11-17 §6.8): the review permission the backend routes use. */}
                  <Route
                    path="/delivery/expenses"
                    element={(
                      <PermissionGuard permission="can_review_driver_expenses" fallback={<Navigate to="/dashboard" replace />}>
                        <DriverExpenses />
                      </PermissionGuard>
                    )}
                  />
                  <Route path="/delivery/dispatch" element={<Dispatch />} />
                  <Route path="/tryouts" element={<Tryouts />} />
                  <Route path="/delivery/bottles" element={<BottleTracking />} />
                  {/* Van stock (spec 2026-11-18 §6.23): admins and managers (`can_manage_van_stock`). The Slack alerts
                      link here with ?case=, ?count= or ?transfer= (services/van_stock/alerts.py); the page reads them. */}
                  <Route
                    path="/delivery/van-stock"
                    element={(
                      <PermissionGuard permission="can_manage_van_stock" fallback={<Navigate to="/dashboard" replace />}>
                        <VanStock />
                      </PermissionGuard>
                    )}
                  />
                  <Route path="/delivery-time-slots" element={<TimeSlots />} />
                  <Route path="/loyalty" element={<Loyalty />} />
                  <Route path="/loyalty/members" element={<LoyaltyMembers />} />
                  <Route path="/loyalty/programs" element={<LoyaltyPrograms />} />
                  <Route path="/loyalty/rewards" element={<LoyaltyRewards />} />
                  <Route path="/loyalty-programs" element={<Navigate to="/loyalty/programs" replace />} />
                  <Route path="/notifications" element={<Notifications />} />
                  <Route path="/support-inbox" element={<SupportInbox />} />
                  <Route path="/analytics" element={<Analytics />} />
                  <Route path="/blog" element={<Blog />} />
                  <Route path="/translations" element={<Translations />} />
                  {/* Settings spec 2026-12-13 §7: admins only (`can_manage_settings`). */}
                  <Route
                    path="/settings"
                    element={(
                      <PermissionGuard permission="can_manage_settings" fallback={<Navigate to="/dashboard" replace />}>
                        <SettingsPage />
                      </PermissionGuard>
                    )}
                  />
                  {/* D24: the sales module lives under /sales from phase 3. The old paths stay as
                      replace-redirects so a bookmark, a browser history entry or a link in an old
                      email still lands, and Back does not bounce forward again. */}
                  <Route path="/sales" element={<Navigate to="/sales/outlets" replace />} />
                  <Route path="/sales/agents" element={<SalesAgents />} />
                  <Route path="/sales/outlets" element={<Outlets />} />
                  <Route path="/sales/visits" element={<Visits />} />
                  {/* §6.1: admins only (C13). Anyone else lands on the manager's proposals page
                      (Task 13), with `replace` so Back does not bounce into the guard again. */}
                  <Route path="/sales/compensation" element={<PermissionGuard permission="can_manage_sales_pay" fallback={<Navigate to="/sales/penalty-proposals" replace />}><SalesCompensation /></PermissionGuard>} />
                  {/* The manager's proposals page. It sends an administrator on to Compensation's
                      Penalties tab itself, so no guard is needed here (§6.1). */}
                  <Route path="/sales/penalty-proposals" element={<PenaltyProposals />} />
                  <Route
                    path="/sales/order-approvals"
                    element={(
                      <PermissionGuard permission="can_review_agent_orders" fallback={<Navigate to="/dashboard" replace />}>
                        <SalesOrderApprovals />
                      </PermissionGuard>
                    )}
                  />
                  <Route path="/outlets" element={<Navigate to="/sales/outlets" replace />} />
                  <Route path="/staff/delivery-persons" element={<DeliveryPersons />} />
                  <Route path="/staff/operators" element={<Operators />} />
                  <Route path="/staff/sales-agents" element={<Navigate to="/sales/agents" replace />} />
                  <Route path="/staff/management" element={<StaffManagement />} />
                  <Route path="/staff/prepayments" element={<Prepayments />} />
                  <Route path="/marking-codes" element={<MarkingCodeOperations />} />
                </Routes>
              </AdminLayout>
            </ProtectedRoute>
          )}
        />
      </Routes>
    </Layout>
  );
}

export default App;
