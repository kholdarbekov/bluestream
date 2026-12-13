/**
 * Pure logic for the dispatch stop editor.
 *
 * Everything here is a function of its arguments: no React, no network, no
 * Leaflet. The panel and map components stay thin because the decisions —
 * what a drag does, which pins survive, whether a draft differs from the
 * server — are testable on their own. Mirrors `utils/customerMapLogic.js`.
 */

/** Move `ids[from]` to index `to`, returning a new array. */
export const reorder = (ids, from, to) => {
  const next = [...ids];
  if (from < 0 || from >= next.length || to < 0 || to >= next.length || from === to) return next;
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  return next;
};

/** Nudge one stop by `delta` positions, clamped to the ends. */
export const moveBy = (ids, index, delta) => {
  const target = index + delta;
  if (target < 0 || target >= ids.length) return [...ids];
  return reorder(ids, index, target);
};

/**
 * Pin a stop to wherever it currently sits, or unpin it.
 *
 * A pin means "keep this stop at this slot when you re-solve", so the position
 * is captured from the CURRENT draft order rather than asked for separately —
 * the admin drags a stop where they want it and then locks it.
 */
export const togglePin = (pinned, ids, deliveryId) => {
  const key = String(deliveryId);
  const current = { ...(pinned || {}) };
  if (key in current) {
    // Rebuild without the key rather than `delete current[key]`. A computed
    // member write on an object whose keys originate in caller data is what
    // security/detect-object-injection guards against; going through entries
    // gets the same result without one, and matches `clampPins` below.
    return Object.fromEntries(Object.entries(current).filter(([k]) => k !== key));
  }
  const position = ids.indexOf(deliveryId);
  if (position === -1) return current;
  return { ...current, [key]: position };
};

/**
 * Drop pins whose stop is no longer in `ids`, then set each survivor to its
 * **actual index in `ids`** (not its rank among survivors).
 *
 * Mirrors `RouteOptimizationService.clamp_pins` on the server. Each delivery's
 * pinned slot must match the position it actually occupies in the new route.
 * Without this a pin recorded at slot 2 on a 3-stop route could point past the
 * end of a 2-stop one. The solver would clamp it to "last", silently promoting
 * a mid-route pin to the final stop — exactly the wrong pin choice.
 */
export const clampPins = (pinned, ids) => {
  if (!pinned) return {};
  const indexMap = new Map(ids.map((id, i) => [String(id), i]));
  return Object.entries(pinned)
    .filter(([key]) => indexMap.has(key))
    .reduce((acc, [key]) => ({ ...acc, [key]: indexMap.get(key) }), {});
};

/**
 * `expected_delivery_ids` is the SERVER's set, not the draft's: it is the
 * staleness guard, and sending the draft's own ids would make it vacuous.
 */
export const buildSavePayload = (draft, serverIds) => ({
  ordered_delivery_ids: [...draft.ids],
  pinned: clampPins(draft.pinned, draft.ids),
  expected_delivery_ids: [...serverIds],
});

const samePins = (a, b) => {
  const left = Object.entries(a || {});
  const right = new Map(Object.entries(b || {}));
  if (left.length !== right.size) return false;
  // `has` before `get` so a pin explicitly set to undefined on one side can't
  // read as equal to an absent key on the other.
  return left.every(([k, v]) => right.has(k) && right.get(k) === v);
};

/** True when the draft differs from the server state in order or pins. */
export const isDirty = (draftIds, draftPinned, serverIds, serverPinned) => {
  if (draftIds.length !== serverIds.length) return true;
  // Index read is provably in bounds — the lengths were just compared, and `i`
  // comes from the iteration itself, never from caller data.
  // eslint-disable-next-line security/detect-object-injection
  if (draftIds.some((id, i) => id !== serverIds[i])) return true;
  return !samePins(draftPinned, serverPinned);
};

/**
 * How many leading positions two orders share: the index of the first position
 * where they hold different stops, or the shorter length when one list is a
 * prefix of the other (so identical lists give their full length, and an empty
 * list gives 0).
 *
 * A planned arrival describes the order the plan was made for. In a draft, a
 * stop at an index below this still has the same stops in front of it, so its
 * time stands; from the first moved position on, it no longer does.
 */
export const unchangedPrefixLength = (savedIds, ids) => {
  const saved = savedIds || [];
  const draft = ids || [];
  const shorter = Math.min(saved.length, draft.length);
  let index = 0;
  // Both reads are below `shorter`, the smaller of the two lengths.
  // eslint-disable-next-line security/detect-object-injection
  while (index < shorter && saved[index] === draft[index]) index += 1;
  return index;
};

// Categorical hues for route lines. Replace with the project's validated
// categorical palette (see the `dataviz` skill's references/palette.md) rather
// than extending this list ad hoc — these are placeholders chosen for
// separability in both themes.
const DRIVER_HUES = [210, 28, 145, 280, 55, 190, 330, 95];

/** Stable per-driver colour: the same driver is the same hue every render. */
export const driverColor = (driverId) => {
  const index = Math.abs(Number(driverId) || 0) % DRIVER_HUES.length;
  // Module-private constant array, index reduced mod its own length — in bounds
  // by construction, and the array is never keyed by caller-supplied strings.
  // eslint-disable-next-line security/detect-object-injection
  return `hsl(${DRIVER_HUES[index]}, 68%, 45%)`;
};

/**
 * The one-line "what's in this order" text a stop or pool card shows.
 *
 * Shared by both panels on purpose: the same delivery appears in the pool
 * before assignment and on a route after it, and the two must not describe
 * its contents differently.
 *
 * The backend already decided WHICH items are shown and how many it withheld
 * (`summarize_order_items`); this only renders that decision, and returns
 * null — not an empty string — when there is nothing to say, so the caller
 * can omit the line rather than render an empty one.
 *
 * Tolerates a stop with no `items` key at all: cached geometry/snapshot
 * payloads written before the field existed are still in flight for a while
 * after a deploy, and losing a detail line beats crashing the board.
 */
export const formatStopItems = (stop) => {
  const items = Array.isArray(stop?.items) ? stop.items : [];
  if (items.length === 0) return null;
  const rendered = items
    .map((item) => `${item.product_name} ×${item.quantity}`)
    .join(', ');
  const hidden = Number(stop?.items_hidden_count) || 0;
  return hidden > 0 ? `${rendered}  +${hidden}` : rendered;
};

/**
 * "4.2 km · 11 min" for one measured leg, or null when it wasn't measured.
 *
 * Never estimates. The routing spec forbids presenting a straight-line guess
 * where a measured figure goes, so an absent leg renders as absent.
 */
export const formatLeg = (leg) => {
  if (!leg) return null;
  const km = Number(leg.distance_km);
  const min = Number(leg.duration_minutes);
  if (!Number.isFinite(km) || !Number.isFinite(min)) return null;
  return `${km.toFixed(1)} km · ${Math.round(min)} min`;
};

/**
 * Which measured leg each stop of an order may show, for the saved order or a draft of it.
 *
 * A leg is one measured hop with both ends named by the backend: `delivery_id`
 * (the stop it arrives at) and `from_delivery_id` (the stop it leaves, null for
 * the route's start). It describes a stop only while the stop before it in
 * THIS order is that leg's origin. "Before it" skips stops without
 * coordinates, which no measurement can include; any other stop counts, even
 * one that joined after the last measurement. Once a draft puts another stop
 * in front, the hop the admin sees was never measured.
 *
 * Returns `{ [deliveryId]: { leg, current } }` for every stop that has a leg:
 * `current` is true when the hop is the measured one, false when it is not,
 * and null when the leg predates `from_delivery_id` and cannot be checked.
 */
export const legsForStops = (stops, legs) => {
  if (!Array.isArray(legs)) return {};
  const arriving = new Map(
    legs
      .filter((leg) => leg != null && leg.delivery_id != null)
      .map((leg) => [String(leg.delivery_id), leg]),
  );
  const shown = new Map();
  let previous = null;
  (stops || []).forEach((stop) => {
    const key = String(stop.delivery_id);
    const leg = arriving.get(key);
    if (leg) {
      const checkable = Object.prototype.hasOwnProperty.call(leg, 'from_delivery_id');
      const origin = leg.from_delivery_id == null ? null : String(leg.from_delivery_id);
      shown.set(key, { leg, current: checkable ? origin === previous : null });
    }
    if (stop.lat != null && stop.lng != null) previous = key;
  });
  return Object.fromEntries(shown);
};
