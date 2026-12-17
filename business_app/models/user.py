import re
from typing import Optional
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    Integer,
    String,
    Float,
    Boolean,
    DateTime,
    Text,
    ForeignKey,
    Enum,
    JSON,
)
from sqlalchemy.orm import relationship
from business_app import db
from business_app.models import TimestampMixin
from shared.enums import UserRole, UserStatus, UserGender, UserType
from business_app.utils.user_types import is_entity_user_type, normalize_user_type
from business_app.utils.address_helpers import address_display_label
from shared.enums import EntitySubtype
from shared.constants import DISPLAY_TIMEZONE
from shared.validators import is_deliverable_email, validate_email, sanitize_user_input, validate_uzbekistan_phone
from shared.user_names import greeting_name as _greeting_name, joined_name


class User(db.Model, TimestampMixin):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    first_name = Column(String(100), nullable=True)
    last_name = Column(String(100), nullable=True)
    email = Column(String(255), unique=True, nullable=True, index=True)
    phone = Column(
        String(20), unique=True, nullable=True, index=True
    )  # Nullable for telegram registration, required before ordering
    password_hash = Column(String(255), nullable=False)
    # When the person last chose their website password (register, reset, change); NULL while the stored password is
    # one we made up (a bot signup's placeholder, the random secret of an admin-, agent- or staff-created account).
    # auth_service.has_website_password reads it. AuthService._set_chosen_password stamps it, and only it; the
    # cross_platform_sync_service merges copy it along with the password it dates (the migration backfilled it once).
    password_set_at = Column(DateTime(timezone=True), nullable=True)
    date_of_birth = Column(DateTime(timezone=True), nullable=True)
    gender = Column(
        Enum(UserGender, name="user_gender", values_callable=lambda x: [e.value for e in x]),
        default=UserGender.UNKNOWN,
        index=True,
    )
    role = Column(
        Enum(UserRole, name="user_role", values_callable=lambda x: [e.value for e in x]),
        default=UserRole.CUSTOMER,
        index=True,
    )
    status = Column(
        Enum(UserStatus, name="user_status", values_callable=lambda x: [e.value for e in x]),
        default=UserStatus.ACTIVE,
        index=True,
    )
    is_verified = Column(Boolean, default=False, index=True)
    is_premium = Column(Boolean, default=False)
    # When True, this user bypasses the active-COD-debt cap enforced in
    # CashCollectionService.is_customer_cod_restricted(). Reserved for trusted
    # customers (close partners) granted a permanent exemption by an admin.
    cod_debt_check_exempt = Column(Boolean, default=False, nullable=False, server_default="false")
    preferred_language = Column(String(5), default="en")
    preferred_currency = Column(String(3), default="UZS")
    timezone = Column(String(50), default=DISPLAY_TIMEZONE)

    # Notification preferences
    email_notifications = Column(Boolean, default=True)
    sms_notifications = Column(Boolean, default=True)
    push_notifications = Column(Boolean, default=True)

    # actor classification + legal entity metadata
    user_type = Column(
        Enum(UserType, name="user_type", values_callable=lambda x: [e.value for e in x]),
        nullable=False,
        default=UserType.INDIVIDUAL,
        server_default=UserType.INDIVIDUAL.value,
        index=True,
    )
    company_name = Column(String(200), nullable=True)
    tax_id = Column(String(50), nullable=True)
    # Subtype for entity users: distinguishes real workplaces (prepaid bottle ledger)
    # from grocery stores (cash on/after delivery, money-only ledger).
    # NULL until admin assigns one. Required for new entity users; legacy entities
    # are blocked from placing orders until admin assigns a subtype.
    entity_subtype = Column(
        Enum(EntitySubtype, name="entity_subtype", values_callable=lambda x: [e.value for e in x]),
        nullable=True,
        index=True,
    )

    last_login = Column(DateTime(timezone=True), nullable=True)
    failed_login_attempts = Column(Integer, default=0)
    account_locked_until = Column(DateTime(timezone=True), nullable=True)
    password_reset_token = Column(String(255), nullable=True)
    password_reset_expires = Column(DateTime(timezone=True), nullable=True)
    email_verification_token = Column(String(255), nullable=True)
    email_verified_at = Column(DateTime(timezone=True), nullable=True)
    phone_verified_at = Column(DateTime(timezone=True), nullable=True)
    # created_at and updated_at provided by TimestampMixin (timezone-aware)
    registration_source = Column(String(50), default="web", index=True)
    registration_method = Column(String(20), default="email", index=True)  # 'email', 'phone', 'telegram'

    # Referral (loyalty SSOT): the user's own shareable code, and who referred them.
    referral_code = Column(String(20), unique=True, nullable=True, index=True)
    referred_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    # Canonical-customer identity link (Phase 1, multi-phone customer linking):
    # points at the CanonicalCustomer this User account is grouped under, if any.
    canonical_customer_id = Column(
        Integer,
        ForeignKey("canonical_customers.id", name="fk_users_canonical_customer_id"),
        nullable=True,
        index=True,
    )

    # Telegram/Bot-specific fields
    telegram_id = Column(String(50), unique=True, nullable=True, index=True)
    telegram_username = Column(String(255), nullable=True)
    is_bot_active = Column(Boolean, default=False, index=True)
    bot_state = Column(Text, nullable=True)  # JSON string for bot conversation state
    last_bot_interaction = Column(DateTime(timezone=True), nullable=True)
    # When Telegram last told us this customer blocked the bot (spec 2026-10-09 §7.2); NULL = not
    # known to be blocked. Written ONLY by TelegramReachabilityService, together with is_bot_active.
    telegram_blocked_at = Column(DateTime(timezone=True), nullable=True)

    # Staff bot fields
    staff_roles = Column(JSON, default=list)  # e.g. ["delivery_driver", "operator"]
    staff_bot_state = Column(JSON, default=dict)  # Conversation state for staff bot (separate from customer bot_state)

    # Cart
    cart = relationship("Cart", back_populates="user", uselist=False)

    # Relationships
    addresses = relationship("UserAddress", back_populates="user", cascade="all, delete-orphan")
    orders = relationship("Order", foreign_keys="Order.user_id", back_populates="user")
    subscriptions = relationship("Subscription", back_populates="user")
    payments = relationship(
        "Payment",
        foreign_keys="Payment.user_id",
        back_populates="user",
    )
    loyalty_transactions = relationship("LoyaltyTransaction", back_populates="user")
    reviews = relationship("Review", back_populates="user")
    notifications = relationship("Notification", back_populates="user")
    deliveries = relationship("Delivery", foreign_keys="Delivery.delivery_person_id", back_populates="delivery_person")

    @property
    def full_name(self) -> str:
        """First and last name, the missing parts dropped (`shared.user_names.joined_name`)."""
        return joined_name(self.first_name, self.last_name)

    @property
    def person_label(self) -> str:
        """How staff screens and staff messages name this person: the full name, else the phone, else `#<id>`; never
        blank. Never in a text a customer reads (those use `greeting_name`)."""
        return self.full_name or self.phone or f"#{self.id}"

    @property
    def greeting_name(self) -> Optional[str]:
        """The name to greet with, or None (`shared.user_names.greeting_name`)."""
        return _greeting_name(
            first_name=self.first_name,
            full_name=self.full_name,
            company_name=self.company_name,
            is_entity=bool(self.is_entity_user),
        )

    @property
    def contact_email(self) -> Optional[str]:
        """The email to show a person: None for a missing one or a sign-up placeholder."""
        return self.email if is_deliverable_email(self.email) else None

    @property
    def email_verified(self) -> bool:
        """Check if email is verified"""
        return self.email_verified_at is not None

    @property
    def phone_verified(self) -> bool:
        """Check if phone is verified"""
        return self.phone_verified_at is not None

    @property
    def is_admin(self) -> bool:
        """Check if user has admin role"""
        return self.role == UserRole.ADMIN if isinstance(self.role, UserRole) else self.role == UserRole.ADMIN.value

    @property
    def normalized_user_type(self) -> str:
        """Get canonical user type with fallback for partially-migrated objects/tests."""
        return normalize_user_type(self.user_type, role=self.role, staff_roles=self.staff_roles)

    @property
    def is_entity_user(self) -> bool:
        return is_entity_user_type(self.user_type, role=self.role, staff_roles=self.staff_roles)

    @property
    def normalized_entity_subtype(self):
        """Return the EntitySubtype enum (or None) without coercing partial mock objects."""
        value = self.entity_subtype
        if value is None:
            return None
        if isinstance(value, EntitySubtype):
            return value
        try:
            return EntitySubtype(value)
        except ValueError:
            return None

    @property
    def is_grocery_store(self) -> bool:
        return self.is_entity_user and self.normalized_entity_subtype == EntitySubtype.GROCERY_STORE

    @property
    def is_workplace_entity(self) -> bool:
        return self.is_entity_user and self.normalized_entity_subtype == EntitySubtype.WORKPLACE

    def validate_user_data(self):
        """Validate all user data before saving"""
        errors = []

        # Validate email (shared validator)
        is_valid, message = validate_email(self.email)
        if not is_valid:
            errors.append(f"Email: {message}")

        # Validate phone if provided (shared Uzbekistan validator)
        if self.phone:
            is_valid, message, normalized = validate_uzbekistan_phone(self.phone)
            if not is_valid:
                errors.append(f"Phone: {message}")
            elif normalized:
                self.phone = normalized

        # Validate role
        if self.role and not isinstance(self.role, UserRole):
            try:
                self.role = UserRole(self.role) if isinstance(self.role, str) else self.role
            except ValueError:
                valid_roles = [r.value for r in UserRole]
                errors.append(f"Role must be one of: {', '.join(valid_roles)}")

        # Validate status
        if self.status and not isinstance(self.status, UserStatus):
            try:
                self.status = UserStatus(self.status) if isinstance(self.status, str) else self.status
            except ValueError:
                valid_statuses = [s.value for s in UserStatus]
                errors.append(f"Status must be one of: {', '.join(valid_statuses)}")

        # Validate user type
        if self.user_type and not isinstance(self.user_type, UserType):
            try:
                self.user_type = UserType(self.user_type) if isinstance(self.user_type, str) else self.user_type
            except ValueError:
                valid_user_types = [u.value for u in UserType]
                errors.append(f"User type must be one of: {', '.join(valid_user_types)}")

        # Validate entity subtype: must be a valid value if set, and may only
        # be set when user_type == ENTITY.
        if self.entity_subtype is not None and not isinstance(self.entity_subtype, EntitySubtype):
            try:
                self.entity_subtype = (
                    EntitySubtype(self.entity_subtype) if isinstance(self.entity_subtype, str) else self.entity_subtype
                )
            except ValueError:
                valid_subtypes = [s.value for s in EntitySubtype]
                errors.append(f"Entity subtype must be one of: {', '.join(valid_subtypes)}")
        if self.entity_subtype is not None:
            normalized_user_type = self.user_type.value if isinstance(self.user_type, UserType) else self.user_type
            if normalized_user_type != UserType.ENTITY.value:
                errors.append("Entity subtype may only be set when user_type is 'entity'")

        # Validate names if provided (shared sanitizer)
        if self.first_name:
            sanitized = sanitize_user_input(self.first_name)
            if not sanitized or len(sanitized) > 100:
                errors.append("First name contains invalid characters or is too long")
            else:
                self.first_name = sanitized

        if self.last_name:
            sanitized = sanitize_user_input(self.last_name)
            if not sanitized or len(sanitized) > 100:
                errors.append("Last name contains invalid characters or is too long")
            else:
                self.last_name = sanitized

        # Validate telegram_id if provided
        if self.telegram_id:
            if not self.telegram_id.isdigit() or len(self.telegram_id) < 5 or len(self.telegram_id) > 15:
                errors.append("Telegram ID must be a numeric string between 5-15 characters")

        # Validate business fields if provided (shared sanitizer)
        if self.company_name:
            sanitized = sanitize_user_input(self.company_name)
            if not sanitized or len(sanitized) > 200:
                errors.append("Company name contains invalid characters or is too long")
            else:
                self.company_name = sanitized

        if self.tax_id:
            if not re.match(r"^[A-Z0-9-]+$", self.tax_id) or len(self.tax_id) < 5 or len(self.tax_id) > 20:
                errors.append("Tax ID must contain only alphanumeric characters and dashes, 5-20 characters long")

        return errors

    def to_dict(self):
        from business_app.services.staff_service import StaffService  # lazy: staff_service imports this module

        return {
            "id": self.id,
            "phone": self.phone,
            "email": self.email,
            "first_name": self.first_name,
            "last_name": self.last_name,
            "full_name": self.full_name,
            "role": self.role.value if isinstance(self.role, UserRole) else self.role,
            "status": self.status.value if isinstance(self.status, UserStatus) else self.status,
            "is_verified": self.is_verified,
            "is_premium": self.is_premium,
            "preferred_language": self.preferred_language,
            "telegram_id": self.telegram_id,
            "registration_source": self.registration_source,
            "registration_method": self.registration_method,
            "user_type": self.normalized_user_type,
            "entity_subtype": (
                self.entity_subtype.value if isinstance(self.entity_subtype, EntitySubtype) else self.entity_subtype
            ),
            "company_name": self.company_name,
            "tax_id": self.tax_id,
            "telegram_username": self.telegram_username,
            "is_bot_active": self.is_bot_active,
            "bot_state": self.bot_state,
            "last_bot_interaction": self.last_bot_interaction.isoformat() if self.last_bot_interaction else None,
            "staff_roles": self.staff_roles or [],
            "is_staff": StaffService.is_staff(self),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class UserAddress(db.Model, TimestampMixin):
    __tablename__ = "addresses"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Canonical-customer identity link (Phase 1, multi-phone customer linking):
    # marks "same physical place" within one canonical customer's addresses.
    address_group_id = Column(
        Integer,
        ForeignKey("address_groups.id", name="fk_addresses_address_group_id"),
        nullable=True,
        index=True,
    )
    title = Column(String(100), nullable=True)
    full_address = Column(Text, nullable=False)
    street_address = Column(String(255), nullable=True)
    city = Column(String(100), nullable=True, default="Tashkent")
    district = Column(String(100), nullable=True)
    postal_code = Column(String(20), nullable=True)
    country = Column(String(100), nullable=True, default="Uzbekistan")
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    # the origin of the customer's 150 m move cap; written only by AddressPinService.apply_pin_change; never published
    move_anchor_latitude = Column(Float, nullable=True)
    move_anchor_longitude = Column(Float, nullable=True)
    move_anchor_at = Column(DateTime(timezone=True), nullable=True)
    is_default = Column(Boolean, default=False)
    is_business = Column(Boolean, default=False)
    delivery_instructions = Column(Text, nullable=True)
    landmark = Column(String(255), nullable=True)
    floor_number = Column(String(20), nullable=True)
    apartment_number = Column(String(20), nullable=True)

    user = relationship("User", back_populates="addresses")
    orders = relationship("Order", back_populates="delivery_address")

    @property
    def in_delivery_zone(self) -> bool:
        """May an order be placed to this address: THE order-address rule (`geo_validation.address_in_delivery_zone`,
        owner 2026-12-14), a placed pin inside the delivery polygon. Published by `to_dict()` so the bots and the JS
        grey an address out from the backend's answer and never re-derive it from the coordinates."""
        return address_in_delivery_zone(self)

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "full_address": self.full_address,
            "street_address": self.street_address,
            "city": self.city,
            "district": self.district,
            "postal_code": self.postal_code,
            "country": self.country,
            "latitude": float(self.latitude) if self.latitude else None,
            "longitude": float(self.longitude) if self.longitude else None,
            "is_default": self.is_default,
            "is_business": self.is_business,
            "delivery_instructions": self.delivery_instructions,
            "landmark": self.landmark,
            "floor_number": self.floor_number,
            "apartment_number": self.apartment_number,
            # The address as the customer names it (title, else street line): every client prints this.
            "display_label": address_display_label(self),
            # Whether an order may go to this address; every address picker greys out a False row (no client
            # re-derives it from latitude/longitude).
            "in_delivery_zone": self.in_delivery_zone,
        }


# SSOT backstop: never persist a coordinate outside TASHKENT_POLYGON. The rule
# and its listener wiring live in geo_validation (shared with Outlet); imported
# here at the call site because geo_validation must not import models.
# `address_in_delivery_zone` (the order-address rule `in_delivery_zone` answers) comes from the same module.
from business_app.utils.geo_validation import address_in_delivery_zone, register_delivery_zone_listeners  # noqa: E402

register_delivery_zone_listeners(UserAddress)


class UserSession(db.Model, TimestampMixin):
    """User session model for tracking authentication sessions"""

    __tablename__ = "user_sessions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_token = Column(String(255), unique=True, nullable=False, index=True)
    device_info = Column(String(255), nullable=True)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    is_active = Column(Boolean, default=True, index=True)
    last_activity = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    ended_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", backref="sessions")

    def is_expired(self):
        """Check if session is expired"""
        return datetime.now(timezone.utc) > self.expires_at

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "session_token": self.session_token,
            "device_info": self.device_info,
            "ip_address": self.ip_address,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "is_active": self.is_active,
            "last_activity": self.last_activity.isoformat() if self.last_activity else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
