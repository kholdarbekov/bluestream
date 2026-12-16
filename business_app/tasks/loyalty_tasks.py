"""
Loyalty-related Celery tasks for the Water Business Platform
Handles points expiration, reward processing, and loyalty notifications.
"""

from celery import shared_task
from celery.utils.log import get_task_logger
from datetime import datetime, timezone
from typing import Dict, Any

from business_app.services.loyalty_service import LoyaltyService
from business_app.services.notification_service import NotificationService
from shared.settings import get_setting

logger = get_task_logger(__name__)


@shared_task(time_limit=1800, soft_time_limit=1700)
def expire_loyalty_points() -> Dict[str, Any]:
    """
    Expire loyalty points that have passed their expiration date.

    This task should run daily at midnight to:
    1. Find all transactions with expired points
    2. Mark them as expired
    3. Create expiry transaction records
    4. Update user loyalty account balances
    5. Send notifications to affected users

    Returns:
        Dict with expiration results including count and affected users
    """
    try:
        logger.info("Starting loyalty points expiration task")

        loyalty_service = LoyaltyService()

        # Use the service method to expire points
        result = loyalty_service.expire_points()

        expired_count = result.get("total_expired_points", 0)
        affected_users = result.get("affected_users", 0)

        logger.info(
            f"Loyalty points expiration completed: " f"{expired_count} points expired for {affected_users} users"
        )

        return {
            "success": True,
            "expired_points": expired_count,
            "affected_users": affected_users,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to expire loyalty points: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


@shared_task(time_limit=1800, soft_time_limit=1700)
def process_pending_referral_rewards() -> Dict[str, Any]:
    """
    Process pending referral rewards.

    This task checks for completed referrals that haven't been rewarded yet
    and processes the loyalty points for both referrer and referee.

    Returns:
        Dict with processing results
    """
    try:
        logger.info("Processing pending referral rewards")

        loyalty_service = LoyaltyService()

        # Get pending referrals and process rewards
        result = loyalty_service.process_pending_referrals()

        processed_count = result.get("processed_count", 0)
        total_points_awarded = result.get("total_points_awarded", 0)

        logger.info(
            f"Referral rewards processed: {processed_count} referrals, " f"{total_points_awarded} points awarded"
        )

        return {
            "success": True,
            "processed_count": processed_count,
            "total_points_awarded": total_points_awarded,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to process referral rewards: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


@shared_task(time_limit=1800, soft_time_limit=1700)
def process_daily_surprise_rewards() -> Dict[str, Any]:
    """
    Share surprise rewards for the previous delivery day.

    Runs at business midnight: scans orders that were delivered and fully paid
    within yesterday's delivery day and randomly grants surprise bonuses to
    loyalty members, on their personal orders (gated by per-user cooldown +
    global daily cap).

    Returns:
        Dict with processing results
    """
    try:
        logger.info("Processing daily surprise rewards")

        result = LoyaltyService().process_daily_surprise_rewards()

        awarded = result.get("awarded", 0)
        candidates = result.get("candidates", 0)
        logger.info(f"Surprise rewards processed: {awarded} awarded from {candidates} candidate orders")

        return {
            "success": True,
            "candidates": candidates,
            "awarded": awarded,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to process daily surprise rewards: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


@shared_task(time_limit=1800, soft_time_limit=1700)
def send_points_expiring_soon_reminders() -> Dict[str, Any]:
    """
    Tell customers their AquaCoins expire soon: ONE notice per batch (the coins of one customer that expire on one
    Tashkent day) once it falls within LOYALTY_POINTS_EXPIRING_SOON_DAYS (Settings page, default 7), quoting the
    coins of the batch still unspent and the real days left. A batch already spent in full is never announced.
    Runs daily; a Redis marker per batch (`RedisKeyspace.loyalty_points_expiring_notice`, held until two days past
    the expiry day) keeps later runs from repeating it. A send no channel delivered (no
    `points_expiring_soon` template, a provider refusal) releases the marker, so the next run retries; without
    Redis the batch is skipped (fail closed: a missed courtesy notice beats a repeated one).

    Returns:
        Dict with reminder results
    """
    from business_app import redis_client
    from shared.redis_keyspace import RedisKeyspace

    try:
        logger.info("Sending points expiring soon reminders")

        loyalty_service = LoyaltyService()
        notification_service = NotificationService()

        horizon_days = get_setting("LOYALTY_POINTS_EXPIRING_SOON_DAYS")
        expiring_soon = loyalty_service.get_points_expiring_soon(days=horizon_days)

        sent_count = 0
        already_sent = 0

        for batch in expiring_soon:
            user_id = batch["user_id"]
            marker = RedisKeyspace.loyalty_points_expiring_notice(user_id, batch["expiry_date"])
            try:
                if not redis_client.set(marker, "1", nx=True, ex=(batch["days_left"] + 2) * 86400):
                    already_sent += 1
                    continue
            except Exception as e:
                logger.error(f"Skipping expiry reminder to user {user_id}: the Redis marker is unavailable: {e}")
                continue

            try:
                results = notification_service.send_notification(
                    user_id,
                    "points_expiring_soon",
                    template_data={
                        "expiring_points": batch["expiring_points"],
                        "expiry_date": batch["expiry_date"].isoformat(),
                        "days_remaining": batch["days_left"],
                    },
                )
            except Exception as e:
                logger.error(f"Failed to send expiry reminder to user {user_id}: {e}")
                results = {}

            if any(isinstance(result, dict) and result.get("success") for result in (results or {}).values()):
                sent_count += 1
            else:
                try:
                    redis_client.delete(marker)
                except Exception as e:
                    logger.error(f"Could not release the expiry-reminder marker of user {user_id}: {e}")

        logger.info(f"Sent {sent_count} points expiring soon reminders ({already_sent} batches already told)")

        return {
            "success": True,
            "sent_count": sent_count,
            "already_sent": already_sent,
            "total_users": len({batch["user_id"] for batch in expiring_soon}),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to send points expiring reminders: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


@shared_task(time_limit=1800, soft_time_limit=1700)
def update_loyalty_tiers() -> Dict[str, Any]:
    """
    Update loyalty tiers for all active users based on their current points.

    This task recalculates and updates tier status for users who may have
    earned enough points to upgrade or need to be downgraded due to expiration.

    Returns:
        Dict with tier update results
    """
    try:
        logger.info("Updating loyalty tiers")

        loyalty_service = LoyaltyService()

        # Get all users with loyalty accounts. Upgrades detected here are
        # announced by the post-commit dispatcher registered in
        # business_app/utils/loyalty_award_dispatch.py — the single place that
        # turns a tier change into a customer message. Do NOT re-announce them
        # from this task.
        result = loyalty_service.update_all_tiers()

        upgrades = result.get("upgrades", [])
        downgrades = result.get("downgrades", [])

        logger.info(f"Loyalty tiers updated: {len(upgrades)} upgrades, {len(downgrades)} downgrades")

        return {
            "success": True,
            "upgrades_count": len(upgrades),
            "downgrades_count": len(downgrades),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to update loyalty tiers: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}


@shared_task(time_limit=1800, soft_time_limit=1700)
def grant_birthday_bonuses() -> Dict[str, Any]:
    """
    Grant the birthday bonus to users whose birthday is today.

    Runs daily. Amount comes from LoyaltyProgram (DB SSOT); idempotent within a
    calendar year so repeated runs never double-grant.

    Returns:
        Dict with the number of birthday bonuses granted.
    """
    try:
        logger.info("Granting birthday bonuses")

        loyalty_service = LoyaltyService()
        result = loyalty_service.grant_birthday_bonuses()
        granted = result.get("granted", 0)

        logger.info(f"Birthday bonuses granted: {granted}")

        return {
            "success": True,
            "granted": granted,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    except Exception as e:
        logger.error(f"Failed to grant birthday bonuses: {e}")
        return {"success": False, "error": str(e), "timestamp": datetime.now(timezone.utc).isoformat()}
