"""
Comprehensive logging configuration and monitoring utilities for BlueStream Platform
"""

import logging
import logging.handlers
import json
import time
import traceback
import threading
import weakref
from datetime import datetime, UTC
from typing import Dict, Any
from functools import wraps
from contextlib import contextmanager
from pathlib import Path
import sys

from flask import g, request, has_request_context

from shared.secret_scrub import REDACTED, hide_in_text, hide_named
from shared.telegram_login import LOGIN_QUERY_REDACTED, loggable_request_url, redact_login_query
from shared.url_redaction import redact_url_credentials


class StructuredFormatter(logging.Formatter):
    """JSON formatter for structured logging"""

    def format(self, record):
        """Format log record as structured JSON"""
        log_entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "module": record.module,
            "function": record.funcName,
            "line": record.lineno,
        }

        # Add request context if available
        if has_request_context():
            try:
                log_entry.update(
                    {
                        "request_id": getattr(g, "request_id", None),
                        "user_id": getattr(g, "current_user_id", None),
                        "ip_address": request.remote_addr,
                        "method": request.method,
                        "url": loggable_request_url(request),  # never a sign-in link's hash or names
                        "user_agent": request.headers.get("User-Agent"),
                    }
                )
            except RuntimeError:
                # Outside request context
                pass

        # Add exception info if present: its text and traceback hidden like the message (an IntegrityError carries the
        # statement's parameters and Postgres' `Key (phone)=(...)`)
        if record.exc_info:
            message, lines = hidden_exception(record.exc_info)
            log_entry["exception"] = {"type": record.exc_info[0].__name__, "message": message, "traceback": lines}

        # Add extra fields
        for key, value in record.__dict__.items():
            if key not in (
                "name",
                "msg",
                "args",
                "levelname",
                "levelno",
                "pathname",
                "filename",
                "module",
                "lineno",
                "funcName",
                "created",
                "msecs",
                "relativeCreated",
                "thread",
                "threadName",
                "processName",
                "process",
                "getMessage",
                "exc_info",
                "exc_text",
                "stack_info",
                "taskName",
                "message",  # cached raw by an earlier plain formatter; the entry's own `message` is the hidden one
                "asctime",
            ):
                log_entry[key] = value

        return json.dumps(log_entry, default=str)


# The attributes every log record has; anything else on a record is an `extra` a call site passed.
_STANDARD_RECORD_ATTRIBUTES = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
}
# The records `SecuritySensitiveFilter` has hidden in place, so the next handler carrying the filter skips the work.
# Held here, not on the record, so a call site's `extra=` can never mark a record as already hidden.
_FILTERED_RECORDS: "weakref.WeakSet[logging.LogRecord]" = weakref.WeakSet()


def _hide_in_strings(value):
    """`value` with every string in it, at any depth, through `hide_in_text`."""
    if isinstance(value, str):
        return hide_in_text(value)
    if isinstance(value, dict):
        return {key: _hide_in_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_hide_in_strings(item) for item in value]
    return value


def hidden_exception(exc_info):
    """An exception's message and traceback lines (`traceback.format_exception`) through `hide_in_text`; REDACTED,
    and no lines, for an exception whose text cannot be read."""
    try:
        return hide_in_text(str(exc_info[1])), [hide_in_text(line) for line in traceback.format_exception(*exc_info)]
    except Exception:  # noqa: BLE001 - a log line never fails over what it hides
        return REDACTED, []


class SecuritySensitiveFilter(logging.Filter):
    """No secret and no personal data in a log line (spec 2026-11-23 §4.5): the one rule of `shared.secret_scrub`
    (`names_hidden`), on the formatted message as text and on every `extra` by its name."""

    def filter(self, record):
        """Hide in place, once per record (`_FILTERED_RECORDS`), whatever handler runs first. Never raises into the
        log call: a piece that cannot be read (a cyclic extra, a value whose `==` raises) is replaced by REDACTED."""
        if record in _FILTERED_RECORDS:
            return True
        # Format the message fully before sanitizing so that format specifiers
        # removed by pattern-matching (e.g. "cookie: %s" → "cookie: [REDACTED]")
        # don't leave stale args that cause TypeError in getMessage().
        try:
            try:
                full_message = record.getMessage()
            except (TypeError, ValueError):
                full_message = str(record.msg)
            record.msg = self._sanitize_message(
                full_message, login_redacted=getattr(record, LOGIN_QUERY_REDACTED, False)
            )
        except Exception:  # noqa: BLE001 - fail closed: a message that cannot be read or hidden
            record.msg = REDACTED
        record.args = None

        for name in [name for name in vars(record) if name not in _STANDARD_RECORD_ATTRIBUTES]:
            try:
                hidden = _hide_in_strings(hide_named({name: getattr(record, name)})[name])
            except Exception:  # noqa: BLE001 - fail closed: a cyclic or unreadable extra
                hidden = REDACTED
            setattr(record, name, hidden)

        if record.exc_info:
            # The text plain formatters write (`logging.Formatter.format` reuses `exc_text`), hidden
            lines = hidden_exception(record.exc_info)[1]
            record.exc_text = "".join(lines).rstrip("\n") or REDACTED

        _FILTERED_RECORDS.add(record)
        return True

    def _sanitize_message(self, message, *, login_redacted=False):
        """Sanitize log message content. `login_redacted`: every string in the line already passed `redact_login_query`
        on its own (a `loggable_json` line), so the sign-in pass over the whole line, which would break its JSON, is
        skipped; `hide_in_text` keeps a JSON line JSON (a quoted value is hidden inside its quotes)."""
        if not login_redacted:
            message = redact_login_query(message)  # a sign-in link's query: its hash and the customer's names
        message = redact_url_credentials(message)  # `redis://:password@host`: a URL's password has no key to match
        return hide_in_text(message)


class PerformanceLogger:
    """Logger for performance metrics and monitoring"""

    def __init__(self):
        self.logger = logging.getLogger("performance")
        self._metrics = {}
        self._lock = threading.Lock()

    @contextmanager
    def measure_time(self, operation: str, **context):
        """Context manager to measure operation time"""
        start_time = time.time()
        try:
            yield
        finally:
            duration = time.time() - start_time
            self.log_performance(operation, duration, **context)

    def log_performance(self, operation: str, duration: float, **context):
        """Log performance metrics"""
        self.logger.info(
            f"Performance: {operation}",
            extra={
                "operation": operation,
                "duration_ms": round(duration * 1000, 2),
                "duration_seconds": round(duration, 4),
                **context,
            },
        )

        # Store metrics for monitoring
        with self._lock:
            if operation not in self._metrics:
                self._metrics[operation] = {
                    "count": 0,
                    "total_time": 0,
                    "min_time": float("inf"),
                    "max_time": 0,
                    "avg_time": 0,
                }

            metrics = self._metrics[operation]
            metrics["count"] += 1
            metrics["total_time"] += duration
            metrics["min_time"] = min(metrics["min_time"], duration)
            metrics["max_time"] = max(metrics["max_time"], duration)
            metrics["avg_time"] = metrics["total_time"] / metrics["count"]

    def get_metrics(self) -> Dict[str, Any]:
        """Get current performance metrics"""
        with self._lock:
            return dict(self._metrics)

    def reset_metrics(self):
        """Reset performance metrics"""
        with self._lock:
            self._metrics.clear()


class SecurityLogger:
    """Logger for security events and threats"""

    def __init__(self):
        self.logger = logging.getLogger("security")

    def log_permission_denied(
        self, user_id: int, resource: str, action: str, ip_address: str, additional_info: Dict = None
    ):
        """Log permission denied events"""
        self.logger.warning(
            f"Permission denied: User {user_id} attempted {action} on {resource}",
            extra={
                "event_type": "permission_denied",
                "user_id": user_id,
                "resource": resource,
                "action": action,
                "ip_address": ip_address,
                "additional_info": additional_info or {},
            },
        )

    def log_suspicious_activity(
        self,
        description: str,
        user_id: int = None,
        ip_address: str = None,
        severity: str = "medium",
        additional_info: Dict = None,
    ):
        """Log suspicious activities"""
        self.logger.warning(
            f"Suspicious activity: {description}",
            extra={
                "event_type": "suspicious_activity",
                "description": description,
                "user_id": user_id,
                "ip_address": ip_address,
                "severity": severity,
                "additional_info": additional_info or {},
            },
        )

    def log_data_access(
        self, user_id: int, resource: str, action: str, record_count: int = None, additional_info: Dict = None
    ):
        """Log data access events"""
        self.logger.info(
            f"Data access: User {user_id} {action} {resource}",
            extra={
                "event_type": "data_access",
                "user_id": user_id,
                "resource": resource,
                "action": action,
                "record_count": record_count,
                "additional_info": additional_info or {},
            },
        )


class BusinessLogger:
    """Logger for business events and transactions"""

    def __init__(self):
        self.logger = logging.getLogger("business")

    def log_order_event(
        self, order_id: int, event: str, user_id: int = None, amount: float = None, additional_info: Dict = None
    ):
        """Log order-related events"""
        try:
            self.logger.info(
                f"Order {event}: Order {order_id}",
                extra={
                    "event_type": "order_event",
                    "order_id": order_id,
                    "event": event,
                    "user_id": user_id,
                    "amount": float(amount),
                    "additional_info": additional_info or {},
                },
            )
        except Exception as e:
            self.logger.error(f"EXCEPTION in log_order_event: {e}")

    def log_payment_event(
        self,
        payment_id: str,
        event: str,
        amount: float,
        method: str,
        user_id: int = None,
        order_id: int = None,
        additional_info: Dict = None,
    ):
        """Log payment-related events"""
        self.logger.info(
            f"Payment {event}: {payment_id} - {amount}",
            extra={
                "event_type": "payment_event",
                "payment_id": payment_id,
                "event": event,
                "amount": amount,
                "method": method,
                "user_id": user_id,
                "order_id": order_id,
                "additional_info": additional_info or {},
            },
        )

    def log_delivery_event(
        self, delivery_id: int, event: str, order_id: int = None, driver_id: int = None, additional_info: Dict = None
    ):
        """Log delivery-related events"""
        self.logger.info(
            f"Delivery {event}: Delivery {delivery_id}",
            extra={
                "event_type": "delivery_event",
                "delivery_id": delivery_id,
                "event": event,
                "order_id": order_id,
                "driver_id": driver_id,
                "additional_info": additional_info or {},
            },
        )

    def log_inventory_event(
        self,
        product_id: int,
        event: str,
        quantity: int = None,
        user_id: int = None,
        order_id: int = None,
        additional_info: Dict = None,
    ):
        """Log inventory-related events"""
        self.logger.info(
            f"Inventory {event}: Product {product_id}",
            extra={
                "event_type": "inventory_event",
                "product_id": product_id,
                "event": event,
                "quantity": quantity,
                "user_id": user_id,
                "order_id": order_id,
                "additional_info": additional_info or {},
            },
        )


class DatabaseQueryLogger:
    """Logger for database query performance"""

    def __init__(self):
        self.logger = logging.getLogger("database")
        self.slow_query_threshold = 1.0  # seconds

    def log_query(self, query: str, duration: float, result_count: int = None, operation: str = None, **context):
        """Log database queries"""
        level = logging.WARNING if duration > self.slow_query_threshold else logging.DEBUG

        self.logger.log(
            level,
            f"{'SLOW ' if duration > self.slow_query_threshold else ''}Query: {operation or 'Unknown'}",
            extra={
                "query": query[:500] + "..." if len(query) > 500 else query,
                "duration_ms": round(duration * 1000, 2),
                "result_count": result_count,
                "operation": operation,
                "is_slow": duration > self.slow_query_threshold,
                **context,
            },
        )


def setup_enhanced_logging(app):
    """Setup comprehensive logging configuration"""

    # Prevent duplicate initialization
    if hasattr(app, "_logging_initialized"):
        return
    app._logging_initialized = True

    # Create logs directory
    log_dir = Path(app.config["LOG_FILE"]).parent
    log_dir.mkdir(exist_ok=True)

    # Remove default handlers
    app.logger.handlers.clear()

    # Configure root logger
    root_logger = logging.getLogger()
    root_logger.handlers.clear()

    # Create formatters
    structured_formatter = StructuredFormatter()
    human_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Security filter
    security_filter = SecuritySensitiveFilter()

    # File handlers for different log types
    handlers = {}

    # Main application log
    main_handler = logging.handlers.RotatingFileHandler(
        app.config["LOG_FILE"], maxBytes=app.config["LOG_MAX_BYTES"], backupCount=app.config["LOG_BACKUP_COUNT"]
    )
    main_handler.setFormatter(structured_formatter)
    main_handler.addFilter(security_filter)
    main_handler.setLevel(getattr(logging, app.config["LOG_LEVEL"]))
    handlers["main"] = main_handler

    # Security log
    security_handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "security.log"), maxBytes=app.config["LOG_MAX_BYTES"], backupCount=app.config["LOG_BACKUP_COUNT"]
    )
    security_handler.setFormatter(structured_formatter)
    security_handler.addFilter(security_filter)
    security_handler.setLevel(logging.INFO)
    handlers["security"] = security_handler

    # Performance log
    performance_handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "performance.log"),
        maxBytes=app.config["LOG_MAX_BYTES"],
        backupCount=app.config["LOG_BACKUP_COUNT"],
    )
    performance_handler.setFormatter(structured_formatter)
    performance_handler.addFilter(security_filter)
    performance_handler.setLevel(logging.INFO)
    handlers["performance"] = performance_handler

    # Business log
    business_handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "business.log"), maxBytes=app.config["LOG_MAX_BYTES"], backupCount=app.config["LOG_BACKUP_COUNT"]
    )
    business_handler.setFormatter(structured_formatter)
    business_handler.addFilter(security_filter)
    business_handler.setLevel(logging.INFO)
    handlers["business"] = business_handler

    # Database log
    database_handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "database.log"), maxBytes=app.config["LOG_MAX_BYTES"], backupCount=app.config["LOG_BACKUP_COUNT"]
    )
    database_handler.setFormatter(structured_formatter)
    database_handler.addFilter(security_filter)
    database_handler.setLevel(logging.DEBUG)
    handlers["database"] = database_handler

    # Error log (errors only)
    error_handler = logging.handlers.RotatingFileHandler(
        str(log_dir / "errors.log"), maxBytes=app.config["LOG_MAX_BYTES"], backupCount=app.config["LOG_BACKUP_COUNT"]
    )
    error_handler.setFormatter(structured_formatter)
    error_handler.addFilter(security_filter)
    error_handler.setLevel(logging.ERROR)
    handlers["error"] = error_handler

    # Console handler for both development and production
    # Docker containers need stdout/stderr logging for `docker logs` to work
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.addFilter(security_filter)

    if app.debug:
        # Development: Human-readable format
        console_handler.setFormatter(human_formatter)
        console_handler.setLevel(logging.DEBUG)
    else:
        # Production: Structured JSON format for log aggregation
        console_handler.setFormatter(structured_formatter)
        console_handler.setLevel(getattr(logging, app.config["LOG_LEVEL"]))

    handlers["console"] = console_handler

    # Configure specific loggers
    loggers_config = {
        "security": ["security", "error"],
        "performance": ["performance", "error"],
        "business": ["business", "error"],
        "database": ["database", "error"],
        "flask.app": ["main", "error"],
        "werkzeug": ["main"],
        # 'sqlalchemy.engine': ['database'],  # DISABLED - SQL logging turned off for debugging
        # 'sqlalchemy.dialects': ['database'],  # DISABLED - SQL logging turned off for debugging
        "celery": ["main", "error"],
        "gunicorn": ["main", "error"],
    }

    # Add console handler to all loggers (both development and production)
    # This ensures logs appear in docker logs output
    for logger_names in loggers_config.values():
        if "console" not in logger_names:
            logger_names.append("console")

    # Setup loggers
    for logger_name, handler_names in loggers_config.items():
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.setLevel(logging.DEBUG if app.debug else getattr(logging, app.config["LOG_LEVEL"]))

        for handler_name in handler_names:
            if handler_name in handlers:
                logger.addHandler(handlers[handler_name])

        logger.propagate = False

    # Setup root logger with main handlers
    root_logger.addHandler(main_handler)
    root_logger.addHandler(error_handler)
    root_logger.addHandler(console_handler)  # Always add console handler for Docker logs
    root_logger.setLevel(logging.DEBUG if app.debug else getattr(logging, app.config["LOG_LEVEL"]))

    # Setup app logger
    app.logger.handlers.clear()
    app.logger.addHandler(main_handler)
    app.logger.addHandler(error_handler)
    app.logger.addHandler(console_handler)  # Always add console handler for Docker logs
    app.logger.setLevel(logging.DEBUG if app.debug else getattr(logging, app.config["LOG_LEVEL"]))
    app.logger.propagate = False  # Prevent duplicate logs from propagating to root logger

    # EXPLICITLY DISABLE SQLAlchemy logging for debugging
    logging.getLogger("sqlalchemy.engine").setLevel(logging.CRITICAL)
    logging.getLogger("sqlalchemy.dialects").setLevel(logging.CRITICAL)
    logging.getLogger("sqlalchemy.pool").setLevel(logging.CRITICAL)
    logging.getLogger("sqlalchemy.orm").setLevel(logging.CRITICAL)

    app.logger.info("Enhanced logging system initialized")


def log_function_call(func):
    """Decorator to log function calls with performance tracking"""

    @wraps(func)
    def wrapper(*args, **kwargs):
        logger = logging.getLogger(func.__module__)
        perf_logger = PerformanceLogger()

        # Log function entry
        logger.debug(
            f"Entering {func.__name__}",
            extra={
                "function": func.__name__,
                "module": func.__module__,
                "args_count": len(args),
                "kwargs_keys": list(kwargs.keys()),
            },
        )

        try:
            with perf_logger.measure_time(f"{func.__module__}.{func.__name__}"):
                result = func(*args, **kwargs)

            logger.debug(f"Exiting {func.__name__} successfully")
            return result

        except Exception as e:
            logger.error(
                f"Error in {func.__name__}: {e}",
                exc_info=True,
                extra={
                    "function": func.__name__,
                    "module": func.__module__,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
            )
            raise

    return wrapper


# Global logger instances
performance_logger = PerformanceLogger()
security_logger = SecurityLogger()
business_logger = BusinessLogger()
database_logger = DatabaseQueryLogger()


# Export commonly used loggers
__all__ = [
    "setup_enhanced_logging",
    "log_function_call",
    "performance_logger",
    "security_logger",
    "business_logger",
    "database_logger",
    "StructuredFormatter",
    "SecuritySensitiveFilter",
    "PerformanceLogger",
    "SecurityLogger",
    "BusinessLogger",
    "DatabaseQueryLogger",
]
