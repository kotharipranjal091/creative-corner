from django.core.management.base import BaseCommand
from store.services import send_low_stock_digest


class Command(BaseCommand):
    help = "Email a daily digest of products at or below their reorder threshold"

    def handle(self, *args, **kwargs):
        products, admins = send_low_stock_digest()
        self.stdout.write(self.style.SUCCESS(f"Low-stock digest: {products} products, sent to {admins} admins") if products else "No low-stock products.")
