from django.db import migrations


def retire_legacy_import_module(apps, schema_editor):
    ProductModule = apps.get_model("saas", "ProductModule")
    PlanModule = apps.get_model("saas", "PlanModule")
    module = ProductModule.objects.filter(code="iranfixit-migration").first()
    if not module:
        return
    # Keep invoice/subscription references for audit, but remove this legacy
    # feature from future plan entitlements and sales.
    PlanModule.objects.filter(module_id=module.pk).delete()
    ProductModule.objects.filter(pk=module.pk).update(is_active=False)


class Migration(migrations.Migration):
    dependencies = [("saas", "0081_platformbrandingsetting_google_site_verification")]

    operations = [migrations.RunPython(retire_legacy_import_module, migrations.RunPython.noop)]
