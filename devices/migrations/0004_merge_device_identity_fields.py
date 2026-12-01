# Merge migration for the two historical 0003 device migrations.
# Safe for projects that previously received 0003_device_marketing_name and
# for fresh installs using 0003_device_identity_fields.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0003_device_identity_fields"),
        ("devices", "0003_device_marketing_name"),
    ]

    operations = []
