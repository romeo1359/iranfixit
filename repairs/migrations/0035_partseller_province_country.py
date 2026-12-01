# Generated for IranFixit v18.6.0 - supplier regional matching
from django.db import migrations, models


def fill_supplier_region(apps, schema_editor):
    PartSeller = apps.get_model("repairs", "PartSeller")
    AccountProfile = apps.get_model("saas", "AccountProfile")
    OrganizationMembership = apps.get_model("saas", "OrganizationMembership")
    for seller in PartSeller.objects.select_related("user").all():
        province = seller.province or ""
        city = seller.city or ""
        if seller.user_id:
            profile = AccountProfile.objects.filter(user_id=seller.user_id).first()
            if profile:
                province = province or profile.province or ""
                city = city or profile.city or ""
            membership = OrganizationMembership.objects.filter(user_id=seller.user_id, organization__organization_type="supplier").select_related("organization").first()
            if membership and membership.organization:
                province = province or membership.organization.province or ""
                city = city or membership.organization.city or ""
        updates = []
        if province and seller.province != province:
            seller.province = province
            updates.append("province")
        if city and seller.city != city:
            seller.city = city
            updates.append("city")
        if not seller.country:
            seller.country = "ایران"
            updates.append("country")
        if updates:
            seller.save(update_fields=updates)


class Migration(migrations.Migration):
    dependencies = [
        ("repairs", "0034_auctionbid_bidder_user_auctionbid_organization_and_more"),
        ("saas", "0005_alter_platformauditlog_action_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="partseller",
            name="province",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="partseller",
            name="country",
            field=models.CharField(blank=True, default="ایران", max_length=80),
        ),
        migrations.RunPython(fill_supplier_region, migrations.RunPython.noop),
    ]
