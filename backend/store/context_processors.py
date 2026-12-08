from decimal import Decimal
from django.conf import settings
from .db import db
from .services import branding_settings


def store_context(request):
    try:
        key = request.session.get("cart_session_id")
        cart = db().carts.find_one({"session_id": key}, {"items": 1}) if key else None
        if not cart and request.session.get("user_id"):
            cart = db().carts.find_one({"user_id": str(request.session["user_id"])}, {"items": 1})
        count = sum(int(x.get("qty", 0)) for x in (cart or {}).get("items", []))
    except Exception:
        count = 0
    try:
        b = branding_settings()
    except Exception:
        b = {}
    first_name = (request.session.get("user_name") or "").strip().split(" ")[0]
    return {"cart_count": count, "user_first_name": first_name, "brand_logo_v": b.get("logo_v"), "brand_favicon_v": b.get("favicon_v"), "hero_image": b.get("hero_image"), "store_name": settings.STORE_NAME, "razorpay_enabled": bool(settings.RAZORPAY_KEY_ID),
        "free_shipping_threshold": Decimal(str(settings.FREE_SHIPPING_THRESHOLD)), "gift_wrap_fee": Decimal(str(settings.GIFT_WRAP_FEE)),
        "grievance_officer_name": settings.GRIEVANCE_OFFICER_NAME, "grievance_officer_email": settings.GRIEVANCE_OFFICER_EMAIL}
