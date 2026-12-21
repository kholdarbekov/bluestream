"""
User Addresses API endpoints
Manages user delivery addresses with geocoding support
"""

from flask import Blueprint, request, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy import desc
from sqlalchemy.exc import IntegrityError

from business_app.models.user import User, UserAddress
from business_app.serializers.address_kind import address_payloads
from business_app.services.address_guard_service import assert_not_duplicate, take_confirm_flag
from business_app.services.address_pin_service import AddressPinService
from business_app.utils.error_handlers import handle_api_exception
from business_app.utils.exceptions import NotFoundError
from business_app.utils.api_responses import (
    success_response,
    error_response,
    created_response,
    not_found_response,
    validation_error_response,
)
from business_app.utils.translations import get_translation
from shared.constants import is_within_tashkent, get_geo_config, get_all_districts
from business_app import db

addresses_bp = Blueprint("addresses", __name__)


@addresses_bp.route("/", methods=["GET"])
@jwt_required()
@handle_api_exception
def get_user_addresses():
    """Get all addresses for current user"""
    user_id = get_jwt_identity()

    addresses = (
        UserAddress.query.filter_by(user_id=user_id)
        .order_by(desc(UserAddress.is_default), desc(UserAddress.created_at))
        .all()
    )

    return success_response(data={"addresses": address_payloads(user_id, addresses)})


@addresses_bp.route("/<int:address_id>", methods=["GET"])
@jwt_required()
@handle_api_exception
def get_address(address_id):
    """Get specific address"""
    user_id = get_jwt_identity()

    address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()

    if not address:
        return not_found_response(message=get_translation("api.addresses.error.not_found"))

    return success_response(data={"address": address_payloads(user_id, [address])[0]})


@addresses_bp.route("/", methods=["POST"])
@jwt_required()
@handle_api_exception
def create_address():
    """Create new address

    Required fields:
    - full_address: Complete address string

    Optional fields:
    - title: Address label (e.g., "Home", "Work")
    - street_address: Street name and number
    - city: City name (default: Tashkent)
    - district: District/region name
    - postal_code: Postal/ZIP code
    - country: Country (default: Uzbekistan)
    - latitude: GPS latitude coordinate
    - longitude: GPS longitude coordinate
    - is_default: Set as default address
    - is_business: Business address flag
    - delivery_instructions: Special delivery instructions
    - landmark: Nearby landmark
    - floor_number: Building floor
    - apartment_number: Apartment/unit number
    - confirm_duplicate: JSON true to save although the point is within the duplicate radius of one of the
      user's saved addresses (otherwise 409 ADDRESS_POSSIBLE_DUPLICATE with the candidates in details)
    """
    user_id = get_jwt_identity()
    data = request.get_json()
    confirm_duplicate = take_confirm_flag(data)

    # Validate required field - at minimum need full_address OR latitude/longitude
    if not data.get("full_address") and not (data.get("latitude") and data.get("longitude")):
        return validation_error_response(
            errors={"address": get_translation("api.addresses.error.full_address_or_coordinates_required")}
        )

    # Enforce the delivery-zone SSOT before persisting (see business_app/utils/geo_validation.py)
    latitude, longitude = data.get("latitude"), data.get("longitude")
    if latitude is not None and longitude is not None and not is_within_tashkent(latitude, longitude):
        return validation_error_response(
            errors={"coordinates": get_translation("api.addresses.error.coordinates_outside_supported_area")}
        )

    assert_not_duplicate(
        user_id,
        latitude,
        longitude,
        apartment_number=data.get("apartment_number"),
        confirmed=confirm_duplicate,
    )

    # Check if this should be default
    is_default = data.get("is_default", False)

    # If setting as default, unset other defaults
    if is_default:
        UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})

    # If user has no addresses, make this the default
    existing_count = UserAddress.query.filter_by(user_id=user_id).count()
    if existing_count == 0:
        is_default = True

    # Create address with correct field mapping
    address = UserAddress(
        user_id=user_id,
        title=data.get("title"),
        full_address=data.get("full_address", ""),
        street_address=data.get("street_address"),
        city=data.get("city", "Tashkent"),
        district=data.get("district"),
        postal_code=data.get("postal_code"),
        country=data.get("country", "Uzbekistan"),
        latitude=data.get("latitude"),
        longitude=data.get("longitude"),
        is_default=is_default,
        is_business=data.get("is_business", False),
        delivery_instructions=data.get("delivery_instructions"),
        landmark=data.get("landmark"),
        floor_number=data.get("floor_number"),
        apartment_number=data.get("apartment_number"),
    )

    db.session.add(address)
    db.session.commit()

    current_app.logger.info(f"User {user_id} created new address {address.id}")

    return created_response(
        data={"address": address_payloads(user_id, [address])[0]},
        message=get_translation("api.addresses.success.created"),
    )


@addresses_bp.route("/<int:address_id>", methods=["PUT"])
@jwt_required()
@handle_api_exception
def update_address(address_id):
    """Update existing address.

    A change of the coordinates goes through the one pin-change path: 400 ADDRESS_PIN_WITH_DRIVER,
    ADDRESS_PIN_SHARED_PLACE, ADDRESS_PIN_OUTLET or ADDRESS_MOVE_TOO_FAR when the pin may not move, and 409
    ADDRESS_POSSIBLE_DUPLICATE when the new point is within the duplicate radius of another saved address, unless the
    body carries `confirm_duplicate: true`. Null coordinates never clear a pin."""
    user_id = get_jwt_identity()
    data = request.get_json()
    confirm_duplicate = take_confirm_flag(data)

    address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()

    if not address:
        return not_found_response(message=get_translation("api.addresses.error.not_found"))

    # Enforce the delivery-zone SSOT when coordinates are being changed
    if "latitude" in data or "longitude" in data:
        new_lat = data["latitude"] if "latitude" in data else address.latitude
        new_lng = data["longitude"] if "longitude" in data else address.longitude
        if new_lat is not None and new_lng is not None and not is_within_tashkent(new_lat, new_lng):
            return validation_error_response(
                errors={"coordinates": get_translation("api.addresses.error.coordinates_outside_supported_area")}
            )

    AddressPinService.edit(
        address,
        data,
        actor=db.session.get(User, int(user_id)),
        customer_rules=True,
        confirm_duplicate=confirm_duplicate,
    )

    # Handle default flag
    if "is_default" in data and data["is_default"]:
        # Unset other defaults
        UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})
        address.is_default = True

    db.session.commit()

    current_app.logger.info(f"User {user_id} updated address {address_id}")

    return success_response(
        data={"address": address_payloads(user_id, [address])[0]},
        message=get_translation("api.addresses.success.updated"),
    )


@addresses_bp.route("/<int:address_id>", methods=["DELETE"])
@jwt_required()
@handle_api_exception
def delete_address(address_id):
    """Delete address"""
    user_id = get_jwt_identity()

    address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()

    if not address:
        return not_found_response(message=get_translation("api.addresses.error.not_found"))

    # Spec §7.3: a grouped address has no balance row of its own, so the
    # IntegrityError below never fires for exactly the members who share a pool.
    from business_app.services.customer_link_service import CustomerLinkService
    from business_app.utils.exceptions import ValidationError as ServiceValidationError

    from business_app.services.corporate_contract_service import CorporateContractService

    try:
        CustomerLinkService.assert_address_not_in_place_group(address_id)
        CorporateContractService.assert_address_not_on_contract(address_id)
    except ServiceValidationError as exc:
        return validation_error_response(errors={"address": exc.message}, error_code=exc.error_code)

    # Don't allow deleting if it's the only address
    address_count = UserAddress.query.filter_by(user_id=user_id).count()
    if address_count == 1:
        return validation_error_response(
            errors={"address": get_translation("api.addresses.error.cannot_delete_only_address")}
        )

    from business_app.services.subscription_service import SubscriptionService

    if SubscriptionService.user_has_subscription_using_address(user_id, address_id):
        message = get_translation("api.addresses.error.in_use_by_subscription")
        if message == "api.addresses.error.in_use_by_subscription":
            message = "Cannot delete an address used by subscriptions"
        return validation_error_response(errors={"address": message})

    # If deleting default address, set another as default
    if address.is_default:
        other_address = UserAddress.query.filter(UserAddress.user_id == user_id, UserAddress.id != address_id).first()
        if other_address:
            other_address.is_default = True

    from business_app.utils.transactions import atomic_transaction

    try:
        with atomic_transaction():
            db.session.delete(address)
    except IntegrityError:
        return validation_error_response(errors={"address": "Cannot delete an address referenced by existing records"})

    current_app.logger.info(f"User {user_id} deleted address {address_id}")

    return success_response(message=get_translation("api.addresses.success.deleted"))


@addresses_bp.route("/<int:address_id>/set-default", methods=["POST"])
@jwt_required()
@handle_api_exception
def set_default_address(address_id):
    """Set address as default"""
    user_id = get_jwt_identity()

    address = UserAddress.query.filter_by(id=address_id, user_id=user_id).first()

    if not address:
        return not_found_response(message=get_translation("api.addresses.error.not_found"))

    # Unset other defaults
    UserAddress.query.filter_by(user_id=user_id, is_default=True).update({"is_default": False})

    # Set this as default
    address.is_default = True
    db.session.commit()

    current_app.logger.info(f"User {user_id} set address {address_id} as default")

    return success_response(
        data={"address": address_payloads(user_id, [address])[0]},
        message=get_translation("api.addresses.success.default_updated"),
    )


# ============================================================================
# Geocoding Endpoints
# ============================================================================


@addresses_bp.route("/geocode", methods=["POST"])
@jwt_required()
@handle_api_exception
def geocode_address():
    """Geocode an address string to coordinates

    Request body:
    - address: Address string to geocode (required)
    - hint_lat: Optional latitude hint for better results
    - hint_lon: Optional longitude hint for better results

    Returns:
    - latitude: Geocoded latitude
    - longitude: Geocoded longitude
    - formatted_address: Formatted address from geocoder
    """
    user_id = get_jwt_identity()
    data = request.get_json()

    address = data.get("address")
    if not address:
        return validation_error_response(
            errors={"address": get_translation("api.addresses.error.address_string_required")}
        )

    from business_app.services.maps_service import MapsService

    maps_service = MapsService()

    try:
        result = maps_service.geocode_address(address, city="Tashkent")

        if result and result.get("latitude") and result.get("longitude"):
            return success_response(
                data={
                    "latitude": result.get("latitude"),
                    "longitude": result.get("longitude"),
                    "formatted_address": result.get("formatted_address", address),
                }
            )
        # Defensive: providers signal no-match by raising NotFoundError, but keep
        # this branch in case a provider ever returns an empty/partial result.
        return error_response(message=get_translation("api.addresses.error.geocode_not_found"), status_code=404)
    except NotFoundError:
        # Expected bad user input (address the geocoder can't resolve) — not a
        # server fault. Log at INFO and return a clean 404, not ERROR/503.
        current_app.logger.info(f"Geocode: address not found for user {user_id} ({len(str(address))} characters)")
        return error_response(message=get_translation("api.addresses.error.geocode_not_found"), status_code=404)
    except Exception as e:
        current_app.logger.error(f"Geocoding failed for user {user_id}: {e}")
        return error_response(
            message=get_translation("api.addresses.error.geocoding_service_unavailable"), status_code=503
        )


@addresses_bp.route("/reverse-geocode", methods=["POST"])
@jwt_required()
@handle_api_exception
def reverse_geocode():
    """Reverse geocode coordinates to address

    Request body:
    - latitude: GPS latitude (required)
    - longitude: GPS longitude (required)

    Returns:
    - formatted_address: Human-readable address
    - district: Detected district if available
    - district_key: Canonical TASHKENT_DISTRICTS key for that district, or null
    - city: City name
    - country: Country name
    """
    user_id = get_jwt_identity()
    data = request.get_json()

    latitude = data.get("latitude")
    longitude = data.get("longitude")

    if latitude is None or longitude is None:
        return validation_error_response(
            errors={"coordinates": get_translation("api.addresses.error.coordinates_required")}
        )

    # Validate coordinates are within Tashkent bounds
    if not is_within_tashkent(latitude, longitude):
        return validation_error_response(
            errors={"coordinates": get_translation("api.addresses.error.coordinates_outside_supported_area")}
        )

    from business_app.services.maps_service import MapsService
    from business_app.utils.district_text import canonical_district

    maps_service = MapsService()

    try:
        result = maps_service.reverse_geocode(latitude, longitude)

        # Try to extract district from address components
        district = None
        formatted_address = result.get("formatted_address", "")

        components = result.get("address_components")
        if isinstance(components, dict):
            # Nominatim (MAPS_PROVIDER=osm, the configured provider) answers with an `address`
            # OBJECT, not the Google-shaped LIST — `MapsService._osm_reverse_geocode` passes
            # `data["address"]` straight through. The list-only loop below therefore skipped it
            # entirely and this endpoint returned `district: null` for every OSM lookup, which
            # is how the staff bot's "New outlet" pin step could never learn a district.
            #
            # ORDER IS LOAD-BEARING. Live Nominatim puts the Tashkent district in `county` and the
            # MAHALLA in `suburb` -- 41.2925,69.3297 answers
            # {"suburb": "Aviasozlar", "county": "Yashnobod Tumani"} -- so probing `suburb` first
            # returns a neighbourhood name that matches no district and files the outlet under
            # none. Administrative fields first, neighbourhood fields last.
            for field in ("city_district", "county", "state_district", "district", "borough", "suburb"):
                value = components.get(field)
                if value:
                    district = value
                    break
        elif isinstance(components, list):
            # Google / Yandex: a list of typed components.
            for component in components:
                types = component.get("types", []) if isinstance(component, dict) else []
                if "sublocality_level_1" in types or "administrative_area_level_2" in types:
                    district = component.get("long_name")
                    break

        return success_response(
            data={
                "formatted_address": formatted_address,
                "district": district,
                # The canonical TASHKENT_DISTRICTS key for that free-text name (None when it does not resolve), so
                # pickers select it without re-deriving the name->key match in JS.
                "district_key": canonical_district(district),
                "city": get_translation("api.addresses.city.tashkent"),
                "country": get_translation("api.addresses.country.uzbekistan"),
            }
        )
    except Exception as e:
        current_app.logger.error(f"Reverse geocoding failed for user {user_id}: {e}")
        return error_response(
            message=get_translation("api.addresses.error.geocoding_service_unavailable"), status_code=503
        )


@addresses_bp.route("/districts", methods=["GET"])
@handle_api_exception
def get_districts():
    """Get list of supported districts with translations

    This is a public endpoint - districts are public reference data.

    Query params:
    - lang: Language code (en, uz, ru) - default: en

    Returns:
    - districts: List of {key, name} objects
    """
    language = request.args.get("lang", "en")

    # Validate language
    if language not in ["en", "uz", "ru"]:
        language = "en"

    districts = get_all_districts(language)

    return success_response(
        data={
            "districts": districts,
            "region": "tashkent_city",
            "region_name": get_translation("api.addresses.region.tashkent_city"),
        }
    )


@addresses_bp.route("/geo-config", methods=["GET"])
@handle_api_exception
def get_geo_configuration():
    """Get geographic configuration for map-based address selection

    This is a public endpoint - geo configuration is public reference data.

    Query params:
    - lang: Language code (en, uz, ru) - default: en

    Returns:
    - center: Tashkent city center coordinates {latitude, longitude} (map-centering hint)
    - polygon: Delivery coverage area as [lat, lng] pairs (single source of truth)
    - districts: List of districts with keys and localized names
    """
    language = request.args.get("lang", "en")

    # Validate language
    if language not in ["en", "uz", "ru"]:
        language = "en"

    config = get_geo_config(language)

    return success_response(
        data={
            "center": config["center"],
            "polygon": config.get("polygon"),
            "districts": config["districts"],
            "region": "tashkent_city",
            "region_name": get_translation("api.addresses.region.tashkent_city"),
        }
    )
