import React, { useRef } from 'react';
import {
  Button, Card, Dropdown, Popconfirm, Space, Tag, Tooltip, Typography,
} from 'antd';
import {
  ArrowDownOutlined, ArrowUpOutlined, HolderOutlined, LockOutlined, PushpinFilled, PushpinOutlined,
  RollbackOutlined, SwapOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import { useTranslation } from 'react-i18next';
import {
  moveBy, reorder, driverColor, formatStopItems, formatLeg, legsForStops, unchangedPrefixLength,
} from './dispatchLogic';
import { formatLocalTime } from '../../utils/dateUtils';
import VanShortfallLines from '../vanStock/VanShortfallLines';

const { Text } = Typography;

/**
 * One driver's stop list, editable.
 *
 * Sequence edits are DRAFT: they bubble up through onReorder/onTogglePin and
 * are persisted only by onSave. Assignment edits (onMove/onPool) are immediate,
 * because the server can legitimately refuse them — a COD-blocked driver, a
 * stop that is no longer claimable — and a draft cannot represent a rejection.
 */
const DriverRoutePanel = ({
  route,
  drivers = [],
  stops = [],
  pinned = {},
  dirty = false,
  saving = false,
  legs = null,
  onFocusStop,
  onReorder,
  onTogglePin,
  onMove,
  onPool,
  onSave,
  onDiscard,
  onReoptimize,
}) => {
  const { t } = useTranslation('delivery');
  const dragFrom = useRef(null);
  const ids = stops.map((s) => s.delivery_id);
  // The first stop is the one the driver is already driving to, and it stays
  // first (`head_locked`, published by DispatchService; owner decision D3): its
  // row cannot move and nothing can move above it. Only while this list still
  // starts with the server's first stop: a draft begun before the driver set
  // off is put right by the server when it is saved.
  const lockedCount = route.head_locked && stops.length > 0
    && route.stops?.[0]?.delivery_id === stops[0].delivery_id ? 1 : 0;
  // A driver with live work but no route row yet (`route_id` null): there is
  // nothing to save an order onto until the optimiser has built the route, so
  // nothing can start an edit either (a draft pauses the board's refresh
  // behind a Save that could never enable).
  const canSave = route.route_id != null;

  // Per-stop travel figures, matched by the stops each leg joins — the
  // backend names both ends on every leg (`routes[].legs`). Never
  // `legs[index]` against this component's own stop list: a stop with no
  // coordinates is not measured, so position is not a valid join key. A leg
  // shows only while this list (a draft included) still has that hop.
  const legsByStop = legsForStops(stops, legs);
  // The header's km/min describe the saved order. While a draft's ORDER
  // differs from it (a pin alone changes no figure) they are kept, marked as
  // the saved order's, until Save measures again.
  const savedIds = (route.stops || []).map((s) => s.delivery_id);
  const orderChanged = dirty && savedIds.join(',') !== ids.join(',');
  const showsSavedFigures = orderChanged && Boolean(route.total_distance_km || route.estimated_duration_minutes);
  // "≈" on every figure that is not a fresh road measurement: stale (the stops
  // changed since) or approximate (a straight-line estimate, decided by the
  // backend as `metrics_approximate`).
  const approx = Boolean(route.metrics_stale || route.metrics_approximate);
  // The delivery plan's estimates (owner decision D13): `planned_arrival_at` /
  // `planned_arrival_day` per stop and `planned_finish_at` per route, all
  // decided by the backend (eta_plan/published.py); this only formats them.
  // They are the plan's expected arrival at the door, a different model from
  // the road measurement above, so `approx` and its "≈" never apply to them.
  // A draft that changes the order keeps a stop's estimate only while every
  // stop in front of it is unchanged; the finish describes the whole saved
  // order, so it hides. A pins-only draft changes no order and keeps them all.
  const plannedPrefix = orderChanged ? unchangedPrefixLength(savedIds, ids) : ids.length;
  const plannedHint = t(
    'ui.dispatch.planned_estimate_hint',
    'Estimate from the delivery plan (updated {{time}}), not a road measurement',
    { time: formatLocalTime(route.planned_at) },
  );
  const rolledHint = t(
    'ui.dispatch.arrival_rolled_hint',
    "The delivery plan moves this stop to a later work day: it does not fit in today's shift",
  );
  const plannedArrival = (stop) => {
    const id = stop.delivery_id;
    if (stop.planned_arrival_day === 'today' && stop.planned_arrival_at) {
      return (
        <Tooltip title={plannedHint}>
          <Text type="secondary" data-testid={`stop-arrival-${id}`} style={{ marginInlineEnd: 6 }}>
            ~{formatLocalTime(stop.planned_arrival_at)}
          </Text>
        </Tooltip>
      );
    }
    if (stop.planned_arrival_day === 'tomorrow') {
      return (
        <Tooltip title={rolledHint}>
          <Tag data-testid={`stop-arrival-tomorrow-${id}`} style={{ marginInlineEnd: 6 }}>
            {t('ui.dispatch.arrival_tomorrow', 'tomorrow')}
          </Tag>
        </Tooltip>
      );
    }
    if (stop.planned_arrival_day === 'later') {
      return (
        <Tooltip title={rolledHint}>
          <Tag data-testid={`stop-arrival-later-${id}`} style={{ marginInlineEnd: 6 }}>
            {t('ui.dispatch.arrival_later', 'later')}
          </Tag>
        </Tooltip>
      );
    }
    return null;
  };

  const handleDrop = (index) => {
    if (!canSave || dragFrom.current === null || dragFrom.current === index || index < lockedCount) return;
    onReorder(reorder(ids, dragFrom.current, index));
    dragFrom.current = null;
  };

  const moveTargets = (deliveryId) => ({
    items: drivers
      .filter((d) => d.driver_id !== route.driver_id)
      .map((d) => ({ key: String(d.driver_id), label: d.full_name })),
    onClick: ({ key }) => onMove(deliveryId, Number(key)),
  });
  // A route implies its own driver exists, but not any OTHER driver to move
  // a stop to — with none, the move Dropdown would open empty. Same defect,
  // same fix as PoolPanel's assign control.
  const hasMoveTargets = drivers.some((d) => d.driver_id !== route.driver_id);

  return (
    <Card
      size="small"
      styles={{ body: { padding: 8 } }}
      title={(
        <Space size={6} wrap>
          <span style={{
            width: 10, height: 10, borderRadius: 5, display: 'inline-block',
            background: driverColor(route.driver_id),
          }}
          />
          <Text strong>{route.driver_name || `#${route.driver_id}`}</Text>
          {/* `metrics_stale` (DispatchService._routes(), set by
              RouteOptimizationService whenever a stop moves on/off this route
              or a re-measure of the sequence fails; cleared by every fresh
              measurement)
              means total_distance_km/estimated_duration_minutes can describe
              a route that no longer matches the stops below. Qualify with
              "≈" + a tooltip rather than showing a confidently wrong number —
              the whole point of the flag existing is that an admin must not
              trust it at face value.

              Separately (final review round, I5): `estimated_duration_minutes`
              is TRAVEL + a flat per-stop service-time allowance
              (`route_optimization_service.py::_sum_route_metrics`, spec 8.4)
              — not travel alone. The number itself is never altered here
              (that would be re-deriving a backend decision in JS, the exact
              thing CLAUDE.md forbids); when it isn't already flagged stale,
              the tooltip instead explains what's included so "62 min" isn't
              read as a pure drive-time estimate. */}
          <Tooltip title={route.metrics_stale
            ? t(
              'ui.dispatch.metrics_stale_hint',
              'This route changed since these figures were last measured — they may not match the current stops',
            )
            : route.metrics_approximate
              ? t(
                'ui.dispatch.metrics_approximate_hint',
                'Straight-line estimate: road distances were unavailable when this route was measured',
              )
              : (route.estimated_duration_minutes
              ? t(
                'ui.dispatch.duration_includes_service_time_hint',
                'Includes stop time (loading/handoff) at each delivery, not travel alone',
              )
              : undefined)}
          >
            <Text
              type="secondary"
              data-testid={route.metrics_stale ? 'route-metrics-stale' : (route.metrics_approximate ? 'route-metrics-approximate' : undefined)}
            >
              {stops.length} {t('ui.dispatch.stops', 'stops')}
              {route.total_distance_km
                ? ` · ${approx ? '≈' : ''}${route.total_distance_km.toFixed(1)} km`
                : ''}
              {route.estimated_duration_minutes
                ? ` · ${approx ? '≈' : ''}${route.estimated_duration_minutes} min`
                : ''}
            </Text>
          </Tooltip>
          {/* The plan's finish: its own element and tooltip, never inside the
              measured figures above (their "≈" and hint describe the road
              measurement, not the plan). */}
          {route.planned_finish_at && !orderChanged && (
            <Tooltip title={plannedHint}>
              <Text type="secondary" data-testid="route-finish">
                {t('ui.dispatch.finish_at', 'finish ~{{time}}', { time: formatLocalTime(route.planned_finish_at) })}
              </Text>
            </Tooltip>
          )}
          {showsSavedFigures && (
            <Tooltip title={t(
              'ui.dispatch.saved_figures_hint',
              'These figures are for the saved order. Save the route to measure the new one.',
            )}
            >
              <Tag data-testid="route-metrics-saved">{t('ui.dispatch.saved_figures', 'saved order')}</Tag>
            </Tooltip>
          )}
          {route.manual_override && (
            <Tag color="gold" data-testid="route-locked-badge">
              {t('ui.dispatch.locked_by', 'Set by')} {route.overridden_by_name || t('ui.dispatch.dispatch', 'dispatch')}
            </Tag>
          )}
        </Space>
      )}
      extra={(
        <Space size={4}>
          <Tooltip
            title={canSave ? undefined : t(
              'ui.dispatch.no_route_yet_hint',
              'This driver has no route yet. It is created once they share their location.',
            )}
          >
            {/* A disabled antd Button fires no hover events: the span carries the tooltip. */}
            <span data-testid="route-save-wrapper">
              <Button
                data-testid="route-save"
                type="primary"
                size="small"
                disabled={!dirty || !canSave}
                loading={saving}
                onClick={onSave}
              >
                {t('ui.dispatch.save_route', 'Save route')}
              </Button>
            </span>
          </Tooltip>
          <Button size="small" disabled={!dirty} onClick={onDiscard}>
            {t('ui.dispatch.discard', 'Discard')}
          </Button>
          <Popconfirm
            title={t('ui.dispatch.reoptimize_confirm', 'Clear the manual order and re-optimise?')}
            onConfirm={onReoptimize}
          >
            <Button size="small" icon={<ThunderboltOutlined />}>
              {t('ui.dispatch.reoptimize', 'Reset to optimal')}
            </Button>
          </Popconfirm>
        </Space>
      )}
    >
      {stops.map((stop, index) => {
        const isPinned = String(stop.delivery_id) in (pinned || {});
        const itemsLine = formatStopItems(stop);
        const measuredLeg = legsByStop[String(stop.delivery_id)];
        // A leg from before `from_delivery_id` (current === null) cannot be
        // checked, so it shows as before only while there is no draft.
        const legIsThisHop = measuredLeg
          && (measuredLeg.current === true || (measuredLeg.current === null && !dirty));
        const leg = legIsThisHop ? formatLeg(measuredLeg.leg) : null;
        // Same qualifier as the header: a stale route's legs may no longer match
        // these stops, and an approximate route's are straight-line estimates.
        const legLine = leg && approx ? `≈${leg}` : leg;
        // The draft put another stop in front of this one: that hop has not
        // been measured, and Save measures it. Without a draft the list is the
        // saved order, and a hop the backend has yet to re-measure shows nothing.
        const legNeedsSave = Boolean(measuredLeg) && !legIsThisHop && dirty;
        const locked = index < lockedCount;
        return (
          <div
            key={stop.delivery_id}
            data-testid={`stop-row-${stop.delivery_id}`}
            data-delivery-id={String(stop.delivery_id)}
            data-locked={locked ? 'true' : undefined}
            draggable={canSave && !locked}
            onDragStart={() => { dragFrom.current = index; }}
            onDragOver={(e) => e.preventDefault()}
            onDrop={() => handleDrop(index)}
            // Clicking the row body moves the map to this stop, which is how
            // the stacked layout keeps the list and the map connected. The
            // action buttons stop propagation themselves (see the group
            // below), so nudging a stop never also yanks the map.
            onClick={() => onFocusStop && onFocusStop(stop)}
            style={{
              display: 'flex', alignItems: 'flex-start', gap: 8, padding: '8px 4px',
              borderBottom: '1px solid rgba(0,0,0,.06)', cursor: locked ? 'default' : 'grab',
            }}
          >
            {locked ? (
              <Tooltip title={t('ui.dispatch.head_locked_hint', 'The driver is on the way to this stop, so it stays first')}>
                <LockOutlined data-testid={`stop-locked-${stop.delivery_id}`} style={{ opacity: 0.6, marginTop: 4 }} />
              </Tooltip>
            ) : (
              <HolderOutlined style={{ opacity: 0.4, marginTop: 4 }} />
            )}
            <Text strong style={{ minWidth: 18 }}>{index + 1}</Text>
            {/* `overflow: hidden` gives the ellipsis span something bounded to
                clip against; `flex: 1, minWidth: 0` alone lets the flex
                algorithm shrink this column, but without a hard bound the
                text itself still dictates the row's min content size.
                (Until 2026-08 a global `.ant-space { width: 100% }` in
                index.css overrode all of this from the sibling action group
                and squeezed this column to exactly 0px — the order number and
                customer name were present in the DOM and invisible on screen.
                See the note in index.css before reintroducing anything of
                that shape.) */}
            <div style={{ flex: 1, minWidth: 0, overflow: 'hidden' }}>
              {/* Travel to THIS stop, above its name — the number describes the
                  hop the driver makes to arrive here, so reading it before the
                  destination matches the order things happen in. Absent
                  whenever the provider did not measure it. */}
              {legLine && (
                <Text
                  type="secondary"
                  data-testid={`stop-leg-${stop.delivery_id}`}
                  style={{ display: 'block', fontSize: 11, opacity: 0.75 }}
                >
                  ↳ {legLine}
                </Text>
              )}
              {legNeedsSave && (
                <Text
                  type="secondary"
                  italic
                  data-testid={`stop-leg-unmeasured-${stop.delivery_id}`}
                  style={{ display: 'block', fontSize: 11, opacity: 0.75 }}
                >
                  ↳ {t('ui.dispatch.leg_save_to_measure', 'save to measure')}
                </Text>
              )}
              {/* antd's `ellipsis` boolean only switches on CSS ellipsis
                  after a layout effect measures `text-overflow` support; it
                  does nothing without `white-space: nowrap` actually applied,
                  which is why this line wrapped one character per line
                  instead of truncating. Setting the properties explicitly
                  does not depend on that timing. */}
              <Text
                ellipsis
                style={{ display: 'block', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
              >
                {stop.in_progress && (
                  <Tag color="processing" data-testid={`stop-in-progress-${stop.delivery_id}`} style={{ marginInlineEnd: 6 }}>
                    {t('ui.dispatch.in_progress', 'In progress')}
                  </Tag>
                )}
                {index < plannedPrefix && plannedArrival(stop)}
                {stop.order_number} · {stop.customer_name}
              </Text>
              <Text
                type="secondary"
                ellipsis
                style={{
                  display: 'block', fontSize: 11, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                }}
              >
                {stop.address_label}
              </Text>
              {itemsLine && (
                <Text
                  data-testid={`stop-items-${stop.delivery_id}`}
                  ellipsis
                  style={{
                    display: 'block', fontSize: 11, color: '#1677ff',
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                  }}
                >
                  {itemsLine}
                </Text>
              )}
              {/* What the driver's van lacks for this stop's accessories (spec 2026-11-18 §6.14), one published
                  `van_shortfall` line each. Informational: it never hides or changes a button. */}
              <VanShortfallLines lines={stop.van_shortfall} testIdPrefix={`stop-van-shortfall-${stop.delivery_id}`} />
            </div>
            {/* `flexShrink: 0`: without it the flex algorithm satisfies this
                row's width by collapsing the text column above to near-zero
                instead of shrinking this fixed-content button group — the
                actual cause of the one-character-per-line rendering. */}
            {/* `stopPropagation`: these controls sit inside the row's
                focus-the-map click target, and reordering a stop must not
                also scroll the map out from under the admin. */}
            <Space
              size={2}
              data-testid={`stop-actions-${stop.delivery_id}`}
              style={{ flexShrink: 0 }}
              onClick={(e) => e.stopPropagation()}
            >
              <Button
                data-testid={`stop-up-${stop.delivery_id}`}
                size="small" type="text" icon={<ArrowUpOutlined />}
                disabled={!canSave || index <= lockedCount}
                onClick={() => onReorder(moveBy(ids, index, -1))}
              />
              <Button
                data-testid={`stop-down-${stop.delivery_id}`}
                size="small" type="text" icon={<ArrowDownOutlined />}
                disabled={!canSave || locked || index === stops.length - 1}
                onClick={() => onReorder(moveBy(ids, index, 1))}
              />
              <Tooltip title={t('ui.dispatch.pin_hint', 'Keep this stop at this position when re-optimising')}>
                <Button
                  data-testid={`stop-pin-${stop.delivery_id}`}
                  size="small" type="text"
                  icon={isPinned ? <PushpinFilled style={{ color: '#faad14' }} /> : <PushpinOutlined />}
                  disabled={!canSave}
                  onClick={() => onTogglePin(stop.delivery_id)}
                />
              </Tooltip>
              <Tooltip title={!hasMoveTargets ? t('ui.dispatch.no_other_drivers', 'No other drivers available') : undefined}>
                {/* antd disabled Buttons don't fire hover events on their
                    own — the Tooltip needs a wrapping element to attach its
                    listeners to. */}
                <span>
                  <Dropdown menu={moveTargets(stop.delivery_id)} trigger={['click']} disabled={!hasMoveTargets}>
                    <Button
                      data-testid={`stop-move-${stop.delivery_id}`}
                      size="small"
                      type="text"
                      icon={<SwapOutlined />}
                      disabled={!hasMoveTargets}
                    />
                  </Dropdown>
                </span>
              </Tooltip>
              <Popconfirm
                title={t('ui.dispatch.pool_confirm', 'Return this stop to the unassigned pool?')}
                onConfirm={() => onPool(stop.delivery_id)}
              >
                <Button data-testid={`stop-pool-${stop.delivery_id}`} size="small" type="text" icon={<RollbackOutlined />} />
              </Popconfirm>
            </Space>
          </div>
        );
      })}
    </Card>
  );
};

export default DriverRoutePanel;
