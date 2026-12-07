import re
from django.conf import settings
from django.contrib.auth.hashers import make_password
from bson import ObjectId
from .db import db
from .services import now


def ensure_superadmin():
    """Create the first superadmin from environment settings; never reset an existing password."""
    email = settings.ADMIN_EMAIL
    password = settings.ADMIN_PASSWORD
    if not email or not password:
        raise ValueError("Set ADMIN_EMAIL and ADMIN_PASSWORD in your .env before running setup_admin.")
    if len(password) < 12 or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password) or not re.search(r"\d", password) or not re.search(r"[^A-Za-z0-9]", password):
        raise ValueError("ADMIN_PASSWORD must be at least 12 characters and include uppercase, lowercase, number and symbol.")
    existing = db().users.find_one({"email": email})
    if existing:
        if existing.get("role") != "superadmin":
            raise ValueError(f"{email} already exists but is not a superadmin. Choose a different ADMIN_EMAIL or promote the account deliberately.")
        return existing, False
    user_id = ObjectId()
    user = {
        "_id": user_id, "id": str(user_id), "name": settings.ADMIN_NAME or "Store Administrator",
        "email": email, "phone": settings.ADMIN_PHONE, "password": make_password(password),
        "role": "superadmin", "is_verified": True, "is_active": True, "auth_version": 0,
        "failed_logins": 0, "created_at": now(),
    }
    db().users.insert_one(user)
    return user, True
