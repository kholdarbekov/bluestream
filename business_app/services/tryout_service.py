"""Try-out product and bottle-custody workflows."""

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import ColumnElement, Exists, or_, select
from sqlalchemy.orm import joinedload, selectinload

from business_app import db
from business_app.models.delivery import DeliveryPerson
from business_app.models.product import Product
from business_app.models.sales import Outlet
from business_app.models.tryout import (
    ProductTryout,
    ProductTryoutItem,
    TrialContact,
    TrialContactAddress,
    TryoutBottleLedger,
    TryoutTask,
)
from business_app.models.user import User, UserAddress
from business_app.services.auth_service import AuthService
from business_app.services.inventory_service import InventoryService
from business_app.services.maps_service import MapsService
from business_app.services.staff_service import StaffService
from business_app.services.stock_ownership import is_van_stock_owned
from business_app.services.sales.replenishment_service import effective_line_qty_max
from shared.enums import (
    TryoutBottleLedgerEventType,
    TryoutOutcome,
    TryoutStatus,
    TryoutTaskStatus,
    TryoutTaskType,
)
from shared.settings import get_setting
from business_app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from business_app.utils.geo_validation import TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE, ensure_within_delivery_zone
from business_app.utils.translations import get_translation
from business_app.utils.validators import normalize_phone_number

# D24: a shop or office try-out is not converted until its outlet is approved.
TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE = "TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL"
TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_KEY = "error.tryout.convert_outlet_needs_approval"

logger = logging.getLogger(__name__)


class TryoutService:
    """Business logic for try-outs and bottle custody."""

    TRANSFER_NOTE = "Bottles moved to customer balance"

    # A task still to be done: in the pool, or with a driver.
    OPEN_TASK_STATUSES = (TryoutTaskStatus.OPEN, TryoutTaskStatus.ASSIGNED)

    @staticmethod
    def _as_decimal(value: Any) -> Decimal:
        return Decimal(str(value or 0))

    @staticmethod
    def _is_delivery_driver(user_id: Any) -> bool:
        """True when `user_id` is the users.id of someone with a delivery profile."""
        if user_id is None or user_id == "":
            return False
        return db.session.query(DeliveryPerson.id).filter(DeliveryPerson.user_id == int(user_id)).first() is not None

    @staticmethod
    def _resolve_driver_user_id(value: Any) -> Optional[int]:
        """Validate an inbound `assigned_driver_user_id` before it reaches the column.

        `tryout_tasks.assigned_driver_user_id` is FK'd to `users.id`, but the admin
        UI used to post a `delivery_persons.id` — a different, much smaller id space
        that silently resolved to whichever early-registered account happened to own
        that users.id, i.e. a customer. The FK could not catch it (both are valid
        `users.id` values) so the wrong person was rendered as the driver and the
        task became invisible to every real driver. Reject the wrong space loudly.

        Inactive drivers are accepted so existing assignments to deactivated staff
        stay editable rather than 500-ing on the next save. A NEW assignment also
        asks `_hold_driver_or_refuse`.
        """
        if value is None or value == "":
            return None
        user_id = int(value)
        if not TryoutService._is_delivery_driver(user_id):
            raise ValidationError("assigned_driver_user_id must be the user id of a delivery driver")
        return user_id

    @staticmethod
    def _hold_driver(user_id: int) -> bool:
        """Whether this person may work as a driver right now, held until this transaction ends: his DeliveryPerson row
        FOR KEY SHARE (`BottleTrackingService._lock_delivery_persons`), so his removal waits for this task write and
        finds the task, or this write waited for the removal and reads him gone."""
        from business_app.services.bottle_tracking_service import BottleTrackingService

        BottleTrackingService._lock_delivery_persons([user_id], key_share=True)
        return BottleTrackingService.is_active_driver(user_id)

    @staticmethod
    def _hold_driver_or_refuse(user_id: Optional[int]) -> None:
        """`_hold_driver` for a driver the office names on a task (None: nobody named); refused when he may no longer
        drive, as `DeliveryAssignmentService.assign_driver` refuses him a delivery."""
        if user_id is not None and not TryoutService._hold_driver(user_id):
            raise NotFoundError("Driver not found", error_code="STAFF_DRIVER_NOT_FOUND")

    @staticmethod
    def _driver_user_id_or_actor(value: Any, actor_user_id: Any) -> Optional[int]:
        """Resolve the driver for a task, falling back to the actor only if they drive.

        The staff-bot flow relies on the fallback: a driver creating a try-out in the
        bot sends no driver and expects to be assigned to it. An admin doing the same
        must NOT be written in — a task pinned to a non-driver matches nobody in
        `list_tasks_for_driver` and is excluded from the open pool (which only widens
        to `assigned_driver_user_id IS NULL`), stranding the bottles. Returning None
        leaves the task in the pool where a driver can accept it.

        Deliberately LENIENT, unlike `_resolve_driver_user_id`: every caller passes
        either an already-validated payload value or a value already persisted on the
        row. Re-rejecting stored data would make every task the old code corrupted
        impossible to complete — an outage strictly worse than the display bug. A bad
        stored value is dropped here instead, which self-heals the row.

        The actor is written in only while he may still drive (`_hold_driver`): a late
        "Handed over" from someone just removed is booked, because the bottles really
        moved, and leaves the task and its pickup without a driver. Completing a
        hand-off locks its product rows before calling this (`_lock_tryout`).
        """
        if TryoutService._is_delivery_driver(value):
            return int(value)
        if TryoutService._is_delivery_driver(actor_user_id) and TryoutService._hold_driver(actor_user_id):
            return int(actor_user_id)
        return None

    @staticmethod
    def _status_value(value: Any) -> str:
        return value.value if hasattr(value, "value") else str(value)

    @staticmethod
    def _as_utc_datetime(value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    @staticmethod
    def _load_tryout(tryout_id: int) -> ProductTryout:
        tryout = ProductTryout.query.options(
            joinedload(ProductTryout.trial_contact),
            joinedload(ProductTryout.converted_user),
            selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
            selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
            selectinload(ProductTryout.bottle_ledger_entries).joinedload(TryoutBottleLedger.product),
        ).get(tryout_id)
        if not tryout:
            raise NotFoundError("Try-out not found", error_code="TRYOUT_NOT_FOUND")
        return tryout

    @staticmethod
    def _load_task(task_id: int, *, fresh: bool = False) -> TryoutTask:
        """The task with its try-out loaded. `fresh` re-reads rows this request already loaded (`populate_existing`):
        after a lock, the state the lock waited for."""
        query = TryoutTask.query.options(
            joinedload(TryoutTask.tryout).joinedload(ProductTryout.trial_contact),
            joinedload(TryoutTask.tryout).selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
            joinedload(TryoutTask.tryout).selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
            joinedload(TryoutTask.tryout)
            .selectinload(ProductTryout.bottle_ledger_entries)
            .joinedload(TryoutBottleLedger.product),
        )
        if fresh:
            query = query.populate_existing()
        task = query.get(task_id)
        if not task:
            raise NotFoundError("Try-out task not found", error_code="TRYOUT_TASK_NOT_FOUND")
        return task

    @staticmethod
    def _get_or_create_contact(payload: Dict[str, Any]) -> TrialContact:
        phone = (payload.get("phone") or "").strip()
        if not phone:
            raise ValidationError("Trial contact phone is required")

        normalized_phone = normalize_phone_number(phone)
        if not normalized_phone:
            raise ValidationError(get_translation("error.validation.invalid_phone"), error_code="TRYOUT_PHONE_INVALID")
        phone = normalized_phone

        existing = TrialContact.query.filter_by(phone=phone).order_by(TrialContact.id.desc()).first()
        if existing:
            existing.first_name = payload.get("first_name", existing.first_name)
            existing.last_name = payload.get("last_name") or existing.last_name
            existing.company_name = payload.get("company_name") or existing.company_name
            existing.preferred_language = payload.get("preferred_language") or existing.preferred_language or "uz"
            existing.notes = payload.get("notes") or existing.notes
            return existing

        contact = TrialContact(
            first_name=payload["first_name"].strip(),
            last_name=(payload.get("last_name") or "").strip() or None,
            phone=phone,
            company_name=(payload.get("company_name") or "").strip() or None,
            preferred_language=payload.get("preferred_language") or "uz",
            notes=payload.get("notes"),
        )
        db.session.add(contact)
        db.session.flush()
        return contact

    @staticmethod
    def _address_pin(payload: Dict[str, Any], *, editing: Optional[ProductTryout] = None) -> Tuple[Any, Any]:
        """The pin a try-out address payload is saved with, zone-checked BEFORE anything is written (owner decision
        2026-12-14: a try-out is allowed only inside TASHKENT_POLYGON).

        The payload's own pin. A pinless (or half-pinned) payload takes the geocoder's reading of its written line
        when the geocoder places it (`_geocoded_pin`), else it stays as sent: a pinless try-out is allowed, like a
        saved customer address without a pin. A pin outside the zone, placed or geocoded, is refused with the save-time
        refusal customers see (`ensure_within_delivery_zone`) under `TRYOUT_ADDRESS_OUTSIDE_ZONE` -- a geocoded one
        too, as the operator bot refuses a typed line the geocoder places outside. `editing` is the try-out an edit
        saves: its own pin re-sent on its own written line is not a new pin when the address row the write touches
        still holds it, so a legacy out-of-zone try-out stays editable for its other fields (the model backstop allows
        the same unchanged row pin, `_is_kept_pin`).
        """
        latitude, longitude = payload.get("latitude"), payload.get("longitude")
        if latitude is None or longitude is None:
            geocoded = TryoutService._geocoded_pin(payload.get("full_address"), payload.get("city"))
            if geocoded is not None:
                latitude, longitude = geocoded
        if not TryoutService._is_kept_pin(editing, payload.get("full_address"), latitude, longitude):
            ensure_within_delivery_zone(latitude, longitude, error_code=TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE)
        return latitude, longitude

    @staticmethod
    def _is_kept_pin(
        editing: Optional[ProductTryout], full_address: Optional[str], latitude: Any, longitude: Any
    ) -> bool:
        """True when an edit re-sends the try-out's current pin on its current written line AND the contact's address
        row for that line (the row `_create_or_update_address` writes) still holds that pin, so the write leaves the
        row's pin unchanged. A row another try-out has since moved would be moved back: that is a new pin."""
        kept = (editing.address_snapshot or {}) if editing is not None else {}
        line = (full_address or "").strip()
        pin = (latitude, longitude)
        if not kept or line != (kept.get("full_address") or "").strip():
            return False
        if not TryoutService._same_point(pin, (kept.get("latitude"), kept.get("longitude"))):
            return False
        row = TrialContactAddress.query.filter_by(trial_contact_id=editing.trial_contact_id, full_address=line).first()
        return row is not None and TryoutService._same_point(pin, (row.latitude, row.longitude))

    @staticmethod
    def _same_point(a: Tuple[Any, Any], b: Tuple[Any, Any]) -> bool:
        """Two complete pins equal to 6 decimal places (a stored Numeric and a JSON float of it compare equal)."""
        if None in (*a, *b):
            return False
        try:
            return tuple(round(float(value), 6) for value in a) == tuple(round(float(value), 6) for value in b)
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _geocoded_pin(full_address: Optional[str], city: Optional[str]) -> Optional[Tuple[Any, Any]]:
        """The geocoder's pin for a written line, or None when it cannot place it (or is down)."""
        if not full_address or not full_address.strip():
            return None
        try:
            result = MapsService().geocode_address(full_address.strip(), city=city or "Tashkent")
        except Exception:
            return None

        latitude = result.get("latitude") if isinstance(result, dict) else None
        longitude = result.get("longitude") if isinstance(result, dict) else None
        if latitude is None or longitude is None:
            return None
        return latitude, longitude

    @staticmethod
    def _create_or_update_address(
        contact: TrialContact, payload: Dict[str, Any], pin: Tuple[Any, Any]
    ) -> TrialContactAddress:
        """Write the try-out's address with `pin`, the zone-checked pin `_address_pin` resolved for `payload`."""
        if not payload.get("full_address"):
            raise ValidationError("Try-out address is required")

        full_address = payload["full_address"].strip()
        if payload.get("is_default", True):
            TrialContactAddress.query.filter_by(
                trial_contact_id=contact.id,
                is_default=True,
            ).update({"is_default": False})

        address = TrialContactAddress.query.filter_by(
            trial_contact_id=contact.id,
            full_address=full_address,
        ).first()
        if not address:
            address = TrialContactAddress(
                trial_contact_id=contact.id,
                full_address=full_address,
            )
            db.session.add(address)

        address.label = (payload.get("label") or "").strip() or "Try-out"
        address.full_address = full_address
        address.district = payload.get("district")
        address.city = payload.get("city") or "Tashkent"
        # The same pin re-sent (a JSON float of the stored Numeric) is no change, so the zone backstop does not
        # re-judge a legacy row's own pin.
        if not TryoutService._same_point((address.latitude, address.longitude), pin):
            address.latitude, address.longitude = pin
        address.delivery_notes = payload.get("delivery_notes")
        address.is_default = bool(payload.get("is_default", True))
        db.session.flush()
        return address

    @staticmethod
    def _build_address_snapshot(contact: TrialContact, address: TrialContactAddress) -> Dict[str, Any]:
        return {
            "trial_contact_id": contact.id,
            "trial_contact_name": contact.full_name,
            "phone": contact.phone,
            "company_name": contact.company_name,
            "label": address.label,
            "full_address": address.full_address,
            "district": address.district,
            "city": address.city,
            "latitude": float(address.latitude) if address.latitude is not None else None,
            "longitude": float(address.longitude) if address.longitude is not None else None,
            "delivery_notes": address.delivery_notes,
        }

    @staticmethod
    def _matching_account_address(
        user_id: int, snapshot: Dict[str, Any], *, outlet_linked: bool
    ) -> Tuple[Optional[UserAddress], bool]:
        """The customer's own saved address that is the try-out's place, read-only (spec §6.4; 2026-12-08 §1.5).

        A try-out of a customer (not outlet-linked) matches the nearest of their addresses within the duplicate
        radius of its pin; otherwise the newest address with the same written line matches. Returns the address
        (None when nothing matches) and whether it matched by the radius.
        """
        from business_app.services.address_guard_service import possible_duplicates

        if not outlet_linked:
            candidates = possible_duplicates(user_id, snapshot.get("latitude"), snapshot.get("longitude"))
            if candidates:
                return candidates[0][0], True
        line = snapshot.get("full_address")
        existing = next(
            (
                address
                for address in UserAddress.query.filter_by(user_id=user_id).order_by(UserAddress.id.desc())
                if TryoutService._same_written_line(address.full_address, line)
            ),
            None,
        )
        return existing, False

    @staticmethod
    def _same_written_line(account_line: Optional[str], tryout_line: Optional[str]) -> bool:
        """THE "same written line" rule of a try-out's place (spec 2026-12-08 §1.2): both lines written, equal once
        their surrounding spaces are dropped. `_matching_account_address` and `tryout_place_address_id` both ask it."""
        return bool(tryout_line and tryout_line.strip()) and (account_line or "").strip() == tryout_line.strip()

    @staticmethod
    def _converted_address_payload(snapshot: Dict[str, Any], *, is_default: bool) -> Dict[str, Any]:
        """The try-out's address as an account address payload (the admin write's shape)."""
        payload = {
            "title": snapshot.get("label") or "Try-out",
            "full_address": snapshot.get("full_address"),
            "district": snapshot.get("district"),
            "city": snapshot.get("city") or "Tashkent",
            "latitude": snapshot.get("latitude"),
            "longitude": snapshot.get("longitude"),
            "is_default": is_default,
        }
        # The address's own key: `update_user_address` takes no `delivery_notes`, so a conversion onto an existing
        # address used to drop the try-out's door notes. Only real notes are handed over: a try-out without any must
        # not wipe the door notes that address already holds.
        notes = snapshot.get("delivery_notes")
        if notes:
            payload["delivery_instructions"] = notes
        return payload

    @staticmethod
    def _upsert_converted_user_address(
        user_id: int,
        snapshot: Dict[str, Any],
        *,
        outlet_linked: bool,
        actor_id: int,
    ) -> int:
        """Put the try-out's address on the customer without duplicating one they already hold (spec §6.4), and
        return the id of the address it adopted, updated or added.

        The address `_matching_account_address` finds is used. One matched by the duplicate radius is adopted: its
        pin, title and written line stay, it becomes the default, and the try-out's door notes fill it only when it
        has none. One matched by the written line is updated, and never has its pin moved by the customer rules: a
        pinless one takes the snapshot's pin as an admin write (the zone check still applies), or, when an outlet
        holds it, the outlet's pin if it has one, with the outlet moving too. Otherwise a new address is added, the
        admin having confirmed it.
        """
        from business_app.services.address_guard_service import as_point, outlets_holding, pin_changed
        from business_app.services.address_pin_service import AddressPinService

        auth_service = AuthService()
        notes = snapshot.get("delivery_notes")
        existing, nearby = TryoutService._matching_account_address(user_id, snapshot, outlet_linked=outlet_linked)
        if existing is not None and nearby:
            if notes and not existing.delivery_instructions:
                auth_service.update_user_address(user_id, existing.id, {"delivery_instructions": notes})
            if not existing.is_default:
                auth_service.set_default_user_address(user_id, existing.id)
            return existing.id

        payload = TryoutService._converted_address_payload(snapshot, is_default=True)
        if existing is not None:
            latitude, longitude = payload["latitude"], payload["longitude"]
            # An outlet holding the address moves its pin with it (spec 2026-11-23 §4.3): the first pin goes through
            # the outlet path, so the staff OUTLET rule never blocks a conversion. An outlet with a pin keeps it and
            # the address takes it: the try-out point may be a geocoder guess, which must not move a sales geofence.
            holder = outlets_holding([existing.id]).get(existing.id)
            if holder is not None and as_point(holder.latitude, holder.longitude) is not None:
                latitude, longitude = holder.latitude, holder.longitude
            if existing.latitude is None and pin_changed(existing, {"latitude": latitude, "longitude": longitude}):
                # A pinless address gets its first pin as a staff write, never through the customer pin rules
                # (SHARED_PLACE / OUTLET / the duplicate question must not refuse an admin's conversion). First, so
                # its zone check refuses (400) before anything below is written. The holder's own pin out of the
                # zone (a 400 here) is reachable only for an outlet row older than the zone backstop.
                AddressPinService.change_pin(
                    existing,
                    {"latitude": float(latitude), "longitude": float(longitude)},
                    actor=db.session.get(User, actor_id),
                    customer_rules=False,
                    confirm_duplicate=True,
                    outlet=holder,
                )
            # The matched address keeps its pin: the plain update carries no point, so no pin rule runs on it. It
            # makes the address the default too (`is_default` in the payload).
            auth_service.update_user_address(
                user_id, existing.id, {k: v for k, v in payload.items() if k not in ("latitude", "longitude")}
            )
            return existing.id

        return auth_service.add_user_address(user_id, payload, confirm_duplicate=True).id

    @staticmethod
    def tryout_place_address_id(
        tryout: ProductTryout, user_id: int, *, candidate_address_id: Optional[int] = None
    ) -> int:
        """The customer's address the try-out's trial bottles belong to (spec 2026-12-08 §1.2 step 2).

        In this order: the candidate (the first order's address) when it is the same place as the try-out — the
        same place scope as the account address matching the try-out, or within the duplicate radius of the
        try-out's pin, or the same written line; else the account address matching the try-out
        (`_matching_account_address`); else the try-out's address added to the account as a non-default address,
        through the same admin write a conversion adds with (the zone check applies), flushed, never committed:
        this is one step of the caller's transaction (a hand-off under `_lock_tryout`, the first-order hook).
        """
        from business_app.services.address_guard_service import possible_duplicates
        from business_app.services.bottle_tracking_service import BottleTrackingService

        snapshot = tryout.address_snapshot or {}
        matched, _ = TryoutService._matching_account_address(
            user_id, snapshot, outlet_linked=tryout.outlet_id is not None
        )
        candidate = (
            UserAddress.query.filter_by(id=candidate_address_id, user_id=user_id).first()
            if candidate_address_id is not None
            else None
        )
        if candidate is not None:
            same_place = (
                (
                    matched is not None
                    and BottleTrackingService.resolve_scope(candidate.id)
                    == BottleTrackingService.resolve_scope(matched.id)
                )
                or any(
                    address.id == candidate.id
                    for address, _ in possible_duplicates(user_id, snapshot.get("latitude"), snapshot.get("longitude"))
                )
                or TryoutService._same_written_line(candidate.full_address, snapshot.get("full_address"))
            )
            if same_place:
                return candidate.id
        if matched is not None:
            return matched.id
        payload = TryoutService._converted_address_payload(snapshot, is_default=False)
        return AuthService().add_user_address(user_id, payload, confirm_duplicate=True, commit=False).id

    @staticmethod
    def _validate_and_build_items(items_payload: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        # The ceiling is the ORDER line's own -- `effective_line_qty_max()`, never restated here --
        # applied in the one validator all three try-out doors already share (admin, driver,
        # agent) so no door can be the unbounded one.
        qty_max = effective_line_qty_max()
        built_items: List[Dict[str, Any]] = []
        for item_payload in items_payload:
            product = Product.query.get(int(item_payload["product_id"]))
            if not product:
                raise NotFoundError(f"Product {item_payload['product_id']} not found")
            if not product.is_active:
                raise ValidationError(f"Product {product.name} is not active", error_code="TRYOUT_PRODUCT_UNAVAILABLE")
            # `Product.tryout_eligible`: the flag, but never an accessory (spec 2026-11-18 §6.8).
            if not product.tryout_eligible:
                raise ValidationError(
                    f"Product {product.name} is not eligible for try-outs",
                    error_code="TRYOUT_PRODUCT_UNAVAILABLE",
                )

            quantity = int(item_payload["quantity"])
            if quantity < 1:
                raise ValidationError("Try-out item quantity must be positive")
            if quantity > qty_max:
                raise ValidationError(
                    f"Try-out item quantity must be at most {qty_max}",
                    details={
                        "product_id": product.id,
                        "quantity": quantity,
                        "max_quantity": qty_max,
                    },
                )

            # Same SSOT as the order path — a try-out of a non-returnable SKU
            # owes no bottles back.
            returnable_due = product.returnable_bottles_for(quantity)

            built_items.append(
                {
                    "product": product,
                    "quantity": quantity,
                    "unit_price_snapshot": TryoutService._as_decimal(product.base_price),
                    "returnable_bottles_due": returnable_due,
                }
            )
        return built_items

    @staticmethod
    def _contact_name(contact: TrialContact) -> Tuple[str, str]:
        """First and last name as `_update_trial_contact` writes them, so stray spaces are not a new name."""
        return (contact.first_name or "").strip(), (contact.last_name or "").strip()

    @staticmethod
    def _update_trial_contact(contact: TrialContact, payload: Dict[str, Any]) -> None:
        if "first_name" in payload and payload.get("first_name"):
            contact.first_name = payload["first_name"].strip()
        if "last_name" in payload:
            contact.last_name = (payload.get("last_name") or "").strip() or None
        if "phone" in payload and payload.get("phone"):
            normalized_phone = normalize_phone_number(payload["phone"])
            if not normalized_phone:
                raise ValidationError(get_translation("error.validation.invalid_phone"))
            contact.phone = normalized_phone
        if "company_name" in payload:
            contact.company_name = (payload.get("company_name") or "").strip() or None
        if "preferred_language" in payload and payload.get("preferred_language"):
            contact.preferred_language = payload["preferred_language"]
        if "notes" in payload:
            contact.notes = payload.get("notes")

    @staticmethod
    def _replace_tryout_items(tryout: ProductTryout, items_payload: Iterable[Dict[str, Any]]) -> None:
        if tryout.handoff_completed_at:
            raise ValidationError("Try-out items cannot be changed after handoff is completed")

        built_items = TryoutService._validate_and_build_items(items_payload)

        # Mutate through the relationship, not session.delete()/session.add(): a flush does not
        # refresh an already-loaded collection, so raw-FK writes would leave `tryout.items`
        # holding the deleted rows for the rest of the request — and _apply_handoff bills from it.
        tryout.items.clear()
        for item_data in built_items:
            tryout.items.append(
                ProductTryoutItem(
                    product_id=item_data["product"].id,
                    quantity=item_data["quantity"],
                    unit_price_snapshot=item_data["unit_price_snapshot"],
                    returnable_bottles_due=item_data["returnable_bottles_due"],
                )
            )
        db.session.flush()

    @staticmethod
    def _is_open_task(task: TryoutTask) -> bool:
        return TryoutTaskStatus(task.status) in TryoutService.OPEN_TASK_STATUSES

    @staticmethod
    def _get_open_handoff_task(tryout: ProductTryout) -> Optional[TryoutTask]:
        return next(
            (
                task
                for task in (tryout.tasks or [])
                if TryoutService._status_value(task.task_type) == TryoutTaskType.HANDOFF.value
                and TryoutService._is_open_task(task)
            ),
            None,
        )

    @staticmethod
    def _open_pickup_tasks(tryout: ProductTryout) -> List[TryoutTask]:
        return [
            task
            for task in (tryout.tasks or [])
            if TryoutService._status_value(task.task_type) == TryoutTaskType.PICKUP.value
            and TryoutService._is_open_task(task)
        ]

    @staticmethod
    def _get_open_pickup_task(tryout: ProductTryout) -> Optional[TryoutTask]:
        return next(iter(TryoutService._open_pickup_tasks(tryout)), None)

    @staticmethod
    def _get_open_task(tryout: ProductTryout) -> Optional[TryoutTask]:
        """The task a driver sent with an edit goes to (`update_tryout`): the hand-off, then the pickup."""
        return TryoutService._get_open_handoff_task(tryout) or TryoutService._get_open_pickup_task(tryout)

    @staticmethod
    def _assign_tryout_number(tryout: ProductTryout) -> None:
        if tryout.tryout_number:
            return
        year_suffix = datetime.now(UTC).strftime("%y")
        tryout.tryout_number = f"TRY_{tryout.id:06d}_{year_suffix}"

    @staticmethod
    def _calculate_outstanding_from_entries(entries: Iterable[TryoutBottleLedger]) -> Dict[int, Decimal]:
        totals: Dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
        for entry in entries:
            units = TryoutService._as_decimal(entry.units)
            event_type = TryoutService._status_value(entry.event_type)
            if event_type == TryoutBottleLedgerEventType.HANDOFF.value:
                totals[entry.product_id] += units
            elif event_type in (
                TryoutBottleLedgerEventType.PICKUP.value,
                TryoutBottleLedgerEventType.TRANSFER.value,
            ):
                totals[entry.product_id] -= units
            elif event_type == TryoutBottleLedgerEventType.ADJUSTMENT.value:
                totals[entry.product_id] += units
        return totals

    @staticmethod
    def get_outstanding_bottles_by_product(tryout: ProductTryout) -> Dict[int, Decimal]:
        outstanding = TryoutService._calculate_outstanding_from_entries(tryout.bottle_ledger_entries or [])
        return {product_id: units for product_id, units in outstanding.items() if units > 0}

    @staticmethod
    def _was_transferred(tryout: ProductTryout) -> bool:
        """The try-out's trial bottles were moved onto the customer's balance (it has a `TRANSFER` row): a try-out
        moves once (spec 2026-12-08 §1.3)."""
        return any(
            TryoutService._status_value(entry.event_type) == TryoutBottleLedgerEventType.TRANSFER.value
            for entry in (tryout.bottle_ledger_entries or [])
        )

    @staticmethod
    def converted_tryouts_with_trial_bottles(user_ids: List[int]) -> List[Dict[str, Any]]:
        """Every try-out converted into one of these accounts that handed trial bottles over, oldest first, with the
        trial bottles still out (0 once settled).

        A settled try-out stays listed: the shared-place case screen must still tell the admin to book the returned
        empties with "Customer's own bottles" after settling it, not to Close (spec 2026-11-10 §9). A try-out with no
        bottle ledger entry never handed any over, so it explains no empties and is left out. So is one whose trial
        bottles moved onto the customer's balance (a `TRANSFER` row, spec 2026-12-08 §1.3): they are already on the
        balance at the try-out's place, and the screen's "+N" would book them a second time. The hint stays for older
        cases, settled by hand.

        A converted account can carry several try-outs (`converted_user_id` is not unique). The total is the
        float the Tryouts page shows (`serialize_tryout`'s sum, in its product order).
        """
        ids = sorted({int(user_id) for user_id in user_ids if user_id is not None})
        if not ids:
            return []
        tryouts = (
            ProductTryout.query.options(selectinload(ProductTryout.bottle_ledger_entries))
            .filter(ProductTryout.converted_user_id.in_(ids))
            .order_by(ProductTryout.id.asc())
            .all()
        )
        rows = []
        for tryout in tryouts:
            if not tryout.bottle_ledger_entries or TryoutService._was_transferred(tryout):
                continue
            outstanding = TryoutService.get_outstanding_bottles_by_product(tryout)
            total = sum((float(units) for _, units in sorted(outstanding.items())), 0.0)
            rows.append(
                {"tryout_id": tryout.id, "tryout_number": tryout.tryout_number, "outstanding_bottles_total": total}
            )
        return rows

    @staticmethod
    def _compute_total_returnables_due(tryout: ProductTryout) -> Decimal:
        total = Decimal("0.00")
        for item in tryout.items or []:
            total += TryoutService._as_decimal(item.returnable_bottles_due)
        return total

    @staticmethod
    def _compute_pickup_state(tryout: ProductTryout) -> str:
        total_due = TryoutService._compute_total_returnables_due(tryout)
        outstanding = sum(TryoutService.get_outstanding_bottles_by_product(tryout).values(), Decimal("0.00"))
        handoff_recorded = bool(tryout.handoff_completed_at) or any(
            TryoutService._status_value(entry.event_type) == TryoutBottleLedgerEventType.HANDOFF.value
            for entry in (tryout.bottle_ledger_entries or [])
        )
        if total_due <= 0:
            return "no_returnables"
        if not handoff_recorded:
            return "not_due"
        if outstanding <= 0:
            return "returned"
        if outstanding < total_due:
            return "partial"
        return_due_at = TryoutService._as_utc_datetime(tryout.return_due_at)
        if not return_due_at:
            return "not_due"

        now = datetime.now(UTC)
        if return_due_at < now:
            return "overdue"
        if return_due_at <= now + timedelta(days=get_setting("TRYOUT_DUE_SOON_DAYS")):
            return "due_soon"
        return "not_due"

    @staticmethod
    def _quantize_units(value: Any) -> Decimal:
        return TryoutService._as_decimal(value).quantize(Decimal("0.01"))

    @staticmethod
    def _sync_tryout_status(tryout: ProductTryout) -> None:
        if TryoutService._status_value(tryout.status) == TryoutStatus.CANCELLED.value:
            return

        pickup_state = TryoutService._compute_pickup_state(tryout)
        has_open_tasks = any(TryoutService._is_open_task(task) for task in (tryout.tasks or []))

        if pickup_state == "returned" and not has_open_tasks:
            tryout.status = TryoutStatus.CLOSED
            tryout.closed_at = tryout.closed_at or datetime.now(UTC)
            return

        if tryout.handoff_completed_at:
            tryout.status = TryoutStatus.ACTIVE
        else:
            tryout.status = TryoutStatus.SCHEDULED

    @staticmethod
    def _create_task(
        tryout: ProductTryout,
        task_type: TryoutTaskType,
        actor_user_id: Optional[int],
        *,
        assigned_driver_user_id: Optional[int] = None,
        due_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        status: Optional[TryoutTaskStatus] = None,
    ) -> TryoutTask:
        task = TryoutTask(
            tryout_id=tryout.id,
            task_type=task_type,
            status=status or (TryoutTaskStatus.ASSIGNED if assigned_driver_user_id else TryoutTaskStatus.OPEN),
            assigned_driver_user_id=assigned_driver_user_id,
            created_by_user_id=actor_user_id,
            due_at=due_at,
            notes=notes,
        )
        db.session.add(task)
        db.session.flush()
        return task

    @staticmethod
    def _ensure_pickup_task(
        tryout: ProductTryout, actor_user_id: Optional[int], assigned_driver_user_id: Optional[int] = None
    ) -> Optional[TryoutTask]:
        if TryoutService._compute_total_returnables_due(tryout) <= 0:
            return None

        existing = TryoutService._get_open_pickup_task(tryout)
        if existing:
            return existing

        return TryoutService._create_task(
            tryout,
            TryoutTaskType.PICKUP,
            actor_user_id,
            assigned_driver_user_id=assigned_driver_user_id,
            due_at=tryout.return_due_at,
            notes="Auto-created pickup task",
        )

    @staticmethod
    def transfer_trial_bottles_to_customer(
        tryout: ProductTryout, user_id: int, address_id: int, actor_user_id: Optional[int]
    ) -> Decimal:
        """Move the try-out's trial bottles still out onto the customer's normal bottle balance at `address_id`
        (spec 2026-12-08 §1.3) and settle the try-out's own book; returns the units moved (0 when none).

        One `bottle_ledger` row (+M, `TRYOUT_TRANSFER`), one `TRANSFER` try-out row per product, the open pickup
        tasks cancelled, the status re-synced. A try-out moves once: its bottle row is keyed by the try-out, so a
        try-out that already has a `TRANSFER` row moves nothing more. No driver trip is touched: the hand-off
        counted these bottles out of the van, and the customer's return will count them in. Flushes only; the
        caller holds `_lock_tryout` and owns the commit.
        """
        from business_app.services.bottle_tracking_service import BottleTrackingService

        if TryoutService._was_transferred(tryout):
            return Decimal("0")
        outstanding = TryoutService.get_outstanding_bottles_by_product(tryout)
        total = sum(outstanding.values(), Decimal("0"))
        if total <= 0:
            return Decimal("0")

        bottle_row = BottleTrackingService().record_tryout_transfer(
            user_id,
            address_id,
            total,
            tryout_id=tryout.id,
            tryout_number=tryout.tryout_number,
            by_product=outstanding,
            actor_user_id=actor_user_id,
        )
        moved_at = datetime.now(UTC)
        for product_id, units in sorted(outstanding.items()):
            db.session.add(
                TryoutBottleLedger(
                    tryout_id=tryout.id,
                    product_id=product_id,
                    actor_user_id=actor_user_id,
                    event_type=TryoutBottleLedgerEventType.TRANSFER,
                    units=units,
                    occurred_at=moved_at,
                    notes=TryoutService.TRANSFER_NOTE,
                    idempotency_key=f"transfer:tryout:{tryout.id}:product:{product_id}",
                    entry_metadata={"bottle_ledger_id": bottle_row.id},
                )
            )
        for task in TryoutService._open_pickup_tasks(tryout):
            task.status = TryoutTaskStatus.CANCELLED
            task.notes = TryoutService.TRANSFER_NOTE
        db.session.flush()
        db.session.expire(tryout, ["bottle_ledger_entries"])
        TryoutService._sync_tryout_status(tryout)
        return total

    @staticmethod
    def _serialize_outstanding_products(tryout: ProductTryout) -> List[Dict[str, Any]]:
        outstanding = TryoutService.get_outstanding_bottles_by_product(tryout)
        products = {item.product_id: item.product for item in (tryout.items or [])}
        rows = []
        for product_id, units in sorted(outstanding.items()):
            product = products.get(product_id)
            rows.append(
                {
                    "product_id": product_id,
                    "product_name": product.name if product else None,
                    "units": float(units),
                }
            )
        return rows

    @staticmethod
    def serialize_task(task: TryoutTask) -> Dict[str, Any]:
        tryout = task.tryout
        outstanding_products = TryoutService._serialize_outstanding_products(tryout) if tryout else []
        return {
            **task.to_dict(),
            "tryout_number": tryout.tryout_number if tryout else None,
            "trial_contact": tryout.trial_contact.to_dict() if tryout and tryout.trial_contact else None,
            "address_snapshot": tryout.address_snapshot if tryout else {},
            "pickup_state": TryoutService._compute_pickup_state(tryout) if tryout else None,
            "outstanding_bottles_total": sum(row["units"] for row in outstanding_products),
            "outstanding_bottle_products": outstanding_products,
            "assigned_driver_name": task.assigned_driver.full_name if task.assigned_driver else None,
        }

    @staticmethod
    def _serialize_task_driver(task: Optional[TryoutTask]) -> Optional[Dict[str, Any]]:
        if not task:
            return None
        return {
            "user_id": task.assigned_driver_user_id,
            "name": task.assigned_driver.full_name if task.assigned_driver else None,
        }

    @staticmethod
    def serialize_tryout(tryout: ProductTryout) -> Dict[str, Any]:
        outstanding_products = TryoutService._serialize_outstanding_products(tryout)
        handoff_task = next(
            (
                task
                for task in tryout.tasks
                if TryoutService._status_value(task.task_type) == TryoutTaskType.HANDOFF.value
            ),
            None,
        )
        pickup_task = next(
            (
                task
                for task in tryout.tasks
                if TryoutService._status_value(task.task_type) == TryoutTaskType.PICKUP.value
                and TryoutService._status_value(task.status)
                in {TryoutTaskStatus.OPEN.value, TryoutTaskStatus.ASSIGNED.value, TryoutTaskStatus.COMPLETED.value}
            ),
            None,
        )
        converted_user = tryout.converted_user
        first_order = tryout.first_order
        return {
            **tryout.to_dict(),
            "first_order": (
                {
                    "id": first_order.id,
                    "order_number": first_order.order_number,
                    "created_at": first_order.created_at.isoformat() if first_order.created_at else None,
                }
                if first_order
                else None
            ),
            # An outlet try-out whose first order is placed stays PENDING until a manager approves the outlet.
            "awaiting_approval": bool(
                tryout.first_order_id
                and tryout.outlet_id
                and TryoutService._status_value(tryout.outcome) == TryoutOutcome.PENDING.value
            ),
            "trial_contact": tryout.trial_contact.to_dict() if tryout.trial_contact else None,
            "items": [item.to_dict() for item in tryout.items],
            "tasks": [TryoutService.serialize_task(task) for task in sorted(tryout.tasks, key=lambda item: item.id)],
            "ledger": [entry.to_dict() for entry in sorted(tryout.bottle_ledger_entries, key=lambda item: item.id)],
            "pickup_state": TryoutService._compute_pickup_state(tryout),
            "outstanding_bottles_total": sum(row["units"] for row in outstanding_products),
            "outstanding_bottle_products": outstanding_products,
            "assigned_handoff_driver": TryoutService._serialize_task_driver(handoff_task),
            "assigned_pickup_driver": TryoutService._serialize_task_driver(pickup_task),
            # The edit form's driver: the one `update_tryout` compares a sent driver with. The two above also name the
            # driver of a finished task, and sending him back would be a new assignment.
            "open_task_driver": TryoutService._serialize_task_driver(TryoutService._get_open_task(tryout)),
            "converted_user": (
                {
                    "id": converted_user.id,
                    "full_name": converted_user.full_name,
                    "phone": converted_user.phone,
                }
                if converted_user
                else None
            ),
        }

    @staticmethod
    def create_tryout(payload: Dict[str, Any], actor_user_id: Optional[int], *, source: str = "admin") -> ProductTryout:
        # First: a pin the zone refuses leaves nothing behind (no contact, address, try-out or task).
        address_pin = TryoutService._address_pin(payload["address"])
        contact = TryoutService._get_or_create_contact(payload["trial_contact"])
        address = TryoutService._create_or_update_address(contact, payload["address"], address_pin)
        built_items = TryoutService._validate_and_build_items(payload["items"])

        tryout = ProductTryout(
            trial_contact_id=contact.id,
            created_by_user_id=actor_user_id,
            status=TryoutStatus.SCHEDULED,
            outcome=TryoutOutcome.PENDING,
            source=source,
            notes=payload.get("notes"),
            internal_notes=payload.get("internal_notes"),
            address_snapshot=TryoutService._build_address_snapshot(contact, address),
            return_due_at=payload.get("return_due_at"),
        )
        db.session.add(tryout)
        db.session.flush()
        TryoutService._assign_tryout_number(tryout)

        for item_data in built_items:
            db.session.add(
                ProductTryoutItem(
                    tryout_id=tryout.id,
                    product_id=item_data["product"].id,
                    quantity=item_data["quantity"],
                    unit_price_snapshot=item_data["unit_price_snapshot"],
                    returnable_bottles_due=item_data["returnable_bottles_due"],
                )
            )
        db.session.flush()

        assigned_driver_user_id = TryoutService._resolve_driver_user_id(payload.get("assigned_driver_user_id"))
        complete_handoff = bool(payload.get("complete_handoff"))
        if complete_handoff:
            # Before the driver's row (`_lock_tryout`).
            InventoryService.lock_product_rows(item_data["product"].id for item_data in built_items)
        TryoutService._hold_driver_or_refuse(assigned_driver_user_id)

        if complete_handoff:
            handoff_task = TryoutService._create_task(
                tryout,
                TryoutTaskType.HANDOFF,
                actor_user_id,
                assigned_driver_user_id=TryoutService._driver_user_id_or_actor(assigned_driver_user_id, actor_user_id),
                notes="Completed on create",
                status=TryoutTaskStatus.COMPLETED,
            )
            handoff_task.completed_at = datetime.now(UTC)
            handoff_task.completed_by_user_id = actor_user_id
            TryoutService._apply_handoff(tryout, handoff_task, actor_user_id, payload.get("notes"))
        else:
            TryoutService._create_task(
                tryout,
                TryoutTaskType.HANDOFF,
                actor_user_id,
                assigned_driver_user_id=assigned_driver_user_id,
                notes="Initial handoff task",
            )
            TryoutService._sync_tryout_status(tryout)

        db.session.commit()
        return TryoutService._load_tryout(tryout.id)

    @staticmethod
    def _apply_handoff(
        tryout: ProductTryout, task: TryoutTask, actor_user_id: Optional[int], notes: Optional[str]
    ) -> None:
        handoff_at = task.completed_at or datetime.now(UTC)
        # A try-out's stock and bottle liability are booked exactly once. The per-item
        # idempotency key below only dedupes a replay of the *same* task, so gate the booking
        # on the try-out's own hand-off state — a second hand-off task would otherwise
        # decrement stock and ledger the bottles a second time.
        already_applied = tryout.handoff_completed_at is not None
        tryout.handoff_completed_at = handoff_at
        if not tryout.return_due_at:
            tryout.return_due_at = handoff_at + timedelta(days=get_setting("TRYOUT_RETURN_DUE_DAYS"))

        if not already_applied:
            # Product rows before the trip tally below, in id order (spec 2026-11-18 §6.2), and re-read under the
            # lock, so the decrement starts from the stock a cash Delivered may just have committed.
            InventoryService.lock_product_rows(item.product_id for item in tryout.items)
            for item in tryout.items:
                product = item.product
                if product.track_inventory and not is_van_stock_owned(product):
                    product.stock_quantity = max(0, int(product.stock_quantity or 0) - int(item.quantity))
                    product.updated_at = datetime.now(UTC)

                if TryoutService._as_decimal(item.returnable_bottles_due) <= 0:
                    continue

                idempotency_key = f"handoff:task:{task.id}:item:{item.id}"
                existing = TryoutBottleLedger.query.filter_by(idempotency_key=idempotency_key).first()
                if existing:
                    continue
                db.session.add(
                    TryoutBottleLedger(
                        tryout_id=tryout.id,
                        tryout_item_id=item.id,
                        product_id=item.product_id,
                        task_id=task.id,
                        actor_user_id=actor_user_id,
                        event_type=TryoutBottleLedgerEventType.HANDOFF,
                        units=item.returnable_bottles_due,
                        occurred_at=handoff_at,
                        notes=notes or "Try-out handoff completed",
                        idempotency_key=idempotency_key,
                    )
                )

            db.session.flush()

            # Tally tryout-handoff bottles and one-way units (10 L) against the driver's open session (if any).
            # Mirrors the tally done for regular order deliveries so the driver's
            # session discrepancy formula stays balanced.
            from business_app.services.bottle_tracking_service import BottleTrackingService

            total_bottles_handed_off = sum(
                TryoutService._as_decimal(item.returnable_bottles_due)
                for item in tryout.items
                if TryoutService._as_decimal(item.returnable_bottles_due) > 0
            )
            units = BottleTrackingService.trip_units_for_lines(
                (item.product, item.quantity) for item in tryout.items
            ).units
            if actor_user_id and (total_bottles_handed_off > 0 or units):
                try:
                    BottleTrackingService().update_session_delivery_tally(
                        actor_user_id,
                        bottles_delivered=int(total_bottles_handed_off),
                        units=units,
                    )
                except Exception:
                    import logging

                    logging.getLogger(__name__).warning(
                        "[BOTTLE] tryout handoff session tally failed for tryout=%s actor=%s",
                        tryout.id,
                        actor_user_id,
                        exc_info=True,
                    )

        db.session.expire(tryout, ["bottle_ledger_entries"])
        if tryout.converted_user_id:
            # Converted before its hand-off (spec 2026-12-08 §1.5): the bottles go straight onto the customer's
            # balance, so no pickup task is sent for them. The hand-off's own trip tally above is the only one.
            if TryoutService.get_outstanding_bottles_by_product(tryout):
                address_id = TryoutService.tryout_place_address_id(tryout, tryout.converted_user_id)
                TryoutService.transfer_trial_bottles_to_customer(
                    tryout, tryout.converted_user_id, address_id, actor_user_id
                )
        else:
            TryoutService._ensure_pickup_task(
                tryout, actor_user_id, assigned_driver_user_id=task.assigned_driver_user_id
            )
        TryoutService._sync_tryout_status(tryout)

    @staticmethod
    def _lock_tryout(tryout_id: int) -> None:
        """The try-out's row, FOR NO KEY UPDATE until this transaction ends (rows that only point at it never wait).

        Completing a hand-off reads whether it is done (its task's status, `handoff_completed_at`) and then books it:
        the stock, and for the driver's trip the units, which a one-way try-out (no returnable item, so no ledger row
        whose key would refuse a second one) books with nothing else to stop a second pass. Two completions (the
        driver's Handed over and the office's Complete, or the office saving it twice) queue here, and the later one
        reads, after the lock, that the earlier one did it. Taken before the hand-off's product and trip locks, and by
        no path after one. The row of the driver a task is given to (`_hold_driver`) comes after the product rows a
        completed hand-off takes and before any trip row: a trip open takes the accessories' product rows and then his
        row, so the other order would deadlock with it. A no-op on SQLite.
        """
        db.session.query(ProductTryout.id).filter(ProductTryout.id == tryout_id).with_for_update(key_share=True).all()

    @staticmethod
    def complete_handoff_task(task_id: int, actor_user_id: int, notes: Optional[str] = None) -> ProductTryout:
        task = TryoutService._load_task_locked(task_id)
        if TryoutService._status_value(task.task_type) != TryoutTaskType.HANDOFF.value:
            raise ValidationError("Task is not a handoff task")
        if TryoutService._status_value(task.status) == TryoutTaskStatus.COMPLETED.value:
            return TryoutService._load_tryout(task.tryout_id)

        # Before the driver's row (`_lock_tryout`).
        InventoryService.lock_product_rows(item.product_id for item in task.tryout.items)
        task.status = TryoutTaskStatus.COMPLETED
        task.completed_at = datetime.now(UTC)
        task.completed_by_user_id = actor_user_id
        task.assigned_driver_user_id = TryoutService._driver_user_id_or_actor(
            task.assigned_driver_user_id, actor_user_id
        )
        task.notes = notes or task.notes
        TryoutService._apply_handoff(task.tryout, task, actor_user_id, notes)
        db.session.commit()
        return TryoutService._load_tryout(task.tryout_id)

    @staticmethod
    def create_task(tryout_id: int, payload: Dict[str, Any], actor_user_id: int) -> TryoutTask:
        TryoutService._lock_tryout(tryout_id)
        tryout = TryoutService._load_tryout(tryout_id)
        task_type = TryoutTaskType(payload["task_type"])
        if task_type == TryoutTaskType.PICKUP and TryoutService._compute_total_returnables_due(tryout) <= 0:
            raise ValidationError("Pickup task cannot be created for a try-out without returnable bottles")
        due_at = payload.get("due_at") or (tryout.return_due_at if task_type == TryoutTaskType.PICKUP else None)
        assigned_driver_user_id = TryoutService._resolve_driver_user_id(payload.get("assigned_driver_user_id"))
        TryoutService._hold_driver_or_refuse(assigned_driver_user_id)
        task = TryoutService._create_task(
            tryout,
            task_type,
            actor_user_id,
            assigned_driver_user_id=assigned_driver_user_id,
            due_at=due_at,
            notes=payload.get("notes"),
        )
        db.session.commit()
        return TryoutService._load_task(task.id)

    @staticmethod
    def _load_task_locked(task_id: int) -> TryoutTask:
        """The task, re-read under its try-out's lock (`_lock_tryout`, taken first, as the first-order hook and the
        hand-off take it): a task write waits for a hook moving the same try-out's bottles, then reads what it did."""
        tryout_id = db.session.query(TryoutTask.tryout_id).filter(TryoutTask.id == task_id).scalar()
        if tryout_id is None:
            raise NotFoundError("Try-out task not found", error_code="TRYOUT_TASK_NOT_FOUND")
        TryoutService._lock_tryout(tryout_id)
        return TryoutService._load_task(task_id, fresh=True)

    @staticmethod
    def _refuse_cancelled_task(task: TryoutTask) -> None:
        """A cancelled task stays cancelled. Only the transfer cancels one (spec 2026-12-08 §1.3): its bottles moved
        onto the customer's balance, so they are collected with the customer's order, never by this task."""
        if TryoutService._status_value(task.status) == TryoutTaskStatus.CANCELLED.value:
            raise ConflictError(
                "This task was cancelled: its bottles moved to the customer's balance",
                error_code="TRYOUT_TASK_CANCELLED",
            )

    @staticmethod
    def assign_task(task_id: int, driver_user_id: int) -> TryoutTask:
        task = TryoutService._load_task_locked(task_id)
        if TryoutService._status_value(task.status) == TryoutTaskStatus.COMPLETED.value:
            raise ConflictError("Completed task cannot be reassigned")
        TryoutService._refuse_cancelled_task(task)
        assigned_driver_user_id = TryoutService._resolve_driver_user_id(driver_user_id)
        TryoutService._hold_driver_or_refuse(assigned_driver_user_id)
        task.assigned_driver_user_id = assigned_driver_user_id
        task.status = TryoutTaskStatus.ASSIGNED
        db.session.commit()
        return TryoutService._load_task(task.id)

    @staticmethod
    def open_driver_tasks(driver_user_id: int) -> List[int]:
        """Put every task this driver still has to do, hand-off or pickup, back in the pool for everyone: no driver,
        status `open`. A completed or cancelled task keeps him. Returns the task ids, by try-out, then task.

        The try-out's own status stays: `_sync_tryout_status` reads an open and an assigned task alike. Flushes, never
        commits. The caller must hold the rows of these tasks' try-outs (`_lock_tryout`), which every task write
        takes."""
        tasks = (
            TryoutTask.query.filter(
                TryoutTask.assigned_driver_user_id == driver_user_id,
                TryoutTask.status.in_(TryoutService.OPEN_TASK_STATUSES),
            )
            .order_by(TryoutTask.tryout_id, TryoutTask.id)
            .populate_existing()
            .all()
        )
        for task in tasks:
            task.assigned_driver_user_id = None
            task.status = TryoutTaskStatus.OPEN
        db.session.flush()
        return [task.id for task in tasks]

    @staticmethod
    def accept_task(task_id: int, driver_user_id: int) -> TryoutTask:
        task = TryoutService._load_task_locked(task_id)
        if TryoutService._status_value(task.status) == TryoutTaskStatus.COMPLETED.value:
            raise ConflictError("Completed task cannot be accepted", error_code="TRYOUT_TASK_COMPLETED")
        TryoutService._refuse_cancelled_task(task)
        if task.assigned_driver_user_id and task.assigned_driver_user_id != driver_user_id:
            raise ConflictError("Task is already assigned to another driver", error_code="TRYOUT_TASK_TAKEN")
        if not TryoutService._hold_driver(driver_user_id):
            # His own tap, and he passed the staff-bot door before the lock: the door's answer.
            StaffService.assert_driver_still_active(driver_user_id)
        task.assigned_driver_user_id = driver_user_id
        task.status = TryoutTaskStatus.ASSIGNED
        db.session.commit()
        return TryoutService._load_task(task.id)

    @staticmethod
    def record_pickup(
        task_id: int,
        pickups: List[Dict[str, Any]],
        actor_user_id: int,
        *,
        notes: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> ProductTryout:
        # Under the try-out's lock before the outstanding count is read: a pickup racing the first-order transfer
        # would otherwise book PICKUP and TRANSFER for the same bottles.
        task = TryoutService._load_task_locked(task_id)
        if TryoutService._status_value(task.task_type) != TryoutTaskType.PICKUP.value:
            raise ValidationError("Task is not a pickup task")
        if TryoutService._status_value(task.status) == TryoutTaskStatus.COMPLETED.value:
            raise ConflictError("Pickup task already completed", error_code="TRYOUT_TASK_COMPLETED")
        TryoutService._refuse_cancelled_task(task)

        task.assigned_driver_user_id = TryoutService._driver_user_id_or_actor(
            task.assigned_driver_user_id, actor_user_id
        )
        # What is left to collect stays with its driver, or in the pool when it has none.
        task.status = TryoutTaskStatus.ASSIGNED if task.assigned_driver_user_id else TryoutTaskStatus.OPEN

        tryout = task.tryout
        outstanding = TryoutService.get_outstanding_bottles_by_product(tryout)
        for pickup in pickups:
            product_id = int(pickup["product_id"])
            units = TryoutService._quantize_units(pickup["units"])
            if units <= 0:
                raise ValidationError("Pickup units must be positive")
            if product_id not in outstanding:
                raise ValidationError(
                    f"Product {product_id} has no outstanding returnable bottles",
                    error_code="TRYOUT_PICKUP_EXCEEDS_OUTSTANDING",
                )
            if units > outstanding[product_id]:
                raise ValidationError(
                    f"Pickup units for product {product_id} exceed outstanding bottles",
                    error_code="TRYOUT_PICKUP_EXCEEDS_OUTSTANDING",
                )

            line_idempotency_key = (
                f"{idempotency_key}:product:{product_id}"
                if idempotency_key
                else f"pickup:task:{task.id}:product:{product_id}:{datetime.now(UTC).isoformat()}"
            )
            existing = TryoutBottleLedger.query.filter_by(idempotency_key=line_idempotency_key).first()
            if existing:
                continue
            db.session.add(
                TryoutBottleLedger(
                    tryout_id=tryout.id,
                    product_id=product_id,
                    task_id=task.id,
                    actor_user_id=actor_user_id,
                    event_type=TryoutBottleLedgerEventType.PICKUP,
                    units=units,
                    occurred_at=datetime.now(UTC),
                    notes=notes or "Bottle pickup recorded",
                    idempotency_key=line_idempotency_key,
                )
            )

        db.session.flush()
        db.session.expire(tryout, ["bottle_ledger_entries"])
        remaining = TryoutService.get_outstanding_bottles_by_product(tryout)
        task.notes = notes or task.notes
        if not remaining:
            task.status = TryoutTaskStatus.COMPLETED
            task.completed_at = datetime.now(UTC)
            task.completed_by_user_id = actor_user_id
        task.completion_payload = {
            "pickups": [
                {"product_id": int(line["product_id"]), "units": float(TryoutService._as_decimal(line["units"]))}
                for line in pickups
            ],
            "notes": notes,
        }

        # Tally returned tryout bottles against the driver's open session (mirrors handoff tally)
        total_picked_up = sum(TryoutService._as_decimal(p["units"]) for p in pickups)
        if actor_user_id and total_picked_up > 0:
            try:
                from business_app.services.bottle_tracking_service import BottleTrackingService

                BottleTrackingService().update_session_delivery_tally(
                    actor_user_id,
                    bottles_collected=int(total_picked_up),
                )
            except Exception:
                import logging

                logging.getLogger(__name__).warning(
                    "[BOTTLE] tryout pickup session tally failed for task=%s actor=%s",
                    task_id,
                    actor_user_id,
                    exc_info=True,
                )

        TryoutService._sync_tryout_status(tryout)
        db.session.commit()
        return TryoutService._load_tryout(tryout.id)

    @staticmethod
    def adjust_bottles(
        tryout_id: int,
        product_id: int,
        units: Any,
        actor_user_id: int,
        *,
        notes: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> ProductTryout:
        tryout = TryoutService._load_tryout(tryout_id)
        units_decimal = TryoutService._as_decimal(units)
        if units_decimal == 0:
            raise ValidationError("Adjustment units cannot be zero")

        key = (
            idempotency_key
            or f"adjustment:tryout:{tryout_id}:product:{product_id}:{units_decimal}:{datetime.now(UTC).isoformat()}"
        )
        existing = TryoutBottleLedger.query.filter_by(idempotency_key=key).first()
        if existing:
            return TryoutService._load_tryout(tryout_id)

        projected = dict(TryoutService.get_outstanding_bottles_by_product(tryout))
        projected[product_id] = projected.get(product_id, Decimal("0.00")) + TryoutService._quantize_units(
            units_decimal
        )
        if projected[product_id] < 0:
            raise ValidationError("Bottle adjustment would make outstanding quantity negative")

        db.session.add(
            TryoutBottleLedger(
                tryout_id=tryout_id,
                product_id=product_id,
                actor_user_id=actor_user_id,
                event_type=TryoutBottleLedgerEventType.ADJUSTMENT,
                units=TryoutService._quantize_units(units_decimal),
                occurred_at=datetime.now(UTC),
                notes=notes or "Bottle adjustment",
                idempotency_key=key,
            )
        )
        db.session.flush()
        db.session.expire(tryout, ["bottle_ledger_entries"])
        TryoutService._sync_tryout_status(tryout)
        db.session.commit()
        return TryoutService._load_tryout(tryout_id)

    @staticmethod
    def update_tryout(tryout_id: int, payload: Dict[str, Any], actor_user_id: Optional[int] = None) -> ProductTryout:
        # Before the read: a hand-off this edit completes and one the driver completes queue here (`_lock_tryout`).
        TryoutService._lock_tryout(tryout_id)
        tryout = TryoutService._load_tryout(tryout_id)
        contact_updated = False
        address_updated = False
        name_before, phone_before = TryoutService._contact_name(tryout.trial_contact), tryout.trial_contact.phone
        # Before any write: a moved pin the zone refuses changes nothing (the try-out's own pin re-sent is kept).
        address_pin = TryoutService._address_pin(payload["address"], editing=tryout) if payload.get("address") else None

        if payload.get("trial_contact"):
            TryoutService._update_trial_contact(tryout.trial_contact, payload["trial_contact"])
            contact_updated = True

        if payload.get("address"):
            address = TryoutService._create_or_update_address(tryout.trial_contact, payload["address"], address_pin)
            tryout.address_snapshot = TryoutService._build_address_snapshot(tryout.trial_contact, address)
            address_updated = True
        if payload.get("items") is not None:
            TryoutService._replace_tryout_items(tryout, payload["items"])
        if "notes" in payload:
            tryout.notes = payload.get("notes")
        if "internal_notes" in payload:
            tryout.internal_notes = payload.get("internal_notes")
        if "return_due_at" in payload:
            tryout.return_due_at = payload.get("return_due_at")
        if payload.get("outcome"):
            tryout.outcome = TryoutOutcome(payload["outcome"])
        if payload.get("status"):
            tryout.status = TryoutStatus(payload["status"])

        if contact_updated and not address_updated:
            snapshot = dict(tryout.address_snapshot or {})
            snapshot.update(
                {
                    "trial_contact_id": tryout.trial_contact.id,
                    "trial_contact_name": tryout.trial_contact.full_name,
                    "phone": tryout.trial_contact.phone,
                    "company_name": tryout.trial_contact.company_name,
                }
            )
            tryout.address_snapshot = snapshot

        assigned_driver_user_id = TryoutService._resolve_driver_user_id(payload.get("assigned_driver_user_id"))
        completes_handoff = bool(payload.get("complete_handoff")) and not tryout.handoff_completed_at
        if completes_handoff:
            # Before the driver's row (`_lock_tryout`).
            InventoryService.lock_product_rows(item.product_id for item in tryout.items)
        if assigned_driver_user_id:
            task = TryoutService._get_open_task(tryout)
            # The form re-sends `open_task_driver` on every save: only a driver the open task does not already have is
            # a new assignment, so a try-out of a deactivated driver stays editable. With no open task, only a
            # hand-off completed here would name him (its task is made below).
            current_driver_user_id = task.assigned_driver_user_id if task else None
            if (task or completes_handoff) and current_driver_user_id != assigned_driver_user_id:
                TryoutService._hold_driver_or_refuse(assigned_driver_user_id)
            if task:
                task.assigned_driver_user_id = assigned_driver_user_id
                task.status = TryoutTaskStatus.ASSIGNED

        if completes_handoff:
            handoff_task = TryoutService._get_open_handoff_task(tryout)
            if not handoff_task:
                handoff_task = TryoutService._create_task(
                    tryout,
                    TryoutTaskType.HANDOFF,
                    actor_user_id,
                    assigned_driver_user_id=TryoutService._driver_user_id_or_actor(
                        assigned_driver_user_id, actor_user_id
                    ),
                    notes="Completed from edit",
                )
            handoff_task.assigned_driver_user_id = TryoutService._driver_user_id_or_actor(
                handoff_task.assigned_driver_user_id or assigned_driver_user_id, actor_user_id
            )
            handoff_task.status = TryoutTaskStatus.COMPLETED
            handoff_task.completed_at = datetime.now(UTC)
            handoff_task.completed_by_user_id = actor_user_id
            TryoutService._apply_handoff(tryout, handoff_task, actor_user_id, payload.get("notes"))

        # The form sends the contact with every save, and the contact does not follow the account: only what this save
        # changes is synced, so a customer's newer name or phone is never set back to the try-out's old one.
        contact = tryout.trial_contact
        name_changed = TryoutService._contact_name(contact) != name_before
        phone_changed = contact.phone != phone_before
        if tryout.converted_user_id and actor_user_id and (name_changed or phone_changed):
            # D19/I3: the try-out's company is a hint and never classifies the account. Only the person's name and
            # phone sync; type, company, tax ID and subtype are left as they are. `update_user_by_admin` writes name,
            # phone and email unconditionally, so what did not change is passed back as the account has it (an
            # account with no first name takes the contact's: the write needs one).
            account = tryout.converted_user
            named = contact if name_changed or not (account.first_name or "").strip() else account
            AuthService().update_user_by_admin(
                account.id,
                first_name=named.first_name,
                last_name=named.last_name,
                phone=contact.phone if phone_changed else account.phone,
                email=account.email,
                updated_by_admin_id=actor_user_id,
            )

        TryoutService._sync_tryout_status(tryout)
        db.session.commit()
        return TryoutService._load_tryout(tryout.id)

    @staticmethod
    def is_unapproved_business_outlet(outlet: Optional[Outlet]) -> bool:
        """D24: a try-out left at a shop or office sales outlet is not converted; staff approve the outlet instead
        (approval creates the contract). True while the outlet was never approved: staff can still approve it
        (`APPROVABLE_STAGES`), or it has no account (`user_id` None; a `lost` outlet has no reopen path, so
        converting would type the shop contact as a plain person). It ends at approval (owner ruling O2): the
        job that would bypass the contract step acts only on `trial` outlets (`OutletService.update_stages`),
        and Convert after approval is the only path that moves the trial bottles onto the account."""
        # Lazy, as `OutletService.create_tryout_from_field` imports this module lazily.
        from business_app.services.sales.outlet_service import APPROVABLE_STAGES

        return (
            outlet is not None
            and outlet.is_business_outlet
            and (outlet.stage in APPROVABLE_STAGES or outlet.user_id is None)
        )

    @staticmethod
    def convert_refusal(tryout: ProductTryout, viewer_id: int) -> Optional[str]:
        """The one place that decides whether `viewer_id` may convert this try-out: None, or the error code of the
        refusal. Two reasons, and a third is added here only:

        - `SALES_OUTLET_SELF_APPROVAL`: the viewer onboarded the try-out's outlet. Converting is that outlet's
          first activation (`job_tryout_converted`, spec §4.12), so it is the same decision as approving it
          (`OutletService.is_self_approval`);
        - `TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL`: the outlet is a shop or office never approved (D24,
          `is_unapproved_business_outlet`).

        A try-out with no outlet (the admin- and operator-made ones) has neither.
        """
        if tryout.outlet_id is None:
            return None
        # Lazy, as `OutletService.create_tryout_from_field` imports this module lazily.
        from business_app.services.sales.outlet_service import SALES_OUTLET_SELF_APPROVAL_CODE, OutletService

        outlet = db.session.get(Outlet, tryout.outlet_id)
        if outlet is None:
            return None
        if OutletService.is_self_approval(outlet, viewer_id):
            return SALES_OUTLET_SELF_APPROVAL_CODE
        if TryoutService.is_unapproved_business_outlet(outlet):
            return TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE
        return None

    @staticmethod
    def convert_refusal_message(refusal: Optional[str]) -> Optional[str]:
        """The backend-translated text of a `convert_refusal` code, in the request's language, for the admin reads
        to publish next to `can_convert`. The self-approval refusal has no translation key (its 403 text is a
        fixed English string), so it publishes None."""
        if refusal == TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE:
            return get_translation(TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_KEY)
        return None

    @staticmethod
    def convert_decision(tryout: ProductTryout, viewer_id: int) -> Dict[str, Any]:
        """`can_convert`, `convert_refusal` and `convert_refusal_message` from one `convert_refusal` call: what
        both admin reads publish."""
        refusal = TryoutService.convert_refusal(tryout, viewer_id)
        return {
            "can_convert": refusal is None,
            "convert_refusal": refusal,
            "convert_refusal_message": TryoutService.convert_refusal_message(refusal),
        }

    @staticmethod
    def can_convert(tryout: ProductTryout, viewer_id: int) -> bool:
        """Whether `viewer_id` may convert this try-out. The admin reads publish it as `can_convert` and
        `convert_tryout` refuses with `convert_refusal`'s reason, so the Convert button and the refusal cannot
        disagree."""
        return TryoutService.convert_refusal(tryout, viewer_id) is None

    @staticmethod
    def convert_tryout(tryout_id: int, actor_user_id: int) -> Dict[str, Any]:
        tryout = TryoutService._load_tryout(tryout_id)
        if tryout.converted_user_id:
            loaded_tryout = TryoutService._load_tryout(tryout_id)
            return {
                "tryout": loaded_tryout,
                "action": "already_converted",
                "user": loaded_tryout.converted_user,
            }
        # After the idempotent return, before any account is created or linked: a refusal leaves nothing
        # behind (spec §4.12, D24).
        # Lazy, as `OutletService.create_tryout_from_field` imports this module lazily.
        from business_app.services.sales.outlet_service import SALES_OUTLET_SELF_APPROVAL_CODE

        refusal = TryoutService.convert_refusal(tryout, int(actor_user_id))
        if refusal == SALES_OUTLET_SELF_APPROVAL_CODE:
            raise ForbiddenError(
                "You cannot approve an outlet you onboarded",
                error_code=refusal,
                details={"outlet_id": tryout.outlet_id},
            )
        if refusal == TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_CODE:
            raise ConflictError(
                get_translation(TRYOUT_CONVERT_OUTLET_NEEDS_APPROVAL_KEY),
                error_code=refusal,
                details={"outlet_id": tryout.outlet_id},
            )

        # Also before any account is created: a try-out pin the zone refuses (a row older than the try-out zone
        # guard, owner decision 2026-12-14) would be refused as the account's address anyway, after the account
        # was made. The coded 400 asks for the pin to be moved (Edit) first.
        snapshot = tryout.address_snapshot or {}
        ensure_within_delivery_zone(
            snapshot.get("latitude"), snapshot.get("longitude"), error_code=TRYOUT_ADDRESS_OUTSIDE_ZONE_CODE
        )

        contact = tryout.trial_contact
        normalized_contact_phone = normalize_phone_number(contact.phone)
        if not normalized_contact_phone:
            raise ValidationError(get_translation("error.validation.invalid_phone"))
        user = User.query.filter_by(phone=normalized_contact_phone).first()
        action = "linked_existing_user"
        if not user:
            # D19: the company name stays on `trial_contact` and `address_snapshot` as the hint for a later contract;
            # conversion never classifies the account (spec §6.10, I3).
            user = AuthService().create_user_by_admin(
                phone=normalized_contact_phone,
                first_name=contact.first_name,
                last_name=contact.last_name,
                created_by_admin_id=actor_user_id,
            )
            action = "created_user"
        address_id = TryoutService._upsert_converted_user_address(
            user.id,
            snapshot,
            outlet_linked=tryout.outlet_id is not None,
            actor_id=int(actor_user_id),
        )
        # The address writes above commit. The try-out's lock from here to the commit queues this against a
        # hand-off being completed, and the bottle book is re-read under it (spec 2026-12-08 §1.4).
        TryoutService._lock_tryout(tryout_id)
        db.session.expire(tryout, ["bottle_ledger_entries", "tasks"])
        tryout.converted_user_id = user.id
        tryout.converted_at = datetime.now(UTC)
        tryout.outcome = TryoutOutcome.CONVERTED
        TryoutService.transfer_trial_bottles_to_customer(tryout, user.id, address_id, int(actor_user_id))
        db.session.commit()
        return {
            "tryout": TryoutService._load_tryout(tryout_id),
            "action": action,
            "user": user,
        }

    @staticmethod
    def _in_progress_conditions(phone_expr) -> Tuple[ColumnElement, ...]:
        """A try-out still in progress for the trial contact phone `phone_expr`: the outcome is pending, it is not
        cancelled, and no order has picked it up yet. `phone_expr` is a normalized phone string or a phone column
        (`member.phone`); both sides are stored E.164. The one base of `_open_tryouts_query` and of the
        reminder-audience exclusion (spec 2026-12-10 C1), which does not wait for the hand-off."""
        return (
            TrialContact.phone == phone_expr,
            ProductTryout.outcome == TryoutOutcome.PENDING,
            ProductTryout.status != TryoutStatus.CANCELLED,
            ProductTryout.first_order_id.is_(None),
        )

    @staticmethod
    def tryout_in_progress_exists(phone_expr) -> Exists:
        """EXISTS a try-out in progress (`_in_progress_conditions`) on the phone `phone_expr`, for a SQL clause."""
        return (
            select(ProductTryout.id)
            .join(TrialContact, ProductTryout.trial_contact_id == TrialContact.id)
            .where(*TryoutService._in_progress_conditions(phone_expr))
            .exists()
        )

    @staticmethod
    def _open_tryouts_query(phone: str):
        """The rule of spec 2026-12-08 §1.1, as one query: a try-out in progress on `phone`
        (`_in_progress_conditions`) whose hand-off is done. Oldest first. It narrows the shared base because a
        first order picks up only bottles that were actually handed off (spec 2026-12-10 §1.1 keeps this answer
        unchanged). `open_tryouts_for_customer` lists it; the hook re-asks it for one try-out under that
        try-out's lock."""
        return (
            ProductTryout.query.join(TrialContact, ProductTryout.trial_contact_id == TrialContact.id)
            .filter(
                *TryoutService._in_progress_conditions(phone),
                ProductTryout.handoff_completed_at.isnot(None),
            )
            .order_by(ProductTryout.created_at.asc(), ProductTryout.id.asc())
        )

    @staticmethod
    def open_tryouts_for_customer(user: User) -> List[ProductTryout]:
        """The try-outs a first order by `user` picks up (spec 2026-12-08 §1.1), oldest first: the trial contact's
        phone is the account's (both normalized). Linked second-phone accounts are not checked."""
        phone = normalize_phone_number(user.phone) if user.phone else None
        if not phone:
            return []
        return TryoutService._open_tryouts_query(phone).all()

    @staticmethod
    def on_order_placed(order_id: int) -> None:
        """The first-order hook (spec 2026-12-08 §1.2). Called by both order constructors after the order has
        committed; never raises.

        Acts only on the account's first order ever (no other `orders` row for the account, whatever its status). A
        later order that finds open try-outs on the phone logs the skip at INFO (ids only): nothing retries it.
        Each try-out `open_tryouts_for_customer` finds is taken under its lock: it records the order as its first
        order, its trial bottles move onto the account's balance at `tryout_place_address_id`, and one with no outlet
        is converted to the account (no address upsert, the default address untouched). An outlet's try-out is left
        for the admin to approve. One transaction of its own: any failure rolls back only this work, is logged, and
        the order stands.
        """
        from business_app.models.order import Order
        from business_app.utils.transactions import atomic_transaction

        tryout_id: Optional[int] = None
        try:
            with atomic_transaction():
                order = db.session.get(Order, order_id)
                if order is None:
                    return
                user_id = int(order.user_id)
                earlier = (
                    db.session.query(Order.id)
                    .filter(Order.user_id == user_id, Order.id != order.id)
                    .order_by(Order.id.asc())
                    .first()
                )
                user = db.session.get(User, user_id)
                if user is None:
                    return
                if earlier is not None:
                    # Never retried: a try-out skipped here waits for the admin's Convert, so the skip is logged.
                    skipped = [tryout.id for tryout in TryoutService.open_tryouts_for_customer(user)]
                    if skipped:
                        logger.info(
                            "[TRYOUT] first-order hook skipped: not the account's first order order=%s user=%s "
                            "earlier_order=%s tryouts=%s",
                            order_id,
                            user_id,
                            earlier[0],
                            skipped,
                        )
                    return
                actor_user_id = int(order.created_by_staff_id) if order.created_by_staff_id is not None else None
                for candidate in TryoutService.open_tryouts_for_customer(user):
                    tryout_id = candidate.id
                    # Re-asked under the lock: a Convert or another hook may have taken it since the list was read.
                    TryoutService._lock_tryout(tryout_id)
                    tryout = (
                        TryoutService._open_tryouts_query(normalize_phone_number(user.phone))
                        .filter(ProductTryout.id == tryout_id)
                        .populate_existing()
                        .first()
                    )
                    if tryout is None:
                        continue
                    db.session.expire(tryout, ["bottle_ledger_entries", "tasks"])
                    tryout.first_order_id = order.id
                    address_id = TryoutService.tryout_place_address_id(
                        tryout, user_id, candidate_address_id=order.delivery_address_id
                    )
                    TryoutService.transfer_trial_bottles_to_customer(tryout, user_id, address_id, actor_user_id)
                    if tryout.outlet_id is None:
                        tryout.converted_user_id = user_id
                        tryout.converted_at = datetime.now(UTC)
                        tryout.outcome = TryoutOutcome.CONVERTED
                tryout_id = None
        except Exception:
            logger.warning("[TRYOUT] first-order hook failed tryout=%s order=%s", tryout_id, order_id, exc_info=True)

    @staticmethod
    def get_tryout(tryout_id: int) -> ProductTryout:
        return TryoutService._load_tryout(tryout_id)

    @staticmethod
    def get_task(task_id: int) -> Dict[str, Any]:
        return TryoutService.serialize_task(TryoutService._load_task(task_id))

    @staticmethod
    def list_tasks_for_driver(driver_user_id: int, *, include_pool: bool = False) -> List[TryoutTask]:
        query = TryoutTask.query.options(
            joinedload(TryoutTask.tryout).joinedload(ProductTryout.trial_contact),
            joinedload(TryoutTask.tryout).selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
            joinedload(TryoutTask.tryout).selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
            joinedload(TryoutTask.tryout)
            .selectinload(ProductTryout.bottle_ledger_entries)
            .joinedload(TryoutBottleLedger.product),
            joinedload(TryoutTask.assigned_driver),
        ).filter(
            TryoutTask.status.in_(TryoutService.OPEN_TASK_STATUSES),
        )
        if include_pool:
            query = query.filter(
                or_(
                    TryoutTask.assigned_driver_user_id.is_(None),
                    TryoutTask.assigned_driver_user_id == driver_user_id,
                )
            )
        else:
            query = query.filter(TryoutTask.assigned_driver_user_id == driver_user_id)
        return query.order_by(TryoutTask.due_at.asc().nullslast(), TryoutTask.id.asc()).all()

    @staticmethod
    def list_history_for_driver(driver_user_id: int) -> List[TryoutTask]:
        return (
            TryoutTask.query.options(
                joinedload(TryoutTask.tryout).joinedload(ProductTryout.trial_contact),
                joinedload(TryoutTask.tryout).selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
                joinedload(TryoutTask.tryout).selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
                joinedload(TryoutTask.tryout)
                .selectinload(ProductTryout.bottle_ledger_entries)
                .joinedload(TryoutBottleLedger.product),
                joinedload(TryoutTask.assigned_driver),
            )
            .filter(
                TryoutTask.completed_by_user_id == driver_user_id,
                TryoutTask.status == TryoutTaskStatus.COMPLETED,
            )
            .order_by(TryoutTask.completed_at.desc().nullslast(), TryoutTask.id.desc())
            .all()
        )

    @staticmethod
    def list_active_tryouts_for_driver(driver_user_id: int) -> List[ProductTryout]:
        tryouts = (
            ProductTryout.query.options(
                joinedload(ProductTryout.trial_contact),
                joinedload(ProductTryout.converted_user),
                selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
                selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
                selectinload(ProductTryout.bottle_ledger_entries).joinedload(TryoutBottleLedger.product),
            )
            .filter(ProductTryout.status.in_([TryoutStatus.ACTIVE, TryoutStatus.SCHEDULED]))
            .order_by(ProductTryout.id.desc())
            .all()
        )

        filtered = []
        for tryout in tryouts:
            if TryoutService.get_outstanding_bottles_by_product(tryout):
                if any(task.assigned_driver_user_id == driver_user_id for task in tryout.tasks):
                    filtered.append(tryout)
        return filtered


class AdminTryoutService:
    """Admin-oriented querying and reporting for try-outs."""

    @staticmethod
    def _parse_date_boundary(value: str, *, end_of_day: bool = False) -> datetime:
        date_value = datetime.fromisoformat(value).date()
        if end_of_day:
            return datetime(date_value.year, date_value.month, date_value.day, tzinfo=UTC) + timedelta(days=1)
        return datetime(date_value.year, date_value.month, date_value.day, tzinfo=UTC)

    @staticmethod
    def list_tryouts(
        *,
        page: int = 1,
        per_page: int = 20,
        search: Optional[str] = None,
        status: Optional[str] = None,
        outcome: Optional[str] = None,
        pickup_state: Optional[str] = None,
        driver_id: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        due_start_date: Optional[str] = None,
        due_end_date: Optional[str] = None,
        viewer_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        query = ProductTryout.query.options(
            joinedload(ProductTryout.trial_contact),
            joinedload(ProductTryout.converted_user),
            selectinload(ProductTryout.items).joinedload(ProductTryoutItem.product),
            selectinload(ProductTryout.tasks).joinedload(TryoutTask.assigned_driver),
            selectinload(ProductTryout.bottle_ledger_entries).joinedload(TryoutBottleLedger.product),
        )

        if search:
            term = f"%{search.strip()}%"
            query = query.join(TrialContact).filter(
                db.or_(
                    ProductTryout.tryout_number.ilike(term),
                    TrialContact.first_name.ilike(term),
                    TrialContact.last_name.ilike(term),
                    TrialContact.phone.ilike(term),
                    TrialContact.company_name.ilike(term),
                )
            )
        if status:
            query = query.filter(ProductTryout.status == TryoutStatus(status))
        if outcome:
            query = query.filter(ProductTryout.outcome == TryoutOutcome(outcome))
        if start_date:
            query = query.filter(ProductTryout.created_at >= AdminTryoutService._parse_date_boundary(start_date))
        if end_date:
            query = query.filter(
                ProductTryout.created_at < AdminTryoutService._parse_date_boundary(end_date, end_of_day=True)
            )
        if due_start_date:
            query = query.filter(ProductTryout.return_due_at >= AdminTryoutService._parse_date_boundary(due_start_date))
        if due_end_date:
            query = query.filter(
                ProductTryout.return_due_at < AdminTryoutService._parse_date_boundary(due_end_date, end_of_day=True)
            )

        rows = query.order_by(ProductTryout.id.desc()).all()
        serialized = [TryoutService.serialize_tryout(row) for row in rows]

        if pickup_state:
            serialized = [row for row in serialized if row["pickup_state"] == pickup_state]
        if driver_id:
            serialized = [
                row
                for row in serialized
                if (row.get("assigned_handoff_driver") or {}).get("user_id") == driver_id
                or (row.get("assigned_pickup_driver") or {}).get("user_id") == driver_id
            ]

        total = len(serialized)
        start = max(page - 1, 0) * per_page
        end = start + per_page
        page_items = serialized[start:end]
        # Per viewer, like the outlet card (spec §4.12). The due-reminder task and the CSV export
        # have no viewer and publish no flag.
        if viewer_user_id is not None:
            by_id = {row.id: row for row in rows}
            for item in page_items:
                item.update(TryoutService.convert_decision(by_id[item["id"]], viewer_user_id))

        summary = {
            "total_tryouts": total,
            "active_tryouts": sum(1 for row in serialized if row["status"] == TryoutStatus.ACTIVE.value),
            "outstanding_bottles_total": round(sum(row["outstanding_bottles_total"] for row in serialized), 2),
            "due_soon_count": sum(1 for row in serialized if row["pickup_state"] == "due_soon"),
            "overdue_count": sum(1 for row in serialized if row["pickup_state"] == "overdue"),
            "converted_count": sum(1 for row in serialized if row["outcome"] == TryoutOutcome.CONVERTED.value),
            "returned_count": sum(1 for row in serialized if row["pickup_state"] == "returned"),
        }
        summary["collection_rate"] = round((summary["returned_count"] / total) * 100, 2) if total else 0.0

        return {
            "items": page_items,
            "page": page,
            "per_page": per_page,
            "total": total,
            "summary": summary,
        }

    @staticmethod
    def get_tryout(tryout_id: int, *, viewer_user_id: int) -> Dict[str, Any]:
        tryout = TryoutService.get_tryout(tryout_id)
        return {
            **TryoutService.serialize_tryout(tryout),
            **TryoutService.convert_decision(tryout, viewer_user_id),
        }

    @staticmethod
    def get_due_reminder_candidates() -> Dict[str, List[Dict[str, Any]]]:
        rows = AdminTryoutService.list_tryouts(page=1, per_page=10000)
        items = rows["items"]
        return {
            "due_soon": [row for row in items if row["pickup_state"] == "due_soon"],
            "overdue": [row for row in items if row["pickup_state"] == "overdue"],
        }

    @staticmethod
    def export_tryouts(**filters: Any) -> List[Dict[str, Any]]:
        result = AdminTryoutService.list_tryouts(page=1, per_page=10000, **filters)
        return result["items"]
