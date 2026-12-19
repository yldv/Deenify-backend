from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from users.models import ClickOrder
from users.notifications import send_click_payment_reminder


class Command(BaseCommand):
    help = "Send one reminder for new unpaid Click orders after 24 hours."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=24)
        due_ids = list(
            ClickOrder.objects.filter(
                payment_reminder_eligible=True,
                payment_reminder_sent_at__isnull=True,
                created_at__lte=cutoff,
                status__in=(ClickOrder.Status.CREATED, ClickOrder.Status.PENDING),
                checkout_url__gt="",
                user__bot_is_active=True,
                user__is_blocked=False,
            )
            .order_by("created_at")
            .values_list("pk", flat=True)
        )
        if options["dry_run"]:
            self.stdout.write(f"Due payment reminders: {len(due_ids)}")
            return

        attempted = 0
        delivered = 0
        for order_id in due_ids:
            with transaction.atomic():
                order = (
                    ClickOrder.objects.select_for_update()
                    .select_related("user")
                    .filter(
                        pk=order_id,
                        payment_reminder_eligible=True,
                        payment_reminder_sent_at__isnull=True,
                        created_at__lte=cutoff,
                        status__in=(ClickOrder.Status.CREATED, ClickOrder.Status.PENDING),
                        checkout_url__gt="",
                        user__bot_is_active=True,
                        user__is_blocked=False,
                    )
                    .first()
                )
                if not order:
                    continue
                # Claim the one allowed attempt before calling Telegram so overlapping
                # timer runs cannot send duplicate messages.
                order.payment_reminder_sent_at = timezone.now()
                order.save(update_fields=("payment_reminder_sent_at", "updated_at"))

            attempted += 1
            if send_click_payment_reminder(order):
                delivered += 1
            else:
                # A failed Telegram delivery must remain eligible for the next run.
                ClickOrder.objects.filter(
                    pk=order.pk, payment_reminder_sent_at=order.payment_reminder_sent_at
                ).update(payment_reminder_sent_at=None, updated_at=timezone.now())

        self.stdout.write(
            self.style.SUCCESS(
                f"Payment reminders attempted: {attempted}; delivered: {delivered}."
            )
        )
