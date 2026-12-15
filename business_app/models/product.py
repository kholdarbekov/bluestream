from decimal import Decimal
from typing import Optional
from sqlalchemy import (
    CheckConstraint,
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
    Index,
    Numeric,
)
from sqlalchemy import event
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import relationship
from business_app import db
from business_app.utils.constants import PriceRuleType
from shared.enums import MarkingCodeStatus, ProductCategoryKind
from shared.settings import get_setting
from business_app.models import TimestampMixin
from business_app.models.translatable import TranslatableMixin, translatable
import enum
import sqlalchemy as sa


class ProductCategoryEnum(enum.Enum):
    DRINKING_WATER = "drinking_water"
    SPARKLING_WATER = "sparkling_water"
    FLAVORED_WATER = "flavored_water"
    ALKALINE_WATER = "alkaline_water"
    DISTILLED_WATER = "distilled_water"
    SPRING_WATER = "spring_water"


class ProductSizeEnum(enum.Enum):
    SIZE_5L = "5L"
    SIZE_10L = "10L"
    SIZE_19L = "19L"


@translatable("name", "description")
class ProductCategory(db.Model, TimestampMixin, TranslatableMixin):
    __tablename__ = "product_categories"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('" + "', '".join(k.value for k in ProductCategoryKind) + "')",
            name="ck_product_categories_kind",
        ),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)  # Default/fallback name (Uzbek)
    description = Column(Text, nullable=True)  # Default/fallback description (Uzbek)
    is_active = Column(Boolean, default=True)
    sort_order = Column(Integer, default=0)
    icon_url = Column(String(255), nullable=True)
    # What this category sells (ProductCategoryKind); the CHECK on its values is `ck_product_categories_kind`.
    kind = Column(
        String(20),
        nullable=False,
        default=ProductCategoryKind.WATER.value,
        server_default=ProductCategoryKind.WATER.value,
    )

    def to_dict(self, language=None, include_all_translations=False):
        """Convert to dictionary with multilingual support"""
        return self.to_dict_multilingual(language, include_all_translations)


@translatable("name", "description", "short_description", "ingredients", "meta_title", "meta_description")
class Product(db.Model, TimestampMixin, TranslatableMixin):
    __tablename__ = "products"
    __table_args__ = (
        Index("idx_products_active_category", "is_active", "category_id"),
        Index("idx_products_active_featured", "is_active", "is_featured"),
        Index("idx_products_active_base_price", "is_active", "base_price"),
        Index("idx_products_slug", "slug"),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)  # Default/fallback name (Uzbek)
    description = Column(Text, nullable=True)  # Default/fallback description (Uzbek)
    short_description = Column(String(500), nullable=True)  # Default/fallback short description (Uzbek)
    sku = Column(String(100), nullable=True)

    # Pricing
    base_price = Column(Numeric(precision=10, scale=2), nullable=False)
    discount_price = Column(Numeric(precision=10, scale=2), nullable=True)

    # Product details
    category_id = Column(Integer, ForeignKey("product_categories.id"), nullable=False)
    # Nullable: an accessory (pump, handle) has no bottle size.
    size = Column(
        Enum(ProductSizeEnum, name="product_size_enum", values_callable=lambda x: [e.value for e in x]), nullable=True
    )
    volume = Column(Float, nullable=True)
    volume_unit = Column(String(10), default="L")
    weight = Column(Float, nullable=True)
    weight_unit = Column(String(10), default="kg")
    is_active = Column(Boolean, default=True)
    is_featured = Column(Boolean, default=False)
    requires_prescription = Column(Boolean, default=False)

    # Inventory
    track_inventory = Column(Boolean, default=True)
    stock_quantity = Column(Integer, default=0)
    min_stock_level = Column(Integer, default=0)
    # A new product's full stock level, the reorder suggestion's target: the setting PRODUCT_DEFAULT_MAX_STOCK_LEVEL.
    max_stock_level = Column(Integer, default=lambda: get_setting("PRODUCT_DEFAULT_MAX_STOCK_LEVEL"))
    is_tryout_eligible = Column(Boolean, nullable=False, default=True, index=True)
    tracks_returnable_bottles = Column(Boolean, nullable=False, default=False, index=True)
    returnable_bottles_per_unit = Column(Numeric(precision=12, scale=2), nullable=False, default=Decimal("0.00"))
    # D22: the admin-chosen list of SKUs a sales agent counts at a visit.
    # Read by ReplenishmentService.stock_check_products(); toggled on the admin
    # Products page. server_default so the backfill on the existing rows is false.
    in_sales_stock_check = Column(Boolean, nullable=False, default=False, server_default=sa.false(), index=True)
    # Counted on the driver's bottle trip as a one-way unit (loaded, delivered, returned) with no return leg.
    # Admin Products page toggle; refused for a returnable bottle (TRIP_UNIT_ON_RETURNABLE).
    counted_on_bottle_trip = Column(Boolean, nullable=False, default=False, server_default=sa.false())
    # Shelf life reported to the Tax Committee. NULL (what the admin Products page creates) follows the setting at
    # utilisation time; a row made elsewhere stores the setting's value when it is created.
    expire_days = Column(Integer, nullable=True, default=lambda: get_setting("TAX_COMMITTEE_DEFAULT_EXPIRE_DAYS"))
    # Sold for cash only (no card rail, no subscription). Never published on customer payloads.
    cash_only = Column(Boolean, nullable=False, default=False, server_default=sa.false())
    # Offered as an add-on at checkout. Never published on customer payloads.
    suggest_at_checkout = Column(Boolean, nullable=False, default=False, server_default=sa.false())
    # Per-product purchase minimum (cart/order rule). Distinct from PriceRule.min_quantity,
    # which is for bulk-discount tiers, and from min_stock_level, which is a restock threshold.
    min_order_quantity = Column(Integer, nullable=False, default=1, server_default="1")

    # Media and content
    images = Column(JSON, default=[])

    # Content
    nutrition_facts = Column(JSON, default={})
    ingredients = Column(Text, nullable=True)  # Default/fallback ingredients (Uzbek)
    barcode = Column(String(100), nullable=True)

    # SEO and metadata
    slug = Column(String(255), nullable=True)
    meta_title = Column(String(200), nullable=True)  # Default/fallback meta title (Uzbek)
    meta_description = Column(Text, nullable=True)  # Default/fallback meta description (Uzbek)

    # Relationships
    category = relationship("ProductCategory", backref="products")
    fiscal_profile = relationship(
        "ProductFiscalProfile",
        back_populates="product",
        uselist=False,
        cascade="all, delete-orphan",
    )
    marking_codes = relationship(
        "ProductMarkingCode",
        back_populates="product",
        cascade="all, delete-orphan",
    )

    @property
    def fiscalization_enabled(self) -> bool:
        return bool(self.fiscal_profile and self.fiscal_profile.fiscalization_enabled)

    @hybrid_property
    def is_accessory(self) -> bool:
        """SSOT: does this product sit in an accessory-kind category (pump, handle)? SQL twin: the same name."""
        return self.category is not None and self.category.kind == ProductCategoryKind.ACCESSORY.value

    @is_accessory.expression
    def is_accessory(cls):
        return sa.exists().where(
            ProductCategory.id == cls.category_id, ProductCategory.kind == ProductCategoryKind.ACCESSORY.value
        )

    @hybrid_property
    def price_change_eligible(self) -> bool:
        """SSOT: a scheduled price increase applies to water only, never to an accessory."""
        return not self.is_accessory

    @price_change_eligible.expression
    def price_change_eligible(cls):
        return sa.not_(cls.is_accessory)

    @hybrid_property
    def is_subscribable(self) -> bool:
        """A subscription delivers water on a card or cash rail: not an accessory, not a cash-only product. SQL twin:
        the same name (the admin Subscriptions picker's `subscribable=true` filter)."""
        return not self.is_accessory and not self.cash_only

    @is_subscribable.expression
    def is_subscribable(cls):
        return sa.and_(sa.not_(cls.is_accessory), cls.cash_only.is_(False))

    @property
    def tryout_eligible(self) -> bool:
        """The try-out flag, but never for an accessory."""
        return bool(self.is_tryout_eligible) and not self.is_accessory

    @property
    def click_receipt_risk(self) -> bool:
        """A product that can be paid by Click yet has no fiscal receipt: neither cash-only nor fiscalized."""
        return not self.cash_only and not self.fiscalization_enabled

    @property
    def is_returnable_bottle(self) -> bool:
        """SSOT: does a unit of this product leave a returnable bottle behind?

        BOTH columns have to agree, and that is the whole point. They are two
        halves of one fact written by two independent `if "..." in data` blocks
        in the admin update route, so every incoherent combination is reachable
        state — and before this predicate existed, different surfaces resolved
        those combinations differently:

          * `tracks=True, per_unit=0`  — the delivery path multiplied by zero and
            booked nothing, while anything testing the flag alone (try-out
            eligibility, the admin picker) rendered the product as returnable.
          * `tracks=False, per_unit>0` — `OrderEditService._cascade_bottle` keyed
            on the NUMBER alone, so a product switched off via the flag kept
            writing ADMIN_ADJUSTMENT ledger rows on every post-delivery edit.

        Reading both means "switch it off" works from either column and cannot
        leave a live number behind the off switch.

        Deliberately NOT derived from `size`. The public JSON-LD used to answer
        this question with `size == "19L"`, which silently disagreed with the
        ledger the moment a SKU was flagged otherwise. Size is a physical fact
        about the container; returnability is an operational policy about the
        swap pool. They correlate today (only the 18.9 L SKU circulates) and
        they are still not the same question.
        """
        return bool(self.tracks_returnable_bottles) and (self.returnable_bottles_per_unit or 0) > 0

    @classmethod
    def returnable_bottle_clause(cls):
        """SQL twin of `is_returnable_bottle`: both columns agree."""
        return sa.and_(cls.tracks_returnable_bottles.is_(True), cls.returnable_bottles_per_unit > 0)

    @property
    def is_trip_one_way_unit(self) -> bool:
        """SSOT: is this product counted on the bottle trip as a one-way unit (no bottle comes back)?

        A returnable bottle is never one: it travels on the 18.9 L bottle tallies. SQL twin:
        `trip_one_way_unit_clause()`.
        """
        return bool(self.counted_on_bottle_trip) and not self.is_returnable_bottle

    @classmethod
    def trip_one_way_unit_clause(cls):
        """SQL twin of `is_trip_one_way_unit` (NULL-safe on the setting, like `is_returnable_bottle`)."""
        return sa.and_(cls.counted_on_bottle_trip.is_(True), sa.not_(cls.returnable_bottle_clause()))

    @property
    def driver_trip_line_kind(self) -> Optional[str]:
        """SSOT: which kind of line carries this product on the driver's trip: "returnable" (the bottle columns),
        "one_way" (a one-way unit line), or None (not on the trip).

        `ProductService.check_product_save` blocks a save that changes it while any trip is open.
        """
        if self.is_returnable_bottle:
            return "returnable"
        if self.is_trip_one_way_unit:
            return "one_way"
        return None

    @property
    def is_on_driver_trip(self) -> bool:
        """SSOT: is this product counted on the driver's trip at all, as the returnable line or a one-way line?

        Published to the admin as `on_driver_trip`.
        """
        return self.driver_trip_line_kind is not None

    @property
    def on_driver_trip_locked(self) -> Optional[str]:
        """Why the admin cannot take this product off the trip, or None: a returnable bottle is always on it."""
        return "returnable" if self.is_returnable_bottle else None

    def returnable_bottles_for(self, quantity) -> Decimal:
        """How many returnable bottles `quantity` units of this product represent.

        The single conversion from an order/try-out line to a bottle count.
        Returns an exact ``Decimal`` — `returnable_bottles_per_unit` is
        ``Numeric(12, 2)`` and the ledger stores Decimals, so a float here would
        reintroduce rounding at the one place the balance must be exact.
        """
        if not self.is_returnable_bottle:
            return Decimal("0.00")
        return Decimal(str(self.returnable_bottles_per_unit or 0)) * Decimal(str(quantity or 0))

    @property
    def requires_marking_codes(self) -> bool:
        return bool(self.fiscal_profile and self.fiscal_profile.requires_marking_codes)

    @property
    def spic(self):
        return self.fiscal_profile.spic if self.fiscal_profile else None

    @property
    def package_code(self):
        return self.fiscal_profile.package_code if self.fiscal_profile else None

    @property
    def units(self):
        return self.fiscal_profile.units if self.fiscal_profile else None

    @property
    def vat_percent(self):
        return self.fiscal_profile.vat_percent if self.fiscal_profile else None

    @property
    def charges_discount_price(self) -> bool:
        """THE rule "a discount price is charged": the charge (`calculate_price`) and the price change's scheduling and
        switch (a new base price would not move what such a product costs) all read it, never a copy of it."""
        return bool(self.discount_price)

    def calculate_price(self, user=None, quantity=1):
        """Calculate dynamic price based on user and quantity"""
        final_price = self.discount_price if self.charges_discount_price else self.base_price
        return max(final_price, 0)

    @property
    def catalogue_unit_price(self) -> Decimal:
        """The live catalogue price of ONE unit: what an empty contract price falls back to on
        admin screens (spec 2026-10-09 §3.1). Same expression an order is charged with."""
        return Decimal(str(self.calculate_price(quantity=1)))

    def localized_name(self, language: Optional[str] = None) -> str:
        """THE rule for a product's name in `language` (None: the request's language): its translation, else the
        column. The estimate lines, the add-on, customer notices, the order-edited notice, order lines'
        `product_display_name`, reorder reminders, offer facts and the reward editor read it; no other
        `get_translated("name", ...) or name` copy is written (owner-decisions O21d)."""
        return self.get_translated("name", language) or self.name

    def to_dict_multilingual(self, language=None, include_all_translations=False):
        """Every column, minus the staff-only ones: no product dict built from this can leak them."""
        result = super().to_dict_multilingual(language, include_all_translations)
        for hidden in _STAFF_ONLY_COLUMNS:
            result.pop(hidden, None)
        return result

    def to_dict(self, user=None, quantity=1, language=None, include_all_translations=False):
        """Convert to dictionary with multilingual support"""
        result = self.to_dict_multilingual(language, include_all_translations)

        # Add product-specific fields
        result.update(
            {
                "base_price": float(self.base_price) if self.base_price else 0,
                "current_price": float(self.calculate_price(user, quantity)),
                "discount_price": float(self.discount_price) if self.discount_price else None,
                "category": self.category.to_dict(language) if self.category else None,
                "size": self.size.value if self.size else None,
                "volume": float(self.volume) if self.volume else None,
                "weight": float(self.weight) if self.weight else None,
                "images": self.images or [],
                "nutrition_facts": self.nutrition_facts or {},
                "is_tryout_eligible": bool(self.tryout_eligible),
                "tracks_returnable_bottles": bool(self.tracks_returnable_bottles),
                "returnable_bottles_per_unit": float(self.returnable_bottles_per_unit or 0),
                "is_returnable_bottle": self.is_returnable_bottle,
                "in_sales_stock_check": bool(self.in_sales_stock_check),
                "expire_days": self.expire_days,
                "min_order_quantity": int(self.min_order_quantity or 1),
                "fiscal_profile": self.fiscal_profile.to_dict() if self.fiscal_profile else None,
                "stock_caps_purchase": self.stock_caps_purchase(),
            }
        )
        # An accessory's stored `stock_quantity` is a projection that still counts the units on open orders; a
        # customer is shown what is left to sell (spec 2026-11-18 §6.20).
        from business_app.services.stock_ownership import customer_stock_quantity, is_van_stock_owned

        if is_van_stock_owned(self):
            result["stock_quantity"] = customer_stock_quantity(self)

        return result

    def stock_caps_purchase(self) -> bool:
        """Whether the published stock number (`to_dict()["stock_quantity"]`) limits what a customer may put in a
        cart: exactly when `stock_ownership.customer_stock_quantity` publishes one.

        Always for an accessory (what is left to sell caps it). False for a marking-code product: its stock is the
        code pool, which constrains only orders that will draw a code, and the page does not know the payment rail.
        Otherwise while the stock is tracked. Read by the product page's stepper from `to_dict()`.
        """
        from business_app.services.stock_ownership import stock_owner

        owner = stock_owner(self)
        return owner == "van_stock" or (owner == "manual" and bool(self.track_inventory))


# Columns `to_dict_multilingual` would publish that no customer payload may carry: the cash-only and add-on settings,
# "Alert at" and "Stock up to", for water too (spec 2026-11-18 §6.6, §6.28; owner-decisions O17).
# `serialize_product_admin` publishes them to staff.
_STAFF_ONLY_COLUMNS = ("cash_only", "suggest_at_checkout", "min_stock_level", "max_stock_level")

# The fields `Product.driver_trip_line_kind` is derived from.
_DRIVER_TRIP_LINE_FIELDS = ("counted_on_bottle_trip", "tracks_returnable_bottles", "returnable_bottles_per_unit")


@event.listens_for(Product, "load")
def _snapshot_driver_trip_line_kind_at_load(target, context):
    """Remember the product's trip line kind as read from the database.

    `ProductService.check_product_save` compares against it, not the attribute history: the admin update route
    assigns the returnability fields before `set_translations` queries, and that autoflush resets their history.
    Skipped when a field is deferred, so a `load_only` query never lazy-loads inside the load.
    """
    if sa_inspect(target).unloaded.intersection(_DRIVER_TRIP_LINE_FIELDS):
        return
    target._driver_trip_line_kind_at_load = target.driver_trip_line_kind


@event.listens_for(Product, "refresh")
def _snapshot_driver_trip_line_kind_at_refresh(target, context, attrs):
    """The same snapshot for a product the session holds but never loaded (created, then expired by a commit).

    Taken only when absent, only once the three fields are loaded (a partial refresh never loads more) and only while
    none of them has a pending change, so a refresh that follows the route's own assignments can never record the
    state the save is establishing. "Only when absent" means a long-lived session that commits and saves the same
    instance again compares with the first snapshot; every admin route uses a per-request session.
    """
    if hasattr(target, "_driver_trip_line_kind_at_load"):
        return
    state = sa_inspect(target)
    if state.unloaded.intersection(_DRIVER_TRIP_LINE_FIELDS):
        return
    if any(getattr(state.attrs, name).history.has_changes() for name in _DRIVER_TRIP_LINE_FIELDS):
        return
    target._driver_trip_line_kind_at_load = target.driver_trip_line_kind


class ProductOfferDismissal(db.Model):
    """A customer's "no thanks" to a suggested add-on, so it is not offered again."""

    __tablename__ = "product_offer_dismissals"
    __table_args__ = (sa.UniqueConstraint("user_id", "product_id", name="uq_product_offer_dismissals_user_product"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    dismissed_at = Column(DateTime(timezone=True), nullable=False, server_default=sa.func.now())


class ProductFiscalProfile(db.Model, TimestampMixin):
    __tablename__ = "product_fiscal_profiles"
    __table_args__ = (
        Index("idx_product_fiscal_profiles_enabled", "fiscalization_enabled"),
        Index("idx_product_fiscal_profiles_marking_required", "requires_marking_codes"),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, unique=True, index=True)
    spic = Column(String(100), nullable=True)
    package_code = Column(String(100), nullable=True)
    units = Column(String(50), nullable=True)
    vat_percent = Column(Numeric(precision=5, scale=2), nullable=False, default=Decimal("0.00"))
    fiscalization_enabled = Column(Boolean, nullable=False, default=False)
    requires_marking_codes = Column(Boolean, nullable=False, default=False)
    extra_data = Column(JSON, nullable=False, default=dict)

    # Per-product overrides for marking-code task tuning. Each NULL means
    # "fall back to the global MarkingCodeTaskConfig value".
    override_target_min = Column(Integer, nullable=True)
    override_target_max = Column(Integer, nullable=True)
    override_trend_window_days = Column(Integer, nullable=True)
    override_runway_days = Column(Integer, nullable=True)
    override_safety_multiplier = Column(Numeric(precision=5, scale=2), nullable=True)
    override_low_water_ratio = Column(Numeric(precision=4, scale=3), nullable=True)
    override_asl_belgisi_utilisation_api_chunk_size = Column(Integer, nullable=True)

    product = relationship("Product", back_populates="fiscal_profile")

    def to_dict(self):
        return {
            "id": self.id,
            "product_id": self.product_id,
            "spic": self.spic,
            "package_code": self.package_code,
            "units": self.units,
            "vat_percent": float(self.vat_percent or 0),
            "fiscalization_enabled": bool(self.fiscalization_enabled),
            "requires_marking_codes": bool(self.requires_marking_codes),
            "extra_data": self.extra_data or {},
            "override_target_min": self.override_target_min,
            "override_target_max": self.override_target_max,
            "override_trend_window_days": self.override_trend_window_days,
            "override_runway_days": self.override_runway_days,
            "override_safety_multiplier": (
                float(self.override_safety_multiplier) if self.override_safety_multiplier is not None else None
            ),
            "override_low_water_ratio": (
                float(self.override_low_water_ratio) if self.override_low_water_ratio is not None else None
            ),
            "override_asl_belgisi_utilisation_api_chunk_size": (self.override_asl_belgisi_utilisation_api_chunk_size),
        }


class ProductMarkingCode(db.Model, TimestampMixin):
    __tablename__ = "product_marking_codes"
    __table_args__ = (
        Index("idx_product_marking_codes_product_status", "product_id", "status"),
        Index("idx_product_marking_codes_status_created", "status", "created_at"),
        Index(
            "idx_pmc_product_status_preutil",
            "product_id",
            "status",
            "tax_committee_utilised_at",
        ),
    )

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True)
    code = Column(String(255), nullable=False, unique=True, index=True)
    status = Column(
        Enum(
            MarkingCodeStatus,
            name="product_marking_code_status",
            values_callable=lambda x: [e.value for e in x],
        ),
        nullable=False,
        default=MarkingCodeStatus.AVAILABLE,
        index=True,
    )
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    reserved_at = Column(DateTime(timezone=True), nullable=True)
    used_at = Column(DateTime(timezone=True), nullable=True)
    archived_at = Column(DateTime(timezone=True), nullable=True)
    # NULL → not yet registered with the Tax Committee. NOT NULL → pre-utilised
    # by the proactive daily Celery task, allocation skips the synchronous TC call.
    tax_committee_utilised_at = Column(DateTime(timezone=True), nullable=True, index=True)
    notes = Column(Text, nullable=True)
    extra_data = Column(JSON, nullable=False, default=dict)

    product = relationship("Product", back_populates="marking_codes")
    order = relationship("Order", foreign_keys=[order_id], backref="marking_codes")
    created_by_user = relationship("User", foreign_keys=[created_by_user_id])
    allocation_events = relationship(
        "OrderItemMarkingCodeAllocation",
        back_populates="marking_code",
        cascade="all, delete-orphan",
    )

    def to_dict(self):
        return {
            "id": self.id,
            "product_id": self.product_id,
            "code": self.code,
            "status": self.status.value if hasattr(self.status, "value") else self.status,
            "created_by_user_id": self.created_by_user_id,
            "reserved_at": self.reserved_at.isoformat() if self.reserved_at else None,
            "used_at": self.used_at.isoformat() if self.used_at else None,
            "archived_at": self.archived_at.isoformat() if self.archived_at else None,
            "tax_committee_utilised_at": (
                self.tax_committee_utilised_at.isoformat() if self.tax_committee_utilised_at else None
            ),
            "order_id": self.order_id,
            "notes": self.notes,
            "extra_data": self.extra_data or {},
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


@translatable("name", "description")
class PriceRule(db.Model, TimestampMixin, TranslatableMixin):
    __tablename__ = "price_rules"

    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    rule_type = Column(Enum(PriceRuleType, name="price_rule_type"), nullable=False)
    name = Column(String(100), nullable=False)  # Default/fallback name (Uzbek)
    description = Column(Text, nullable=True)  # Default/fallback description (Uzbek)

    # Rule conditions
    min_quantity = Column(Integer, default=1)
    max_quantity = Column(Integer, nullable=True)
    min_order_value = Column(Numeric(precision=10, scale=2), nullable=True)
    customer_type = Column(String(50), nullable=True)  # vip, regular, etc.

    # Discount details
    discount_type = Column(String(20), default="percentage")  # percentage or fixed
    discount_value = Column(Numeric(precision=10, scale=2), nullable=False)

    # Validity
    is_active = Column(Boolean, default=True)
    valid_from = Column(DateTime(timezone=True), nullable=True)
    valid_until = Column(DateTime(timezone=True), nullable=True)

    # Relationship removed - Product model doesn't have price_rules relationship
    # product = relationship('Product', back_populates='price_rules')
