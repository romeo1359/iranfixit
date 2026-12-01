from django.db import migrations


class Migration(migrations.Migration):
    """Compatibility shim for v18.30 packages that shipped two 0011 files.

    Keep this file so overwriting an existing v18.30 checkout removes the
    conflicting operations while preserving a single leaf migration graph.
    """

    dependencies = [
        ("saas", "0011_django_tenants_schema"),
    ]

    operations = []
