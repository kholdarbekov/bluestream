import adminService from '../../services/adminService';
import api from '../../services/api';

// Every coded refusal of a product save the Products page words itself (spec 2026-11-18 §6.23).
const PRODUCT_SAVE_HANDLED = [
  'TRIP_UNIT_ON_RETURNABLE',
  'TRIP_UNIT_SETTING_BLOCKED',
  'PRODUCT_STOCK_NOT_ZERO',
  'PRODUCT_NAMED_BY_REWARD',
  'PRODUCT_STOCK_MANAGED_BY_VAN_STOCK',
  'PRODUCT_ACCESSORY_TRYOUT',
  'PRODUCT_ACCESSORY_RETURNABLE',
  'PRODUCT_COUNTED_TWICE',
  'PRODUCT_FACT_CHANGE_BLOCKED',
];

// Mock the API
vi.mock('../../services/api', () => ({
  __esModule: true,
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn()
  },
  getCookie: vi.fn()
}));

describe('AdminService', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe('getDashboardData', () => {
    it('fetches dashboard data successfully', async () => {
      const mockData = {
        total_revenue: 100000,
        total_orders: 500,
        total_customers: 200
      };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getDashboardData();

      expect(api.get).toHaveBeenCalledWith('/admin/dashboard', { params: {} });
      expect(result).toEqual(mockData);
    });

    it('handles API errors', async () => {
      api.get.mockRejectedValue(new Error('Network error'));

      await expect(adminService.getDashboardData()).rejects.toThrow('Network error');
    });
  });

  describe('getUsers', () => {
    it('fetches users with default parameters', async () => {
      const mockData = {
        users: [
          { id: 1, name: 'John Doe', email: 'john@example.com' }
        ],
        pagination: { total: 1, page: 1, per_page: 20 }
      };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getUsers();

      expect(api.get).toHaveBeenCalledWith('/admin/users', { params: {} });
      expect(result).toEqual(mockData);
    });

    it('fetches users with custom parameters', async () => {
      const params = { page: 2, per_page: 10, search: 'john' };
      const mockData = { users: [], pagination: { total: 0, page: 2, per_page: 10 } };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getUsers(params);

      expect(api.get).toHaveBeenCalledWith('/admin/users', { params });
      expect(result).toEqual(mockData);
    });
  });

  describe('getUserPaymentMethods', () => {
    it('fetches admin user payment methods', async () => {
      const mockData = {
        data: {
          available_methods: [{ method: 'payme' }],
          payment_restrictions: { cod_restricted: true }
        }
      };
      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getUserPaymentMethods(42);

      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods');
      expect(result).toEqual(mockData);
    });

    it('asks the menu for the basket as the `items` query, product_id:quantity pairs (spec 2026-11-18 §6.4)', async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [{ method: 'cash' }], basket_restricted: true } } });

      await adminService.getUserPaymentMethods(42, { items: [{ product_id: 5, quantity: 2 }, { product_id: 3, quantity: 1 }] });

      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods', { params: { items: '5:2,3:1' } });
    });

    it('asks with no basket while no line is complete', async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [] } } });

      await adminService.getUserPaymentMethods(42, { items: [] });

      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods');
    });

    it('asks the menu at the chosen delivery address, with the basket', async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [] } } });
      await adminService.getUserPaymentMethods(42, { deliveryAddressId: 9, items: [{ product_id: 5, quantity: 2 }] });
      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods', { params: { delivery_address_id: 9, items: '5:2' } });
    });

    it('asks at the address with no basket while no line is complete', async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [] } } });
      await adminService.getUserPaymentMethods(42, { deliveryAddressId: 9, items: [] });
      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods', { params: { delivery_address_id: 9 } });
    });
  });

  describe('getCustomerSubscriptionPaymentMethods', () => {
    it("asks the admin route for the CUSTOMER's subscription menu at the address", async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [{ method: 'business_account' }] } } });

      const result = await adminService.getCustomerSubscriptionPaymentMethods(42, 9);

      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods', {
        params: { context: 'subscription', delivery_address_id: 9 },
      });
      expect(result).toEqual([{ method: 'business_account' }]);
    });

    it('asks without an address while none is chosen', async () => {
      api.get.mockResolvedValue({ data: { data: { available_methods: [] } } });

      await adminService.getCustomerSubscriptionPaymentMethods(42, undefined);

      expect(api.get).toHaveBeenCalledWith('/admin/users/42/payment-methods', { params: { context: 'subscription' } });
    });
  });

  describe('getSubscriptionTimeSlots', () => {
    it('asks the slots a recurring delivery may use on that weekday for that frequency', async () => {
      api.get.mockResolvedValue({ data: { weekday: 'any', time_slots: [{ id: 1 }] } });

      const result = await adminService.getSubscriptionTimeSlots({ weekday: 'any', frequency: 'monthly' });

      expect(api.get).toHaveBeenCalledWith('/delivery/time-slots', { params: { weekday: 'any', frequency: 'monthly' } });
      expect(result).toEqual([{ id: 1 }]);
    });
  });

  describe('getDeliveryWeekdays', () => {
    it('reads the delivery days the backend publishes with the slot list', async () => {
      api.get.mockResolvedValue({ data: { weekday: 'any', time_slots: [], delivery_weekdays: [0, 1, 2, 3, 4] } });

      const result = await adminService.getDeliveryWeekdays();

      expect(api.get).toHaveBeenCalledWith('/delivery/time-slots', { params: { weekday: 'any' } });
      expect(result).toEqual([0, 1, 2, 3, 4]);
    });
  });

  describe('user notification settings', () => {
    it('fetches user notification settings', async () => {
      const mockData = {
        data: {
          notification_settings: {
            delivery_telegram_status_updates_enabled: true
          }
        }
      };
      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getUserNotificationSettings(15);

      expect(api.get).toHaveBeenCalledWith('/admin/users/15/notification-settings');
      expect(result).toEqual(mockData);
    });

    it('updates user notification settings', async () => {
      const payload = {
        delivery_telegram_status_updates_enabled: false,
        reason: 'Customer requested via phone'
      };
      const mockData = { message: 'ok' };
      api.put.mockResolvedValue({ data: mockData });

      const result = await adminService.updateUserNotificationSettings(15, payload);

      expect(api.put).toHaveBeenCalledWith('/admin/users/15/notification-settings', payload);
      expect(result).toEqual(mockData);
    });
  });

  describe('Click fiscalization operations', () => {
    it('retries payment fiscalization from admin orders', async () => {
      const mockData = { success: true, data: { fiscalization: { status: 'processing' } } };
      api.post.mockResolvedValue({ data: mockData });

      const result = await adminService.retryPaymentFiscalization(91);

      expect(api.post).toHaveBeenCalledWith('/admin/payments/91/fiscalization/retry');
      expect(result).toEqual(mockData);
    });

    it('loads product marking-code inventory', async () => {
      const mockData = { success: true, data: { items: [], total: 0 } };
      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.listProductMarkingCodes(44, { page: 2, status: 'available' });

      expect(api.get).toHaveBeenCalledWith('/admin/products/44/marking-codes', {
        params: { page: 2, status: 'available' },
      });
      expect(result).toEqual(mockData);
    });

    it('creates product marking codes', async () => {
      const payload = { codes: ['CODE-1', 'CODE-2'], notes: 'manual seed' };
      const mockData = { success: true, data: { created: 2 } };
      api.post.mockResolvedValue({ data: mockData });

      const result = await adminService.createProductMarkingCodes(44, payload);

      expect(api.post).toHaveBeenCalledWith('/admin/products/44/marking-codes', payload);
      expect(result).toEqual(mockData);
    });

    it('updates one product marking code', async () => {
      const payload = { status: 'archived', notes: 'used externally' };
      const mockData = { success: true, data: { marking_code: { id: 9 } } };
      api.put.mockResolvedValue({ data: mockData });

      const result = await adminService.updateProductMarkingCode(44, 9, payload);

      expect(api.put).toHaveBeenCalledWith('/admin/products/44/marking-codes/9', payload);
      expect(result).toEqual(mockData);
    });
  });

  describe('notification collections', () => {
    it('normalizes notification campaigns for the notifications page', async () => {
      api.get.mockResolvedValue({
        data: {
          success: true,
          data: {
            items: [
              {
                id: 4,
                name: 'Weekend retention push',
                channel: 'sms',
                status: 'scheduled',
                recipient_count: '12',
                sent_count: '0'
              }
            ]
          },
          meta: {
            total: 1,
            page: 1,
            per_page: 20,
            pages: 1,
            has_next: false,
            has_prev: false
          }
        }
      });

      const result = await adminService.getNotificationCampaigns({
        page: 1,
        per_page: 20,
        channel: 'telegram'
      });

      expect(api.get).toHaveBeenCalledWith('/admin/notification-campaigns', {
        params: { page: 1, per_page: 20, channel: 'telegram' }
      });
      expect(result).toEqual({
        campaigns: [
          {
            id: 4,
            name: 'Weekend retention push',
            channel: 'sms',
            category: 'general',
            status: 'scheduled',
            recipient_count: 12,
            sent_count: 0,
            delivered_count: 0,
            failed_count: 0,
            pending_count: 0,
            specific_user_ids: [],
            recipient_ids_snapshot: [],
            summary: {
              total: 0,
              sent: 0,
              delivered: 0,
              failed: 0,
              pending: 0,
              delivery_rate: 0
            },
            recent_notifications: []
          }
        ],
        pagination: {
          total: 1,
          page: 1,
          per_page: 20,
          pages: 1,
          has_next: false,
          has_prev: false
        }
      });
    });

    it('normalizes notification templates for the notifications page', async () => {
      api.get.mockResolvedValue({
        data: {
          success: true,
          data: {
            items: [
              {
                id: 8,
                name: 'Delivery reminder',
                channel: 'push',
                notification_type: 'delivery_update',
                subject: 'Driver is nearby'
              }
            ]
          },
          meta: {
            total: 1,
            page: 1,
            per_page: 20
          }
        }
      });

      const result = await adminService.getNotificationTemplates({ page: 1, per_page: 20 });

      expect(api.get).toHaveBeenCalledWith('/admin/notification-templates', {
        params: { page: 1, per_page: 20 }
      });
      expect(result).toEqual({
        templates: [
          {
            id: 8,
            name: 'Delivery reminder',
            channel: 'push',
            notification_type: 'delivery_update',
            subject: 'Driver is nearby',
            category: 'delivery',
            description: 'Driver is nearby',
            usage_count: 0,
            translations: {}
          }
        ],
        pagination: {
          total: 1,
          page: 1,
          per_page: 20,
          pages: 1,
          has_next: false,
          has_prev: false
        }
      });
    });

    it('loads notification campaign detail', async () => {
      api.get.mockResolvedValue({
        data: {
          data: {
            campaign: {
              id: 12,
              name: 'Spring sale',
              notification_type: 'promotional',
              channel: 'telegram',
              summary: { sent: 10, failed: 1 }
            }
          }
        }
      });

      const result = await adminService.getNotificationCampaign(12);

      expect(api.get).toHaveBeenCalledWith('/admin/notification-campaigns/12');
      expect(result).toEqual({
        id: 12,
        name: 'Spring sale',
        notification_type: 'promotional',
        channel: 'telegram',
        category: 'promotion',
        sent_count: 10,
        delivered_count: 0,
        failed_count: 1,
        pending_count: 0,
        recipient_count: 0,
        specific_user_ids: [],
        recipient_ids_snapshot: [],
        summary: {
          total: 0,
          sent: 10,
          delivered: 0,
          failed: 1,
          pending: 0,
          delivery_rate: 0
        },
        recent_notifications: []
      });
    });

    it('loads notification template channels metadata', async () => {
      api.get.mockResolvedValue({
        data: {
          data: {
            channels: [
              { value: 'email', label: 'Email' },
              { value: 'telegram', label: 'Telegram' }
            ]
          }
        }
      });

      const result = await adminService.getNotificationTemplateChannels();

      expect(api.get).toHaveBeenCalledWith('/admin/notification-templates/channels');
      expect(result).toEqual([
        { value: 'email', label: 'Email' },
        { value: 'telegram', label: 'Telegram' }
      ]);
    });
  });

  describe('updateUserStatus', () => {
    it('updates user status successfully', async () => {
      const mockResponse = { message: 'User status updated' };
      api.put.mockResolvedValue({ data: mockResponse });

      const result = await adminService.updateUserStatus(1, 'inactive', 'Account suspended');

      // A driver holding van stock (STAFF_DRIVER_HOLDS_STOCK) and the only active admin (LAST_ADMIN) are refused;
      // the Users page words every code named here itself.
      expect(api.put).toHaveBeenCalledWith('/admin/users/1/status', {
        status: 'inactive',
        reason: 'Account suspended'
      }, { handledErrorCodes: [
          'STAFF_DRIVER_HOLDS_STOCK', 'LAST_ADMIN', 'STAFF_FORMER', 'STAFF_ROLE_NEEDS_REMOVAL', 'STAFF_RETURN_REFUSED',
        ] });
      expect(result).toEqual(mockResponse);
    });

    it('updates user profile successfully', async () => {
      const mockResponse = { message: 'User updated' };
      const payload = {
        first_name: 'Acme',
        phone: '+998901234567',
        user_type: 'entity',
        company_name: 'Acme Water'
      };
      api.put.mockResolvedValue({ data: mockResponse });

      const result = await adminService.updateUser(1, payload);

      expect(api.put).toHaveBeenCalledWith('/admin/users/1', payload, { handledErrorCodes: ['USER_TYPE_CONTRACT_CONFLICT'] });
      expect(result).toEqual(mockResponse);
    });
  });

  describe('getOrders', () => {
    it('fetches orders successfully', async () => {
      const mockData = {
        orders: [
          { id: 1, order_number: 'ORD-001', total_amount: 100.50 }
        ],
        pagination: { total: 1, page: 1, per_page: 20 }
      };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getOrders();

      expect(api.get).toHaveBeenCalledWith('/admin/orders', { params: {} });
      expect(result).toEqual(mockData);
    });
  });

  describe('corporate contracts', () => {
    it('fetches corporate contracts successfully', async () => {
      const mockData = {
        data: {
          items: [{ id: 1, contract_number: 'CTR-001' }]
        }
      };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getCorporateContracts({ page: 1, per_page: 20 });

      expect(api.get).toHaveBeenCalledWith('/admin/corporate/contracts', {
        params: { page: 1, per_page: 20 }
      });
      expect(result).toEqual(mockData);
    });

    it('updates contract prices successfully', async () => {
      const prices = [{ product_id: 1, unit_price: 12000 }];
      const mockResponse = { message: 'ok' };

      api.put.mockResolvedValue({ data: mockResponse });

      const result = await adminService.updateCorporateContractPrices(7, prices);

      // The page words CONTRACT_BANK_PRICE_CASH_ONLY itself and points at the row, so api.js stays silent for it.
      expect(api.put).toHaveBeenCalledWith(
        '/admin/corporate/contracts/7/prices',
        { prices },
        { handledErrorCodes: ['CONTRACT_BANK_PRICE_CASH_ONLY'] },
      );
      expect(result).toEqual(mockResponse);
    });

    it('previews contract overlaps successfully', async () => {
      const payload = { user_id: 1, prices: [{ product_id: 2, is_active: true }] };
      const mockResponse = { data: { preview: { has_conflicts: false } } };

      api.post.mockResolvedValue({ data: mockResponse });

      const result = await adminService.previewCorporateContractOverlaps(payload);

      expect(api.post).toHaveBeenCalledWith('/admin/corporate/contracts/overlap-preview', payload);
      expect(result).toEqual(mockResponse);
    });

    it('submits corporate topup successfully', async () => {
      const payload = { units: 10, amount: 100000, transfer_ref: 'BANK-1' };
      const mockResponse = { message: 'topup created' };

      api.post.mockResolvedValue({ data: mockResponse });

      const result = await adminService.topupCorporateContract(4, payload);

      expect(api.post).toHaveBeenCalledWith('/admin/corporate/contracts/4/prepayments/topup', payload);
      expect(result).toEqual(mockResponse);
    });

    it('a contract update names the refusals the Contracts page words itself', async () => {
      api.put.mockResolvedValue({ data: { data: { contract: { id: 7 } } } });
      await adminService.updateCorporateContract(7, { name: 'Office' });
      expect(api.put).toHaveBeenCalledWith('/admin/corporate/contracts/7', { name: 'Office' }, {
        handledErrorCodes: ['CONTRACT_CONTACT_LOCKED', 'CONTRACT_NUMBER_LOCKED', 'CONTRACT_LEGAL_INVALID'],
      });
    });

    it('the end preview sends the status and activity the save would store', async () => {
      api.get.mockResolvedValue({ data: { data: { ends: true } } });
      const result = await adminService.getCorporateContractEndPreview(7, { status: 'terminated', is_active: true });
      expect(api.get).toHaveBeenCalledWith('/admin/corporate/contracts/7/end-preview', {
        params: { status: 'terminated', is_active: true },
        callerShowsFailure: true, // the page's own message is the only one
      });
      expect(result).toEqual({ data: { ends: true } });
    });
  });

  describe('updateOrderStatus', () => {
    it('updates order status successfully, with no reason unless one is given', async () => {
      const mockResponse = { message: 'Order status updated' };
      api.put.mockResolvedValue({ data: mockResponse });

      const result = await adminService.updateOrderStatus(1, 'shipped', 'Package shipped via FedEx');

      expect(api.put).toHaveBeenCalledWith('/admin/orders/1/status', {
        status: 'shipped',
        notes: 'Package shipped via FedEx'
      }, { handledErrorCodes: undefined });
      expect(api.put.mock.calls[0][1]).not.toHaveProperty('reason');
      expect(result).toEqual(mockResponse);
    });

    it('sends the internal reason apart from the notes, and hands api.js the codes its caller explains', async () => {
      const envelope = { success: true, message: 'Order status updated' };
      api.put.mockResolvedValue({ data: envelope });
      const handledErrorCodes = ['ORDER_AWAITING_NEW_DATE', 'ADMIN_REASON_REQUIRED', 'ADMIN_REASON_TOO_LONG'];

      const result = await adminService.updateOrderStatus(9, 'cancelled', undefined, {
        reason: 'Customer moved away',
        handledErrorCodes
      });

      const [url, body, config] = api.put.mock.calls[0];
      expect(url).toBe('/admin/orders/9/status');
      // What axios serialises: the undefined `notes` is dropped, so the customer gets no note.
      expect(JSON.parse(JSON.stringify(body))).toStrictEqual({ status: 'cancelled', reason: 'Customer moved away' });
      expect(config).toStrictEqual({ handledErrorCodes });
      expect(result).toEqual(envelope);
    });

    it('sends override_missing_units only for "Mark delivered anyway" (spec 2026-11-18 §6.14)', async () => {
      api.put.mockResolvedValue({ data: { success: true } });

      await adminService.updateOrderStatus(9, 'delivered', '', { override_missing_units: true });
      await adminService.updateOrderStatus(9, 'delivered', '', { override_missing_units: false });

      expect(api.put.mock.calls[0][1]).toStrictEqual({ status: 'delivered', notes: '', override_missing_units: true });
      expect(api.put.mock.calls[1][1]).toStrictEqual({ status: 'delivered', notes: '' });
    });
  });

  describe('getProducts', () => {
    it('fetches products successfully', async () => {
      const mockData = {
        products: [
          { id: 1, name: 'Water Bottle', price: 25.99, stock_quantity: 100 }
        ],
        pagination: { total: 1, page: 1, per_page: 20 }
      };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getProducts();

      expect(api.get).toHaveBeenCalledWith('/admin/products', { params: {} });
      expect(result).toEqual(mockData);
    });
  });

  describe('createProduct', () => {
    it('creates product successfully', async () => {
      const productData = {
        name: 'New Water Bottle',
        price: 29.99,
        stock_quantity: 50,
        category: 'water_bottles'
      };
      const mockResponse = { id: 1, ...productData };

      api.post.mockResolvedValue({ data: mockResponse });

      const result = await adminService.createProduct(productData);

      // The Products page explains the bottle-trip setting's and the accessory rules' refusals itself, so api.js must
      // not toast them.
      expect(api.post).toHaveBeenCalledWith('/admin/products', productData, {
        handledErrorCodes: PRODUCT_SAVE_HANDLED,
      });
      expect(result).toEqual(mockResponse);
    });
  });

  describe('updateProduct', () => {
    it('updates product successfully', async () => {
      const productData = { name: 'Updated Water Bottle', price: 35.99 };
      const mockResponse = { id: 1, ...productData };

      api.put.mockResolvedValue({ data: mockResponse });

      const result = await adminService.updateProduct(1, productData);

      expect(api.put).toHaveBeenCalledWith('/admin/products/1', productData, {
        handledErrorCodes: PRODUCT_SAVE_HANDLED,
      });
      expect(result).toEqual(mockResponse);
    });
  });

  describe('deleteProduct', () => {
    it('deletes product successfully', async () => {
      const mockResponse = { message: 'Product deleted successfully' };

      api.delete.mockResolvedValue({ data: mockResponse });

      const result = await adminService.deleteProduct(1);

      expect(api.delete).toHaveBeenCalledWith('/admin/products/1');
      expect(result).toEqual(mockResponse);
    });
  });

  describe('Lapsed customers worklist', () => {
    it('reads the summary and a page of rows with only the filters that are set', async () => {
      api.get.mockResolvedValueOnce({ data: { success: true, data: { counts: { follow_up: 2, reminding: 1 } } } })
        .mockResolvedValueOnce({ data: { success: true, data: { items: [], meta: { total: 0 } } } })
        .mockResolvedValueOnce({ data: { success: true, data: { items: [], meta: { total: 0 } } } });

      const summary = await adminService.getReorderReminderSummary();
      const page = await adminService.listReorderReminderEpisodes({ tab: 'follow_up', flag: null, search: '', page: 2, perPage: 20 });
      await adminService.listReorderReminderEpisodes({ tab: 'resolved', flag: 'stuck_order', search: 'Dilshod', page: 3, perPage: 50 });

      expect(api.get).toHaveBeenNthCalledWith(1, '/admin/reorder-reminders/summary');
      expect(api.get).toHaveBeenNthCalledWith(2, '/admin/reorder-reminders/episodes', {
        params: { tab: 'follow_up', page: 2, per_page: 20 },
      });
      expect(api.get).toHaveBeenNthCalledWith(3, '/admin/reorder-reminders/episodes', {
        params: { tab: 'resolved', page: 3, per_page: 50, flag: 'stuck_order', search: 'Dilshod' },
      });
      expect(summary).toEqual({ counts: { follow_up: 2, reminding: 1 } });
      expect(page).toEqual({ items: [], meta: { total: 0 } });
    });

    it('posts the outcome, with the note only when one was typed', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: { episode: { episode_id: 5 } } } });

      const saved = await adminService.resolveReorderReminderEpisode(5, { outcome: 'away', note: '' });
      await adminService.resolveReorderReminderEpisode(5, { outcome: 'moved', note: 'Samarkand' });

      const [firstUrl, firstBody] = api.post.mock.calls[0];
      const [secondUrl, secondBody] = api.post.mock.calls[1];
      expect(firstUrl).toBe('/admin/reorder-reminders/episodes/5/resolve');
      expect(firstBody).toEqual({ outcome: 'away' });
      expect(Object.keys(firstBody)).toEqual(['outcome']);
      expect(secondUrl).toBe('/admin/reorder-reminders/episodes/5/resolve');
      expect(secondBody).toEqual({ outcome: 'moved', note: 'Samarkand' });
      expect(saved).toEqual({ episode: { episode_id: 5 } });
    });

    it('passes the caller\'s handled refusal codes to api.js, and none when the caller names none', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: {} } });

      await adminService.resolveReorderReminderEpisode(7, { outcome: 'other', handledErrorCodes: ['SOME_CODE'] });
      await adminService.resolveReorderReminderEpisode(8, { outcome: 'other' });

      expect(api.post.mock.calls[0][2]).toEqual({ handledErrorCodes: ['SOME_CODE'] });
      expect(api.post.mock.calls[1][2]).toEqual({ handledErrorCodes: undefined });
    });
  });

  describe('getAnalytics', () => {
    it('fetches analytics data successfully', async () => {
      api.get
        .mockResolvedValueOnce({
          data: {
            dashboard: {
              revenue: { total_revenue: 150000, growth_rate: 15.5, average_order_value: 125 },
              orders: { total_orders: 1200, completion_rate: 92 },
              customers: { active_customers: 800, repeat_rate: 34 },
              delivery: { success_rate: 96 },
              growth: {
                daily_revenue: [{ date: '2026-02-01', revenue: 5000 }],
                daily_orders: [{ date: '2026-02-01', count: 40 }]
              }
            }
          }
        })
        .mockResolvedValueOnce({
          data: {
            product_analytics: [
              { product_id: 1, product_name: 'Water', revenue: 80000, quantity_sold: 120, order_count: 80 }
            ]
          }
        })
        .mockResolvedValueOnce({
          data: {
            customer_analytics: {
              acquisition: { total_new_customers: 40 },
              retention: { current_period_customers: 120, retained_customers: 75 },
              churn: { churned_customers: 15, total_customers: 200, active_customers: 185 }
            }
          }
        });

      const result = await adminService.getAnalytics({ timeframe: '30d' });

      expect(api.get).toHaveBeenNthCalledWith(1, '/analytics/dashboard', {
        params: { period: 'month' }
      });
      expect(api.get).toHaveBeenNthCalledWith(2, '/analytics/products', {
        params: { period: 'month' }
      });
      expect(api.get).toHaveBeenNthCalledWith(3, '/analytics/customers', {
        params: { period: 'month' }
      });
      expect(result).toMatchObject({
        total_revenue: 150000,
        total_orders: 1200,
        active_customers: 800,
        growth_rate: 15.5,
        top_products: [{ id: 1, name: 'Water', sales: 80000 }]
      });
      // D17: the JS no longer derives at-risk or inactive figures; the reminder service publishes them.
      // The payload above still carries `churn` (the backend keeps publishing it): it is ignored.
      expect(result.customer_segments).toEqual({ new: 40, active: 120, loyal: 75 });
      expect(Object.keys(result.customer_segments)).toEqual(['new', 'active', 'loyal']);
    });
  });

  describe('analytics detail methods', () => {
    it('normalizes sales trends from analytics endpoints', async () => {
      api.get
        .mockResolvedValueOnce({
          data: {
            revenue_analytics: {
              total_revenue: 250000,
              average_order_value: 125,
              trend: [{ date: '2026-02-01', revenue: 8000, orders: 64 }]
            }
          }
        })
        .mockResolvedValueOnce({
          data: {
            conversion_funnel: {
              conversion_rates: { overall: 8.5 }
            }
          }
        });

      const result = await adminService.getSalesTrends({ timeframe: '7d' });

      expect(api.get).toHaveBeenNthCalledWith(1, '/analytics/revenue', {
        params: { period: 'week', granularity: 'daily' }
      });
      expect(api.get).toHaveBeenNthCalledWith(2, '/analytics/conversion-funnel', {
        params: { period: 'week' }
      });
      expect(result).toMatchObject({
        monthly_revenue: 250000,
        monthly_orders: 64,
        avg_order_value: 125,
        conversion_rate: 8.5
      });
    });

    it('normalizes churn predictions for the analytics page', async () => {
      api.get.mockResolvedValue({
        data: {
          predictions: {
            churn_rate: 12.4,
            at_risk_count: 18,
            high_risk_count: 6,
            customers: [{ id: 4, customer_name: 'Jane Doe', risk_score: 88.5, total_spent: 120000 }]
          }
        }
      });

      const result = await adminService.getChurnPrediction({ timeframe: '30d' });

      expect(api.get).toHaveBeenCalledWith('/analytics/predictions', {
        params: { period: 'month', type: 'churn' }
      });
      expect(result).toMatchObject({
        churn_rate: 12.4,
        at_risk_count: 18,
        high_risk_count: 6
      });
      expect(result.customers[0].risk_score).toBe(88.5);
    });

    it('normalizes revenue forecast analytics', async () => {
      api.get.mockResolvedValue({
        data: {
          predictions: {
            next_month_revenue: 100000,
            next_quarter_revenue: 320000,
            confidence_level: 81,
            historical: [{ date: '2026-02-01', revenue: 3000 }],
            predictions: [{ date: '2026-03-01', predicted_revenue: 3500 }],
            drivers: [{ factor: 'Historical trend', impact: 'Steady growth', trend: 'positive', weight: 45 }]
          }
        }
      });

      const result = await adminService.getRevenueForecast({ timeframe: '90d' });

      expect(api.get).toHaveBeenCalledWith('/analytics/predictions', {
        params: { period: 'quarter', type: 'revenue' }
      });
      expect(result).toMatchObject({
        next_month: 100000,
        next_quarter: 320000,
        confidence_level: 81
      });
      expect(result.forecast).toEqual([null, 3500]);
    });
  });

  describe('exportData', () => {
    it('exports data as blob successfully', async () => {
      const mockBlob = new Blob(['test data'], { type: 'application/xlsx' });

      api.get.mockResolvedValue({ data: mockBlob });

      const result = await adminService.exportData('users', { status: 'active' });

      expect(api.get).toHaveBeenCalledWith('/admin/export/users', {
        params: { status: 'active' },
        responseType: 'blob'
      });
      expect(result).toEqual(mockBlob);
    });
  });

  describe('generateReport', () => {
    it('generates report successfully', async () => {
      const mockResponse = { report_id: '12345', status: 'generated' };
      const filters = { start_date: '2024-01-01', end_date: '2024-01-31' };

      api.post.mockResolvedValue({ data: mockResponse });

      const result = await adminService.generateReport('monthly_sales', filters);

      expect(api.post).toHaveBeenCalledWith('/admin/reports/generate', {
        report_type: 'monthly_sales',
        start_date: '2024-01-01',
        end_date: '2024-01-31'
      });
      expect(result).toEqual(mockResponse);
    });
  });

  describe('translation management', () => {
    it('fetches translations with query params', async () => {
      const params = { page: 1, per_page: 50, search: 'telegram.welcome', category: 'telegram', language: 'en' };
      const mockData = { success: true, data: { translations: [] }, meta: { total: 0 } };

      api.get.mockResolvedValue({ data: mockData });

      const result = await adminService.getTranslations(params);

      expect(api.get).toHaveBeenCalledWith('/admin/translations', { params });
      expect(result).toEqual(mockData);
    });

    it('syncs entity translations for selected entity type', async () => {
      const payload = { entity_ids: [1, 2] };
      const mockData = { success: true, message: 'Synced translations' };

      api.post.mockResolvedValue({ data: mockData });

      const result = await adminService.syncEntityTranslations({
        entityType: 'Product',
        data: payload
      });

      expect(api.post).toHaveBeenCalledWith('/admin/translations/sync/Product', payload);
      expect(result).toEqual(mockData);
    });

    it('rejects sync request without entity type', async () => {
      await expect(
        adminService.syncEntityTranslations({ data: {} })
      ).rejects.toThrow('Entity type is required');
    });
  });

  // Place groups are ownerless (may span customers) — none of these URLs is
  // scoped by a canonical customer id, unlike the legacy address-group route.
  describe('place groups', () => {
    it('creates a place group from any customers addresses', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: { place_group_id: 7 } } });

      const result = await adminService.createPlaceGroup([2, 9], 'Acme office', 'coworkers');

      expect(api.post).toHaveBeenCalledWith('/admin/place-groups', {
        addressIds: [2, 9],
        label: 'Acme office',
        reason: 'coworkers'
      });
      expect(result).toEqual({ success: true, data: { place_group_id: 7 } });
    });

    it('create sends notes only when stated', async () => {
      api.post.mockResolvedValue({ data: { success: true } });

      await adminService.createPlaceGroup([2, 9], 'Office', 'r', {}, { notes: 'Gate 12' });
      expect(api.post.mock.calls[0]).toEqual([
        '/admin/place-groups',
        { addressIds: [2, 9], label: 'Office', reason: 'r', notes: 'Gate 12' },
      ]);

      await adminService.createPlaceGroup([2, 9], 'Office', 'r');
      expect(Object.keys(api.post.mock.calls[1][1])).toEqual(['addressIds', 'label', 'reason']);
    });

    it('rename sends notes only when stated', async () => {
      api.patch.mockResolvedValue({ data: { success: true } });

      await adminService.renamePlaceGroup(7, 'HQ', 'r', { notes: 'Back door' });
      expect(api.patch.mock.calls[0]).toEqual([
        '/admin/place-groups/7',
        { label: 'HQ', reason: 'r', notes: 'Back door' },
      ]);

      await adminService.renamePlaceGroup(7, 'HQ', 'r');
      expect(Object.keys(api.patch.mock.calls[1][1])).toEqual(['label', 'reason']);
    });

    it('lists shared-place cases with the exact params and unwraps data', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { cases: [], open_count: 0 } } });

      const result = await adminService.listSharedPlaceCases();
      expect(api.get.mock.calls[0]).toEqual([
        '/admin/shared-place-cases',
        { params: { status: 'open', page: 1, per_page: 20 } },
      ]);
      expect(result).toEqual({ cases: [], open_count: 0 });

      await adminService.listSharedPlaceCases({ status: 'resolved', page: 3, perPage: 50 });
      expect(api.get.mock.calls[1][1]).toEqual({ params: { status: 'resolved', page: 3, per_page: 50 } });
    });

    it('fetches one shared-place case and unwraps data', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { case: { id: 4 } } } });

      const result = await adminService.getSharedPlaceCase(4);
      expect(api.get.mock.calls[0]).toEqual(['/admin/shared-place-cases/4']);
      expect(result).toEqual({ case: { id: 4 } });
    });

    it('resolves a shared-place case, passing handledErrorCodes as the third argument', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: { case: { id: 4 } } } });
      const payload = { kind: 'close', reason: 'ok' };

      const result = await adminService.resolveSharedPlaceCase(4, payload, {
        handledErrorCodes: ['SHARED_PLACE_NOT_VERIFIED'],
      });
      expect(api.post.mock.calls[0]).toEqual([
        '/admin/shared-place-cases/4/resolve',
        payload,
        { handledErrorCodes: ['SHARED_PLACE_NOT_VERIFIED'] },
      ]);
      expect(result).toEqual({ case: { id: 4 } });
    });

    it('renames a place group with a reason', async () => {
      api.patch.mockResolvedValue({ data: { success: true, data: { place_group_id: 7, label: 'HQ' } } });

      const result = await adminService.renamePlaceGroup(7, 'HQ', 'new sign');

      expect(api.patch).toHaveBeenCalledWith('/admin/place-groups/7', { label: 'HQ', reason: 'new sign' });
      expect(result).toEqual({ success: true, data: { place_group_id: 7, label: 'HQ' } });
    });

    it('fetches one place group detail', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { place_group_id: 7 } } });

      await adminService.getPlaceGroup(7);

      expect(api.get).toHaveBeenCalledWith('/admin/place-groups/7');
    });

    it('adds addresses to an existing place group', async () => {
      api.post.mockResolvedValue({ data: { success: true } });

      await adminService.addPlaceGroupAddresses(7, [9], 'new hire');

      expect(api.post).toHaveBeenCalledWith('/admin/place-groups/7/addresses', {
        addressIds: [9],
        reason: 'new hire'
      });
    });

    it('removes one address, sending the reason in the DELETE body', async () => {
      api.delete.mockResolvedValue({ data: { success: true } });

      await adminService.removePlaceGroupAddress(7, 3, 'moved out');

      // `bottlesLeaving` defaults to 0 — the bottles stay with the PLACE and the
      // departing address starts a fresh scope (spec 7.1).
      expect(api.delete).toHaveBeenCalledWith('/admin/place-groups/7/addresses/3', {
        data: { reason: 'moved out', bottlesLeaving: 0 }
      });
    });

    it('sends bottlesLeaving in the remove body', async () => {
      api.delete.mockResolvedValue({ data: { data: {} } });

      await adminService.removePlaceGroupAddress(9, 44, 'left', 2);

      expect(api.delete).toHaveBeenCalledWith('/admin/place-groups/9/addresses/44',
        { data: { reason: 'left', bottlesLeaving: 2 } });
    });

    // Spec 7.4's merge review. The preview takes the exclusions so the figures
    // it returns are the ones the admin is actually deciding against.
    it('fetches the merge preview from the address-keyed route', async () => {
      api.get.mockResolvedValue({ data: { data: {} } });

      await adminService.getPlaceGroupMergePreview([44, 45], { groupId: 9, exclude: [41] });

      expect(api.get).toHaveBeenCalledWith('/admin/place-groups/merge-preview',
        { params: { address_ids: '44,45', group_id: 9, exclude: '41' } });
    });

    it('omits group_id and exclude from the preview when there are none', async () => {
      api.get.mockResolvedValue({ data: { data: {} } });

      await adminService.getPlaceGroupMergePreview([45, 44]);

      expect(api.get).toHaveBeenCalledWith('/admin/place-groups/merge-preview',
        { params: { address_ids: '45,44' } });
    });

    it('forwards the reviewed merge on the create body', async () => {
      api.post.mockResolvedValue({ data: { success: true } });

      await adminService.createPlaceGroup([44, 45], null, 'counted them', {
        excludedLedgerEntryIds: [41],
        resultingBalance: 5,
        previewEntryIds: [41]
      });

      expect(api.post).toHaveBeenCalledWith('/admin/place-groups', {
        addressIds: [44, 45],
        label: null,
        reason: 'counted them',
        excludedLedgerEntryIds: [41],
        resultingBalance: 5,
        previewEntryIds: [41]
      });
    });

    it('forwards the reviewed merge on the add body', async () => {
      api.post.mockResolvedValue({ data: { success: true } });

      await adminService.addPlaceGroupAddresses(9, [44], 'new hire', {
        excludedLedgerEntryIds: [41],
        previewEntryIds: [41, 42]
      });

      expect(api.post).toHaveBeenCalledWith('/admin/place-groups/9/addresses', {
        addressIds: [44],
        reason: 'new hire',
        excludedLedgerEntryIds: [41],
        previewEntryIds: [41, 42]
      });
    });

    it('fetches place-group suggestions for a user', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { suggestions: [] } } });

      await adminService.getPlaceGroupSuggestions(11);

      expect(api.get).toHaveBeenCalledWith('/admin/users/11/place-group-suggestions', { params: {} });
    });

    it('narrows a user\'s place-group suggestions by kind only when one is given', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { suggestions: [] } } });

      await adminService.getPlaceGroupSuggestions(11, { kind: 'same_customer' });

      expect(api.get).toHaveBeenCalledWith('/admin/users/11/place-group-suggestions', {
        params: { kind: 'same_customer' }
      });
    });

    it('dismisses a place suggestion pairwise (never the person-dismiss route)', async () => {
      api.post.mockResolvedValue({ data: { success: true } });

      await adminService.dismissPlaceGroupSuggestion(2, 9, 'different buildings');

      expect(api.post).toHaveBeenCalledWith('/admin/place-group-suggestions/dismiss', {
        addressIdA: 2,
        addressIdB: 9,
        reason: 'different buildings'
      });
    });

    it('searches addresses across users, excluding grouped ones by default', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { addresses: [] } } });

      await adminService.searchAddresses('Carol');

      expect(api.get).toHaveBeenCalledWith('/admin/addresses/search', {
        params: { q: 'Carol', exclude_grouped: 1 }
      });
    });

    it('can include already-grouped addresses in the search', async () => {
      api.get.mockResolvedValue({ data: { success: true, data: { addresses: [] } } });

      await adminService.searchAddresses('Carol', false);

      expect(api.get).toHaveBeenCalledWith('/admin/addresses/search', {
        params: { q: 'Carol', exclude_grouped: 0 }
      });
    });
  });

  // Bottle balances were re-keyed from (user_id, address_id) to the PLACE
  // (address group when set, else the address). These pins exist because two
  // routes 404ed against the current backend with zero coverage catching it.
  describe('bottle tracking — place-keyed routes', () => {
    it('places the bottle ledger on the address-keyed route', async () => {
      api.get.mockResolvedValue({ data: { data: { items: [] } } });

      await adminService.getPlaceBottleLedger(44, { page: 1 });

      expect(api.get).toHaveBeenCalledWith('/admin/bottles/ledger/44', { params: { page: 1 } });
    });

    it('reconciles by address, not by user+address', async () => {
      api.post.mockResolvedValue({ data: { data: {} } });

      await adminService.reconcileBottleBalance(44);

      expect(api.post).toHaveBeenCalledWith('/admin/bottles/reconcile/44');
    });

    it('fetches the customer place summary by user id, on the unchanged URL', async () => {
      api.get.mockResolvedValue({ data: { data: {} } });

      await adminService.getCustomerPlaceSummary(42);

      expect(api.get).toHaveBeenCalledWith('/admin/bottles/balances/42');
    });
  });

  // The COD active-debt cap override must survive BOTH hops: preview owns the
  // blocking_reasons that gate Confirm, and apply re-runs the same preview
  // server-side.
  describe('order payment-method edit', () => {
    it('forwards bypass_cod_check on the preview call', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: { blocking_reasons: [] } } });

      await adminService.previewOrderPaymentMethod(771, { new_method: 'cash', bypass_cod_check: true });

      expect(api.post).toHaveBeenCalledWith('/admin/orders/771/payment-method/preview', {
        new_method: 'cash',
        bypass_cod_check: true
      });
    });

    it('forwards bypass_cod_check on the apply call', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: { order_id: 771 } } });

      await adminService.submitOrderPaymentMethod(771, {
        new_method: 'cash',
        reason: 'card payment failed, driver took cash',
        bypass_cod_check: true
      });

      expect(api.post).toHaveBeenCalledWith('/admin/orders/771/payment-method', {
        new_method: 'cash',
        reason: 'card payment failed, driver took cash',
        bypass_cod_check: true
      });
    });

    it('always sends an explicit false when the override is absent', async () => {
      api.post.mockResolvedValue({ data: { success: true, data: {} } });

      await adminService.previewOrderPaymentMethod(771, { new_method: 'click' });

      expect(api.post).toHaveBeenCalledWith('/admin/orders/771/payment-method/preview', {
        new_method: 'click',
        bypass_cod_check: false
      });
    });
  });

  describe('updateDelivery', () => {
    it('PUTs the delivery with the body as built and the codes its caller explains', async () => {
      const envelope = { success: true, message: 'Delivery updated successfully' };
      api.put.mockResolvedValue({ data: envelope });
      const body = { status: 'returned', notes: 'Ring twice', reason: 'Refused at the door' };
      const handledErrorCodes = ['ADMIN_REASON_REQUIRED', 'ADMIN_REASON_TOO_LONG'];

      const result = await adminService.updateDelivery(5, body, { handledErrorCodes });

      expect(api.put).toHaveBeenCalledWith('/admin/deliveries/5', body, { handledErrorCodes });
      expect(result).toEqual(envelope);
    });
  });

  describe('rescheduleOrder', () => {
    it('PATCHes the schedule route with the payload as built and the codes its caller explains', async () => {
      const envelope = { success: true, data: { order: { id: 321 } } };
      api.patch.mockResolvedValue({ data: envelope });
      const payload = {
        delivery_date: '2026-09-25',
        delivery_window_start: '18:00',
        delivery_window_end: '21:00',
        reason: 'Customer asked for the evening'
      };
      const handledErrorCodes = ['ORDER_NOT_RESCHEDULABLE', 'ORDER_RESCHEDULE_PAST_CONTRACT_END'];

      const result = await adminService.rescheduleOrder(321, payload, { handledErrorCodes });

      expect(api.patch).toHaveBeenCalledWith('/admin/orders/321/schedule', payload, { handledErrorCodes });
      expect(result).toEqual(envelope);
    });
  });

  describe('getOrderAddressOptions', () => {
    it('GETs the address options with the codes its caller explains', async () => {
      const envelope = { success: true, data: { options: [], current_address_id: 12, current_branch: null, driver: null } };
      api.get.mockResolvedValue({ data: envelope });
      const handledErrorCodes = ['ORDER_ADDRESS_LOCKED', 'ORDER_AWAITING_STAFF_APPROVAL'];

      const result = await adminService.getOrderAddressOptions(321, { handledErrorCodes });

      expect(api.get).toHaveBeenCalledWith('/admin/orders/321/address-options', { handledErrorCodes });
      expect(result).toEqual(envelope);
    });
  });

  describe('changeOrderAddress', () => {
    it('PATCHes the delivery-address route with the payload as built and the codes its caller explains', async () => {
      const envelope = { success: true, data: { order: { id: 321, delivery_address_id: 47 } } };
      api.patch.mockResolvedValue({ data: envelope });
      const payload = { address_id: 47, note: 'Customer moved to the office' };
      const handledErrorCodes = ['ADDRESS_NO_PIN', 'COD_DEBT_LIMIT_REACHED', 'SALES_PAY_SELF_DECISION'];

      const result = await adminService.changeOrderAddress(321, payload, { handledErrorCodes });

      expect(api.patch).toHaveBeenCalledWith('/admin/orders/321/delivery-address', payload, { handledErrorCodes });
      expect(result).toEqual(envelope);
    });
  });
});

describe('adminService address writes: the refusals the Users page explains itself', () => {
  beforeEach(() => { vi.clearAllMocks(); api.put.mockResolvedValue({ data: {} }); api.post.mockResolvedValue({ data: {} }); });

  it('an edit silences the duplicate question and the outlet-held pin refusal', async () => {
    await adminService.updateUserAddress(7, 31, { latitude: 1 });
    expect(api.put.mock.calls[0][2]).toEqual({ handledErrorCodes: ['ADDRESS_POSSIBLE_DUPLICATE', 'ADDRESS_PIN_OUTLET'] });
  });

  it('a create silences only the duplicate question (a new address has no outlet)', async () => {
    await adminService.createUserAddress(7, { latitude: 1 });
    expect(api.post.mock.calls[0][2]).toEqual({ handledErrorCodes: ['ADDRESS_POSSIBLE_DUPLICATE'] });
  });
});

// The Bottle tracking page tests mock this service whole, so a renamed path or body key is caught here or nowhere:
// `OfficeReasonBody` (business_app/serializers/office_action_serializers.py) forbids any key but `reason`.
describe('adminService office actions on bottles', () => {
  const config = { handledErrorCodes: ['BOTTLE_TRANSFER_NOT_PENDING'] };
  beforeEach(() => { vi.clearAllMocks(); api.post.mockResolvedValue({ data: { success: true } }); });

  it('cancels a transfer with exactly the reason', async () => {
    expect(await adminService.cancelBottleTransfer(7, 'Aziz left', config)).toEqual({ success: true });
    expect(api.post.mock.calls).toEqual([['/admin/bottles/transfers/7/cancel', { reason: 'Aziz left' }, config]]);
  });

  it('takes a co-driver off a trip with exactly the reason', async () => {
    expect(await adminService.removeBottleSessionMember(3, 12, 'Aziz left', config)).toEqual({ success: true });
    expect(api.post.mock.calls).toEqual([['/admin/bottles/sessions/3/members/12/remove', { reason: 'Aziz left' }, config]]);
  });
});
