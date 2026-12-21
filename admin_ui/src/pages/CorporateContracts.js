import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Descriptions,
  Divider,
  Drawer,
  Form,
  Input,
  InputNumber,
  Modal,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tag,
  message
} from 'antd';
import {
  BankOutlined,
  DollarCircleOutlined,
  PlusOutlined,
  ReloadOutlined
} from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import adminService from '../services/adminService';
import ContractAddressesModal from '../components/corporate/ContractAddressesModal';
import ContractEndPreview from '../components/corporate/ContractEndPreview';
import { formatDateTimeShort } from '../utils/dateUtils';
import { fetchAllPages } from '../utils/pagination';
import { apiErrorCode, apiErrorDetails, extractApiErrorMessage } from '../utils/apiError';
import { CONTRACT_UPDATE_ERROR_CODES } from '../utils/contractRefusals';
import { BULK_LOAD_PAGE_SIZE } from '../utils/constants';
import { usePageSize } from '../hooks/useAdminUiSettings';

const { Search, TextArea } = Input;
const { Option } = Select;

const statusColors = {
  draft: 'default',
  active: 'green',
  suspended: 'orange',
  terminated: 'red'
};

const isEntityUser = (user) => String(user?.user_type || '').toLowerCase() === 'entity';

const formatUnits = (value) => Number(value || 0).toLocaleString();
// A product's size is its volume, as the Products page prints it ("18.9 L"); nothing without one. The trade size
// ("19L") is never shown.
const formatProductVolume = (volume) => (volume ? `${volume} L` : '');
const formatAmount = (value) => Number(value || 0).toLocaleString();

// The legal forms a contract may name come from the backend (`legal_form_choices`); this only labels them, and an
// unknown value shows as sent. A Map because the value comes off the wire (security/detect-object-injection).
const legalFormLabel = (t, value) => new Map([
  ['llc', t('ui.corporate.legal.form_llc', 'LLC (MChJ)')],
  ['yatt', t('ui.corporate.legal.form_yatt', 'Sole trader (YaTT)')],
  ['private_enterprise', t('ui.corporate.legal.form_private_enterprise', 'Private enterprise (XK)')],
  ['jsc', t('ui.corporate.legal.form_jsc', 'JSC (AJ)')],
  ['other', t('ui.corporate.legal.form_other', 'Other')],
]).get(value) || value;

// `legalFields`: the legal details an edit sends, only those the admin touched (a key present means set, absent means
// keep), so a save that never touched them does not re-check stored legal data. Create sends none.
const buildContractPayload = (values, { legalFields = [] } = {}) => ({
  user_id: values.user_id,
  contract_number: values.contract_number,
  name: values.name,
  status: values.status,
  start_date: values.start_date || undefined,
  end_date: values.end_date || undefined,
  currency: values.currency || 'UZS',
  notes: values.notes || '',
  // Only the create form asks for addresses; an edit changes them in the addresses window, so it sends none.
  ...(values.address_ids ? { address_ids: values.address_ids } : {}),
  is_active: values.is_active !== false,
  is_loyalty_points_eligible: values.is_loyalty_points_eligible === true,
  allows_debt: values.allows_debt === true,
  bank_details: {
    account_number: values.account_number || '',
    bank_name: values.bank_name || '',
    mfo: values.mfo || '',
    inn: values.inn || ''
  },
  // eslint-disable-next-line security/detect-object-injection -- `field` is one of the page's three literal names.
  ...Object.fromEntries(legalFields.map((field) => [field, values[field] ?? null])),
});

const CorporateContracts = () => {
  const defaultPageSize = usePageSize();
  const { t } = useTranslation(['navigation', 'common']);
  const queryClient = useQueryClient();

  const [searchText, setSearchText] = useState('');
  const [appliedSearch, setAppliedSearch] = useState('');
  const [pagination, setPagination] = useState({ page: 1, per_page: defaultPageSize });
  const [selectedContractId, setSelectedContractId] = useState(null);
  const [isContractModalOpen, setIsContractModalOpen] = useState(false);
  const [isTopupModalOpen, setIsTopupModalOpen] = useState(false);
  const [isPricesDrawerOpen, setIsPricesDrawerOpen] = useState(false);
  const [editingContract, setEditingContract] = useState(null);
  const [contractOverlapPreview, setContractOverlapPreview] = useState(null);
  const [pricesOverlapPreview, setPricesOverlapPreview] = useState(null);
  // The product whose bank-transfer price the last save refused (CONTRACT_BANK_PRICE_CASH_ONLY `details.product_id`).
  const [bankPriceRefusedFor, setBankPriceRefusedFor] = useState(null);
  // The contract whose addresses window is open (null: closed).
  const [addressesContractId, setAddressesContractId] = useState(null);
  // An edit that would end its contract waits here for the admin to confirm the end dialog:
  // {contractId, payload, preview}.
  const [pendingEnd, setPendingEnd] = useState(null);
  // An edit save asks for the end preview first: while it is in flight the edit modal's OK spins and its Cancel is off.
  const [previewing, setPreviewing] = useState(false);
  // The same, read synchronously: a second OK before the re-render must not start a second preview.
  const previewingRef = useRef(false);
  // Bumped whenever the contract modal opens or closes: a preview answer for an earlier edit saves nothing.
  const editSessionRef = useRef(0);

  const [contractForm] = Form.useForm();
  const [topupForm] = Form.useForm();
  const [pricesForm] = Form.useForm();
  const formUserId = Form.useWatch('user_id', contractForm);

  // Debounce the raw search box into the term we actually send to the server,
  // so we issue one request after typing settles rather than one per keystroke.
  useEffect(() => {
    const handle = setTimeout(() => setAppliedSearch(searchText.trim()), 400);
    return () => clearTimeout(handle);
  }, [searchText]);

  // A new search term must start from the first page; otherwise we could land on
  // an out-of-range page for the narrowed result set.
  useEffect(() => {
    setPagination((current) => (current.page === 1 ? current : { ...current, page: 1 }));
  }, [appliedSearch]);

  const contractsQuery = useQuery({
    queryKey: ['corporate-contracts', pagination, appliedSearch],

    queryFn: () => adminService.getCorporateContracts({
      page: pagination.page,
      per_page: pagination.per_page,
      search: appliedSearch || undefined
    }),

    placeholderData: keepPreviousData,
  });

  const usersQuery = useQuery({
    queryKey: ['corporate-contract-users'],
    queryFn: () => fetchAllPages(
      (page) => adminService.getUsers({ page, per_page: BULK_LOAD_PAGE_SIZE }),
      (resp) => resp?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    enabled: isContractModalOpen,
  });

  const productsQuery = useQuery({
    queryKey: ['corporate-contract-products'],
    queryFn: () => fetchAllPages(
      (page) => adminService.getProducts({ page, per_page: BULK_LOAD_PAGE_SIZE, is_active: true }),
      (resp) => resp?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    enabled: isPricesDrawerOpen,
  });

  // The products a bank-transfer price may name: the backend's own answer (`cash_only=false`, the rule of
  // CONTRACT_BANK_PRICE_CASH_ONLY, spec 2026-11-18 §6.8), never a copy of it here. A cash price may name any product.
  const bankPriceProductsQuery = useQuery({
    queryKey: ['corporate-contract-bank-price-products'],
    queryFn: () => fetchAllPages(
      // No `is_active` here: the guard judges `cash_only` alone, so an inactive row's product is never mislabelled.
      (page) => adminService.getProducts({ page, per_page: BULK_LOAD_PAGE_SIZE, cash_only: false }),
      (resp) => resp?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    enabled: isPricesDrawerOpen,
  });

  // Contracts that cover no address apply nowhere (spec 2026-12-07 §6): the banner asks the admin to choose them.
  const unboundQuery = useQuery({
    queryKey: ['corporate-contracts-unbound'],
    queryFn: () => adminService.getUnboundCorporateContracts(),
  });
  const unboundContracts = unboundQuery.data?.data?.contracts || [];

  // The new contract's customer's addresses, for the create form's "addresses it covers" choice.
  const customerAddressesQuery = useQuery({
    queryKey: ['corporate-contract-customer-addresses', formUserId],
    queryFn: () => adminService.getUserAddresses(formUserId),
    enabled: isContractModalOpen && !editingContract && Boolean(formUserId),
  });
  const customerAddresses = customerAddressesQuery.data?.data?.addresses || [];

  const contractDetailQuery = useQuery({
    queryKey: ['corporate-contract-detail', selectedContractId],
    queryFn: () => adminService.getCorporateContract(selectedContractId),
    enabled: Boolean(selectedContractId),
  });

const contractBalanceQuery = useQuery({
  queryKey: ['corporate-contract-balance', selectedContractId],
  queryFn: () => adminService.getCorporateContractBalance(selectedContractId),
  enabled: Boolean(selectedContractId),
});

  const contractLedgerQuery = useQuery({
    queryKey: ['corporate-contract-ledger', selectedContractId],
    queryFn: () => adminService.getCorporateContractLedger(selectedContractId, { per_page: 50 }),
    enabled: Boolean(selectedContractId),
  });

  const contracts = contractsQuery.data?.data?.items || [];
  const contractsMeta = contractsQuery.data?.meta || {};
  const contractsTotal = Number(contractsMeta.total || 0);
  const contractsSummary = contractsMeta.summary || {};
  const selectedContract = contractDetailQuery.data?.data?.contract || null;
  const legalFormChoices = contractDetailQuery.data?.data?.legal_form_choices || [];
  const selectedBalance = contractBalanceQuery.data?.data?.balance || null;
  const balanceProducts = selectedBalance?.products || [];
  const balanceSummary = selectedBalance?.summary || {};
  const ledgerItems = contractLedgerQuery.data?.data?.items || [];
  const availableUsers = usersQuery.data || [];
  const availableProducts = productsQuery.data || [];
  const bankPriceProductIds = new Set((bankPriceProductsQuery.data || []).map((product) => product.id));
  const bankPriceCashOnlyText = t(
    'ui.corporate.error.bank_price_cash_only',
    'This product is sold for cash only, so it cannot have a bank-transfer price. Leave that price empty; a cash price can be set.'
  );

  // An empty contract price is the LIVE catalogue price for that payment method, never a copied
  // figure (spec 2026-10-09 §3.1). The backend publishes the catalogue figure; this only labels it.
  const catalogueLabel = (amount) => (
    amount !== null && amount !== undefined
      ? `${t('ui.corporate.catalogue_price', 'Catalogue')} (${formatAmount(amount)})`
      : t('ui.corporate.catalogue_price', 'Catalogue')
  );
  const renderContractPrice = (value, record) => (
    value !== null && value !== undefined
      ? `${formatAmount(value)} ${selectedContract?.currency || 'UZS'}`
      : catalogueLabel(record.catalogue_unit_price)
  );
  const cataloguePlaceholder = (productId) => catalogueLabel(
    availableProducts.find((product) => product.id === productId)?.catalogue_unit_price
  );
  const toPriceOrNull = (value) => (value === undefined || value === null || value === '' ? null : value);
  const corporateUsers = useMemo(
    () => availableUsers.filter((user) => isEntityUser(user)),
    [availableUsers]
  );

  useEffect(() => {
    if (!selectedContractId && contracts.length > 0) {
      setSelectedContractId(contracts[0].id);
    }
  }, [contracts, selectedContractId]);

  const invalidateCorporateQueries = () => {
    queryClient.invalidateQueries({
      queryKey: ['corporate-contracts'],
    });
    // Not covered by the key above (the prefix match compares whole array items): an ended contract leaves the banner.
    queryClient.invalidateQueries({
      queryKey: ['corporate-contracts-unbound'],
    });
    queryClient.invalidateQueries({
      queryKey: ['corporate-contract-detail'],
    });
    queryClient.invalidateQueries({
      queryKey: ['corporate-contract-balance'],
    });
    queryClient.invalidateQueries({
      queryKey: ['corporate-contract-ledger'],
    });
  };

  const createContractMutation = useMutation({
    mutationFn: (payload) => adminService.createCorporateContract(payload),

    onSuccess: (response) => {
      const createdContract = response?.data?.contract;
      message.success(t('ui.corporate.contract_created', 'Corporate contract created'));
      setIsContractModalOpen(false);
      contractForm.resetFields();
      invalidateCorporateQueries();
      if (createdContract?.id) {
        setSelectedContractId(createdContract.id);
      }
    },

    onError: (error) => {
      message.error(error.response?.data?.message || t('ui.corporate.contract_create_failed', 'Failed to create contract'));
    },
  });

  const updateContractMutation = useMutation({
    mutationFn: ({ contractId, payload }) => adminService.updateCorporateContract(contractId, payload),

    onSuccess: () => {
      message.success(t('ui.corporate.contract_updated', 'Corporate contract updated'));
      setIsContractModalOpen(false);
      setEditingContract(null);
      contractForm.resetFields();
      invalidateCorporateQueries();
    },

    onError: (error) => {
      // A locked customer or number and refused legal details are said in the backend's own sentence; adminService
      // keeps api.js from toasting them too.
      if (CONTRACT_UPDATE_ERROR_CODES.includes(apiErrorCode(error))) {
        message.error(extractApiErrorMessage(error));
        return;
      }
      message.error(error.response?.data?.message || t('ui.corporate.contract_update_failed', 'Failed to update contract'));
    },
  });

  const updatePricesMutation = useMutation({
    mutationFn: ({ contractId, prices }) => adminService.updateCorporateContractPrices(contractId, prices),

    onSuccess: () => {
      message.success(t('ui.corporate.prices_updated', 'Contract prices updated'));
      setIsPricesDrawerOpen(false);
      invalidateCorporateQueries();
    },

    onError: (error) => {
      // A refused bank-transfer price is shown on its row (`details.product_id`), in the admin's words; adminService
      // keeps api.js from toasting it too.
      if (apiErrorCode(error) === 'CONTRACT_BANK_PRICE_CASH_ONLY') {
        const productId = apiErrorDetails(error)?.product_id;
        const rowIndex = (pricesForm.getFieldValue('prices') || []).findIndex((row) => row?.product_id === productId);
        if (rowIndex >= 0) {
          setBankPriceRefusedFor(productId);
          pricesForm.scrollToField(['prices', rowIndex, 'business_account_unit_price']);
        } else {
          message.error(bankPriceCashOnlyText);
        }
        return;
      }
      message.error(error.response?.data?.message || t('ui.corporate.prices_update_failed', 'Failed to update prices'));
    },
  });

  const topupMutation = useMutation({
    mutationFn: ({ contractId, payload }) => adminService.topupCorporateContract(contractId, payload),

    onSuccess: () => {
      message.success(t('ui.corporate.topup_success', 'Prepayment topup applied'));
      setIsTopupModalOpen(false);
      topupForm.resetFields();
      invalidateCorporateQueries();
    },

    onError: (error) => {
      message.error(error.response?.data?.message || t('ui.corporate.topup_failed', 'Failed to apply topup'));
    },
  });

  const previewContractOverlapMutation = useMutation({
    mutationFn: (payload) => adminService.previewCorporateContractOverlaps(payload),

    onSuccess: (response) => {
      setContractOverlapPreview(response?.data?.preview || null);
    },

    onError: (error) => {
      setContractOverlapPreview(null);
      message.error(error.response?.data?.message || t('ui.corporate.overlap_preview_failed', 'Failed to preview overlaps'));
    },
  });

  const previewPricesOverlapMutation = useMutation({
    mutationFn: (payload) => adminService.previewCorporateContractOverlaps(payload),

    onSuccess: (response) => {
      setPricesOverlapPreview(response?.data?.preview || null);
    },

    onError: (error) => {
      setPricesOverlapPreview(null);
      message.error(error.response?.data?.message || t('ui.corporate.overlap_preview_failed', 'Failed to preview overlaps'));
    },
  });

  const handleOpenCreateModal = () => {
    editSessionRef.current += 1;
    setEditingContract(null);
    setContractOverlapPreview(null);
    contractForm.resetFields();
    contractForm.setFieldsValue({
      status: 'active',
      currency: 'UZS',
      is_active: true,
      is_loyalty_points_eligible: false,
      allows_debt: false,
    });
    setIsContractModalOpen(true);
  };

  const handleOpenEditModal = () => {
    if (!selectedContract) {
      return;
    }

    editSessionRef.current += 1;
    setEditingContract(selectedContract);
    setContractOverlapPreview(null);
    contractForm.setFieldsValue({
      user_id: selectedContract.user_id,
      contract_number: selectedContract.contract_number,
      name: selectedContract.name,
      status: selectedContract.status,
      start_date: selectedContract.start_date ? selectedContract.start_date.split('T')[0] : '',
      end_date: selectedContract.end_date ? selectedContract.end_date.split('T')[0] : '',
      currency: selectedContract.currency || 'UZS',
      notes: selectedContract.notes || '',
      is_active: selectedContract.is_active !== false,
      is_loyalty_points_eligible: selectedContract.is_loyalty_points_eligible === true,
      allows_debt: selectedContract.allows_debt === true,
      account_number: selectedContract.bank_details?.account_number || '',
      bank_name: selectedContract.bank_details?.bank_name || '',
      mfo: selectedContract.bank_details?.mfo || '',
      inn: selectedContract.bank_details?.inn || '',
      legal_name: selectedContract.legal_name,
      legal_form: selectedContract.legal_form,
      tax_id: selectedContract.tax_id,
    });
    setIsContractModalOpen(true);
  };

  const saveEdit = (contractId, payload) => updateContractMutation.mutate({ contractId, payload });

  const closeContractModal = () => {
    editSessionRef.current += 1;
    setIsContractModalOpen(false);
    setEditingContract(null);
    setContractOverlapPreview(null);
    contractForm.resetFields();
  };

  // An edit asks the backend first whether the save ends the contract (R2); if it does, the end dialog shows what is
  // still open and the save waits for the admin's confirmation. The contract id travels with the edit: the modal may
  // close, or another contract open, while the preview is in flight, and then nothing is saved.
  const handleContractSubmit = async (values) => {
    if (!editingContract?.id) {
      createContractMutation.mutate(buildContractPayload(values));
      return;
    }
    if (previewingRef.current) {
      return;
    }
    const contractId = editingContract.id;
    const session = editSessionRef.current;
    const legalFields = ['legal_name', 'legal_form', 'tax_id'].filter((field) => contractForm.isFieldTouched(field));
    const payload = buildContractPayload(values, { legalFields });
    let preview;
    previewingRef.current = true;
    setPreviewing(true);
    try {
      preview = (await adminService.getCorporateContractEndPreview(contractId, {
        status: payload.status, is_active: payload.is_active,
      })).data;
    } catch {
      if (session === editSessionRef.current) {
        message.error(t('ui.corporate.ending.preview_failed', "Couldn't check what is open on this contract. Nothing was saved; try again."));
      }
      return;
    } finally {
      previewingRef.current = false;
      setPreviewing(false);
    }
    if (session !== editSessionRef.current) {
      return;
    }
    if (preview?.ends) {
      setPendingEnd({ contractId, payload, preview });
      return;
    }
    saveEdit(contractId, payload);
  };

  const handleOpenPricesDrawer = () => {
    if (!selectedContract) {
      return;
    }

    setPricesOverlapPreview(null);
    setBankPriceRefusedFor(null);
    pricesForm.setFieldsValue({
      prices: selectedContract.prices?.length
        ? selectedContract.prices.map((price) => ({
            product_id: price.product_id,
            business_account_unit_price: price.business_account_unit_price,
            cash_unit_price: price.cash_unit_price,
            is_prepayment_eligible: price.is_prepayment_eligible !== false,
            is_active: price.is_active !== false,
            notes: price.notes || ''
          }))
        : [
            {
              is_prepayment_eligible: true,
              is_active: true
            }
          ]
    });
    setIsPricesDrawerOpen(true);
  };

  const handlePricesSubmit = (values) => {
    const priceRows = (values.prices || [])
      .filter((row) => row && row.product_id)
      .map((row) => ({
        product_id: row.product_id,
        business_account_unit_price: toPriceOrNull(row.business_account_unit_price),
        cash_unit_price: toPriceOrNull(row.cash_unit_price),
        is_prepayment_eligible: row.is_prepayment_eligible !== false,
        is_active: row.is_active !== false,
        notes: row.notes || ''
      }));

    updatePricesMutation.mutate({
      contractId: selectedContract.id,
      prices: priceRows
    });
  };

  const handleTopupSubmit = (values) => {
    topupMutation.mutate({
      contractId: selectedContract.id,
      payload: {
        product_id: values.product_id,
        units: values.units,
        amount: values.amount,
        transfer_ref: values.transfer_ref,
        notes: values.notes
      }
    });
  };

  const renderOverlapPreview = (preview) => {
    if (!preview) {
      return null;
    }

    if (!preview.has_conflicts) {
      return (
        <Alert
          type="success"
          showIcon
          message={t('ui.corporate.no_overlap_conflicts', 'No overlapping active contract coverage found for the current selection.')}
        />
      );
    }

    return (
      <Alert
        type="warning"
        showIcon
        message={t('ui.corporate.overlap_conflicts_found', 'Overlap conflicts found')}
        description={(
          <div>
            <div style={{ marginBottom: 8 }}>
              {t(
                'ui.corporate.overlap_conflicts_summary',
                '{{count}} conflicts across {{products}} product(s) and {{contracts}} contract(s).',
                {
                  count: preview.summary?.conflicts_count || 0,
                  products: preview.summary?.products_count || 0,
                  contracts: preview.summary?.conflicting_contracts_count || 0,
                }
              )}
            </div>
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {(preview.conflicts || []).map((conflict, index) => (
                <li key={`${conflict.product_id}-${conflict.conflicting_contract?.id || index}`}>
                  {`${conflict.product_name || `#${conflict.product_id}`}: ${conflict.conflicting_contract?.contract_number || '-'}`}
                </li>
              ))}
            </ul>
          </div>
        )}
      />
    );
  };

  const buildContractOverlapPayload = () => {
    const values = contractForm.getFieldsValue();
    return {
      contract_id: editingContract?.id,
      user_id: values.user_id,
      contract_number: values.contract_number,
      name: values.name,
      status: values.status,
      start_date: values.start_date || undefined,
      end_date: values.end_date || undefined,
      is_active: values.is_active !== false,
      prices: (selectedContract?.prices || []).map((price) => ({
        product_id: price.product_id,
        is_active: price.is_active !== false,
      })),
    };
  };

  const buildPricesOverlapPayload = () => {
    const values = pricesForm.getFieldsValue();
    return {
      contract_id: selectedContract?.id,
      user_id: selectedContract?.user_id,
      contract_number: selectedContract?.contract_number,
      name: selectedContract?.name,
      status: selectedContract?.status,
      start_date: selectedContract?.start_date,
      end_date: selectedContract?.end_date,
      is_active: selectedContract?.is_active !== false,
      prices: (values.prices || []).map((row) => ({
        product_id: row?.product_id,
        is_active: row?.is_active !== false,
      })),
    };
  };

  const handlePreviewContractOverlap = () => {
    previewContractOverlapMutation.mutate(buildContractOverlapPayload());
  };

  const handlePreviewPricesOverlap = () => {
    previewPricesOverlapMutation.mutate(buildPricesOverlapPayload());
  };

  const contractColumns = [
    {
      title: t('ui.corporate.contract_number', 'Contract'),
      dataIndex: 'contract_number',
      key: 'contract_number',
      render: (value) => <span style={{ fontFamily: 'monospace', fontWeight: 700 }}>{value}</span>
    },
    {
      title: t('ui.corporate.customer', 'Customer'),
      key: 'user',
      render: (_, record) => (
        <div>
          <div>{`${record.user?.first_name || ''} ${record.user?.last_name || ''}`.trim() || t('ui.corporate.unknown_customer', 'Unknown')}</div>
          <small style={{ color: '#666' }}>{record.user?.phone || record.user?.email || ''}</small>
        </div>
      )
    },
    {
      title: t('ui.corporate.status', 'Status'),
      dataIndex: 'status',
      key: 'status',
      render: (status) => (
        // eslint-disable-next-line security/detect-object-injection
        <Tag color={statusColors[status] || 'default'}>
          {status}
        </Tag>
      )
    },
    {
      title: t('ui.corporate.loyalty_points', 'Loyalty'),
      dataIndex: 'is_loyalty_points_eligible',
      key: 'is_loyalty_points_eligible',
      render: (value) => (
        <Tag color={value ? 'green' : 'default'}>
          {value ? t('ui.corporate.loyalty_eligible', 'Eligible') : t('ui.corporate.loyalty_ineligible', 'Not eligible')}
        </Tag>
      )
    },
    {
      title: t('ui.corporate.debt_policy', 'Debt'),
      dataIndex: 'allows_debt',
      key: 'allows_debt',
      render: (value) => (
        <Tag color={value ? 'orange' : 'default'}>
          {value ? t('ui.corporate.debt_allowed', 'Debt allowed') : t('ui.corporate.debt_disallowed', 'No debt')}
        </Tag>
      )
    },
    {
      title: t('ui.corporate.prepayment_scope', 'Prepayment Scope'),
      key: 'prepayment_scope',
      render: (_, record) => {
        // Money-mode (grocery) contracts track a running money balance rather
        // than per-product units, so surface the outstanding debt the detail
        // view already shows instead of a misleading "0 tracked / 0 debt".
        if (record.tracking_mode === 'amount') {
          const outstanding = Number(record.prepayment_account?.outstanding_amount || 0);
          const color = outstanding > 0 ? '#cf1322' : outstanding < 0 ? '#3f8600' : undefined;
          const label = outstanding < 0
            ? t('ui.corporate.credit', 'credit')
            : t('ui.corporate.debt', 'debt');
          return (
            <span style={{ color }}>
              {`${formatAmount(Math.abs(outstanding))} ${record.currency || 'UZS'} ${label}`}
            </span>
          );
        }
        const tracked = Number(record.prepayment_account?.tracked_products_count || 0);
        const debt = Number(record.prepayment_account?.debt_products_count || 0);
        return `${tracked} tracked / ${debt} debt`;
      }
    }
  ];

  const ledgerColumns = [
    {
      title: t('ui.corporate.event_date', 'Created'),
      dataIndex: 'created_at',
      key: 'created_at',
      render: (value) => formatDateTimeShort(value)
    },
    {
      title: t('ui.corporate.product', 'Product'),
      key: 'product',
      render: (_, record) => {
        if (record.product_name) {
          return record.product_name;
        }
        // Money-mode charges cover a whole delivered order rather than one
        // product; show the order's product names the backend resolved for us.
        const orderProductNames = record.order_product_names || [];
        if (orderProductNames.length) {
          return orderProductNames.join(', ');
        }
        if (record.product_id) {
          return `#${record.product_id}`;
        }
        if (record.order_id) {
          return t('ui.corporate.order_ref', 'Order #{{id}}', { id: record.order_id });
        }
        return '-';
      },
      ellipsis: true
    },
    {
      title: t('ui.corporate.event_type', 'Event'),
      dataIndex: 'event_type',
      key: 'event_type',
      render: (value) => <Tag>{value}</Tag>
    },
    {
      title: t('ui.corporate.units', 'Units'),
      dataIndex: 'units',
      key: 'units',
      render: (value) => formatUnits(value)
    },
    {
      title: t('ui.corporate.unit_price', 'Unit Price'),
      dataIndex: 'unit_price_snapshot',
      key: 'unit_price_snapshot',
      render: (value) => (value !== null && value !== undefined ? `${formatAmount(value)} ${selectedContract?.currency || 'UZS'}` : '-')
    },
    {
      title: t('ui.corporate.amount', 'Amount'),
      dataIndex: 'amount',
      key: 'amount',
      render: (value) => (value !== null && value !== undefined ? `${formatAmount(value)} ${selectedContract?.currency || 'UZS'}` : '-')
    },
    {
      title: t('ui.corporate.reference', 'Reference'),
      dataIndex: 'transfer_reference',
      key: 'transfer_reference',
      render: (value) => value || '-'
    },
    {
      title: t('ui.corporate.notes', 'Notes'),
      dataIndex: 'notes',
      key: 'notes',
      ellipsis: true
    }
  ];

  // KPIs come from backend aggregates (meta.summary) so they reflect every
  // matching contract, not just the rows on the current page.
  const totalContracts = contractsTotal;
  const activeContracts = Number(contractsSummary.active || 0);
  const contractsWithDebt = Number(contractsSummary.with_debt || 0);
  const topupEligibleProducts = (selectedContract?.prices || []).filter(
    (price) => price.is_active !== false && price.is_prepayment_eligible !== false
  );

  return (
    <div>
      {unboundContracts.length > 0 ? (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message={t('ui.corporate.addresses.banner', '{{count}} contracts cover no address, so they apply to no delivery', { count: unboundContracts.length })}
          description={unboundContracts.map((contract) => `${contract.contract_number} (${contract.user_display})`).join(', ')}
          action={(
            <Button size="small" onClick={() => setAddressesContractId(unboundContracts[0].id)}>
              {t('ui.corporate.addresses.choose', 'Choose addresses')}
            </Button>
          )}
        />
      ) : null}

      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic
              title={t('ui.corporate.total_contracts', 'Total Contracts')}
              value={totalContracts}
              prefix={<BankOutlined />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic
              title={t('ui.corporate.active_contracts', 'Active Contracts')}
              value={activeContracts}
              valueStyle={{ color: '#3f8600' }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card>
            <Statistic
              title={t('ui.corporate.contracts_with_debt', 'Contracts With Debt')}
              value={contractsWithDebt}
              prefix={<DollarCircleOutlined />}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]}>
        <Col xs={24} xl={10}>
          <Card
            title={t('ui.corporate.contracts', 'Corporate Contracts')}
            extra={(
              <Space>
                <Button icon={<ReloadOutlined />} onClick={() => contractsQuery.refetch()} />
                <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenCreateModal}>
                  {t('ui.corporate.new_contract', 'New Contract')}
                </Button>
              </Space>
            )}
          >
            <Search
              placeholder={t('ui.corporate.search_contracts', 'Search by contract, customer, phone')}
              allowClear
              onSearch={setSearchText}
              onChange={(event) => setSearchText(event.target.value)}
              style={{ marginBottom: 16 }}
            />

            <Table
              rowKey="id"
              loading={contractsQuery.isLoading}
              columns={contractColumns}
              dataSource={contracts}
              pagination={{
                current: pagination.page,
                pageSize: pagination.per_page,
                total: contractsTotal,
                showSizeChanger: true,
                pageSizeOptions: ['10', '20', '50', '100'],
                showTotal: (total, range) => `${range[0]}-${range[1]} / ${total}`,
                onChange: (page, pageSize) => setPagination({ page, per_page: pageSize })
              }}
              onRow={(record) => ({
                onClick: () => setSelectedContractId(record.id),
                style: {
                  cursor: 'pointer',
                  backgroundColor: record.id === selectedContractId ? '#f0f7ff' : undefined
                }
              })}
            />
          </Card>
        </Col>

        <Col xs={24} xl={14}>
          <Card
            title={selectedContract?.name || t('ui.corporate.contract_details', 'Contract Details')}
            loading={contractDetailQuery.isLoading}
            extra={selectedContract ? (
              <Space>
                <Button onClick={handleOpenEditModal}>
                  {t('ui.common.edit', 'Edit')}
                </Button>
                <Button onClick={handleOpenPricesDrawer}>
                  {t('ui.corporate.manage_prices', 'Manage Prices')}
                </Button>
                <Button
                  type="primary"
                  disabled={topupEligibleProducts.length === 0}
                  onClick={() => {
                    topupForm.setFieldsValue({
                      product_id: topupEligibleProducts[0]?.product_id,
                      units: 1,
                    });
                    setIsTopupModalOpen(true);
                  }}
                >
                  {t('ui.corporate.topup', 'Top Up')}
                </Button>
              </Space>
            ) : null}
          >
            {!selectedContract ? (
              <div style={{ color: '#666' }}>
                {t('ui.corporate.select_contract_hint', 'Select a contract to view pricing, balances, and ledger entries.')}
              </div>
            ) : (
              <>
                <Descriptions bordered column={2} size="small">
                  <Descriptions.Item label={t('ui.corporate.contract_number', 'Contract')}>
                    {selectedContract.contract_number}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.status', 'Status')}>
                    <Tag color={statusColors[selectedContract.status] || 'default'}>
                      {selectedContract.status}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.customer', 'Customer')}>
                    {`${selectedContract.user?.first_name || ''} ${selectedContract.user?.last_name || ''}`.trim()}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.phone', 'Phone')}>
                    {selectedContract.user?.phone || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.currency', 'Currency')}>
                    {selectedContract.currency}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.period', 'Period')}>
                    {selectedContract.start_date ? selectedContract.start_date.split('T')[0] : '-'}
                    {' - '}
                    {selectedContract.end_date ? selectedContract.end_date.split('T')[0] : t('ui.corporate.open_ended', 'Open ended')}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.bank', 'Bank')}>
                    {selectedContract.bank_details?.bank_name || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.account', 'Account')}>
                    {selectedContract.bank_details?.account_number || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.legal.name', 'Legal name')}>
                    {selectedContract.legal_name || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.legal.form', 'Legal form')}>
                    {selectedContract.legal_form ? legalFormLabel(t, selectedContract.legal_form) : '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.legal.tax_id', 'Tax ID (STIR)')}>
                    {selectedContract.tax_id || '-'}
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.loyalty_points', 'Loyalty Points')}>
                    <Tag color={selectedContract.is_loyalty_points_eligible ? 'green' : 'default'}>
                      {selectedContract.is_loyalty_points_eligible
                        ? t('ui.corporate.loyalty_eligible', 'Eligible')
                        : t('ui.corporate.loyalty_ineligible', 'Not eligible')}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.debt_policy', 'Debt Policy')}>
                    <Tag color={selectedContract.allows_debt ? 'orange' : 'default'}>
                      {selectedContract.allows_debt
                        ? t('ui.corporate.debt_allowed', 'Debt allowed')
                        : t('ui.corporate.debt_disallowed', 'No debt')}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.tracking_mode', 'Tracking Mode')}>
                    <Tag color={selectedContract.tracking_mode === 'amount' ? 'orange' : 'blue'}>
                      {selectedContract.tracking_mode === 'amount'
                        ? t('ui.corporate.tracking_mode_amount', 'Money (Grocery Store)')
                        : t('ui.corporate.tracking_mode_units', 'Units (Workplace)')}
                    </Tag>
                  </Descriptions.Item>
                  <Descriptions.Item label={t('ui.corporate.addresses.label', 'Addresses')} span={2}>
                    <Space>
                      {(selectedContract.address_ids || []).length > 0 ? (
                        t('ui.corporate.addresses.count', '{{count}} addresses', { count: selectedContract.address_ids.length })
                      ) : (
                        <Tag color="red">{t('ui.corporate.addresses.unbound', 'None: applies to no delivery')}</Tag>
                      )}
                      <Button size="small" onClick={() => setAddressesContractId(selectedContract.id)}>
                        {t('ui.corporate.addresses.choose', 'Choose addresses')}
                      </Button>
                    </Space>
                  </Descriptions.Item>
                </Descriptions>

                <Divider>{t('ui.corporate.balance', 'Balance')}</Divider>

                {selectedContract.tracking_mode === 'amount' ? (
                  <Row gutter={[12, 12]}>
                    <Col xs={24} md={8}>
                      <Statistic
                        title={t('ui.corporate.outstanding_amount', 'Outstanding (debt)')}
                        value={balanceSummary.outstanding_amount || 0}
                        precision={2}
                        suffix={selectedContract.currency}
                        valueStyle={{
                          color: Number(balanceSummary.outstanding_amount || 0) > 0
                            ? '#cf1322'
                            : Number(balanceSummary.outstanding_amount || 0) < 0
                            ? '#3f8600'
                            : undefined
                        }}
                      />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic
                        title={t('ui.corporate.lifetime_charged', 'Lifetime Charged')}
                        value={balanceSummary.lifetime_charged || 0}
                        precision={2}
                        suffix={selectedContract.currency}
                      />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic
                        title={t('ui.corporate.lifetime_collected', 'Lifetime Collected')}
                        value={balanceSummary.lifetime_collected || 0}
                        precision={2}
                        suffix={selectedContract.currency}
                      />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic
                        title={t('ui.corporate.last_charged', 'Last Charged')}
                        value={balanceSummary.last_charged_at ? formatDateTimeShort(balanceSummary.last_charged_at) : '-'}
                      />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic
                        title={t('ui.corporate.last_collected', 'Last Collected')}
                        value={balanceSummary.last_collected_at ? formatDateTimeShort(balanceSummary.last_collected_at) : '-'}
                      />
                    </Col>
                  </Row>
                ) : (
                  <Row gutter={[12, 12]}>
                    <Col xs={12} md={8}>
                      <Statistic title={t('ui.corporate.tracked_products', 'Tracked Products')} value={balanceSummary.tracked_products_count || 0} />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic title={t('ui.corporate.products_reserved', 'Reserved Products')} value={balanceSummary.products_with_reservations_count || 0} />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic title={t('ui.corporate.products_in_debt', 'Products In Debt')} value={balanceSummary.products_in_debt_count || 0} valueStyle={{ color: '#cf1322' }} />
                    </Col>
                    <Col xs={12} md={8}>
                      <Statistic title={t('ui.corporate.last_topup', 'Last Topup')} value={balanceSummary.last_topup_at ? formatDateTimeShort(balanceSummary.last_topup_at) : '-'} />
                    </Col>
                  </Row>
                )}

                {selectedContract.tracking_mode !== 'amount' && (
                <Table
                  rowKey={(record) => `balance-${record.product_id}`}
                  dataSource={balanceProducts}
                  pagination={false}
                  size="small"
                  style={{ marginTop: 16 }}
                  columns={[
                    {
                      title: t('ui.corporate.product', 'Product'),
                      key: 'product',
                      render: (_, record) => (
                        <div>
                          <div>{record.product_name || `#${record.product_id}`}</div>
                          <small style={{ color: '#666' }}>{formatProductVolume(record.product_volume)}</small>
                        </div>
                      )
                    },
                    {
                      title: t('ui.corporate.business_account_price', 'Bank transfer price'),
                      dataIndex: 'business_account_unit_price',
                      key: 'business_account_unit_price',
                      render: (value, record) => renderContractPrice(value, record)
                    },
                    {
                      title: t('ui.corporate.prepaid', 'Prepaid'),
                      dataIndex: 'prepaid_units',
                      key: 'prepaid_units',
                      render: formatUnits
                    },
                    {
                      title: t('ui.corporate.reserved', 'Reserved'),
                      dataIndex: 'reserved_units',
                      key: 'reserved_units',
                      render: formatUnits
                    },
                    {
                      title: t('ui.corporate.consumed', 'Consumed'),
                      dataIndex: 'consumed_units',
                      key: 'consumed_units',
                      render: formatUnits
                    },
                    {
                      title: t('ui.corporate.available', 'Available'),
                      dataIndex: 'available_units',
                      key: 'available_units',
                      render: (value) => (
                        <span style={{ color: Number(value) < 0 ? '#cf1322' : undefined }}>
                          {formatUnits(value)}
                        </span>
                      )
                    },
                    {
                      title: t('ui.corporate.debt', 'Debt'),
                      dataIndex: 'debt_units',
                      key: 'debt_units',
                      render: (value) => (
                        <span style={{ color: Number(value) > 0 ? '#cf1322' : undefined }}>
                          {formatUnits(value)}
                        </span>
                      )
                    }
                  ]}
                  locale={{
                    emptyText: t('ui.corporate.no_balance_products', 'No prepayment-eligible products configured yet.')
                  }}
                />
                )}

                <Divider>{t('ui.corporate.price_overrides', 'Price Overrides')}</Divider>

                <Table
                  rowKey={(record) => `${record.product_id}-${record.id || 'new'}`}
                  dataSource={selectedContract.prices || []}
                  pagination={false}
                  size="small"
                  columns={[
                    {
                      title: t('ui.corporate.product', 'Product'),
                      key: 'product',
                      render: (_, record) => (
                        <div>
                          <div>{record.product_name || `#${record.product_id}`}</div>
                          <small style={{ color: '#666' }}>{formatProductVolume(record.product_volume)}</small>
                        </div>
                      )
                    },
                    {
                      title: t('ui.corporate.business_account_price', 'Bank transfer price'),
                      dataIndex: 'business_account_unit_price',
                      key: 'business_account_unit_price',
                      render: (value, record) => renderContractPrice(value, record)
                    },
                    {
                      title: t('ui.corporate.cash_price', 'Cash price'),
                      dataIndex: 'cash_unit_price',
                      key: 'cash_unit_price',
                      render: (value, record) => renderContractPrice(value, record)
                    },
                    {
                      title: t('ui.corporate.prepayment_eligible', 'Prepayment'),
                      dataIndex: 'is_prepayment_eligible',
                      key: 'is_prepayment_eligible',
                      render: (value) => <Tag color={value ? 'green' : 'default'}>{value ? 'Yes' : 'No'}</Tag>
                    },
                    {
                      title: t('ui.common.status', 'Status'),
                      dataIndex: 'is_active',
                      key: 'is_active',
                      render: (value) => <Tag color={value ? 'green' : 'default'}>{value ? 'Active' : 'Inactive'}</Tag>
                    }
                  ]}
                  locale={{
                    emptyText: t('ui.corporate.no_price_overrides', 'No contract-specific price overrides yet.')
                  }}
                />

                <Divider>{t('ui.corporate.ledger', 'Ledger')}</Divider>

                <Table
                  rowKey="id"
                  loading={contractLedgerQuery.isLoading}
                  dataSource={ledgerItems}
                  columns={ledgerColumns}
                  size="small"
                  pagination={{ pageSize: 8 }}
                  locale={{
                    emptyText: t('ui.corporate.no_ledger_entries', 'No ledger entries yet.')
                  }}
                />
              </>
            )}
          </Card>
        </Col>
      </Row>

      <Modal
        title={editingContract ? t('ui.corporate.edit_contract', 'Edit Contract') : t('ui.corporate.new_contract', 'New Contract')}
        open={isContractModalOpen}
        onCancel={closeContractModal}
        onOk={() => contractForm.submit()}
        confirmLoading={previewing || createContractMutation.isPending || updateContractMutation.isPending}
        cancelButtonProps={{ disabled: previewing }}
        width={760}
      >
        <Form form={contractForm} layout="vertical" onFinish={handleContractSubmit}>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="user_id"
                label={t('ui.corporate.customer', 'Customer')}
                rules={[{ required: true, message: t('ui.corporate.customer_required', 'Customer is required') }]}
                extra={editingContract
                  ? t('ui.corporate.locked_hint', "The customer and the number of a contract can't be changed.")
                  : undefined}
              >
                <Select
                  showSearch
                  placeholder={t('ui.corporate.select_customer', 'Select customer')}
                  optionFilterProp="children"
                  onChange={() => contractForm.setFieldsValue({ address_ids: [] })}
                  disabled={Boolean(editingContract)}
                >
                  {/* Locked on edit (O4): the contract's own contact, even one that is no longer an entity (R11). */}
                  {(editingContract ? [editingContract.user].filter(Boolean) : corporateUsers).map((user) => (
                    <Option key={user.id} value={user.id}>
                      {user.company_name || `${user.first_name || ''} ${user.last_name || ''}`.trim() || user.email || user.id}
                      {` - ${user.phone || user.email || user.id}`}
                    </Option>
                  ))}
                </Select>
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item
                name="contract_number"
                label={t('ui.corporate.contract_number', 'Contract Number')}
                rules={[{ required: true, message: t('ui.corporate.contract_number_required', 'Contract number is required') }]}
              >
                <Input disabled={Boolean(editingContract)} />
              </Form.Item>
            </Col>
          </Row>

          {!editingContract && formUserId && customerAddresses.length > 0 ? (
            <Form.Item
              name="address_ids"
              label={t('ui.corporate.addresses.title', 'Addresses this contract covers')}
              extra={t('ui.corporate.addresses.hint_create', 'The contract prices and pays only for deliveries to these addresses.')}
              rules={[{ required: true, message: t('ui.corporate.addresses.required', 'Choose at least one address') }]}
            >
              <Select mode="multiple" placeholder={t('ui.corporate.addresses.choose', 'Choose addresses')}>
                {customerAddresses.map((address) => (
                  <Option key={address.id} value={address.id}>
                    {[address.title, address.full_address].filter(Boolean).join(': ')}
                  </Option>
                ))}
              </Select>
            </Form.Item>
          ) : null}

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="name"
                label={t('ui.corporate.contract_name', 'Contract Name')}
                rules={[{ required: true, message: t('ui.corporate.contract_name_required', 'Contract name is required') }]}
              >
                <Input />
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="status" label={t('ui.corporate.status', 'Status')}>
                <Select>
                  <Option value="draft">draft</Option>
                  <Option value="active">active</Option>
                  <Option value="suspended">suspended</Option>
                  <Option value="terminated">terminated</Option>
                </Select>
              </Form.Item>
            </Col>
            <Col span={6}>
              <Form.Item name="currency" label={t('ui.corporate.currency', 'Currency')}>
                <Select>
                  <Option value="UZS">UZS</Option>
                </Select>
              </Form.Item>
            </Col>
          </Row>

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="start_date" label={t('ui.corporate.start_date', 'Start Date')}>
                <Input type="date" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="end_date" label={t('ui.corporate.end_date', 'End Date')}>
                <Input type="date" />
              </Form.Item>
            </Col>
          </Row>

          <Divider>{t('ui.corporate.bank_details', 'Bank Details')}</Divider>

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="bank_name" label={t('ui.corporate.bank', 'Bank')}>
                <Input />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="account_number" label={t('ui.corporate.account', 'Account Number')}>
                <Input />
              </Form.Item>
            </Col>
          </Row>

          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="mfo" label={t('ui.corporate.mfo', 'MFO')}>
                <Input />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="inn" label={t('ui.corporate.inn', 'INN')}>
                <Input />
              </Form.Item>
            </Col>
          </Row>

          {editingContract ? (
            <>
              <Divider>{t('ui.corporate.legal.section', 'Legal details')}</Divider>
              <div style={{ color: '#666', marginBottom: 12 }}>
                {t('ui.corporate.legal.edit_only_hint', "Filled in from the customer's data when the contract was created. Check it here.")}
              </div>
              {/* No client-side rules: `shared/contract_legal.py` decides, and its refusal is shown as sent. */}
              <Row gutter={16}>
                <Col span={12}>
                  <Form.Item name="legal_name" label={t('ui.corporate.legal.name', 'Legal name')}>
                    <Input />
                  </Form.Item>
                </Col>
                <Col span={6}>
                  <Form.Item name="legal_form" label={t('ui.corporate.legal.form', 'Legal form')}>
                    <Select
                      allowClear
                      placeholder={t('ui.corporate.legal.form_none', 'Not set')}
                      options={legalFormChoices.map((value) => ({ value, label: legalFormLabel(t, value) }))}
                    />
                  </Form.Item>
                </Col>
                <Col span={6}>
                  <Form.Item name="tax_id" label={t('ui.corporate.legal.tax_id', 'Tax ID (STIR)')}>
                    <Input />
                  </Form.Item>
                </Col>
              </Row>
            </>
          ) : null}

          <Form.Item name="notes" label={t('ui.corporate.notes', 'Notes')}>
            <TextArea rows={3} />
          </Form.Item>

          <Form.Item name="is_active" valuePropName="checked">
            <Checkbox>{t('ui.corporate.is_active', 'Contract is active')}</Checkbox>
          </Form.Item>

          <Form.Item name="is_loyalty_points_eligible" valuePropName="checked">
            <Checkbox>{t('ui.corporate.loyalty_points_eligible', 'Eligible for loyalty points')}</Checkbox>
          </Form.Item>

          <Form.Item name="allows_debt" valuePropName="checked">
            <Checkbox>{t('ui.corporate.allows_debt', 'Allow contract debt')}</Checkbox>
          </Form.Item>

          <div style={{ marginBottom: 16 }}>
            <Button onClick={handlePreviewContractOverlap} loading={previewContractOverlapMutation.isPending}>
              {t('ui.corporate.preview_overlaps', 'Preview Overlaps')}
            </Button>
          </div>

          {renderOverlapPreview(contractOverlapPreview)}
        </Form>
      </Modal>

      <ContractEndPreview
        preview={pendingEnd?.preview}
        open={Boolean(pendingEnd)}
        confirmLoading={updateContractMutation.isPending}
        onCancel={() => setPendingEnd(null)}
        onConfirm={() => {
          saveEdit(pendingEnd.contractId, pendingEnd.payload);
          setPendingEnd(null);
        }}
      />

      <ContractAddressesModal
        contractId={addressesContractId}
        open={addressesContractId != null}
        onClose={() => setAddressesContractId(null)}
      />

      <Modal
        title={t('ui.corporate.topup', 'Top Up Prepayment')}
        open={isTopupModalOpen}
        onCancel={() => {
          setIsTopupModalOpen(false);
          topupForm.resetFields();
        }}
        onOk={() => topupForm.submit()}
        confirmLoading={topupMutation.isPending}
        >
        <Form
          form={topupForm}
          layout="vertical"
          onFinish={handleTopupSubmit}
          initialValues={{ units: 1 }}
        >
          <Form.Item
            name="product_id"
            label={t('ui.corporate.product', 'Product')}
            rules={[{ required: true, message: t('ui.corporate.product_required', 'Product is required') }]}
          >
            <Select placeholder={t('ui.corporate.select_product', 'Select product')}>
              {topupEligibleProducts.map((price) => (
                <Option key={price.product_id} value={price.product_id}>
                  {price.product_name || `#${price.product_id}`}
                  {price.product_volume ? ` (${formatProductVolume(price.product_volume)})` : ''}
                </Option>
              ))}
            </Select>
          </Form.Item>
          <Form.Item
            name="units"
            label={t('ui.corporate.units', 'Units')}
            rules={[{ required: true, message: t('ui.corporate.units_required', 'Units are required') }]}
          >
            <InputNumber min={0.01} step={1} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="amount" label={t('ui.corporate.amount', 'Amount')}>
            <InputNumber min={0} step={1000} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="transfer_ref" label={t('ui.corporate.reference', 'Transfer Reference')}>
            <Input />
          </Form.Item>
          <Form.Item name="notes" label={t('ui.corporate.notes', 'Notes')}>
            <TextArea rows={3} />
          </Form.Item>
        </Form>
      </Modal>

      <Drawer
        title={t('ui.corporate.manage_prices', 'Manage Contract Prices')}
        open={isPricesDrawerOpen}
        onClose={() => {
          setIsPricesDrawerOpen(false);
          setPricesOverlapPreview(null);
        }}
        width={720}
        extra={(
          <Space>
            <Button onClick={handlePreviewPricesOverlap} loading={previewPricesOverlapMutation.isPending}>
              {t('ui.corporate.preview_overlaps', 'Preview Overlaps')}
            </Button>
            <Button
              type="primary"
              onClick={() => pricesForm.submit()}
              loading={updatePricesMutation.isPending}
            >
              {t('ui.common.save', 'Save')}
            </Button>
          </Space>
        )}
      >
        <div style={{ marginBottom: 16 }}>
          {renderOverlapPreview(pricesOverlapPreview)}
        </div>
        <Form
          form={pricesForm}
          layout="vertical"
          onFinish={handlePricesSubmit}
          onValuesChange={() => setBankPriceRefusedFor(null)}
        >
          <Form.List name="prices">
            {(fields, { add, remove }) => (
              <>
                {fields.map((field) => (
                  <Card
                    key={field.key}
                    size="small"
                    style={{ marginBottom: 12 }}
                    title={`${t('ui.corporate.price_override', 'Price Override')} #${field.name + 1}`}
                    extra={(
                      <Button type="link" danger onClick={() => remove(field.name)}>
                        {t('ui.common.remove', 'Remove')}
                      </Button>
                    )}
                  >
                    <Row gutter={16}>
                      <Col span={24}>
                        <Form.Item
                          {...field}
                          name={[field.name, 'product_id']}
                          label={t('ui.corporate.product', 'Product')}
                          rules={[{ required: true, message: t('ui.corporate.product_required', 'Product is required') }]}
                        >
                          <Select showSearch optionFilterProp="children">
                            {availableProducts.map((product) => (
                              <Option key={product.id} value={product.id}>
                                {product.name}
                              </Option>
                            ))}
                          </Select>
                        </Form.Item>
                      </Col>
                    </Row>

                    <Form.Item
                      noStyle
                      shouldUpdate={(previous, next) => (
                        previous.prices?.[field.name]?.product_id !== next.prices?.[field.name]?.product_id
                        || previous.prices?.[field.name]?.business_account_unit_price
                          !== next.prices?.[field.name]?.business_account_unit_price
                      )}
                    >
                      {() => {
                        const productId = pricesForm.getFieldValue(['prices', field.name, 'product_id']);
                        const bankPrice = pricesForm.getFieldValue(['prices', field.name, 'business_account_unit_price']);
                        const placeholder = cataloguePlaceholder(productId);
                        // Not on the backend's bank-price list: an empty bank price stays empty; a stored one stays
                        // editable so the admin can empty it. The refused row shows the same sentence as its error.
                        const cashOnly = productId != null && bankPriceProductsQuery.isSuccess
                          && !bankPriceProductIds.has(productId);
                        const refused = productId != null && productId === bankPriceRefusedFor;
                        return (
                          <Row gutter={16}>
                            <Col span={12}>
                              <Form.Item
                                name={[field.name, 'business_account_unit_price']}
                                label={t('ui.corporate.business_account_price', 'Bank transfer price')}
                                validateStatus={refused ? 'error' : undefined}
                                help={refused ? bankPriceCashOnlyText : undefined}
                                extra={cashOnly && !refused ? bankPriceCashOnlyText : undefined}
                              >
                                <InputNumber
                                  min={0}
                                  step={100}
                                  style={{ width: '100%' }}
                                  placeholder={placeholder}
                                  disabled={cashOnly && (bankPrice === null || bankPrice === undefined)}
                                />
                              </Form.Item>
                            </Col>
                            <Col span={12}>
                              <Form.Item
                                name={[field.name, 'cash_unit_price']}
                                label={t('ui.corporate.cash_price', 'Cash price')}
                              >
                                <InputNumber min={0} step={100} style={{ width: '100%' }} placeholder={placeholder} />
                              </Form.Item>
                            </Col>
                          </Row>
                        );
                      }}
                    </Form.Item>

                    <Row gutter={16}>
                      <Col span={12}>
                        <Form.Item
                          {...field}
                          name={[field.name, 'is_prepayment_eligible']}
                          valuePropName="checked"
                        >
                          <Checkbox>{t('ui.corporate.prepayment_eligible', 'Prepayment eligible')}</Checkbox>
                        </Form.Item>
                      </Col>
                      <Col span={12}>
                        <Form.Item
                          {...field}
                          name={[field.name, 'is_active']}
                          valuePropName="checked"
                        >
                          <Checkbox>{t('ui.corporate.is_active', 'Active')}</Checkbox>
                        </Form.Item>
                      </Col>
                    </Row>

                    <Form.Item
                      {...field}
                      name={[field.name, 'notes']}
                      label={t('ui.corporate.notes', 'Notes')}
                    >
                      <Input />
                    </Form.Item>
                  </Card>
                ))}

                <Button
                  type="dashed"
                  block
                  icon={<PlusOutlined />}
                  onClick={() => add({ is_prepayment_eligible: true, is_active: true })}
                >
                  {t('ui.corporate.add_price_override', 'Add Price Override')}
                </Button>
              </>
            )}
          </Form.List>
        </Form>
      </Drawer>
    </div>
  );
};

export default CorporateContracts;
