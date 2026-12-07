"""
Product Serializers for the Water Business Platform using Pydantic v2
This file contains Pydantic models for product-related data serialization
"""

import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional, List
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator, ConfigDict
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import SQLAlchemyError
from business_app.models.product import Product
from business_app.serializers.types import MoneyFloat
from business_app.services.product_fiscal_service import ProductFiscalService
from business_app.services.stock_ownership import customer_stock_quantity, is_van_stock_owned, stock_status
from business_app.utils.exceptions import ValidationError

logger = logging.getLogger(__name__)


class ProductCategorySchema(BaseModel):
    """Product category schema"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    slug: Optional[str] = None
    icon_url: Optional[str] = None
    parent_id: Optional[int] = None


class ProductSpecificationsSchema(BaseModel):
    """Product specifications schema"""

    volume: Optional[float] = None
    volume_unit: Optional[str] = None
    weight: Optional[float] = None
    weight_unit: Optional[str] = None
    dimensions: Optional[Dict[str, Any]] = None
    material: Optional[str] = None
    color: Optional[str] = None
    brand: Optional[str] = None


class ProductPricingSchema(BaseModel):
    """Product pricing information"""

    base_price: MoneyFloat
    current_price: MoneyFloat
    discount_amount: MoneyFloat
    discount_percentage: float
    quantity: int = Field(default=1)
    total_price: MoneyFloat
    currency: str = Field(default="UZS")
    is_discounted: bool
    contract_price_at_checkout: bool = False


class ProductMediaSchema(BaseModel):
    """Product media information"""

    main_image: Optional[str] = None
    image_urls: List[str] = Field(default_factory=list)
    video_url: Optional[str] = None
    gallery_images: List[str] = Field(default_factory=list)


class ProductInventorySchema(BaseModel):
    """Product inventory information"""

    stock_quantity: Optional[int] = None
    track_inventory: bool = Field(default=True)
    is_low_stock: bool = Field(default=False)
    is_in_stock: bool = Field(default=True)
    restock_date: Optional[datetime] = None
    is_tryout_eligible: bool = Field(default=True)
    tracks_returnable_bottles: bool = Field(default=False)
    returnable_bottles_per_unit: float = Field(default=0.0)
    is_returnable_bottle: bool = Field(default=False)
    in_sales_stock_check: bool = Field(default=False)
    min_order_quantity: int = Field(default=1, ge=1)


class ProductRatingsSchema(BaseModel):
    """Product ratings information"""

    average_rating: float = Field(default=0.0)
    review_count: int = Field(default=0)
    rating_distribution: Dict[str, int] = Field(default_factory=dict)


class ProductFlagsSchema(BaseModel):
    """Product flags/status information"""

    is_active: bool = Field(default=True)
    is_featured: bool = Field(default=False)
    is_new: bool = Field(default=False)
    is_bestseller: bool = Field(default=False)
    is_organic: bool = Field(default=False)
    is_premium: bool = Field(default=False)


class ProductSalesSchema(BaseModel):
    """Product sales information"""

    total_sold: int = Field(default=0)
    view_count: int = Field(default=0)
    popularity_score: float = Field(default=0.0)


class ProductSeoSchema(BaseModel):
    """Product SEO information"""

    slug: Optional[str] = None
    meta_title: Optional[str] = None
    meta_description: Optional[str] = None
    keywords: List[str] = Field(default_factory=list)


class ProductDatesSchema(BaseModel):
    """Product date information"""

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    published_at: Optional[datetime] = None


class ProductUserDataSchema(BaseModel):
    """User-specific product data"""

    is_favorited: bool = Field(default=False)
    purchase_history: Dict[str, Any] = Field(default_factory=dict)
    personalized_price: bool = Field(default=False)
    recommended_quantity: int = Field(default=1)


class ProductDiscountSchema(BaseModel):
    """Product discount information"""

    type: str
    name: str
    description: Optional[str] = None
    discount_value: MoneyFloat
    discount_type: str
    conditions: Optional[str] = None


class ProductSchema(BaseModel):
    """Main product schema for API responses"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    sku: str
    barcode: Optional[str] = None
    category: Optional[ProductCategorySchema] = None
    pricing: ProductPricingSchema
    media: ProductMediaSchema
    specifications: ProductSpecificationsSchema
    inventory: ProductInventorySchema
    ratings: ProductRatingsSchema
    flags: ProductFlagsSchema
    sales: ProductSalesSchema
    seo: ProductSeoSchema
    dates: ProductDatesSchema
    user_data: Optional[ProductUserDataSchema] = None
    discounts: List[ProductDiscountSchema] = Field(default_factory=list)


class ProductListSchema(BaseModel):
    """Schema for product list responses"""

    products: List[ProductSchema]
    total: int
    page: int
    per_page: int
    pages: int


class ProductCategoryFullSchema(BaseModel):
    """Full product category schema with subcategories and products"""

    model_config = ConfigDict(from_attributes=True, alias_generator=to_camel)

    id: int
    name: str
    description: Optional[str] = None
    slug: Optional[str] = None
    icon_url: Optional[str] = None
    image_url: Optional[str] = None
    sort_order: int = Field(default=0)
    is_active: bool = Field(default=True)
    parent_id: Optional[int] = None
    level: int = Field(default=0)
    product_count: int = Field(default=0)
    created_at: Optional[datetime] = None
    subcategories: List["ProductCategoryFullSchema"] = Field(default_factory=list)
    products: Optional[List[ProductSchema]] = None


class ProductSearchMetadataSchema(BaseModel):
    """Product search metadata"""

    query: str
    total_results: int
    search_time: float
    suggestions: List[str] = Field(default_factory=list)
    did_you_mean: Optional[str] = None


class ProductSearchResultSchema(BaseModel):
    """Product search result schema"""

    products: List[ProductSchema] = Field(default_factory=list)
    categories: List[ProductCategoryFullSchema] = Field(default_factory=list)
    filters: Dict[str, Any] = Field(default_factory=dict)
    pagination: Dict[str, Any] = Field(default_factory=dict)
    search_metadata: ProductSearchMetadataSchema


class ProductComparisonAttributeSchema(BaseModel):
    """Product comparison attribute"""

    key: str
    name: str
    type: str  # currency, number, rating, text, boolean


class ProductComparisonSchema(BaseModel):
    """Product comparison schema"""

    products: List[ProductSchema]
    comparison_attributes: List[ProductComparisonAttributeSchema]
    best_value: Optional[int] = None  # Product ID with best value
    highest_rated: Optional[int] = None  # Product ID with highest rating


class ProductResponseSchema(BaseModel):
    """Standard product response schema"""

    success: bool
    message: str
    product: Optional[ProductSchema] = None
    errors: Optional[List[str]] = None


class ProductBulkUpdateRequest(BaseModel):
    """Bulk product update request schema"""

    product_ids: List[int] = Field(..., min_items=1, max_items=100)
    updates: Dict[str, Any] = Field(..., min_items=1)

    @field_validator("product_ids")
    @classmethod
    def validate_product_ids(cls, v):
        if len(v) != len(set(v)):
            raise ValueError("Product IDs must be unique")
        return v


# Export all schemas for easy importing
__all__ = [
    "ProductSchema",
    "ProductListSchema",
    "ProductCategorySchema",
    "ProductCategoryFullSchema",
    "ProductSearchResultSchema",
    "ProductComparisonSchema",
    "ProductResponseSchema",
    "ProductBulkUpdateRequest",
    "ProductPricingSchema",
    "ProductMediaSchema",
    "ProductSpecificationsSchema",
    "ProductInventorySchema",
    "ProductRatingsSchema",
    "ProductFlagsSchema",
    "ProductSalesSchema",
    "ProductSeoSchema",
]


def serialize_product(product: Product, language: str = "uz", user=None, quantity: int = 1) -> Dict[str, Any]:
    """
    Serialize a product object to dictionary using Pydantic

    Args:
        product: Product model instance
        language: Language code for localized content
        user: Current user for personalized data
        quantity: Quantity the card prices

    Returns:
        Serialized product data
    """
    try:
        # Build the product data manually since we need to calculate pricing and other dynamic data
        base_price = float(product.base_price)
        card_pricing = resolve_product_pricing(product, user, quantity)
        current_price = card_pricing["current_price"]
        # Below the list price only: a discount price of 0 is not charged and one above the base is,
        # so neither publishes a discount, and the amount is never negative (Review Focus 1).
        saving = max(0.0, base_price - current_price)

        product_data = {
            "id": product.id,
            "name": get_localized_field(product, "name", language),
            "description": get_localized_field(product, "description", language),
            "short_description": get_localized_field(product, "short_description", language),
            "sku": product.sku,
            "barcode": product.barcode,
            "category": serialize_product_category(product.category, language) if product.category else None,
            # `Product.is_accessory`, the one answer: the staff bot's operator list marks an accessory with
            # `ACCESSORIES_ICON` from it (spec 2026-11-18 §6.24).
            "is_accessory": bool(product.is_accessory),
            "pricing": {
                "base_price": base_price,
                "current_price": current_price,
                "discount_amount": saving,
                "discount_percentage": round((saving / base_price * 100), 2) if base_price > 0 else 0,
                "quantity": quantity,
                "total_price": current_price * quantity,
                "currency": "UZS",
                "is_discounted": current_price < base_price,
                "contract_price_at_checkout": card_pricing["contract_price_at_checkout"],
                "upcoming_price": card_pricing["upcoming_price"],
            },
            "media": {
                "images": product.images,
                # 'image_urls': product.image_urls or [],
                # 'video_url': product.video_url,
                # 'gallery_images': product.gallery_images or []
            },
            "specifications": {
                "volume": product.volume,
                "volume_unit": product.volume_unit,
                "weight": product.weight,
                "weight_unit": product.weight_unit,
                "dimensions": {
                    "length": getattr(product, "length", None),
                    "width": getattr(product, "width", None),
                    "height": getattr(product, "height", None),
                    "unit": getattr(product, "dimension_unit", None),
                },
                # 'material': product.material,
                # 'color': product.color,
                # 'brand': product.brand
            },
            "inventory": {
                # The number left that caps the purchase (`customer_stock_quantity`): an accessory's is what is left to
                # sell; a marking-code or untracked product's caps nothing.
                "stock_quantity": customer_stock_quantity(product),
                "track_inventory": product.track_inventory,
                # No "Alert at" (`min_stock_level`): an internal setting that never reaches a customer, for water too
                # (spec 2026-11-18 §6.6); `is_low_stock` is the answer a client reads.
                "is_low_stock": is_product_low_stock(product),
                "is_in_stock": is_product_in_stock(product),
                "is_tryout_eligible": bool(product.tryout_eligible),
                "tracks_returnable_bottles": bool(getattr(product, "tracks_returnable_bottles", False)),
                "returnable_bottles_per_unit": float(getattr(product, "returnable_bottles_per_unit", 0) or 0),
                # The SSOT answer, so no client re-derives it from the pair above.
                "is_returnable_bottle": bool(getattr(product, "is_returnable_bottle", False)),
                "in_sales_stock_check": bool(getattr(product, "in_sales_stock_check", False)),
                "min_order_quantity": int(getattr(product, "min_order_quantity", 1) or 1),
                # 'restock_date': product.restock_date.isoformat() if product.restock_date else None
            },
            "ratings": {
                # 'average_rating': float(product.average_rating) if product.average_rating else 0.0,
                # 'review_count': product.review_count or 0,
                "rating_distribution": get_rating_distribution(product)
            },
            "flags": {
                "is_active": product.is_active,
                "is_featured": product.is_featured,
                "is_new": is_new_product(product),
                "is_bestseller": getattr(product, "is_bestseller", False),
                "is_organic": getattr(product, "is_organic", False),
                "is_premium": getattr(product, "is_premium", False),
            },
            # 'sales': {
            #     # 'total_sold': product.total_sold or 0,
            #     # 'view_count': product.view_count or 0,
            #     # 'popularity_score': calculate_popularity_score(product)
            # },
            "seo": {
                "slug": getattr(product, "slug", None),
                "meta_title": get_localized_field(product, "meta_title", language),
                "meta_description": get_localized_field(product, "meta_description", language),
                "keywords": getattr(product, "keywords", []),
            },
            "dates": {
                "created_at": product.created_at.isoformat() if product.created_at else None,
                "updated_at": product.updated_at.isoformat() if product.updated_at else None,
                "published_at": getattr(product, "published_at", None),
            },
        }

        # Add user-specific data if user is provided
        if user:
            product_data["user_data"] = {
                "is_favorited": is_favorited_by_user(product, user),
                "purchase_history": get_user_purchase_history(product, user),
                "personalized_price": current_price != base_price,
                "recommended_quantity": get_recommended_quantity(product, user),
            }

        return product_data

    except SQLAlchemyError:
        # A database error is no serialization failure: the session can run no further statement, and the basic
        # payload below would hide that the price was unreadable (owner-decisions O12). The route answers 500.
        raise
    except Exception as e:
        logger.error(f"Error serializing product ID {product.id}: {e}")
        # Fallback to basic serialization if complex logic fails
        return {
            "id": product.id,
            "name": product.name,
            "sku": product.sku,
            "base_price": float(product.base_price),
            "is_active": product.is_active,
            "created_at": product.created_at.isoformat() if product.created_at else None,
        }


def serialize_product_list(products: List, language: str = "uz", user=None) -> List[Dict[str, Any]]:
    """
    Serialize a list of products

    Args:
        products: List of product model instances
        language: Language code for localized content
        user: Current user for personalized data

    Returns:
        List of serialized product data
    """
    return [serialize_product(product, language, user) for product in products]


def serialize_product_category(category, language: str = "uz") -> Dict[str, Any]:
    """
    Serialize a product category

    Args:
        category: ProductCategory model instance
        language: Language code for localized content

    Returns:
        Serialized category data
    """
    if not category:
        return None

    return {
        "id": category.id,
        "name": get_localized_field(category, "name", language),
        "slug": getattr(category, "slug", None),
        "icon_url": category.icon_url,
        "parent_id": getattr(category, "parent_id", None),  # Categories don't have hierarchy yet
        # What it sells (`ProductCategoryKind`): the customer bot draws accessories apart from water by it.
        "kind": category.kind,
    }


def serialize_customer_category_row(category, has_active_products: bool, language: str = "uz") -> Dict[str, Any]:
    """One row of the customer's category list: the category, and whether it holds at least one active product
    (`ProductService.get_customer_categories`, one statement for the whole list). The bot reads both and decides
    nothing (spec 2026-11-18 §6.9)."""
    return {**serialize_product_category(category, language), "has_active_products": bool(has_active_products)}


# Helper functions
def get_localized_field(obj, field_name: str, language: str) -> Optional[str]:
    """Get localized field value"""
    # Check if the object has TranslatableMixin's get_translated method
    if hasattr(obj, "get_translated"):
        return obj.get_translated(field_name, language)

    # Legacy: Try to get localized version from direct fields (name_ru, name_en, etc.)
    localized_field = f"{field_name}_{language}"
    if hasattr(obj, localized_field):
        localized_value = getattr(obj, localized_field)
        if localized_value:
            return localized_value

    # Fall back to default field
    return getattr(obj, field_name, None)


def calculate_product_price(product, user, quantity: int) -> float:
    """Catalogue price for a product card (never a contract price, D5)."""
    return resolve_product_pricing(product, user, quantity)["current_price"]


def resolve_product_pricing(product, user, quantity: int) -> Dict[str, Any]:
    """Pre-method pricing for one product card (spec 2026-10-09 D5, §4.4; spec 2026-11-16 §4.3).

    Three keys. ``current_price`` is the catalogue: a card is drawn before a payment method exists,
    and no price rule changes it. ``contract_price_at_checkout`` says a contract price will apply at
    checkout. Both come from the contract resolver, called with no method, so the rule stays in one
    place. ``upcoming_price`` is the announced coming price block (``upcoming_price_block``), or None.

    The catalogue is ``Product.catalogue_unit_price``, what an order is charged for one unit (the
    discount price when one is set), the same figure the server cart starts from
    (``CartService._price_cart_line``).
    """
    unit_price = float(product.catalogue_unit_price)
    effective_price = unit_price

    # NOTE: there is deliberately NO user-tier or VIP adjustment here. A
    # hardcoded {bronze:0, silver:2, gold:5, platinum:10} table plus a 5% VIP
    # bump used to live at this spot — a THIRD copy of the tier table, keyed
    # on attributes `User` does not have. Tier percentages come from
    # `LoyaltyTierConfig.discount_percentage`, read live, and reduce the ORDER
    # TOTAL of the customer's own bot or website order on the COD rail
    # (`LoyaltyService.quote_tier_discount`) — never a catalogue price. Do not
    # restore it.

    contract_price_at_checkout = False
    user_id = getattr(user, "id", None)
    if user_id:
        try:
            from business_app.utils.service_factory import get_corporate_contract_service

            resolution = get_corporate_contract_service().resolve_contract_pricing_for_user_product(
                user_id=user_id,
                product_id=product.id,
                fallback_price=Decimal(str(effective_price)),
            )
            effective_price = float(resolution["unit_price"])
            contract_price_at_checkout = bool(resolution["contract_price_at_checkout"])
        except ValidationError as exc:
            # The resolver's refusal (two active contracts cover the product): the card shows the catalogue. Any other
            # error (a database error) reaches the route's 500 handler, never a catalogue price (owner-decisions O12).
            logger.warning(
                "Failed to resolve contract price for user_id=%s product_id=%s: %s",
                user_id,
                getattr(product, "id", None),
                exc,
            )

    from business_app.services.price_change.publication import upcoming_price_block

    return {
        "current_price": effective_price,
        "contract_price_at_checkout": contract_price_at_checkout,
        "upcoming_price": upcoming_price_block(product.id, contract_price_at_checkout=contract_price_at_checkout),
    }


def is_product_low_stock(product) -> bool:
    """The customer surfaces' "only a few left": the one rule (`stock_status`), with two customer exceptions.

    A marking-code product's pool has its own signal (marking_codes_low_stock); stock_quantity is not a warehouse
    figure for it. An accessory is never "low" to a customer: low means at or under its "Alert at", an internal
    setting a customer must not be able to infer (spec §6.6). Admin screens read `stock_status` itself.
    """
    if ProductFiscalService.is_stock_derived(product) or is_van_stock_owned(product):
        return False
    return stock_status(product) == "low_stock"


def is_product_in_stock(product) -> bool:
    """Check if product is in stock"""
    if ProductFiscalService.is_stock_derived(product):
        return True
    return stock_status(product) != "out_of_stock"


def is_new_product(product) -> bool:
    """Check if product is new (created within last 30 days)"""
    if not product.created_at:
        return False

    # Make created_at timezone-aware if it's naive
    created_at = product.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)

    days_since_creation = (datetime.now(timezone.utc) - created_at).days
    return days_since_creation <= 30


def get_rating_distribution(product) -> Dict[str, int]:
    """Get rating distribution"""
    # This would typically query the review table
    # For now, return placeholder data
    return {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}


def calculate_popularity_score(product) -> float:
    """Calculate product popularity score"""
    view_count = product.view_count or 0
    total_sold = product.total_sold or 0
    rating = product.average_rating or 0
    review_count = product.review_count or 0

    # Weighted popularity score
    score = view_count * 0.1 + total_sold * 1.0 + rating * review_count * 0.5

    return round(score, 2)


def is_favorited_by_user(product, user) -> bool:
    """Check if product is favorited by user"""
    # This would typically check user favorites
    return False


def get_user_purchase_history(product, user) -> Dict[str, Any]:
    """Get user's purchase history for this product"""
    # This would typically query order history
    return {"total_purchased": 0, "last_purchase_date": None, "average_quantity": 0}


def get_recommended_quantity(product, user) -> int:
    """Get recommended quantity based on user history"""
    # This would use ML/analytics to suggest quantity
    return 1
