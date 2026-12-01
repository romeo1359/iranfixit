from __future__ import annotations

from django.db import models

from saas.models import Organization


class LegacyImportRun(models.Model):
    """Audit record for one committed legacy import.

    Dry-runs never create this row.  The source digest makes repeating the same
    package inspectable while entity-level mappings provide the actual
    idempotency guarantee.
    """

    STATUS_RUNNING = "running"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_RUNNING, "در حال اجرا"),
        (STATUS_COMPLETED, "تکمیل شده"),
        (STATUS_FAILED, "ناموفق"),
    ]

    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="legacy_import_runs",
    )
    source_system = models.CharField(max_length=60, db_index=True)
    source_sha256 = models.CharField(max_length=64, db_index=True)
    rules_version = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_RUNNING)
    report = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]
        indexes = [
            models.Index(
                fields=["organization", "source_system", "source_sha256"],
                name="legacy_run_source_idx",
            ),
        ]


class LegacyImportMapping(models.Model):
    """Stable source-to-target identity map used by all importer reruns."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="legacy_import_mappings",
    )
    source_system = models.CharField(max_length=60)
    entity_type = models.CharField(max_length=40)
    legacy_key = models.CharField(max_length=160)
    target_app = models.CharField(max_length=50)
    target_model = models.CharField(max_length=80)
    target_pk = models.CharField(max_length=80)
    source_fingerprint = models.CharField(max_length=64, blank=True)
    needs_review = models.BooleanField(default=False, db_index=True)
    review_reason = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["entity_type", "legacy_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "source_system", "entity_type", "legacy_key"],
                name="legacy_map_source_entity_key_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organization", "source_system", "entity_type"],
                name="legacy_map_entity_idx",
            ),
            models.Index(
                fields=["target_app", "target_model", "target_pk"],
                name="legacy_map_target_idx",
            ),
        ]


class LegacyImportReview(models.Model):
    """Unresolved or review-worthy source evidence; never guessed or dropped."""

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="legacy_import_reviews",
    )
    source_system = models.CharField(max_length=60)
    entity_type = models.CharField(max_length=40)
    legacy_key = models.CharField(max_length=160)
    rule_code = models.CharField(max_length=80)
    severity = models.CharField(max_length=20, default="review")
    detail = models.TextField(blank=True)
    resolved = models.BooleanField(default=False, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["resolved", "-created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "organization",
                    "source_system",
                    "entity_type",
                    "legacy_key",
                    "rule_code",
                ],
                name="legacy_review_source_rule_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["organization", "source_system", "resolved"],
                name="legacy_review_open_idx",
            ),
        ]
