import re, secrets, hashlib, hmac, json
from datetime import timedelta
from decimal import Decimal
from bson import ObjectId
from bson.json_util import dumps as bson_dumps
from pymongo.errors import DuplicateKeyError
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.hashers import make_password, check_password
from django.http import HttpResponse, HttpResponseForbidden, Http404
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import csrf_exempt
from .db import db, ensure_indexes_once
from .pricing import cart_totals, unit_price
from .auth import user_doc, start_login, end_login, end_all_sessions, is_staff
from .services import (now, oid, audit, email_user, create_token, verify_token, validate_coupon,
    record_order_transition, reserve_and_create_order, store_invoice, finalize_paid_order, finalize_cod_order,
    release_reservation, refund_paid_order, razorpay_client, cancel_order_and_restock, resolve_state_code,
    cod_settings, cod_allowed_for_pin, save_evidence, expire_stale_reservations, send_low_stock_digest, MAX_EVIDENCE_BYTES, STATE_CODES)

GSTIN_RE = r"\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]"
INVOICE_STATUSES = ("Confirmed","Processing","Packing","Shipped","Out for Delivery","Delivered","Return Requested","Return Approved","Return Rejected","Returned")
STATES = sorted(STATE_CODES)


def strong_password(password):
    return len(password)>=8 and re.search(r"[A-Z]",password) and re.search(r"[a-z]",password) and re.search(r"\d",password) and re.search(r"[^A-Za-z0-9]",password)


def safe_back(request, fallback):
    """Redirect to the referring page only if it is on this site."""
    target=request.META.get("HTTP_REFERER","")
    if target and url_has_allowed_host_and_scheme(target,allowed_hosts={request.get_host()},require_https=request.is_secure()):
        return redirect(target)
    return redirect(fallback)


def cart_session_key(request):
    if not request.session.get("cart_session_id"):
        request.session["cart_session_id"]=secrets.token_urlsafe(24)
    return request.session["cart_session_id"]

def current_cart(request):
    key=cart_session_key(request); d=db()
    cart=d.carts.find_one({"session_id":key})
    if not cart and request.session.get("user_id"):
        cart=d.carts.find_one({"user_id":str(request.session["user_id"])})
        if cart:d.carts.update_one({"_id":cart["_id"]},{"$set":{"session_id":key,"guest":False}})
    if not cart:
        cart={"session_id":key,"items":[],"updated_at":now(),"guest":True}
        d.carts.insert_one(cart); cart=d.carts.find_one({"session_id":key})
    return cart

def active_events():
    return list(db().events.find({"active":True,"start_at":{"$lte":now()},"end_at":{"$gt":now()}}).sort("priority",-1))

def products_for(items):
    """Only active (non-archived) products can be priced or bought."""
    ids=[oid(x["product_id"]) for x in items if oid(x["product_id"])]
    return {str(p["_id"]):p for p in db().products.find({"_id":{"$in":ids},"is_active":True})} if ids else {}

def available_qty(product, variant=None):
    src=variant if variant else product
    return int(src.get("stock_qty",0) or 0)-int(src.get("reserved_qty",0) or 0)

def cart_data(request, user_id=None):
    cart=current_cart(request);items=cart.get("items",[]);products=products_for(items)
    current_events=active_events();bundles=list(db().bundle_offers.find({"active":True}))
    gift_wrap=cart.get("gift_wrap",False);gift_note=cart.get("gift_note","")
    base_totals=cart_totals(items,products,current_events,None,gift_wrap,gift_note,bundles)
    coupon=None
    if cart.get("coupon_code"):
        coupon,error=validate_coupon(cart["coupon_code"],user_id or request.session.get("user_id","guest"),base_totals["subtotal"])
        if error:
            db().carts.update_one({"_id":cart["_id"]},{"$unset":{"coupon_code":""}})
            coupon=None;messages.error(request,error)
    totals=cart_totals(items,products,current_events,coupon,gift_wrap,gift_note,bundles) if coupon else base_totals
    return cart,totals,coupon

def home(request):
    ensure_indexes_once(); d=db()
    featured=list(d.products.find({"is_active":True}).sort("created_at",-1).limit(8))
    cats=list(d.categories.find({"active":True}).sort("display_order",1))
    return render(request,"store/home.html",{"products":featured,"categories":cats,"events":active_events()})

def _apply_filters(request, query):
    if request.GET.get("in_stock")=="1":query["stock_qty"]={"$gt":0}
    if request.GET.get("event"):
        ev=db().events.find_one({"slug":request.GET.get("event"),"active":True})
        if ev:query["$or"]=[{"category_slug":{"$in":ev.get("category_slugs",[])}},{"_id":{"$in":[oid(x) for x in ev.get("product_ids",[]) if oid(x)]}}]
    if request.GET.get("rating"):
        try:query["rating_avg"]={"$gte":float(request.GET["rating"])}
        except ValueError:pass
    try:
        from bson.decimal128 import Decimal128
        low=Decimal(request.GET.get("min_price","0") or "0"); high=Decimal(request.GET.get("max_price","999999") or "999999")
        query["mrp"]={"$gte":Decimal128(str(low)),"$lte":Decimal128(str(high))}
    except Exception:pass
    return query

def category(request,slug):
    d=db(); cat=d.categories.find_one({"slug":slug,"active":True})
    if not cat:return render(request,"store/not_found.html",status=404)
    query={"category_slug":slug,"is_active":True}; term=request.GET.get("q","").strip()
    if term:query["$text"]={"$search":term}
    products=list(d.products.find(_apply_filters(request,query)).limit(80))
    return render(request,"store/category.html",{"category":cat,"products":products,"events":active_events(),"query":term})

def search(request):
    """Site-wide search across every active product (the header search box)."""
    ensure_indexes_once()
    term=request.GET.get("q","").strip()
    query={"is_active":True}
    if term:query["$text"]={"$search":term}
    products=list(db().products.find(_apply_filters(request,query)).limit(120))
    title=f'Results for "{term}"' if term else "All products"
    return render(request,"store/category.html",{"category":{"name":title},"products":products,"events":active_events(),"query":term,"is_search":True})

def event_page(request,slug):
    event=db().events.find_one({"slug":slug,"active":True})
    if not event or (event.get("start_at") and event["start_at"]>now()) or (event.get("end_at") and event["end_at"]<=now()):
        return render(request,"store/not_found.html",status=404)
    query={"is_active":True,"$or":[{"category_slug":{"$in":event.get("category_slugs",[])}},{"_id":{"$in":[oid(x) for x in event.get("product_ids",[]) if oid(x)]}}]}
    products=list(db().products.find(query).limit(100))
    return render(request,"store/event.html",{"event":event,"products":products})

def product_detail(request,slug):
    p=db().products.find_one({"slug":slug,"is_active":True})
    if not p:return render(request,"store/not_found.html",status=404)
    price,event,saving=unit_price(p,active_events())
    related=list(db().products.find({"_id":{"$ne":p["_id"]},"category_slug":p["category_slug"],"is_active":True,"stock_qty":{"$gt":0}}).limit(4))
    reviews=list(db().reviews.find({"product_id":str(p["_id"]),"status":"approved"}).sort("created_at",-1).limit(20))
    avg=sum(x.get("rating",0) for x in reviews)/len(reviews) if reviews else 0
    variants=[dict(v,available=max(0,available_qty(p,v))) for v in p.get("variants",[])]
    return render(request,"store/product.html",{"product":p,"price":price,"event":event,"saving":saving,"related":related,"reviews":reviews,
        "average_rating":avg,"available":max(0,available_qty(p)),"variants":variants})

@require_POST
def add_to_cart(request,product_id):
    p=db().products.find_one({"_id":oid(product_id),"is_active":True})
    if not p:messages.error(request,"Product is unavailable.");return redirect("home")
    try:qty=int(request.POST.get("qty",0) or 0)
    except ValueError:qty=0
    min_qty=max(1,int(p.get("moq",1) or 1))
    if qty<=0:qty=min_qty
    variant_id=request.POST.get("variant_id","")
    if p.get("variants") and not variant_id:
        messages.error(request,"Choose a variant first.");return redirect("product",slug=p["slug"])
    variant=next((v for v in p.get("variants",[]) if str(v.get("id"))==variant_id),None) if variant_id else None
    if variant_id and not variant:messages.error(request,"That variant is unavailable.");return redirect("product",slug=p["slug"])
    available=available_qty(p,variant)
    sku=variant.get("sku") if variant else p["sku"]
    cart=current_cart(request); items=cart.get("items",[])
    existing=next((x for x in items if x["product_id"]==str(p["_id"]) and str(x.get("variant_id",""))==variant_id),None)
    new_qty=qty+(existing["qty"] if existing else 0)
    if qty<min_qty or new_qty>available:messages.error(request,f"Quantity must be at least {min_qty} and no more than {max(0,available)} available.");return redirect("product",slug=p["slug"])
    if existing:existing["qty"]=new_qty
    else:items.append({"product_id":str(p["_id"]),"qty":qty,"variant_sku":sku,"variant_id":variant_id})
    update={"items":items,"updated_at":now()}
    user=user_doc(request)
    if user:update.update({"user_id":str(user["_id"]),"guest":False})
    db().carts.update_one({"_id":cart["_id"]},{"$set":update})
    messages.success(request,"Added to your cart.");return redirect("cart")

@require_POST
def update_cart(request,product_id):
    cart=current_cart(request); items=cart.get("items",[])
    try:qty=int(request.POST.get("qty",0))
    except ValueError:qty=0
    variant_id=request.POST.get("variant_id","")
    item=next((x for x in items if x["product_id"]==product_id and str(x.get("variant_id",""))==variant_id),None)
    p=db().products.find_one({"_id":oid(product_id)})
    if qty<=0:items=[x for x in items if not (x["product_id"]==product_id and str(x.get("variant_id",""))==variant_id)]
    elif p and item and qty>=int(p.get("moq",1)):
        variant=next((v for v in p.get("variants",[]) if str(v.get("id"))==str(item.get("variant_id"))),None) if item.get("variant_id") else None
        if qty<=available_qty(p,variant):item["qty"]=qty
        else:messages.error(request,"Quantity exceeds available stock.")
    else:messages.error(request,"Quantity must satisfy MOQ and available stock.")
    db().carts.update_one({"_id":cart["_id"]},{"$set":{"items":items,"updated_at":now()}})
    return redirect("cart")

def cart(request):
    cart,totals,coupon=cart_data(request)
    return render(request,"store/cart.html",{"totals":totals,"cart":cart,"coupon":coupon})

@require_POST
def apply_coupon(request):
    cart,totals,_=cart_data(request); code=request.POST.get("coupon_code","").strip().upper()
    if not code:
        db().carts.update_one({"_id":cart["_id"]},{"$unset":{"coupon_code":""}});messages.info(request,"Coupon removed.");return redirect("cart")
    coupon,error=validate_coupon(code,request.session.get("user_id","guest"),totals["subtotal"])
    if error:messages.error(request,error)
    else:db().carts.update_one({"_id":cart["_id"]},{"$set":{"coupon_code":coupon["code"]}});messages.success(request,"Coupon applied.")
    return redirect("cart")

@require_POST
def cart_options(request):
    cart=current_cart(request)
    note=request.POST.get("gift_note","")[:250]
    db().carts.update_one({"_id":cart["_id"]},{"$set":{"gift_wrap":request.POST.get("gift_wrap")=="on","gift_note":note}})
    return redirect("cart")

def merge_guest_cart(request,user):
    key=cart_session_key(request)
    guest=db().carts.find_one({"session_id":key,"guest":True})
    if not guest:return
    target=db().carts.find_one({"user_id":str(user["_id"])})
    if not target:
        db().carts.update_one({"_id":guest["_id"]},{"$set":{"user_id":str(user["_id"]),"guest":False}})
        return
    combined=target.get("items",[])
    for item in guest.get("items",[]):
        match=next((x for x in combined if x["product_id"]==item["product_id"] and str(x.get("variant_id",""))==str(item.get("variant_id",""))),None)
        if match:match["qty"]+=item["qty"]
        else:combined.append(item)
    db().carts.update_one({"_id":target["_id"]},{"$set":{"items":combined,
        "coupon_code":target.get("coupon_code") or guest.get("coupon_code"),
        "gift_wrap":target.get("gift_wrap",False) or guest.get("gift_wrap",False),
        "gift_note":target.get("gift_note") or guest.get("gift_note",""),"updated_at":now()}})
    db().carts.delete_one({"_id":guest["_id"]})

def register(request):
    if request.method=="POST":
        name=request.POST.get("name","").strip();email=request.POST.get("email","").strip().lower()
        phone=re.sub(r"\D","",request.POST.get("phone",""));password=request.POST.get("password","")
        consent=request.POST.get("dpdp_consent")=="on"
        if not consent:messages.error(request,"Please provide consent to the privacy notice.")
        elif not name or not email or not re.fullmatch(r"\d{10}",phone) or not strong_password(password):messages.error(request,"Use a valid name/mobile and a password with upper/lowercase, number and symbol.")
        else:
            try:
                user_id=ObjectId()
                db().users.insert_one({"_id":user_id,"id":str(user_id),"name":name,"email":email,"phone":phone,"password":make_password(password),
                    "role":"customer","is_verified":False,"is_active":True,"auth_version":0,"marketing_opt_in":request.POST.get("marketing_opt_in")=="on",
                    "dpdp_consent":{"accepted":True,"at":now(),"notice_version":"1.0"},"failed_logins":0,"created_at":now()})
                token=create_token("email_verifications",user_id,10)
                link=settings.SITE_URL+reverse("verify_email")+"?token="+token
                sent=email_user("Verify your Creative Corner email",f"Hello {name}, verify your account within 10 minutes: {link}",email)
                if sent:messages.success(request,"Account created. Check your email for the verification link.")
                else:messages.error(request,"Account created, but SMTP could not send the verification email. Configure SMTP and use Resend verification.")
                return redirect("login")
            except DuplicateKeyError:messages.error(request,"An account with this email already exists.")
    return render(request,"store/auth.html",{"mode":"register"})

def verify_email(request):
    row=verify_token("email_verifications",request.GET.get("token",""))
    if not row:messages.error(request,"Verification link is invalid or expired.")
    else:db().users.update_one({"_id":oid(row["user_id"])},{"$set":{"is_verified":True,"verified_at":now()}});messages.success(request,"Email verified. You can sign in.")
    return redirect("login")

def authenticate(request, email, password):
    """Shared by the shop and admin login pages. Returns (user, error_message)."""
    user=db().users.find_one({"email":email})
    if user and user.get("locked_until") and user["locked_until"]>now():
        return None,"Unable to sign in right now. Try again later."
    if user and user.get("is_active",True) and user.get("password") and check_password(password,user["password"]):
        if not user.get("is_verified",False) and user.get("role")=="customer":
            return None,"Please verify your email before signing in."
        if user.get("must_reset_password"):
            return None,"Set your password using the link in your staff invitation email (or use Forgot password)."
        db().users.update_one({"_id":user["_id"]},{"$set":{"failed_logins":0,"last_login_at":now()},"$unset":{"locked_until":""}})
        return user,None
    if user:
        last=user.get("last_failed_login")
        failed=int(user.get("failed_logins",0))+1 if last and last>now()-timedelta(minutes=15) else 1
        updates={"failed_logins":failed,"last_failed_login":now()}
        if failed>=10:updates["locked_until"]=now()+timedelta(minutes=15)
        db().users.update_one({"_id":user["_id"]},{"$set":updates})
        audit(user["_id"],"auth.login_failed","user",user["_id"],ip=request.META.get("REMOTE_ADDR"))
    return None,"Invalid email or password."

def login_view(request):
    if request.method=="POST":
        user,error=authenticate(request,request.POST.get("email","").strip().lower(),request.POST.get("password",""))
        if error:messages.error(request,error)
        else:
            merge_guest_cart(request,user)
            start_login(request,user)
            audit(user["_id"],"auth.login","user",user["_id"],ip=request.META.get("REMOTE_ADDR"))
            if is_staff(user):return redirect("admin_dashboard")
            return redirect("dashboard")
    return render(request,"store/auth.html",{"mode":"login"})

def logout_view(request):
    staff=request.session.get("role") not in (None,"customer")
    audit(request.session.get("user_id"),"auth.logout","user",request.session.get("user_id",""))
    end_login(request)
    return redirect("admin_login" if staff else "home")

def forgot_password(request):
    if request.method=="POST":
        email=request.POST.get("email","").strip().lower();user=db().users.find_one({"email":email})
        if user:
            recent=db().password_resets.count_documents({"user_id":str(user["_id"]),"created_at":{"$gte":now()-timedelta(hours=1)}})
            if recent<3:
                token=create_token("password_resets",user["_id"],30)
                link=settings.SITE_URL+reverse("reset_password")+"?token="+token
                email_user("Creative Corner password reset",f"Reset your password within 30 minutes: {link}",email)
        messages.success(request,"If that email is registered, a reset link has been sent.")
    return render(request,"store/forgot_password.html")

def reset_password(request):
    token=request.GET.get("token") or request.POST.get("token","")
    if request.method=="POST":
        password=request.POST.get("password","")
        if not strong_password(password):
            messages.error(request,"Password must be 8+ characters with upper/lowercase, number and symbol.")
            return render(request,"store/reset_password.html",{"token":token})
        row=verify_token("password_resets",token)
        if not row:messages.error(request,"Reset link is invalid or expired.")
        else:
            db().users.update_one({"_id":oid(row["user_id"])},{"$set":{"password":make_password(password),"password_changed_at":now(),"must_reset_password":False},"$inc":{"auth_version":1},"$unset":{"locked_until":""}})
            end_all_sessions(row["user_id"])
            request.session.flush();messages.success(request,"Password updated. Sign in again.");return redirect("login")
    return render(request,"store/reset_password.html",{"token":token})

def dashboard(request):
    user=user_doc(request)
    if not user:return redirect("login")
    uid=str(user["_id"]);d=db()
    recent=list(d.orders.find({"customer_id":uid}).sort("created_at",-1).limit(4))
    wish=d.wishlists.find_one({"user_id":uid}) or {}
    stats={"orders":d.orders.count_documents({"customer_id":uid}),
        "active":d.orders.count_documents({"customer_id":uid,"status":{"$in":["Confirmed","Processing","Packing","Shipped","Out for Delivery"]}}),
        "wishlist":len(wish.get("product_ids",[])),"addresses":d.addresses.count_documents({"user_id":uid})}
    return render(request,"store/dashboard.html",{"user":user,"recent":recent,"stats":stats,"panel":"dashboard"})

def account(request):
    user=user_doc(request)
    if not user:return redirect("login")
    addresses=list(db().addresses.find({"user_id":str(user["_id"])}))
    return render(request,"store/account.html",{"user":user,"addresses":addresses,"states":STATES,"panel":"account"})

@require_POST
def update_profile(request):
    user=user_doc(request)
    if not user:return redirect("login")
    name=request.POST.get("name","").strip()
    phone=re.sub(r"\D","",request.POST.get("phone",""))
    if not name or not re.fullmatch(r"\d{10}",phone):
        messages.error(request,"Enter a name and a valid 10-digit phone number.")
        return redirect("account")
    db().users.update_one({"_id":user["_id"]},{"$set":{
        "name":name,"phone":phone,"marketing_opt_in":request.POST.get("marketing_opt_in")=="on"
    }})
    request.session["user_name"]=name
    messages.success(request,"Your profile was updated.")
    return redirect("account")

def export_my_data(request):
    user=user_doc(request)
    if not user:return redirect("login")
    user_id=str(user["_id"])
    data={
        "profile":{key:user.get(key) for key in ("name","email","phone","role","marketing_opt_in","dpdp_consent","created_at","verified_at")},
        "addresses":list(db().addresses.find({"user_id":user_id})),
        "orders":list(db().orders.find({"customer_id":user_id})),
        "wishlist":db().wishlists.find_one({"user_id":user_id}),
        "reviews":list(db().reviews.find({"customer_id":user_id})),
        "bulk_inquiries":list(db().bulk_inquiries.find({"email":user.get("email","")})),
    }
    response=HttpResponse(bson_dumps(data,indent=2),content_type="application/json")
    response["Content-Disposition"]='attachment; filename="creative-corner-personal-data.json"'
    return response

def address_from_post(post):
    address={"name":post.get("name","").strip(),"phone":re.sub(r"\D","",post.get("phone","")),"address":post.get("address","").strip(),
        "landmark":post.get("landmark","").strip(),"pincode":post.get("pincode","").strip(),"city":post.get("city","").strip(),
        "state":post.get("state","").strip(),"gstin":post.get("gstin","").strip().upper()}
    address["state_code"]=resolve_state_code(address["state"],post.get("state_code",""),address["gstin"])
    return address

def address_error(address):
    if not address.get("name") or not re.fullmatch(r"\d{10}",address.get("phone","")) or not re.fullmatch(r"\d{6}",address.get("pincode","")) or not address.get("address") or not address.get("city") or not address.get("state"):
        return "Enter a complete address: name, 10-digit phone, address, city, state and six-digit PIN."
    if address.get("gstin") and not re.fullmatch(GSTIN_RE,address["gstin"]):
        return "Enter a valid 15-character GSTIN or leave it blank."
    return None

@require_POST
def save_address(request):
    user=user_doc(request)
    if not user:return redirect("login")
    address_id=request.POST.get("address_id");doc=address_from_post(request.POST)
    doc.update({"user_id":str(user["_id"]),"is_default":request.POST.get("is_default")=="on","updated_at":now()})
    error=address_error(doc)
    if error:messages.error(request,error);return redirect("account")
    if not address_id and db().addresses.count_documents({"user_id":str(user["_id"])})>=10:
        messages.error(request,"Maximum 10 saved addresses allowed.");return redirect("account")
    if doc["is_default"]:db().addresses.update_many({"user_id":str(user["_id"])},{"$set":{"is_default":False}})
    if address_id and oid(address_id):db().addresses.update_one({"_id":oid(address_id),"user_id":str(user["_id"])},{"$set":doc})
    else:
        doc["created_at"]=now();doc["_id"]=ObjectId();doc["id"]=str(doc["_id"]);db().addresses.insert_one(doc)
    messages.success(request,"Address saved.");return redirect("account")

@require_POST
def delete_address(request,address_id):
    user=user_doc(request)
    if user:db().addresses.delete_one({"_id":oid(address_id),"user_id":str(user["_id"])})
    return redirect("account")

def checkout(request):
    user=user_doc(request)
    if not user:messages.info(request,"Sign in to continue checkout.");return redirect("login")
    cart,totals,coupon=cart_data(request,user["_id"])
    if not totals["lines"]:messages.info(request,"Your cart is empty.");return redirect("cart")
    addresses=list(db().addresses.find({"user_id":str(user["_id"])}))
    context={"totals":totals,"addresses":addresses,"user":user,"states":STATES,"coupon":coupon,"cod_enabled":cod_settings().get("cod_enabled",True)}
    if request.method=="POST":
        address_id=request.POST.get("address_id")
        if address_id:
            addr=db().addresses.find_one({"_id":oid(address_id),"user_id":str(user["_id"])})
            address={k:addr.get(k,"") for k in ("name","phone","address","landmark","pincode","city","state","state_code","gstin")} if addr else {}
            if address:address["state_code"]=resolve_state_code(address.get("state"),address.get("state_code"),address.get("gstin"))
        else:
            address=address_from_post(request.POST)
        error=address_error(address) if address else "Choose a saved address or enter a new one."
        if error:messages.error(request,error);return render(request,"store/checkout.html",context)
        method=request.POST.get("payment_method","COD")
        if method not in ("COD","Razorpay"):
            messages.error(request,"Select a supported payment method.");return redirect("checkout")
        if method=="Razorpay" and not settings.RAZORPAY_KEY_ID:
            messages.error(request,"Online payment is not configured. Choose Cash on Delivery.");return redirect("checkout")
        if method=="COD":
            cod_ok,cod_error=cod_allowed_for_pin(address["pincode"])
            if not cod_ok:messages.error(request,cod_error);return render(request,"store/checkout.html",context)
            recent_cod_codes=db().cod_otps.count_documents({"user_id":str(user["_id"]),"created_at":{"$gte":now()-timedelta(hours=1)}})
            if recent_cod_codes>=5:
                messages.error(request,"COD confirmation email limit reached. Try again later or choose online payment.")
                return redirect("checkout")
            if totals["grand_total"]<Decimal("199") or totals["grand_total"]>Decimal("5000"):
                messages.error(request,"COD is available only for orders between ₹199 and ₹5,000.");return redirect("checkout")
            if any(x["product"].get("is_customized") for x in totals["lines"]):
                messages.error(request,"COD is unavailable for customized products.");return redirect("checkout")
            if int(user.get("rto_refusals",0))>=2:messages.error(request,"COD is unavailable for this account. Please choose online payment.");return redirect("checkout")
        try:
            order=reserve_and_create_order(user["_id"],cart,products_for(cart.get("items",[])),totals,address,method,coupon)
            if method=="Razorpay":
                amount=int(Decimal(str(order["pricing"]["grand_total"]))*100)
                rp=razorpay_client().order.create({"amount":amount,"currency":"INR","receipt":order["order_number"],"notes":{"order_id":str(order["_id"])}})
                db().orders.update_one({"_id":order["_id"]},{"$set":{"razorpay_order_id":rp["id"]}})
                db().payment_attempts.insert_one({"razorpay_order_id":rp["id"],"order_id":str(order["_id"]),"created_at":now()})
                return render(request,"store/payment.html",{"order":order,"razorpay_order_id":rp["id"],"key_id":settings.RAZORPAY_KEY_ID,"amount":amount,"customer":user})
            code=f"{secrets.randbelow(1000000):06d}"
            challenge={"id":secrets.token_hex(12),"order_id":str(order["_id"]),"user_id":str(user["_id"]),
                "session_id":cart_session_key(request),"code_hash":hashlib.sha256(code.encode()).hexdigest(),"attempts":0,
                "expires_at":now()+timedelta(minutes=10),"created_at":now()}
            db().cod_otps.insert_one(challenge)
            sent=email_user(f"Confirm COD order {order['order_number']}",f"Your Creative Corner COD confirmation code is {code}. It expires in 10 minutes.",user["email"])
            if not sent:
                db().cod_otps.delete_one({"id":challenge["id"]})
                release_reservation(order)
                record_order_transition(order,"Payment Failed",user["_id"],"SMTP email delivery failed")
                db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"failed"}})
                db().carts.update_one({"_id":cart["_id"]},{"$set":{"items":cart.get("items",[]),"coupon_code":cart.get("coupon_code"),
                    "gift_wrap":cart.get("gift_wrap",False),"gift_note":cart.get("gift_note",""),"updated_at":now()}})
                messages.error(request,"We could not send the COD confirmation email. Check SMTP configuration and try again.")
                return redirect("checkout")
            return render(request,"store/cod_verify.html",{"order":order,"challenge_id":challenge["id"]})
        except Exception as exc:messages.error(request,str(exc))
    return render(request,"store/checkout.html",context)

@require_POST
def retry_payment(request,order_id):
    user=user_doc(request)
    order=db().orders.find_one({"_id":oid(order_id),"customer_id":str(user["_id"])}) if user else None
    if not order:return HttpResponseForbidden("Not found")
    if order.get("payment_method")!="Razorpay" or order.get("status")!="Pending Payment" or not order.get("reservation_expires_at") or order["reservation_expires_at"]<=now():
        messages.error(request,"This payment attempt has expired. Please place the order again.");return redirect("orders")
    if not settings.RAZORPAY_KEY_ID:return redirect("orders")
    amount=int(Decimal(str(order["pricing"]["grand_total"]))*100)
    rp=razorpay_client().order.create({"amount":amount,"currency":"INR","receipt":order["order_number"]+"-R","notes":{"order_id":str(order["_id"])}})
    db().orders.update_one({"_id":order["_id"]},{"$set":{"razorpay_order_id":rp["id"],"payment_status":"pending"}})
    db().payment_attempts.insert_one({"razorpay_order_id":rp["id"],"order_id":str(order["_id"]),"created_at":now()})
    return render(request,"store/payment.html",{"order":order,"razorpay_order_id":rp["id"],"key_id":settings.RAZORPAY_KEY_ID,"amount":amount,"customer":user})

@require_POST
def payment_verify(request):
    user=user_doc(request)
    if not user:return redirect("login")
    order=db().orders.find_one({"_id":oid(request.POST.get("order_id")),"customer_id":str(user["_id"])})
    if not order:return HttpResponseForbidden("Invalid order")
    try:
        if request.POST.get("razorpay_order_id")!=order.get("razorpay_order_id"):raise ValueError("Payment attempt does not match this order.")
        razorpay_client().utility.verify_payment_signature({"razorpay_order_id":request.POST.get("razorpay_order_id"),
            "razorpay_payment_id":request.POST.get("razorpay_payment_id"),"razorpay_signature":request.POST.get("razorpay_signature")})
        db().orders.update_one({"_id":order["_id"]},{"$set":{"razorpay_payment_id":request.POST.get("razorpay_payment_id")}})
        paid=finalize_paid_order(db().orders.find_one({"_id":order["_id"]}))
        email_user(f"Payment received - {paid['order_number']}","Your payment is confirmed. Thank you for shopping with Creative Corner.",user["email"])
        messages.success(request,"Payment received. Your order is confirmed.")
        return redirect("orders")
    except Exception:
        latest=db().orders.find_one({"_id":order["_id"]})
        if latest and latest.get("late_capture") and latest.get("razorpay_payment_id"):
            try:refund_paid_order(latest)
            except Exception:pass
        messages.error(request,"Payment verification failed or the stock reservation expired. Any captured late payment is sent for refund reconciliation.")
        return redirect("orders")

def _refund_payment(payment_id, amount, order):
    try:
        razorpay_client().payment.refund(payment_id,{"amount":amount})
        db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"refund_initiated"}})
    except Exception:db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"refund_pending"}})

@csrf_exempt
@require_POST
def razorpay_webhook(request):
    secret=settings.RAZORPAY_WEBHOOK_SECRET
    signature=request.headers.get("X-Razorpay-Signature","")
    expected=hmac.new(secret.encode(),request.body,hashlib.sha256).hexdigest() if secret else ""
    if not secret or not hmac.compare_digest(signature,expected):
        audit("gateway","payment.webhook_invalid","payment","unknown",ip=request.META.get("REMOTE_ADDR"))
        return HttpResponse(status=400)
    try:payload=json.loads(request.body or "{}")
    except ValueError:return HttpResponse(status=400)
    event=payload.get("event")
    event_id=request.headers.get("X-Razorpay-Event-Id")
    if event_id:
        try:db().webhook_events.insert_one({"event_id":event_id,"received_at":now()})
        except DuplicateKeyError:return HttpResponse(status=200)
    entity=payload.get("payload",{}).get("payment",{}).get("entity",{})
    order_entity=payload.get("payload",{}).get("order",{}).get("entity",{})
    rp_order=entity.get("order_id") or order_entity.get("id")
    attempt=db().payment_attempts.find_one({"razorpay_order_id":rp_order})
    order=db().orders.find_one({"_id":oid(attempt["order_id"])}) if attempt else db().orders.find_one({"razorpay_order_id":rp_order})
    if not order:return HttpResponse(status=200)
    if event=="payment.captured":
        if order.get("payment_status")=="paid":
            if entity.get("id") and entity.get("id")!=order.get("razorpay_payment_id"):
                db().orders.update_one({"_id":order["_id"]},{"$set":{"duplicate_payment_detected":True}})
                try:razorpay_client().payment.refund(entity.get("id"),{"amount":entity.get("amount")})
                except Exception:pass
        elif order.get("status")!="Pending Payment":
            db().orders.update_one({"_id":order["_id"]},{"$set":{"razorpay_payment_id":entity.get("id"),"late_capture":True}})
            _refund_payment(entity.get("id"),entity.get("amount"),order)
        else:
            db().orders.update_one({"_id":order["_id"]},{"$set":{"razorpay_payment_id":entity.get("id")}})
            order=db().orders.find_one({"_id":order["_id"]})
            try:
                paid=finalize_paid_order(order)
                customer=db().users.find_one({"_id":oid(order["customer_id"])})
                if customer:email_user(f"Payment received - {paid['order_number']}","Your payment is confirmed. Thank you for shopping with Creative Corner.",customer.get("email"))
            except Exception:_refund_payment(entity.get("id"),entity.get("amount"),order)
    elif event=="payment.failed" and order.get("status")=="Pending Payment":
        db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"failed","last_payment_failure_at":now()}})
    elif event=="order.expired" and order.get("status")=="Pending Payment":
        release_reservation(order)
        try:
            record_order_transition(order,"Payment Failed","payment_gateway","Gateway order expired")
            db().orders.update_one({"_id":order["_id"]},{"$set":{"payment_status":"failed"}})
        except ValueError:pass
    return HttpResponse(status=200)

@require_POST
def verify_cod(request):
    user=user_doc(request)
    if not user:return redirect("login")
    challenge_id=request.POST.get("challenge_id","")
    challenge=db().cod_otps.find_one({"id":challenge_id,"user_id":str(user["_id"]),"session_id":cart_session_key(request),"expires_at":{"$gt":now()}})
    if not challenge or int(challenge.get("attempts",0))>=5:
        messages.error(request,"The code is invalid, expired or has had too many attempts. Please place the order again.")
        return redirect("orders")
    order=db().orders.find_one({"_id":oid(challenge["order_id"]),"customer_id":str(user["_id"])})
    code=request.POST.get("code","").strip()
    if not hmac.compare_digest(challenge["code_hash"],hashlib.sha256(code.encode()).hexdigest()):
        db().cod_otps.update_one({"_id":challenge["_id"]},{"$inc":{"attempts":1}})
        left=4-int(challenge.get("attempts",0))
        messages.error(request,f"That code is incorrect. {left} attempt(s) left." if left>0 else "Too many incorrect attempts.")
        if left>0 and order:return render(request,"store/cod_verify.html",{"order":order,"challenge_id":challenge_id})
        return redirect("orders")
    if not order or order.get("status")!="Pending COD Verification":return redirect("orders")
    try:
        order=finalize_cod_order(order,user["_id"])
        db().cod_otps.delete_one({"_id":challenge["_id"]})
        email_user(f"Order {order['order_number']} confirmed","Your COD order is confirmed. Delivery details will be updated manually by our team.",user["email"])
        messages.success(request,f"Order {order['order_number']} is confirmed.")
    except Exception as e:messages.error(request,str(e))
    return redirect("orders")

def orders(request):
    user=user_doc(request)
    if not user:return redirect("login")
    rows=list(db().orders.find({"customer_id":str(user["_id"])}).sort("created_at",-1))
    return render(request,"store/orders.html",{"orders":rows,"invoice_statuses":INVOICE_STATUSES,"panel":"orders"})

def cancel_order(request,order_id):
    user=user_doc(request);order=db().orders.find_one({"_id":oid(order_id),"customer_id":str(user["_id"])}) if user else None
    if not order:return HttpResponseForbidden("Not found")
    if request.method=="POST":
        try:
            if order["status"] not in ("Confirmed","Processing"):raise ValueError("Orders can only be cancelled before dispatch.")
            cancel_order_and_restock(order,user["_id"],request.POST.get("reason","") or "Customer cancellation")
            messages.success(request,"Order cancelled. Prepaid refunds are sent back to your original payment method.")
        except Exception as e:messages.error(request,str(e))
        return redirect("orders")
    return render(request,"store/cancel_order.html",{"order":order})

def request_return(request,order_id):
    user=user_doc(request);order=db().orders.find_one({"_id":oid(order_id),"customer_id":str(user["_id"])}) if user else None
    if not order:return HttpResponseForbidden("Not found")
    if request.method=="POST":
        delivered_at=next((s["at"] for s in reversed(order.get("tracking_history",[])) if s.get("status")=="Delivered"),None)
        if order.get("status")!="Delivered" or not delivered_at or now()>delivered_at+timedelta(days=7):
            messages.error(request,"Return requests are accepted within 7 days of delivery.");return redirect("orders")
        reason=request.POST.get("reason","")
        if not reason:messages.error(request,"Select a return reason.");return redirect("orders")
        upload=request.FILES.get("unboxing_photo")
        nonreturnable=any(not x.get("is_returnable",True) or x.get("is_customized") or x.get("is_perishable") for x in order.get("line_items",[]))
        if nonreturnable and (reason!="Damaged item" or now()>delivered_at+timedelta(hours=48) or not upload):
            messages.error(request,"Customized, perishable and non-returnable goods qualify only for transit-damage replacement with an unboxing photo within 48 hours.");return redirect("orders")
        if upload and upload.size>MAX_EVIDENCE_BYTES:
            messages.error(request,"Evidence photo must be 4 MB or smaller.");return redirect("orders")
        if any(x.get("category_slug")=="navratri-costumes" for x in order.get("line_items",[])) and request.POST.get("unworn_with_tags")!="on":
            messages.error(request,"Navratri apparel must be unworn with original tags intact.");return redirect("orders")
        evidence_id=""
        if upload:
            try:evidence_id=save_evidence(upload)
            except ValueError as e:messages.error(request,str(e));return redirect("orders")
        try:record_order_transition(order,"Return Requested",user["_id"],reason)
        except ValueError as e:messages.error(request,str(e));return redirect("orders")
        db().return_requests.insert_one({"id":secrets.token_hex(12),"order_id":str(order["_id"]),"order_number":order.get("order_number"),"customer_id":str(user["_id"]),"reason":reason,
            "details":request.POST.get("details",""),"evidence_id":evidence_id,"status":"Pending Review","created_at":now()})
        messages.success(request,"Return request submitted for review.");return redirect("orders")
    return render(request,"store/return.html",{"order":order})

def wishlist(request):
    user=user_doc(request)
    if not user:return redirect("login")
    row=db().wishlists.find_one({"user_id":str(user["_id"])}) or {"product_ids":[]}
    products=list(db().products.find({"_id":{"$in":[oid(x) for x in row["product_ids"] if oid(x)]},"is_active":True}))
    return render(request,"store/wishlist.html",{"products":products,"panel":"wishlist"})

@require_POST
def wishlist_toggle(request,product_id):
    user=user_doc(request)
    if not user:return redirect("login")
    if not oid(product_id) or not db().products.find_one({"_id":oid(product_id)},{"_id":1}):return redirect("wishlist")
    key=str(user["_id"]);row=db().wishlists.find_one({"user_id":key}) or {"user_id":key,"product_ids":[]}
    ids=row["product_ids"]
    if product_id in ids:ids.remove(product_id)
    else:ids.append(product_id)
    db().wishlists.update_one({"user_id":key},{"$set":{"product_ids":ids}},upsert=True)
    return safe_back(request,"wishlist")

@require_POST
def submit_review(request,product_id):
    user=user_doc(request)
    if not user:return redirect("login")
    delivered=db().orders.find_one({"customer_id":str(user["_id"]),"status":{"$in":["Delivered","Return Requested","Return Approved","Return Rejected","Returned"]},"line_items.product_id":product_id})
    if not delivered:messages.error(request,"Reviews are available only after a verified purchase is delivered.");return safe_back(request,"home")
    try:rating=int(request.POST.get("rating",0))
    except ValueError:rating=0
    if rating not in range(1,6):messages.error(request,"Choose a rating from 1 to 5.");return safe_back(request,"home")
    product=db().products.find_one({"_id":oid(product_id)},{"name":1})
    db().reviews.update_one({"product_id":product_id,"customer_id":str(user["_id"])},{"$set":{"rating":rating,"title":request.POST.get("title","")[:120],
        "body":request.POST.get("body","")[:2000],"status":"pending","product_name":(product or {}).get("name",""),"customer_name":user.get("name",""),"created_at":now()}},upsert=True)
    review=db().reviews.find_one({"product_id":product_id,"customer_id":str(user["_id"])})
    db().reviews.update_one({"_id":review["_id"]},{"$set":{"id":str(review["_id"])}})
    messages.success(request,"Review submitted for moderation.");return safe_back(request,"home")

def bulk_inquiry(request):
    if request.method=="POST":
        doc={"business_name":request.POST.get("business_name","").strip(),"contact_name":request.POST.get("contact_name","").strip(),
             "email":request.POST.get("email","").strip(),"phone":request.POST.get("phone","").strip(),"category":request.POST.get("category",""),
             "estimated_quantity":request.POST.get("estimated_quantity",""),"target_delivery_date":request.POST.get("target_delivery_date",""),
             "branding_notes":request.POST.get("branding_notes",""),"status":"New","created_at":now()}
        if not doc["business_name"] or not doc["email"] or not doc["phone"]:messages.error(request,"Business name, email and phone are required.")
        else:
            doc["id"]=secrets.token_hex(12);db().bulk_inquiries.insert_one(doc)
            admins=list(db().users.find({"role":{"$in":["admin","superadmin"]},"is_active":True},{"email":1}))
            for a in admins:email_user("New bulk gifting inquiry",f"New inquiry from {doc['business_name']}. Review it in the admin panel.",a.get("email"))
            messages.success(request,"Thank you. Our team will contact you.");return redirect("bulk_inquiry")
    return render(request,"store/bulk_inquiry.html")

def invoice(request,order_id):
    user=user_doc(request);order=db().orders.find_one({"_id":oid(order_id)})
    if not order or not user or (str(user["_id"])!=order["customer_id"] and user.get("role") not in ("admin","superadmin","fulfillment")):return HttpResponseForbidden()
    if order["status"] not in INVOICE_STATUSES:
        messages.error(request,"An invoice is available once the order is confirmed.");return redirect("orders")
    inv=db().invoices.find_one({"order_id":str(order["_id"])})
    pdf=inv["pdf_bytes"] if inv else store_invoice(order)
    response=HttpResponse(pdf,content_type="application/pdf");response["Content-Disposition"]=f'attachment; filename="{order["order_number"]}.pdf"';return response

def delete_account(request):
    user=user_doc(request)
    if not user:return redirect("login")
    if request.method=="POST":
        db().users.update_one({"_id":user["_id"]},{"$set":{"name":"Deleted Customer","email":f"deleted-{user['_id']}@privacy.invalid",
            "phone":"","marketing_opt_in":False,"deleted":True,"is_active":False,"deleted_at":now()},"$unset":{"password":""},"$inc":{"auth_version":1}})
        db().addresses.delete_many({"user_id":str(user["_id"])})
        db().wishlists.delete_one({"user_id":str(user["_id"])})
        db().carts.delete_many({"user_id":str(user["_id"])})
        db().reviews.update_many({"customer_id":str(user["_id"])},{"$set":{"customer_id":"deleted","customer_name":"Deleted Customer","customer_anonymized":True}})
        db().bulk_inquiries.update_many({"email":user["email"]},{"$set":{"email":"redacted","phone":"redacted","contact_name":"Deleted Customer","anonymized_at":now()}})
        db().orders.update_many({"customer_id":str(user["_id"])},{"$set":{"customer_name":"Deleted Customer","phone":"",
            "shipping_address.name":"Deleted Customer","shipping_address.phone":"","shipping_address.address":"[redacted]",
            "shipping_address.landmark":"","shipping_address.email":""}})
        end_all_sessions(user["_id"])
        request.session.flush();messages.success(request,"Your account details have been anonymized. Legally required order and tax records are retained.")
        return redirect("home")
    return render(request,"store/delete_account.html")

def resend_verification(request):
    if request.method=="POST":
        user=db().users.find_one({"email":request.POST.get("email","").strip().lower()})
        if user and not user.get("is_verified"):
            recent=db().email_verifications.count_documents({"user_id":str(user["_id"]),"created_at":{"$gte":now()-timedelta(hours=1)}})
            if recent<3:
                token=create_token("email_verifications",user["_id"],10)
                email_user("Verify your Creative Corner email",f"Verify your account within 10 minutes: {settings.SITE_URL}{reverse('verify_email')}?token={token}",user["email"])
        messages.success(request,"If the account requires verification, a new link has been sent.")
    return render(request,"store/resend_verification.html")

def privacy_notice(request):
    return render(request,"store/privacy.html")

def help_center(request):
    return render(request,"store/help.html")

def cron_job(request, job):
    """Scheduled jobs for hosts without a worker (Vercel Cron, cron-job.org, etc.).
    Requires the header 'Authorization: Bearer <CRON_SECRET>'; Vercel Cron sends it automatically."""
    secret=settings.CRON_SECRET
    if not secret or not hmac.compare_digest(request.headers.get("Authorization",""),f"Bearer {secret}"):
        return HttpResponse(status=401)
    if job=="expire-reservations":
        return HttpResponse(f"released {expire_stale_reservations(limit=10000)}",content_type="text/plain")
    if job=="low-stock":
        products,admins=send_low_stock_digest()
        return HttpResponse(f"{products} low-stock products, {admins} admins emailed",content_type="text/plain")
    return HttpResponse(status=404)


def brand_asset(request, kind):
    """Public logo / favicon uploaded in Admin → Branding. Versioned URLs (?v=) are cached for a year."""
    from .services import load_brand_asset
    if kind not in ("logo", "favicon"):
        raise Http404
    data, content_type = load_brand_asset(kind)
    if not data:
        if kind == "favicon":
            return HttpResponse(status=204)  # no favicon uploaded yet: answer quietly instead of 404 noise
        raise Http404
    response = HttpResponse(data, content_type=content_type)
    response["Cache-Control"] = "public, max-age=31536000, immutable" if request.GET.get("v") else "public, max-age=300"
    return response
