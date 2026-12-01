from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from saas.models import PlatformAuditLog


class Command(BaseCommand):
    help = "Reset an active superadmin password interactively from the server shell only."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True, help="Superadmin username")

    @transaction.atomic
    def handle(self, *args, **options):
        username = (options.get("username") or "").strip()
        User = get_user_model()
        admin = User.objects.filter(username=username, is_superuser=True, is_active=True).first()
        if not admin:
            raise CommandError("Active superadmin account was not found.")

        password = getpass("New password: ")
        confirmation = getpass("Repeat new password: ")
        if not password or password != confirmation:
            raise CommandError("Passwords are empty or do not match.")
        try:
            validate_password(password, user=admin)
        except ValidationError as exc:
            raise CommandError(" ".join(exc.messages)) from exc

        admin.set_password(password)
        admin.save(update_fields=["password"])
        PlatformAuditLog.objects.create(
            target_user=admin,
            action="password_reset",
            description="رمز سوپرادمین فقط از فرمان تعاملی امن روی سرور بازنشانی شد.",
        )
        self.stdout.write(self.style.SUCCESS(f"Password reset completed for {username}."))
