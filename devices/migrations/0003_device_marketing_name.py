# Compatibility placeholder.
#
# Some previous builds accidentally created a parallel migration named
# 0003_device_marketing_name. Keeping this no-op migration in the tree allows
# existing local databases/projects that already have that filename to merge
# cleanly with 0003_device_identity_fields.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("devices", "0002_imeireport"),
    ]

    operations = []
