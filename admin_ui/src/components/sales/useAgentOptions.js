import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import staffService from '../../services/staffService';
import { BULK_LOAD_PAGE_SIZE } from '../../utils/constants';
import { fetchAllPages } from '../../utils/pagination';

// What each scope asks the agent list for.
const SCOPE_PARAMS = new Map([
  ['history', { include_former: true }],
  ['assign', { status: 'active' }],
]);

/**
 * Every sales agent as `{ value: users.id, label }`. `history` is for what already happened (a filter, a penalty): all
 * agents, the former ones marked. `assign` is for new work: active agents only. The scope is in the query key, so no
 * page gets the other's list, and `['salesAgentOptions']` still invalidates both.
 */
const useAgentOptions = ({ scope, enabled = true }) => {
  const { t } = useTranslation(['sales_agents', 'common']);
  const { data } = useQuery({
    queryKey: ['salesAgentOptions', scope],
    queryFn: () => fetchAllPages(
      (page) => staffService.getSalesAgents({ page, per_page: BULK_LOAD_PAGE_SIZE, ...SCOPE_PARAMS.get(scope) }),
      (resp) => resp?.data?.data?.items || [],
      BULK_LOAD_PAGE_SIZE,
    ),
    staleTime: 60_000,
    enabled,
  });
  return (data || []).map((agent) => {
    const name = agent.full_name || agent.phone || `#${agent.user_id}`;
    return {
      value: agent.user_id,
      label: agent.is_former ? t('sales_agents:agent_former_option', '{{name}} (former)', { name }) : name,
    };
  });
};

export default useAgentOptions;
