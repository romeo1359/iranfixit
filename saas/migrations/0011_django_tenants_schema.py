from __future__ import annotations

import re

from django.db import migrations, models
import django.db.models.deletion


SCHEMA_RE = re.compile(r"[^a-z0-9_]+")


def normalize_schema_name(value: str, fallback: str) -> str:
    raw = (value or fallback or "tenant").strip().lower().replace("-", "_")
    raw = SCHEMA_RE.sub("_", raw)
    raw = re.sub(r"_+", "_", raw).strip("_")
    if not raw:
        raw = fallback or "tenant"
    if not re.match(r"^[a-z_]", raw):
        raw = f"t_{raw}"
    return raw[:63]


def forwards(apps, schema_editor):
    Organization = apps.get_model("saas", "Organization")
    Domain = apps.get_model("saas", "Domain")
    used = set()
    for org in Organization.objects.order_by("-is_default", "id"):
        if org.schema_name:
            base = normalize_schema_name(org.schema_name, f"tenant_{org.pk}")
        elif org.is_default and "iranfixit_default" not in used:
            # ``public`` is reserved for SHARED_APPS. The default workshop
            # still needs a real tenant schema because public pages use repair,
            # auction and catalogue models from TENANT_APPS.
            base = "iranfixit_default"
        else:
            base = normalize_schema_name(org.slug or org.name, f"tenant_{org.pk}")
            if base == "public":
                base = f"tenant_{org.pk}"
        schema = base
        suffix = 2
        while schema in used or Organization.objects.filter(schema_name=schema).exclude(pk=org.pk).exists():
            tail = f"_{suffix}"
            schema = f"{base[:63 - len(tail)]}{tail}"
            suffix += 1
        used.add(schema)
        Organization.objects.filter(pk=org.pk).update(schema_name=schema)

        domains = []
        if org.custom_domain:
            domains.append(org.custom_domain.strip().lower())
        if org.is_default:
            domains.extend(["localhost", "127.0.0.1"])
        elif org.slug:
            domains.append(f"{org.slug}.localhost")
        for i, domain in enumerate(dict.fromkeys(d for d in domains if d)):
            Domain.objects.get_or_create(
                domain=domain,
                defaults={"tenant_id": org.pk, "is_primary": i == 0},
            )


def backwards(apps, schema_editor):
    Domain = apps.get_model("saas", "Domain")
    Domain.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("saas", "0010_seed_control_center_issues_supplier_modules"),
    ]

    operations = [
        migrations.AddField(
            model_name="organization",
            name="schema_name",
            # The final unique CharField below creates both the unique
            # constraint and PostgreSQL's pattern-ops index. Creating an
            # indexed temporary field here as well makes Django enqueue the
            # same ``*_like`` index twice on a clean PostgreSQL database.
            field=models.CharField(blank=True, max_length=63, null=True),
        ),
        migrations.CreateModel(
            name="Domain",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("domain", models.CharField(db_index=True, max_length=253, unique=True)),
                ("is_primary", models.BooleanField(db_index=True, default=True)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="domains", to="saas.organization")),
            ],
            options={
                "verbose_name": "دامنه tenant",
                "verbose_name_plural": "دامنه‌های tenant",
                "ordering": ["-is_primary", "domain"],
            },
        ),
        migrations.RunPython(forwards, backwards),
        migrations.AlterField(
            model_name="organization",
            name="schema_name",
            field=models.CharField(db_index=True, max_length=63, unique=True),
        ),
    ]
