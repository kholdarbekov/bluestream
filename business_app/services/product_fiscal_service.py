import csv
import io
from collections import Counter
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, func, or_

from business_app import db
from business_app.models.product import Product, ProductFiscalProfile, ProductMarkingCode
from business_app.models.audit import AuditEventType, AuditSeverity
from business_app.services.stock_ownership import refuse_van_stock_write, stock_owner
from business_app.utils.audit_logger import audit_logger
from shared.enums import MarkingCodeStatus, PaymentMethod
from shared.settings import get_setting
from business_app.utils.exceptions import NotFoundError, ValidationError

# Composite filter-only values for the admin Marking-codes dropdown. They are NOT
# MarkingCodeStatus members — they narrow status=AVAILABLE by tax_committee_utilised_at.
AVAILABLE_UNUTILISED_FILTER = "available_unutilised"
AVAILABLE_PRE_UTILISED_FILTER = "available_pre_utilised"


class ProductFiscalService:
    """Manage product fiscal metadata and marking-code inventory."""

    REQUIRED_FISCAL_FIELDS = ("spic",)

    # Single wording for the refusal, shared by every endpoint that can be asked
    # to set stock by hand, so the two admin routes cannot drift apart again.
    STOCK_DERIVED_MESSAGE = (
        "Stock quantity is derived from available marking codes for this product. "
        "Add or manage marking codes instead of setting stock directly."
    )

    @staticmethod
    def is_stock_derived(product: Product, *, requires_marking_codes: Optional[bool] = None) -> bool:
        """Whether stock_quantity is owned by the marking-code pool rather than the admin.

        ``requires_marking_codes`` lets a caller ask about the value a request is
        establishing rather than the one it is replacing: a payload that turns
        marking codes off frees the stock field in that same request. Pass None
        (the default) to ask about the product as it stands.
        """
        if requires_marking_codes is None:
            return stock_owner(product) == "marking_codes"
        return bool(requires_marking_codes)

    @classmethod
    def published_stock_quantity(
        cls, product: Product, *, marking_code_counts: Optional[Dict[str, int]] = None
    ) -> Optional[int]:
        """The stock value every surface publishes for ``product``.

        For a derived product the AVAILABLE marking-code pool IS the stock;
        ``stock_quantity`` is only a projection of it that goes stale between
        marking-code events and that no admin can correct by hand.

        This lives next to ``is_stock_derived`` on purpose: the admin serializer
        publishes this number and the admin write guard compares the incoming
        payload against it, so both must read ONE answer. A private second copy
        of the lookup is exactly how the two drifted apart -- the serializer
        started publishing the pool while the guard still compared the column,
        and every edit of a marking-code product 400'd.

        ``marking_code_counts`` reuses a snapshot the caller already computed
        (``build_product_fiscal_snapshot``) instead of re-querying.
        """
        if not cls.is_stock_derived(product):
            return product.stock_quantity
        if marking_code_counts is not None:
            return int(marking_code_counts.get(MarkingCodeStatus.AVAILABLE.value, 0))
        return ProductMarkingCode.query.filter_by(
            product_id=product.id,
            status=MarkingCodeStatus.AVAILABLE,
        ).count()

    # The rails whose payments draw a marking code from the pool. Cash never does,
    # which is why a cash order is neither gated by the pool nor moves it.
    MARKING_CODE_PAYMENT_METHODS = frozenset({PaymentMethod.CLICK.value, PaymentMethod.CARD.value})

    @classmethod
    def consumes_marking_code(cls, product: Product, payment_method) -> bool:
        """Whether this order line will draw a marking code from the pool.

        Accepts a PaymentMethod, its raw string value, or None. None means the
        rail is not known to be a code-consuming one, so it answers False --
        never treat an unknown rail as cash, and never treat it as card.
        """
        if not cls.is_stock_derived(product):
            return False
        if payment_method is None:
            return False
        value = payment_method.value if hasattr(payment_method, "value") else str(payment_method)
        return value.strip().lower() in cls.MARKING_CODE_PAYMENT_METHODS

    def get_product_or_raise(self, product_id: int) -> Product:
        product = Product.query.get(product_id)
        if not product:
            raise NotFoundError("Product not found")
        return product

    def get_or_create_fiscal_profile(self, product: Product) -> ProductFiscalProfile:
        profile = product.fiscal_profile
        if profile:
            return profile

        profile = ProductFiscalProfile(product=product)
        db.session.add(profile)
        db.session.flush()
        return profile

    def update_product_fiscal_profile(
        self,
        product: Product,
        payload: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
    ) -> Product:
        profile = self.get_or_create_fiscal_profile(product)

        if "barcode" in payload:
            product.barcode = self._clean_optional_string(payload.get("barcode"))
        if "spic" in payload:
            profile.spic = self._clean_optional_string(payload.get("spic"))
        if "package_code" in payload:
            profile.package_code = self._clean_optional_string(payload.get("package_code"))
        if "units" in payload:
            profile.units = self._clean_optional_string(payload.get("units"))
        if "vat_percent" in payload and payload.get("vat_percent") not in (None, ""):
            profile.vat_percent = Decimal(str(payload.get("vat_percent")))
        if "requires_marking_codes" in payload:
            profile.requires_marking_codes = bool(payload.get("requires_marking_codes"))
        if "fiscalization_enabled" in payload:
            profile.fiscalization_enabled = bool(payload.get("fiscalization_enabled"))
        if "fiscal_extra_data" in payload and isinstance(payload.get("fiscal_extra_data"), dict):
            profile.extra_data = dict(payload.get("fiscal_extra_data") or {})

        if profile.fiscalization_enabled:
            missing_fields = self.get_missing_required_fiscal_fields(product)
            if missing_fields:
                raise ValidationError(
                    f"Fiscalization cannot be enabled until these fields are set: {', '.join(missing_fields)}"
                )
            self._validate_click_contract_fields(product)

        if profile.requires_marking_codes and not profile.fiscalization_enabled:
            raise ValidationError("Marked products must have fiscalization enabled")

        audit_logger.log_event(
            event_type=AuditEventType.PRODUCT_UPDATED,
            action="product_fiscal_profile_updated",
            severity=AuditSeverity.MEDIUM,
            resource_type="product",
            resource_id=str(product.id),
            description=f"Updated fiscal profile for product {product.id}",
            additional_data={
                "product_id": product.id,
                "actor_user_id": actor_user_id,
                "fiscalization_enabled": bool(profile.fiscalization_enabled),
                "requires_marking_codes": bool(profile.requires_marking_codes),
            },
        )
        return product

    def get_missing_required_fiscal_fields(self, product: Product) -> List[str]:
        missing: List[str] = []
        if not product.spic:
            missing.append("spic")
        return missing

    @staticmethod
    def _validate_click_contract_fields(product: Product) -> None:
        vat_value = Decimal(str(product.vat_percent or 0)).quantize(Decimal("0.01"))
        if vat_value < Decimal("0") or vat_value > Decimal("100"):
            raise ValidationError("VAT percent must be between 0 and 100")
        if vat_value != vat_value.to_integral_value():
            raise ValidationError("VAT percent must be an integer for Click fiscalization")

    @staticmethod
    def sync_stock_from_marking_codes(product: Product) -> int:
        """Recalculate stock_quantity from available marking codes.

        Only applies when the product requires marking codes. Returns the
        updated stock_quantity value.
        """
        if stock_owner(product) != "marking_codes":
            return product.stock_quantity or 0
        count = ProductMarkingCode.query.filter_by(
            product_id=product.id,
            status=MarkingCodeStatus.AVAILABLE,
        ).count()
        product.stock_quantity = count
        return count

    def get_marking_code_counts(self, product_id: int) -> Dict[str, int]:
        rows = (
            db.session.query(
                ProductMarkingCode.status,
                func.count(ProductMarkingCode.id),
            )
            .filter(ProductMarkingCode.product_id == product_id)
            .group_by(ProductMarkingCode.status)
            .all()
        )
        counts = {
            MarkingCodeStatus.AVAILABLE.value: 0,
            MarkingCodeStatus.RESERVED.value: 0,
            MarkingCodeStatus.USED.value: 0,
            MarkingCodeStatus.ARCHIVED.value: 0,
        }
        for status, count in rows:
            status_value = status.value if hasattr(status, "value") else str(status)
            counts[status_value] = int(count)
        return counts

    def pool_covers_order(self, order, payment_method) -> Tuple[bool, Optional[str]]:
        """Can the marking-code pool cover every code-consuming line of this order?

        Returns (True, None) when it can, or (False, product_name) naming the
        first product that falls short. Only lines that would actually draw a
        code are considered, so this is always True for cash.

        Two carve-outs, both required for this to answer the question it
        claims to answer rather than a stricter one:

        * Reward/bonus lines (``is_reward_item``) never draw a code -- mirrors
          ``PaymentFiscalizationService._is_fiscalizable_item``, the same test
          ``reserve_required_marking_codes`` uses to skip them entirely.
          Counting a reward line here would refuse an order the pool actually
          covers.
        * A code already RESERVED **or USED** by THIS order (a prior PREPARE
          already reserved it, an admin business_account settlement already
          consumed it, or this is a retry after abandoning checkout) counts as
          covered even though it is no longer sitting in the shared AVAILABLE
          pool -- the order already holds it, so completing the payment does
          not need to draw a new one. The status set mirrors exactly what
          ``PaymentFiscalizationService._codes_currently_held`` admits for
          "does this payment still hold this code" (RESERVED, USED, and
          UTILISED all count there; USED is the one this method also needs,
          since RESERVED-only under-credited a settled business_account order
          whose codes were already marked USED at settlement -- see
          ``_marking_codes_consumed_warnings`` below, which exists for exactly
          that shape). Ownership is read off ``product_marking_codes.order_id``
          (migration f2b7c4e91a35 backfilled that column specifically so it
          can be trusted for this).
        """
        for order_item in order.order_items or []:
            if getattr(order_item, "is_reward_item", False):
                continue
            product = order_item.product
            if product is None or not self.consumes_marking_code(product, payment_method):
                continue
            effectively_available = ProductMarkingCode.query.filter(
                ProductMarkingCode.product_id == product.id,
                or_(
                    ProductMarkingCode.status == MarkingCodeStatus.AVAILABLE,
                    and_(
                        ProductMarkingCode.order_id == order.id,
                        ProductMarkingCode.status.in_((MarkingCodeStatus.RESERVED, MarkingCodeStatus.USED)),
                    ),
                ),
            ).count()
            if effectively_available < order_item.quantity:
                return False, product.name
        return True, None

    def build_product_fiscal_snapshot(self, product: Product) -> Dict[str, Any]:
        counts = self.get_marking_code_counts(product.id)
        low_stock_threshold = max(int(product.min_stock_level or 0), get_setting("MARKING_CODE_LOW_STOCK_THRESHOLD"))
        available_count = counts.get(MarkingCodeStatus.AVAILABLE.value, 0)
        missing_fields = self.get_missing_required_fiscal_fields(product) if product.fiscal_profile else []
        return {
            "barcode": product.barcode,
            "spic": product.spic,
            "package_code": product.package_code,
            "units": product.units,
            "vat_percent": float(product.vat_percent or 0),
            "fiscalization_enabled": bool(product.fiscalization_enabled),
            "requires_marking_codes": bool(product.requires_marking_codes),
            "missing_required_fields": missing_fields,
            "marking_code_counts": counts,
            "marking_codes_low_stock": bool(product.requires_marking_codes and available_count < low_stock_threshold),
            "marking_codes_low_stock_threshold": low_stock_threshold,
        }

    def list_marking_codes(
        self,
        product_id: int,
        *,
        page: int = 1,
        per_page: int = 50,
        search: str = "",
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.get_product_or_raise(product_id)
        query = ProductMarkingCode.query.filter_by(product_id=product_id)
        if search:
            query = query.filter(ProductMarkingCode.code.ilike(f"%{search.strip()}%"))
        if status == AVAILABLE_UNUTILISED_FILTER:
            query = query.filter(
                ProductMarkingCode.status == MarkingCodeStatus.AVAILABLE,
                ProductMarkingCode.tax_committee_utilised_at.is_(None),
            )
        elif status == AVAILABLE_PRE_UTILISED_FILTER:
            query = query.filter(
                ProductMarkingCode.status == MarkingCodeStatus.AVAILABLE,
                ProductMarkingCode.tax_committee_utilised_at.isnot(None),
            )
        elif status:
            try:
                query = query.filter(ProductMarkingCode.status == MarkingCodeStatus(status))
            except ValueError as exc:
                raise ValidationError("Invalid marking code status") from exc

        pagination = query.order_by(ProductMarkingCode.created_at.desc(), ProductMarkingCode.id.desc()).paginate(
            page=page,
            per_page=min(per_page, 200),
            error_out=False,
        )
        return {
            "items": [code.to_dict() for code in pagination.items],
            "total": pagination.total,
            "page": page,
            "per_page": min(per_page, 200),
            "pages": pagination.pages,
            "summary": self.get_marking_code_counts(product_id),
        }

    def create_marking_codes(
        self,
        product_id: int,
        codes: Iterable[str],
        *,
        actor_user_id: Optional[int] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        product = self.get_product_or_raise(product_id)
        refuse_van_stock_write(product, "marking_codes")
        normalized_codes = self._normalize_codes(codes)
        if not normalized_codes:
            raise ValidationError("At least one marking code is required")

        duplicates = [code for code, count in Counter(normalized_codes).items() if count > 1]
        if duplicates:
            raise ValidationError(f"Duplicate marking codes in request: {', '.join(duplicates[:10])}")

        existing_codes = {
            row[0]
            for row in db.session.query(ProductMarkingCode.code)
            .filter(ProductMarkingCode.code.in_(normalized_codes))
            .all()
        }
        if existing_codes:
            raise ValidationError(f"Marking codes already exist: {', '.join(sorted(existing_codes)[:10])}")

        created_items: List[ProductMarkingCode] = []
        for code in normalized_codes:
            item = ProductMarkingCode(
                product_id=product.id,
                code=code,
                status=MarkingCodeStatus.AVAILABLE,
                created_by_user_id=actor_user_id,
                notes=notes,
            )
            db.session.add(item)
            created_items.append(item)

        self.sync_stock_from_marking_codes(product)

        audit_logger.log_event(
            event_type=AuditEventType.PRODUCT_UPDATED,
            action="product_marking_codes_created",
            severity=AuditSeverity.MEDIUM,
            resource_type="product",
            resource_id=str(product.id),
            description=f"Created {len(created_items)} marking codes for product {product.id}",
            additional_data={
                "product_id": product.id,
                "actor_user_id": actor_user_id,
                "codes_created": len(created_items),
            },
        )
        return {
            "created": len(created_items),
            "codes": [item.to_dict() for item in created_items],
            "summary": self.get_marking_code_counts(product.id),
        }

    def update_marking_code(
        self,
        product_id: int,
        marking_code_id: int,
        payload: Dict[str, Any],
        *,
        actor_user_id: Optional[int] = None,
    ) -> ProductMarkingCode:
        marking_code = ProductMarkingCode.query.filter_by(
            id=marking_code_id,
            product_id=product_id,
        ).first()
        if not marking_code:
            raise NotFoundError("Marking code not found")

        if "code" in payload:
            next_code = self._clean_optional_string(payload.get("code"))
            if not next_code:
                raise ValidationError("Marking code cannot be empty")
            existing = ProductMarkingCode.query.filter(
                ProductMarkingCode.code == next_code,
                ProductMarkingCode.id != marking_code.id,
            ).first()
            if existing:
                raise ValidationError("Marking code already exists")
            marking_code.code = next_code

        if "notes" in payload:
            marking_code.notes = payload.get("notes")

        if "status" in payload:
            next_status = MarkingCodeStatus(payload.get("status"))
            current_status = marking_code.status
            if current_status == MarkingCodeStatus.USED and next_status != MarkingCodeStatus.USED:
                raise ValidationError("Used marking codes cannot be restored")
            if current_status == MarkingCodeStatus.RESERVED and next_status == MarkingCodeStatus.ARCHIVED:
                raise ValidationError("Reserved marking codes cannot be archived")

            marking_code.status = next_status
            if next_status == MarkingCodeStatus.ARCHIVED:
                marking_code.archived_at = db.func.now()
            elif next_status == MarkingCodeStatus.AVAILABLE:
                marking_code.archived_at = None
                marking_code.reserved_at = None
            elif next_status == MarkingCodeStatus.RESERVED:
                marking_code.reserved_at = db.func.now()

        audit_logger.log_event(
            event_type=AuditEventType.PRODUCT_UPDATED,
            action="product_marking_code_updated",
            severity=AuditSeverity.MEDIUM,
            resource_type="product_marking_code",
            resource_id=str(marking_code.id),
            description=f"Updated marking code {marking_code.id}",
            additional_data={
                "product_id": product_id,
                "actor_user_id": actor_user_id,
                "marking_code_id": marking_code.id,
                "status": marking_code.status.value if hasattr(marking_code.status, "value") else marking_code.status,
            },
        )

        product = Product.query.get(product_id)
        if product:
            self.sync_stock_from_marking_codes(product)

        return marking_code

    def archive_marking_code(
        self,
        product_id: int,
        marking_code_id: int,
        *,
        actor_user_id: Optional[int] = None,
    ) -> ProductMarkingCode:
        return self.update_marking_code(
            product_id,
            marking_code_id,
            {"status": MarkingCodeStatus.ARCHIVED.value},
            actor_user_id=actor_user_id,
        )

    def import_marking_codes_csv(
        self,
        product_id: int,
        csv_content: str,
        *,
        actor_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        refuse_van_stock_write(self.get_product_or_raise(product_id), "marking_codes")
        rows = self._parse_csv_codes(csv_content)
        valid_entries: List[Dict[str, Any]] = []
        invalid_rows: List[Dict[str, Any]] = []
        seen = set()

        for row in rows:
            code = self._clean_optional_string(row.get("code"))
            if not code:
                invalid_rows.append({"row": row.get("row"), "reason": "Missing code"})
                continue
            if code in seen:
                invalid_rows.append(
                    {
                        "row": row.get("row"),
                        "reason": "Duplicate code in CSV",
                        "code": code,
                    }
                )
                continue
            seen.add(code)
            valid_entries.append({"row": row.get("row"), "code": code})

        existing_codes = set()
        if valid_entries:
            existing_codes = {
                row[0]
                for row in db.session.query(ProductMarkingCode.code)
                .filter(ProductMarkingCode.code.in_([entry["code"] for entry in valid_entries]))
                .all()
            }

        valid_codes = []
        for entry in valid_entries:
            if entry["code"] in existing_codes:
                invalid_rows.append(
                    {
                        "row": entry["row"],
                        "reason": "Marking code already exists",
                        "code": entry["code"],
                    }
                )
                continue
            valid_codes.append(entry["code"])

        created_payload = (
            self.create_marking_codes(
                product_id,
                valid_codes,
                actor_user_id=actor_user_id,
                notes="Imported from CSV",
            )
            if valid_codes
            else {"created": 0, "codes": [], "summary": self.get_marking_code_counts(product_id)}
        )

        return {
            "created": created_payload["created"],
            "invalid_rows": invalid_rows,
            "summary": created_payload["summary"],
        }

    def export_marking_codes_csv(self, product_id: int, *, status: Optional[str] = None) -> str:
        payload = self.list_marking_codes(product_id, page=1, per_page=100000, status=status)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["code", "status", "created_at", "reserved_at", "used_at", "archived_at", "notes"])
        for row in payload["items"]:
            writer.writerow(
                [
                    row.get("code"),
                    row.get("status"),
                    row.get("created_at"),
                    row.get("reserved_at"),
                    row.get("used_at"),
                    row.get("archived_at"),
                    row.get("notes"),
                ]
            )
        return output.getvalue()

    @staticmethod
    def _clean_optional_string(value: Any) -> Optional[str]:
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    def _normalize_codes(self, codes: Iterable[str]) -> List[str]:
        return [code for code in (self._clean_optional_string(item) for item in codes) if code]

    def _parse_csv_codes(self, csv_content: str) -> List[Dict[str, Any]]:
        # Normalize literal \u001d escape sequences that some exporters write as a
        # 6-character string instead of the actual GS character (U+001D / ASCII 29).
        normalized = (csv_content or "").replace("\\u001d", "\x1d")

        # Marking codes can contain commas, semicolons, and other characters that
        # csv.Sniffer would misdetect as field delimiters. The file format is one
        # code per line, so we split on newlines and treat each line as a single code.
        #
        # IMPORTANT: use split('\n') rather than splitlines() — Python's splitlines()
        # treats \x1d (ASCII 29 / GS) as a line separator, which would silently split
        # marking codes that contain embedded GS characters.
        _HEADER_WORDS = {"code", "marking_code", "label", "labels"}
        normalized_lines = normalized.replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in normalized_lines.split("\n")]
        lines = [line for line in lines if line]

        if not lines:
            return []

        has_header = lines[0].lower() in _HEADER_WORDS
        data_lines = lines[1:] if has_header else lines
        start_index = 2 if has_header else 1

        return [{"row": index, "code": line} for index, line in enumerate(data_lines, start=start_index)]
