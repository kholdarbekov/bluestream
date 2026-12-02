import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import vanStockService from '../../services/vanStockService';
import staffService from '../../services/staffService';
import { vanLabel } from './vanLabel';
import { VEHICLES_KEY } from './VansTab';

/**
 * The van and driver filters of the Van stock page's history tabs (Cases, Movements, Handovers): every van the vans
 * list names (out of service ones too: their history stays), and every driver by his users id (`user_id`, the id the
 * routes' `driver_id` filters by).
 */
export const useVanOptions = () => {
  const vans = useQuery({ queryKey: VEHICLES_KEY, queryFn: () => vanStockService.vehicles.list() });
  return (vans.data?.items || []).map((van) => ({ value: van.id, label: vanLabel(van) }));
};

export const useDriverOptions = () => {
  const drivers = useQuery({
    queryKey: ['vanStock', 'drivers'],
    queryFn: () => staffService.getDeliveryPersons({ per_page: 100 }),
    staleTime: 5 * 60_000,
  });
  return (drivers.data?.data?.data?.items || []).map((driver) => ({
    value: driver.user_id, label: driver.full_name || driver.name,
  }));
};

// A list query's params: the page, then only the filters that are set (the routes read an absent filter as "any").
export const listParams = (page, perPage, filters) => ({
  page,
  per_page: perPage,
  ...Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== undefined && value !== null && value !== '')),
});

// A history tab's filters by query name: `values` for `listParams`, `value(name)` for its control, `set(name)` to change
// one (and `onChange`, the tab's return to page 1).
export const useListFilters = (onChange) => {
  const [filters, setFilters] = useState(() => new Map());
  return {
    values: Object.fromEntries(filters),
    value: (name) => filters.get(name),
    set: (name) => (value) => {
      setFilters((current) => new Map(current).set(name, value));
      onChange?.();
    },
  };
};
