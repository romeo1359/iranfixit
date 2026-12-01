from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from saas.models import SupportTicket, SupportTicketMessage


class Command(BaseCommand):
    help = "Close support tickets that have been waiting for the user for more than three days."

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=3)
        tickets = SupportTicket.objects.filter(
            status=SupportTicket.STATUS_PENDING_USER,
            last_message_at__lte=cutoff,
        )
        closed = 0
        for ticket in tickets:
            SupportTicketMessage.objects.create(
                ticket=ticket,
                sender=None,
                sender_is_admin=True,
                body="این تیکت به دلیل عدم پاسخ کاربر پس از سه روز به صورت خودکار بسته شد. برای ادامه گفتگو، یک تیکت جدید ثبت کنید.",
            )
            ticket.status = SupportTicket.STATUS_CLOSED
            ticket.save(update_fields=["status", "updated_at"])
            closed += 1
        self.stdout.write(self.style.SUCCESS(f"Closed {closed} stale support ticket(s)."))
