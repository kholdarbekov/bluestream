import { useState } from 'react';
import { Link } from 'react-router-dom';
import { usePageSize } from '../hooks/useAdminUiSettings';
import { useClientSetting } from '../hooks/useClientSettings';
import {
  Table,
  Card,
  Input,
  Button,
  Space,
  Tag,
  Dropdown,
  Modal,
  Form,
  Select,
  InputNumber,
  Row,
  Col,
  Statistic,
  message,
  Upload,
  Image,
  Switch,
  Divider,
  Avatar,
  Tabs,
  Alert,
  Descriptions,
  Collapse,
} from 'antd';
import {
  ShoppingOutlined,
  MoreOutlined,
  PlusOutlined,
  EditOutlined,
  DeleteOutlined,
  EyeOutlined,
  DollarOutlined,
  ExportOutlined,
  WarningOutlined,
  BarcodeOutlined,
  TagsOutlined,
  InboxOutlined,
  UploadOutlined,
  DownloadOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { useQuery, useMutation, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import adminService from '../services/adminService';
import { useTranslation } from 'react-i18next';
import { formatLocalDate, formatCalendarDate } from '../utils/dateUtils';
import { formatMoneyUZS } from '../utils/formatMoney';
import { apiErrorCode, extractApiErrorMessages } from '../utils/apiError';
import { productRefusalText } from '../utils/productRefusals';
import { imageRefusalText } from '../utils/imageRefusals';

const { Option } = Select;
const { TextArea } = Input;

const PRODUCT_STATUS_OPTIONS = ['active', 'inactive', 'out_of_stock', 'discontinued'];
const MARKING_CODE_STATUS_OPTIONS = ['available', 'reserved', 'used', 'archived'];
// Filter-only list: includes composite utilisation sub-filters that narrow AVAILABLE codes by
// tax_committee_utilised_at. These are NOT real statuses, so the Edit-Code setter keeps the list above.
const MARKING_CODE_STATUS_FILTER_OPTIONS = [
  'available',
  'available_unutilised',
  'available_pre_utilised',
  'reserved',
  'used',
  'archived',
];
const MARKING_CODE_STATUS_LABELS = {
  available: 'Available',
  available_unutilised: 'Available (not utilised)',
  available_pre_utilised: 'Available (pre-utilised)',
  reserved: 'Reserved',
  used: 'Used',
  archived: 'Archived',
};

// The colour of the backend's one answer to "is it low, or out?" (`stock_ownership.stock_status`, spec 2026-11-18
// §6.22). The page holds no stock rule of its own.
const STOCK_STATUS_COLORS = {
  in_stock: 'green',
  low_stock: 'orange',
  out_of_stock: 'red',
  not_tracked: 'default',
};
// The "Low Stock Items" tile counts the products the backend calls low or out.
const NEEDS_STOCK = new Set(['low_stock', 'out_of_stock']);

const getProductStatusColor = (status) => {
  switch (status) {
    case 'active':
      return 'green';
    case 'inactive':
      return 'red';
    case 'out_of_stock':
      return 'orange';
    case 'discontinued':
      return 'default';
    default:
      return 'default';
  }
};

const getMarkingCodeStatusColor = (status) => {
  switch (status) {
    case 'available':
      return 'green';
    case 'reserved':
      return 'orange';
    case 'used':
      return 'blue';
    case 'archived':
      return 'default';
    default:
      return 'default';
  }
};

const getMarkingCodeStatusLabel = (t, status) =>
  t(`ui.products.marking_code_status_${status}`, {
    // eslint-disable-next-line security/detect-object-injection
    defaultValue: MARKING_CODE_STATUS_LABELS[status] || status,
  });

const downloadBlob = (blob, filename) => {
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.URL.revokeObjectURL(url);
};

const Products = () => {
  const defaultPageSize = usePageSize();
  // The server's own upload limit (Settings > Security > Largest upload, bytes): a photo the server would refuse is
  // refused here first. Unpublished (the settings request failed): no check here, the server still refuses it.
  const maxUploadBytes = useClientSetting('MAX_CONTENT_LENGTH');
  const { t } = useTranslation('products');
  const queryClient = useQueryClient();

  const [searchText, setSearchText] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [selectedProduct, setSelectedProduct] = useState(null);
  const [isDetailModalVisible, setIsDetailModalVisible] = useState(false);
  const [isCreateModalVisible, setIsCreateModalVisible] = useState(false);
  const [isEditModalVisible, setIsEditModalVisible] = useState(false);
  const [isCreateCodesModalVisible, setIsCreateCodesModalVisible] = useState(false);
  const [isEditCodeModalVisible, setIsEditCodeModalVisible] = useState(false);
  const [selectedMarkingCode, setSelectedMarkingCode] = useState(null);
  const [pagination, setPagination] = useState({ page: 1, per_page: defaultPageSize });
  const [markingCodesPagination, setMarkingCodesPagination] = useState({ page: 1, per_page: 25 });
  const [markingCodeSearch, setMarkingCodeSearch] = useState('');
  const [markingCodeStatusFilter, setMarkingCodeStatusFilter] = useState('');
  const [createFileList, setCreateFileList] = useState([]);
  const [editFileList, setEditFileList] = useState([]);
  const [csvFileList, setCsvFileList] = useState([]);
  const [uploadingCreate, setUploadingCreate] = useState(false);
  const [uploadingEdit, setUploadingEdit] = useState(false);

  const [createForm] = Form.useForm();
  const [editForm] = Form.useForm();
  const [createCodesForm] = Form.useForm();
  const [editCodeForm] = Form.useForm();

  // For a marking-code product the backend derives stock_quantity from the
  // available marking-code pool and refuses a hand-typed change, so the edit
  // form locks the field. Watching the form's own switch rather than the loaded
  // product keeps the lock in step with the value the submit would establish —
  // the same value the backend guard reads (`_stock_is_derived` reads the payload).
  const editRequiresMarkingCodes = Form.useWatch('requires_marking_codes', editForm);
  const createCategoryId = Form.useWatch('category_id', createForm);
  const editCategoryId = Form.useWatch('category_id', editForm);

  const { data: categoriesData } = useQuery({
    queryKey: ['categories'],
    queryFn: () => adminService.getCategories({ per_page: 100 }),
    staleTime: 5 * 60 * 1000,
  });

  const categories = categoriesData?.data?.items || [];
  const categoryKind = (categoryId) => categories.find((category) => category.id === categoryId)?.kind;

  // Is the open form an accessory's (spec 2026-11-18 §6.23)? A saved product answers with its published
  // `is_accessory`; a new product, or one the admin is moving to another category, with the chosen category's
  // published `kind`. The page holds no rule of its own.
  const formIsAccessory = (form) => {
    const isEdit = form === editForm;
    const categoryId = isEdit ? editCategoryId : createCategoryId;
    if (isEdit && selectedProduct && (categoryId === undefined || categoryId === selectedProduct.category_id)) {
      return Boolean(selectedProduct.is_accessory);
    }
    return categoryKind(categoryId) === 'accessory';
  };

  const { data, isLoading } = useQuery({
    queryKey: ['products', pagination, searchText, categoryFilter, statusFilter],

    queryFn: () =>
      adminService.getProducts({
        page: pagination.page,
        per_page: pagination.per_page,
        search: searchText,
        category_id: categoryFilter || undefined,
        status: statusFilter || undefined,
      }),

    placeholderData: keepPreviousData,
  });

  const {
    data: markingCodesData,
    isLoading: isMarkingCodesLoading,
    refetch: refetchMarkingCodes,
  } = useQuery({
    queryKey: ['product-marking-codes', selectedProduct?.id, markingCodesPagination, markingCodeSearch, markingCodeStatusFilter],

    queryFn: () =>
      adminService.listProductMarkingCodes(selectedProduct.id, {
        page: markingCodesPagination.page,
        per_page: markingCodesPagination.per_page,
        search: markingCodeSearch,
        status: markingCodeStatusFilter || undefined,
      }),

    enabled: Boolean(selectedProduct?.id && isDetailModalVisible),
    placeholderData: keepPreviousData,
  });

  const syncSelectedProduct = (product) => {
    if (!product) {
      return;
    }
    setSelectedProduct(product);
    queryClient.setQueryData(['products', pagination, searchText, categoryFilter, statusFilter], (current) => {
      if (!current?.data?.items) {
        return current;
      }
      return {
        ...current,
        data: {
          ...current.data,
          items: current.data.items.map((item) => (item.id === product.id ? product : item)),
        },
      };
    });
  };

  const invalidateProductQueries = () => {
    queryClient.invalidateQueries({
      queryKey: ['products'],
    });
    if (selectedProduct?.id) {
      queryClient.invalidateQueries({
        queryKey: ['product-marking-codes', selectedProduct.id],
      });
    }
  };

  // The coded refusals of a save, in the admin's language (the bottle-trip setting's two here, the accessory and
  // van-stock ones from productRefusals.js); any other failure keeps its own message.
  const productSaveErrorMessage = (error, fallback) => {
    const coded = productRefusalText(t, error);
    if (coded) return coded;
    const code = apiErrorCode(error);
    if (code === 'TRIP_UNIT_ON_RETURNABLE') {
      return t(
        'ui.products.trip_unit_on_returnable',
        'Untick the trip setting before making a product returnable.'
      );
    }
    if (code === 'TRIP_UNIT_SETTING_BLOCKED') {
      const trips = (error?.response?.data?.details?.open_trips || [])
        .map((trip) => `${trip.driver_name} (#${String(trip.session_ref).slice(0, 8)})`)
        .join(', ');
      return t('ui.products.trip_unit_setting_blocked', {
        defaultValue: 'Close these open trips first: {{trips}}',
        trips,
      });
    }
    return extractApiErrorMessages(error, fallback)[0];
  };

  const createProductMutation = useMutation({
    mutationFn: (productData) => adminService.createProduct(productData),

    onSuccess: () => {
      message.success(t('ui.products.created_success', 'Product created successfully'));
      queryClient.invalidateQueries({
        queryKey: ['products'],
      });
      setIsCreateModalVisible(false);
      createForm.resetFields();
      setCreateFileList([]);
    },

    onError: (error) => {
      message.error(productSaveErrorMessage(error, t('ui.products.create_failed', 'Failed to create product')));
    },
  });

  const updateProductMutation = useMutation({
    mutationFn: ({ productId, productData }) => adminService.updateProduct(productId, productData),

    onSuccess: (response) => {
      const updatedProduct = response?.data?.product;
      message.success(t('ui.products.updated_success', 'Product updated successfully'));
      invalidateProductQueries();
      if (updatedProduct) {
        syncSelectedProduct(updatedProduct);
      }
      setIsEditModalVisible(false);
      editForm.resetFields();
      setEditFileList([]);
    },

    onError: (error) => {
      message.error(productSaveErrorMessage(error, t('ui.products.update_failed', 'Failed to update product')));
    },
  });

  const deleteProductMutation = useMutation({
    mutationFn: (productId) => adminService.deleteProduct(productId),

    onSuccess: () => {
      message.success(t('ui.products.deleted_success', 'Product deleted successfully'));
      queryClient.invalidateQueries({
        queryKey: ['products'],
      });
    },

    onError: (error) => {
      const errors = extractApiErrorMessages(error, t('ui.products.delete_failed', 'Failed to delete product'));
      message.error(errors[0]);
    },
  });

  const createMarkingCodesMutation = useMutation({
    mutationFn: (payload) => adminService.createProductMarkingCodes(selectedProduct.id, payload),

    onSuccess: (response) => {
      const createdCount = response?.data?.created || response?.data?.codes?.length || 0;
      message.success(
        t('ui.products.marking_codes_created', '{{count}} marking codes created', { count: createdCount }),
      );
      queryClient.invalidateQueries({
        queryKey: ['products'],
      });
      queryClient.invalidateQueries({
        queryKey: ['product-marking-codes', selectedProduct.id],
      });
      createCodesForm.resetFields();
      setIsCreateCodesModalVisible(false);
    },

    onError: (error) => {
      const errors = extractApiErrorMessages(error, t('ui.products.marking_codes_create_failed', 'Failed to create marking codes'));
      message.error(errors[0]);
    },
  });

  const updateMarkingCodeMutation = useMutation({
    mutationFn: ({ markingCodeId, payload }) => adminService.updateProductMarkingCode(selectedProduct.id, markingCodeId, payload),

    onSuccess: () => {
      message.success(t('ui.products.marking_code_updated', 'Marking code updated successfully'));
      queryClient.invalidateQueries({
        queryKey: ['products'],
      });
      queryClient.invalidateQueries({
        queryKey: ['product-marking-codes', selectedProduct.id],
      });
      editCodeForm.resetFields();
      setSelectedMarkingCode(null);
      setIsEditCodeModalVisible(false);
    },

    onError: (error) => {
      const errors = extractApiErrorMessages(error, t('ui.products.marking_code_update_failed', 'Failed to update marking code'));
      message.error(errors[0]);
    },
  });

  const importMarkingCodesMutation = useMutation({
    mutationFn: (file) => adminService.importProductMarkingCodesCsv(selectedProduct.id, file),

    onSuccess: (response) => {
      const payload = response?.data || {};
      message.success(
        t('ui.products.marking_codes_imported', '{{count}} marking codes imported', {
          count: payload.created || 0,
        }),
      );
      queryClient.invalidateQueries({
        queryKey: ['products'],
      });
      queryClient.invalidateQueries({
        queryKey: ['product-marking-codes', selectedProduct.id],
      });
      setCsvFileList([]);

      if (payload.invalid_rows?.length) {
        Modal.info({
          title: t('ui.products.marking_code_import_issues', 'CSV import completed with issues'),
          width: 720,
          content: (
            <div style={{ maxHeight: 320, overflow: 'auto' }}>
              {payload.invalid_rows.map((row) => (
                <div key={`${row.row || 'global'}-${row.reason || 'issue'}`} style={{ marginBottom: 12 }}>
                  <strong>{row.row ? `Row ${row.row}` : 'File issue'}:</strong> {row.reason}
                  {row.codes?.length ? <div>{row.codes.join(', ')}</div> : null}
                </div>
              ))}
            </div>
          ),
        });
      }
    },

    onError: (error) => {
      const errors = extractApiErrorMessages(error, t('ui.products.marking_codes_import_failed', 'Failed to import marking codes'));
      message.error(errors[0]);
    },
  });

  const products = data?.data?.items || [];
  const totalProducts = data?.meta?.total || 0;
  const lowStockProducts = products.filter((product) => NEEDS_STOCK.has(product.stock_status)).length;
  const totalValue = products.reduce(
    (sum, product) => sum + Number((product.price ?? product.base_price ?? 0) * (product.stock_quantity || 0)),
    0,
  );
  const productsWithFiscalization = products.filter((product) => product.fiscalization_enabled).length;
  const lowMarkingCodeProducts = products.filter((product) => product.marking_codes_low_stock).length;

  const markingCodes = markingCodesData?.data?.items || [];
  const markingCodeSummary = markingCodesData?.data?.summary || selectedProduct?.marking_code_counts || {};

  const prepareProductData = (values) => {
    const {
      name_ru,
      description_ru,
      name_en,
      description_en,
      ...baseValues
    } = values;

    const dataPayload = { ...baseValues };
    const translations = {
      name: {},
      description: {},
    };

    if (name_ru) translations.name.ru = name_ru;
    if (name_en) translations.name.en = name_en;
    if (description_ru) translations.description.ru = description_ru;
    if (description_en) translations.description.en = description_en;

    if (Object.keys(translations.name).length || Object.keys(translations.description).length) {
      dataPayload.translations = translations;
    }

    return dataPayload;
  };

  const openProductEditModal = (product) => {
    setSelectedProduct(product);
    editForm.setFieldsValue({
      name: product.name,
      description: product.description,
      name_ru: product.name_translations?.ru || '',
      description_ru: product.description_translations?.ru || '',
      name_en: product.name_translations?.en || '',
      description_en: product.description_translations?.en || '',
      category_id: product.category_id,
      sku: product.sku,
      price: product.price,
      stock_quantity: product.stock_quantity,
      min_order_quantity: product.min_order_quantity ?? 1,
      volume: product.volume,
      status: product.status,
      is_featured: product.is_featured,
      // An accessory is never a try-out (the backend refuses one); the locked switch says so and sends off.
      is_tryout_eligible: product.is_accessory ? false : product.is_tryout_eligible !== false,
      in_sales_stock_check: Boolean(product.in_sales_stock_check),
      cash_only: Boolean(product.cash_only),
      suggest_at_checkout: Boolean(product.suggest_at_checkout),
      min_stock_level: product.min_stock_level ?? 0,
      tracks_returnable_bottles: Boolean(product.tracks_returnable_bottles),
      returnable_bottles_per_unit: product.returnable_bottles_per_unit || 0,
      // The switch draws the backend's published answer (returnable or one-way); the page holds no rule of its own.
      counted_on_bottle_trip: Boolean(product.on_driver_trip),
      barcode: product.barcode,
      spic: product.spic,
      package_code: product.package_code,
      units: product.units,
      vat_percent: product.vat_percent,
      fiscalization_enabled: Boolean(product.fiscalization_enabled),
      requires_marking_codes: Boolean(product.requires_marking_codes),
    });
    if (product.image_url) {
      setEditFileList([
        {
          uid: '-1',
          name: 'current-image',
          status: 'done',
          url: product.image_url,
        },
      ]);
    } else {
      setEditFileList([]);
    }
    setIsEditModalVisible(true);
  };

  const handleViewProduct = (product) => {
    setSelectedProduct(product);
    setMarkingCodesPagination({ page: 1, per_page: 25 });
    setMarkingCodeSearch('');
    setMarkingCodeStatusFilter('');
    setIsDetailModalVisible(true);
  };

  const handleDeleteProduct = (product) => {
    Modal.confirm({
      title: t('ui.products.delete_product_title', 'Delete product'),
      content: `${t('ui.products.delete_product_confirm', 'Delete product')} "${product.name}"?`,
      icon: <WarningOutlined />,
      okText: t('ui.products.delete', 'Delete'),
      okType: 'danger',
      onOk: () => deleteProductMutation.mutate(product.id),
    });
  };

  // Who owns the stock number the open form shows, when the admin may not type it: `van_stock` for a saved product
  // the backend publishes as van stock (`stock_owner`) or a new product in an accessory category, `marking_codes`
  // while the edit form's marking-code switch is on (the payload `_stock_is_derived` reads), else null.
  const stockLockFor = (form) => {
    if (form !== editForm) return formIsAccessory(form) ? 'van_stock' : null;
    if (selectedProduct?.stock_owner === 'van_stock') return 'van_stock';
    return editRequiresMarkingCodes ? 'marking_codes' : null;
  };

  // A locked stock number is never sent: the backend owns it, and an echo of the value the modal opened with is
  // refused once a delivery or a receipt has moved it (PRODUCT_STOCK_MANAGED_BY_VAN_STOCK on a mere rename).
  const withoutLockedStock = (form, data) => {
    if (!stockLockFor(form)) return data;
    const { stock_quantity: _locked, ...rest } = data;
    return rest;
  };

  // A product the backend publishes as locked on the trip (a returnable bottle) never sends the setting.
  const withoutLockedTripSetting = (data) => {
    if (!selectedProduct?.on_driver_trip_locked) return data;
    const { counted_on_bottle_trip: _locked, ...rest } = data;
    return rest;
  };

  const handleCreateSubmit = async (values) => {
    try {
      let imageUrl = null;

      if (createFileList.length > 0 && createFileList[0].originFileObj) {
        setUploadingCreate(true);
        const uploadResponse = await adminService.uploadImage(createFileList[0].originFileObj, {
          folder: 'products',
          resize: true,
          max_width: 800,
          max_height: 800,
        });
        if (uploadResponse.success && uploadResponse.data?.url) {
          imageUrl = uploadResponse.data.url;
        }
      }

      createProductMutation.mutate({
        ...withoutLockedStock(createForm, prepareProductData(values)),
        images: imageUrl ? [imageUrl] : [],
      });
    } catch (error) {
      message.error(imageRefusalText(t, error) ?? t('ui.products.image_upload_failed', 'Image upload failed'));
    } finally {
      setUploadingCreate(false);
    }
  };

  const handleEditSubmit = async (values) => {
    try {
      let images = selectedProduct?.images || [];

      if (editFileList.length > 0 && editFileList[0].originFileObj) {
        setUploadingEdit(true);
        const uploadResponse = await adminService.uploadImage(editFileList[0].originFileObj, {
          folder: 'products',
          resize: true,
          max_width: 800,
          max_height: 800,
        });
        if (uploadResponse.success && uploadResponse.data?.url) {
          images = [uploadResponse.data.url];
        }
      } else if (editFileList.length === 0) {
        images = [];
      }

      updateProductMutation.mutate({
        productId: selectedProduct.id,
        productData: {
          ...withoutLockedTripSetting(withoutLockedStock(editForm, prepareProductData(values))),
          images,
        },
      });
    } catch (error) {
      message.error(imageRefusalText(t, error) ?? t('ui.products.image_upload_failed', 'Image upload failed'));
    } finally {
      setUploadingEdit(false);
    }
  };

  const handleCreateCodesSubmit = (values) => {
    const codes = (values.codes || '')
      .split(/\r?\n/)
      .map((item) => item.trim())
      .filter(Boolean);

    createMarkingCodesMutation.mutate({
      codes,
      notes: values.notes,
    });
  };

  const handleEditCode = (markingCode) => {
    setSelectedMarkingCode(markingCode);
    editCodeForm.setFieldsValue({
      code: markingCode.code,
      status: markingCode.status,
      notes: markingCode.notes,
    });
    setIsEditCodeModalVisible(true);
  };

  const handleArchiveCode = (markingCode) => {
    Modal.confirm({
      title: t('ui.products.archive_marking_code', 'Archive marking code'),
      content: markingCode.code,
      okText: t('ui.common.archive', 'Archive'),
      okType: 'danger',
      onOk: () =>
        updateMarkingCodeMutation.mutate({
          markingCodeId: markingCode.id,
          payload: { status: 'archived' },
        }),
    });
  };

  const handleRestoreCode = (markingCode) => {
    updateMarkingCodeMutation.mutate({
      markingCodeId: markingCode.id,
      payload: { status: 'available' },
    });
  };

  const handleImportCsv = () => {
    const file = csvFileList[0]?.originFileObj;
    if (!file) {
      message.warning(t('ui.products.select_csv_file', 'Select a CSV file first'));
      return;
    }
    importMarkingCodesMutation.mutate(file);
  };

  const handleExportCsv = async () => {
    if (!selectedProduct?.id) {
      return;
    }

    try {
      const blob = await adminService.exportProductMarkingCodes(selectedProduct.id, {
        status: markingCodeStatusFilter || undefined,
      });
      downloadBlob(blob, `product-${selectedProduct.id}-marking-codes.csv`);
    } catch (error) {
      const errors = extractApiErrorMessages(error, t('ui.products.export_failed', 'Export failed'));
      message.error(errors[0]);
    }
  };

  const uploadImageProps = (fileList, setFileList) => ({
    name: 'file',
    multiple: false,
    listType: 'picture-card',
    fileList,
    beforeUpload: (file) => {
      const isImage = file.type.startsWith('image/');
      if (!isImage) {
        message.error(t('ui.products.only_images_allowed', 'Only image files are allowed'));
        return Upload.LIST_IGNORE;
      }
      if (maxUploadBytes && file.size > maxUploadBytes) {
        message.error(t('ui.products.image_too_large', 'Image is too large'));
        return Upload.LIST_IGNORE;
      }
      return false;
    },
    onChange: ({ fileList: nextFileList }) => setFileList(nextFileList),
    onRemove: () => setFileList([]),
  });

  const markingCodeUploadProps = {
    multiple: false,
    accept: '.csv,text/csv',
    fileList: csvFileList,
    beforeUpload: (file) => {
      const isCsv = file.type === 'text/csv' || file.name.toLowerCase().endsWith('.csv');
      if (!isCsv) {
        message.error(t('ui.products.only_csv_allowed', 'Only CSV files are allowed'));
        return Upload.LIST_IGNORE;
      }
      return false;
    },
    onChange: ({ fileList }) => setCsvFileList(fileList.slice(-1)),
    onRemove: () => setCsvFileList([]),
  };

  // The one drawing of a product's stock, in the list and in the details. The tag is what is left to sell; an accessory
  // also says what is on hand and where (`stock_places`), the numbers a load or a delivery moves: the tag already fell
  // when the order was placed, so a delivery never changes it.
  const renderStock = (record) => {
    const places = record.stock_places;
    const where = places ? { n: places.on_hand, warehouse: places.warehouse, vans: places.on_vans, moving: places.in_transit } : null;
    return (
      <Space direction="vertical" size={2}>
        <Space size={0}>
          <Tag color={STOCK_STATUS_COLORS[record.stock_status] || 'default'}>{record.available_quantity ?? '—'}</Tag>
          {places ? <small>{t('ui.products.stock_left_to_sell', 'left to sell')}</small> : null}
        </Space>
        {places ? (
          <small style={{ color: 'rgba(0, 0, 0, 0.65)' }}>
            {places.in_transit > 0
              ? t('ui.products.stock_on_hand_moving', '{{n}} on hand: warehouse {{warehouse}}, vans {{vans}}, between vans {{moving}}', where)
              : t('ui.products.stock_on_hand', '{{n}} on hand: warehouse {{warehouse}}, vans {{vans}}', where)}
          </small>
        ) : null}
        {record.over_promised > 0 ? (
          <small style={{ color: '#cf1322' }}>
            {t('ui.products.over_promised', '{{count}} promised beyond stock', { count: record.over_promised })}
          </small>
        ) : null}
      </Space>
    );
  };

  const columns = [
    {
      title: t('ui.products.image', 'Image'),
      dataIndex: 'image_url',
      key: 'image',
      width: 88,
      render: (imageUrl, record) => (
        <Avatar shape="square" size={52} src={imageUrl} icon={<ShoppingOutlined />} alt={record.name} />
      ),
    },
    {
      title: t('ui.products.product_name', 'Product'),
      dataIndex: 'name',
      key: 'name',
      render: (text, record) => (
        <div>
          <div style={{ fontWeight: 600 }}>{text}</div>
          <small style={{ color: '#666' }}>{t('ui.products.sku', 'SKU')}: {record.sku || '—'}</small>
          {/* The backend's own answer (serialize_product_admin ->
              ReplenishmentService.in_stock_check_list), never `flag && is_active`
              re-derived here: membership of the agent's stock list is the query's
              rule, and a copy of it in JSX is the copy that drifts. The column is
              what the SWITCH writes and shows; this is what the LIST contains. */}
          {record.in_agent_stock_list ? (
            <div style={{ marginTop: 4 }}>
              <Tag color="geekblue">{t('ui.products.sales_stock_check_tag', 'Stock check')}</Tag>
            </div>
          ) : null}
        </div>
      ),
    },
    {
      title: t('ui.products.category', 'Category'),
      dataIndex: 'category_id',
      key: 'category_id',
      width: 150,
      render: (categoryId) => {
        const category = categories.find((item) => item.id === categoryId);
        return <Tag color="blue">{category?.name || `ID: ${categoryId}`}</Tag>;
      },
    },
    {
      title: t('ui.products.price', 'Price'),
      dataIndex: 'catalogue_unit_price',
      key: 'price',
      width: 120,
      render: (price) => <span style={{ fontWeight: 600, color: '#52c41a' }}>{formatMoneyUZS(price)}</span>,
    },
    {
      title: t('ui.products.stock', 'Stock'),
      // The number `stock_status` judges (`available_quantity`: an accessory's units left to sell, tracked water's
      // stock), so the colour always belongs to the number beside it.
      dataIndex: 'available_quantity',
      key: 'stock_quantity',
      width: 170,
      render: (_, record) => renderStock(record),
    },
    {
      title: t('ui.products.fiscal_profile', 'Fiscal'),
      key: 'fiscal',
      width: 220,
      render: (_, record) => (
        <Space direction="vertical" size={4}>
          <Space size={4} wrap>
            {record.fiscalization_enabled ? <Tag color="processing">{t('ui.products.fiscal_enabled', 'Fiscal enabled')}</Tag> : null}
            {record.requires_marking_codes ? <Tag color="purple">{t('ui.products.marked_product', 'Marked')}</Tag> : null}
            {record.marking_codes_low_stock ? <Tag color="error">{t('ui.products.low_marking_stock', 'Low labels')}</Tag> : null}
          </Space>
          {record.requires_marking_codes ? (
            <small style={{ color: '#666' }}>
              {t('ui.products.available_codes', 'Available codes')}: {record.marking_code_counts?.available || 0}
            </small>
          ) : (
            <small style={{ color: '#999' }}>{t('ui.products.no_marking_codes_required', 'No labels required')}</small>
          )}
        </Space>
      ),
    },
    {
      title: t('ui.products.status', 'Status'),
      dataIndex: 'status',
      key: 'status',
      width: 120,
      render: (status) => <Tag color={getProductStatusColor(status)}>{t(`ui.products.status_${status}`, status)}</Tag>,
    },
    {
      title: t('ui.products.created', 'Created'),
      dataIndex: 'created_at',
      key: 'created_at',
      width: 140,
      render: (date) => formatLocalDate(date),
    },
    {
      title: t('ui.products.actions', 'Actions'),
      key: 'actions',
      width: 100,
      render: (_, record) => (
        <Dropdown
          trigger={['click']}
          menu={{
            items: [
              {
                key: 'view',
                label: t('ui.products.view_details', 'View Details'),
                icon: <EyeOutlined />,
                onClick: () => handleViewProduct(record),
              },
              {
                key: 'edit',
                label: t('ui.products.edit_product', 'Edit Product'),
                icon: <EditOutlined />,
                onClick: () => openProductEditModal(record),
              },
              { type: 'divider' },
              {
                key: 'delete',
                label: t('ui.products.delete_product', 'Delete Product'),
                icon: <DeleteOutlined />,
                danger: true,
                onClick: () => handleDeleteProduct(record),
              },
            ],
          }}
        >
          <Button type="text" icon={<MoreOutlined />} />
        </Dropdown>
      ),
    },
  ];

  const markingCodeColumns = [
    {
      title: t('ui.products.marking_code', 'Marking Code'),
      dataIndex: 'code',
      key: 'code',
      render: (code) => <span style={{ fontFamily: 'monospace' }}>{code}</span>,
    },
    {
      title: t('ui.products.status', 'Status'),
      dataIndex: 'status',
      key: 'status',
      width: 130,
      render: (status) => (
        <Tag color={getMarkingCodeStatusColor(status)}>
          {getMarkingCodeStatusLabel(t, status)}
        </Tag>
      ),
    },
    {
      title: t('ui.products.notes', 'Notes'),
      dataIndex: 'notes',
      key: 'notes',
      render: (value) => value || '—',
    },
    {
      title: t('ui.products.created', 'Created'),
      dataIndex: 'created_at',
      key: 'created_at',
      width: 160,
      render: (value) => formatLocalDate(value),
    },
    {
      title: t('ui.products.used_at', 'Used'),
      dataIndex: 'used_at',
      key: 'used_at',
      width: 160,
      render: (value) => (value ? formatLocalDate(value) : '—'),
    },
    {
      title: t('ui.products.actions', 'Actions'),
      key: 'actions',
      width: 180,
      render: (_, record) => (
        <Space>
          <Button type="link" onClick={() => handleEditCode(record)}>
            {t('ui.products.edit', 'Edit')}
          </Button>
          {record.status === 'archived' ? (
            <Button type="link" onClick={() => handleRestoreCode(record)}>
              {t('ui.products.restore', 'Restore')}
            </Button>
          ) : (
            <Button
              type="link"
              danger
              disabled={record.status === 'reserved' || record.status === 'used'}
              onClick={() => handleArchiveCode(record)}
            >
              {t('ui.products.archive', 'Archive')}
            </Button>
          )}
        </Space>
      ),
    },
  ];

  const fiscalProfileContent = selectedProduct ? (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {selectedProduct.missing_required_fields?.length ? (
        <Alert
          type="warning"
          showIcon
          message={t('ui.products.missing_fiscal_fields', 'Fiscal profile is incomplete')}
          description={selectedProduct.missing_required_fields.join(', ')}
        />
      ) : null}

      {selectedProduct.marking_codes_low_stock ? (
        <Alert
          type="error"
          showIcon
          message={t('ui.products.marking_codes_low_stock_alert', 'Marking-code stock is below the operational threshold')}
          description={`${t('ui.products.available_codes', 'Available codes')}: ${markingCodeSummary.available || 0}`}
        />
      ) : null}

      <Descriptions bordered column={2} size="small">
        <Descriptions.Item label={t('ui.products.barcode', 'Barcode')}>
          {selectedProduct.barcode || '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.spic', 'SPIC')}>
          {selectedProduct.spic || '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.package_code', 'Package Code')}>
          {selectedProduct.package_code || '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.units', 'Units')}>
          {selectedProduct.units || '—'}
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.vat_percent', 'VAT %')}>
          {selectedProduct.vat_percent ?? 0}
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.fiscalization_enabled', 'Fiscalization Enabled')}>
          <Tag color={selectedProduct.fiscalization_enabled ? 'processing' : 'default'}>
            {selectedProduct.fiscalization_enabled ? t('ui.common.enabled', 'Enabled') : t('ui.common.disabled', 'Disabled')}
          </Tag>
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.requires_marking_codes', 'Requires Marking Codes')}>
          <Tag color={selectedProduct.requires_marking_codes ? 'purple' : 'default'}>
            {selectedProduct.requires_marking_codes ? t('ui.common.yes', 'Yes') : t('ui.common.no', 'No')}
          </Tag>
        </Descriptions.Item>
        <Descriptions.Item label={t('ui.products.marking_code_threshold', 'Low-Stock Threshold')}>
          {selectedProduct.marking_codes_low_stock_threshold || 0}
        </Descriptions.Item>
      </Descriptions>

      <Row gutter={[16, 16]}>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title={t('ui.products.available', 'Available')} value={markingCodeSummary.available || 0} prefix={<TagsOutlined />} />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title={t('ui.products.reserved', 'Reserved')} value={markingCodeSummary.reserved || 0} prefix={<TagsOutlined />} />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title={t('ui.products.used', 'Used')} value={markingCodeSummary.used || 0} prefix={<TagsOutlined />} />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title={t('ui.products.archived', 'Archived')} value={markingCodeSummary.archived || 0} prefix={<TagsOutlined />} />
          </Card>
        </Col>
      </Row>
    </Space>
  ) : null;

  const detailTabItems = selectedProduct
    ? [
        {
          key: 'overview',
          label: t('ui.products.overview', 'Overview'),
          children: (
            <div>
              <Row gutter={16}>
                <Col xs={24} md={8}>
                  <Image width="100%" src={selectedProduct.image_url} alt={selectedProduct.name} placeholder="No Image" />
                </Col>
                <Col xs={24} md={16}>
                  <Descriptions column={1} bordered size="small">
                    <Descriptions.Item label={t('ui.products.product_name', 'Product')}>{selectedProduct.name}</Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.sku', 'SKU')}>{selectedProduct.sku || '—'}</Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.category', 'Category')}>
                      {categories.find((category) => category.id === selectedProduct.category_id)?.name || selectedProduct.category_id}
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.price', 'Price')}>
                      {formatMoneyUZS(selectedProduct.catalogue_unit_price)}
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.volume', 'Volume')}>
                      {selectedProduct.volume || '—'} {selectedProduct.volume_unit || ''}
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.stock', 'Stock')}>
                      {renderStock(selectedProduct)}
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ui.products.status', 'Status')}>
                      <Tag color={getProductStatusColor(selectedProduct.status)}>
                        {t(`ui.products.status_${selectedProduct.status}`, selectedProduct.status)}
                      </Tag>
                    </Descriptions.Item>
                  </Descriptions>
                </Col>
              </Row>
              <Divider>{t('ui.products.description', 'Description')}</Divider>
              <p>{selectedProduct.description || '—'}</p>
            </div>
          ),
        },
        {
          key: 'fiscal',
          label: t('ui.products.fiscal_profile', 'Fiscal Profile'),
          children: fiscalProfileContent,
        },
        {
          key: 'marking-codes',
          label: t('ui.products.marking_codes', 'Marking Codes'),
          children: (
            <Space direction="vertical" size={16} style={{ width: '100%' }}>
              <div className="table-actions">
                <Space wrap>
                  <Input.Search
                    placeholder={t('ui.products.search_marking_codes', 'Search marking codes')}
                    allowClear
                    onSearch={(value) => {
                      setMarkingCodeSearch(value);
                      setMarkingCodesPagination((current) => ({ ...current, page: 1 }));
                    }}
                    style={{ width: 240 }}
                  />
                  <Select
                    allowClear
                    value={markingCodeStatusFilter || undefined}
                    onChange={(value) => {
                      setMarkingCodeStatusFilter(value || '');
                      setMarkingCodesPagination((current) => ({ ...current, page: 1 }));
                    }}
                    placeholder={t('ui.products.filter_marking_codes', 'Filter by status')}
                    style={{ width: 180 }}
                  >
                    {MARKING_CODE_STATUS_FILTER_OPTIONS.map((status) => (
                      <Option key={status} value={status}>
                        {getMarkingCodeStatusLabel(t, status)}
                      </Option>
                    ))}
                  </Select>
                </Space>

                <Space wrap>
                  <Upload {...markingCodeUploadProps}>
                    <Button icon={<InboxOutlined />}>{t('ui.products.select_csv', 'Select CSV')}</Button>
                  </Upload>
                  <Button
                    icon={<UploadOutlined />}
                    onClick={handleImportCsv}
                    loading={importMarkingCodesMutation.isPending}
                  >
                    {t('ui.products.import_csv', 'Import CSV')}
                  </Button>
                  <Button icon={<DownloadOutlined />} onClick={handleExportCsv}>
                    {t('ui.products.export_csv', 'Export CSV')}
                  </Button>
                  <Button icon={<ReloadOutlined />} onClick={() => refetchMarkingCodes()}>
                    {t('ui.common.refresh', 'Refresh')}
                  </Button>
                  <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsCreateCodesModalVisible(true)}>
                    {t('ui.products.add_marking_codes', 'Add Codes')}
                  </Button>
                </Space>
              </div>

              <Table
                columns={markingCodeColumns}
                dataSource={markingCodes}
                loading={isMarkingCodesLoading}
                rowKey="id"
                pagination={{
                  current: markingCodesPagination.page,
                  pageSize: markingCodesPagination.per_page,
                  total: markingCodesData?.data?.total || 0,
                  showSizeChanger: true,
                  onChange: (page, pageSize) => {
                    setMarkingCodesPagination({ page, per_page: pageSize });
                  },
                }}
                size="small"
                scroll={{ x: 900 }}
              />
            </Space>
          ),
        },
      ]
    : [];

  // scrollToFirstError: a failed required rule otherwise renders off-screen below
  // the Tabs, so the submit button reads as simply doing nothing.
  const buildProductForm = (form, onFinish, fileList, setFileList, loading) => {
    // A product held by a pending price change takes its price from that change only (spec 2026-11-16 §5.2).
    const priceLocked = form === editForm && Boolean(selectedProduct?.price_change_pending);
    // The saved product's published answer; toggling returnability in the open form never re-derives it (B27).
    const tripLocked = form === editForm && Boolean(selectedProduct?.on_driver_trip_locked);
    const isEdit = form === editForm;
    const accessory = formIsAccessory(form);
    const stockLock = stockLockFor(form);
    let stockHelp = null;
    if (stockLock === 'van_stock') {
      stockHelp = t('ui.products.stock_managed_on_van_stock_page', 'Managed on the Van stock page');
    } else if (stockLock === 'marking_codes') {
      stockHelp = t('ui.products.stock_derived_from_marking_codes', 'Derived from available marking codes — add or manage codes to change it.');
    }
    const fiscalFields = (
      <>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="barcode" label={t('ui.products.barcode', 'Barcode')}>
              <Input prefix={<BarcodeOutlined />} placeholder={t('ui.products.barcode', 'Barcode')} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="spic" label={t('ui.products.spic', 'SPIC')}>
              <Input placeholder={t('ui.products.spic', 'SPIC')} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="package_code" label={t('ui.products.package_code', 'Package Code')}>
              <Input placeholder={t('ui.products.package_code', 'Package Code')} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="units" label={t('ui.products.units', 'Units')}>
              <Input placeholder={t('ui.products.units', 'Units')} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="vat_percent" label={t('ui.products.vat_percent', 'VAT %')}>
              <InputNumber style={{ width: '100%' }} min={0} max={100} precision={2} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Space direction="vertical" style={{ width: '100%', paddingTop: 8 }}>
              <Form.Item name="fiscalization_enabled" label={t('ui.products.fiscalization_enabled', 'Fiscalization Enabled')} valuePropName="checked">
                <Switch />
              </Form.Item>
              <Form.Item name="requires_marking_codes" label={t('ui.products.requires_marking_codes', 'Requires Marking Codes')} valuePropName="checked">
                <Switch />
              </Form.Item>
            </Space>
          </Col>
        </Row>
      </>
    );
    return (
    <Form form={form} layout="vertical" onFinish={onFinish} scrollToFirstError initialValues={{ is_tryout_eligible: true, min_order_quantity: 1, tracks_returnable_bottles: false, returnable_bottles_per_unit: 0, counted_on_bottle_trip: false, in_sales_stock_check: false }}>
      <Tabs
        defaultActiveKey="uz"
        items={[
          {
            key: 'uz',
            label: 'Uzbek (Default)',
            children: (
              <>
                <Form.Item
                  name="name"
                  label={t('ui.products.product_name_label', 'Product name')}
                  rules={[{ required: true, message: t('ui.products.product_name_required', 'Product name is required') }]}
                >
                  <Input placeholder={t('ui.products.product_name_placeholder', 'Product name')} />
                </Form.Item>
                <Form.Item name="description" label={t('ui.products.description_label', 'Description')}>
                  <TextArea rows={3} placeholder={t('ui.products.description_placeholder', 'Description')} />
                </Form.Item>
              </>
            ),
          },
          {
            key: 'ru',
            label: 'Russian',
            children: (
              <>
                <Form.Item name="name_ru" label={t('ui.products.product_name_ru', 'Product name (RU)')}>
                  <Input placeholder={t('ui.products.product_name_ru', 'Product name (RU)')} />
                </Form.Item>
                <Form.Item name="description_ru" label={t('ui.products.description_ru', 'Description (RU)')}>
                  <TextArea rows={3} placeholder={t('ui.products.description_ru', 'Description (RU)')} />
                </Form.Item>
              </>
            ),
          },
          {
            key: 'en',
            label: 'English',
            children: (
              <>
                <Form.Item name="name_en" label={t('ui.products.product_name_en', 'Product name (EN)')}>
                  <Input placeholder={t('ui.products.product_name_en', 'Product name (EN)')} />
                </Form.Item>
                <Form.Item name="description_en" label={t('ui.products.description_en', 'Description (EN)')}>
                  <TextArea rows={3} placeholder={t('ui.products.description_en', 'Description (EN)')} />
                </Form.Item>
              </>
            ),
          },
        ]}
      />

      <Divider orientation="left">{t('ui.products.product_basics', 'Product Basics')}</Divider>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item name="sku" label={t('ui.products.sku_label', 'SKU')} rules={[{ required: true, message: t('ui.products.sku_required', 'SKU is required') }]}>
            <Input placeholder={t('ui.products.sku_placeholder', 'SKU')} />
          </Form.Item>
        </Col>
        {accessory ? null : (
          <Col span={12}>
            <Form.Item name="volume" label={t('ui.products.volume_label', 'Volume')} rules={[{ required: true, message: t('ui.products.volume_required', 'Volume is required') }]}>
              <InputNumber style={{ width: '100%' }} min={0} precision={1} />
            </Form.Item>
          </Col>
        )}
      </Row>

      <Row gutter={16}>
        <Col span={12}>
          <Form.Item name="category_id" label={t('ui.products.category_label', 'Category')} rules={[{ required: true, message: t('ui.products.category_required', 'Category is required') }]}>
            <Select
              placeholder={t('ui.products.category_placeholder', 'Select category')}
              loading={!categoriesData}
              onChange={(categoryId) => {
                // An accessory is sold for cash, is never a try-out, and a new one starts with no stock (§6.8,
                // §6.19): choosing an accessory category pre-sets what the backend would otherwise refuse.
                if (categoryKind(categoryId) === 'accessory') {
                  form.setFieldsValue({ cash_only: true, is_tryout_eligible: false, ...(isEdit ? {} : { stock_quantity: 0 }) });
                } else if (accessory && !isEdit) {
                  // Back from an accessory category to water on create: the try-out switch returns to its default.
                  form.resetFields(['is_tryout_eligible']);
                }
              }}
            >
              {categories.filter((category) => category.is_active).map((category) => (
                <Option key={category.id} value={category.id}>
                  {category.name}
                </Option>
              ))}
            </Select>
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item name="status" label={t('ui.products.status_label', 'Status')} rules={[{ required: true, message: t('ui.products.status_required', 'Status is required') }]}>
            <Select placeholder={t('ui.products.status_placeholder', 'Select status')}>
              {PRODUCT_STATUS_OPTIONS.map((status) => (
                <Option key={status} value={status}>
                  {t(`ui.products.status_${status}`, status)}
                </Option>
              ))}
            </Select>
          </Form.Item>
        </Col>
      </Row>

      <Row gutter={16}>
        <Col span={12}>
          <Form.Item
            name="price"
            label={t('ui.products.price_label', 'Price')}
            rules={[{ required: true, message: t('ui.products.price_required', 'Price is required') }]}
            extra={priceLocked ? (
              <>
                {t('ui.price_changes.product_locked', 'This price changes on {{date}} through a scheduled price change. Change it there.', { date: formatCalendarDate(selectedProduct.price_change_pending.change_on) })}{' '}
                <Link to="/price-changes">{t('ui.price_changes.open', 'Open price changes')}</Link>
              </>
            ) : undefined}
          >
            <InputNumber prefix="UZS" style={{ width: '100%' }} min={0} precision={2} disabled={priceLocked} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item
            name="stock_quantity"
            label={t('ui.products.stock_quantity_label', 'Stock Quantity')}
            rules={[{ required: true, message: t('ui.products.stock_quantity_required', 'Stock quantity is required') }]}
            extra={stockHelp}
          >
            <InputNumber
              style={{ width: '100%' }}
              min={0}
              disabled={Boolean(stockLock)}
            />
          </Form.Item>
        </Col>
      </Row>

      <Row gutter={16}>
        <Col span={12}>
          <Form.Item
            name="min_order_quantity"
            label={t('ui.products.min_order_quantity_label', 'Minimum Order Quantity')}
            tooltip={t('ui.products.min_order_quantity_tooltip', 'Customers cannot check out with fewer units of this product than this minimum.')}
            rules={[{ type: 'number', min: 1, message: t('ui.products.min_order_quantity_min', 'Must be at least 1') }]}
          >
            <InputNumber style={{ width: '100%' }} min={1} step={1} placeholder="1" />
          </Form.Item>
        </Col>
      </Row>

      <Divider orientation="left">{t('ui.products.product_operations', 'Operational Settings')}</Divider>
      <Row gutter={16}>
        <Col span={8}>
          <Form.Item
            name="is_tryout_eligible"
            label={t('ui.products.is_tryout_eligible', 'Try-out Eligible')}
            valuePropName="checked"
            extra={accessory ? t('ui.products.tryout_never_for_accessory', 'Accessories are never try-out products.') : undefined}
          >
            <Switch disabled={accessory} />
          </Form.Item>
        </Col>
        <Col span={8}>
          <Form.Item
            name="tracks_returnable_bottles"
            label={t('ui.products.tracks_returnable_bottles', 'Tracks Returnable Bottles')}
            valuePropName="checked"
            tooltip={t(
              'ui.products.tracks_returnable_bottles_help',
              'On = every unit sold leaves an empty bottle the customer owes back, and delivering it moves their bottle balance. Off = the customer keeps the container (e.g. the 10 L bottle).'
            )}
            extra={t(
              'ui.products.tracks_returnable_bottles_help',
              'On = every unit sold leaves an empty bottle the customer owes back, and delivering it moves their bottle balance. Off = the customer keeps the container (e.g. the 10 L bottle).'
            )}
          >
            <Switch
              onChange={(checked) => {
                // Clearing the flag zeroes the number with it — mirrors the
                // backend guard so the off switch leaves nothing live behind it.
                form.setFieldsValue({ returnable_bottles_per_unit: checked ? 1 : 0 });
              }}
            />
          </Form.Item>
        </Col>
        <Col span={8}>
          <Form.Item
            noStyle
            shouldUpdate={(prev, next) =>
              prev.tracks_returnable_bottles !== next.tracks_returnable_bottles
            }
          >
            {({ getFieldValue }) => {
              const tracks = Boolean(getFieldValue('tracks_returnable_bottles'));
              return (
                <Form.Item
                  name="returnable_bottles_per_unit"
                  label={t('ui.products.returnable_bottles_per_unit', 'Returnable Bottles Per Unit')}
                  rules={
                    tracks
                      ? [
                          {
                            type: 'number',
                            min: 0.01,
                            message: t(
                              'ui.products.returnable_bottles_per_unit_required',
                              'Must be greater than 0 while this product tracks returnable bottles'
                            ),
                          },
                        ]
                      : []
                  }
                >
                  <InputNumber style={{ width: '100%' }} min={0} precision={2} disabled={!tracks} />
                </Form.Item>
              );
            }}
          </Form.Item>
        </Col>
      </Row>

      {/* The switch draws the backend's on_driver_trip. A returnable product is locked ON (on_driver_trip_locked) and
          never sends the setting; for any other product the switch writes counted_on_bottle_trip. The backend's
          ProductService.check_product_save refuses a returnable bottle (TRIP_UNIT_ON_RETURNABLE), and
          productSaveErrorMessage says so in the admin's language. */}
      <Row gutter={16}>
        <Col span={24}>
          <Form.Item
            name="counted_on_bottle_trip"
            label={t('ui.products.counted_on_bottle_trip', "Counted on the driver's trip")}
            valuePropName="checked"
            extra={tripLocked
              ? t('ui.products.on_driver_trip_locked_help', 'A returnable bottle is always counted on the trip.')
              : t(
                'ui.products.counted_on_bottle_trip_help',
                "Drivers type this product's load and return on their trip. Change it only when every trip is closed."
              )}
          >
            <Switch disabled={tripLocked} />
          </Form.Item>
        </Col>
      </Row>

      <Row gutter={16}>
        <Col span={8}>
          <Form.Item
            name="in_sales_stock_check"
            label={t('ui.products.in_sales_stock_check', 'Sales stock check')}
            valuePropName="checked"
            extra={t('ui.products.sales_stock_check_help', 'Agents count this SKU at a visit only while the product is also Active.')}
          >
            <Switch />
          </Form.Item>
        </Col>
      </Row>

      <Form.Item name="is_featured" label={t('ui.products.featured_product_label', 'Featured Product')} valuePropName="checked">
        <Switch />
      </Form.Item>

      {/* An accessory's own settings (§6.23): admin-only facts the customer never sees (§6.6). "Cash only" can go off
          only once fiscalization is on; the backend decides that (PRODUCT_FACT_CHANGE_BLOCKED, fiscalization_off). */}
      {accessory ? (
        <>
          <Divider orientation="left">{t('ui.products.accessory_settings', 'Accessory settings')}</Divider>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item
                name="cash_only"
                label={t('ui.products.cash_only', 'Cash only')}
                valuePropName="checked"
                extra={t('ui.products.cash_only_help', 'Not shown to customers')}
              >
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="suggest_at_checkout" label={t('ui.products.suggest_at_checkout', 'Suggest at checkout')} valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item
                name="min_stock_level"
                label={t('ui.products.alert_at', 'Alert at')}
                extra={t('ui.products.alert_at_help', 'Shown as low once the units left to sell fall to this number.')}
              >
                <InputNumber style={{ width: '100%' }} min={0} step={1} />
              </Form.Item>
            </Col>
          </Row>
          {/* The fiscal block stays reachable but collapsed: an accessory is sold for cash (§6.23). */}
          <Collapse
            style={{ marginBottom: 24 }}
            items={[{ key: 'fiscal', label: t('ui.products.fiscal_profile', 'Fiscal Profile'), forceRender: true, children: fiscalFields }]}
          />
        </>
      ) : (
        <>
          <Divider orientation="left">{t('ui.products.fiscal_profile', 'Fiscal Profile')}</Divider>
          {fiscalFields}
        </>
      )}

      <Form.Item label={t('ui.products.product_image_label', 'Product Image')}>
        <Upload {...uploadImageProps(fileList, setFileList)}>
          {fileList.length < 1 ? (
            <div>
              <PlusOutlined />
              <div style={{ marginTop: 8 }}>{t('ui.products.upload_image', 'Upload image')}</div>
            </div>
          ) : null}
        </Upload>
      </Form.Item>

      <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
        <Space>
          <Button
            onClick={() => {
              form.resetFields();
              setFileList([]);
              if (form === createForm) {
                setIsCreateModalVisible(false);
              } else {
                setIsEditModalVisible(false);
              }
            }}
          >
            {t('ui.common.cancel', 'Cancel')}
          </Button>
          <Button type="primary" htmlType="submit" loading={loading}>
            {form === createForm ? t('ui.products.create_product', 'Create Product') : t('ui.products.update_product', 'Update Product')}
          </Button>
        </Space>
      </Form.Item>
    </Form>
    );
  };

  return (
    <div>
      <Row gutter={[16, 16]} style={{ marginBottom: 24 }}>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title={t('ui.products.total_products', 'Total Products')} value={totalProducts} prefix={<ShoppingOutlined />} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title={t('ui.products.low_stock_items', 'Low Stock Items')}
              value={lowStockProducts}
              valueStyle={{ color: lowStockProducts > 0 ? '#ff4d4f' : '#52c41a' }}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title={t('ui.products.fiscalized_products', 'Fiscalized Products')} value={productsWithFiscalization} prefix={<BarcodeOutlined />} />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title={t('ui.products.low_marking_stock_products', 'Low Marking-Code Stock')}
              value={lowMarkingCodeProducts}
              valueStyle={{ color: lowMarkingCodeProducts > 0 ? '#ff4d4f' : '#52c41a' }}
              prefix={<TagsOutlined />}
            />
          </Card>
        </Col>
      </Row>

      <Card style={{ marginBottom: 24 }}>
        <Statistic title={t('ui.products.total_inventory_value', 'Total Inventory Value')} value={totalValue} precision={2} prefix={<DollarOutlined />} suffix="UZS" />
      </Card>

      <Card>
        <div className="table-actions">
          <Space wrap>
            <Input.Search
              placeholder={t('ui.products.search_placeholder', 'Search products')}
              allowClear
              onSearch={(value) => {
                setSearchText(value);
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              style={{ width: 250 }}
            />
            <Select
              placeholder={t('ui.products.filter_by_category', 'Filter by category')}
              allowClear
              onChange={(value) => {
                setCategoryFilter(value || '');
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              style={{ width: 200 }}
              loading={!categoriesData}
            >
              {categories.filter((category) => category.is_active).map((category) => (
                <Option key={category.id} value={category.id}>
                  {category.name}
                </Option>
              ))}
            </Select>
            <Select
              placeholder={t('ui.products.filter_by_status', 'Filter by status')}
              allowClear
              onChange={(value) => {
                setStatusFilter(value || '');
                setPagination((current) => ({ ...current, page: 1 }));
              }}
              style={{ width: 180 }}
            >
              {PRODUCT_STATUS_OPTIONS.map((status) => (
                <Option key={status} value={status}>
                  {t(`ui.products.status_${status}`, status)}
                </Option>
              ))}
            </Select>
          </Space>

          <Space>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setIsCreateModalVisible(true)}>
              {t('ui.products.add_product', 'Add Product')}
            </Button>
            <Button icon={<ExportOutlined />} disabled>
              {t('ui.products.export_products', 'Export Products')}
            </Button>
          </Space>
        </div>

        <Table
          columns={columns}
          dataSource={products}
          loading={isLoading}
          rowKey="id"
          pagination={{
            current: pagination.page,
            pageSize: pagination.per_page,
            total: totalProducts,
            showSizeChanger: true,
            showQuickJumper: true,
            showTotal: (total, range) => `${range[0]}-${range[1]} of ${total} ${t('ui.products.pagination_text', 'products')}`,
          }}
          onChange={(paginationInfo) => {
            setPagination({
              page: paginationInfo.current,
              per_page: paginationInfo.pageSize,
            });
          }}
          className="admin-table"
          scroll={{ x: 1200 }}
        />
      </Card>

      <Modal
        title={`${t('ui.products.product_details', 'Product Details')} - ${selectedProduct?.name || ''}`}
        open={isDetailModalVisible}
        onCancel={() => setIsDetailModalVisible(false)}
        footer={null}
        width={1120}
      >
        {selectedProduct ? (
          <>
            <Tabs items={detailTabItems} />
            <div style={{ marginTop: 16, textAlign: 'right' }}>
              <Space>
                <Button type="primary" onClick={() => {
                  setIsDetailModalVisible(false);
                  openProductEditModal(selectedProduct);
                }}>
                  {t('ui.products.edit_product', 'Edit Product')}
                </Button>
                <Button onClick={() => setIsDetailModalVisible(false)}>{t('ui.products.close', 'Close')}</Button>
              </Space>
            </div>
          </>
        ) : null}
      </Modal>

      <Modal
        title={t('ui.products.add_new_product', 'Add New Product')}
        open={isCreateModalVisible}
        onCancel={() => {
          setIsCreateModalVisible(false);
          createForm.resetFields();
          setCreateFileList([]);
        }}
        footer={null}
        width={760}
      >
        {buildProductForm(createForm, handleCreateSubmit, createFileList, setCreateFileList, createProductMutation.isPending || uploadingCreate)}
      </Modal>

      <Modal
        title={`${t('ui.products.edit_product_title', 'Edit Product')} - ${selectedProduct?.name || ''}`}
        open={isEditModalVisible}
        onCancel={() => {
          setIsEditModalVisible(false);
          editForm.resetFields();
          setEditFileList([]);
        }}
        footer={null}
        width={760}
      >
        {buildProductForm(editForm, handleEditSubmit, editFileList, setEditFileList, updateProductMutation.isPending || uploadingEdit)}
      </Modal>

      <Modal
        title={t('ui.products.add_marking_codes', 'Add Marking Codes')}
        open={isCreateCodesModalVisible}
        onCancel={() => {
          setIsCreateCodesModalVisible(false);
          createCodesForm.resetFields();
        }}
        footer={null}
      >
        <Form form={createCodesForm} layout="vertical" onFinish={handleCreateCodesSubmit}>
          <Form.Item
            name="codes"
            label={t('ui.products.marking_codes', 'Marking Codes')}
            rules={[{ required: true, message: t('ui.products.marking_codes_required', 'Enter at least one code') }]}
            extra={t('ui.products.marking_codes_help', 'Enter one code per line')}
          >
            <TextArea rows={8} placeholder={'000000000001\n000000000002'} />
          </Form.Item>
          <Form.Item name="notes" label={t('ui.products.notes', 'Notes')}>
            <TextArea rows={3} placeholder={t('ui.products.notes', 'Notes')} />
          </Form.Item>
          <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
            <Space>
              <Button onClick={() => setIsCreateCodesModalVisible(false)}>{t('ui.common.cancel', 'Cancel')}</Button>
              <Button type="primary" htmlType="submit" loading={createMarkingCodesMutation.isPending}>
                {t('ui.products.create_marking_codes', 'Create Codes')}
              </Button>
            </Space>
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={t('ui.products.edit_marking_code', 'Edit Marking Code')}
        open={isEditCodeModalVisible}
        onCancel={() => {
          setIsEditCodeModalVisible(false);
          setSelectedMarkingCode(null);
          editCodeForm.resetFields();
        }}
        footer={null}
      >
        <Form
          form={editCodeForm}
          layout="vertical"
          onFinish={(values) =>
            updateMarkingCodeMutation.mutate({
              markingCodeId: selectedMarkingCode.id,
              payload: values,
            })
          }
        >
          <Form.Item
            name="code"
            label={t('ui.products.marking_code', 'Marking Code')}
            rules={[{ required: true, message: t('ui.products.marking_code_required', 'Marking code is required') }]}
          >
            <Input />
          </Form.Item>
          <Form.Item name="status" label={t('ui.products.status', 'Status')}>
            <Select>
              {MARKING_CODE_STATUS_OPTIONS.map((status) => (
                <Option key={status} value={status}>
                  {getMarkingCodeStatusLabel(t, status)}
                </Option>
              ))}
            </Select>
          </Form.Item>
          <Form.Item name="notes" label={t('ui.products.notes', 'Notes')}>
            <TextArea rows={3} />
          </Form.Item>
          <Form.Item style={{ marginBottom: 0, textAlign: 'right' }}>
            <Space>
              <Button onClick={() => setIsEditCodeModalVisible(false)}>{t('ui.common.cancel', 'Cancel')}</Button>
              <Button type="primary" htmlType="submit" loading={updateMarkingCodeMutation.isPending}>
                {t('ui.common.save', 'Save')}
              </Button>
            </Space>
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
};

export default Products;
