if __name__ == "__main__":
    import os
    import sys

    sys.path.insert(0, "/app")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django

    django.setup()

from django.db import transaction
from django.test import TestCase, skipUnlessDBFeature

from billing.models import Check


def _check_lock_sql():
    queryset = (
        Check.all_objects.select_for_update(of=("self",))
        .select_related("bank", "party", "spent_to")
        .filter(status__in=["received", "issued", "spent"])
    )
    with transaction.atomic():
        sql, _params = queryset.query.sql_with_params()
    return sql


class ClearCheckLockingQueryTests(TestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_lock_targets_only_check_row_despite_nullable_related_joins(self):
        sql = _check_lock_sql()
        self.assertEqual(sql.upper().split("FOR UPDATE OF")[-1].strip(), '"BILLING_CHECK"')


if __name__ == "__main__":
    sql = _check_lock_sql()
    target = sql.upper().split("FOR UPDATE OF")[-1].strip()
    assert target == '"BILLING_CHECK"', target
    print("POSTGRES_LOCK_SQL_OK", target)
