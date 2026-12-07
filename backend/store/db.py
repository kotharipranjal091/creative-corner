from functools import lru_cache
from pymongo import MongoClient, ASCENDING, DESCENDING, TEXT
from django.conf import settings

@lru_cache(maxsize=1)
def client():
    return MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=5000, tz_aware=True)

def db():
    return client()[settings.MONGODB_DATABASE]

def ensure_indexes():
    d = db()
    for col, field in [("users","email"),("categories","slug"),("products","slug"),("products","sku"),
                       ("orders","order_number"),("events","slug"),("coupons","code")]:
        d[col].create_index(field, unique=True)
    d.products.create_index([("name", TEXT), ("description", TEXT), ("tags", TEXT), ("sku", TEXT)])
    d.products.create_index([("category_slug", ASCENDING), ("is_active", ASCENDING), ("mrp", ASCENDING)])
    d.products.create_index([("is_active", ASCENDING), ("stock_qty", ASCENDING)])
    d.events.create_index([("active", ASCENDING), ("start_at", ASCENDING), ("end_at", ASCENDING), ("priority", DESCENDING)])
    d.bundle_offers.create_index("active")
    d.carts.create_index("session_id", unique=True)
    d.carts.create_index("updated_at", expireAfterSeconds=1209600, partialFilterExpression={"guest": True})
    d.carts.create_index("user_id", unique=True, sparse=True)
    d.orders.create_index([("customer_id", ASCENDING), ("created_at", DESCENDING)])
    d.orders.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
    d.addresses.create_index([("user_id", ASCENDING), ("is_default", DESCENDING)])
    d.wishlists.create_index("user_id", unique=True)
    d.reviews.create_index([("product_id", ASCENDING), ("status", ASCENDING)])
    d.audit_logs.create_index([("created_at", DESCENDING)])
    d.password_resets.create_index("expires_at", expireAfterSeconds=0)
    d.email_verifications.create_index("expires_at", expireAfterSeconds=0)
    d.cod_otps.create_index("expires_at", expireAfterSeconds=0)
    d.coupon_uses.create_index([("coupon_id", ASCENDING), ("user_id", ASCENDING)])
    d.return_requests.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
    d.bulk_inquiries.create_index([("status", ASCENDING), ("created_at", DESCENDING)])
    d.webhook_events.create_index("event_id", unique=True, sparse=True)
    d.payment_attempts.create_index("razorpay_order_id", unique=True)
    d.invoices.create_index("order_id", unique=True)
    d.login_sessions.create_index("sid_hash", unique=True)
    d.login_sessions.create_index("user_id")
    d.login_sessions.create_index("expires_at", expireAfterSeconds=0)

_indexes_ready = False

def ensure_indexes_once():
    """Create indexes on the first request of each process only, not on every page view."""
    global _indexes_ready
    if not _indexes_ready:
        ensure_indexes()
        _indexes_ready = True
