"""Admin panel: a separate back-office with its own login, layout and role-based sections."""
import csv, io, re, json, secrets
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from bson import ObjectId
from bson.decimal128 import Decimal128
from pymongo.errors import DuplicateKeyError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password
from django.core.files.storage import default_storage
from django.http import HttpResponse, FileResponse, Http404
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from .db import db, ensure_indexes_once
from .auth import (user_doc, role_required, start_login, end_all_sessions, is_staff, STAFF_ROLES, ROLE_LABELS)
from .services import (now, oid, audit, email_user, create_token, record_order_transition, calculate_gst, store_invoice,
    refund_paid_order, restore_stock, cancel_order_and_restock, safe_url, save_upload, to_decimal, cod_settings, ORDER_TRANSITIONS)

IST = ZoneInfo("Asia/Kolkata")
ALL = STAFF_ROLES
ADMINS = ("superadmin", "admin")
CATALOG = ("superadmin", "admin", "merchandiser")
FULFIL = ("superadmin", "admin", "fulfillment")
ORDER_STATUSES = list(ORDER_TRANSITIONS)

# (url name, label, icon, roles allowed)
NAV = [
    ("admin_dashboard", "Dashboard", "◧", ALL),
    ("admin_orders", "Orders", "▤", FULFIL),
    ("admin_products", "Products", "◫", CATALOG),
    ("admin_categories", "Categories", "◇", CATALOG),
    ("admin_campaigns", "Offers & coupons", "✦", CATALOG),
    ("admin_returns", "Returns & reviews", "↺", ADMINS),
    ("admin_inquiries", "Bulk inquiries", "✉", ADMINS),
    ("admin_cod", "COD settings", "₹", ADMINS),
    ("admin_branding", "Branding", "✿", ADMINS),
    ("admin_analytics", "Analytics & GST", "▲", ADMINS),
    ("admin_audit", "Audit trail", "☰", ADMINS),
    ("admin_staff", "Staff access", "☺", ("superadmin",)),
]


def admin_render(request, template, context, active):
    staff = request.staff
    role = staff.get("role")
    d = db()
    badges = {}
    if role in FULFIL:
        badges["admin_orders"] = d.orders.count_documents({"status": {"$in": ["Confirmed", "Processing", "Packing"]}})
    if role in ADMINS:
        badges["admin_returns"] = d.return_requests.count_documents({"status": "Pending Review"}) + d.reviews.count_documents({"status": "pending"})
        badges["admin_inquiries"] = d.bulk_inquiries.count_documents({"status": "New"})
    nav = [{"url": reverse(name), "label": label, "icon": icon, "active": name == active, "badge": badges.get(name)}
           for name, label, icon, roles in NAV if role in roles]
    context.update({"nav": nav, "staff": staff, "role_label": ROLE_LABELS.get(role, role), "can": {
        "catalog": role in CATALOG, "fulfil": role in FULFIL, "admin": role in ADMINS, "superadmin": role == "superadmin"}})
    return render(request, template, context)


def back(request, fallback):
    target = request.POST.get("next") or request.META.get("HTTP_REFERER", "")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return redirect(fallback)


def parse_ist(value):
    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=IST).astimezone(timezone.utc)


def dec_field(post, name, default=None, minimum=None, maximum=None, label=None):
    raw = (post.get(name) or "").strip()
    if raw == "":
        if default is None:
            raise ValueError(f"{label or name} is required.")
        raw = str(default)
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"{label or name} must be a number.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label or name} cannot be below {minimum}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label or name} cannot exceed {maximum}.")
    return value


def int_field(post, name, default=0, minimum=None, label=None):
    raw = (post.get(name) or "").strip()
    try:
        value = int(raw) if raw else int(default)
    except ValueError:
        raise ValueError(f"{label or name} must be a whole number.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label or name} cannot be below {minimum}.")
    return value


# ---------------------------------------------------------------- login

def admin_login(request):
    from .views import authenticate
    user = user_doc(request)
    if user and is_staff(user):
        return redirect("admin_dashboard")
    if request.method == "POST":
        found, error = authenticate(request, request.POST.get("email", "").strip().lower(), request.POST.get("password", ""))
        if error:
            messages.error(request, error)
        elif not is_staff(found):
            messages.error(request, "This login is for store staff. Customers can sign in on the shop.")
        else:
            start_login(request, found)
            audit(found["_id"], "auth.admin_login", "user", found["_id"], ip=request.META.get("REMOTE_ADDR"))
            target = request.GET.get("next", "")
            if target.startswith("/admin-panel/") and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
                return redirect(target)
            return redirect("admin_dashboard")
    return render(request, "adminpanel/login.html")


# ---------------------------------------------------------------- dashboard

@role_required(*ALL)
def dashboard(request):
    ensure_indexes_once()
    d = db()
    today = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    paid_statuses = {"$nin": ["Cancelled", "Payment Failed", "Pending Payment", "Pending COD Verification"]}
    todays = list(d.orders.find({"created_at": {"$gte": today}, "status": paid_statuses}, {"pricing": 1}))
    stats = {
        "orders_today": len(todays),
        "revenue_today": sum((to_decimal(o["pricing"]["grand_total"]) for o in todays), Decimal("0")),
        "open_orders": d.orders.count_documents({"status": {"$in": ["Confirmed", "Processing", "Packing"]}}),
        "products": d.products.count_documents({"is_active": True}),
        "customers": d.users.count_documents({"role": "customer"}),
        "returns": d.return_requests.count_documents({"status": "Pending Review"}),
        "reviews": d.reviews.count_documents({"status": "pending"}),
        "inquiries": d.bulk_inquiries.count_documents({"status": "New"}),
    }
    return admin_render(request, "adminpanel/dashboard.html", {
        "stats": stats,
        "recent_orders": list(d.orders.find().sort("created_at", -1).limit(8)),
        "low_stock": list(d.products.find({"is_active": True, "$expr": {"$lte": ["$stock_qty", {"$ifNull": ["$reorder_threshold", 0]}]}}).limit(10)),
        "cod": cod_settings(), "cod_pins": d.serviceable_pincodes.count_documents({"active": True}),
    }, "admin_dashboard")


# ---------------------------------------------------------------- orders

@role_required(*FULFIL)
def orders(request):
    query = {}
    status = request.GET.get("status", "")
    if status == "open":
        query["status"] = {"$in": ["Confirmed", "Processing", "Packing"]}
    elif status:
        query["status"] = status
    if request.GET.get("payment_method"):
        query["payment_method"] = request.GET["payment_method"]
    term = request.GET.get("q", "").strip()
    if term:
        rx = {"$regex": re.escape(term), "$options": "i"}
        query["$or"] = [{"order_number": rx}, {"customer_name": rx}, {"phone": rx}]
    rows = list(db().orders.find(query).sort("created_at", -1).limit(200))
    for o in rows:
        o["next_statuses"] = sorted(ORDER_TRANSITIONS.get(o.get("status"), set()) - {"Return Requested", "Return Approved", "Return Rejected", "Returned", "Confirmed", "Payment Failed"})
    return admin_render(request, "adminpanel/orders.html", {"orders": rows, "statuses": ORDER_STATUSES, "f": request.GET}, "admin_orders")


@role_required(*FULFIL)
def order_detail(request, order_id):
    order = db().orders.find_one({"_id": oid(order_id)})
    if not order:
        raise Http404
    order["next_statuses"] = sorted(ORDER_TRANSITIONS.get(order.get("status"), set()) - {"Return Requested", "Return Approved", "Return Rejected", "Returned", "Confirmed", "Payment Failed"})
    customer = db().users.find_one({"_id": oid(order.get("customer_id"))}, {"name": 1, "email": 1, "phone": 1})
    return admin_render(request, "adminpanel/order_detail.html", {"order": order, "customer": customer, "returns": list(db().return_requests.find({"order_id": str(order["_id"])}))}, "admin_orders")


@role_required(*FULFIL)
@require_POST
def update_order_status(request, order_id):
    order = db().orders.find_one({"_id": oid(order_id)})
    if not order:
        raise Http404
    status = request.POST.get("status", "")
    actor = request.staff["_id"]
    try:
        # Validate first: nothing (stock, refunds, tracking) changes unless the move is allowed.
        if status not in ORDER_TRANSITIONS.get(order.get("status"), set()) or status in ("Return Requested", "Return Approved", "Return Rejected", "Returned"):
            raise ValueError(f"An order in '{order.get('status')}' cannot be moved to '{status}'.")
        if status == "Cancelled":
            cancel_order_and_restock(order, actor, request.POST.get("remarks", "") or "Cancelled by store")
        else:
            delivery = None
            if status == "Shipped":
                carrier = request.POST.get("carrier", "").strip(); awb = request.POST.get("awb", "").strip()
                if not carrier or not awb:
                    raise ValueError("Enter the delivery partner name and AWB/tracking reference.")
                raw_url = request.POST.get("tracking_url", "").strip()
                if raw_url and not safe_url(raw_url):
                    raise ValueError("Tracking URL must start with http:// or https://")
                delivery = {"carrier": carrier, "awb": awb, "edd": request.POST.get("edd", ""), "tracking_url": safe_url(raw_url)}
            record_order_transition(order, status, actor, request.POST.get("remarks", ""))
            if delivery:
                db().orders.update_one({"_id": order["_id"]}, {"$set": {"manual_delivery_details": delivery}})
            if status == "RTO":
                db().users.update_one({"_id": oid(order["customer_id"])}, {"$inc": {"rto_refusals": 1}})
            if status == "Delivered":
                if order.get("payment_method") == "COD":
                    db().orders.update_one({"_id": order["_id"]}, {"$set": {"payment_status": "paid"}})
                store_invoice(db().orders.find_one({"_id": order["_id"]}))
        customer = db().users.find_one({"_id": oid(order["customer_id"])})
        if customer:
            email_user(f"Order update: {order['order_number']}", f"Your order status is now {status}.", customer.get("email"))
        messages.success(request, f"{order['order_number']} moved to {status}.")
    except Exception as e:
        messages.error(request, str(e))
    return back(request, "admin_orders")


@role_required(*FULFIL)
def packing_slip(request, order_id):
    order = db().orders.find_one({"_id": oid(order_id)})
    if not order:
        raise Http404
    return render(request, "store/packing_slip.html", {"order": order})


# ---------------------------------------------------------------- products

@role_required(*CATALOG)
def products(request):
    query = {}
    term = request.GET.get("q", "").strip()
    if term:
        rx = {"$regex": re.escape(term), "$options": "i"}
        query["$or"] = [{"name": rx}, {"sku": rx}]
    if request.GET.get("category"):
        query["category_slug"] = request.GET["category"]
    state = request.GET.get("state", "")
    if state == "active":
        query["is_active"] = True
    elif state == "archived":
        query["is_active"] = False
    elif state == "low":
        query["$expr"] = {"$lte": ["$stock_qty", {"$ifNull": ["$reorder_threshold", 0]}]}
    rows = list(db().products.find(query).sort("name", 1).limit(300))
    return admin_render(request, "adminpanel/products.html", {"products": rows, "categories": list(db().categories.find().sort("display_order", 1)), "f": request.GET}, "admin_products")


def _product_form(request, product):
    product = product or {"is_returnable": True, "moq": 1, "reorder_threshold": 5, "gst_rate": "12", "country_of_origin": "India", "cost_floor": "1"}
    return admin_render(request, "adminpanel/product_form.html", {
        "product": product,
        "categories": list(db().categories.find().sort("display_order", 1)),
        "images_text": "\n".join(product.get("images", [])),
        "tags_text": ", ".join(product.get("tags", [])),
        "attributes_json": product.get("attributes_json") or json.dumps(product.get("attributes", {}), default=str, indent=2),
        "variants_json": product.get("variants_json") or json.dumps(product.get("variants", []), default=str, indent=2),
        "tier_prices_json": product.get("tier_prices_json") or json.dumps(product.get("tier_prices", []), default=str, indent=2),
        "gst_rates": ["0", "5", "12", "18", "28"],
    }, "admin_products")


@role_required(*CATALOG)
def product_new(request):
    return _product_form(request, None)


@role_required(*CATALOG)
def edit_product(request, product_id):
    product = db().products.find_one({"_id": oid(product_id)})
    if not product:
        raise Http404
    product["id"] = str(product["_id"])
    return _product_form(request, product)


def _json_field(post, name, kind):
    raw = (post.get(name) or "").strip() or ("{}" if kind is dict else "[]")
    try:
        value = json.loads(raw)
    except ValueError as e:
        raise ValueError(f"{name.replace('_json', '').replace('_', ' ').title()} is not valid JSON: {e}")
    if not isinstance(value, kind):
        raise ValueError(f"{name.replace('_json', '').replace('_', ' ').title()} must be a JSON {'object' if kind is dict else 'list'}.")
    return value


@role_required(*CATALOG)
@require_POST
def save_product(request):
    post = request.POST
    product_id = post.get("product_id")
    existing = db().products.find_one({"_id": oid(product_id)}) if product_id else None
    if product_id and not existing:
        messages.error(request, "Product not found."); return redirect("admin_products")
    try:
        name = post.get("name", "").strip()
        if not name:
            raise ValueError("Product name is required.")
        mrp = dec_field(post, "mrp", minimum=Decimal("0.01"), label="MRP")
        floor = dec_field(post, "cost_floor", default="1", minimum=Decimal("1"), label="Cost floor")
        if floor > mrp:
            raise ValueError("Cost floor cannot be higher than MRP.")
        stock = int_field(post, "stock_qty", minimum=0, label="Stock")
        gst_rate = post.get("gst_rate", "12")
        if gst_rate not in ("0", "5", "12", "18", "28"):
            raise ValueError("Choose a valid GST rate.")
        category_slug = post.get("category_slug", "")
        if not db().categories.find_one({"slug": category_slug}):
            raise ValueError("Choose a valid category.")
        images = [x.strip() for x in post.get("images", "").splitlines() if x.strip()]
        bad = [x for x in images if not safe_url(x)]
        if bad:
            raise ValueError("Image URLs must start with http:// or https://")
        images += [save_upload(f, "products") for f in request.FILES.getlist("image_files")]
        card_image = save_upload(request.FILES.get("card_image_file"), "products") or safe_url(post.get("card_image"))
        if post.get("card_image", "").strip() and not card_image:
            raise ValueError("Card image URL must start with http:// or https://")
        variants = _json_field(post, "variants_json", list)
        tiers = _json_field(post, "tier_prices_json", list)
        doc = {"name": name, "sku": post.get("sku", "").strip() or (existing or {}).get("sku") or secrets.token_hex(4).upper(),
            "category_slug": category_slug, "description": post.get("description", ""), "mrp": Decimal128(str(mrp)), "stock_qty": stock,
            "moq": int_field(post, "moq", 1, minimum=1, label="MOQ"), "reorder_threshold": int_field(post, "reorder_threshold", 5, minimum=0, label="Reorder threshold"),
            "gst_rate": gst_rate, "hsn": post.get("hsn", "").strip(), "country_of_origin": post.get("country_of_origin", "India").strip() or "India",
            "attributes": _json_field(post, "attributes_json", dict), "variants": variants, "tier_prices": tiers,
            "tags": [x.strip() for x in post.get("tags", "").split(",") if x.strip()], "images": images[:8], "card_image": card_image,
            "is_customized": post.get("is_customized") == "on", "is_fragile": post.get("is_fragile") == "on",
            "is_returnable": post.get("is_returnable") == "on", "is_perishable": post.get("is_perishable") == "on",
            "weight_kg": str(dec_field(post, "weight_kg", "0", minimum=0, label="Weight")), "length_cm": str(dec_field(post, "length_cm", "0", minimum=0, label="Length")),
            "width_cm": str(dec_field(post, "width_cm", "0", minimum=0, label="Width")), "height_cm": str(dec_field(post, "height_cm", "0", minimum=0, label="Height")),
            "cost_floor": str(floor), "updated_at": now()}
        old_variants = {str(v.get("id")): v for v in (existing or {}).get("variants", [])}
        for variant in variants:
            if not isinstance(variant, dict):
                raise ValueError("Each variant must be a JSON object.")
            variant.setdefault("id", secrets.token_hex(6))
            variant["stock_qty"] = int(variant.get("stock_qty", 0) or 0)
            old = old_variants.get(str(variant["id"]))
            reserved = int((old or {}).get("reserved_qty", 0) or 0)
            if variant["stock_qty"] < reserved:
                raise ValueError(f"Variant {variant.get('label', variant['id'])} stock cannot be lower than its {reserved} reserved units.")
            variant["reserved_qty"] = reserved
            if variant.get("mrp") not in (None, ""):
                variant["mrp"] = Decimal128(str(Decimal(str(variant["mrp"]))))
        for tier in tiers:
            if not isinstance(tier, dict) or "min_qty" not in tier or "unit_price" not in tier:
                raise ValueError("Each tier price needs min_qty and unit_price.")
            tier["min_qty"] = int(tier["min_qty"]); tier["unit_price"] = Decimal128(str(Decimal(str(tier["unit_price"]))))
        if existing:
            reserved = int(existing.get("reserved_qty", 0) or 0)
            if stock < reserved:
                raise ValueError(f"Stock cannot be lower than {reserved} units currently reserved for checkout.")
            # Keep the URL, creation date and archive state when editing.
            db().products.update_one({"_id": existing["_id"]}, {"$set": doc})
            audit(request.staff["_id"], "product.updated", "product", existing["_id"], {"name": name})
            messages.success(request, f"Saved {name}.")
            pid = existing["_id"]
        else:
            pid = ObjectId()
            doc.update({"_id": pid, "id": str(pid), "slug": f"{slugify(name)}-{secrets.token_hex(2)}", "reserved_qty": 0, "is_active": True, "created_at": now()})
            db().products.insert_one(doc)
            audit(request.staff["_id"], "product.created", "product", pid, {"name": name})
            messages.success(request, f"Created {name}.")
        if stock <= doc["reorder_threshold"] and (not existing or int(existing.get("stock_qty", 0)) > doc["reorder_threshold"]):
            for admin in db().users.find({"role": {"$in": list(ADMINS)}, "is_active": True}):
                email_user("Creative Corner low-stock alert", f"{name} has only {stock} units remaining.", admin.get("email"))
        return redirect("admin_edit_product", product_id=str(pid))
    except DuplicateKeyError:
        messages.error(request, "That SKU is already used by another product.")
    except Exception as e:
        messages.error(request, f"Could not save product: {e}")
    # Re-show the form with what was typed so nothing is lost.
    draft = dict(existing or {}, **{k: v for k, v in post.items() if k not in ("csrfmiddlewaretoken",)})
    draft["images"] = [x.strip() for x in post.get("images", "").splitlines() if x.strip()]
    draft["tags"] = [x.strip() for x in post.get("tags", "").split(",") if x.strip()]
    for flag in ("is_customized", "is_fragile", "is_returnable", "is_perishable"):
        draft[flag] = post.get(flag) == "on"
    if existing:
        draft["id"] = str(existing["_id"])
    response = _product_form(request, draft)
    return response


@role_required(*CATALOG)
@require_POST
def toggle_product(request, product_id):
    p = db().products.find_one({"_id": oid(product_id)})
    if p:
        active = not p.get("is_active", True)
        db().products.update_one({"_id": p["_id"]}, {"$set": {"is_active": active, "updated_at": now()}})
        audit(request.staff["_id"], "product.activated" if active else "product.archived", "product", product_id)
        messages.success(request, f"{p['name']} {'restored' if active else 'archived'}.")
    return back(request, "admin_products")


@role_required(*ADMINS)
def export_products(request):
    response = HttpResponse(content_type="text/csv"); response["Content-Disposition"] = 'attachment; filename="creative-corner-products.csv"'
    w = csv.writer(response); cols = ("sku", "name", "category_slug", "mrp", "stock_qty", "moq", "gst_rate", "hsn", "description", "is_active")
    w.writerow(cols)
    for p in db().products.find():
        w.writerow([p.get(k, "") for k in cols])
    return response


@role_required(*ADMINS)
@require_POST
def import_products(request):
    upload = request.FILES.get("csv_file")
    if not upload:
        messages.error(request, "Choose a CSV or XLSX file."); return redirect("admin_products")
    try:
        if upload.name.lower().endswith(".xlsx"):
            from openpyxl import load_workbook
            ws = load_workbook(upload, data_only=True, read_only=True).active
            raw = list(ws.iter_rows(values_only=True)); headers = [str(x or "").strip() for x in raw[0]]
            rows = [{k: ("" if v is None else str(v)) for k, v in zip(headers, r)} for r in raw[1:] if any(v is not None for v in r)]
        else:
            rows = list(csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig"))))
    except Exception as e:
        messages.error(request, f"Could not read the file: {e}"); return redirect("admin_products")
    categories = {c["slug"] for c in db().categories.find({}, {"slug": 1})}
    created = updated = 0; errors = []
    for line, row in enumerate(rows, start=2):
        try:
            name = (row.get("name") or "").strip(); sku = (row.get("sku") or "").strip()
            price = Decimal(str(row.get("mrp") or "0").strip()); stock = int(float(str(row.get("stock_qty") or "0").strip()))
            if not name or not sku or price <= 0 or stock < 0:
                raise ValueError("name, sku, mrp > 0 and stock_qty ≥ 0 are required")
            category = (row.get("category_slug") or "general-gifts").strip()
            if category not in categories:
                raise ValueError(f"unknown category_slug '{category}'")
            gst = str(row.get("gst_rate") or "12").strip().replace(".0", "")
            if gst not in ("0", "5", "12", "18", "28"):
                raise ValueError(f"invalid gst_rate '{gst}'")
            fields = {"name": name, "category_slug": category, "mrp": Decimal128(str(price)), "stock_qty": stock,
                "moq": max(1, int(float(row.get("moq") or 1))), "gst_rate": gst, "hsn": str(row.get("hsn") or "").strip(),
                "description": row.get("description") or "", "updated_at": now()}
            existing = db().products.find_one({"sku": sku})
            if existing:
                reserved = int(existing.get("reserved_qty", 0) or 0)
                if stock < reserved:
                    raise ValueError(f"stock cannot be lower than {reserved} reserved units")
                db().products.update_one({"_id": existing["_id"]}, {"$set": fields}); updated += 1
            else:
                _id = ObjectId()
                fields.update({"_id": _id, "id": str(_id), "sku": sku, "slug": f"{slugify(name)}-{slugify(sku)}", "reserved_qty": 0, "is_active": True,
                    "created_at": now(), "attributes": {}, "variants": [], "tier_prices": [], "images": [], "tags": [], "is_returnable": True, "reorder_threshold": 5})
                db().products.insert_one(fields); created += 1
        except Exception as e:
            errors.append(f"Line {line}: {e}")
    audit(request.staff["_id"], "product.import", "product", "bulk", {"created": created, "updated": updated, "errors": len(errors)})
    messages.success(request, f"Import finished: {created} created, {updated} updated, {len(errors)} skipped.")
    for e in errors[:10]:
        messages.error(request, e)
    return redirect("admin_products")


# ---------------------------------------------------------------- categories

@role_required(*CATALOG)
def categories(request):
    cats = list(db().categories.find().sort("display_order", 1))
    counts = {r["_id"]: r["n"] for r in db().products.aggregate([{"$group": {"_id": "$category_slug", "n": {"$sum": 1}}}])}
    for c in cats:
        c["product_count"] = counts.get(c["slug"], 0)
    editing = next((c for c in cats if c["slug"] == request.GET.get("edit")), None)
    return admin_render(request, "adminpanel/categories.html", {"categories": cats, "editing": editing}, "admin_categories")


@role_required(*CATALOG)
@require_POST
def save_category(request):
    name = request.POST.get("name", "").strip()
    if not name:
        messages.error(request, "Category name is required."); return redirect("admin_categories")
    slug = request.POST.get("slug", "").strip() or slugify(name)
    banner = request.POST.get("banner_image", "").strip()
    try:
        if request.FILES.get("banner_file"):
            banner = save_upload(request.FILES["banner_file"], "categories")
    except ValueError as exc:
        messages.error(request, str(exc)); return redirect("admin_categories")
    if banner and not safe_url(banner):
        messages.error(request, "Banner image URL must start with http:// or https://"); return redirect("admin_categories")
    try:
        order = int(request.POST.get("display_order") or 0)
    except ValueError:
        order = 0
    _id = ObjectId()
    db().categories.update_one({"slug": slug}, {"$set": {"name": name, "parent_slug": request.POST.get("parent_slug") or None, "banner_image": banner,
        "display_order": order, "updated_at": now()}, "$setOnInsert": {"_id": _id, "id": str(_id), "slug": slug, "active": True, "created_at": now()}}, upsert=True)
    audit(request.staff["_id"], "category.saved", "category", slug)
    messages.success(request, f"Saved category {name}.")
    return redirect("admin_categories")


@role_required(*CATALOG)
@require_POST
def toggle_category(request, category_id):
    category = db().categories.find_one({"id": category_id}) or (db().categories.find_one({"_id": oid(category_id)}) if oid(category_id) else None)
    if category:
        active = not category.get("active", True)
        db().categories.update_one({"_id": category["_id"]}, {"$set": {"active": active, "updated_at": now()}})
        audit(request.staff["_id"], "category.toggled", "category", category_id, {"active": active})
    return redirect("admin_categories")


# ---------------------------------------------------------------- offers: events, bundles, coupons

@role_required(*CATALOG)
def campaigns(request):
    d = db()
    return admin_render(request, "adminpanel/campaigns.html", {
        "events": list(d.events.find().sort("start_at", -1)), "bundles": list(d.bundle_offers.find().sort("created_at", -1)),
        "coupons": list(d.coupons.find().sort("created_at", -1)), "categories": list(d.categories.find().sort("display_order", 1)),
        "now": now()}, "admin_campaigns")


@role_required(*CATALOG)
@require_POST
def save_event(request):
    try:
        name = request.POST.get("name", "").strip()
        if not name:
            raise ValueError("Event name is required.")
        start = parse_ist(request.POST.get("start_at")); end = parse_ist(request.POST.get("end_at"))
        if not start or not end:
            raise ValueError("Start and end are required.")
        if end <= start:
            raise ValueError("End must be after start.")
        dtype = request.POST.get("discount_type", "percent")
        if dtype not in ("percent", "flat", "capped_percent"):
            raise ValueError("Choose a discount type.")
        value = dec_field(request.POST, "discount_value", minimum=Decimal("0.01"), maximum=None if dtype == "flat" else Decimal("100"), label="Discount value")
        cap = request.POST.get("discount_cap", "").strip()
        if cap:
            cap = str(dec_field(request.POST, "discount_cap", minimum=Decimal("0"), label="Discount cap"))
        for field in ("desktop_banner", "mobile_banner"):
            if request.POST.get(field, "").strip() and not safe_url(request.POST[field]):
                raise ValueError("Banner URLs must start with http:// or https://")
        uploaded = {f: save_upload(request.FILES[f + "_file"], "banners") for f in ("desktop_banner", "mobile_banner") if request.FILES.get(f + "_file")}
        product_ids = [x.strip() for x in request.POST.get("product_ids_csv", "").split(",") if x.strip()]
        if any(not oid(x) for x in product_ids):
            raise ValueError("Product IDs must be valid product IDs (copy them from the Products page).")
        slug = slugify(name)
        _id = ObjectId()
        event = {"name": name, "start_at": start, "end_at": end, "discount_type": dtype, "discount_value": str(value), "discount_cap": cap or None,
            "priority": int_field(request.POST, "priority", 1, label="Priority"),
            "override_discount_cap": request.staff.get("role") == "superadmin" and request.POST.get("override_discount_cap") == "on",
            "category_slugs": request.POST.getlist("category_slugs"), "product_ids": product_ids,
            "desktop_banner": uploaded.get("desktop_banner") or safe_url(request.POST.get("desktop_banner")), "mobile_banner": uploaded.get("mobile_banner") or safe_url(request.POST.get("mobile_banner")), "updated_at": now()}
        if not event["category_slugs"] and not product_ids:
            raise ValueError("Choose at least one category or product for the event.")
        db().events.update_one({"slug": slug}, {"$set": event, "$setOnInsert": {"_id": _id, "id": str(_id), "slug": slug, "active": True, "created_at": now()}}, upsert=True)
        audit(request.staff["_id"], "event.saved", "event", slug)
        messages.success(request, f"Festive event '{name}' saved.")
    except Exception as e:
        messages.error(request, f"Event not saved: {e}")
    return redirect("admin_campaigns")


@role_required(*CATALOG)
@require_POST
def toggle_event(request, event_id):
    e = db().events.find_one({"id": event_id})
    if e:
        db().events.update_one({"_id": e["_id"]}, {"$set": {"active": not e.get("active", True), "updated_at": now()}})
        audit(request.staff["_id"], "event.toggled", "event", event_id)
    return redirect("admin_campaigns")


@role_required(*CATALOG)
@require_POST
def save_bundle(request):
    try:
        name = request.POST.get("name", "").strip()
        product_ids = list(dict.fromkeys(v.strip() for v in request.POST.get("product_ids_csv", "").split(",") if v.strip()))
        dtype = request.POST.get("discount_type", "percent")
        if not name or len(product_ids) < 2 or any(not oid(v) for v in product_ids):
            raise ValueError("Enter a bundle name and at least two valid product IDs.")
        if dtype not in ("percent", "flat"):
            raise ValueError("Choose a discount type.")
        value = dec_field(request.POST, "discount_value", minimum=Decimal("0.01"), maximum=Decimal("100") if dtype == "percent" else None, label="Discount value")
        found = db().products.count_documents({"_id": {"$in": [oid(v) for v in product_ids]}, "is_active": True})
        if found != len(product_ids):
            raise ValueError("Every bundle product must exist and be active.")
        bundle = {"id": secrets.token_hex(12), "name": name, "product_ids": product_ids, "active": True,
            "discount_type": dtype, "discount_value": str(value), "created_at": now(), "updated_at": now()}
        db().bundle_offers.insert_one(bundle)
        audit(request.staff["_id"], "bundle.created", "bundle", bundle["id"], {"name": name})
        messages.success(request, "Bundle offer created.")
    except Exception as exc:
        messages.error(request, f"Bundle not saved: {exc}")
    return redirect("admin_campaigns")


@role_required(*CATALOG)
@require_POST
def toggle_bundle(request, bundle_id):
    b = db().bundle_offers.find_one({"id": bundle_id})
    if b:
        db().bundle_offers.update_one({"_id": b["_id"]}, {"$set": {"active": not b.get("active", True), "updated_at": now()}})
        audit(request.staff["_id"], "bundle.toggled", "bundle", bundle_id)
    return redirect("admin_campaigns")


@role_required(*ADMINS)
@require_POST
def save_coupon(request):
    try:
        post = request.POST
        code = re.sub(r"\s+", "", post.get("code", "")).upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,30}", code):
            raise ValueError("Code must be 3–30 letters, numbers, - or _.")
        dtype = post.get("discount_type", "percent")
        if dtype not in ("percent", "flat"):
            raise ValueError("Choose a discount type.")
        value = dec_field(post, "discount_value", minimum=Decimal("0.01"), maximum=Decimal("100") if dtype == "percent" else None, label="Discount value")
        cap = post.get("discount_cap", "").strip()
        doc = {"code": code, "active": True, "discount_type": dtype, "discount_value": str(value),
            "discount_cap": str(dec_field(post, "discount_cap", minimum=Decimal("0"), label="Cap")) if cap else None,
            "min_cart_value": str(dec_field(post, "min_cart_value", "0", minimum=Decimal("0"), label="Minimum cart value")),
            "usage_limit": int_field(post, "usage_limit", 100, minimum=1, label="Usage limit"),
            "per_user_limit": int_field(post, "per_user_limit", 1, minimum=1, label="Per-customer limit"),
            "allow_event_stacking": post.get("allow_event_stacking") == "on",
            "override_discount_cap": request.staff.get("role") == "superadmin" and post.get("override_discount_cap") == "on",
            "starts_at": parse_ist(post.get("starts_at")), "ends_at": parse_ist(post.get("ends_at")),
            "used_count": 0, "created_at": now(), "id": secrets.token_hex(12)}
        if doc["starts_at"] and doc["ends_at"] and doc["ends_at"] <= doc["starts_at"]:
            raise ValueError("End must be after start.")
        db().coupons.insert_one(doc)
        audit(request.staff["_id"], "coupon.created", "coupon", code)
        messages.success(request, f"Coupon {code} created.")
    except DuplicateKeyError:
        messages.error(request, "A coupon with that code already exists.")
    except Exception as e:
        messages.error(request, f"Coupon not saved: {e}")
    return redirect("admin_campaigns")


@role_required(*ADMINS)
@require_POST
def toggle_coupon(request, coupon_id):
    c = db().coupons.find_one({"id": coupon_id})
    if c:
        db().coupons.update_one({"_id": c["_id"]}, {"$set": {"active": not c.get("active", True)}})
        audit(request.staff["_id"], "coupon.toggled", "coupon", coupon_id)
    return redirect("admin_campaigns")


# ---------------------------------------------------------------- returns & reviews

@role_required(*ADMINS)
def returns(request):
    d = db()
    pending = list(d.return_requests.find({"status": "Pending Review"}).sort("created_at", -1).limit(50))
    approved = list(d.return_requests.find({"status": "Return Approved"}).sort("reviewed_at", -1).limit(50))
    history = list(d.return_requests.find({"status": {"$in": ["Return Rejected", "Returned"]}}).sort("reviewed_at", -1).limit(20))
    reviews = list(d.reviews.find({"status": "pending"}).sort("created_at", -1).limit(50))
    return admin_render(request, "adminpanel/returns.html", {"pending": pending, "approved": approved, "history": history, "reviews": reviews}, "admin_returns")


@role_required(*ADMINS)
@require_POST
def moderate_return(request, return_id):
    status = request.POST.get("status")
    row = db().return_requests.find_one({"id": return_id})
    order = db().orders.find_one({"_id": oid(row["order_id"])}) if row else None
    if not row or not order:
        messages.error(request, "Return request not found."); return redirect("admin_returns")
    allowed = {"Return Approved": "Pending Review", "Return Rejected": "Pending Review", "Returned": "Return Approved"}
    if status not in allowed or row.get("status") != allowed[status]:
        messages.error(request, "Approve the return before marking it received." if status == "Returned" else "This return has already been handled.")
        return redirect("admin_returns")
    actor = request.staff["_id"]
    try:
        # Move the order first (atomic); only then record the decision, restock and refund.
        record_order_transition(order, status, actor, request.POST.get("remarks", "") or ("Quality check passed" if status == "Returned" else ""))
        db().return_requests.update_one({"_id": row["_id"]}, {"$set": {"status": status, "reviewed_at": now(), "reviewed_by": str(actor), "remarks": request.POST.get("remarks", "")}})
        if status == "Returned":
            restore_stock(order)
            if order.get("payment_method") == "Razorpay":
                try:
                    refund_paid_order(order)
                except Exception:
                    pass
            else:
                db().orders.update_one({"_id": order["_id"]}, {"$set": {"payment_status": "refund_due_manual"}})
        customer = db().users.find_one({"_id": oid(order["customer_id"])})
        if customer:
            email_user(f"Return update: {order['order_number']}", f"Your return request status is now: {status}.", customer.get("email"))
        messages.success(request, f"{order['order_number']}: {status}.")
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("admin_returns")


@role_required(*ADMINS)
def return_evidence(request, return_id):
    """Evidence photos are customer data: served to admins only, never from a public URL."""
    from .services import load_evidence
    row = db().return_requests.find_one({"id": return_id})
    if row and row.get("evidence_id"):
        data, content_type = load_evidence(row["evidence_id"])
        if data:
            return HttpResponse(data, content_type=content_type)
    if row and row.get("evidence_file") and default_storage.exists(row["evidence_file"]):  # uploads saved before the GridFS change
        return FileResponse(default_storage.open(row["evidence_file"], "rb"), content_type="image/jpeg")
    raise Http404


@role_required(*ADMINS)
@require_POST
def moderate_review(request, review_id):
    status = request.POST.get("status")
    review = db().reviews.find_one({"_id": oid(review_id)})
    if status in ("approved", "rejected") and review:
        db().reviews.update_one({"_id": review["_id"]}, {"$set": {"status": status, "moderated_at": now(), "moderated_by": str(request.staff["_id"])}})
        approved = list(db().reviews.find({"product_id": review["product_id"], "status": "approved"}, {"rating": 1}))
        avg = round(sum(x.get("rating", 0) for x in approved) / len(approved), 2) if approved else 0
        db().products.update_one({"_id": oid(review["product_id"])}, {"$set": {"rating_avg": avg, "rating_count": len(approved)}})
        audit(request.staff["_id"], "review.moderated", "review", review_id, {"status": status})
    return redirect("admin_returns")


# ---------------------------------------------------------------- bulk inquiries

@role_required(*ADMINS)
def inquiries(request):
    query = {}
    if request.GET.get("status"):
        query["status"] = request.GET["status"]
    rows = list(db().bulk_inquiries.find(query).sort("created_at", -1).limit(100))
    return admin_render(request, "adminpanel/inquiries.html", {"inquiries": rows, "statuses": ["New", "Contacted", "Quoted", "Won", "Closed"], "f": request.GET}, "admin_inquiries")


@role_required(*ADMINS)
@require_POST
def update_inquiry(request, inquiry_id):
    status = request.POST.get("status", "")
    if status in ("New", "Contacted", "Quoted", "Won", "Closed"):
        db().bulk_inquiries.update_one({"id": inquiry_id}, {"$set": {"status": status, "updated_at": now(), "admin_notes": request.POST.get("admin_notes", "")}})
        audit(request.staff["_id"], "inquiry.updated", "bulk_inquiry", inquiry_id, {"status": status})
        messages.success(request, "Inquiry updated.")
    return back(request, "admin_inquiries")


# ---------------------------------------------------------------- COD settings (admin-controlled)

@role_required(*ADMINS)
def cod_admin(request):
    d = db()
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "toggle_cod":
            enabled = request.POST.get("cod_enabled") == "on"
            d.store_settings.update_one({"key": "cod"}, {"$set": {"cod_enabled": enabled, "updated_at": now(), "updated_by": str(request.staff["_id"])}}, upsert=True)
            audit(request.staff["_id"], "cod.enabled" if enabled else "cod.disabled", "settings", "cod")
            messages.success(request, f"Cash on Delivery is now {'ON' if enabled else 'OFF'} for the store.")
        elif action == "add":
            pins = re.findall(r"\d+", request.POST.get("pincodes", ""))
            good = [p for p in pins if re.fullmatch(r"\d{6}", p)]
            bad = [p for p in pins if not re.fullmatch(r"\d{6}", p)]
            for pin in good:
                d.serviceable_pincodes.update_one({"pincode": pin}, {"$set": {"active": True, "updated_at": now()}, "$setOnInsert": {"created_at": now()}}, upsert=True)
            if good:
                audit(request.staff["_id"], "cod.pins_added", "settings", "cod", {"pincodes": good})
                messages.success(request, f"COD allowed for {len(good)} PIN code(s).")
            if bad:
                messages.error(request, f"Skipped invalid PIN codes (must be 6 digits): {', '.join(bad[:10])}")
            if not pins:
                messages.error(request, "Enter one or more 6-digit PIN codes.")
        elif action in ("toggle", "delete"):
            pin = request.POST.get("pincode", "")
            row = d.serviceable_pincodes.find_one({"pincode": pin})
            if row and action == "toggle":
                d.serviceable_pincodes.update_one({"_id": row["_id"]}, {"$set": {"active": not row.get("active", True), "updated_at": now()}})
            elif row:
                d.serviceable_pincodes.delete_one({"_id": row["_id"]})
            audit(request.staff["_id"], f"cod.pin_{action}", "settings", pin)
        return redirect("admin_cod")
    term = request.GET.get("q", "").strip()
    query = {"pincode": {"$regex": "^" + re.escape(term)}} if term else {}
    return admin_render(request, "adminpanel/cod.html", {"cod": cod_settings(), "pins": list(d.serviceable_pincodes.find(query).sort("pincode", 1).limit(500)),
        "active_count": d.serviceable_pincodes.count_documents({"active": True}), "q": term}, "admin_cod")


# ---------------------------------------------------------------- branding (logo & favicon)

@role_required(*ADMINS)
def branding(request):
    from .services import branding_settings, save_brand_asset, remove_brand_asset, BRAND_KINDS
    if request.method == "POST":
        action, kind = request.POST.get("action", ""), request.POST.get("kind", "")
        if kind == "hero":
            try:
                url = save_upload(request.FILES.get("file"), "hero") if action == "upload" else ""
                if action == "upload" and not url:
                    raise ValueError("Choose an image file to upload.")
                db().store_settings.update_one({"key": "branding"}, {"$set": {"hero_image": url}}, upsert=True)
                branding_settings(fresh=True)
                audit(request.staff["_id"], "branding.hero_" + action, "branding", "hero")
                messages.success(request, "Hero image updated." if url else "Hero image removed. The default artwork is shown again.")
            except ValueError as exc:
                messages.error(request, str(exc))
        elif kind not in BRAND_KINDS:
            messages.error(request, "Unknown branding item.")
        elif action == "upload":
            upload = request.FILES.get("file")
            if not upload:
                messages.error(request, "Choose an image file to upload.")
            else:
                try:
                    save_brand_asset(kind, upload, request.staff["_id"])
                    messages.success(request, f"{kind.title()} updated. It now shows on the store and the admin panel.")
                except ValueError as exc:
                    messages.error(request, str(exc))
        elif action == "remove":
            remove_brand_asset(kind, request.staff["_id"])
            messages.success(request, f"{kind.title()} removed." + (" The text logo is shown again." if kind == "logo" else ""))
        return redirect("admin_branding")
    return admin_render(request, "adminpanel/branding.html", {"branding": branding_settings(fresh=True)}, "admin_branding")


# ---------------------------------------------------------------- analytics & GST

@role_required(*ADMINS)
def analytics(request):
    d = db(); start_text = request.GET.get("start", ""); end_text = request.GET.get("end", "")
    query = {"status": {"$nin": ["Cancelled", "Payment Failed", "Pending Payment", "Pending COD Verification"]}}
    bounds = {}
    try:
        if start_text:
            bounds["$gte"] = datetime.fromisoformat(start_text).replace(tzinfo=IST).astimezone(timezone.utc)
        if end_text:
            bounds["$lt"] = (datetime.fromisoformat(end_text).replace(tzinfo=IST) + timedelta(days=1)).astimezone(timezone.utc)
    except ValueError:
        messages.error(request, "Invalid date range."); bounds = {}
    if bounds:
        query["created_at"] = bounds
    rows = list(d.orders.find(query).sort("created_at", 1))
    total = sum((to_decimal(x["pricing"]["grand_total"]) for x in rows), Decimal("0"))
    units = sum(int(y["qty"]) for x in rows for y in x["line_items"])
    status_counts = {}; daily = {}
    for x in rows:
        status_counts[x["status"]] = status_counts.get(x["status"], 0) + 1
        day = x["created_at"].astimezone(IST).strftime("%Y-%m-%d")
        daily[day] = daily.get(day, Decimal("0")) + to_decimal(x["pricing"]["grand_total"])
    event_rows = []
    for e in d.events.find():
        revenue = Decimal("0"); count = 0
        for o in rows:
            lines = [l for l in o["line_items"] if l.get("event") == e["name"]]
            if lines:
                count += 1; revenue += sum((to_decimal(l.get("line_total")) for l in lines), Decimal("0"))
        event_rows.append({"name": e["name"], "orders": count, "revenue": revenue})
    max_day = max(daily.values(), default=Decimal("0"))
    daily_rows = [{"day": k, "amount": v, "pct": int(v * 100 / max_day) if max_day else 0} for k, v in sorted(daily.items())]
    return admin_render(request, "adminpanel/analytics.html", {"order_count": len(rows), "gmv": total, "aov": (total / len(rows) if rows else Decimal("0")),
        "units": units, "status_counts": status_counts, "event_rows": event_rows, "daily_rows": daily_rows, "start": start_text, "end": end_text,
        "month": now().astimezone(IST).strftime("%Y-%m")}, "admin_analytics")


@role_required(*ADMINS)
def gst_register(request):
    month = request.GET.get("month") or now().astimezone(IST).strftime("%Y-%m")
    try:
        local_start = datetime.fromisoformat(month + "-01").replace(tzinfo=IST)
    except ValueError:
        messages.error(request, "Choose a valid month."); return redirect("admin_analytics")
    local_end = (local_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    rows_q = db().orders.find({"created_at": {"$gte": local_start.astimezone(timezone.utc), "$lt": local_end.astimezone(timezone.utc)},
                               "status": {"$nin": ["Cancelled", "Payment Failed", "Pending Payment", "Pending COD Verification"]}})
    headers = ["Invoice/Order", "Date", "Customer", "GSTIN", "Description", "HSN/SAC", "GST %", "Taxable Value", "CGST", "SGST", "IGST", "Total"]
    rows = []
    for order in rows_q:
        for r in calculate_gst(order):
            rows.append([order["order_number"], order["created_at"].astimezone(IST).strftime("%Y-%m-%d"), order["customer_name"], order.get("customer_gstin", ""),
                r["description"], r["hsn"], str(r["rate"]), r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total"]])
    if request.GET.get("format") == "xlsx":
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "GST Sales Register"; ws.append(headers)
        for row in rows:
            ws.append([float(x) if isinstance(x, Decimal) else x for x in row])
        response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = f'attachment; filename="gst-register-{month}.xlsx"'; wb.save(response); return response
    response = HttpResponse(content_type="text/csv"); response["Content-Disposition"] = f'attachment; filename="gst-register-{month}.csv"'
    writer = csv.writer(response); writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response


# ---------------------------------------------------------------- audit

@role_required(*ADMINS)
def audit_logs(request):
    query = {}
    if request.GET.get("action"):
        query["action"] = {"$regex": re.escape(request.GET["action"]), "$options": "i"}
    if request.GET.get("entity"):
        query["entity"] = request.GET["entity"]
    rows = list(db().audit_logs.find(query).sort("created_at", -1).limit(500))
    actors = {str(u["_id"]): u.get("name") or u.get("email") for u in db().users.find({"_id": {"$in": [oid(r["actor_id"]) for r in rows if oid(r.get("actor_id"))]}}, {"name": 1, "email": 1})}
    for r in rows:
        r["actor_name"] = actors.get(r.get("actor_id"), r.get("actor_id"))
    if request.GET.get("export") == "csv":
        response = HttpResponse(content_type="text/csv"); response["Content-Disposition"] = 'attachment; filename="creative-corner-audit.csv"'
        w = csv.writer(response); w.writerow(["time", "actor", "action", "entity", "entity_id", "details", "ip"])
        for x in rows:
            w.writerow([x.get("created_at"), x.get("actor_name"), x.get("action"), x.get("entity"), x.get("entity_id"), x.get("details"), x.get("ip")])
        return response
    entities = sorted(db().audit_logs.distinct("entity"))
    return admin_render(request, "adminpanel/audit.html", {"rows": rows, "entities": entities, "f": request.GET}, "admin_audit")


# ---------------------------------------------------------------- staff

@role_required("superadmin")
def staff_management(request):
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower(); role = request.POST.get("role", ""); name = request.POST.get("name", "").strip()
        if role not in ("admin", "merchandiser", "fulfillment"):
            messages.error(request, "Invalid staff role.")
        elif not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            messages.error(request, "Enter a name and a valid email.")
        else:
            try:
                staff_id = ObjectId()
                db().users.insert_one({"_id": staff_id, "id": str(staff_id), "name": name, "email": email, "phone": request.POST.get("phone", ""),
                    "password": make_password(secrets.token_urlsafe(24)), "role": role, "is_verified": True, "is_active": True, "auth_version": 0,
                    "must_reset_password": True, "created_at": now()})
                token = create_token("password_resets", staff_id, 60 * 24)
                sent = email_user("Your Creative Corner staff account",
                    f"Hello {name}, your {ROLE_LABELS[role]} account is ready.\nSet your password (link valid 24 hours): {settings.SITE_URL}{reverse('reset_password')}?token={token}\nThen sign in at {settings.SITE_URL}{reverse('admin_login')}", email)
                audit(request.staff["_id"], "staff.created", "user", staff_id, {"role": role})
                if sent:
                    messages.success(request, f"Invitation sent to {email}.")
                else:
                    messages.error(request, f"Account created, but the invitation email could not be sent. Ask {email} to use 'Forgot password'.")
            except DuplicateKeyError:
                messages.error(request, "An account with that email already exists.")
        return redirect("admin_staff")
    staff = list(db().users.find({"role": {"$in": list(STAFF_ROLES)}}).sort("name", 1))
    for s in staff:
        s["id"] = str(s["_id"]); s["role_label"] = ROLE_LABELS.get(s.get("role"), s.get("role"))
    return admin_render(request, "adminpanel/staff.html", {"staff_rows": staff}, "admin_staff")


@role_required("superadmin")
@require_POST
def update_staff(request, staff_id):
    staff = db().users.find_one({"_id": oid(staff_id)}) if oid(staff_id) else None
    if not staff:
        messages.error(request, "Staff account not found."); return redirect("admin_staff")
    if staff.get("role") == "superadmin":
        messages.error(request, "Superadmin access cannot be changed here."); return redirect("admin_staff")
    role = request.POST.get("role", "")
    if role not in ("admin", "merchandiser", "fulfillment"):
        messages.error(request, "Invalid staff role."); return redirect("admin_staff")
    active = request.POST.get("is_active") == "on"
    db().users.update_one({"_id": staff["_id"]}, {"$set": {"role": role, "is_active": active}})
    if not active or role != staff.get("role"):
        end_all_sessions(staff["_id"])  # sign them out everywhere so the change applies immediately
    audit(request.staff["_id"], "staff.access_updated", "user", staff["_id"], {"role": role, "is_active": active})
    messages.success(request, f"Updated access for {staff.get('name')}.")
    return redirect("admin_staff")
