from django.db import migrations, models
from django.db.models import F, Q


def remove_mismatched_owner_memberships(apps, schema_editor):
    Membership = apps.get_model("saas", "OrganizationMembership")
    Membership.objects.filter(
        role="owner",
        status="active",
        organization__owner__isnull=False,
    ).exclude(user_id=F("organization__owner_id")).update(
        status="removed",
        is_primary=False,
    )


class Migration(migrations.Migration):
    dependencies = [("saas", "0049_announcements_and_theft_renewal")]

    operations = [
        migrations.RunPython(remove_mismatched_owner_memberships, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="organization",
            constraint=models.UniqueConstraint(
                fields=("owner", "organization_type"),
                condition=Q(owner__isnull=False, status__in=["pending", "trial", "active"]),
                name="saas_unique_live_business_owner_type",
            ),
        ),
    ]
