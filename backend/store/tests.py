from django.test import SimpleTestCase
from decimal import Decimal
from datetime import datetime, timezone, timedelta
from unittest import mock
from bson import ObjectId
from .pricing import money, discount_amount, cart_totals


def product(mrp, **extra):
    return {"_id": ObjectId(), "mrp": str(mrp), "category_slug": "gifts", "sku": "SKU-" + ObjectId().__str__()[-4:], **extra}


def cart(*pairs, **kwargs):
    items = [{"product_id": str(p["_id"]), "qty": q} for p, q in pairs]
    return cart_totals(items, {str(p["_id"]): p for p, _ in pairs}, kwargs.pop("events", []), **kwargs)


class PricingTests(SimpleTestCase):
    def test_money_rounding(self):
        self.assertEqual(money("10.125"), Decimal("10.13"))

    def test_percentage_discount(self):
        self.assertEqual(discount_amount({"mrp": "1000"}, {"discount_type": "percent", "discount_value": "10"}), Decimal("100"))

    def test_capped_discount(self):
        self.assertEqual(discount_amount({"mrp": "5000"}, {"discount_type": "capped_percent", "discount_value": "20", "discount_cap": "500"}), Decimal("500"))

    def test_discount_never_crosses_cost_floor_or_60_percent(self):
        self.assertEqual(discount_amount({"mrp": "1000", "cost_floor": "500"}, {"discount_type": "percent", "discount_value": "90"}), Decimal("500"))

    def test_coupon_does_not_stack_with_event_without_permission(self):
        p = product(1000)
        event = {"active": True, "start_at": datetime.now(timezone.utc) - timedelta(days=1), "end_at": datetime.now(timezone.utc) + timedelta(days=1),
                 "discount_type": "percent", "discount_value": "20", "category_slugs": ["gifts"], "priority": 1}
        without = cart((p, 1), events=[event])
        with_coupon = cart((p, 1), events=[event], coupon={"discount_type": "percent", "discount_value": "10", "allow_event_stacking": False})
        self.assertEqual(without["subtotal"], with_coupon["subtotal"])
        self.assertEqual(with_coupon["coupon_discount"], Decimal("0.00"))

    def test_flat_coupon_applies_once_per_order(self):
        result = cart((product(1000), 10), coupon={"discount_type": "flat", "discount_value": "100"})
        self.assertEqual(result["coupon_discount"], Decimal("100.00"))
        self.assertEqual(result["subtotal"], Decimal("9900.00"))

    def test_percent_coupon_cap_limits_whole_order(self):
        result = cart((product(1000), 10), coupon={"discount_type": "percent", "discount_value": "10", "discount_cap": "200"})
        self.assertEqual(result["subtotal"], Decimal("9800.00"))

    def test_coupon_split_across_lines_adds_up(self):
        result = cart((product(333), 1), (product(667), 1), coupon={"discount_type": "flat", "discount_value": "100"})
        self.assertEqual(sum(l["line_total"] for l in result["lines"]), result["subtotal"])
        self.assertEqual(result["subtotal"], Decimal("900.00"))

    def test_archived_product_is_not_priced(self):
        result = cart((product(500, is_active=False), 1))
        self.assertEqual(result["lines"], [])

    def test_blank_coupon_fields_do_not_crash(self):
        result = cart((product(500), 1), coupon={"discount_type": "percent", "discount_value": "", "min_cart_value": ""})
        self.assertEqual(result["subtotal"], Decimal("500.00"))

    def test_free_shipping_threshold(self):
        self.assertEqual(cart((product(1000), 1))["shipping"], Decimal("0.00"))

    def test_flat_shipping_below_threshold(self):
        self.assertEqual(cart((product(500), 1))["shipping"], Decimal("79.00"))

    def test_bundle_offer_applies_only_when_all_products_are_present(self):
        p1, p2 = product(500), product(500)
        bundle = {"active": True, "product_ids": [str(p1["_id"]), str(p2["_id"])], "discount_type": "percent", "discount_value": "10"}
        result = cart((p1, 1), (p2, 1), bundles=[bundle])
        self.assertEqual(result["bundle_savings"], Decimal("100.00"))
        self.assertEqual(result["subtotal"], Decimal("900.00"))
        self.assertEqual(cart((p1, 1), bundles=[bundle])["bundle_savings"], Decimal("0.00"))


class GstTests(SimpleTestCase):
    def order(self, **address):
        return {"shipping_address": address, "line_items": [{"name": "Box", "qty": 1, "unit_price": "1180", "line_total": "1180", "gst_rate": "18"}],
                "pricing": {"shipping": "79", "gift_wrap": "0"}}

    def test_state_name_gives_intra_state_tax(self):
        from .services import calculate_gst
        rows = calculate_gst(self.order(state="Maharashtra"), store_state_code="27")
        self.assertEqual(rows[0]["cgst"] + rows[0]["sgst"], Decimal("180.00"))
        self.assertEqual(rows[0]["igst"], Decimal("0"))

    def test_other_state_gives_igst(self):
        from .services import calculate_gst
        rows = calculate_gst(self.order(state="Karnataka"), store_state_code="27")
        self.assertEqual(rows[0]["igst"], Decimal("180.00"))

    def test_shipping_is_on_the_invoice(self):
        from .services import calculate_gst
        rows = calculate_gst(self.order(state="Maharashtra"), store_state_code="27")
        self.assertEqual(rows[-1]["description"], "Shipping & handling")
        self.assertEqual(sum(r["total"] for r in rows), Decimal("1259"))

    def test_resolve_state_code(self):
        from .services import resolve_state_code
        self.assertEqual(resolve_state_code("Tamil Nadu"), "33")
        self.assertEqual(resolve_state_code("", "", "27ABCDE1234F1Z5"), "27")


class OrderStateMachineTests(SimpleTestCase):
    def test_delivered_order_cannot_return_to_payment_pending(self):
        from .services import ORDER_TRANSITIONS
        self.assertNotIn("Pending Payment", ORDER_TRANSITIONS["Delivered"])

    def test_pre_dispatch_cancellation_is_allowed(self):
        from .services import ORDER_TRANSITIONS
        self.assertIn("Cancelled", ORDER_TRANSITIONS["Confirmed"])
        self.assertIn("Cancelled", ORDER_TRANSITIONS["Processing"])

    def test_shipped_order_cannot_be_cancelled(self):
        from .services import ORDER_TRANSITIONS
        self.assertNotIn("Cancelled", ORDER_TRANSITIONS["Shipped"])

    def test_cancel_of_delivered_order_changes_nothing(self):
        """Regression: cancelling a delivered order used to restock and refund before failing."""
        from . import services
        order = {"_id": ObjectId(), "status": "Delivered", "payment_status": "paid", "inventory_committed": True, "line_items": []}
        with mock.patch.object(services, "restore_stock") as restock, mock.patch.object(services, "refund_paid_order") as refund, \
             mock.patch.object(services, "db") as fake_db:
            with self.assertRaises(ValueError):
                services.cancel_order_and_restock(order, "admin", "test")
            restock.assert_not_called(); refund.assert_not_called(); fake_db.assert_not_called()

    def test_second_concurrent_cancel_is_rejected(self):
        """Regression: a double-click cancel used to restock twice."""
        from . import services
        order = {"_id": ObjectId(), "status": "Confirmed", "line_items": []}
        fake = mock.MagicMock()
        fake.return_value.orders.update_one.return_value.modified_count = 0  # someone else already changed it
        with mock.patch.object(services, "db", fake), mock.patch.object(services, "restore_stock") as restock:
            with self.assertRaises(ValueError):
                services.cancel_order_and_restock(order, "customer", "test")
            restock.assert_not_called()


class TemplateTests(SimpleTestCase):
    def test_all_templates_compile(self):
        from pathlib import Path
        from django.conf import settings
        from django.template.loader import get_template
        root = Path(settings.TEMPLATES[0]["DIRS"][0])
        for path in root.rglob("*.html"):
            get_template(str(path.relative_to(root)).replace("\\", "/"))

    def test_every_url_name_resolves(self):
        from django.urls import reverse
        for name in ("home", "search", "cart", "checkout", "admin_login", "admin_dashboard", "admin_orders", "admin_products",
                     "admin_product_new", "admin_categories", "admin_campaigns", "admin_returns", "admin_inquiries", "admin_cod",
                     "admin_analytics", "admin_audit", "admin_staff", "gst_register"):
            reverse(name)
