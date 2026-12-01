from __future__ import annotations

import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import BaseCommand, CommandError
from django.db import connection, transaction

from saas.models import Organization
from saas.services import public_schema_context, tenant_schema_context


CONFIRM_TOKEN = "IRANFIXIT-RAW-RESET"
TENANT_PREFIXES = ("customers_", "devices_", "technicians_", "repairs_", "billing_")
TENANT_PRESERVE = {
    "django_migrations",
    "repairs_iranprovince",
    "repairs_irancity",
    "repairs_repairissuecategory",
    "repairs_repairissueoption",
    "billing_iranianbank",
}
PUBLIC_OPERATIONAL_TABLES = {
    # Authentication/session traces are operational data and must not survive a raw reset.
    "django_session",
    "django_admin_log",
    "authtoken_token",
    "axes_accessattempt",
    "axes_accesslog",
    "saas_accountprofile",
    "saas_organizationmembership",
    "saas_supportticketmessage",
    "saas_supportticket",
    "saas_webpushsubscription",
    "saas_paymentcallbackroute",
    "saas_personalpaymentlink",
    "saas_saaspurchaseinvoiceitem",
    "saas_saaspurchaseinvoice",
    "saas_organizationmodulesubscription",
    "saas_subscription",
    "saas_platformauditlog",
    "saas_platformadvertisementclick",
    "saas_masteritemadoption",
    "saas_publicregistrationrequest",
    "saas_registrationrequest",
}
MEDIA_SUBDIRS = {
    "repairs", "repair-attachments", "support-tickets", "technicians", "profiles",
    "customers", "inventory", "registrations", "chat", "chats", "warranty",
}


def quote(name: str) -> str:
    return connection.ops.quote_name(name)


class Command(BaseCommand):
    help = "Destructively reset all operational data and keep only system catalog/configuration."

    def add_arguments(self, parser):
        parser.add_argument("--confirm", required=True)
        parser.add_argument("--delete-media", action="store_true")
        parser.add_argument("--delete-superusers", action="store_true", help="حذف سوپرادمین‌ها نیز انجام شود؛ پس از آن باید createsuperuser اجرا شود.")

    def handle(self, *args, **options):
        if options["confirm"] != CONFIRM_TOKEN:
            raise CommandError(f"برای پاک‌سازی باید --confirm {CONFIRM_TOKEN} وارد شود.")
        if not connection.vendor in {"postgresql", "sqlite"}:
            raise CommandError("این فرمان فقط برای PostgreSQL و SQLite بررسی شده است.")

        with public_schema_context():
            organizations = list(Organization.objects.exclude(schema_name="public").only("id", "name", "schema_name"))

        self.stdout.write(self.style.WARNING(f"پاک‌سازی عملیاتی {len(organizations)} پنل شروع شد."))
        tenant_table_count = 0
        for org in organizations:
            with tenant_schema_context(org.schema_name):
                tables = set(connection.introspection.table_names())
                targets = sorted(t for t in tables if t.startswith(TENANT_PREFIXES) and t not in TENANT_PRESERVE)
                if targets:
                    self._clear_tables(targets)
                    tenant_table_count += len(targets)
                self.stdout.write(f"  {org.schema_name}: {len(targets)} جدول عملیاتی پاک شد.")

        with public_schema_context(), transaction.atomic():
            public_tables = set(connection.introspection.table_names())
            targets = sorted(PUBLIC_OPERATIONAL_TABLES & public_tables)
            if targets:
                self._clear_tables(targets)
            # Release ownership and balances without deleting tenant/catalog metadata.
            Organization.objects.update(owner=None, sms_credit_balance_toman=0)
            # Delete ordinary accounts only after tenant data and shared relations are cleared.
            User = get_user_model()
            user_qs = User.objects.all() if options["delete_superusers"] else User.objects.filter(is_superuser=False)
            user_ids = list(user_qs.values_list("id", flat=True))
            if user_ids:
                table = quote(User._meta.db_table)
                placeholders = ",".join(["%s"] * len(user_ids))
                with connection.cursor() as cursor:
                    cursor.execute(f"DELETE FROM {table} WHERE id IN ({placeholders})", user_ids)

        if options["delete_media"]:
            self._delete_media()
        cache.clear()

        # Restore only safe system defaults; never demo users or operational records.
        from repairs.sms_templates import ensure_default_sms_templates
        for org in organizations:
            with tenant_schema_context(org.schema_name):
                ensure_default_sms_templates()

        self.stdout.write(self.style.SUCCESS(
            f"نسخه خام آماده شد: {tenant_table_count} جدول tenant و {len(PUBLIC_OPERATIONAL_TABLES)} گروه جدول عمومی بررسی شد."
        ))
        if options["delete_superusers"]:
            self.stdout.write(self.style.WARNING("همه کاربران از جمله سوپرادمین‌ها حذف شدند؛ اکنون createsuperuser اجرا کنید."))
        else:
            self.stdout.write(self.style.WARNING("سوپرادمین‌ها و کاتالوگ‌های سیستمی حفظ شدند؛ سایر کاربران باید دوباره ثبت‌نام کنند."))

    def _clear_tables(self, tables):
        if not tables:
            return
        with connection.cursor() as cursor:
            if connection.vendor == "postgresql":
                qualified = ", ".join(quote(table) for table in tables)
                cursor.execute(f"TRUNCATE TABLE {qualified} RESTART IDENTITY CASCADE")
            else:
                cursor.execute("PRAGMA foreign_keys=OFF")
                try:
                    for table in tables:
                        cursor.execute(f"DELETE FROM {quote(table)}")
                    if "sqlite_sequence" in connection.introspection.table_names():
                        placeholders = ",".join(["%s"] * len(tables))
                        cursor.execute(f"DELETE FROM sqlite_sequence WHERE name IN ({placeholders})", tables)
                finally:
                    cursor.execute("PRAGMA foreign_keys=ON")

    def _delete_media(self):
        root = Path(settings.MEDIA_ROOT).resolve()
        if not root.exists() or root == Path("/"):
            return
        for name in MEDIA_SUBDIRS:
            target = (root / name).resolve()
            if root not in target.parents or target == root:
                raise CommandError(f"مسیر media ناامن تشخیص داده شد: {target}")
            if target.exists():
                shutil.rmtree(target)
        self.stdout.write("فایل‌های عملیاتی media حذف شدند.")
