import vanStockService from '../../services/vanStockService';
import { formatCalendarDate } from '../../utils/dateUtils';
import { vanLabel } from './vanLabel';

export const CASES_KEY = ['vanStock', 'cases'];

// One case read through the Cases list by id (`?case=` deep link, and the decision dialog's fresh rules): one item, or
// none.
export const caseQuery = (id) => ({
  queryKey: [...CASES_KEY, 'one', String(id)],
  queryFn: () => vanStockService.cases.list({ id: String(id) }),
});

/**
 * How the Cases tab and the decision dialog word a case row (`VanStockService.case_rows`): where it is, whom it names,
 * its charge deadline. Every fact is the row's own.
 */

// The vans the case concerns (`from_vehicle` / `to_vehicle`, the backend's `case_vans`): one van, both vans of a
// transfer case ("Damas → Labo"), or the warehouse.
export const casePlace = (t, row) => {
  const from = row.from_vehicle ?? row.vehicle;
  if (row.to_vehicle) return `${vanLabel(from)} → ${vanLabel(row.to_vehicle)}`;
  return from ? vanLabel(from) : t('staff:van_stock_warehouse_title', 'Warehouse');
};

// The drivers the case names: the period's driver, and a transfer case's other driver.
export const caseDrivers = (row) => [row.driver_name, row.second_driver_name].filter(Boolean).join(', ') || '—';

// The charge deadline, with the days left the backend counts while the case is open.
export const deadlineText = (t, row) => {
  if (!row.charge_deadline) return '—';
  const date = formatCalendarDate(row.charge_deadline);
  return row.days_to_deadline == null
    ? date
    : t('staff:van_stock_decide_deadline_left', '{{date}} · {{days}} days left', { date, days: row.days_to_deadline });
};

// Every decision the case publishes, allowed or blocked: a charge is offered (or refused with its reason) only on the
// cases whose rules name it.
export const publishesDecision = (row, decision) => {
  const rules = row.case_rules || {};
  return (rules.allowed_decisions || []).includes(decision)
    || (rules.blocked_decisions || []).some((blocked) => blocked.decision === decision);
};
