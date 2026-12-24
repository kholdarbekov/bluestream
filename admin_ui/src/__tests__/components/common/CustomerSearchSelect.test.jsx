import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import CustomerSearchSelect from '../../../components/common/CustomerSearchSelect';
import adminService from '../../../services/adminService';

vi.mock('../../../services/adminService');
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key, fallback) => fallback }) }));

const page = (items) => ({ success: true, data: { items } });
const USER = { id: 90, first_name: 'Умар', last_name: 'Холдаров', phone: '+998901234590', role: 'driver' };

const renderField = (props = {}) => {
  const onChange = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <CustomerSearchSelect onChange={onChange} {...props} />
    </QueryClientProvider>,
  );
  return { onChange };
};

describe('CustomerSearchSelect', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    adminService.getUsers.mockResolvedValue(page([USER]));
  });

  it('searches every role and offers a match written in another alphabet', async () => {
    const user = userEvent.setup();
    const { onChange } = renderField();

    await user.type(screen.getByRole('combobox'), 'Umar');
    await user.click(await screen.findByText('Умар Холдаров - +998901234590'));

    expect(onChange.mock.calls[0][0]).toBe(90);
    expect(adminService.getUsers).toHaveBeenCalledTimes(1);
    expect(adminService.getUsers.mock.calls[0][0]).toEqual({ search: 'Umar', page: 1, per_page: 100 });
  });

  it('sends nothing for one character and says what to type', async () => {
    const user = userEvent.setup();
    renderField();
    await user.type(screen.getByRole('combobox'), 'U');
    expect(await screen.findByText('Type at least 2 characters to search')).toBeInTheDocument();
    await new Promise((resolve) => { setTimeout(resolve, 400); });
    expect(adminService.getUsers).not.toHaveBeenCalled();
  });

  it('says so when nobody matches', async () => {
    adminService.getUsers.mockResolvedValue(page([]));
    const user = userEvent.setup();
    renderField();
    await user.type(screen.getByRole('combobox'), 'zzz');
    expect(await screen.findByText('No users found')).toBeInTheDocument();
  });

  it('names a value picked elsewhere', async () => {
    renderField({ value: 77, selectedUser: { id: 77, first_name: 'Ali', last_name: null, phone: '+998901234500' } });
    await waitFor(() => expect(screen.getByText('Ali - +998901234500')).toBeInTheDocument());
  });
});
