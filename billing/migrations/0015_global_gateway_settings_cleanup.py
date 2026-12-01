from django.db import migrations, models
from django.db.models import Q


GATEWAY_CODES = ["sep", "zarinpal", "zibal", "mellat", "sadad"]


def cleanup_gateway_settings(apps, schema_editor):
    PaymentGatewaySetting = apps.get_model("billing", "PaymentGatewaySetting")
    PaymentTransaction = apps.get_model("billing", "PaymentTransaction")

    copy_fields = [
        "merchant_id",
        "terminal_id",
        "username",
        "password_encrypted",
        "api_key_encrypted",
        "request_url",
        "payment_url",
        "verify_url",
        "description",
    ]

    kept_ids = []
    for code in GATEWAY_CODES:
        rows = list(
            PaymentGatewaySetting.objects.filter(gateway=code)
            .order_by("-is_default", "-is_active", "-updated_at", "id")
        )
        if rows:
            keep = next((row for row in rows if row.organization_id is None), rows[0])
            if keep.organization_id is not None:
                keep.organization_id = None
                keep.save(update_fields=["organization"])
        else:
            keep = PaymentGatewaySetting.objects.create(gateway=code, organization_id=None)
            rows = [keep]

        for row in rows:
            if row.pk == keep.pk:
                continue
            for field in copy_fields:
                if not getattr(keep, field, None) and getattr(row, field, None):
                    setattr(keep, field, getattr(row, field))
            if not keep.is_active and row.is_active:
                keep.is_active = True
            if not keep.is_default and row.is_default:
                keep.is_default = True
            if not keep.sandbox and row.sandbox:
                keep.sandbox = True
            if (not keep.timeout_seconds or keep.timeout_seconds == 20) and row.timeout_seconds:
                keep.timeout_seconds = row.timeout_seconds
            PaymentTransaction.objects.filter(gateway_setting_id=row.pk).update(gateway_setting_id=keep.pk)
            row.delete()

        keep.organization_id = None
        keep.save()
        kept_ids.append(keep.pk)

    # Historical unsupported/duplicate rows are not valid platform settings.
    for row in PaymentGatewaySetting.objects.exclude(pk__in=kept_ids):
        if row.gateway in GATEWAY_CODES:
            fallback = PaymentGatewaySetting.objects.filter(gateway=row.gateway, organization_id__isnull=True).first()
            if fallback:
                PaymentTransaction.objects.filter(gateway_setting_id=row.pk).update(gateway_setting_id=fallback.pk)
                row.delete()

    defaults = list(
        PaymentGatewaySetting.objects.filter(pk__in=kept_ids, is_default=True)
        .order_by("-is_active", "gateway", "id")
    )
    if len(defaults) > 1:
        for row in defaults[1:]:
            row.is_default = False
            row.save(update_fields=["is_default"])


class Migration(migrations.Migration):
    atomic = False
    dependencies = [
        ("billing", "0014_accountparty_organization_bankaccount_organization_and_more"),
        ("saas", "0003_seed_default_tenant_and_legacy_accounts"),
    ]

    operations = [
        migrations.RunPython(cleanup_gateway_settings, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="paymentgatewaysetting",
            constraint=models.UniqueConstraint(
                fields=("gateway",),
                condition=Q(organization__isnull=True),
                name="billing_global_gateway_unique",
            ),
        ),
    ]
