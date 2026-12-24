import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Select } from 'antd';
import { useQuery, keepPreviousData } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import adminService from '../../services/adminService';
import { BULK_LOAD_PAGE_SIZE } from '../../utils/constants';
import { fetchAllPages } from '../../utils/pagination';

const MIN_QUERY_LENGTH = 2;
const SEARCH_DELAY_MS = 300;

export const userLabel = (user) => {
  const name = `${user.first_name || ''} ${user.last_name || ''}`.trim();
  return [name, user.phone].filter(Boolean).join(' - ') || `#${user.id}`;
};

/**
 * Type-to-search over every user, by name or phone (`GET /admin/users`, the Users page's search). A form control:
 * `value` is the user id.
 *
 * The server's matches are shown as they come (`filterOption={false}`): it also matches Latin against Cyrillic names
 * and formatted phones, and antd filtering the list again would drop those.
 *
 * @param {{value?: number, onChange?: (id: number) => void, selectedUser?: object}} props `selectedUser` names a value
 *   that was not picked from this field's own results.
 */
const CustomerSearchSelect = ({ value, onChange, selectedUser, ...selectProps }) => {
  const { t } = useTranslation('common');
  const [term, setTerm] = useState('');
  const debounce = useRef(null);
  useEffect(() => () => clearTimeout(debounce.current), []);

  const canSearch = term.length >= MIN_QUERY_LENGTH;
  const { data, isFetching } = useQuery({
    queryKey: ['customer-search-select', term],
    queryFn: () => fetchAllPages(
      (page) => adminService.getUsers({ search: term, page, per_page: BULK_LOAD_PAGE_SIZE }),
      (resp) => resp?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    enabled: canSearch,
    placeholderData: keepPreviousData,
  });

  const options = useMemo(() => {
    const found = (data || []).map((user) => ({ value: user.id, label: userLabel(user) }));
    if (selectedUser && selectedUser.id === value && !found.some((option) => option.value === value)) {
      found.unshift({ value, label: userLabel(selectedUser) });
    }
    return found;
  }, [data, selectedUser, value]);

  const handleSearch = (text) => {
    clearTimeout(debounce.current);
    debounce.current = setTimeout(() => setTerm(text.trim()), SEARCH_DELAY_MS);
  };

  let emptyText = t('ui.common.no_users_found', 'No users found');
  if (!canSearch) emptyText = t('ui.common.user_search_hint', 'Type at least 2 characters to search');
  else if (isFetching) emptyText = t('ui.common.searching', 'Searching...');

  return (
    <Select
      showSearch
      filterOption={false}
      placeholder={t('ui.common.user_search_placeholder', 'Search by name or phone')}
      {...selectProps}
      value={value}
      onChange={onChange}
      onSearch={handleSearch}
      loading={isFetching}
      options={options}
      notFoundContent={emptyText}
    />
  );
};

export default CustomerSearchSelect;
