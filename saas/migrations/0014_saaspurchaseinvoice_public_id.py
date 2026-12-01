import uuid

from django.db import migrations, models


def populate_public_ids(apps, schema_editor):
    """Assign a distinct UUID to every invoice created before this field existed."""
    invoice_model = apps.get_model("saas", "SaasPurchaseInvoice")
    invoices_without_id = invoice_model.objects.filter(public_id__isnull=True)
    for invoice in invoices_without_id.iterator():
        invoice.public_id = uuid.uuid4()
        invoice.save(update_fields=["public_id"])


class Migration(migrations.Migration):
    dependencies = [("saas", "0013_alter_accountprofile_public_role_and_more")]

    operations = [
        migrations.AddField(
            model_name="saaspurchaseinvoice",
            name="public_id",
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.RunPython(populate_public_ids, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="saaspurchaseinvoice",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
    ]
