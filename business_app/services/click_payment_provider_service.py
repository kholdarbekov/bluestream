"""Click-specific payment provider integration."""

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import requests
from flask import current_app

from business_app import db, redis_client
from business_app.models.order import Order
from business_app.models.payment import Payment, PaymentTransaction
from business_app.services.basket_rules import cash_only_products, paid_products
from business_app.services.customer_links import pay_return_urls
from shared.enums import PaymentMethod, PaymentStatus
from shared.redis_keyspace import RedisKeyspace
from business_app.utils.exceptions import PaymentError, ProviderUnavailableError, ValidationError
from business_app.utils.http_client import RetryConfig, request_with_retry
from business_app.utils.payment_projection import (
    order_is_dead,
    order_is_live_and_unpaid,
    order_is_payable_online,
    order_is_resolved,
)
from business_app.utils.local_windows import local_date

# The daily "status_by_mti refused" marker outlives its Tashkent day (the key carries the date).
_MTI_FAILING_ALERT_TTL_SECONDS = 36 * 3600


class ClickPaymentProviderService:
    """Encapsulates Click checkout callbacks and Merchant API calls."""

    def __init__(self, payment_service=None):
        self.payment_service = payment_service
        self.merchant_id = current_app.config.get("CLICK_SHOP_MERCHANT_ID") or current_app.config.get(
            "CLICK_MERCHANT_ID"
        )
        self.service_id = current_app.config.get("CLICK_SHOP_SERVICE_ID") or current_app.config.get("CLICK_SERVICE_ID")
        self.secret_key = current_app.config.get("CLICK_SHOP_SECRET_KEY") or current_app.config.get("CLICK_SECRET_KEY")
        self.checkout_url = current_app.config.get("CLICK_CHECKOUT_URL") or "https://my.click.uz/services/pay"
        self.merchant_api_url = (
            current_app.config.get("CLICK_MERCHANT_API_URL")
            or current_app.config.get("CLICK_ENDPOINT_URL")
            or "https://api.click.uz/v2/merchant"
        ).rstrip("/")
        self.merchant_api_user_id = (
            current_app.config.get("CLICK_MERCHANT_API_USER_ID")
            or current_app.config.get("CLICK_MERCHANT_API_USERNAME")
            or current_app.config.get("CLICK_MERCHANT_API_USER")
            or current_app.config.get("CLICK_MERCHANT_ID")
        )
        self.merchant_api_secret_key = (
            current_app.config.get("CLICK_MERCHANT_API_SECRET_KEY")
            or current_app.config.get("CLICK_MERCHANT_API_SECRET")
            or current_app.config.get("CLICK_SECRET_KEY")
        )
        self.merchant_api_token = current_app.config.get("CLICK_MERCHANT_API_TOKEN")
        # PAY-003: tightened default 15s → 10s, plus retry policy. The previous
        # 15s/no-retry behaviour stranded payments in PENDING on a single
        # transient timeout. Now: 10s per attempt × up to 3 attempts (initial +
        # 2 retries) with jittered exponential backoff (0.5s, 1s, capped 8s).
        self.timeout_seconds = int(current_app.config.get("CLICK_MERCHANT_API_TIMEOUT_SECONDS", 10))
        self._retry_config = RetryConfig(
            max_retries=int(current_app.config.get("CLICK_MERCHANT_API_MAX_RETRIES", 2)),
            backoff_base_seconds=float(current_app.config.get("CLICK_MERCHANT_API_BACKOFF_BASE_SECONDS", 0.5)),
            backoff_max_seconds=float(current_app.config.get("CLICK_MERCHANT_API_BACKOFF_MAX_SECONDS", 8.0)),
        )
        self._circuit_failure_threshold = int(current_app.config.get("CLICK_MERCHANT_API_CIRCUIT_FAILURE_THRESHOLD", 5))
        self._circuit_recovery_seconds = float(
            current_app.config.get("CLICK_MERCHANT_API_CIRCUIT_RECOVERY_SECONDS", 30)
        )
        self.payment_timeout_minutes = int(current_app.config.get("PAYMENT_TIMEOUT_MINUTES", 60) or 60)
        self.test_mode = bool(current_app.config.get("CLICK_TEST_MODE", True))

    @staticmethod
    def _payment_log_context(payment: Optional[Payment]) -> Dict[str, Any]:
        if payment is None:
            return {}
        return {
            "payment_id": payment.id,
            "order_id": payment.order_id,
            "payment_ref": payment.payment_id,
            "payment_status": payment.status.value if hasattr(payment.status, "value") else str(payment.status),
        }

    def _log_flow_step(
        self,
        step: str,
        *,
        level: str = "info",
        payment: Optional[Payment] = None,
        **context: Any,
    ) -> None:
        payload: Dict[str, Any] = {
            "flow": "click_payment",
            "step": step,
            **self._payment_log_context(payment),
            **context,
        }
        log_fn = getattr(current_app.logger, level, current_app.logger.info)
        log_fn("Click payment flow step: %s", step, extra=payload)

    def create_payment_link(self, payment: Payment, *, channel: str) -> Dict[str, str]:
        """The Click checkout link for `payment`. Click sends the customer back to where Pay was tapped
        (`customer_links.pay_return_urls(order, channel)`), worked out again on every call: the URL an earlier link
        recorded in `callback_url` is never read back, so it cannot carry over to another channel."""
        self._log_flow_step(
            "create_payment_link_started",
            payment=payment,
            amount=str(payment.amount),
            service_id=self.service_id,
            merchant_id=self.merchant_id,
        )
        if not self.service_id or not self.merchant_id:
            self._log_flow_step(
                "create_payment_link_configuration_missing",
                level="error",
                payment=payment,
                service_id=self.service_id,
                merchant_id=self.merchant_id,
            )
            raise PaymentError("Click payment service is not configured")

        now = datetime.now(timezone.utc)
        success_url, cancel_url = pay_return_urls(payment.order, channel)
        amount = self._normalize_amount(payment.amount)

        query_params = {
            "service_id": self.service_id,
            "merchant_id": self.merchant_id,
            "amount": f"{amount}",
            "transaction_param": payment.order.order_number,
            "merchant_trans_id": payment.order.order_number,
            "return_url": success_url,
            "cancel_url": cancel_url,
        }
        payment_url = f"{self.checkout_url}?{urlencode(query_params)}"

        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        click_data.update(
            {
                "checkout_url": payment_url,
                "checkout_created_at": now.isoformat(),
                "checkout_return_url": success_url,
                "checkout_cancel_url": cancel_url,
            }
        )
        provider_data["click"] = click_data

        payment.provider_data = provider_data
        payment.payment_link = payment_url
        payment.payment_link_expires_at = now + timedelta(minutes=self.payment_timeout_minutes)
        payment.callback_url = success_url
        db.session.flush()

        self._log_flow_step(
            "create_payment_link_completed",
            payment=payment,
            expires_at=payment.payment_link_expires_at.isoformat() if payment.payment_link_expires_at else None,
        )

        return {
            "payment_url": payment_url,
            "reference": payment.payment_id,
            "expires_at": payment.payment_link_expires_at.isoformat() if payment.payment_link_expires_at else None,
        }

    def verify_signature(self, payload: Dict[str, Any]) -> bool:
        self._log_flow_step(
            "verify_signature_started",
            click_trans_id=str(payload.get("click_trans_id") or ""),
            merchant_trans_id=str(payload.get("merchant_trans_id") or payload.get("transaction_param") or ""),
            action=str(payload.get("action") or ""),
        )
        if not self.secret_key:
            current_app.logger.error("Click secret key not configured")
            self._log_flow_step("verify_signature_failed_secret_missing", level="error")
            return False

        click_trans_id = str(payload.get("click_trans_id") or "")
        service_id = str(payload.get("service_id") or "")
        merchant_trans_id = str(payload.get("merchant_trans_id") or payload.get("transaction_param") or "")
        merchant_prepare_id = str(payload.get("merchant_prepare_id") or "")
        amount = str(payload.get("amount") or "")
        action = str(payload.get("action") or "")
        sign_time = str(payload.get("sign_time") or "")
        sign_string = str(payload.get("sign_string") or "")

        try:
            normalized_action = self._normalize_action(action)
        except ValidationError:
            current_app.logger.warning("Unknown Click action during signature verification: %s", action)
            self._log_flow_step("verify_signature_failed_unknown_action", level="warning", action=action)
            return False

        sign_source = f"{click_trans_id}{service_id}{self.secret_key}{merchant_trans_id}"
        if normalized_action == "complete":
            sign_source += merchant_prepare_id
        sign_source += f"{amount}{action}{sign_time}"
        expected = hashlib.md5(sign_source.encode("utf-8")).hexdigest()
        if expected.lower() != sign_string.lower():
            current_app.logger.warning("Invalid Click signature for merchant_trans_id=%s", merchant_trans_id)
            self._log_flow_step(
                "verify_signature_failed_mismatch",
                level="warning",
                merchant_trans_id=merchant_trans_id,
                click_trans_id=click_trans_id,
                action=normalized_action,
            )
            return False
        self._log_flow_step(
            "verify_signature_succeeded",
            merchant_trans_id=merchant_trans_id,
            click_trans_id=click_trans_id,
            action=normalized_action,
        )
        return True

    @staticmethod
    def _normalize_action(action: Any) -> str:
        value = str(action or "").strip().lower()
        if value in {"0", "prepare"}:
            return "prepare"
        if value in {"1", "complete"}:
            return "complete"
        raise ValidationError("Unknown Click action")

    @staticmethod
    def _normalize_amount(value: Any) -> Decimal:
        try:
            return Decimal(str(value or 0)).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError("Invalid Click amount") from exc

    @staticmethod
    def _normalize_error_code(value: Any) -> int:
        # Click protocol marks `error` as required in both Prepare and Complete
        # callbacks. Treating None/"" as 0 would silently promote a malformed
        # callback to "success" and mark the payment paid.
        if value is None:
            raise ValidationError("Click error code missing")
        text = str(value).strip()
        if text == "":
            raise ValidationError("Click error code missing")
        try:
            return int(text)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid Click error code") from exc

    @staticmethod
    def _build_success_response(
        payment: Payment,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "click_trans_id": payload.get("click_trans_id"),
            "merchant_trans_id": payment.order.order_number,
            "merchant_confirm_id": payment.id,
            "error": 0,
            "error_note": "Success",
        }

    @staticmethod
    def _build_error_response(error_code: int, error_note: str) -> Dict[str, Any]:
        return {
            "error": error_code,
            "error_note": error_note,
        }

    def _record_transaction(
        self,
        payment: Payment,
        transaction_type: str,
        payload: Dict[str, Any],
        *,
        success: bool = True,
        status: str = "completed",
    ) -> PaymentTransaction:
        transaction = PaymentTransaction(
            payment_id=payment.id,
            transaction_type=transaction_type,
            amount=payment.amount,
            status=status,
            provider_transaction_id=payload.get("click_trans_id") or payload.get("receipt_id"),
            provider_reference=payload.get("merchant_trans_id") or payment.payment_id,
            provider_response=payload,
            success=success,
            processed_at=datetime.now(timezone.utc),
            failure_reason=None if success else payload.get("error_note"),
        )
        db.session.add(transaction)
        self._log_flow_step(
            "payment_transaction_recorded",
            payment=payment,
            transaction_type=transaction_type,
            transaction_status=status,
            success=success,
            provider_transaction_id=transaction.provider_transaction_id,
        )
        return transaction

    def _append_callback_audit(
        self,
        payment: Payment,
        *,
        stage: str,
        request_payload: Dict[str, Any],
        response_payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        callbacks = list(click_data.get("callbacks") or [])
        callbacks.append(
            {
                "stage": stage,
                "received_at": datetime.now(timezone.utc).isoformat(),
                "request": request_payload,
                "response": response_payload,
            }
        )
        click_data["callbacks"] = callbacks[-20:]
        provider_data["click"] = click_data
        payment.provider_data = provider_data

    def _get_payment_fiscalization_service(self):
        if self.payment_service is not None:
            return self.payment_service._get_payment_fiscalization_service()

        from business_app.services.payment_fiscalization_service import PaymentFiscalizationService

        return PaymentFiscalizationService(click_provider_service=self)

    def handle_callback(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self._log_flow_step(
            "handle_callback_started",
            click_trans_id=str(payload.get("click_trans_id") or ""),
            merchant_trans_id=str(payload.get("merchant_trans_id") or payload.get("transaction_param") or ""),
            action=str(payload.get("action") or ""),
            payload=payload,
        )
        if not self.verify_signature(payload):
            self._log_flow_step("handle_callback_signature_invalid", level="warning")
            raise PaymentError("Invalid Click signature")

        action = self._normalize_action(payload.get("action"))
        self._log_flow_step("handle_callback_action_resolved", action=action)
        if action == "prepare":
            return self.handle_prepare(payload)
        return self.handle_complete(payload)

    def handle_prepare(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        merchant_trans_id = str(payload.get("merchant_trans_id") or payload.get("transaction_param") or "")
        self._log_flow_step(
            "prepare_started",
            merchant_trans_id=merchant_trans_id,
            click_trans_id=str(payload.get("click_trans_id") or ""),
        )
        order = Order.query.filter_by(order_number=merchant_trans_id).first()
        if order:
            # THE lock order: the Order PREPARE writes, then its Payment (`CashCollectionService.lock_gateway_orders`).
            self._cash_service().lock_gateway_orders(order.id)
            # Read again under the lock: the payability guard below judges the order as the lock left it, not as it
            # was read before the wait (a cancel may have committed meanwhile).
            order = db.session.get(Order, order.id, populate_existing=True)
        payment = Payment.query.filter_by(order_id=order.id).with_for_update().first() if order else None
        if not payment:
            self._log_flow_step(
                "prepare_payment_not_found",
                level="warning",
                merchant_trans_id=merchant_trans_id,
            )
            return {"error": -5, "error_note": "Transaction not found"}

        # PAYABILITY GUARD — PREPARE is the sole authority on whether this order
        # may still be charged, and it must fail CLOSED.
        #
        # Answering `error: 0` here IS the authorisation for Click to debit the
        # card; there is no later point at which we can withhold consent. Prod
        # incident TG_000413_26: this method had no status, method or order-state
        # check at all, so a PREPARE arriving 28 hours after we auto-cancelled the
        # payment was answered "Success, proceed" and 54 000 was taken for an order
        # that could not absorb it.
        #
        # Placed BEFORE the amount check on purpose: replying "-2 Incorrect amount"
        # for a cancelled order is a lie that invites the customer to retry.
        if not order_is_payable_online(order, payment):
            order_status_value = (
                order.status.value if order is not None and hasattr(order.status, "value") else str(order.status)
            )
            already_paid = bool(getattr(order, "is_paid", False)) or payment.status == PaymentStatus.COMPLETED
            self._log_flow_step(
                "prepare_refused_not_payable",
                level="warning",
                payment=payment,
                order_status=order_status_value,
                already_paid=already_paid,
            )
            response = (
                self._build_error_response(-4, "Already paid")
                if already_paid
                else self._build_error_response(-9, "Transaction cancelled")
            )
            self._append_callback_audit(payment, stage="prepare", request_payload=payload, response_payload=response)
            db.session.flush()
            return response

        requested_amount = self._normalize_amount(payload.get("amount"))
        expected_amount = self._normalize_amount(payment.amount)
        if expected_amount != requested_amount:
            self._log_flow_step(
                "prepare_amount_mismatch",
                level="warning",
                payment=payment,
                requested_amount=str(requested_amount),
                expected_amount=str(expected_amount),
            )
            response = {"error": -2, "error_note": "Incorrect amount"}
            self._append_callback_audit(payment, stage="prepare", request_payload=payload, response_payload=response)
            return response

        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        click_data["click_trans_id"] = str(payload.get("click_trans_id") or click_data.get("click_trans_id") or "")
        click_paydoc_id = payload.get("click_paydoc_id")
        if click_paydoc_id not in (None, ""):
            click_data["click_paydoc_id"] = str(click_paydoc_id)
        click_data["merchant_prepare_id"] = payment.id
        click_data["last_prepare_at"] = datetime.now(timezone.utc).isoformat()
        click_data["prepare_payload"] = payload
        provider_data["click"] = click_data
        payment.provider_data = provider_data
        payment.webhook_attempts = int(payment.webhook_attempts or 0) + 1

        # Fail CLOSED on fiscal inventory. reserve_required_marking_codes RAISES
        # ValidationError when the pool is short; handle_prepare used not to catch
        # it, so api/payments.py turned it into a 5xx and Click retried the
        # callback indefinitely. Never authorise a debit we cannot fiscalize.
        try:
            self._get_payment_fiscalization_service().reserve_required_marking_codes(payment)
        except ValidationError as exc:
            self._log_flow_step(
                "prepare_refused_marking_codes_unavailable",
                level="error",
                payment=payment,
                reason=str(exc),
            )
            response = self._build_error_response(-9, "Transaction cancelled")
            self._append_callback_audit(payment, stage="prepare", request_payload=payload, response_payload=response)
            db.session.flush()
            return response
        self._record_transaction(payment, "click_prepare", payload)
        self._log_flow_step(
            "prepare_processing_completed",
            payment=payment,
            webhook_attempts=payment.webhook_attempts,
            click_paydoc_id=click_data.get("click_paydoc_id"),
        )

        response = {
            "click_trans_id": payload.get("click_trans_id"),
            "merchant_trans_id": payment.order.order_number,
            "merchant_prepare_id": payment.id,
            "error": 0,
            "error_note": "Success",
        }
        self._append_callback_audit(payment, stage="prepare", request_payload=payload, response_payload=response)
        db.session.flush()
        self._log_flow_step("prepare_response_sent", payment=payment, response_error=response.get("error"))
        return response

    def _may_end_payment(self, payment: Payment, *, reason: str) -> bool:
        """May this callback write a terminal status and free the reserved codes?

        THE B1 rule, on the callback path. Only once the ORDER has resolved —
        paid on any rail, or CANCELLED/RETURNED. Shares
        :func:`order_is_resolved` with ``PaymentService.update_payment_status``
        so the two CARRIERS of the same gateway fact cannot disagree: a declined
        Click transaction reaching us by callback and by the reconcile poll must
        produce the same outcome, and before this guard which one won was a race.

        Why the two malformed-payload sites use it too, not just the affirmative
        cancel: a payload we could not parse (missing ``error``) or one claiming
        success without its identifiers is LESS evidence than an affirmative
        cancel, not more. If a gateway that positively says "cancelled" may not
        end a live order's payment, a gateway that says nothing intelligible
        certainly may not — ending it there acts on the ABSENCE of evidence, and
        on the malformed-success path the money may genuinely have moved.

        This governs only the PAYMENT LIFECYCLE. The protocol response (-8 / -9)
        and the audit/transaction records are unaffected and still describe the
        request exactly as before — every ``_record_transaction`` call in
        ``handle_complete`` sits OUTSIDE its ``if may_end``, deliberately, so a
        suppressed cancel still leaves a trace. Do not tidy one inside the gate;
        ``test_the_audit_row_is_written_even_when_the_gate_SUPPRESSES_the_cancel``
        exists to stop exactly that.
        """
        if order_is_resolved(payment.order):
            return True
        self._log_flow_step(
            "complete_terminal_write_suppressed_order_unresolved",
            level="warning",
            payment=payment,
            suppressed_reason=reason,
            order_id=payment.order_id,
        )
        return False

    def handle_complete(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        merchant_prepare_id = payload.get("merchant_prepare_id")
        merchant_trans_id = str(payload.get("merchant_trans_id") or payload.get("transaction_param") or "")
        self._log_flow_step(
            "complete_started",
            merchant_prepare_id=merchant_prepare_id,
            merchant_trans_id=merchant_trans_id,
            click_trans_id=str(payload.get("click_trans_id") or ""),
        )
        payment = None
        payment_row = None  # (id, user_id, order_id), read unlocked

        identity = db.session.query(Payment.id, Payment.user_id, Payment.order_id)
        if merchant_prepare_id:
            payment_row = identity.filter_by(id=merchant_prepare_id).first()
        if not payment_row and merchant_trans_id:
            order = Order.query.filter_by(order_number=merchant_trans_id).first()
            payment_row = identity.filter_by(order_id=order.id).first() if order else None
        if payment_row:
            # THE lock order: the Orders this COMPLETE may write (its own, and the customer's debts a late debit is
            # credited onto, `CashCollectionService.lock_gateway_orders`) in one ascending statement, then its Payment.
            self._cash_service().lock_gateway_orders(payment_row.order_id, debts_of_customer_id=payment_row.user_id)
            payment = Payment.query.filter_by(id=payment_row.id).with_for_update().first()
            if payment_row.order_id is not None:
                # Read again under the lock (an order loaded before the wait is stale): the payability guards below
                # judge the order as the lock left it.
                db.session.get(Order, payment_row.order_id, populate_existing=True)
        if not payment:
            self._log_flow_step(
                "complete_payment_not_found",
                level="warning",
                merchant_prepare_id=merchant_prepare_id,
                merchant_trans_id=merchant_trans_id,
            )
            return {"error": -6, "error_note": "Transaction not found"}

        # Capture the winning transaction's identity BEFORE any mutation, so a
        # late or duplicate non-live callback can never clobber the ids recorded
        # when the payment first completed.
        original_provider_data = dict(payment.provider_data or {})
        original_click_data = dict(original_provider_data.get("click") or {})
        original_winner_trans_id = str(
            original_click_data.get("click_trans_id") or payment.provider_transaction_id or ""
        ).strip()

        requested_amount = self._normalize_amount(payload.get("amount"))
        # Evaluated ONCE: the amount this COMPLETE must carry and where it is routed read the same answer.
        converted_to_cash = self._was_converted_to_cash_after_click(payment)
        expected_amount = self._expected_complete_amount(payment, converted_to_cash=converted_to_cash)
        if expected_amount != requested_amount:
            self._log_flow_step(
                (
                    "complete_amount_mismatch_after_offline_settlement"
                    if converted_to_cash
                    else "complete_amount_mismatch"
                ),
                level="warning",
                payment=payment,
                requested_amount=str(requested_amount),
                expected_amount=str(expected_amount),
            )
            response = {"error": -2, "error_note": "Incorrect amount"}
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            return response

        # A FINISHED payment is never rewritten by a callback. Computed once, before the error-code parse, so the
        # missing-error branch and the terminal branch below read the same answer.
        terminal = payment.status in {PaymentStatus.COMPLETED, PaymentStatus.CANCELLED, PaymentStatus.FAILED}

        try:
            click_error = self._normalize_error_code(payload.get("error"))
        except ValidationError as exc:
            self._log_flow_step(
                "complete_missing_error_code",
                level="error",
                payment=payment,
                raw_error_field=payload.get("error"),
                reason=str(exc),
            )
            # An unparseable callback carries no evidence about the transaction, so it never ends a payment that
            # is already finished (a paid order's COMPLETED payment would pass `_may_end_payment`, because the order
            # has resolved) or one converted to cash, which is the cash rail's now.
            may_end = (
                not terminal
                and not converted_to_cash
                and self._may_end_payment(payment, reason="click_complete_invalid_payload")
            )
            if may_end:
                payment.status = PaymentStatus.CANCELLED
                payment.failure_reason = "Click callback missing error code"
            payment.webhook_processed = True
            payment.webhook_attempts = int(payment.webhook_attempts or 0) + 1
            self._record_transaction(
                payment,
                "click_complete_invalid_payload",
                payload,
                success=False,
                status="cancelled",
            )
            if may_end:
                self._get_payment_fiscalization_service().release_reserved_marking_codes(
                    payment,
                    reason="click_complete_invalid_payload",
                )
            response = self._build_error_response(-8, "Error in request")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            return response

        click_error_note = str(payload.get("error_note") or "").strip() or "Transaction cancelled"

        # Pre-guard only: attempt bookkeeping. The identifier writes moved into
        # ``_apply_click_callback_identifiers``, called once the payment is
        # confirmed live (below) so a non-live/terminal callback never clobbers
        # the winner's ids.
        payment.webhook_processed = True
        payment.webhook_attempts = int(payment.webhook_attempts or 0) + 1

        incoming_trans_id = str(payload.get("click_trans_id") or "").strip()
        incoming_paydoc_id = str(payload.get("click_paydoc_id") or "").strip()
        genuine_debit = click_error == 0 and bool(incoming_trans_id) and bool(incoming_paydoc_id)

        # A converted payment takes a genuine debit whatever its cash status: nothing collected yet,
        # partly paid or paid (owner ruling 2026-10-15). It never reaches the live path below.
        if genuine_debit and (terminal or converted_to_cash):
            return self._reconcile_late_complete(
                payment,
                payload,
                original_winner_trans_id=original_winner_trans_id,
                merchant_prepare_id=merchant_prepare_id,
                converted_to_cash=converted_to_cash,
            )
        if terminal:
            if payment.status == PaymentStatus.COMPLETED:
                self._log_flow_step("complete_already_paid", payment=payment, level="info")
                response = self._build_error_response(-4, "Already paid")
            else:
                self._log_flow_step("complete_already_cancelled_or_failed", payment=payment, level="info")
                response = self._build_error_response(-9, "Transaction cancelled")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            return response
        if converted_to_cash:
            return self._refuse_non_debit_on_converted_payment(payment, payload, click_error=click_error)

        # Live payment: this callback is the payment's own transaction — record
        # its identifiers for all live-flow outcomes (success, cancel, invalid).
        # Terminal-status and converted payments are handled above and must NOT be stamped.
        self._apply_click_callback_identifiers(payment, payload, merchant_prepare_id)

        if click_error != 0:
            self._log_flow_step(
                "complete_cancelled_by_click",
                payment=payment,
                level="warning",
                click_error=click_error,
                click_error_note=click_error_note,
            )
            may_end = self._may_end_payment(payment, reason="click_complete_cancelled")
            if may_end:
                payment.status = PaymentStatus.CANCELLED
                payment.failure_reason = click_error_note
            self._record_transaction(
                payment,
                "click_complete_cancelled",
                payload,
                success=False,
                status="cancelled",
            )
            if may_end:
                self._get_payment_fiscalization_service().release_reserved_marking_codes(
                    payment,
                    reason="click_complete_cancelled",
                )
            response = self._build_error_response(-9, "Transaction cancelled")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            self._log_flow_step(
                "complete_response_sent_cancelled", payment=payment, response_error=response.get("error")
            )
            return response

        # Positive-success gate: per Click protocol both fields are required in
        # a Complete callback. Reject the success branch if either is missing
        # so a malformed "error=0" payload cannot promote the payment.
        click_trans_id_raw = str(payload.get("click_trans_id") or "").strip()
        click_paydoc_id_raw = str(payload.get("click_paydoc_id") or "").strip()
        if not click_trans_id_raw or not click_paydoc_id_raw:
            self._log_flow_step(
                "complete_success_missing_identifiers",
                level="error",
                payment=payment,
                click_trans_id_present=bool(click_trans_id_raw),
                click_paydoc_id_present=bool(click_paydoc_id_raw),
            )
            may_end = self._may_end_payment(payment, reason="click_complete_invalid_success")
            if may_end:
                payment.status = PaymentStatus.CANCELLED
                payment.failure_reason = "Click callback claimed success without trans_id/paydoc_id"
            self._record_transaction(
                payment,
                "click_complete_invalid_success",
                payload,
                success=False,
                status="cancelled",
            )
            if may_end:
                self._get_payment_fiscalization_service().release_reserved_marking_codes(
                    payment,
                    reason="click_complete_invalid_success",
                )
            response = self._build_error_response(-8, "Error in request")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            return response

        payment.status = PaymentStatus.COMPLETED
        payment.failure_reason = None
        payment.paid_at = payment.paid_at or datetime.now(timezone.utc)
        self._record_transaction(payment, "click_complete", payload)
        self._log_flow_step(
            "complete_payment_marked_completed",
            payment=payment,
            paid_at=payment.paid_at.isoformat() if payment.paid_at else None,
            click_paydoc_id=(payment.provider_data or {}).get("click", {}).get("click_paydoc_id"),
        )

        if self.payment_service:
            self._log_flow_step("complete_triggering_post_payment_actions", payment=payment)
            self.payment_service._handle_successful_payment(payment)
            self.payment_service.queue_click_fiscalization(payment.id)
            self._log_flow_step("complete_post_payment_actions_done", payment=payment)

        response = self._build_success_response(payment, payload)
        self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
        db.session.flush()
        self._log_flow_step("complete_response_sent_success", payment=payment, response_error=response.get("error"))
        return response

    def _refuse_non_debit_on_converted_payment(
        self, payment: Payment, payload: Dict[str, Any], *, click_error: int
    ) -> Dict[str, Any]:
        """A Click cancel, or a success without both ids, on a payment converted to cash.

        The cash rail owns the payment now, so this callback changes nothing on it: no CANCELLED
        status, no identifier stamping. Answered as the terminal branch answers a non-debit.
        """
        if click_error != 0:
            self._log_flow_step("complete_cancelled_after_cash_conversion", payment=payment, level="warning")
            response = self._build_error_response(-9, "Transaction cancelled")
        else:
            self._log_flow_step(
                "complete_success_missing_identifiers_after_cash_conversion", payment=payment, level="error"
            )
            response = self._build_error_response(-8, "Error in request")
        self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
        db.session.flush()
        return response

    def _apply_click_callback_identifiers(self, payment: Payment, payload: Dict[str, Any], merchant_prepare_id) -> None:
        """Record this callback's identifiers on the payment. Called for the payment's
        own live-flow outcomes (success, cancel, invalid) and for accepted late-completes —
        never for a non-live callback on a payment already resolved by a different
        transaction, which must not clobber the winner's ids."""
        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        click_data["click_trans_id"] = str(payload.get("click_trans_id") or click_data.get("click_trans_id") or "")
        click_paydoc_id = payload.get("click_paydoc_id")
        if click_paydoc_id not in (None, ""):
            click_data["click_paydoc_id"] = str(click_paydoc_id)
        click_data["merchant_prepare_id"] = merchant_prepare_id or click_data.get("merchant_prepare_id") or payment.id
        click_data["last_complete_at"] = datetime.now(timezone.utc).isoformat()
        click_data["complete_payload"] = payload
        provider_data["click"] = click_data
        payment.provider_data = provider_data
        payment.provider_transaction_id = str(payload.get("click_trans_id") or payment.provider_transaction_id or "")

    def _reconcile_late_complete(
        self,
        payment: Payment,
        payload: Dict[str, Any],
        *,
        original_winner_trans_id: str,
        merchant_prepare_id,
        converted_to_cash: bool,
    ) -> Dict[str, Any]:
        """A GENUINE debit (error=0, both Click ids present) landed on a non-live
        payment, or on a payment converted to cash. Owner policy (spec 2026-07-08):
        accept & fulfill when the order is still unsettled; auto-reverse a duplicate
        electronic charge; restore the Click rail after a cash conversion (rulings
        2026-08-24, 2026-10-15); credit the customer's prepaid balance when the order
        is dead or was settled by other means."""
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

        method_value = (
            payment.payment_method.value if hasattr(payment.payment_method, "value") else str(payment.payment_method)
        )
        electronic = method_value in {PaymentMethod.CLICK.value, PaymentMethod.CARD.value}
        incoming_trans_id = str(payload.get("click_trans_id") or "").strip()
        order = payment.order

        # CASE C — the order was converted to cash (cash at the door, a personal card
        # transfer) and the customer's Click payment has now landed anyway. Never refused,
        # whatever the cash payment's status: the order goes back to Click and the cash is
        # freed (owner ruling 2026-10-15). Routed FIRST: `electronic` is False here and the
        # incoming trans id matches the one handle_prepare stamped, so falling through would
        # answer "-4 Already paid" (Case D) while writing nothing: no receipt, money gone.
        # A dead order is not restored; its Click money becomes prepaid balance, as before.
        if converted_to_cash:
            if order_is_dead(order):
                return self._credit_late_debit(payment, payload)
            return self._restore_click_rail_after_offline_settlement(payment, payload, merchant_prepare_id)

        if payment.status in {PaymentStatus.CANCELLED, PaymentStatus.FAILED}:
            # Re-fulfil whenever the order is still LIVE and unpaid — not merely
            # PENDING. TG_000413_26 (2026-08-21): the order was CONFIRMED and out
            # for delivery when its genuine debit landed, so the old
            # `order.status == PENDING` gate sent 54 000 of real money to floating
            # customer credit and the order was delivered unpaid and un-fiscalized.
            # `order_is_live_and_unpaid` is the SSOT this shares with reconcile's
            # PAY-007 guard, which reads the very same fact to the opposite end.
            if electronic and order_is_live_and_unpaid(order):
                return self._accept_late_complete(payment, payload, merchant_prepare_id)
            # Order settled by other means, or dead/cancelled — keep the debit as
            # unapplied customer prepaid credit rather than re-fulfilling.
            return self._credit_late_debit(payment, payload)

        # payment.status == COMPLETED
        if incoming_trans_id == original_winner_trans_id or (electronic and not original_winner_trans_id):
            # Case D: true protocol retry of the winning transaction (or winner
            # unknown — be conservative). Protocol-correct idempotent ack.
            self._log_flow_step("complete_already_paid", payment=payment, level="info")
            response = self._build_error_response(-4, "Already paid")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            return response

        if electronic:
            # Case B: a second REAL charge for an order already paid via Click
            # (two checkout tabs). Reply -4 per protocol (Click keeps the debit,
            # it does NOT auto-reverse) and reverse the surplus charge ourselves.
            incoming_paydoc_id = str(payload.get("click_paydoc_id") or "").strip()
            self._log_flow_step(
                "complete_duplicate_charge_detected",
                payment=payment,
                level="warning",
                incoming_click_trans_id=incoming_trans_id,
                winner_click_trans_id=original_winner_trans_id,
            )
            self._record_transaction(
                payment, "click_duplicate_charge", payload, success=False, status="pending_reversal"
            )
            audit_logger.log_event(
                event_type=AuditEventType.PAYMENT_FAILED,
                action="click_duplicate_charge_detected",
                severity=AuditSeverity.HIGH,
                resource_type="payment",
                resource_id=str(payment.id),
                description=(
                    f"Duplicate Click charge on paid order {payment.order_id}: "
                    f"incoming {incoming_trans_id} vs winner {original_winner_trans_id}"
                ),
                additional_data={
                    "incoming_click_trans_id": incoming_trans_id,
                    "incoming_click_paydoc_id": incoming_paydoc_id,
                    "winner_click_trans_id": original_winner_trans_id,
                    "auto_reversal_enabled": bool(
                        current_app.config.get("CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED", True)
                    ),
                },
            )
            if current_app.config.get("CLICK_DUPLICATE_AUTO_REVERSAL_ENABLED", True):
                try:
                    from business_app.tasks.payment_tasks import reverse_click_payment_task

                    reverse_click_payment_task.delay(payment.id, incoming_paydoc_id, incoming_trans_id)
                except Exception:  # noqa: BLE001
                    current_app.logger.exception(
                        "Failed to enqueue duplicate-charge reversal for payment %s (audit alert stands)",
                        payment.id,
                    )
            response = self._build_error_response(-4, "Already paid")
            self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
            db.session.flush()
            return response

        # A paid non-electronic payment Click never prepared (no Click ids, so not
        # a cash conversion, which is routed above) — keep the debit as prepaid credit.
        return self._credit_late_debit(payment, payload)

    def _expected_complete_amount(self, payment: Payment, *, converted_to_cash: bool) -> Decimal:
        """What a Click COMPLETE must carry for this payment (spec 2026-10-09 §5.4, owner ruling D7).

        `payment.amount`, except after a Click -> cash conversion (Case C). Converting re-priced the
        order onto the cash rail, so `payment.amount` no longer states what the Click link asked for;
        the order quoted back on Click does. It is recalculated, not stored: if the catalogue, the
        lines, the delivery fee or a discount changed in between, the amounts differ and Click is
        answered -2, logged as `complete_amount_mismatch_after_offline_settlement`.
        """
        if converted_to_cash and payment.order is not None:
            from business_app.services.rail_pricing import quote_order_for_rail

            return self._normalize_amount(quote_order_for_rail(payment.order, PaymentMethod.CLICK).total)
        return self._normalize_amount(payment.amount)

    @staticmethod
    def _was_converted_to_cash_after_click(payment: Payment) -> bool:
        """Was this payment converted to CASH after Click had prepared a transaction on it?

        Keyed on the Click identifiers surviving in ``provider_data`` — the rail flip
        clears neither — plus the row now reading CASH, WHATEVER its status: nothing
        collected yet, partly paid, paid or cancelled (owner ruling 2026-10-15). THE one
        predicate behind both the amount a COMPLETE must carry and where it is routed,
        so the two can never disagree. Once the rail has been restored this is False
        again, so a Click re-send falls through to the Case D idempotent ack instead of
        settling twice.
        """
        method_value = (
            payment.payment_method.value if hasattr(payment.payment_method, "value") else str(payment.payment_method)
        )
        if method_value != PaymentMethod.CASH.value:
            return False
        click_data = (payment.provider_data or {}).get("click") or {}
        return bool(click_data.get("click_trans_id") or click_data.get("click_paydoc_id"))

    def _restore_click_rail_after_offline_settlement(
        self, payment: Payment, payload: Dict[str, Any], merchant_prepare_id
    ) -> Dict[str, Any]:
        """Case C: settle the order on the rail that actually took the money.

        Owner rulings 2026-08-24 and 2026-10-15. Click processed a real debit, so Click
        is owed a fiscal receipt and the order books against the Click rail, whatever the
        cash payment's status (nothing collected yet, partly paid, paid). The cash the
        conversion had taken is freed: it pays the customer's outstanding debts first, on
        their own and their linked accounts, oldest first, and what is left is the
        customer's prepaid balance.

        🔴 ORDER OF OPERATIONS IS LOAD-BEARING.
        1. Prepaid credit reserved for, or settled against, this order is released while
           the payment still reads CASH: both release paths are CASH-gated (the same two
           calls the admin payment-method edit makes before it flips a cash rail).
        2. Every remaining allocation is reversed BEFORE the payment completes.
           ``_sync_completed_prepayment_projection`` forces ``amount_collected = amount``
           on a completed prepaid payment, which would silently swallow the driver's
           allocation and lose banknotes the business has already taken in — the money
           bug ``open_receivable_clause``'s docstring exists to describe.
        3. The freed cash is re-applied only AFTER the payment is on Click and COMPLETED,
           when it is no longer a cash debt the allocator could hand the money back to.

        ``reverse_allocation_to_payment`` is used rather than
        ``reverse_collection_event`` precisely because it touches neither
        ``event.amount`` nor ``driver_cash_session_id``: the driver really did
        hand over those notes and still owes the office exactly the same total.
        """
        from business_app.models.payment import CashCollectionAllocation
        from business_app.services.cash_collection_service import (
            CLICK_RAIL_RESTORE_REASON_PREFIX,
            CashCollectionService,
        )
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

        order = payment.order
        incoming_trans_id = str(payload.get("click_trans_id") or "").strip()
        self._log_flow_step(
            "complete_restoring_click_rail_after_offline_settlement",
            payment=payment,
            level="warning",
            incoming_click_trans_id=incoming_trans_id,
        )

        cash_service = CashCollectionService()
        # The prefix marks what this restore reverses: `card_click_origin_event_clause` reads it to tell
        # the freed Click residual from released prior credit (spec 2026-11-10 P7).
        reason = (
            f"{CLICK_RAIL_RESTORE_REASON_PREFIX}{incoming_trans_id} settled order {payment.order_id}; "
            "its cash freed for the customer's debts, the rest prepaid balance"
        )

        def live_allocations():
            return CashCollectionAllocation.query.filter(
                CashCollectionAllocation.payment_id == payment.id,
                CashCollectionAllocation.reversed_at.is_(None),
            ).all()

        # 1-2. Undo the cash side. Everything live now is freed by the end of this block.
        freed = live_allocations()
        freed_total = sum((Decimal(str(allocation.allocated_amount or 0)) for allocation in freed), Decimal("0.00"))
        freed_event_ids = {allocation.cash_collection_event_id for allocation in freed}
        if payment.order_id is not None:
            cash_service.release_pre_delivery_prepaid_settlement_for_order(payment.order_id, reason=reason)
            cash_service.release_reserved_prepayment_for_order(payment.order_id, reason=reason)
        for allocation in live_allocations():  # what the releases left: door cash, card transfers
            cash_service.reverse_allocation_to_payment(
                allocation.id,
                reversed_by_user_id=None,
                reason=reason,
                commit=False,
            )

        # Restore BOTH rails. Leaving orders.payment_method on cash recreates the
        # desync class pinned by tests/integration/test_cod_rail_desync_settlement.py.
        payment.payment_method = PaymentMethod.CLICK
        if order is not None:
            order.payment_method = PaymentMethod.CLICK

            # THE PRICE FOLLOWS THE RAIL (spec 2026-10-09 §5.2 #6): the catalogue price for a contract line, and
            # THE TIER DISCOUNT FOLLOWS THE RAIL — including back onto Click.
            # A tier discount needs a COD rail (plus a customer-placed bot/web
            # order, see `LoyaltyService.quote_tier_discount`), so it must never reach a
            # Click fiscal receipt: build_click_fiscalization_payload prices
            # received_card off order.total_amount while filling per-item
            # Discount from loyalty_discount ALONE, so a tier-discounted total
            # here would make Sum(Price - Discount) != received_card — the
            # tax-committee reconciliation failure this feature exists to
            # prevent. Revoking is also arithmetically correct, not merely
            # safe: Click debited the ORIGINAL, undiscounted amount, so that
            # is what the receipt must state.
            from business_app.services.rail_pricing import reprice_order_for_rail

            reprice_order_for_rail(
                order, PaymentMethod.CLICK, reason=f"late Click debit {incoming_trans_id} restored the Click rail"
            )
            # Click debited the Click figure (handle_complete checked it against this same quote);
            # re-price the payment to match the restored order total.
            payment.amount = order.total_amount
            self._log_cash_only_lines_settled_on_click(order, incoming_trans_id)

        self._apply_click_callback_identifiers(payment, payload, merchant_prepare_id)
        payment.status = PaymentStatus.COMPLETED
        payment.failure_reason = None
        payment.paid_at = payment.paid_at or datetime.now(timezone.utc)
        payment.amount_collected = Decimal("0.00")
        payment.outstanding_amount = Decimal("0.00")
        self._record_transaction(payment, "click_late_complete_after_cash_settlement", payload)

        try:
            # Conversion released these; re-reserving is idempotent.
            self._get_payment_fiscalization_service().reserve_required_marking_codes(payment)
        except Exception:  # noqa: BLE001
            current_app.logger.exception(
                "Case C: marking-code re-reserve failed for payment %s (fiscalization sweep will retry)",
                payment.id,
            )

        # 3. The freed cash pays the customer's (and linked accounts') delivered debts, oldest first;
        #    the rest is prepaid balance.
        debts_paid, left_as_prepaid_balance = cash_service.reapply_unapplied_to_delivered_debts(freed_event_ids)

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="click_late_complete_rail_restored",
            severity=AuditSeverity.HIGH,
            resource_type="payment",
            resource_id=str(payment.id),
            description=(
                f"Late Click debit on cash-converted order {payment.order_id}: Click rail restored; "
                f"{freed_total} of cash freed, {len(debts_paid)} debt(s) paid, "
                f"{left_as_prepaid_balance} left as customer {payment.user_id} prepaid balance"
            ),
            additional_data={
                "click_trans_id": incoming_trans_id,
                "click_paydoc_id": str(payload.get("click_paydoc_id") or ""),
                "reversed_cash_amount": str(freed_total),
                "allocations_reversed": len(freed),
                "debts_paid": [
                    {"order_number": row["order_number"], "amount": str(row["amount"])} for row in debts_paid
                ],
                "left_as_prepaid_balance": str(left_as_prepaid_balance),
            },
        )

        # LAST, after the whole restore: both COMMIT (queue_click_fiscalization always, and
        # _handle_successful_payment through update_order_status for a PENDING order). The payment's
        # confirmation is parked and published only after that commit, so its worker reads the cash
        # already freed. Anything after them would run in a second transaction, without the locks
        # this one holds, and would be lost to a Click retry answered -4 (Case D).
        if self.payment_service:
            self.payment_service._handle_successful_payment(payment)
            self.payment_service.queue_click_fiscalization(payment.id)

        response = self._build_success_response(payment, payload)
        self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
        db.session.flush()
        return response

    @staticmethod
    def _cash_service():
        """The cash collection service (imported here: it imports the payment modules)."""
        from business_app.services.cash_collection_service import CashCollectionService

        return CashCollectionService()

    @staticmethod
    def _log_cash_only_lines_settled_on_click(order: Order, click_trans_id: str) -> None:
        """A late Click debit is never refused [C9], even on an order whose paid lines hold a cash-only product (a pump
        added at the door after the order was converted to cash). The money is real, so the order settles on Click as
        always; the office is told by an error log (spec 2026-11-18 §6.5 W7)."""
        names = [product.name for product in cash_only_products(paid_products(order.order_items or []))]
        if names:
            current_app.logger.error(
                "Late Click debit %s settled order %s on Click, but it holds cash-only lines: %s",
                click_trans_id,
                order.order_number,
                ", ".join(names),
            )

    def _credit_late_debit(self, payment: Payment, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Case C: a genuine Click debit arrived after the order was settled by
        other means (cash at the door / personal card). Owner policy: keep the
        money as unapplied customer prepaid credit; -4 tells Click to keep the
        debit on its side too. The money pays the customer's open debts oldest
        first (cash debts and the cash extra of grown card orders, never a live
        gateway payment); what is left stays credit, and the customer is told
        what stayed credit."""
        from business_app.services.cash_collection_service import (
            CLICK_LATE_DEBIT_FLOW,
            CashCollectionService,
            event_debt_allocations,
        )
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity
        from shared.enums import CashCollectionSource

        incoming_trans_id = str(payload.get("click_trans_id") or "").strip()
        incoming_paydoc_id = str(payload.get("click_paydoc_id") or "").strip()
        amount = self._normalize_amount(payload.get("amount"))
        order_number = payment.order.order_number if payment.order else ""

        order = payment.order
        order_status_value = (
            order.status.value
            if order is not None and hasattr(order.status, "value")
            else (order.status if order else None)
        )
        order_settled = bool(order.is_paid) if order is not None else False
        fiscalization_owed = bool(payment.consume_marking_codes) and not order_settled
        context_phrase = "offline-settled order" if order_settled else "cancelled/unfulfillable order"

        self._log_flow_step(
            "complete_late_debit_credited",
            payment=payment,
            level="warning",
            incoming_click_trans_id=incoming_trans_id,
            amount=str(amount),
        )
        self._record_transaction(
            payment, "click_late_after_offline_settlement", payload, success=False, status="credited"
        )
        # NOTE: order_id is intentionally NOT passed. post_collection's
        # _validate_collection_context only lets a BACKFILL collection target a
        # DELIVERED COD order; this money is a customer-level prepaid credit that
        # applies to the NEXT order (owner policy), so it is not pinned to the
        # settled/dead order. The linkage is preserved in proof_data + notes.
        event = CashCollectionService().post_collection(
            customer_id=payment.user_id,
            amount=amount,
            source=CashCollectionSource.BACKFILL,
            notes=(
                f"Late Click debit received for {context_phrase} {order_number} "
                f"(click_trans_id={incoming_trans_id}); credited to customer prepaid balance."
            ),
            proof_data={
                "flow": CLICK_LATE_DEBIT_FLOW,
                "click_trans_id": incoming_trans_id,
                "click_paydoc_id": incoming_paydoc_id,
                "payment_id": payment.id,
                "order_id": payment.order_id,
            },
            idempotency_key=f"click-late-debit:{incoming_trans_id}",
            commit=False,
        )
        # What paid a debt is no longer credit; that debt's own payment confirmation tells the customer.
        debts_paid = event_debt_allocations(event)
        left_as_prepaid_balance = amount - sum(
            (Decimal(str(allocation.allocated_amount)) for allocation in debts_paid), Decimal("0.00")
        )
        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="click_late_debit_credited",
            severity=AuditSeverity.HIGH,
            resource_type="payment",
            resource_id=str(payment.id),
            description=(
                f"Late Click debit of {amount} on {context_phrase} {payment.order_id}: "
                f"{len(debts_paid)} debt(s) paid, {left_as_prepaid_balance} "
                f"credited to customer {payment.user_id} prepaid balance"
            ),
            additional_data={
                "click_trans_id": incoming_trans_id,
                "click_paydoc_id": incoming_paydoc_id,
                "amount": str(amount),
                "order_status": order_status_value,
                "order_settled": order_settled,
                "consume_marking_codes": bool(payment.consume_marking_codes),
                "fiscalization_owed": fiscalization_owed,
                "debts_paid": [allocation.payment_id for allocation in debts_paid],
                "left_as_prepaid_balance": str(left_as_prepaid_balance),
            },
        )
        if left_as_prepaid_balance > Decimal("0.00"):
            try:
                # Parked, never sent here: it is published after the commit that books the credit, so a rollback
                # tells nobody, and no Telegram/Brevo call runs under this transaction's row locks. Its task picks the
                # customer's one channel (NotificationService.send_payment_late_debit_credited).
                from business_app.utils.payment_confirmation_dispatch import queue_late_debit_credit_notice

                queue_late_debit_credit_notice(
                    db.session, payment.user_id, order_number=order_number, amount=str(left_as_prepaid_balance)
                )
            except Exception:  # noqa: BLE001
                current_app.logger.exception("Failed to notify customer of late-debit credit (payment %s)", payment.id)

        response = self._build_error_response(-4, "Already paid")
        self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
        db.session.flush()
        return response

    def _accept_late_complete(self, payment: Payment, payload: Dict[str, Any], merchant_prepare_id) -> Dict[str, Any]:
        """Case A: the customer paid for a still-unsettled order after our timeout
        cancel — accept the money and drive normal fulfillment."""
        from business_app.utils.audit_logger import audit_logger, AuditEventType, AuditSeverity

        # Capture the prior status string BEFORE the COMPLETED write so the audit
        # description reflects the state the debit actually landed on.
        prior_status_value = payment.status.value if hasattr(payment.status, "value") else str(payment.status)

        self._log_flow_step("complete_late_accepting", payment=payment, level="warning")
        self._apply_click_callback_identifiers(payment, payload, merchant_prepare_id)
        payment.status = PaymentStatus.COMPLETED
        payment.failure_reason = None
        payment.paid_at = payment.paid_at or datetime.now(timezone.utc)
        self._record_transaction(payment, "click_complete_late_accepted", payload)
        if payment.order is not None:
            self._log_cash_only_lines_settled_on_click(payment.order, str(payload.get("click_trans_id") or "").strip())

        try:
            # Re-reserving is idempotent: `_codes_currently_held` skips any
            # line this payment still owns, and the reservation is
            # all-or-nothing, so a short pool leaves nothing behind. (The
            # old note said "reconcile released these on cancel" -- it no
            # longer does: payment_tasks.py:186 cancels nothing since the
            # 2026-08-24 policy change, so the codes may still be held.)
            self._get_payment_fiscalization_service().reserve_required_marking_codes(payment)
        except Exception:  # noqa: BLE001
            current_app.logger.exception(
                "Late-accept: marking-code re-reserve failed for payment %s (fiscalization sweep will retry)",
                payment.id,
            )

        audit_logger.log_event(
            event_type=AuditEventType.PAYMENT_PROCESSED,
            action="click_late_complete_accepted",
            severity=AuditSeverity.MEDIUM,
            resource_type="payment",
            resource_id=str(payment.id),
            description=f"Accepted late Click Complete on {prior_status_value} payment {payment.id}",
            additional_data={
                "click_trans_id": str(payload.get("click_trans_id") or ""),
                "click_paydoc_id": str(payload.get("click_paydoc_id") or ""),
                "order_id": payment.order_id,
            },
        )

        if self.payment_service:
            self.payment_service._handle_successful_payment(payment)
            self.payment_service.queue_click_fiscalization(payment.id)

        response = self._build_success_response(payment, payload)
        self._append_callback_audit(payment, stage="complete", request_payload=payload, response_payload=response)
        db.session.flush()
        return response

    def _build_merchant_headers(self) -> Dict[str, str]:
        self._log_flow_step("build_merchant_headers_started")
        if not self.merchant_api_user_id or not self.merchant_api_secret_key:
            self._log_flow_step(
                "build_merchant_headers_failed_missing_credentials",
                level="error",
                has_user_id=bool(self.merchant_api_user_id),
                has_secret_key=bool(self.merchant_api_secret_key),
            )
            raise PaymentError("Click merchant API credentials are not configured")

        timestamp = str(int(time.time()))
        digest_source = f"{timestamp}{self.merchant_api_secret_key}"
        digest = hashlib.sha1(digest_source.encode("utf-8")).hexdigest()
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Auth": f"{self.merchant_api_user_id}:{digest}:{timestamp}",
        }
        self._log_flow_step("build_merchant_headers_completed", has_auth_header=bool(headers.get("Auth")))
        return headers

    def _resolve_merchant_url(self, configured_url: Optional[str], fallback_path: str) -> str:
        if configured_url:
            if configured_url.startswith("http://") or configured_url.startswith("https://"):
                return configured_url
            configured_url = configured_url if configured_url.startswith("/") else f"/{configured_url}"
            return f"{self.merchant_api_url}{configured_url}"

        fallback_path = fallback_path if fallback_path.startswith("/") else f"/{fallback_path}"
        return f"{self.merchant_api_url}{fallback_path}"

    @staticmethod
    def _with_payment_path_params(path_template: str, service_id: int, payment_id: int) -> str:
        template = str(path_template or "").strip()
        if not template:
            return template
        if "{service_id}" in template or "{payment_id}" in template:
            return template.format(service_id=service_id, payment_id=payment_id)
        normalized = template.rstrip("/")
        if normalized.endswith("/payment/status"):
            return f"{normalized}/{service_id}/{payment_id}"
        if normalized.endswith("/payment/reversal"):
            return f"{normalized}/{service_id}/{payment_id}"
        if normalized.endswith("/payment/ofd_data"):
            return f"{normalized}/{service_id}/{payment_id}"
        return template

    def _normalize_merchant_response(self, response: Any) -> Dict[str, Any]:
        if not isinstance(response, dict):
            return {"raw": response}
        return response.get("result") or response.get("data") or response

    @staticmethod
    def _extract_error_code(payload: Dict[str, Any]) -> Optional[int]:
        if not isinstance(payload, dict):
            return None
        for key in ("error_code", "errorCode", "error"):
            if key not in payload:
                continue
            value = payload.get(key)
            if value is None:
                continue
            try:
                return int(value)
            except (TypeError, ValueError):
                continue
        return None

    @staticmethod
    def _extract_error_note(payload: Dict[str, Any]) -> Optional[str]:
        if not isinstance(payload, dict):
            return None
        value = payload.get("error_note") or payload.get("errorNote") or payload.get("message")
        if value is None:
            return None
        return str(value)

    @staticmethod
    def _payload_hash(payload: Optional[Dict[str, Any]]) -> Optional[str]:
        if not payload:
            return None
        serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _map_payment_status(payment_status: Any) -> str:
        """Map Click's numeric ``payment_status`` code to our PaymentStatus.

        Verified 2026-07-09 against Click's live merchant API (payment 784 /
        click id 5139712349, a confirmed-successful payment): GET
        /payment/status returned ``payment_status: 2`` with
        error_note "Успешно проведен" ("successfully processed"). The
        previously-shipped mapping (1=completed, {2,-1,-2}=cancelled) was
        INVERTED versus reality and has been corrected here.

        Verified/documented enum:
            <0  = error
            0   = created
            1   = processing
            2   = success

        Only affirmative evidence is treated as terminal: 2 -> COMPLETED;
        -1/-2 -> CANCELLED; -3 -> FAILED. Everything else (0, 1, and any
        unrecognized/future code) maps to PENDING — created/processing/
        unknown are not proof of a terminal outcome.
        """
        try:
            code = int(payment_status)
        except (TypeError, ValueError):
            return "pending"
        if code == 2:
            return PaymentStatus.COMPLETED.value
        if code in {-1, -2}:
            return PaymentStatus.CANCELLED.value
        if code == -3:
            return PaymentStatus.FAILED.value
        return PaymentStatus.PENDING.value

    def _service_id_as_int(self) -> int:
        if self.service_id in (None, ""):
            raise PaymentError("Click service ID is not configured")
        try:
            return int(str(self.service_id))
        except (TypeError, ValueError) as exc:
            raise PaymentError("Click service ID must be numeric") from exc

    def _resolve_click_payment_id(self, payment: Payment) -> int:
        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        candidates = [
            ("provider_data.click.click_paydoc_id", click_data.get("click_paydoc_id")),
            (
                "provider_data.click.complete_payload.click_paydoc_id",
                (click_data.get("complete_payload") or {}).get("click_paydoc_id"),
            ),
            ("provider_transaction_id", payment.provider_transaction_id),
        ]
        for source, value in candidates:
            if value in (None, ""):
                continue
            normalized = str(value).strip()
            if not normalized.isdigit():
                continue
            click_payment_id = int(normalized)
            current_app.logger.info(
                "Resolved Click payment_id for merchant API",
                extra={
                    "payment_id": payment.id,
                    "order_id": payment.order_id,
                    "click_payment_id": click_payment_id,
                    "source": source,
                },
            )
            self._log_flow_step(
                "resolve_click_payment_id_succeeded",
                payment=payment,
                click_payment_id=click_payment_id,
                source=source,
            )
            return click_payment_id
        # A pending payment with no Click transaction id is an expected,
        # recurring state (user opened the link and never paid); reconciliation
        # re-checks every 15 min, so error level here floods the logs.
        self._log_flow_step(
            "resolve_click_payment_id_failed",
            payment=payment,
            checked_sources=[source for source, _ in candidates],
        )
        raise PaymentError("missing_click_payment_id")

    def resolve_click_payment_id(self, payment: Payment) -> int:
        """Public wrapper for canonical Click payment ID resolution."""
        return self._resolve_click_payment_id(payment)

    def merchant_request(
        self,
        payload: Optional[Dict[str, Any]] = None,
        *,
        configured_url: Optional[str] = None,
        fallback_path: str,
        method: str = "POST",
        endpoint_label: Optional[str] = None,
        expect_error_code: bool = True,
    ) -> Dict[str, Any]:
        url = self._resolve_merchant_url(configured_url, fallback_path)
        method = (method or "POST").upper()
        self._log_flow_step(
            "merchant_request_started",
            endpoint=endpoint_label or fallback_path,
            method=method,
            url=url,
            payload_hash=self._payload_hash(payload),
        )

        if self.test_mode:
            self._log_flow_step(
                "merchant_request_test_mode_short_circuit",
                endpoint=endpoint_label or fallback_path,
                method=method,
                url=url,
            )
            return {
                "success": True,
                "status": "completed",
                "echo": payload,
                "url": url,
                "method": method,
            }

        payload_hash = self._payload_hash(payload)
        request_kwargs: Dict[str, Any] = {
            "headers": self._build_merchant_headers(),
        }
        if payload:
            if method in {"GET", "DELETE"}:
                request_kwargs["params"] = payload
            else:
                request_kwargs["json"] = payload

        # PAY-003: retry-aware request with circuit breaker. ProviderUnavailableError
        # surfaces to api/payments.py which maps it to HTTP 503 + Retry-After.
        try:
            response = request_with_retry(
                method=method,
                url=url,
                timeout_seconds=self.timeout_seconds,
                retry_config=self._retry_config,
                circuit_key="click_merchant_api",
                circuit_failure_threshold=self._circuit_failure_threshold,
                circuit_recovery_seconds=self._circuit_recovery_seconds,
                **request_kwargs,
            )
        except ProviderUnavailableError as exc:
            self._log_flow_step(
                "merchant_request_provider_unavailable",
                level="error",
                endpoint=endpoint_label or fallback_path,
                method=method,
                url=url,
                error=str(exc),
            )
            raise
        try:
            response.raise_for_status()
        except requests.HTTPError as exc:
            response_text = response.text[:2000]
            self._log_flow_step(
                "merchant_request_http_error",
                level="error",
                endpoint=endpoint_label or fallback_path,
                method=method,
                url=url,
                status_code=response.status_code,
                response_preview=response_text,
            )
            raise PaymentError(
                f"Click merchant API HTTP error ({method} {url}): {response.status_code} {response_text}"
            ) from exc
        try:
            data = response.json()
        except ValueError as exc:
            # OFD data is a supplementary, best-effort fetch that the
            # fiscalization caller tolerates (the receipt is still submitted;
            # only the QR/receipt URL is skipped). Click's ofd_data endpoint
            # intermittently answers 200 with a non-JSON body, so don't raise a
            # hard ERROR for that known-tolerated case — it would trip false
            # fiscalization alarms. A parse failure on any other (critical)
            # endpoint stays ERROR.
            parse_failure_level = "warning" if endpoint_label == "ofd_data" else "error"
            self._log_flow_step(
                "merchant_request_json_parse_failed",
                level=parse_failure_level,
                endpoint=endpoint_label or fallback_path,
                method=method,
                url=url,
                status_code=response.status_code,
            )
            raise PaymentError(f"Click merchant API invalid JSON response for {method} {url}") from exc
        self._log_flow_step(
            "merchant_request_http_response",
            endpoint=endpoint_label or fallback_path,
            method=method,
            url=url,
            status_code=response.status_code,
            response_preview=data,
        )
        normalized = self._normalize_merchant_response(data)
        error_code = self._extract_error_code(normalized) if isinstance(normalized, dict) else None
        error_note = self._extract_error_note(normalized) if isinstance(normalized, dict) else None

        current_app.logger.info(
            "Click merchant API request completed",
            extra={
                "payment_provider": PaymentMethod.CLICK.value,
                "endpoint": endpoint_label or fallback_path,
                "method": method,
                "url": url,
                "payload_hash": payload_hash,
                "error_code": error_code,
                "error_note": error_note,
            },
        )
        if expect_error_code and error_code not in (None, 0):
            self._log_flow_step(
                "merchant_request_business_error",
                level="warning",
                endpoint=endpoint_label or fallback_path,
                method=method,
                url=url,
                error_code=error_code,
                error_note=error_note,
            )
            raise PaymentError(
                f"Click merchant API error for {endpoint_label or fallback_path}: "
                f"error_code={error_code}, error_note={error_note or 'unknown'}"
            )
        self._log_flow_step(
            "merchant_request_succeeded",
            endpoint=endpoint_label or fallback_path,
            method=method,
            url=url,
            error_code=error_code,
        )
        return normalized

    def check_payment_status(self, payment: Payment) -> Dict[str, Any]:
        self._log_flow_step("check_payment_status_started", payment=payment)
        if self.test_mode:
            return {
                "status": payment.status.value if hasattr(payment.status, "value") else payment.status,
                "provider_transaction_id": payment.provider_transaction_id,
            }

        service_id = self._service_id_as_int()
        try:
            click_payment_id = self._resolve_click_payment_id(payment)
        except PaymentError as exc:
            if str(exc) == "missing_click_payment_id":
                # Crash-window state: no Click id was ever persisted. Discover it
                # via the merchant status_by_mti endpoint (keyed by our own order
                # number), persist it, then poll normally.
                return self.check_payment_status_by_mti(payment)
            raise
        response = self.merchant_request(
            method="GET",
            configured_url=current_app.config.get("CLICK_MERCHANT_STATUS_URL"),
            fallback_path=self._with_payment_path_params(
                current_app.config.get("CLICK_MERCHANT_API_STATUS_PATH") or "/payment/status",
                service_id,
                click_payment_id,
            ),
            endpoint_label="payment_status",
            expect_error_code=True,
        )
        result = {
            "status": self._map_payment_status(response.get("payment_status")),
            "payment_status_code": response.get("payment_status"),
            "provider_transaction_id": str(response.get("payment_id") or click_payment_id),
            "raw": response,
        }
        self._log_flow_step(
            "check_payment_status_completed",
            payment=payment,
            click_payment_id=click_payment_id,
            provider_status_code=result["payment_status_code"],
            mapped_status=result["status"],
        )
        return result

    def _persist_click_payment_id(self, payment: Payment, click_payment_id: Any) -> None:
        """Record a Click payment id the status_by_mti lookup discovered (step-4 Task Hfix fix round 1).

        The caller's copy may be stale: the reconcile loads every PENDING payment before its loop, and the customer
        can pay (PREPARE, COMPLETE) while it runs. Rebuilding provider_data from that copy would wipe what the webhook
        committed: the winning click_trans_id (so the real COMPLETE would read as a second charge and be reversed),
        complete_payload, the callback audit and the confirmation mark. So the row is re-read under the lock every
        Click writer takes, and the id is added only if it is still absent. A value that is not a numeric id counts as
        absent: `_resolve_click_payment_id` cannot use it, and keeping it would send the next poll back here forever.
        The order's row first, as every Click writer takes it (`CashCollectionService.lock_gateway_orders`): the
        reconcile goes on to complete the payment under these locks.
        """
        self._cash_service().lock_gateway_orders(payment.order_id)
        Payment.query.filter_by(id=payment.id).with_for_update().populate_existing().one()
        provider_data = dict(payment.provider_data or {})
        click_data = dict(provider_data.get("click") or {})
        if str(click_data.get("click_paydoc_id") or "").strip().isdigit():
            return
        click_data["click_paydoc_id"] = str(click_payment_id)
        provider_data["click"] = click_data
        payment.provider_data = provider_data
        db.session.flush()

    # Click error codes that genuinely mean "no such transaction for this
    # merchant_trans_id on this date". ONLY these may be read as evidence of
    # absence; everything else is the gateway declining to answer.
    #
    # -16 "Payment not found" is the only one confirmed against the live
    # merchant API. Keep this set closed: adding a code here re-arms an
    # automatic, money-destroying cancel, so a new entry needs a captured
    # response proving the code means absence and not rejection.
    ABSENCE_ERROR_CODES = frozenset({-16})

    def _mti_ambiguous(
        self, payment: Payment, *, reason: str, error_code: Optional[int], **context: Any
    ) -> Dict[str, Any]:
        """The gateway did not answer the question. Never absence.

        A refused request (`gateway_error`) is logged at INFO: Click has refused every status_by_mti request in prod
        (`-12`, owner 2026-12-07), and the reconcile re-asks for every unpaid confirmed Click order every 15 minutes.
        The one WARNING is `_warn_mti_lookup_failing`'s, once a Tashkent day. An answer without a usable id stays a
        WARNING: that is Click saying something unexpected, not refusing."""
        self._log_flow_step(
            "check_payment_status_by_mti_ambiguous_result",
            level="info" if reason == "gateway_error" else "warning",
            payment=payment,
            reason=reason,
            error_code=error_code,
            **context,
        )
        return {
            "status": "unknown",
            "not_found": False,
            "ambiguous": True,
            "ambiguous_reason": reason,
            "gateway_error_code": error_code,
            "provider_transaction_id": None,
            "raw": None,
        }

    @staticmethod
    def _warn_mti_lookup_failing(error_code: Optional[int], error_note: str) -> None:
        """One WARNING a Tashkent day while Click refuses status_by_mti requests (owner 2026-12-07). The lookup is
        only the fallback for a lost callback: payments still arrive by Click's own PREPARE/COMPLETE. Without Redis
        the warning is logged every time rather than never."""
        key = RedisKeyspace.click_mti_lookup_failing_alert(local_date())
        try:
            first_today = bool(redis_client.set(key, "1", nx=True, ex=_MTI_FAILING_ALERT_TTL_SECONDS))
        except Exception:  # noqa: BLE001 - a dedupe marker: without it the warning is simply repeated
            first_today = True
        if first_today:
            current_app.logger.warning(
                "Click status_by_mti lookup refused today (error_code=%s: %s): unpaid Click orders cannot be looked "
                "up by order number; payments still arrive by Click's callback. Logged once a day.",
                error_code,
                error_note or "no note",
                extra={"flow": "click_payment", "step": "status_by_mti_lookup_failing", "error_code": error_code},
            )

    def check_payment_status_by_mti(self, payment: Payment) -> Dict[str, Any]:
        """Discover a payment's Click id via GET /payment/status_by_mti/:service_id/:mti/:date.

        Three possible outcomes, and the distinction is load-bearing because
        reconcile's auto-cancel keys on affirmative absence:

        * **found**    — the normal check_payment_status payload, id persisted.
        * **absent**   — ``{"status": "not_found", "not_found": True}``. Only a
          code in ``ABSENCE_ERROR_CODES`` produces this.
        * **ambiguous** — ``{"status": "unknown", "ambiguous": True}``. Anything
          else: the gateway rejected our request, or answered without an id.

        Transport errors propagate — callers must NOT treat them as not-found.

        Prod incident TG_000413_26 (2026-08-20): this method used to collapse
        EVERY non-zero error_code into "not found for this date" and report the
        exhausted date loop as affirmative absence. Click returned
        ``-12 "Неверные данные поставщика"`` — a request/credential-level
        rejection carrying no information about the transaction — on 279 of 279
        calls in the surrounding 30 days, so every timed-out Click payment was
        being cancelled on manufactured evidence. One of them was cancelled
        while its order was still live; the customer paid the still-valid link
        28 hours later and the money had nowhere to go.
        """
        self._log_flow_step("check_payment_status_by_mti_started", payment=payment)
        if self.test_mode:
            return {
                "status": payment.status.value if hasattr(payment.status, "value") else payment.status,
                "not_found": False,
                "ambiguous": False,
                "provider_transaction_id": payment.provider_transaction_id,
                "raw": None,
            }
        order = payment.order
        merchant_trans_id = order.order_number if order else None
        if not merchant_trans_id:
            raise PaymentError("missing_merchant_trans_id")

        service_id = self._service_id_as_int()
        tashkent = timezone(timedelta(hours=5))  # Asia/Tashkent, no DST
        created = payment.created_at or datetime.now(timezone.utc)
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        dates = [created.astimezone(tashkent).date()]
        today = datetime.now(tashkent).date()
        if today != dates[0]:
            dates.append(today)

        base_path = (
            current_app.config.get("CLICK_MERCHANT_API_STATUS_BY_MTI_PATH") or "/payment/status_by_mti"
        ).rstrip("/")
        for candidate_date in dates:
            path = f"{base_path}/{service_id}/{merchant_trans_id}/{candidate_date.isoformat()}"
            response = self.merchant_request(
                method="GET",
                configured_url=None,
                fallback_path=path,
                endpoint_label="payment_status_by_mti",
                expect_error_code=False,
            )
            error_code = self._extract_error_code(response)
            if error_code not in (None, 0):
                if error_code in self.ABSENCE_ERROR_CODES:
                    # Affirmative "no such transaction on this date" — next candidate.
                    continue
                # Any other code is the gateway refusing to answer, not an answer.
                # Never let it reach the caller as evidence of absence.
                error_note = str(response.get("error_note") or "")
                self._warn_mti_lookup_failing(error_code, error_note)
                return self._mti_ambiguous(
                    payment,
                    reason="gateway_error",
                    error_code=error_code,
                    error_note=error_note,
                    candidate_date=candidate_date.isoformat(),
                )
            click_payment_id = response.get("payment_id")
            if click_payment_id in (None, ""):
                # error 0 with no id: the gateway answered without telling us
                # anything. Absence would be a guess.
                return self._mti_ambiguous(payment, reason="missing_payment_id", error_code=error_code)
            if not str(click_payment_id).strip().isdigit():
                # _resolve_click_payment_id only accepts numeric ids; persisting a
                # non-numeric value here would make it invisible to that check,
                # so the next status poll would re-raise missing_click_payment_id
                # and recurse back into this method forever. It is equally not
                # evidence the transaction is absent.
                self._log_flow_step(
                    "check_payment_status_by_mti_non_numeric_id_skipped",
                    level="warning",
                    payment=payment,
                    raw_payment_id=click_payment_id,
                )
                return self._mti_ambiguous(payment, reason="non_numeric_payment_id", error_code=error_code)
            self._persist_click_payment_id(payment, click_payment_id)
            self._log_flow_step(
                "check_payment_status_by_mti_discovered",
                payment=payment,
                click_payment_id=str(click_payment_id),
            )
            return self.check_payment_status(payment)

        # Every candidate date answered with a documented absence code.
        self._log_flow_step("check_payment_status_by_mti_not_found", payment=payment, level="warning")
        return {
            "status": "not_found",
            "not_found": True,
            "ambiguous": False,
            "provider_transaction_id": None,
            "raw": None,
        }

    def reverse_by_click_payment_id(self, click_payment_id: int) -> Dict[str, Any]:
        """Reverse a specific Click charge by ITS paydoc id.

        Used for duplicate second charges: the payment row's own ids belong to
        the winning charge and must never be passed here.
        """
        self._log_flow_step("reverse_by_click_payment_id_started", click_payment_id=int(click_payment_id))
        if self.test_mode:
            return {"success": True, "status": "refunded", "payment_id": int(click_payment_id)}
        service_id = self._service_id_as_int()
        return self.merchant_request(
            method="DELETE",
            configured_url=current_app.config.get("CLICK_MERCHANT_REFUND_URL"),
            fallback_path=self._with_payment_path_params(
                current_app.config.get("CLICK_MERCHANT_API_REFUND_PATH") or "/payment/reversal",
                service_id,
                int(click_payment_id),
            ),
            endpoint_label="payment_reversal",
            expect_error_code=True,
        )

    def fetch_ofd_data(self, payment: Payment) -> Dict[str, Any]:
        self._log_flow_step("fetch_ofd_data_started", payment=payment)
        service_id = self._service_id_as_int()
        click_payment_id = self._resolve_click_payment_id(payment)
        response = self.merchant_request(
            method="GET",
            configured_url=current_app.config.get("CLICK_MERCHANT_OFD_DATA_URL"),
            fallback_path=self._with_payment_path_params(
                current_app.config.get("CLICK_MERCHANT_API_OFD_DATA_PATH") or "/payment/ofd_data",
                service_id,
                click_payment_id,
            ),
            endpoint_label="ofd_data",
            expect_error_code=False,
        )
        result = {
            "payment_id": response.get("paymentId") or response.get("payment_id") or click_payment_id,
            "receipt_url": response.get("qrCodeURL") or response.get("qrcode") or response.get("receipt_url"),
            "response": response,
        }
        self._log_flow_step(
            "fetch_ofd_data_completed",
            payment=payment,
            click_payment_id=click_payment_id,
            receipt_url_present=bool(result.get("receipt_url")),
        )
        return result

    def submit_fiscal_qrcode(self, payment: Payment, qrcode: str) -> Dict[str, Any]:
        self._log_flow_step(
            "submit_fiscal_qrcode_started",
            payment=payment,
            qrcode_present=bool(qrcode),
        )
        service_id = self._service_id_as_int()
        click_payment_id = self._resolve_click_payment_id(payment)
        payload = {
            "service_id": service_id,
            "payment_id": click_payment_id,
            "qrcode": qrcode,
        }
        response = self.merchant_request(
            payload,
            method="POST",
            configured_url=current_app.config.get("CLICK_MERCHANT_SUBMIT_QRCODE_URL"),
            fallback_path=(
                current_app.config.get("CLICK_MERCHANT_API_SUBMIT_QRCODE_PATH") or "/payment/ofd_data/submit_qrcode"
            ),
            endpoint_label="submit_qrcode",
            expect_error_code=True,
        )
        self._log_flow_step(
            "submit_fiscal_qrcode_completed",
            payment=payment,
            click_payment_id=click_payment_id,
            error_code=response.get("error_code"),
        )
        return response

    def fiscalize_payment(self, payment: Payment, payload: Dict[str, Any]) -> Dict[str, Any]:
        self._log_flow_step(
            "fiscalize_payment_started",
            payment=payment,
            payload=payload,
            payload_hash=self._payload_hash(payload),
            items_count=len(payload.get("items") or []),
        )
        if self.test_mode:
            receipt_id = f"click-fiscal-{payment.id}"
            self._log_flow_step(
                "fiscalize_payment_test_mode_short_circuit",
                payment=payment,
                receipt_id=receipt_id,
            )
            return {
                "success": True,
                "status": "completed",
                "receipt_id": receipt_id,
                "receipt_url": f"{current_app.config.get('COMPANY_WEBSITE', '').rstrip('/')}/admin/payments/{payment.id}",  # noqa: E501
                "receipt_payload": payload,
            }

        submit_response = self.merchant_request(
            payload,
            method="POST",
            configured_url=current_app.config.get("CLICK_MERCHANT_FISCALIZATION_URL"),
            fallback_path=(
                current_app.config.get("CLICK_MERCHANT_API_FISCALIZATION_PATH") or "/payment/ofd_data/submit_items"
            ),
            endpoint_label="submit_items",
            expect_error_code=True,
        )
        self._log_flow_step(
            "fiscalize_payment_submit_items_completed",
            payment=payment,
            error_code=submit_response.get("error_code"),
            error_note=submit_response.get("error_note"),
        )
        click_payment_id = self._resolve_click_payment_id(payment)
        provider_status = "submitted"
        receipt_url = None
        ofd_response: Dict[str, Any] = {}
        ofd_error = None
        try:
            ofd_payload = self.fetch_ofd_data(payment)
            receipt_url = ofd_payload.get("receipt_url")
            ofd_response = ofd_payload.get("response") or {}
            if not receipt_url:
                provider_status = "submitted_no_qr"
                ofd_error = "missing_qrcode_url"
                self._log_flow_step(
                    "fiscalize_payment_ofd_missing_qr",
                    level="warning",
                    payment=payment,
                    click_payment_id=click_payment_id,
                )
        except Exception as exc:  # noqa: BLE001
            provider_status = "submitted_no_qr"
            ofd_error = str(exc)
            self._log_flow_step(
                "fiscalize_payment_ofd_fetch_failed",
                level="warning",
                payment=payment,
                click_payment_id=click_payment_id,
                error_message=str(exc),
            )

        receipt_payload = {
            "submit_items": submit_response,
            "ofd_data": ofd_response,
        }
        if ofd_error:
            receipt_payload["ofd_data_error"] = ofd_error

        result = {
            "success": True,
            "status": provider_status,
            "receipt_id": str(click_payment_id),
            "receipt_url": receipt_url,
            "receipt_payload": receipt_payload,
            "submit_items": submit_response,
            "ofd_data": ofd_response,
            "click_paydoc_id": click_payment_id,
            "error_note": ofd_error,
        }
        self._log_flow_step(
            "fiscalize_payment_completed",
            payment=payment,
            click_payment_id=click_payment_id,
            provider_status=provider_status,
            receipt_url_present=bool(receipt_url),
        )
        return result
