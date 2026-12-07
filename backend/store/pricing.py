from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from django.conf import settings
D = Decimal


def dec(value, default="0"):
    try:return D(str(value if value not in (None, "") else default))
    except Exception:return D(default)


def money(value):
    return dec(value).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def floor_of(product):
    return dec(product.get("cost_floor"), "1") or D("1")


def discount_amount(product, event):
    price=dec(product.get("mrp")); value=dec(event.get("discount_value"))
    if event.get("discount_type")=="flat": amount=value
    else:
        amount=price*value/D("100")
        if event.get("discount_type")=="capped_percent" and event.get("discount_cap") not in (None, ""):
            amount=min(amount,dec(event.get("discount_cap")))
    cap=price if event.get("override_discount_cap",False) else price*D("0.60")
    return min(max(D("0"),amount),max(D("0"),price-floor_of(product)),cap)


def active_discount(product, all_events):
    now=datetime.now(timezone.utc); matches=[]
    for event in all_events:
        if not event.get("active",True): continue
        if event.get("start_at") and event["start_at"]>now: continue
        if event.get("end_at") and event["end_at"]<=now: continue
        if str(product.get("_id")) not in [str(x) for x in event.get("product_ids",[])] and product.get("category_slug") not in event.get("category_slugs",[]): continue
        matches.append(event)
    if not matches:return None
    return sorted(matches,key=lambda e:(int(e.get("priority",0)),discount_amount(product,e)),reverse=True)[0]


def tier_price(product, qty):
    for tier in sorted(product.get("tier_prices",[]),key=lambda x:int(x.get("min_qty",0)),reverse=True):
        if qty>=int(tier.get("min_qty",0)): return money(tier.get("unit_price",product["mrp"]))
    return money(product["mrp"])


def unit_price(product, all_events, qty=1):
    """Per-unit price after event and quantity-tier pricing. Coupons are applied per order in cart_totals."""
    mrp=dec(product.get("mrp")); event=active_discount(product,all_events)
    event_discount=discount_amount(product,event) if event else D("0")
    base=max(D("1"),mrp-event_discount)
    tier=tier_price(product,qty)
    if tier<base: base=max(floor_of(product),tier)
    final=max(floor_of(product),base)
    return money(final),event,money(mrp-final)


def coupon_discount_for(lines, coupon):
    """Order-level coupon discount. A flat coupon is taken off once per order and a percentage
    coupon's cap limits the whole order, not each unit."""
    eligible=[l for l in lines if not l["event"] or coupon.get("allow_event_stacking",False)]
    eligible_total=sum((l["line_total"] for l in eligible),D("0"))
    if eligible_total<=0:return D("0"),eligible
    value=dec(coupon.get("discount_value"))
    discount=eligible_total*value/D("100") if coupon.get("discount_type","percent")=="percent" else value
    if coupon.get("discount_cap") not in (None,""):discount=min(discount,dec(coupon["discount_cap"]))
    floor_room=sum((max(D("0"),l["line_total"]-floor_of(l["product"])*l["qty"]) for l in eligible),D("0"))
    discount=min(discount,eligible_total,floor_room)
    if not coupon.get("override_discount_cap",False):
        eligible_mrp=sum((l["mrp"]*l["qty"] for l in eligible),D("0"))
        discount=min(discount,max(D("0"),eligible_mrp*D("0.60")-(eligible_mrp-eligible_total)))
    return money(max(D("0"),discount)),eligible


def cart_totals(items, products, all_events, coupon=None, gift_wrap=False, gift_note="", bundles=None):
    lines=[]; mrp_total=D("0")
    for item in items:
        p=products.get(item["product_id"])
        if not p or p.get("is_active") is False:continue
        qty=int(item["qty"]); variant=None
        if item.get("variant_id"):
            variant=next((v for v in p.get("variants",[]) if str(v.get("id"))==str(item["variant_id"])),None)
            if not variant:continue
        priced_product=dict(p)
        if variant and variant.get("mrp") not in (None,""):priced_product["mrp"]=variant["mrp"]
        price,event,saving=unit_price(priced_product,all_events,qty)
        mrp=dec(priced_product.get("mrp"))
        line=money(price*qty); mrp_total+=mrp*qty
        lines.append({"product":p,"variant":variant,"qty":qty,"mrp":money(mrp),"unit_price":price,"line_total":line,"saving":money(saving*qty),"event":event})
    subtotal=sum((l["line_total"] for l in lines),D("0"))
    total_weight=sum(dec(x["product"].get("weight_kg"))*x["qty"] for x in lines)
    volumetric_weight=sum((dec(x["product"].get("length_cm"))*dec(x["product"].get("width_cm"))*dec(x["product"].get("height_cm"))/D("5000"))*x["qty"] for x in lines)
    chargeable_weight=max(total_weight,volumetric_weight,D("0"))
    bulky=chargeable_weight>D("10")
    bundle_savings=D("0"); used=set(); now=datetime.now(timezone.utc)
    for bundle in bundles or []:
        if not bundle.get("active",True):continue
        if bundle.get("start_at") and bundle["start_at"]>now:continue
        if bundle.get("end_at") and bundle["end_at"]<=now:continue
        required=[str(x) for x in bundle.get("product_ids",[])]
        matched=[line for line in lines if str(line["product"]["_id"]) in required]
        if not required or len({str(x["product"]["_id"]) for x in matched})!=len(set(required)) or any(str(x["product"]["_id"]) in used for x in matched):continue
        bundle_qty=min(x["qty"] for x in matched)
        per_bundle=sum((x["unit_price"] for x in matched),D("0"))
        value=dec(bundle.get("discount_value"))
        discount=(per_bundle*value/D("100")) if bundle.get("discount_type","percent")=="percent" else value
        bundle_floor_room=sum(max(D("0"),x["line_total"]-floor_of(x["product"])*x["qty"]) for x in matched)
        discount=money(min(discount*bundle_qty,per_bundle*bundle_qty,bundle_floor_room,max(D("0"),mrp_total*D("0.60")-(mrp_total-subtotal))))
        if discount<=0:continue
        _distribute(matched,discount,"bundle_saving")
        for line in matched:line["bundle_name"]=bundle.get("name")
        subtotal-=discount;bundle_savings+=discount;used.update(str(x["product"]["_id"]) for x in matched)
    coupon_total=D("0")
    if coupon:
        coupon_total,eligible=coupon_discount_for(lines,coupon)
        if coupon_total>0:
            _distribute(eligible,coupon_total,"coupon_discount")
            subtotal-=coupon_total
    threshold=dec(settings.FREE_SHIPPING_THRESHOLD)
    standard=dec(settings.STANDARD_SHIPPING_FEE)
    if bulky: shipping=standard+(chargeable_weight-D("10"))*dec(settings.BULKY_RATE_PER_KG)
    else: shipping=D("0") if subtotal>=threshold or not lines else standard
    wrap=dec(settings.GIFT_WRAP_FEE) if gift_wrap and lines else D("0")
    return {"lines":lines,"subtotal":money(subtotal),"mrp_total":money(mrp_total),"savings":money(mrp_total-subtotal),"bundle_savings":money(bundle_savings),
            "coupon_discount":money(coupon_total),"shipping":money(shipping),"gift_wrap":money(wrap),"grand_total":money(subtotal+shipping+wrap),
            "gift_note":(gift_note or "")[:250],"gift_wrap_enabled":bool(gift_wrap)}


def _distribute(lines, amount, key):
    """Spread an order-level discount across lines in proportion to their value, to the paisa."""
    base=sum((l["line_total"] for l in lines),D("0"))
    remaining=money(amount)
    for i,line in enumerate(lines):
        share=remaining if i==len(lines)-1 else (money(amount*line["line_total"]/base) if base else D("0"))
        share=min(share,line["line_total"])
        line["line_total"]=money(line["line_total"]-share)
        line[key]=money(dec(line.get(key))+share)
        remaining-=share
