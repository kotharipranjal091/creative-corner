from django.core.management.base import BaseCommand, CommandError
from store.admin_setup import ensure_superadmin
from store.db import ensure_indexes


class Command(BaseCommand):
    help = "Create the initial Creative Corner superadmin using ADMIN_* values from .env"

    def handle(self, *args, **options):
        try:
            ensure_indexes()
            user, created = ensure_superadmin()
        except Exception as exc:
            raise CommandError(str(exc)) from exc
        if created:
            self.stdout.write(self.style.SUCCESS(f"Superadmin created: {user['email']}"))
            self.stdout.write("Sign in at /login/ and open /admin-panel/ to manage the store.")
        else:
            self.stdout.write(self.style.WARNING(f"Superadmin already exists: {user['email']}. Existing password was not changed."))
