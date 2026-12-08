import hashlib, secrets, uuid, io
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from bson import ObjectId
from bson.decimal128 import Decimal128
from django.conf import settings
from django.core.mail import send_mail
from .db import db

ORDER_TRANSITIONS = {
 "Pending Payment":{"Confirmed","Payment Failed","Cancelled"},"Pending COD Verification":{"Confirmed","Payment Failed","Cancelled"},
 "Confirmed":{"Processing","Packing","Cancelled"},"Processing":{"Packing","Cancelled"},
 "Packing":{"Shipped","Cancelled"},"Shipped":{"Out for Delivery","Delivered","RTO"},"Out for Delivery":{"Delivered","RTO"},"RTO":set(),
 "Delivered":{"Return Requested"},"Payment Failed":set(),"Cancelled":set(),"Return Requested":{"Return Approved","Return Rejected"},
 "Return Approved":{"Returned"},"Return Rejected":set(),"Returned":set()
}

# GST state codes (first two digits of a GSTIN).
STATE_CODES = {
 "Jammu and Kashmir":"01","Himachal Pradesh":"02","Punjab":"03","Chandigarh":"04","Uttarakhand":"05","Haryana":"06",
 "Delhi":"07","Rajasthan":"08","Uttar Pradesh":"09","Bihar":"10","Sikkim":"11","Arunachal Pradesh":"12","Nagaland":"13",
 "Manipur":"14","Mizoram":"15","Tripura":"16","Meghalaya":"17","Assam":"18","West Bengal":"19","Jharkhand":"20",
 "Odisha":"21","Chhattisgarh":"22","Madhya Pradesh":"23","Gujarat":"24","Dadra and Nagar Haveli and Daman and Diu":"26",
 "Maharashtra":"27","Karnataka":"29","Goa":"30","Lakshadweep":"31","Kerala":"32","Tamil Nadu":"33","Puducherry":"34",
 "Andaman and Nicobar Islands":"35","Telangana":"36","Andhra Pradesh":"37","Ladakh":"38",
}
_STATE_LOOKUP = {name.lower().replace("&","and").replace(" ",""):code for name,code in STATE_CODES.items()}


def resolve_state_code(state="", state_code="", gstin=""):
    """Best available GST state code: GSTIN prefix, then an explicit code, then the state name."""
    if gstin and len(gstin) >= 2 and gstin[:2].isdigit():
        return gstin[:2]
    code = str(state_code or "").strip()
    if code.isdigit():
        return code.zfill(2)
    return _STATE_LOOKUP.get(str(state or "").strip().lower().replace("&","and").replace(" ",""), "")


def now():return datetime.now(timezone.utc)
def oid(value):
    try:return ObjectId(value)
    except Exception:return None
def safe_url(value):
    """Only allow plain http(s) URLs in staff-entered links (blocks javascript: and data: URLs)."""
    value=str(value or "").strip()
    if value.startswith("/uploads/") and ".." not in value:return value
    return value if value.lower().startswith(("http://","https://")) else ""
def save_upload(upload,folder):
    """Save an admin-uploaded image to the uploads folder and return its /uploads/... URL."""
    import secrets as _s
    from pathlib import Path
    from PIL import Image
    if not upload:return ""
    if upload.size>4*1024*1024:raise ValueError(f"{upload.name}: images must be 4 MB or smaller.")
    try:
        img=Image.open(upload);fmt=(img.format or "").lower();img.verify()
    except Exception:raise ValueError(f"{upload.name} is not a valid image.")
    ext={"jpeg":"jpg","png":"png","webp":"webp","gif":"gif"}.get(fmt)
    if not ext:raise ValueError(f"{upload.name}: use JPG, PNG, WEBP or GIF.")
    target=Path(settings.UPLOADS_ROOT)/folder;name=f"{_s.token_hex(8)}.{ext}";upload.seek(0)
    try:
        target.mkdir(parents=True,exist_ok=True)
        with open(target/name,"wb") as fh:
            for chunk in upload.chunks():fh.write(chunk)
    except OSError:raise ValueError("This server cannot save files (read-only hosting such as Vercel). Upload images on the local copy and push them, or paste an image URL.")
    return f"{settings.UPLOADS_URL}{folder}/{name}"
def audit(actor_id,action,entity,entity_id,details=None,ip=None):
    db().audit_logs.insert_one({"actor_id":str(actor_id or "system"),"action":action,"entity":entity,"entity_id":str(entity_id),
        "details":details or {},"ip":ip,"created_at":now()})
def email_user(subject,body,recipient,html=None):
    if not recipient:return False
    try:send_mail(subject,body,settings.DEFAULT_FROM_EMAIL,[recipient],html_message=html,fail_silently=False);return True
    except Exception:return False
def create_token(collection,user_id,minutes=10):
    token=secrets.token_urlsafe(32);db()[collection].insert_one({"user_id":str(user_id),
        "token_hash":hashlib.sha256(token.encode()).hexdigest(),"expires_at":now()+timedelta(minutes=minutes),"created_at":now()})
    return token
def verify_token(collection,token):
    """Single-use token: atomically find and delete so it cannot be redeemed twice."""
    if not token:return None
    digest=hashlib.sha256(token.encode()).hexdigest()
    return db()[collection].find_one_and_delete({"token_hash":digest,"expires_at":{"$gt":now()}})
def to_decimal(value,default="0"):
    try:return Decimal(str(value if value not in (None,"") else default))
    except Exception:return Decimal(default)
def validate_coupon(code,user_id,subtotal):
    if not code:return None,None
    c=db().coupons.find_one({"code":code.strip().upper(),"active":True})
    if not c:return None,"Coupon code is invalid or inactive."
    if c.get("starts_at") and c["starts_at"]>now():return None,"Coupon is not active yet."
    if c.get("ends_at") and c["ends_at"]<=now():return None,"Coupon has expired."
    if subtotal<to_decimal(c.get("min_cart_value")):return None,"Cart does not meet the coupon minimum."
    if int(c.get("used_count",0))>=int(c.get("usage_limit") or 10**9):return None,"Coupon usage limit reached."
    if db().coupon_uses.count_documents({"coupon_id":str(c["_id"]),"user_id":str(user_id)})>=int(c.get("per_user_limit") or 1):return None,"You have already used this coupon."
    return c,None
def record_order_transition(order,new_status,actor_id,remarks=""):
    """Atomically move an order to a new status. Raises ValueError if the move is not allowed
    or if another request changed the order first (prevents double cancels/refunds/restocks)."""
    old=order.get("status")
    if new_status not in ORDER_TRANSITIONS.get(old,set()):raise ValueError(f"Invalid order status transition: {old} → {new_status}")
    result=db().orders.update_one({"_id":order["_id"],"status":old},{"$set":{"status":new_status},
        "$push":{"tracking_history":{"status":new_status,"at":now(),"actor_id":str(actor_id or "system"),"remarks":remarks}}})
    if result.modified_count!=1:raise ValueError("This order was updated by someone else. Refresh and try again.")
    order["status"]=new_status
    audit(actor_id,"order.status_changed","order",order["_id"],{"from":old,"to":new_status,"remarks":remarks})
def restore_stock(order):
    """Put committed inventory back on the shelf (cancellation after confirmation, accepted return)."""
    for line in order.get("line_items",[]):
        if line.get("variant_id"):
            db().products.update_one({"_id":oid(line["product_id"]),"variants.id":line["variant_id"]},{"$inc":{"variants.$.stock_qty":int(line["qty"])}})
        else:db().products.update_one({"_id":oid(line["product_id"])},{"$inc":{"stock_qty":int(line["qty"])}})
def _split_tax(inclusive,rate,intra):
    taxable=(inclusive/(Decimal("1")+rate/100)).quantize(Decimal(".01"));tax=(inclusive-taxable).quantize(Decimal(".01"))
    half=(tax/2).quantize(Decimal(".01"))
    return {"taxable":taxable,"rate":rate,"cgst":half if intra else Decimal("0"),"sgst":(tax-half) if intra else Decimal("0"),
            "igst":Decimal("0") if intra else tax,"total":inclusive}
def calculate_gst(order,store_state_code=None):
    """GST rows for every taxable item on the order, including shipping and gift wrap.
    Shipping/gift wrap are ancillary to the goods and are taxed at the highest item rate on the order."""
    address=order.get("shipping_address",{})
    customer_state_code=resolve_state_code(address.get("state",""),address.get("state_code",""),address.get("gstin") or order.get("customer_gstin",""))
    store_code=resolve_state_code(settings.STORE_STATE,store_state_code or settings.STORE_STATE_CODE)
    # Unknown customer state defaults to the store's own state (intra-state) rather than guessing IGST.
    intra=(customer_state_code or store_code)==store_code
    rows=[]
    for line in order.get("line_items",[]):
        rate=to_decimal(line.get("gst_rate"),"12")
        inclusive=to_decimal(line.get("line_total",to_decimal(line.get("unit_price"))*int(line["qty"])))
        rows.append({"description":line.get("name",""),"hsn":line.get("hsn",""),"qty":int(line["qty"]),"unit_price":line.get("unit_price"),**_split_tax(inclusive,rate,intra)})
    top_rate=max((r["rate"] for r in rows),default=Decimal("18"))
    pricing=order.get("pricing",{})
    for key,label,sac in (("shipping","Shipping & handling","996812"),("gift_wrap","Gift wrap","998599")):
        amount=to_decimal(pricing.get(key))
        if amount>0:rows.append({"description":label,"hsn":sac,"qty":1,"unit_price":amount,**_split_tax(amount,top_rate,intra)})
    return rows
def make_order_number():return "CC-"+now().strftime("%y%m%d")+"-"+uuid.uuid4().hex[:7].upper()
def create_invoice_pdf(order):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from xml.sax.saxutils import escape
    buf=io.BytesIO();doc=SimpleDocTemplate(buf,pagesize=A4,rightMargin=12*mm,leftMargin=12*mm,topMargin=15*mm,bottomMargin=15*mm)
    st=getSampleStyleSheet();story=[Paragraph(escape(settings.STORE_NAME),st["Title"]),Paragraph("GST TAX INVOICE",st["Heading2"]),
        Paragraph(f"{escape(settings.STORE_ADDRESS)}<br/>GSTIN: {escape(settings.STORE_GSTIN or 'Not configured')}",st["Normal"]),Spacer(1,10)]
    a=order.get("shipping_address",{})
    story.append(Paragraph(f"Order: {escape(order['order_number'])}<br/>Customer: {escape(order['customer_name'])}<br/>Address: {escape(a.get('address',''))}, {escape(a.get('city',''))}, {escape(a.get('state',''))} - {escape(a.get('pincode',''))}<br/>GSTIN: {escape(order.get('customer_gstin',''))}<br/>Date: {order['created_at'].strftime('%d-%m-%Y')}",st["Normal"]))
    rows=[["Item","HSN/SAC","Qty","Rate","GST %","Taxable","CGST","SGST","IGST","Total"]]
    for tax in calculate_gst(order):
        rows.append([Paragraph(escape(tax["description"]),st["BodyText"]),tax["hsn"],str(tax["qty"]),str(tax["unit_price"]),str(tax["rate"]),str(tax["taxable"]),str(tax["cgst"]),str(tax["sgst"]),str(tax["igst"]),str(tax["total"])])
    t=Table(rows,repeatRows=1);t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#742b3c")),
        ("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.4,colors.grey),("FONTSIZE",(0,0),(-1,-1),6)]))
    story.extend([t,Spacer(1,12),Paragraph(f"Grand Total: INR {order['pricing']['grand_total']}",st["Heading2"])])
    doc.build(story);return buf.getvalue()
def store_invoice(order):
    pdf=create_invoice_pdf(order)
    db().invoices.update_one({"order_id":str(order["_id"])},{"$set":{"pdf_bytes":pdf,"created_at":now()}},upsert=True)
    return pdf
def reserve_and_create_order(user_id,cart,products,totals,address,payment_method,coupon=None):
    d=db();session=d.client.start_session();number=make_order_number()
    try:
        with session.start_transaction():
            lines=[]
            for line in totals["lines"]:
                p=line["product"];qty=line["qty"]
                variant=line.get("variant")
                if variant:
                    result=d.products.update_one({"_id":p["_id"],"is_active":True,"variants.id":str(variant.get("id")),
                        "$expr":{"$anyElementTrue":{"$map":{"input":"$variants","as":"v","in":{"$and":[
                            {"$eq":["$$v.id",str(variant.get("id"))]},
                            {"$gte":[{"$subtract":["$$v.stock_qty",{"$ifNull":["$$v.reserved_qty",0]}]},qty]}
                        ]}}}}},
                        {"$inc":{"variants.$.reserved_qty":qty}},session=session)
                else:
                    result=d.products.update_one({"_id":p["_id"],"is_active":True,"stock_qty":{"$gte":qty},
                        "$expr":{"$lte":[{"$ifNull":["$reserved_qty",0]},{"$subtract":["$stock_qty",qty]}]}},
                        {"$inc":{"reserved_qty":qty}},session=session)
                if result.modified_count!=1:raise ValueError(f"Insufficient stock for {p['name']}.")
                lines.append({"product_id":str(p["_id"]),"name":p["name"] + ((" — "+str(variant.get("label"))) if variant else ""),"sku":variant.get("sku",p["sku"]) if variant else p["sku"],"qty":qty,"mrp":Decimal128(str(line["mrp"])),
                    "unit_price":Decimal128(str(line["unit_price"])),"line_total":Decimal128(str(line["line_total"])),"variant_id":str(variant.get("id")) if variant else None,
                    "variant_sku":variant.get("sku") if variant else None,"variant_label":variant.get("label") if variant else None,
                    "gst_rate":str(p.get("gst_rate",12)),
                    "hsn":p.get("hsn",""),"event":line["event"]["name"] if line["event"] else None,
                    "event_discount":Decimal128(str(line["saving"])),"coupon_discount":Decimal128(str(line.get("coupon_discount",0))),
                    "bundle_discount":Decimal128(str(line.get("bundle_saving",0))),"category_slug":p.get("category_slug",""),"is_customized":p.get("is_customized",False),
                    "is_fragile":p.get("is_fragile",False),"is_returnable":p.get("is_returnable",True),"is_perishable":p.get("is_perishable",False),
                    "attributes":p.get("attributes",{}),"variants":p.get("variants",[])})
            status="Pending Payment" if payment_method=="Razorpay" else "Pending COD Verification"
            doc={"_id":ObjectId(),"id":"","order_number":number,"customer_id":str(user_id),"customer_name":address["name"],"phone":address["phone"],
                "line_items":lines,"shipping_address":address,"pricing":{k:Decimal128(str(v)) for k,v in totals.items() if k in ("subtotal","mrp_total","savings","bundle_savings","coupon_discount","shipping","gift_wrap","grand_total")},
                "gift_note":totals.get("gift_note",""),"gift_wrap":totals.get("gift_wrap_enabled",False),"payment_method":payment_method,"payment_status":"pending" if payment_method=="Razorpay" else "pending_cod",
                "status":status,"reservation_expires_at":now()+timedelta(minutes=10),
                "tracking_history":[{"status":status,"at":now(),"actor_id":str(user_id),"remarks":"Order placed"}],
                "created_at":now(),"coupon_code":coupon.get("code") if coupon else None,"manual_delivery":True}
            if address.get("gstin"):doc["customer_gstin"]=address["gstin"]
            doc["id"]=str(doc["_id"])
            inserted=d.orders.insert_one(doc,session=session)
            d.carts.update_one({"_id":cart["_id"]},{"$set":{"items":[],"coupon_code":None,"gift_wrap":False,"gift_note":"","updated_at":now()}},session=session)
        return d.orders.find_one({"_id":inserted.inserted_id})
    finally:session.end_session()
def commit_inventory(order):
    d=db();session=d.client.start_session()
    try:
        with session.start_transaction():
            for line in order["line_items"]:
                if line.get("variant_id"):
                    result=d.products.update_one({"_id":oid(line["product_id"]),"variants":{"$elemMatch":{"id":line["variant_id"],"reserved_qty":{"$gte":int(line["qty"])},"stock_qty":{"$gte":int(line["qty"])}}}},
                        {"$inc":{"variants.$.reserved_qty":-int(line["qty"]),"variants.$.stock_qty":-int(line["qty"])}},session=session)
                else:
                    result=d.products.update_one({"_id":oid(line["product_id"]),"reserved_qty":{"$gte":int(line["qty"])},"stock_qty":{"$gte":int(line["qty"])}},
                        {"$inc":{"reserved_qty":-int(line["qty"]),"stock_qty":-int(line["qty"])}},session=session)
                if result.modified_count!=1:raise ValueError("Inventory reservation could not be committed. Contact support.")
            d.orders.update_one({"_id":order["_id"]},{"$set":{"inventory_committed":True,"reservation_released":True}},session=session)
    finally:session.end_session()
def release_reservation(order):
    """Release reserved stock exactly once (the claim on reservation_released makes this race-safe)."""
    if not order or order.get("reservation_released") or order.get("inventory_committed"):return
    d=db()
    claimed=d.orders.update_one({"_id":order["_id"],"reservation_released":{"$ne":True},"inventory_committed":{"$ne":True}},{"$set":{"reservation_released":True}})
    if claimed.modified_count!=1:return
    for line in order.get("line_items",[]):
        if line.get("variant_id"):
            d.products.update_one({"_id":oid(line["product_id"]),"variants":{"$elemMatch":{"id":line["variant_id"],"reserved_qty":{"$gte":int(line["qty"])}}}},
                {"$inc":{"variants.$.reserved_qty":-int(line["qty"])}})
        else:
            d.products.update_one({"_id":oid(line["product_id"]),"reserved_qty":{"$gte":int(line["qty"])}},{"$inc":{"reserved_qty":-int(line["qty"])}})
def record_coupon_use(order):
    code=order.get("coupon_code")
    if not code:return
    claimed=db().orders.update_one({"_id":order["_id"],"coupon_usage_recorded":{"$ne":True}},
        {"$set":{"coupon_usage_recorded":True}})
    if claimed.modified_count:
        coupon=db().coupons.find_one({"code":code})
        if coupon:
            db().coupons.update_one({"_id":coupon["_id"]},{"$inc":{"used_count":1}})
            db().coupon_uses.insert_one({"coupon_id":str(coupon["_id"]),"user_id":order["customer_id"],
                "order_id":str(order["_id"]),"created_at":now()})

def finalize_paid_order(order):
    d=db()
    latest=d.orders.find_one({"_id":order["_id"]})
    if latest.get("payment_status")=="paid":return latest
    if latest.get("status")!="Pending Payment" or (latest.get("reservation_expires_at") and latest["reservation_expires_at"]<=now() and not latest.get("inventory_committed")):
        release_reservation(latest)
        d.orders.update_one({"_id":latest["_id"]},{"$set":{"status":"Payment Failed","payment_status":"refund_pending","late_capture":True}})
        raise ValueError("The ten-minute inventory reservation expired. Payment requires refund reconciliation.")
    if not latest.get("inventory_committed"):
        try:commit_inventory(latest)
        except Exception:
            latest=d.orders.find_one({"_id":latest["_id"]})
            if not latest.get("inventory_committed"):raise
    d.orders.update_one({"_id":latest["_id"],"payment_status":{"$ne":"paid"}},{"$set":{"payment_status":"paid","status":"Confirmed"},
        "$push":{"tracking_history":{"status":"Confirmed","at":now(),"actor_id":"payment_gateway","remarks":"Payment verified"}}})
    updated=d.orders.find_one({"_id":latest["_id"]})
    record_coupon_use(updated)
    if not d.invoices.find_one({"order_id":str(latest["_id"])}):store_invoice(updated)
    return updated
def finalize_cod_order(order,actor_id):
    """Commit stock first, then confirm, so a failed commit never leaves a 'Confirmed' order without stock."""
    if not order.get("inventory_committed"):commit_inventory(order)
    order=db().orders.find_one({"_id":order["_id"]})
    record_order_transition(order,"Confirmed",actor_id,"Email OTP verified for COD")
    updated=db().orders.find_one({"_id":order["_id"]})
    record_coupon_use(updated)
    store_invoice(updated)
    return updated
def razorpay_client():
    import razorpay
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID,settings.RAZORPAY_KEY_SECRET))
def refund_paid_order(order):
    """Refund a captured Razorpay payment once; COD refunds stay a manual store operation."""
    if order.get("payment_method")!="Razorpay" or not order.get("razorpay_payment_id"):return False
    claimed=db().orders.update_one({"_id":order["_id"],"payment_status":{"$nin":["refund_initiated","refunded"]}},{"$set":{"payment_status":"refund_processing"}})
    if claimed.modified_count!=1:return False
    try:
        amount=int(to_decimal(order["pricing"]["grand_total"])*100)
        refund=razorpay_client().payment.refund(order["razorpay_payment_id"],{"amount":amount,"notes":{"order_number":order["order_number"]}})
    except Exception as exc:
        db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"refund_pending","refund_error":str(exc)}})
        raise
    db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"refund_initiated","razorpay_refund_id":refund.get("id")}})
    return True
def cancel_order_and_restock(order,actor_id,reason):
    """Cancel first (atomic, fails if already cancelled/shipped), then give back stock and refund."""
    record_order_transition(order,"Cancelled",actor_id,reason)
    if order.get("inventory_committed"):restore_stock(order)
    else:release_reservation(order)
    if order.get("payment_status")=="paid":
        try:refund_paid_order(order)
        except Exception:pass  # stored as refund_pending for manual reconciliation
def cod_settings():
    """Store-wide COD switch, managed from Admin → COD settings."""
    return db().store_settings.find_one({"key":"cod"}) or {"key":"cod","cod_enabled":True}
def cod_allowed_for_pin(pincode):
    """COD works only when an admin has switched COD on and allowed this PIN code."""
    if not cod_settings().get("cod_enabled",True):
        return False,"Cash on Delivery is currently unavailable. Please pay online."
    if not db().serviceable_pincodes.find_one({"pincode":str(pincode).strip(),"active":True}):
        return False,f"Cash on Delivery is not available for PIN code {pincode}. Please pay online or contact the store."
    return True,None


# ---------------------------------------------------------------- background jobs (no worker needed)

def expire_stale_reservations(limit=200):
    """Fail unpaid/unverified orders whose 10-minute stock hold has run out, and give the stock back.
    Called from a throttled middleware on normal traffic, from the cron URL and from the management command."""
    count=0
    for order in db().orders.find({"status":{"$in":["Pending Payment","Pending COD Verification"]},"reservation_expires_at":{"$lte":now()}}).limit(limit):
        try:
            # Claim the order first; if a payment confirmed it a moment ago this raises and stock is left alone.
            record_order_transition(order,"Payment Failed","system","Payment/COD verification reservation expired after 10 minutes")
            release_reservation(order)
            db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"failed"}})
            count+=1
        except ValueError:
            pass
    return count
def send_low_stock_digest():
    rows=list(db().products.find({"$expr":{"$lte":["$stock_qty",{"$ifNull":["$reorder_threshold",0]}]},"is_active":True}))
    if not rows:return 0,0
    body="Low stock report\n\n"+"\n".join(f"{p['name']} ({p['sku']}): {p['stock_qty']} left; reorder at {p.get('reorder_threshold',0)}" for p in rows)
    admins=list(db().users.find({"role":{"$in":["admin","superadmin"]},"is_active":True}))
    for admin in admins:email_user(f"{settings.STORE_NAME} daily low-stock digest",body,admin.get("email"))
    return len(rows),len(admins)


# ---------------------------------------------------------------- return evidence photos (GridFS)
# Stored inside MongoDB so they survive on hosts with a temporary disk (Vercel, Render free tier, etc.).

MAX_EVIDENCE_BYTES=4*1024*1024  # Vercel rejects request bodies over 4.5 MB

def save_evidence(upload):
    import gridfs
    from PIL import Image
    data=upload.read()
    if len(data)>MAX_EVIDENCE_BYTES:raise ValueError("Evidence photo must be 4 MB or smaller.")
    try:
        img=Image.open(io.BytesIO(data));img.verify();fmt=(img.format or "").lower()
    except Exception:
        raise ValueError("Evidence must be a JPG, PNG or WEBP image.")
    if fmt not in ("jpeg","png","webp"):raise ValueError("Evidence must be a JPG, PNG or WEBP image.")
    fs=gridfs.GridFS(db(),collection="return_evidence")
    return str(fs.put(data,filename=f"evidence.{fmt}",content_type=f"image/{fmt}",uploaded_at=now()))
def load_evidence(file_id):
    import gridfs
    fs=gridfs.GridFS(db(),collection="return_evidence")
    try:
        f=fs.get(ObjectId(file_id))
        return f.read(),(f.content_type or "image/jpeg")
    except Exception:
        return None,None


# ---------------------------------------------------------------- store branding (logo & favicon, managed from Admin → Branding)
# Files live in GridFS because Vercel has no persistent disk. SVG is refused on purpose: it can carry script.
BRAND_KINDS = {
    "logo": {"max_bytes": 2 * 1024 * 1024, "formats": ("png", "jpeg", "webp", "gif")},
    "favicon": {"max_bytes": 512 * 1024, "formats": ("png", "ico", "jpeg", "webp", "gif")},
}
BRAND_CONTENT_TYPES = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif", "ico": "image/x-icon"}
_branding_cache = {"value": None, "at": 0.0}


def branding_settings(fresh=False):
    """{'logo_id', 'logo_v', 'favicon_id', 'favicon_v', ...}; cached for 30 s per process to keep page loads to one query."""
    import time
    if not fresh and _branding_cache["value"] is not None and time.monotonic() - _branding_cache["at"] < 30:
        return _branding_cache["value"]
    try:
        value = db().store_settings.find_one({"key": "branding"}) or {}
    except Exception:
        value = _branding_cache["value"] or {}
    _branding_cache.update(value=value, at=time.monotonic())
    return value


def save_brand_asset(kind, upload, actor_id):
    import gridfs
    from PIL import Image
    rules = BRAND_KINDS[kind]
    data = upload.read()
    if not data:
        raise ValueError("Choose an image file to upload.")
    if len(data) > rules["max_bytes"]:
        raise ValueError(f"The {kind} must be {rules['max_bytes'] // 1024} KB or smaller.")
    try:
        img = Image.open(io.BytesIO(data)); img.verify(); fmt = (img.format or "").lower()
        width, height = Image.open(io.BytesIO(data)).size
    except Exception:
        raise ValueError(f"The {kind} must be an image file ({', '.join(f.upper() for f in rules['formats'])}).")
    if fmt not in rules["formats"]:
        raise ValueError(f"The {kind} must be {', '.join(f.upper() for f in rules['formats'])}. SVG is not supported.")
    fs = gridfs.GridFS(db(), collection="branding")
    file_id = fs.put(data, filename=f"{kind}.{fmt}", content_type=BRAND_CONTENT_TYPES[fmt], uploaded_at=now())
    old = db().store_settings.find_one_and_update({"key": "branding"}, {"$set": {
        f"{kind}_id": str(file_id), f"{kind}_v": str(file_id)[-8:], f"{kind}_size": [width, height],
        "updated_at": now(), "updated_by": str(actor_id)}}, upsert=True)
    if old and old.get(f"{kind}_id"):
        try: fs.delete(ObjectId(old[f"{kind}_id"]))
        except Exception: pass
    branding_settings(fresh=True)
    audit(actor_id, f"branding.{kind}_uploaded", "settings", "branding", {"format": fmt, "size": [width, height]})


def remove_brand_asset(kind, actor_id):
    import gridfs
    old = db().store_settings.find_one_and_update({"key": "branding"}, {"$unset": {f"{kind}_id": "", f"{kind}_v": "", f"{kind}_size": ""},
        "$set": {"updated_at": now(), "updated_by": str(actor_id)}})
    if old and old.get(f"{kind}_id"):
        try: gridfs.GridFS(db(), collection="branding").delete(ObjectId(old[f"{kind}_id"]))
        except Exception: pass
    branding_settings(fresh=True)
    audit(actor_id, f"branding.{kind}_removed", "settings", "branding")


def load_brand_asset(kind):
    import gridfs
    file_id = branding_settings().get(f"{kind}_id")
    if not file_id:
        return None, None
    try:
        f = gridfs.GridFS(db(), collection="branding").get(ObjectId(file_id))
        return f.read(), (f.content_type or "image/png")
    except Exception:
        return None, None
