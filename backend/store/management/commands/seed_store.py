from django.core.management.base import BaseCommand
from store.admin_setup import ensure_superadmin
from datetime import datetime, timezone, timedelta
from bson import ObjectId
from bson.decimal128 import Decimal128
from store.db import db, ensure_indexes
class Command(BaseCommand):
    help="Seed Creative Corner categories, sample products and local demo superadmin"
    def handle(self,*args,**kwargs):
        ensure_indexes();d=db();now=datetime.now(timezone.utc)
        cats=[
          ("Packaging Materials","packaging-materials"),("Diwali Products","diwali-products"),
          ("Navratri Costumes & Accessories","navratri-costumes"),("Gift Hampers","gift-hampers"),
          ("Teddy Bears","teddy-bears"),("General Gift Items","general-gifts")]
        for i,(name,slug) in enumerate(cats):
            if not d.categories.find_one({"slug":slug}):
                _id=ObjectId();d.categories.insert_one({"_id":_id,"id":str(_id),"name":name,"slug":slug,
                    "parent_slug":None,"banner_image":"","active":True,"display_order":i,"created_at":now})
        samples=[
          ("Festive Gift Box","festive-gift-box","packaging-materials","PKG-001",499,120,"Premium rigid gift box for festive packaging.","4819","18"),
          ("Diwali Decorative Lantern","diwali-lantern","diwali-products","DIA-001",799,45,"Decorative lantern for Diwali celebrations.","9405","12"),
          ("Navratri Chaniya Choli","navratri-chaniya-choli","navratri-costumes","NAV-001",1499,25,"Colorful festive outfit. Select size at checkout.","6204","12"),
          ("Premium Celebration Hamper","celebration-hamper","gift-hampers","HAM-001",1299,30,"Curated festive gifting hamper.","2106","12"),
          ("Classic Teddy Bear","classic-teddy-bear","teddy-bears","TED-001",899,35,"Soft plush teddy bear.","9503","12"),
          ("Personalized Gift Mug","personalized-gift-mug","general-gifts","GIF-001",349,80,"A thoughtful everyday gifting choice.","6912","12")]
        for name,slug,cat,sku,price,stock,desc,hsn,gst in samples:
            if not d.products.find_one({"sku":sku}):
                _id=ObjectId();d.products.insert_one({"_id":_id,"id":str(_id),"name":name,"slug":slug,"category_slug":cat,"sku":sku,
                    "mrp":Decimal128(str(price)),"stock_qty":stock,"reserved_qty":0,"moq":1,"reorder_threshold":5,"description":desc,"is_active":True,
                    "images":[],"tags":["gift","festive"],"attributes":{},"variants":[],"tier_prices":[],"gst_rate":gst,"hsn":hsn,
                    "country_of_origin":"India","is_customized":False,"is_fragile":False,"is_returnable":True,"is_perishable":False,"created_at":now})
        if not d.events.find_one({"slug":"welcome-festive"}):
            _id=ObjectId();d.events.insert_one({"_id":_id,"id":str(_id),"name":"Welcome Festive Offer","slug":"welcome-festive",
                "active":True,"start_at":now-timedelta(days=1),"end_at":now+timedelta(days=30),
                "discount_type":"percent","discount_value":"10","priority":10,"category_slugs":["diwali-products","gift-hampers"],
                "product_ids":[],"created_at":now})
        admin, created = ensure_superadmin()
        admin_status = "created" if created else "already exists (password unchanged)"
        self.stdout.write(self.style.SUCCESS(f"Seeded catalog. Superadmin {admin_status}: {admin['email']}"))
