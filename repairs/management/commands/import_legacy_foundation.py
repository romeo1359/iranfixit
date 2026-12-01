from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from saas.models import (
    AccountProfile,
    Domain,
    Organization,
    OrganizationMembership,
    PlatformCatalogItem,
    SupportTicket,
    SupportTicketMessage,
)

from .import_legacy_users import (
    clean_email,
    clean_national_code,
    clean_phone,
    clean_text,
    parse_datetime,
    rows_for_table,
    truncate,
)


WORKSHOP_COLUMNS = [
    "id",
    "user_id",
    "title",
    "codemeli",
    "javaz_number",
    "javaz_start",
    "javaz_expire",
    "javaz_status",
    "javaz_status_desc",
    "javaz_parvande",
    "license_id",
    "skill_android",
    "skill_iphone",
    "mobile_number",
    "phone_number",
    "address",
    "codeposti",
    "father",
    "birthdate",
    "sh_meli",
    "married",
    "military",
    "location",
    "location_active",
    "file1",
    "file2",
    "file3",
    "file4",
    "file5",
    "file6",
    "file7",
    "enable",
    "status",
    "created",
    "modified",
]

FAULT_COLUMNS = ["id", "title", "description"]
MOBILELIST_COLUMNS = ["id", "brands", "title", "image"]
WORKSHOPUSER_COLUMNS = ["id", "workshop_id", "user_id", "customer_id", "title", "enable"]
TICKET_COLUMNS = [
    "id",
    "subject",
    "content",
    "html",
    "ticketstatus_id",
    "ticketpriority_id",
    "user_id",
    "agent_id",
    "post_id",
    "phone_number",
    "alert_type",
    "email",
    "ticketcategory_id",
    "filesrc1",
    "filesrc2",
    "filesrc3",
    "created",
    "modified",
    "completed",
]
TICKETCOMMENT_COLUMNS = ["id", "content", "user_id", "ticket_id", "filesrc1", "filesrc2", "filesrc3", "created", "modified"]
TICKETCATEGORY_COLUMNS = ["id", "title", "types"]

TICKET_CATEGORY_MAP = {
    1: "access",
    2: "technical",
    3: "support",
    4: "technical",
    5: "billing",
    6: "access",
    7: "feature",
    8: "access",
}


@dataclass
class Stats:
    users_corrected: int = 0
    organizations_created: int = 0
    organizations_updated: int = 0
    memberships_created: int = 0
    memberships_updated: int = 0
    memberships_skipped: int = 0
    domains_created: int = 0
    issues_created: int = 0
    issues_updated: int = 0
    device_models_created: int = 0
    device_models_updated: int = 0
    tickets_created: int = 0
    tickets_updated: int = 0
    ticket_messages_created: int = 0
    ticket_messages_updated: int = 0
    tenant_owned_skipped: int = 0

    def bump(self, field, amount=1):
        setattr(self, field, getattr(self, field) + amount)


def boolish(value):
    try:
        return bool(int(value or 0))
    except (TypeError, ValueError):
        return False


def legacy_slug(prefix, legacy_id):
    return f"{prefix}-{legacy_id}"


def clean_location(value):
    text = clean_text(value)
    match = re.search(r"LatLng\(([-\d.]+)\s*,\s*([-\d.]+)\)", text)
    if not match:
        return None, None
    try:
        return match.group(1), match.group(2)
    except Exception:
        return None, None


class Command(BaseCommand):
    help = "Import safe public/shared legacy CakePHP foundation data after users are imported."

    def add_arguments(self, parser):
        parser.add_argument("sql_dump", help="Path to the legacy CakePHP .sql dump.")
        parser.add_argument("--apply", action="store_true", help="Write changes. Default is dry-run.")
        parser.add_argument("--limit-workshops", type=int, default=0)
        parser.add_argument("--limit-catalog", type=int, default=0)
        parser.add_argument("--base-domain", default="localhost")

    def handle(self, *args, **options):
        if getattr(settings, "ENABLE_DJANGO_TENANTS", False) and connection.schema_name != "public":
            raise CommandError("Run this command from the public schema.")

        sql_path = Path(options["sql_dump"])
        if not sql_path.exists():
            raise CommandError(f"SQL dump not found: {sql_path}")

        sql_text = sql_path.read_text(encoding="utf-8", errors="replace")
        workshops = list(rows_for_table(sql_text, "workshops", WORKSHOP_COLUMNS))
        faults = list(rows_for_table(sql_text, "faults", FAULT_COLUMNS))
        device_models = list(rows_for_table(sql_text, "mobilelists", MOBILELIST_COLUMNS))
        workshopusers = list(rows_for_table(sql_text, "workshopusers", WORKSHOPUSER_COLUMNS))
        tickets = list(rows_for_table(sql_text, "tickets", TICKET_COLUMNS))
        ticketcomments = list(rows_for_table(sql_text, "ticketcomments", TICKETCOMMENT_COLUMNS))
        ticketcategories = list(rows_for_table(sql_text, "ticketcategories", TICKETCATEGORY_COLUMNS))

        if options["limit_workshops"]:
            workshops = workshops[: options["limit_workshops"]]
        if options["limit_catalog"]:
            faults = faults[: options["limit_catalog"]]
            device_models = device_models[: options["limit_catalog"]]

        dry_run = not options["apply"]
        self.stdout.write(
            self.style.WARNING("DRY RUN - no changes will be written.")
            if dry_run
            else self.style.SUCCESS("Applying legacy foundation import.")
        )
        self.stdout.write(f"Legacy workshops found: {len(workshops)}")
        self.stdout.write(f"Legacy workshopusers found: {len(workshopusers)}")
        self.stdout.write(f"Legacy faults found: {len(faults)}")
        self.stdout.write(f"Legacy device models found: {len(device_models)}")
        self.stdout.write(f"Legacy support tickets found: {len(tickets)}")
        self.stdout.write(f"Legacy support comments found: {len(ticketcomments)}")

        Organization.auto_create_schema = False
        if dry_run:
            with transaction.atomic():
                stats = self._import(workshops, workshopusers, faults, device_models, tickets, ticketcomments, ticketcategories, options["base_domain"])
                transaction.set_rollback(True)
        else:
            with transaction.atomic():
                stats = self._import(workshops, workshopusers, faults, device_models, tickets, ticketcomments, ticketcategories, options["base_domain"])

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Legacy foundation import summary"))
        for field in stats.__dataclass_fields__:
            self.stdout.write(f"{field}: {getattr(stats, field)}")

    def _import(self, workshops, workshopusers, faults, device_models, tickets, ticketcomments, ticketcategories, base_domain):
        stats = Stats()
        self._correct_legacy_users(stats)
        workshop_owner_users = {int(row["workshop_id"]): int(row["user_id"]) for row in workshopusers if row.get("customer_id") is None}
        ticket_category_titles = {int(row["id"]): clean_text(row.get("title")) for row in ticketcategories}

        for row in workshops:
            org, created = self._upsert_organization(row, workshop_owner_users.get(int(row["id"])))
            stats.bump("organizations_created" if created else "organizations_updated")
            if self._ensure_domain(org, base_domain):
                stats.bump("domains_created")
            if self._ensure_owner_membership(org, row, workshop_owner_users.get(int(row["id"]))):
                stats.bump("memberships_created")
            elif self._owner_user(row, workshop_owner_users.get(int(row["id"]))):
                stats.bump("memberships_updated")
            else:
                stats.bump("memberships_skipped")

        for row in faults:
            _, created = self._upsert_catalog_item(
                item_type="customer_issue",
                name=truncate(row.get("title"), 160) or f"Legacy fault {row['id']}",
                category="legacy-cakephp",
                parent_name="",
                metadata={
                    "legacy_cakephp": {
                        "table": "faults",
                        "id": row.get("id"),
                        "description": clean_text(row.get("description")),
                    }
                },
            )
            stats.bump("issues_created" if created else "issues_updated")

        for row in device_models:
            brand = truncate(row.get("brands"), 160)
            title = truncate(row.get("title"), 160)
            if not title:
                continue
            _, created = self._upsert_catalog_item(
                item_type="device_model",
                name=title,
                category="",
                parent_name=brand,
                image_url=clean_text(row.get("image")),
                metadata={
                    "legacy_cakephp": {
                        "table": "mobilelists",
                        "id": row.get("id"),
                        "brand": brand,
                    }
                },
            )
            stats.bump("device_models_created" if created else "device_models_updated")

        ticket_map = {}
        for row in tickets:
            ticket, created = self._upsert_ticket(row, ticket_category_titles)
            ticket_map[int(row["id"])] = ticket
            stats.bump("tickets_created" if created else "tickets_updated")

        for row in ticketcomments:
            ticket = ticket_map.get(int(row.get("ticket_id") or 0)) or SupportTicket.objects.filter(
                metadata__legacy_cakephp__ticket_id=row.get("ticket_id")
            ).first()
            if not ticket:
                continue
            _, created = self._upsert_ticket_message(ticket, row)
            stats.bump("ticket_messages_created" if created else "ticket_messages_updated")

        # These records belong to tenant schemas in the current project. Their safe
        # import comes after schemas are created and workshop ownership is verified.
        stats.tenant_owned_skipped = 13844 + 3854 + 22092
        return stats

    def _correct_legacy_users(self, stats):
        manager_group = Group.objects.get_or_create(name="پنل: مدیر")[0]
        old_panel_groups = Group.objects.filter(name__in=["پنل: پذیرش", "پنل: مدیر کل"])
        User = get_user_model()
        legacy_profiles = AccountProfile.objects.filter(metadata__legacy_cakephp__user_id__isnull=False).select_related("user")
        for profile in legacy_profiles:
            changed = []
            if profile.public_role != "workshop_owner":
                profile.public_role = "workshop_owner"
                changed.append("public_role")
            if changed:
                profile.save(update_fields=changed + ["updated_at"])
                stats.bump("users_corrected")
            user = profile.user
            user.groups.add(manager_group)
            user.groups.remove(*old_panel_groups)
            if user.is_staff:
                User.objects.filter(pk=user.pk).update(is_staff=False)

    def _upsert_organization(self, row, workshopuser_owner_id):
        legacy_id = int(row["id"])
        title = truncate(row.get("title"), 180) or f"تعمیرگاه قدیمی {legacy_id}"
        slug = legacy_slug("legacy-workshop", legacy_id)
        owner = self._owner_user(row, workshopuser_owner_id)
        lat, lng = clean_location(row.get("location"))

        org = Organization.objects.filter(metadata__legacy_cakephp__workshop_id=legacy_id).first()
        created = False
        if not org:
            org, created = Organization.objects.get_or_create(
                slug=slug,
                defaults={
                    "name": title,
                    "schema_name": f"legacy_workshop_{legacy_id}",
                    "organization_type": Organization.TYPE_WORKSHOP,
                },
            )

        org.name = title
        org.slug = slug
        org.organization_type = Organization.TYPE_WORKSHOP
        org.owner = owner
        org.status = "active" if boolish(row.get("enable")) else "suspended"
        org.phone = clean_phone(row.get("mobile_number"))
        org.email = clean_email(getattr(owner, "email", ""))
        org.national_id = clean_national_code(row.get("codemeli")) or truncate(row.get("codemeli"), 20)
        org.license_number = truncate(row.get("javaz_number"), 80)
        org.address = clean_text(row.get("address"))
        org.postal_code = truncate(row.get("codeposti"), 20)
        org.latitude = lat
        org.longitude = lng
        metadata = org.metadata or {}
        metadata["legacy_cakephp"] = {
            "workshop_id": legacy_id,
            "owner_user_id": row.get("user_id"),
            "workshopuser_owner_id": workshopuser_owner_id,
            "title": clean_text(row.get("title")),
            "phone_number": clean_text(row.get("phone_number")),
            "javaz_start": clean_text(row.get("javaz_start")),
            "javaz_expire": clean_text(row.get("javaz_expire")),
            "javaz_status": row.get("javaz_status"),
            "javaz_parvande": clean_text(row.get("javaz_parvande")),
            "license_id": row.get("license_id"),
            "skill_android": row.get("skill_android"),
            "skill_iphone": row.get("skill_iphone"),
            "father": clean_text(row.get("father")),
            "birthdate": clean_text(row.get("birthdate")),
            "sh_meli": clean_text(row.get("sh_meli")),
            "married": row.get("married"),
            "military": row.get("military"),
            "location": clean_text(row.get("location")),
            "location_active": row.get("location_active"),
            "files": [clean_text(row.get(f"file{i}")) for i in range(1, 8) if clean_text(row.get(f"file{i}"))],
            "status": row.get("status"),
            "enable": row.get("enable"),
            "created": clean_text(row.get("created")),
            "modified": clean_text(row.get("modified")),
        }
        org.metadata = metadata
        org.save()

        created_at = parse_datetime(row.get("created"))
        if created_at and created:
            Organization.objects.filter(pk=org.pk).update(created_at=created_at)
        return org, created

    def _ensure_domain(self, org, base_domain):
        domain = f"{org.slug}.{base_domain}".lower()
        _, created = Domain.objects.get_or_create(domain=domain, defaults={"tenant": org, "is_primary": True})
        return created

    def _ensure_owner_membership(self, org, row, workshopuser_owner_id):
        owner = self._owner_user(row, workshopuser_owner_id)
        if not owner:
            return False
        _, created = OrganizationMembership.objects.update_or_create(
            organization=org,
            user=owner,
            defaults={
                "role": "owner",
                "status": "active" if boolish(row.get("enable")) else "suspended",
                "is_primary": True,
                "is_internal_account": False,
            },
        )
        profile = getattr(owner, "saas_profile", None)
        if profile and not profile.organization_name:
            profile.organization_name = org.name
            profile.save(update_fields=["organization_name", "updated_at"])
        return created

    def _owner_user(self, row, workshopuser_owner_id):
        legacy_user_id = int(workshopuser_owner_id or row.get("user_id") or 0)
        if not legacy_user_id:
            return None
        profile = AccountProfile.objects.filter(metadata__legacy_cakephp__user_id=legacy_user_id).select_related("user").first()
        return profile.user if profile else None

    def _upsert_catalog_item(self, *, item_type, name, category, parent_name, metadata, image_url=""):
        item, created = PlatformCatalogItem.objects.get_or_create(
            item_type=item_type,
            name=name,
            category=category,
            parent_name=parent_name,
            defaults={
                "image_url": image_url[:200],
                "is_active": True,
                "metadata": metadata,
            },
        )
        item.image_url = image_url[:200]
        item.is_active = True
        item.metadata = {**(item.metadata or {}), **metadata}
        item.save()
        return item, created

    def _upsert_ticket(self, row, ticket_category_titles):
        legacy_id = int(row["id"])
        created_by = self._legacy_user(row.get("user_id"))
        assigned_to = self._legacy_user(row.get("agent_id"))
        organization = self._primary_legacy_organization(created_by)
        created_at = parse_datetime(row.get("created"))
        modified_at = parse_datetime(row.get("modified"))
        completed_at = parse_datetime(row.get("completed"))
        files = [clean_text(row.get(f"filesrc{i}")) for i in range(1, 4) if clean_text(row.get(f"filesrc{i}"))]
        category_id = int(row.get("ticketcategory_id") or 0)

        ticket = SupportTicket.objects.filter(metadata__legacy_cakephp__ticket_id=legacy_id).first()
        created = False
        if not ticket:
            ticket = SupportTicket()
            created = True

        ticket.organization = organization
        ticket.created_by = created_by
        ticket.assigned_to = assigned_to
        ticket.title = truncate(row.get("subject"), 180) or f"تیکت قدیمی {legacy_id}"
        ticket.category = TICKET_CATEGORY_MAP.get(category_id, "support")
        ticket.priority = "normal"
        ticket.status = SupportTicket.STATUS_RESOLVED if completed_at else SupportTicket.STATUS_PENDING_ADMIN
        ticket.last_message_at = completed_at or modified_at or created_at or ticket.last_message_at
        ticket.metadata = {
            **(ticket.metadata or {}),
            "legacy_cakephp": {
                "ticket_id": legacy_id,
                "ticketstatus_id": row.get("ticketstatus_id"),
                "ticketpriority_id": row.get("ticketpriority_id"),
                "ticketcategory_id": row.get("ticketcategory_id"),
                "ticketcategory_title": ticket_category_titles.get(category_id, ""),
                "post_id": row.get("post_id"),
                "phone_number": clean_phone(row.get("phone_number")),
                "email": clean_email(row.get("email")),
                "alert_type": row.get("alert_type"),
                "html": clean_text(row.get("html")),
                "files": files,
                "created": clean_text(row.get("created")),
                "modified": clean_text(row.get("modified")),
                "completed": clean_text(row.get("completed")),
            },
        }
        ticket.save()
        date_updates = {}
        if created_at:
            date_updates["created_at"] = created_at
        if modified_at:
            date_updates["updated_at"] = modified_at
        if date_updates:
            SupportTicket.objects.filter(pk=ticket.pk).update(**date_updates)

        content = clean_text(row.get("content"))
        if content:
            self._ensure_initial_ticket_message(ticket, created_by, content, created_at, files)
        return ticket, created

    def _ensure_initial_ticket_message(self, ticket, sender, body, created_at, files):
        body = self._body_with_files(body, files)
        query = SupportTicketMessage.objects.filter(ticket=ticket, sender=sender, body=body)
        if created_at:
            query = query.filter(created_at=created_at)
        if query.exists():
            return
        message = SupportTicketMessage.objects.create(
            ticket=ticket,
            sender=sender,
            sender_is_admin=False,
            body=body,
        )
        if created_at:
            SupportTicketMessage.objects.filter(pk=message.pk).update(created_at=created_at)

    def _upsert_ticket_message(self, ticket, row):
        sender = self._legacy_user(row.get("user_id"))
        created_at = parse_datetime(row.get("created"))
        files = [clean_text(row.get(f"filesrc{i}")) for i in range(1, 4) if clean_text(row.get(f"filesrc{i}"))]
        body = self._body_with_files(clean_text(row.get("content")) or f"کامنت قدیمی {row['id']}", files)
        sender_is_admin = bool(sender and sender.is_staff)
        query = SupportTicketMessage.objects.filter(ticket=ticket, sender=sender, body=body)
        if created_at:
            query = query.filter(created_at=created_at)
        message = query.first()
        if message:
            if message.sender_is_admin != sender_is_admin:
                message.sender_is_admin = sender_is_admin
                message.save(update_fields=["sender_is_admin"])
            return message, False

        message = SupportTicketMessage.objects.create(
            ticket=ticket,
            sender=sender,
            sender_is_admin=sender_is_admin,
            body=body,
        )
        if created_at:
            SupportTicketMessage.objects.filter(pk=message.pk).update(created_at=created_at)
        return message, True

    def _body_with_files(self, body, files):
        if not files:
            return body
        return f"{body}\n\nفایل‌های قدیمی: {', '.join(files)}"

    def _legacy_user(self, legacy_user_id):
        try:
            legacy_user_id = int(legacy_user_id or 0)
        except (TypeError, ValueError):
            return None
        if not legacy_user_id:
            return None
        profile = AccountProfile.objects.filter(metadata__legacy_cakephp__user_id=legacy_user_id).select_related("user").first()
        return profile.user if profile else None

    def _primary_legacy_organization(self, user):
        if not user:
            return None
        membership = OrganizationMembership.objects.filter(
            user=user,
            organization__metadata__legacy_cakephp__workshop_id__isnull=False,
        ).select_related("organization").order_by("-is_primary", "id").first()
        return membership.organization if membership else None
