import React from 'react';
import { Typography } from 'antd';
import { useTranslation } from 'react-i18next';

const { Text } = Typography;

/**
 * What the van of an order's driver lacks for its accessories (spec 2026-11-18 §6.14): the published `van_shortfall`
 * (`VanStockService.van_shortfall`, `[{product_id, product_name, needed, free}]`), one line each, in the one copy every
 * page shows it with: the dispatch row and the Orders page's edit preview and apply. Informational only; nothing here
 * hides or changes a button. Renders nothing for an empty or missing list.
 */
const VanShortfallLines = ({ lines, testIdPrefix }) => {
  const { t } = useTranslation();
  return (lines || []).map((line) => (
    <Text
      key={line.product_id}
      type="warning"
      data-testid={testIdPrefix ? `${testIdPrefix}-${line.product_id}` : undefined}
      style={{ display: 'block', fontSize: 11 }}
    >
      {t('staff:van_stock_shortfall_line', '🚚 Needs: {{needed}} × {{product}} · free: {{free}}', {
        needed: line.needed, product: line.product_name, free: line.free,
      })}
    </Text>
  ));
};

export default VanShortfallLines;
