"""
Cross-Platform User Synchronization Service for BlueStream
Handles user account linking and synchronization between web app and Telegram bot
"""

import logging
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy import or_

from business_app import db
from business_app.models.staff_departure import StaffDeparture
from business_app.models.user import User
from shared.constants import ACCOUNT_MERGE_REFUSED_FOR_GOOD
from shared.enums import UserStatus
from shared.user_names import GENERATED_TELEGRAM_NAME
from shared.validators import is_deliverable_email, merge_tombstone_email
from business_app.services.auth_service import TELEGRAM_SELF_LINK_SOURCES, has_website_password, mask_account_email
from business_app.services.session_revocation_service import REVOKED_BY_ACCOUNT_MERGE, SessionRevocationService
from business_app.services.telegram_reachability_service import TelegramReachabilityService
from business_app.services.token_service import TokenService
from business_app.services.loyalty_service import LoyaltyService, _invalidate_qualifying_points_memo
from business_app.services.staff_service import StaffService
from business_app.utils.exceptions import ConflictError
from business_app.utils.translations import get_translation

logger = logging.getLogger(__name__)

# The merge refusals no other step changes: the phone link ends with the backend's own sentence. The list lives in
# shared/ because the customer bot reads it too (`_LINK_REFUSED_FOR_GOOD`).
MERGE_REFUSED_FOR_GOOD: Tuple[str, ...] = ACCOUNT_MERGE_REFUSED_FOR_GOOD


class CrossPlatformSyncService:
    """Service for handling cross-platform user synchronization and account linking"""

    def __init__(self):
        self.token_service = TokenService()

    @staticmethod
    def merge_blocked_by_canonical_link(*users: Optional[User]) -> bool:
        """Whether a destructive merge must refuse these accounts: one of them already belongs to a
        canonical customer. Merging deletes a user row and reparents FKs; doing that to a clustered
        account would orphan canonical_customer_id members and address-group entries. Linking is the
        non-destructive path. The phone-link offer and its SMS ask this too, so they never promise a
        merge that `auto_link_accounts` refuses.
        """
        return any(user is not None and user.canonical_customer_id is not None for user in users)

    @staticmethod
    def merge_blocked_by_contract(absorbed: Optional[User]) -> bool:
        """Whether the merge must refuse because of a company contract: the account it absorbs holds an address a
        contract covers (spec 2026-12-07 §9 Q2: the address would move to another user while its contract stays with
        this one; an admin unbinds it first), or it is the contact of any contract, of any status (spec 2026-12-15 §9
        Q2: the merge would delete the contract's contact). The phone-link offer, its SMS, its code check and the merge
        itself all ask this."""
        from business_app.services.corporate_contract_service import CorporateContractService

        return absorbed is not None and (
            CorporateContractService.user_holds_contract_address(absorbed.id)
            or CorporateContractService.user_is_contract_contact(absorbed.id)
        )

    @staticmethod
    def refuse_contract_merge(absorbed: Optional[User]) -> None:
        """Refuse (409 `ACCOUNT_MERGE_CONTRACT`) a merge that `merge_blocked_by_contract` blocks."""
        if CrossPlatformSyncService.merge_blocked_by_contract(absorbed):
            raise ConflictError(get_translation("api.auth.error.merge_contract"), error_code="ACCOUNT_MERGE_CONTRACT")

    @staticmethod
    def merge_blocked_by_staff(*, kept: Optional[User], deleted: Optional[User]) -> bool:
        """Whether the merge must refuse: either account is staff now (admin and manager included), or a
        `StaffDeparture` names the account the merge deletes (`deleted`), open or closed, as the person who left or
        who removed or brought back somebody (owner decision 2026-12-17). The merge would delete a staff account with
        its role, or give a customer's Telegram to one; and the departure's foreign keys forbid the delete. The account
        the merge keeps may be former staff: that is how a person who left claims their own account from the customer
        bot by phone (spec 2026-12-16 §5.5, §7.9). The phone-link offer, its SMS, its code check and the merge itself
        all ask this, each saying which account the merge would delete."""
        if any(user is not None and StaffService.is_staff(user) for user in (kept, deleted)):
            return True
        if deleted is None:
            return False
        named = or_(
            StaffDeparture.user_id == deleted.id,
            StaffDeparture.left_by_user_id == deleted.id,
            StaffDeparture.returned_by_user_id == deleted.id,
        )
        return db.session.query(StaffDeparture.query.filter(named).exists()).scalar()

    @staticmethod
    def refuse_staff_merge(*, kept: Optional[User], deleted: Optional[User]) -> None:
        """Refuse (409 `ACCOUNT_MERGE_STAFF`) a merge that `merge_blocked_by_staff`. The text does not say which
        account is staff: its reader may be a customer."""
        if CrossPlatformSyncService.merge_blocked_by_staff(kept=kept, deleted=deleted):
            raise ConflictError(get_translation("api.auth.error.merge_staff_account"), error_code="ACCOUNT_MERGE_STAFF")

    def find_potential_matches(
        self, email: str = None, phone: str = None, telegram_id: str = None, exclude_user_id: int = None
    ) -> List[User]:
        """
        Find potential user account matches across platforms

        Args:
            email: Email to search for
            phone: Phone number to search for
            telegram_id: Telegram ID to search for
            exclude_user_id: User ID to exclude from results

        Returns:
            List of potentially matching User objects
        """
        if not any([email, phone, telegram_id]):
            return []

        query = User.query.filter(User.status == UserStatus.ACTIVE.value)

        if exclude_user_id:
            query = query.filter(User.id != exclude_user_id)

        conditions = []

        if email:
            # Check for exact email match or placeholder telegram emails
            conditions.append(User.email == email)
            # Don't match against placeholder telegram emails
            conditions.append(~User.email.like(f"telegram_%@bluestream.local"))  # noqa: F541

        if phone:
            conditions.append(User.phone == phone)

        if telegram_id:
            conditions.append(User.telegram_id == telegram_id)

        if conditions:
            query = query.filter(or_(*conditions))

        matches = query.all()

        logger.info(f"Found {len(matches)} potential account matches")
        return matches

    def suggest_account_linking(self, current_user: User) -> Dict[str, Any]:
        """
        Analyze current user and suggest potential account linking opportunities

        Args:
            current_user: The current user to analyze

        Returns:
            Dictionary with linking suggestions
        """
        suggestions = {
            "can_link_telegram": False,
            "can_link_web": False,
            "potential_matches": [],
            "linking_benefits": [],
        }

        # Check if user registered via web but no telegram link
        if current_user.registration_source == "web" and not current_user.telegram_id:
            suggestions["can_link_telegram"] = True
            suggestions["linking_benefits"].append("Access via Telegram bot")
            suggestions["linking_benefits"].append("Unified notifications")

        # Check if user registered via telegram but limited web access
        elif current_user.registration_source == "telegram":
            # Check if this is a placeholder email
            if (
                current_user.email
                and current_user.email.startswith("telegram_")
                and current_user.email.endswith("@bluestream.local")
            ):
                suggestions["can_link_web"] = True
                suggestions["linking_benefits"].append("Full web app access")
                suggestions["linking_benefits"].append("Advanced account management")

                # Find potential web accounts with same phone
                if current_user.phone:
                    potential_matches = self.find_potential_matches(
                        phone=current_user.phone, exclude_user_id=current_user.id
                    )
                    suggestions["potential_matches"] = [
                        {
                            "id": match.id,
                            "email": match.email,
                            "name": f"{match.first_name} {match.last_name}".strip(),
                            "registration_source": match.registration_source,
                            "created_at": match.created_at.isoformat(),
                        }
                        for match in potential_matches
                        if match.registration_source == "web"
                    ]

        return suggestions

    def auto_link_accounts(self, primary_user: User, secondary_user: User, link_type: str = "merge") -> Dict[str, Any]:
        """
        Automatically link two user accounts

        Args:
            primary_user: The user account to keep. It always survives, whichever is older: the
                phone-link merge passes the account that owns the phone (spec 2026-10-19 R8a).
            secondary_user: The user account to merge/link
            link_type: 'merge' or 'link' (merge removes secondary, link keeps both)

        Returns:
            Dictionary with result information. A refusal or a failure is `success` False with its
            `error`, and its `error_code` when it has one (`MERGE_REFUSED_FOR_GOOD`).
        """
        try:
            # Validate that accounts can be linked
            if primary_user.id == secondary_user.id:
                raise ValueError("Cannot link user to themselves")

            # Both rows read again under their locks, held until the merge commits: a role saved meanwhile is either
            # seen here, or its save waits and finds the account gone. The fresh read also drops a loaded
            # `addresses` collection, which the delete would cascade onto after the addresses have moved.
            # In id order, each at its own strength. The kept account FOR NO KEY UPDATE, the strength a role save takes
            # (`lock_account`): a row written for it meanwhile (an order, a payment, a notification) checks its
            # foreign key FOR KEY SHARE and goes straight through (E63). The deleted account FOR UPDATE: a row written
            # for it meanwhile waits for the merge, then finds it gone, instead of slipping in after its rows moved
            # and failing the final DELETE. A moved telegram_id or email upgrades the kept row's lock at the end. Then
            # the rows move in THE lock order (the block above `CashCollectionService.lock_order_rows`):
            # subscriptions, orders, payments.
            for user_id in sorted((primary_user.id, secondary_user.id)):
                User.query.filter(User.id == user_id).populate_existing().with_for_update(
                    key_share=user_id == primary_user.id
                ).one_or_none()

            # Every direction below keeps the primary and deletes the secondary.
            self.refuse_staff_merge(kept=primary_user, deleted=secondary_user)
            if self.merge_blocked_by_canonical_link(primary_user, secondary_user):
                raise ValueError("Cannot merge: an account is already linked to a canonical customer")
            self.refuse_contract_merge(secondary_user)

            # Check status - handle both enum and string values
            primary_status = primary_user.status.value if hasattr(primary_user.status, "value") else primary_user.status
            if primary_status != UserStatus.ACTIVE.value:
                raise ValueError("Primary user account is not active")

            # Perform the linking based on registration sources. A claimable account takes the
            # Telegram of a bot signup or of a website account linked from /my-account.
            if (
                primary_user.registration_source in TELEGRAM_SELF_LINK_SOURCES
                and secondary_user.registration_source in ("telegram", "web")
            ):
                return self._link_web_primary_telegram_secondary(primary_user, secondary_user, link_type)
            elif primary_user.registration_source == "telegram" and secondary_user.registration_source == "web":
                return self._link_telegram_primary_web_secondary(primary_user, secondary_user, link_type)
            else:
                return self._merge_same_platform_accounts(primary_user, secondary_user)

        except Exception as e:
            logger.exception("Failed to link accounts %s and %s", primary_user.id, secondary_user.id)
            db.session.rollback()
            return {"success": False, "error": str(e), "error_code": getattr(e, "error_code", None)}

    def _link_web_primary_telegram_secondary(
        self, web_user: User, telegram_user: User, link_type: str
    ) -> Dict[str, Any]:
        """
        Fully merge telegram account into web account.
        Transfers all related data and deletes the telegram user entirely.

        `web_user` is the account that keeps everything (the phone holder); `telegram_user` is the
        one whose Telegram moves to it: a bot signup, or a website account linked from /my-account.
        An account with a website login brings it (spec 2026-10-19 R8b): a real email moves with its
        password and that password's stamp (`password_set_at`), even over the survivor's own email, so
        the customer keeps the website login they just used, and every other login of the survivor ends
        (R8e). That is a website account, or a bot signup that has set a password through the emailed
        link (`has_website_password`, the one rule). A bot signup that never set one brings nothing,
        even with a real email an admin typed: its stored password is one nobody knows.
        """
        secondary_id = telegram_user.id
        primary_id = web_user.id

        logger.info(f"Starting full merge: telegram user {secondary_id} -> web user {primary_id}")

        # Save telegram data to transfer
        telegram_id = telegram_user.telegram_id
        telegram_username = telegram_user.telegram_username
        bot_state = telegram_user.bot_state
        last_bot_interaction = telegram_user.last_bot_interaction
        tg_first_name = telegram_user.first_name
        tg_last_name = telegram_user.last_name
        brings_web_login = is_deliverable_email(telegram_user.email) and has_website_password(telegram_user)
        web_email = telegram_user.email
        web_password_hash = telegram_user.password_hash
        web_password_set_at = telegram_user.password_set_at
        web_email_verified_at = telegram_user.email_verified_at
        web_is_verified = telegram_user.is_verified
        web_preferred_language = telegram_user.preferred_language

        # Step 1: Handle unique constraints FIRST
        self._merge_carts(primary_id, secondary_id)
        self._merge_loyalty_membership(primary_id, secondary_id)

        # Step 2: Transfer all foreign key references
        self._transfer_user_references(primary_id, secondary_id)

        # Step 3: Clear telegram_id (and an email that moves, also unique) from secondary to avoid
        # a constraint violation
        telegram_user.telegram_id = None
        if brings_web_login:
            telegram_user.email = merge_tombstone_email(secondary_id)
        db.session.flush()

        # Step 4: Transfer telegram-specific data to web user
        web_user.telegram_id = telegram_id
        web_user.telegram_username = telegram_username
        # Reachability travels with the chat: both fields, one writer (spec §7.2 d).
        TelegramReachabilityService.copy_state(web_user, telegram_user)
        web_user.bot_state = bot_state
        web_user.last_bot_interaction = last_bot_interaction

        # Update name if web user has incomplete info
        if not web_user.first_name and tg_first_name:
            web_user.first_name = tg_first_name
        if not web_user.last_name and tg_last_name:
            web_user.last_name = tg_last_name

        # The website sign-in, and the language just saved from the page the customer used (D11)
        if brings_web_login:
            if is_deliverable_email(web_user.email):
                logger.info(
                    "User %s drops its email %s for the website login of merged user %s",
                    primary_id,
                    mask_account_email(web_user.email),
                    secondary_id,
                )
            web_user.email = web_email
            web_user.password_hash = web_password_hash
            web_user.password_set_at = web_password_set_at
            web_user.email_verified_at = web_email_verified_at
            web_user.is_verified = web_is_verified
            web_user.preferred_language = web_preferred_language
            # Its password changed: whoever was still signed in to it is signed out (R8e). The
            # tokens the bot gets for it next are issued after the cut-off.
            SessionRevocationService.revoke_all(primary_id, reason=REVOKED_BY_ACCOUNT_MERGE)

        # Step 5: Delete the secondary user entirely
        db.session.delete(telegram_user)
        db.session.commit()

        logger.info(f"Successfully merged and deleted telegram user {secondary_id} into web user {primary_id}")

        return {
            "success": True,
            "primary_user_id": primary_id,
            "deleted_user_id": secondary_id,
            "link_type": "full_merge",
            "message": "Accounts fully merged. Telegram user has been deleted.",
        }

    def _merge_carts(self, primary_id: int, secondary_id: int):
        """Merge cart items from secondary user to primary user, then delete secondary cart."""
        from business_app.services.cart_service import CartService

        CartService.merge_into(primary_id, secondary_id)

    def _merge_loyalty_membership(self, primary_id: int, secondary_id: int):
        """Merge a secondary user's loyalty membership into the primary user.

        Balance is derived from the FIFO ``LoyaltyTransaction`` ledger (loyalty
        SSOT — see ``LoyaltyPoints.calculate_current_balance``), so the merge
        moves the secondary user's ledger lots onto the primary and RECOMPUTES
        the cached balance. It must never sum the cached ``current_balance``
        directly: once the lots move, that would double-count.
        """
        from business_app.models.loyalty import LoyaltyPoints, LoyaltyTransaction

        secondary_points = LoyaltyPoints.query.filter_by(user_id=secondary_id).first()
        if not secondary_points:
            return  # No loyalty membership to merge

        primary_points = LoyaltyPoints.query.filter_by(user_id=primary_id).first()

        dropped_welcome, spent_welcome = self._drop_duplicate_welcome_bonus(primary_id, secondary_id)

        # The ledger is the single source of truth for the balance — always move
        # the secondary user's lots onto the primary so none are orphaned when
        # the secondary user is deleted.
        LoyaltyTransaction.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        # A Core bulk UPDATE fires no ORM events, so the qualifying-points memo
        # for both users would otherwise go stale for the rest of the request.
        _invalidate_qualifying_points_memo(primary_id)
        _invalidate_qualifying_points_memo(secondary_id)

        if primary_points:
            # Roll up the lifetime aggregates (cumulative counters, not balances).
            primary_points.total_earned = (primary_points.total_earned or 0) + (secondary_points.total_earned or 0)
            primary_points.total_redeemed = (primary_points.total_redeemed or 0) + (
                secondary_points.total_redeemed or 0
            )
            primary_points.total_expired = (primary_points.total_expired or 0) + (secondary_points.total_expired or 0)

            # Drop the now-empty secondary membership before recomputing.
            db.session.delete(secondary_points)
            db.session.flush()
        else:
            # Primary has no membership yet — reassign the secondary record.
            secondary_points.user_id = primary_id
            primary_points = secondary_points
            db.session.flush()

        if dropped_welcome:
            primary_points.total_earned = (primary_points.total_earned or 0) - dropped_welcome
        if spent_welcome:
            # Points already spent from the dropped lot stay spent: redraw them FIFO.
            LoyaltyService()._consume_lots_fifo(primary_id, spent_welcome)

        # Recompute the cached balance from the merged ledger (SSOT).
        primary_points.calculate_current_balance()

        db.session.flush()
        logger.info(f"Merged loyalty membership from user {secondary_id} to user {primary_id}")

    def _drop_duplicate_welcome_bonus(self, primary_id: int, secondary_id: int) -> Tuple[int, int]:
        """Delete the secondary's welcome-bonus lots when the primary already has one,
        so a merged account never holds two. Returns (points dropped, points already
        spent from them that must be redrawn from the merged ledger)."""
        if not LoyaltyService.get_welcome_bonus_lots(primary_id):
            return 0, 0

        dropped = spent = 0
        for lot in LoyaltyService.get_welcome_bonus_lots(secondary_id):
            dropped += lot.points
            if not lot.is_expired:
                spent += lot.points - (lot.remaining_points if lot.remaining_points is not None else lot.points)
            db.session.delete(lot)

        if dropped:
            db.session.flush()
            logger.info(
                f"Dropped duplicate welcome bonus ({dropped} pts) of user {secondary_id} merging into {primary_id}"
            )
        return dropped, spent

    def _transfer_user_references(self, primary_id: int, secondary_id: int):
        """Transfer all foreign key references from secondary user to primary user."""
        # Import all models with user_id references
        from business_app.models.order import Order, OrderStatusHistory
        from business_app.models.payment import CreditCard, CustomerCreditPayout, Payment, PaymentTransaction
        from business_app.models.subscription import Subscription, SubscriptionLog
        from business_app.models.notification import Notification, PushNotificationToken
        from business_app.models.review import Review
        from business_app.models.user import UserAddress, UserSession
        from business_app.models.delivery import Delivery, DeliveryStatusHistory, DeliveryPerson
        from business_app.models.loyalty import ReferralProgram
        from business_app.models.analytics import UserBehavior, UserEvent, ProductView
        from business_app.models.audit import AuditLog
        from business_app.models.bottle import BottleFine, BottleLedger
        from business_app.models.customer_link import (
            CanonicalCustomer,
            CustomerDistinctPair,
            CustomerLinkEvent,
            PlaceSuggestionDismissal,
        )

        # In THE lock order (the block above `CashCollectionService.lock_order_rows`): subscriptions (rung 1), then
        # orders (rung 4), then payments (rung 6). A subscription's cancel cascade takes its row, then its orders.
        Subscription.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        SubscriptionLog.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Orders
        Order.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        OrderStatusHistory.query.filter_by(changed_by=secondary_id).update({"changed_by": primary_id})

        # Payments
        Payment.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        PaymentTransaction.query.filter_by(initiated_by=secondary_id).update({"initiated_by": primary_id})
        CreditCard.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Prepayment returns: all four user FKs (customer, paying driver, recording admin, undoing
        # admin). customer_id and driver_user_id are ON DELETE RESTRICT, so a missed re-point
        # fails the terminal delete instead of erasing money history.
        for payout_column in ("customer_id", "driver_user_id", "actor_user_id", "voided_by_user_id"):
            CustomerCreditPayout.query.filter(getattr(CustomerCreditPayout, payout_column) == secondary_id).update(
                {payout_column: primary_id}, synchronize_session=False
            )

        # Notifications
        Notification.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        self._merge_notification_preferences(primary_id, secondary_id)
        PushNotificationToken.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Reviews
        Review.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # User data
        UserAddress.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        UserSession.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Bottle attribution follows the surviving account. bottle_balances is
        # NOT listed: it has no user_id since the place re-key (spec section 4.1).
        # These two still carry NOT NULL / NO ACTION FKs to users, so without
        # this the terminal db.session.delete(secondary_user) aborts on Postgres
        # and dangles in the FK-off test suite — leaving entry.user None and
        # serialize_customer_place_ledger_entry emitting member_name: null.
        BottleLedger.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        BottleFine.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Delivery
        Delivery.query.filter_by(delivery_person_id=secondary_id).update({"delivery_person_id": primary_id})
        DeliveryStatusHistory.query.filter_by(changed_by=secondary_id).update({"changed_by": primary_id})

        # Handle DeliveryPerson (unique constraint)
        secondary_profile = DeliveryPerson.query.filter_by(user_id=secondary_id).first()
        if secondary_profile:
            primary_profile = DeliveryPerson.query.filter_by(user_id=primary_id).first()
            if primary_profile:
                # Primary already has profile, delete secondary's
                db.session.delete(secondary_profile)
            else:
                # Transfer to primary
                secondary_profile.user_id = primary_id

        # Referrals
        ReferralProgram.query.filter_by(referrer_id=secondary_id).update({"referrer_id": primary_id})
        ReferralProgram.query.filter_by(referee_id=secondary_id).update({"referee_id": primary_id})

        # Analytics (nullable user_id)
        UserBehavior.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        UserEvent.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})
        ProductView.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Audit logs
        AuditLog.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

        # Canonical-customer identity (multi-phone linking). The caller deletes
        # the secondary User a few lines later; every FK below points at users.id
        # and shipped NO ACTION, which would abort that DELETE on Postgres.
        # customer_distinct_pairs rows in particular are written for exactly the
        # account pairs this merge flow targets, so they are the expected case,
        # not a corner one. The FKs now carry ondelete (migration f7c3b9e1d5a2)
        # as the DB backstop; the code below is what keeps the SEMANTICS right,
        # and it is also what makes the behaviour observable on SQLite, where the
        # test suite runs with foreign keys OFF.
        #
        # NOTE: auto_link_accounts already refuses to merge when EITHER account
        # carries canonical_customer_id, so a clustered *member* never reaches
        # here — but an admin acting-stamp, a distinct-pair participant and a
        # dangling primary_user_id pointer all can.
        #
        # primary_user_id is the cluster's display "face", not a member list. The
        # fence above means the doomed account is NOT a member of the cluster it
        # fronts, so pointing the face at the surviving account would be wrong —
        # NULL it, exactly as the FK's SET NULL does, and let
        # CustomerLinkService._refresh_primary re-elect the oldest ACTIVE member
        # on the next cluster mutation.
        CanonicalCustomer.query.filter_by(primary_user_id=secondary_id).update({"primary_user_id": None})
        CanonicalCustomer.query.filter_by(created_by_admin_id=secondary_id).update({"created_by_admin_id": primary_id})
        CustomerLinkEvent.query.filter_by(acting_admin_id=secondary_id).update({"acting_admin_id": primary_id})
        PlaceSuggestionDismissal.query.filter_by(dismissed_by_admin_id=secondary_id).update(
            {"dismissed_by_admin_id": primary_id}
        )
        CustomerDistinctPair.query.filter_by(dismissed_by_admin_id=secondary_id).update(
            {"dismissed_by_admin_id": primary_id}
        )

        # A "these two accounts are different people" assertion naming the account
        # being merged away is either disproved by the merge (the pair IS primary
        # + secondary) or has lost its subject. Both user columns are NOT NULL, so
        # there is nothing to null out — drop the rows. Done explicitly rather
        # than left to the ondelete CASCADE so the behaviour is identical on
        # SQLite (test suite, FKs off) and Postgres.
        CustomerDistinctPair.query.filter(
            or_(
                CustomerDistinctPair.user_id_low == secondary_id,
                CustomerDistinctPair.user_id_high == secondary_id,
            )
        ).delete(synchronize_session=False)

        # Reorder reminders (spec 2026-10-09 §10 Merges): the newer setting, every lapse and every
        # event (reachability ones included) move to the survivor. Their user FKs are RESTRICT, so
        # this runs before the caller's delete; all three merge branches come through here.
        from business_app.services.reorder_reminders.actions import ReorderReminderActions

        ReorderReminderActions.on_users_merged(primary_id, secondary_id)

        # Shared-place cases: the asked driver and the deciding admin (both ON DELETE SET NULL, but a
        # case must keep naming the survivor, not lose who was asked or who decided).
        from business_app.models.shared_place_case import SharedPlaceCase

        for case_column in ("asked_driver_id", "decided_by_user_id"):
            SharedPlaceCase.query.filter(getattr(SharedPlaceCase, case_column) == secondary_id).update(
                {case_column: primary_id}, synchronize_session=False
            )

        # Price-change courtesies, notices and actor stamps (RESTRICT FKs to users).
        from business_app.services.price_change.merge import on_users_merged

        on_users_merged(primary_id, secondary_id)

        db.session.flush()
        logger.info(f"Transferred all user references from {secondary_id} to {primary_id}")

    def _merge_notification_preferences(self, primary_id: int, secondary_id: int):
        """Move the secondary user's notification preferences onto the primary user.

        A user holds one row per (type, channel), and anyone who opened the notification settings
        (the website's or the bot's) holds the full default set, so a bulk move breaks that unique
        key whenever both accounts have opened them. Where both hold a row, the survivor's choice
        stays and the secondary's is dropped; every other row moves.
        """
        from business_app.models.notification import NotificationPreference

        kept = {
            (row.notification_type, row.channel) for row in NotificationPreference.query.filter_by(user_id=primary_id)
        }
        for row in NotificationPreference.query.filter_by(user_id=secondary_id):
            if (row.notification_type, row.channel) in kept:
                db.session.delete(row)
        db.session.flush()
        NotificationPreference.query.filter_by(user_id=secondary_id).update({"user_id": primary_id})

    def _link_telegram_primary_web_secondary(
        self, telegram_user: User, web_user: User, link_type: str
    ) -> Dict[str, Any]:
        """
        Fully merge web account into telegram account.
        Transfers all related data and deletes the web user entirely.
        """
        secondary_id = web_user.id
        primary_id = telegram_user.id

        logger.info(f"Starting full merge: web user {secondary_id} -> telegram user {primary_id}")

        # Save web data to transfer
        web_email = web_user.email
        web_password_hash = web_user.password_hash
        web_password_set_at = web_user.password_set_at
        web_phone = web_user.phone
        web_first_name = web_user.first_name
        web_last_name = web_user.last_name
        web_preferred_language = web_user.preferred_language
        web_preferred_currency = web_user.preferred_currency
        web_email_notifications = web_user.email_notifications
        web_sms_notifications = web_user.sms_notifications
        web_email_verified_at = web_user.email_verified_at
        web_phone_verified_at = web_user.phone_verified_at
        web_is_verified = web_user.is_verified

        # Step 1: Handle unique constraints FIRST
        self._merge_carts(primary_id, secondary_id)
        self._merge_loyalty_membership(primary_id, secondary_id)

        # Step 2: Transfer all foreign key references
        self._transfer_user_references(primary_id, secondary_id)

        # Step 3: Clear email from secondary to avoid constraint violation (email is unique)
        web_user.email = merge_tombstone_email(secondary_id)
        web_user.phone = None
        db.session.flush()

        # Step 4: Transfer web-specific data to telegram user
        telegram_user.email = web_email
        telegram_user.password_hash = web_password_hash
        telegram_user.password_set_at = web_password_set_at  # the stamp travels with the password it dates
        telegram_user.phone = web_phone or telegram_user.phone

        # Preserve primary telegram profile names; only backfill missing values
        if web_first_name and (not telegram_user.first_name or telegram_user.first_name == GENERATED_TELEGRAM_NAME):
            telegram_user.first_name = web_first_name
        if web_last_name and not telegram_user.last_name:
            telegram_user.last_name = web_last_name

        # Transfer preferences
        telegram_user.preferred_language = web_preferred_language
        telegram_user.preferred_currency = web_preferred_currency
        telegram_user.email_notifications = web_email_notifications
        telegram_user.sms_notifications = web_sms_notifications

        # Update verification status
        telegram_user.email_verified_at = web_email_verified_at
        telegram_user.phone_verified_at = web_phone_verified_at
        telegram_user.is_verified = web_is_verified

        # Step 5: Delete the secondary user entirely
        db.session.delete(web_user)
        db.session.commit()

        logger.info(f"Successfully merged and deleted web user {secondary_id} into telegram user {primary_id}")

        return {
            "success": True,
            "primary_user_id": primary_id,
            "deleted_user_id": secondary_id,
            "link_type": "full_merge",
            "message": "Accounts fully merged. Web user has been deleted.",
        }

    def _merge_same_platform_accounts(self, primary_user: User, secondary_user: User) -> Dict[str, Any]:
        """
        Merge two accounts from the same platform (keep the primary, whichever is older).
        Fully deletes the secondary user after transferring all data.
        """
        primary_id = primary_user.id
        secondary_id = secondary_user.id

        logger.info(f"Starting same-platform merge: user {secondary_id} -> user {primary_id}")

        # Step 1: Handle unique constraints FIRST
        self._merge_carts(primary_id, secondary_id)
        self._merge_loyalty_membership(primary_id, secondary_id)

        # Step 2: Transfer all foreign key references
        self._transfer_user_references(primary_id, secondary_id)

        # Step 3: Transfer any missing data from secondary to primary
        if not primary_user.phone and secondary_user.phone:
            primary_user.phone = secondary_user.phone
            primary_user.phone_verified_at = secondary_user.phone_verified_at

        if not primary_user.email_verified_at and secondary_user.email_verified_at:
            primary_user.email_verified_at = secondary_user.email_verified_at
            primary_user.is_verified = True

        if not primary_user.preferred_language:
            primary_user.preferred_language = secondary_user.preferred_language

        # Transfer telegram data if primary doesn't have it
        if secondary_user.telegram_id and not primary_user.telegram_id:
            secondary_telegram_id = secondary_user.telegram_id
            secondary_user.telegram_id = None  # Clear to avoid unique constraint
            db.session.flush()
            primary_user.telegram_id = secondary_telegram_id
            primary_user.telegram_username = secondary_user.telegram_username
            TelegramReachabilityService.copy_state(primary_user, secondary_user)
            primary_user.bot_state = secondary_user.bot_state
            primary_user.last_bot_interaction = secondary_user.last_bot_interaction

        # Step 4: Clear unique constraints on secondary before delete
        if secondary_user.email:
            secondary_user.email = merge_tombstone_email(secondary_id)
        if secondary_user.phone:
            secondary_user.phone = None
        db.session.flush()

        # Step 5: Delete the secondary user entirely
        db.session.delete(secondary_user)
        db.session.commit()

        logger.info(f"Successfully merged and deleted user {secondary_id} into user {primary_id}")

        return {
            "success": True,
            "primary_user_id": primary_id,
            "deleted_user_id": secondary_id,
            "link_type": "full_merge",
            "message": "Accounts fully merged and secondary user deleted",
        }

    def get_user_platform_status(self, user: User) -> Dict[str, Any]:
        """
        Get comprehensive platform access status for a user

        Args:
            user: User to analyze

        Returns:
            Dictionary with platform access information
        """
        status = {
            "user_id": user.id,
            "registration_source": user.registration_source,
            "platforms": {
                "web": {
                    "has_access": bool(user.email and not user.email.startswith("telegram_")),
                    "email": user.email if not user.email.startswith("telegram_") else None,
                    "verified": bool(user.email_verified_at),
                    "can_login": has_website_password(user),
                },
                "telegram": {
                    "has_access": bool(user.telegram_id),
                    "telegram_id": user.telegram_id,
                    "username": user.telegram_username,
                    "is_active": user.is_bot_active,
                    "last_interaction": user.last_bot_interaction.isoformat() if user.last_bot_interaction else None,
                },
            },
            "is_fully_linked": False,
            "linking_opportunities": [],
        }

        # Check if fully linked
        status["is_fully_linked"] = (
            status["platforms"]["web"]["has_access"] and status["platforms"]["telegram"]["has_access"]
        )

        # Identify linking opportunities
        if not status["platforms"]["web"]["has_access"]:
            status["linking_opportunities"].append(
                {
                    "type": "link_web_account",
                    "description": "Link with web account for full platform access",
                    "benefits": ["Advanced account management", "Web-based ordering", "Email notifications"],
                }
            )

        if not status["platforms"]["telegram"]["has_access"]:
            status["linking_opportunities"].append(
                {
                    "type": "link_telegram_account",
                    "description": "Link with Telegram for instant bot access",
                    "benefits": ["Quick ordering via bot", "Instant notifications", "Mobile convenience"],
                }
            )

        return status


# Global service instance
cross_platform_sync_service = CrossPlatformSyncService()
