import hashlib, secrets
from datetime import timedelta
from functools import wraps
from django.conf import settings
from django.contrib import messages
from django.shortcuts import redirect
from .db import db
from .services import now, oid

STAFF_ROLES = ("superadmin", "admin", "merchandiser", "fulfillment")
ROLE_LABELS = {"superadmin": "Super admin", "admin": "Store admin", "merchandiser": "Merchandiser", "fulfillment": "Fulfillment"}


def _sid_hash(sid):
    return hashlib.sha256(sid.encode()).hexdigest()


def start_login(request, user):
    """Sign a user in. Each login gets a server-side record, so logout and password resets
    really end the session even though the session itself lives in a signed cookie."""
    request.session.cycle_key()
    sid = secrets.token_urlsafe(32)
    db().login_sessions.insert_one({"sid_hash": _sid_hash(sid), "user_id": str(user["_id"]), "created_at": now(),
        "expires_at": now() + timedelta(seconds=settings.SESSION_COOKIE_AGE), "ip": request.META.get("REMOTE_ADDR")})
    request.session["sid"] = sid
    request.session["user_id"] = str(user["_id"])
    request.session["user_name"] = user["name"]
    request.session["role"] = user.get("role", "customer")
    request.session["auth_version"] = user.get("auth_version", 0)


def end_login(request):
    sid = request.session.get("sid")
    if sid:
        db().login_sessions.delete_one({"sid_hash": _sid_hash(sid)})
    request.session.flush()


def end_all_sessions(user_id):
    db().login_sessions.delete_many({"user_id": str(user_id)})


def user_doc(request):
    if hasattr(request, "_cc_user"):
        return request._cc_user
    user = None
    sid = request.session.get("sid")
    if request.session.get("user_id") and sid:
        live = db().login_sessions.find_one({"sid_hash": _sid_hash(sid), "user_id": str(request.session["user_id"]), "expires_at": {"$gt": now()}})
        if live:
            user = db().users.find_one({"_id": oid(request.session["user_id"])})
            if not user or user.get("is_active", True) is False or user.get("auth_version", 0) != request.session.get("auth_version", 0):
                user = None
    if user is None and request.session.get("user_id"):
        request.session.flush()
    elif user is not None:
        request.session["role"] = user.get("role", "customer")  # keep in sync if a superadmin changes it
    request._cc_user = user
    return user


def is_staff(user):
    return bool(user) and user.get("role") in STAFF_ROLES


def role_required(*roles):
    """Admin-panel guard: send anonymous users to the admin login and block roles not listed."""
    def deco(fn):
        @wraps(fn)
        def wrapped(request, *args, **kwargs):
            user = user_doc(request)
            if not user:
                return redirect(f"/admin-panel/login/?next={request.path}")
            if not is_staff(user):
                messages.error(request, "That area is for store staff only.")
                return redirect("home")
            if user.get("role") not in roles:
                messages.error(request, "Your role does not have access to that section.")
                return redirect("admin_dashboard")
            request.staff = user
            return fn(request, *args, **kwargs)
        return wrapped
    return deco
