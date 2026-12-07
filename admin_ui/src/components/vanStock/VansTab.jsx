import React, { useState } from 'react';
import {
  Alert, Button, Form, Input, Modal, Popconfirm, Table, Tag, Typography, message,
} from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import vanStockService, { VAN_STOCK_HANDLED_CODES } from '../../services/vanStockService';
import { apiErrorCode } from '../../utils/apiError';
import { vanStockBlockText, vanStockRefusalText } from './refusalText';

const { Text } = Typography;

export const VEHICLES_KEY = ['vanStock', 'vehicles'];

// The inline refusal text of a failure the page explains itself (the codes api.js leaves untoasted); null for any
// other failure, which the interceptor already toasted once.
const handledRefusalText = (t, error) => (
  VAN_STOCK_HANDLED_CODES.includes(apiErrorCode(error)) ? vanStockRefusalText(t, error) : null
);

// The vans (spec 2026-11-18 §6.12, §6.23): list, create, edit name and plate, take out of service. Whether a van can
// be taken out of service is the row's `deactivate_block_code`, published by the same rule the write refuses with.
const VansTab = () => {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [form] = Form.useForm();
  // null: closed; {}: a new van; a row: that van.
  const [editing, setEditing] = useState(null);
  const [saveRefusal, setSaveRefusal] = useState(null);
  const [deactivateRefusal, setDeactivateRefusal] = useState(null);

  const vehicles = useQuery({ queryKey: VEHICLES_KEY, queryFn: () => vanStockService.vehicles.list() });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['vanStock'] });

  const save = useMutation({
    mutationFn: ({ id, body }) => (id ? vanStockService.vehicles.update(id, body) : vanStockService.vehicles.create(body)),
    onSuccess: () => {
      message.success(t('staff:van_stock_vans_saved', 'Van saved'));
      setEditing(null);
      refresh();
    },
    onError: (error) => setSaveRefusal(handledRefusalText(t, error)),
  });
  const deactivate = useMutation({
    mutationFn: (id) => vanStockService.vehicles.deactivate(id),
    onSuccess: () => {
      message.success(t('staff:van_stock_vans_deactivated', 'Van taken out of service'));
      refresh();
    },
    onError: (error) => {
      setDeactivateRefusal(handledRefusalText(t, error));
      refresh();
    },
  });

  const open = (row) => {
    setSaveRefusal(null);
    form.setFieldsValue({ name: row.name ?? '', plate_number: row.plate_number ?? '' });
    setEditing(row);
  };
  const submit = (values) => {
    setSaveRefusal(null);
    const body = { name: values.name, plate_number: values.plate_number ? values.plate_number : null };
    save.mutate({ id: editing?.id, body });
  };

  const columns = [
    { title: t('staff:van_stock_vans_col_name', 'Name'), dataIndex: 'name' },
    { title: t('staff:van_stock_vans_col_plate', 'Plate number'), dataIndex: 'plate_number', render: (v) => v || '—' },
    {
      title: t('staff:van_stock_vans_col_status', 'Status'),
      dataIndex: 'is_active',
      render: (active) => (active
        ? <Tag color="green">{t('staff:van_stock_vans_active', 'In service')}</Tag>
        : <Tag>{t('staff:van_stock_vans_inactive', 'Out of service')}</Tag>),
    },
    {
      title: t('staff:van_stock_col_actions', 'Actions'),
      key: 'actions',
      render: (_, row) => (
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
          <Button size="small" onClick={() => open(row)}>{t('staff:van_stock_vans_edit', 'Edit')}</Button>
          {row.is_active && (row.deactivate_block_code ? (
            <>
              <Button size="small" danger disabled>{t('staff:van_stock_vans_deactivate', 'Take out of service')}</Button>
              <Text type="secondary">
                {vanStockBlockText(
                  t,
                  'VEHICLE_HOLDS_STOCK',
                  row.deactivate_block_code,
                  t('staff:van_stock_vans_cannot_deactivate', 'This van cannot be taken out of service now'),
                )}
              </Text>
            </>
          ) : (
            <Popconfirm
              title={t('staff:van_stock_vans_deactivate_confirm', 'Take this van out of service?')}
              okText={t('staff:van_stock_vans_deactivate_ok', 'Yes, take it out')}
              cancelText={t('staff:van_stock_vans_cancel', 'Cancel')}
              onConfirm={() => { setDeactivateRefusal(null); deactivate.mutate(row.id); }}
            >
              <Button size="small" danger loading={deactivate.isPending && deactivate.variables === row.id}>
                {t('staff:van_stock_vans_deactivate', 'Take out of service')}
              </Button>
            </Popconfirm>
          ))}
        </div>
      ),
    },
  ];

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => open({})}>
          {t('staff:van_stock_vans_add', 'Add van')}
        </Button>
      </div>
      {deactivateRefusal && (
        <Alert
          type="error"
          showIcon
          closable
          message={deactivateRefusal}
          onClose={() => setDeactivateRefusal(null)}
          style={{ marginBottom: 16 }}
        />
      )}
      {vehicles.isError && (
        <Alert type="error" showIcon message={t('staff:van_stock_load_failed', 'Could not load van stock')} style={{ marginBottom: 16 }} />
      )}
      <Table
        data-testid="van-stock-vehicles"
        rowKey="id"
        size="small"
        loading={vehicles.isLoading}
        dataSource={vehicles.data?.items || []}
        columns={columns}
        pagination={false}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: t('staff:van_stock_vans_empty', 'No vans yet') }}
      />
      <Modal
        open={editing !== null}
        title={editing?.id
          ? t('staff:van_stock_vans_edit_title', 'Edit van')
          : t('staff:van_stock_vans_create_title', 'New van')}
        okText={t('staff:van_stock_vans_save', 'Save')}
        cancelText={t('staff:van_stock_vans_cancel', 'Cancel')}
        confirmLoading={save.isPending}
        onOk={() => form.submit()}
        onCancel={() => setEditing(null)}
        forceRender
      >
        {saveRefusal && <Alert type="error" showIcon message={saveRefusal} style={{ marginBottom: 16 }} />}
        <Form form={form} layout="vertical" onFinish={submit}>
          <Form.Item
            name="name"
            label={t('staff:van_stock_vans_col_name', 'Name')}
            rules={[{ required: true, whitespace: true, message: t('staff:van_stock_vans_name_required', "Enter the van's name") }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="plate_number" label={t('staff:van_stock_vans_col_plate', 'Plate number')}>
            <Input autoComplete="off" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
};

export default VansTab;
