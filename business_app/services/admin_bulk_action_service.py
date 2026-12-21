"""Admin bulk action service."""

from datetime import datetime, UTC
from typing import Dict, List

from flask import current_app

from business_app import db
from business_app.models.delivery import Delivery
from business_app.models.order import Order
from business_app.models.product import Product
from business_app.models.review import Review
from business_app.models.user import User
from business_app.services.admin_account_guard import (
    check_leaves_an_active_admin,
    check_may_assign_roles,
    check_may_change_account,
)
from business_app.services.delivery_service import DeliveryService
from business_app.services.self_decision import (
    OWN_ACCOUNT_OUT_OF_SERVICE,
    OWN_ACCOUNT_STATUS_REFUSAL,
    takes_own_account_out_of_service,
)
from business_app.services.staff_departure.former import refuse_role_change
from business_app.services.staff_service import StaffService
from business_app.services.stock_ownership import refuse_van_stock_write, stock_owner
from business_app.services.product_fiscal_service import ProductFiscalService
from business_app.services.product_service import clear_cached_product_lists
from business_app.utils.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from shared.enums import OrderStatus, UserRole, UserStatus
from shared.status_transitions import is_valid_order_transition


# A bulk item's conflicts that are expected refusals, logged as a warning: the van does not hold a Delivered's
# accessories (spec 2026-11-18 §6.14). Any other conflict is logged as a failure, with its stack.
_EXPECTED_CONFLICTS = frozenset({"STOCK_NOT_ON_BOARD"})


def _log_conflict(kind: str, action: str, target_id, conflict: ConflictError) -> None:
    if conflict.error_code in _EXPECTED_CONFLICTS:
        current_app.logger.warning(
            "Bulk %s action '%s' refused for %s_id=%s: %s", kind, action, kind, target_id, conflict
        )
    else:
        current_app.logger.exception("Bulk %s action '%s' failed for %s_id=%s", kind, action, kind, target_id)


# `assign_role` writes `users.role` and nothing else, so it is deliberately WITHOUT sales_agent: it would mint an
# agent with no `SalesAgentProfile` behind it -- no districts, no cadence -- and every agent-scoped path would then
# refuse the person it just promoted. Agents are created only through POST /admin/staff/sales-agents, which creates the
# profile in the same call.
ASSIGNABLE_ROLES = (UserRole.CUSTOMER.value, UserRole.ADMIN.value, UserRole.MANAGER.value, UserRole.OPERATOR.value)

# The user actions that take an account out of service, so a driver holding van stock is refused before they run.
DRIVER_LEAVING_ACTIONS = ("deactivate",)


class AdminBulkActionService:
    """Service for admin bulk actions."""

    VALID_ACTIONS = {
        "user": ["activate", "deactivate", "assign_role"],
        "order": ["cancel", "confirm", "process", "mark_delivered"],
        "product": ["activate", "deactivate", "delete", "update_stock"],
        "review": ["approve", "reject", "delete", "feature"],
        "subscription": ["pause", "resume", "cancel"],
        "delivery": ["assign_driver", "mark_in_transit", "mark_delivered"],
    }

    @staticmethod
    def get_valid_actions() -> Dict[str, List[str]]:
        return AdminBulkActionService.VALID_ACTIONS

    @staticmethod
    def is_valid_action(target_type: str, action: str) -> bool:
        valid = AdminBulkActionService.VALID_ACTIONS
        return target_type in valid and action in valid[target_type]

    @staticmethod
    def perform(action, target_type, target_ids, parameters, reason, admin_id):
        """Dispatch and perform bulk action for target type."""
        parameters = parameters or {}

        if target_type == "user":
            return AdminBulkActionService._bulk_action_users(action, target_ids, parameters, reason, admin_id)
        if target_type == "order":
            return AdminBulkActionService._bulk_action_orders(action, target_ids, parameters, reason, admin_id)
        if target_type == "product":
            return AdminBulkActionService._bulk_action_products(action, target_ids, parameters, reason, admin_id)
        if target_type == "review":
            return AdminBulkActionService._bulk_action_reviews(action, target_ids, parameters, reason, admin_id)
        if target_type == "subscription":
            return AdminBulkActionService._bulk_action_subscriptions(action, target_ids, parameters, reason, admin_id)
        if target_type == "delivery":
            return AdminBulkActionService._bulk_action_deliveries(action, target_ids, parameters, reason, admin_id)

        return {
            "success_count": 0,
            "failed_count": len(target_ids),
            "errors": [{"target_type": target_type, "error": "Invalid target type"}],
            "total_errors": 1,
        }

    @staticmethod
    def _bulk_action_users(action, user_ids, parameters, reason, admin_id):
        if action == "assign_role":
            check_may_assign_roles(admin_id)  # the whole request: no row of it is a manager's to change

        success_count = 0
        failed_count = 0
        errors = []

        for user_id in user_ids:
            try:
                user = User.query.get(user_id)
                if not user:
                    failed_count += 1
                    errors.append({"user_id": user_id, "error": "User not found"})
                    continue

                if action == "deactivate" and takes_own_account_out_of_service(
                    user.id, admin_id, UserStatus.INACTIVE.value
                ):
                    failed_count += 1
                    errors.append(
                        {
                            "user_id": user_id,
                            "error": OWN_ACCOUNT_STATUS_REFUSAL,
                            "error_code": OWN_ACCOUNT_OUT_OF_SERVICE,
                        }
                    )
                    continue

                if action == "assign_role":
                    user = StaffService.lock_account(user.id)  # a removal may be taking their roles away right now
                check_may_change_account(user, admin_id)
                if action == "assign_role":
                    refuse_role_change(user, parameters.get("role"))

                # The guards for every action that takes an account out of service, ahead of any write. Assign role
                # asks for the last admin inside `set_account_role`.
                if action in DRIVER_LEAVING_ACTIONS:
                    check_leaves_an_active_admin(user)
                    StaffService.assert_driver_can_be_deactivated(user.id)
                elif action == "assign_role" and parameters.get("role") in ASSIGNABLE_ROLES:
                    StaffService.assert_driver_may_leave(user, new_role=parameters["role"])

                disconnected = None
                if action == "activate":
                    user.status = UserStatus.ACTIVE
                elif action == "deactivate":
                    user.status = UserStatus.INACTIVE
                elif action == "assign_role":
                    new_role = parameters.get("role")
                    if new_role in ASSIGNABLE_ROLES:
                        old_role = user.role
                        # The new role applies at once: the person's logins end (owner decision R9c).
                        # With Redis down this raises, and the user's change rolls back below.
                        disconnected = StaffService.set_account_role(user, new_role)
                        current_app.logger.info("Assigned role %s to user %s (was %s)", new_role, user_id, old_role)
                    else:
                        failed_count += 1
                        errors.append({"user_id": user_id, "error": "Invalid role"})
                        db.session.rollback()  # nothing was written: let go of the account's lock
                        continue

                db.session.commit()
                success_count += 1
                StaffService.tell_staff_bot_disconnected(user.id, disconnected)

            except (ConflictError, ForbiddenError) as e:
                # An expected refusal (a driver who holds van stock, an admin's account, the last admin, former staff):
                # this user is untouched, the rest go on, and the code reaches the page with its details, if any.
                db.session.rollback()
                failed_count += 1
                errors.append(
                    {
                        "user_id": user_id,
                        "error": e.message,
                        "error_code": e.error_code,
                        **({"details": e.details} if e.details else {}),
                    }
                )
                current_app.logger.warning("Bulk user action '%s' refused for user_id=%s: %s", action, user_id, e)
            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"user_id": user_id, "error": str(e)})
                current_app.logger.exception("Bulk user action '%s' failed for user_id=%s", action, user_id)

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }

    @staticmethod
    def _bulk_action_orders(action, order_ids, parameters, reason, admin_id):
        success_count = 0
        failed_count = 0
        errors = []

        for order_id in order_ids:
            try:
                order = Order.query.get(order_id)
                if not order:
                    failed_count += 1
                    errors.append({"order_id": order_id, "error": "Order not found"})
                    continue

                if action == "cancel":
                    if order.status in [OrderStatus.PENDING, OrderStatus.CONFIRMED]:
                        from business_app.services.order_service import OrderService

                        OrderService().cancel_order(
                            order.id,
                            reason=reason,
                            actor_user_id=admin_id,
                        )
                    else:
                        failed_count += 1
                        errors.append(
                            {"order_id": order_id, "error": f"Cannot cancel order with status {order.status}"}
                        )
                        continue

                elif action == "confirm":
                    if is_valid_order_transition(order.status, OrderStatus.CONFIRMED):
                        from business_app.services.order_service import OrderService

                        OrderService().update_order_status(
                            order.id, OrderStatus.CONFIRMED, updated_by=admin_id, notes=reason
                        )
                    else:
                        failed_count += 1
                        errors.append(
                            {"order_id": order_id, "error": f"Cannot confirm order with status {order.status}"}
                        )
                        continue

                elif action == "process":
                    from business_app.services.order_schedule_service import OrderScheduleService

                    # Locked and re-read before the `confirmed` check: a customer may cancel a
                    # confirmed order a driver has accepted (F5, amended 2026-10-21), and the read
                    # above may predate that cancel's commit. The ORDER only: this arm writes the
                    # order and only reads the delivery (F18), so it holds one row and meets a
                    # cancel (Delivery, then Order) in a queue, not a cycle. THE lock order: the
                    # block above `CashCollectionService.lock_order_rows`.
                    order = db.session.get(Order, order.id, with_for_update=True, populate_existing=True)
                    # Both refusals are this arm's own failed item, not the loop's except, which
                    # would log an expected refusal as a crash.
                    refused = None
                    if order.status != OrderStatus.CONFIRMED:
                        refused = f"Cannot process order with status {order.status}"
                    else:
                        # F18: the one forward-move rule.
                        try:
                            OrderScheduleService.assert_can_advance(order)
                        except ValidationError as refusal:
                            refused = refusal.message
                    if refused is not None:
                        failed_count += 1
                        errors.append({"order_id": order_id, "error": refused})
                        # The refused item wrote nothing and earlier items have committed: end
                        # its transaction now, which releases the Order lock it took.
                        db.session.rollback()
                        continue
                    order.status = OrderStatus.PREPARING

                elif action == "mark_delivered":
                    if is_valid_order_transition(order.status, OrderStatus.DELIVERED):
                        from business_app.services.order_service import OrderService

                        OrderService().update_order_status(
                            order.id, OrderStatus.DELIVERED, updated_by=admin_id, notes=reason
                        )
                    else:
                        failed_count += 1
                        errors.append(
                            {"order_id": order_id, "error": f"Cannot mark as delivered with status {order.status}"}
                        )
                        continue

                db.session.commit()
                success_count += 1

            except ConflictError as conflict:
                # Listed like any failure, and the rest go through; only the expected refusal is logged as one.
                db.session.rollback()
                failed_count += 1
                errors.append({"order_id": order_id, "error": str(conflict)})
                _log_conflict("order", action, order_id, conflict)
            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"order_id": order_id, "error": str(e)})
                current_app.logger.exception("Bulk order action '%s' failed for order_id=%s", action, order_id)

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }

    @staticmethod
    def _bulk_action_products(action, product_ids, parameters, reason, admin_id):
        success_count = 0
        failed_count = 0
        errors = []

        if action == "update_stock":
            # An accessory's number is the ledger's: the whole batch is refused before any product is touched.
            for accessory in Product.query.filter(Product.id.in_(product_ids)):
                refuse_van_stock_write(accessory, "bulk_update_stock")

        for product_id in product_ids:
            try:
                product = Product.query.get(product_id)
                if not product:
                    failed_count += 1
                    errors.append({"product_id": product_id, "error": "Product not found"})
                    continue

                if action == "activate":
                    product.is_active = True
                elif action == "deactivate":
                    product.is_active = False
                elif action == "delete":
                    product.is_active = False
                    product.deleted_at = datetime.now(UTC)
                elif action == "update_stock":
                    if stock_owner(product) != "manual":
                        # The stock PUT's answer for a marking-code product, as one failed item of the batch.
                        raise ValidationError(ProductFiscalService.STOCK_DERIVED_MESSAGE)
                    stock_adjustment = parameters.get("stock_adjustment", 0)
                    new_stock = parameters.get("new_stock")

                    if new_stock is not None:
                        product.stock_quantity = new_stock
                    else:
                        product.stock_quantity = (product.stock_quantity or 0) + stock_adjustment

                db.session.commit()
                success_count += 1

            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"product_id": product_id, "error": str(e)})
                current_app.logger.exception("Bulk product action '%s' failed for product_id=%s", action, product_id)

        if success_count:
            clear_cached_product_lists()

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }

    @staticmethod
    def _bulk_action_reviews(action, review_ids, parameters, reason, admin_id):
        success_count = 0
        failed_count = 0
        errors = []

        for review_id in review_ids:
            try:
                review = Review.query.get(review_id)
                if not review:
                    failed_count += 1
                    errors.append({"review_id": review_id, "error": "Review not found"})
                    continue

                if action == "approve":
                    review.is_approved = True
                    review.moderator_notes = reason
                elif action == "reject":
                    review.is_approved = False
                    review.moderator_notes = reason
                elif action == "delete":
                    db.session.delete(review)
                elif action == "feature":
                    review.is_featured = True
                    review.is_approved = True

                db.session.commit()
                success_count += 1

            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"review_id": review_id, "error": str(e)})
                current_app.logger.exception("Bulk review action '%s' failed for review_id=%s", action, review_id)

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }

    @staticmethod
    def _bulk_action_subscriptions(action, subscription_ids, parameters, reason, admin_id):
        """Pause, resume and cancel by the admin's own single-subscription actions (spec 2026-10-26 §12):
        the same guard, the same order rule (an unpaid upcoming order is cancelled, a paid one stays) and the
        same audit log. A refusal is reported in the guard's own translated words."""
        from business_app.services.subscription_service import SubscriptionService
        from business_app.utils.translations import get_translation

        service = SubscriptionService()
        actor_user_id = int(admin_id) if admin_id is not None else None
        perform = {
            "pause": lambda sid: service.admin_pause_subscription(sid, actor_user_id, reason),
            "resume": lambda sid: service.admin_resume_subscription(sid, actor_user_id),
            "cancel": lambda sid: service.admin_cancel_subscription(sid, actor_user_id, reason),
        }[action]

        success_count = 0
        failed_count = 0
        errors = []

        for subscription_id in subscription_ids:
            try:
                perform(subscription_id)
                success_count += 1
            except (NotFoundError, ValidationError) as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"subscription_id": subscription_id, "error": get_translation(e.message)})
            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"subscription_id": subscription_id, "error": str(e)})
                current_app.logger.exception(
                    "Bulk subscription action '%s' failed for subscription_id=%s", action, subscription_id
                )

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }

    @staticmethod
    def _bulk_action_deliveries(action, delivery_ids, parameters, reason, admin_id):
        success_count = 0
        failed_count = 0
        errors = []
        gained = set()  # drivers handed a stop by an assign_driver action

        for delivery_id in delivery_ids:
            try:
                delivery = Delivery.query.get(delivery_id)
                if not delivery:
                    failed_count += 1
                    errors.append({"delivery_id": delivery_id, "error": "Delivery not found"})
                    continue

                if action == "assign_driver":
                    driver_user_id = parameters.get("driver_id")
                    if not driver_user_id:
                        failed_count += 1
                        errors.append({"delivery_id": delivery_id, "error": "driver_id required"})
                        continue

                    from business_app.services.delivery_assignment_service import DeliveryAssignmentService
                    from shared.enums import AssignmentSource

                    result = DeliveryAssignmentService.assign_driver(
                        delivery_id,
                        driver_user_id=driver_user_id,
                        actor_id=admin_id,
                        source=AssignmentSource.ADMIN_BULK,
                        note=reason or "Bulk-assigned by admin",
                    )
                    if result.changed:
                        gained.add(result.delivery.delivery_person_id)
                    success_count += 1
                    continue

                elif action == "mark_in_transit":
                    # A9: no free-full-bottle count for an admin, but the driver must be on a bottle trip.
                    DeliveryService().begin_delivery_in_transit(
                        delivery.id,
                        actor_user_id=admin_id,
                        notes=reason or "Updated via admin bulk action to in_transit",
                        enforce_bottle_capacity=False,
                    )
                    success_count += 1
                    continue

                elif action == "mark_delivered":
                    from business_app.services.order_service import OrderService

                    OrderService().update_order_status(
                        delivery.order_id, OrderStatus.DELIVERED, updated_by=admin_id, notes=reason
                    )
                    success_count += 1
                    continue

                db.session.commit()
                success_count += 1

            except ConflictError as conflict:
                # Listed like any failure; only the expected refusal is logged as one.
                db.session.rollback()
                failed_count += 1
                errors.append({"delivery_id": delivery_id, "error": str(conflict)})
                _log_conflict("delivery", action, delivery_id, conflict)
            except ValidationError as refusal:
                # An expected refusal (e.g. a start on a stop that is no longer assigned, or whose
                # order was cancelled): a failed item, not a crash.
                db.session.rollback()
                failed_count += 1
                errors.append({"delivery_id": delivery_id, "error": str(refusal)})
                current_app.logger.warning(
                    "Bulk delivery action '%s' refused for delivery_id=%s: %s", action, delivery_id, refusal
                )
            except Exception as e:
                db.session.rollback()
                failed_count += 1
                errors.append({"delivery_id": delivery_id, "error": str(e)})
                current_app.logger.exception("Bulk delivery action '%s' failed for delivery_id=%s", action, delivery_id)

        # Each driver who gained a stop gets his route card redrawn, silently and once, as an admin's
        # single assign does (`AdminDeliveryService.assign_delivery`): the re-plan `assign_driver` queued
        # pushes nothing for a driver who has never shared a location.
        if gained:
            from business_app.services.route_edit_service import RouteEditService

            for driver_user_id in sorted(gained):
                RouteEditService.refresh_route_card(driver_user_id)

        return {
            "success_count": success_count,
            "failed_count": failed_count,
            "errors": errors[:10],
            "total_errors": len(errors),
        }
