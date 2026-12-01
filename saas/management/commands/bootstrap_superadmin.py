from __future__ import annotations

import sys
from getpass import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone

from saas.models import AccountProfile


class Command(BaseCommand):
    help = "Create or update the platform superadmin from four newline-delimited stdin values."

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-stdin",
            action="store_true",
            help="Read username, email, phone and password from stdin in that order.",
        )

    def handle(self, *args, **options):
        if options["from_stdin"]:
            values = [sys.stdin.readline().rstrip("\r\n") for _ in range(4)]
            username, email, phone, password = values
            if not all(values):
                raise CommandError("Expected username, email, phone and password on four stdin lines.")
        else:
            username = input("Superadmin username: ").strip()
            email = input("Superadmin email: ").strip()
            phone = input("Superadmin mobile (09xxxxxxxxx): ").strip()
            password = getpass("Superadmin password: ")
            confirmation = getpass("Repeat password: ")
            if password != confirmation:
                raise CommandError("Passwords do not match.")
            if not all((username, email, phone, password)):
                raise CommandError("Username, email, phone and password are required.")
        if not username.replace("_", "").replace("-", "").isalnum():
            raise CommandError("Superadmin username contains unsupported characters.")
        try:
            validate_email(email)
        except ValidationError as exc:
            raise CommandError("Superadmin email is invalid.") from exc
        if not (phone.startswith("09") and phone.isdigit() and len(phone) == 11):
            raise CommandError("Superadmin phone must be an 11-digit Iranian mobile number.")

        User = get_user_model()
        existing = User.objects.filter(username=username).first()
        candidate = existing or User(username=username, email=email)
        try:
            validate_password(password, user=candidate)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages)) from exc

        with transaction.atomic():
            conflicting_email = User.objects.filter(email__iexact=email).exclude(username=username).first()
            if conflicting_email:
                raise CommandError("This email already belongs to a different user.")
            user, _created = User.objects.get_or_create(username=username, defaults={"email": email})
            user.email = email
            user.is_active = True
            user.is_staff = True
            user.is_superuser = True
            user.set_password(password)
            user.save(update_fields=["email", "is_active", "is_staff", "is_superuser", "password"])
            profile, _ = AccountProfile.objects.get_or_create(
                user=user,
                defaults={
                    "phone": phone,
                    "public_role": "platform_admin",
                    "status": "active",
                    "approved_at": timezone.now(),
                },
            )
            profile.phone = phone
            profile.public_role = "platform_admin"
            profile.status = "active"
            profile.must_change_password = False
            profile.password_changed_at = timezone.now()
            profile.save(update_fields=[
                "phone", "public_role", "status", "must_change_password",
                "password_changed_at", "updated_at",
            ])
        self.stdout.write(self.style.SUCCESS(f"Superadmin {username!r} is ready."))
