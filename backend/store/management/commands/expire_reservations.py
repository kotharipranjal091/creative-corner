from django.core.management.base import BaseCommand
from store.services import expire_stale_reservations


class Command(BaseCommand):
    help = "Release expired 10-minute online-payment and COD verification stock reservations"

    def handle(self, *args, **kwargs):
        self.stdout.write(self.style.SUCCESS(f"Expired and released {expire_stale_reservations(limit=10000)} reservations"))
