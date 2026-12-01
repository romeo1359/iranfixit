from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from repairs.catalog_names import normalize_catalog_model_name, normalize_compatible_model_list
from saas.models import PlatformCatalogItem


class Command(BaseCommand):
    help = "Import the bundled, normalized device brand/model catalog into the shared catalog."

    def add_arguments(self, parser):
        parser.add_argument(
            "--replace-source",
            action="store_true",
            help="Refresh and normalize names previously imported from bundled Excel sources.",
        )

    @staticmethod
    def _merge_model_rows(source, target):
        changed = []
        for field in (
            "factory_model_name",
            "description",
            "image_url",
            "seo_title",
            "seo_description",
            "seo_keywords",
            "seo_local_focus",
        ):
            if not getattr(target, field) and getattr(source, field):
                setattr(target, field, getattr(source, field))
                changed.append(field)
        merged = dict(target.metadata or {})
        merged.update(source.metadata or {})
        if merged != (target.metadata or {}):
            target.metadata = merged
            changed.append("metadata")
        if changed:
            target.save(update_fields=[*changed, "updated_at"])
        # Catalog rows are shared in the public schema, while reverse relations
        # such as PartRequest exist only in tenant schemas.  Django's collector
        # tries to query those tenant-only tables from public and can fail (or
        # cascade across tenant data). Keep the source row as an inactive alias
        # so existing references remain valid and record its canonical target.
        source_metadata = dict(source.metadata or {})
        source_metadata["merged_into"] = str(target.pk)
        source.metadata = source_metadata
        source.is_active = False
        source.save(update_fields=["metadata", "is_active", "updated_at"])

    def _normalize_existing_imported_rows(self):
        renamed = merged = 0
        rows = list(
            PlatformCatalogItem.objects.filter(item_type="device_model")
            .order_by("parent_name", "id")
        )
        for row in rows:
            source = (row.metadata or {}).get("source")
            if (
                source not in {"bundled_excel_catalog", "user_uploaded_excel_files"}
                or (row.metadata or {}).get("merged_into")
            ):
                continue
            concise = normalize_catalog_model_name(row.name, row.parent_name)
            if not concise or concise == row.name:
                continue
            conflict = PlatformCatalogItem.objects.filter(
                item_type="device_model",
                name__iexact=concise,
                category=row.category,
                parent_name=row.parent_name,
            ).exclude(pk=row.pk).first()
            if conflict:
                self._merge_model_rows(row, conflict)
                merged += 1
            else:
                row.name = concise
                row.save(update_fields=["name", "updated_at"])
                renamed += 1
        return renamed, merged

    def _normalize_part_compatibility(self):
        updated = 0
        for item in PlatformCatalogItem.objects.filter(
            item_type__in=["part_category", "part_item"]
        ).exclude(compatible_models=""):
            parent = (item.parent_name or item.compatible_brands or "").split(",", 1)[0].strip()
            normalized = normalize_compatible_model_list(item.compatible_models, parent)
            if normalized != item.compatible_models:
                item.compatible_models = normalized
                item.save(update_fields=["compatible_models", "updated_at"])
                updated += 1
        return updated

    def handle(self, *args, **options):
        data_path = Path(__file__).resolve().parents[2] / "data" / "device_models_seed.json"
        payload = json.loads(data_path.read_text(encoding="utf-8"))

        @transaction.atomic
        def import_rows():
            brand_created = model_created = model_updated = 0
            normalized_rows = merged_rows = compatibility_updated = 0
            if options["replace_source"]:
                normalized_rows, merged_rows = self._normalize_existing_imported_rows()

            for brand_row in payload.get("brands", []):
                brand_name = (brand_row.get("name") or "").strip()
                if not brand_name:
                    continue
                _, created = PlatformCatalogItem.objects.update_or_create(
                    item_type="device_brand",
                    name=brand_name,
                    category="",
                    parent_name="",
                    defaults={
                        "is_active": True,
                        "description": "برند واردشده از مخزن مدل‌های استاندارد ایران فیکسیت",
                        "metadata": {
                            "source": "bundled_excel_catalog",
                            "release": payload.get("version", "20.17.0"),
                        },
                    },
                )
                brand_created += int(created)

            for brand_row in payload.get("brands", []):
                brand_name = (brand_row.get("name") or "").strip()
                for model_row in brand_row.get("models", []):
                    model_name = normalize_catalog_model_name(model_row.get("name"), brand_name)
                    if not brand_name or not model_name:
                        continue
                    defaults = {
                        "is_active": True,
                        "factory_model_name": (model_row.get("factory_model_name") or "").strip(),
                        "description": "مدل استاندارد واردشده از فایل‌های مرجع",
                        "metadata": {
                            "source": "bundled_excel_catalog",
                            "release": payload.get("version", "20.17.0"),
                        },
                    }
                    obj, created = PlatformCatalogItem.objects.get_or_create(
                        item_type="device_model",
                        name=model_name,
                        category="",
                        parent_name=brand_name,
                        defaults=defaults,
                    )
                    if created:
                        model_created += 1
                    elif options["replace_source"] or (obj.metadata or {}).get("source") == "bundled_excel_catalog":
                        changed = False
                        update_fields = []
                        for field, value in defaults.items():
                            if field == "metadata":
                                merged = dict(obj.metadata or {})
                                merged.update(value)
                                value = merged
                            if getattr(obj, field) != value:
                                setattr(obj, field, value)
                                changed = True
                                update_fields.append(field)
                        if changed:
                            obj.save(update_fields=update_fields + ["updated_at"])
                            model_updated += 1
            if options["replace_source"]:
                compatibility_updated = self._normalize_part_compatibility()
            return (
                brand_created,
                model_created,
                model_updated,
                normalized_rows,
                merged_rows,
                compatibility_updated,
            )

        if getattr(settings, "ENABLE_DJANGO_TENANTS", False):
            from django_tenants.utils import schema_context
            with schema_context(getattr(settings, "PUBLIC_SCHEMA_NAME", "public")):
                result = import_rows()
        else:
            result = import_rows()

        self.stdout.write(self.style.SUCCESS(
            "catalog imported: "
            f"brands_created={result[0]}, models_created={result[1]}, models_updated={result[2]}, "
            f"models_renamed={result[3]}, duplicates_merged={result[4]}, compatibility_updated={result[5]}"
        ))
