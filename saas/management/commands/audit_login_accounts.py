from __future__ import annotations

import csv
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from repairs.view_support import canonical_iran_mobile
from saas.models import AccountProfile, OrganizationMembership
from saas.services import (
    BUSINESS_PROVISIONING_ROLES,
    _organization_type_for_role,
    approve_profile_on_public_schema,
    business_organization_for_user,
    provisioning_state,
)


class Command(BaseCommand):
    help = (
        "Audit login readiness for all shared accounts and optionally apply only "
        "safe, idempotent repairs (phone normalization, legacy password-reset flags, "
        "and missing business workspace/owner membership)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply-safe",
            action="store_true",
            help="Apply safe/idempotent repairs. Never resets a real user's password.",
        )
        parser.add_argument(
            "--report",
            default="login_account_audit.csv",
            help="CSV output path (default: login_account_audit.csv in project root).",
        )

    def handle(self, *args, **options):
        apply_safe = bool(options["apply_safe"])
        report_path = Path(options["report"])
        if not report_path.is_absolute():
            report_path = Path(settings.BASE_DIR) / report_path
        report_path.parent.mkdir(parents=True, exist_ok=True)

        public_schema = getattr(settings, "PUBLIC_SCHEMA_NAME", "public")
        current_schema = getattr(connection, "schema_name", public_schema)
        schema_ctx = None
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and current_schema != public_schema:
            try:
                from django_tenants.utils import schema_context
            except ImportError:
                schema_ctx = None
            else:
                schema_ctx = schema_context(public_schema)

        if schema_ctx is not None:
            with schema_ctx:
                rows, counters = self._audit(apply_safe)
        else:
            rows, counters = self._audit(apply_safe)

        with report_path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "user_id",
                    "username",
                    "name",
                    "role",
                    "profile_status",
                    "auth_active",
                    "usable_password",
                    "phone",
                    "canonical_phone",
                    "issues",
                    "safe_repairs",
                ],
            )
            writer.writeheader()
            writer.writerows(rows)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Login account audit finished."))
        self.stdout.write(f"users: {counters['users']}")
        self.stdout.write(f"accounts with issues: {counters['issue_users']}")
        self.stdout.write(f"unusable passwords: {counters['unusable_password']}")
        self.stdout.write(f"duplicate canonical phones: {counters['duplicate_phone_users']}")
        self.stdout.write(f"active profile / inactive auth mismatches: {counters['inactive_auth']}")
        self.stdout.write(f"missing business workspace/membership: {counters['workspace_issue']}")
        self.stdout.write(f"safe repairs applied: {counters['repairs'] if apply_safe else 0}")
        self.stdout.write(f"report: {report_path}")
        if counters["unusable_password"]:
            self.stdout.write(
                self.style.WARNING(
                    "Accounts with unusable passwords were NOT assigned a shared password. "
                    "Those users must set a new password through /forgot-password/ (OTP) or an explicit admin reset."
                )
            )
        if counters["duplicate_phone_users"]:
            self.stdout.write(
                self.style.WARNING(
                    "Duplicate mobile accounts were not merged automatically. Login can now try all candidates, "
                    "but password recovery intentionally refuses ambiguous mobile numbers until an admin reviews them."
                )
            )

    def _audit(self, apply_safe: bool):
        User = get_user_model()
        profiles = list(AccountProfile.objects.select_related("user").order_by("id"))
        profile_by_user = {profile.user_id: profile for profile in profiles}

        canonical_groups = defaultdict(list)
        for profile in profiles:
            canonical = canonical_iran_mobile(profile.phone)
            if canonical and len(canonical) == 11 and canonical.startswith("09"):
                canonical_groups[canonical].append(profile)
        duplicate_user_ids = {
            profile.user_id
            for group in canonical_groups.values()
            if len(group) > 1
            for profile in group
        }

        counters = Counter()
        rows = []
        users = list(User.objects.order_by("id"))
        counters["users"] = len(users)

        for user in users:
            profile = profile_by_user.get(user.id)
            issues = []
            repairs = []
            canonical = canonical_iran_mobile(profile.phone if profile else user.username)

            if not user.is_superuser and not user.has_usable_password():
                issues.append("unusable_password")
                counters["unusable_password"] += 1
                if apply_safe and profile and not profile.must_change_password:
                    profile.must_change_password = True
                    profile.save(update_fields=["must_change_password", "updated_at"])
                    repairs.append("marked_password_reset_required")
                    counters["repairs"] += 1

            if profile and profile.status == "active" and not user.is_active:
                issues.append("active_profile_but_auth_inactive")
                counters["inactive_auth"] += 1

            if user.id in duplicate_user_ids:
                issues.append("duplicate_canonical_phone")
                counters["duplicate_phone_users"] += 1

            # Normalize only a unique phone owner. We never rewrite a duplicate
            # number because that would silently decide which historical account wins.
            if (
                profile
                and canonical
                and len(canonical) == 11
                and canonical.startswith("09")
                and user.id not in duplicate_user_ids
                and profile.phone != canonical
            ):
                issues.append("legacy_phone_format")
                if apply_safe and not AccountProfile.objects.filter(phone=canonical).exclude(pk=profile.pk).exists():
                    profile.phone = canonical
                    profile.save(update_fields=["phone", "updated_at"])
                    repairs.append("normalized_profile_phone")
                    counters["repairs"] += 1

            username_canonical = canonical_iran_mobile(user.username)
            if (
                username_canonical
                and len(username_canonical) == 11
                and username_canonical.startswith("09")
                and user.username != username_canonical
                and user.id not in duplicate_user_ids
            ):
                issues.append("legacy_mobile_username_format")
                if apply_safe and not User.objects.filter(username=username_canonical).exclude(pk=user.pk).exists():
                    user.username = username_canonical
                    user.save(update_fields=["username"])
                    repairs.append("normalized_mobile_username")
                    counters["repairs"] += 1

            if profile and profile.status == "active" and profile.public_role in BUSINESS_PROVISIONING_ROLES:
                target_type = _organization_type_for_role(profile.public_role)
                organization = business_organization_for_user(user, target_type, create_if_missing=False) if target_type else None
                owner_ok = bool(
                    organization
                    and OrganizationMembership.objects.filter(
                        organization=organization,
                        user=user,
                        role="owner",
                        status="active",
                    ).exists()
                )
                if organization is None or not owner_ok or provisioning_state(profile) != "ready":
                    issues.append("business_workspace_or_owner_membership_incomplete")
                    counters["workspace_issue"] += 1
                    if apply_safe:
                        try:
                            repaired_org = approve_profile_on_public_schema(profile)
                        except Exception as exc:  # keep audit running for other users
                            issues.append(f"workspace_repair_failed:{type(exc).__name__}")
                        else:
                            if repaired_org:
                                repairs.append("repaired_business_workspace")
                                counters["repairs"] += 1

            if profile and profile.public_role == "workshop_staff" and profile.status == "active":
                memberships = list(
                    OrganizationMembership.objects.filter(
                        user=user,
                        is_internal_account=True,
                    ).select_related("organization")
                )
                active_memberships = [
                    m for m in memberships
                    if m.status == "active" and m.organization.status in {"trial", "active"}
                ]
                if not active_memberships:
                    issues.append("internal_staff_without_active_membership")

            if issues:
                counters["issue_users"] += 1

            rows.append(
                {
                    "user_id": user.id,
                    "username": user.username,
                    "name": user.get_full_name(),
                    "role": profile.public_role if profile else "-",
                    "profile_status": profile.status if profile else "-",
                    "auth_active": user.is_active,
                    "usable_password": user.has_usable_password(),
                    "phone": profile.phone if profile else "",
                    "canonical_phone": canonical or "",
                    "issues": "|".join(issues),
                    "safe_repairs": "|".join(repairs),
                }
            )

        return rows, counters
