import { useTranslation } from 'react-i18next';

import { vanLabel } from './vanLabel';

/**
 * How the Van stock page words a count (the Stock tab's last count, the Counts tab): its place, its kind and the
 * answering driver's answer. One copy for every count the page shows.
 */
export const useCountWords = () => {
  const { t } = useTranslation();
  const kinds = new Map([
    ['office', t('staff:van_stock_count_kind_office', 'Office count')],
    ['handover', t('staff:van_stock_count_kind_handover', 'Handover count')],
    ['recount', t('staff:van_stock_count_kind_recount', 'Recount')],
  ]);
  const answers = new Map([
    ['agreed', t('staff:van_stock_count_agreed', 'Driver agreed')],
    ['disagreed', t('staff:van_stock_count_disagreed', 'Driver disagreed')],
  ]);
  return {
    place: (count) => (count.vehicle ? vanLabel(count.vehicle) : t('staff:van_stock_warehouse_title', 'Warehouse')),
    kind: (count) => kinds.get(count.kind) ?? count.kind,
    // A van count's answer (a warehouse count has no driver to answer it).
    answerText: (answer) => answers.get(answer) || t('staff:van_stock_count_no_answer', 'No answer from the driver'),
  };
};

export default useCountWords;
