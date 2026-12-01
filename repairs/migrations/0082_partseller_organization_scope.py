from django.db import migrations, models
import django.db.models.deletion


def scope_legacy_part_sellers(apps, schema_editor):
    PartSeller = apps.get_model("repairs", "PartSeller")
    InventoryPart = apps.get_model("repairs", "InventoryPart")
    OrganizationMembership = apps.get_model("saas", "OrganizationMembership")
    Organization = apps.get_model("saas", "Organization")

    copy_fields = [
        "phone", "email", "province", "city", "country", "address", "note",
        "store_description", "working_hours", "is_open_for_visits", "is_active",
        "completed_sales_count", "trust_score",
    ]

    def defaults_from(seller):
        return {field: getattr(seller, field) for field in copy_fields}

    def attach_or_clone(seller, organization_id):
        if not organization_id:
            return seller
        existing = (
            PartSeller.objects.filter(organization_id=organization_id, name=seller.name)
            .exclude(pk=seller.pk)
            .first()
        )
        if existing:
            return existing
        if seller.organization_id in (None, organization_id):
            seller.organization_id = organization_id
            seller.save(update_fields=["organization"])
            return seller
        clone = PartSeller.objects.create(
            organization_id=organization_id,
            user=None,
            name=seller.name,
            **defaults_from(seller),
        )
        return clone

    for seller in PartSeller.objects.filter(organization__isnull=True):
        org_ids = list(
            InventoryPart.objects.filter(
                seller_id=seller.id,
                organization_id__isnull=False,
            )
            .values_list("organization_id", flat=True)
            .distinct()
        )

        if not org_ids and seller.user_id:
            org_ids = list(
                OrganizationMembership.objects.filter(
                    user_id=seller.user_id,
                    status="active",
                    organization__organization_type="workshop",
                )
                .values_list("organization_id", flat=True)
                .distinct()
            )
            if not org_ids:
                org_ids = list(
                    Organization.objects.filter(
                        owner_id=seller.user_id,
                        organization_type="supplier",
                    )
                    .values_list("id", flat=True)[:1]
                )

        if not org_ids:
            continue

        primary = attach_or_clone(seller, org_ids[0])
        if primary.pk != seller.pk:
            InventoryPart.objects.filter(seller_id=seller.id, organization_id=org_ids[0]).update(seller_id=primary.pk)

        for organization_id in org_ids[1:]:
            scoped = attach_or_clone(seller, organization_id)
            InventoryPart.objects.filter(seller_id=seller.id, organization_id=organization_id).update(seller_id=scoped.pk)


class Migration(migrations.Migration):

    dependencies = [
        ("saas", "0042_platform_tax_and_invoice_breakdown"),
        ("repairs", "0081_auction_center_views_inquiries"),
    ]

    operations = [
        migrations.AddField(
            model_name="partseller",
            name="organization",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="part_sellers",
                to="saas.organization",
            ),
        ),
        migrations.AlterField(
            model_name="partseller",
            name="name",
            field=models.CharField(max_length=200),
        ),
        migrations.RunPython(scope_legacy_part_sellers, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="partseller",
            constraint=models.UniqueConstraint(
                fields=("organization", "name"),
                name="repairs_partseller_org_name_unique",
            ),
        ),
    ]
