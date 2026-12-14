from django.core.management.base import BaseCommand
from django.contrib.auth.hashers import identify_hasher
from app1.models import users


class Command(BaseCommand):
    help = "Safely hashes any legacy plaintext user passwords in the database."

    def handle(self, *args, **options):
        migrated = 0
        for user in users.objects.all():
            raw = user.password or ""
            try:
                identify_hasher(raw)
            except ValueError:
                if raw:
                    user.set_password(raw)
                    user.save(update_fields=["password"])
                    migrated += 1
        self.stdout.write(self.style.SUCCESS(f"Migrated {migrated} legacy plaintext password(s)."))
