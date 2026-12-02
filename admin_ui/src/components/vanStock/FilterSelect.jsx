import React from 'react';
import { Select } from 'antd';

// One filter of a Van stock history tab: clearable and searchable, named by its label (also its accessible name).
const FilterSelect = ({
  label, value, onChange, options, width = 180,
}) => (
  <Select
    allowClear
    showSearch
    optionFilterProp="label"
    aria-label={label}
    placeholder={label}
    value={value ?? null}
    onChange={(next) => onChange(next ?? undefined)}
    style={{ width }}
    options={options}
  />
);

export default FilterSelect;
