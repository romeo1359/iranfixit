from datetime import timedelta

from django.test import SimpleTestCase
from django.utils import timezone

from repairs.models import OnlineRepairLead


class OnlineRepairSelectionWindowTests(SimpleTestCase):
    def test_matched_lead_keeps_quotes_open_during_three_day_window(self):
        now = timezone.now()
        lead = OnlineRepairLead(
            status="matched",
            published_at=now - timedelta(days=2),
            created_at=now - timedelta(days=2),
        )

        self.assertTrue(lead.is_offer_window_open)

    def test_offer_window_closes_after_three_days_without_closing_contact_status(self):
        now = timezone.now()
        lead = OnlineRepairLead(
            status="matched",
            published_at=now - timedelta(days=3, seconds=1),
            created_at=now - timedelta(days=3, seconds=1),
        )

        self.assertEqual(lead.status, "matched")
        self.assertFalse(lead.is_offer_window_open)

    def test_first_selection_is_immediate_and_next_change_waits_six_hours(self):
        now = timezone.now()
        lead = OnlineRepairLead(
            status="proposal_open",
            published_at=now,
            created_at=now,
        )

        self.assertTrue(lead.can_change_offer_selection)
        lead.selected_offer_at = now - timedelta(hours=5, minutes=59)
        self.assertFalse(lead.can_change_offer_selection)
        lead.selected_offer_at = now - timedelta(hours=6)
        self.assertTrue(lead.can_change_offer_selection)

    def test_customer_repaired_state_closes_offer_window(self):
        now = timezone.now()
        lead = OnlineRepairLead(
            status="customer_repaired",
            published_at=now,
            created_at=now,
        )

        self.assertFalse(lead.is_offer_window_open)

