import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

from services.email_service import send_reservation_reminder

PL_TZ = ZoneInfo("Europe/Warsaw")
REMINDER_LEAD_TIME = timedelta(hours=3)
CLAIM_TIMEOUT = timedelta(minutes=10)


class ReservationReminderService:
    def __init__(
        self,
        supabase_client,
        logger: logging.Logger,
        email_sender: Callable[..., bool] = send_reservation_reminder,
    ):
        self.supabase = supabase_client
        self.logger = logger
        self.email_sender = email_sender

    async def run(self, interval_seconds: int = 60) -> None:
        while True:
            try:
                await asyncio.to_thread(self.send_due_reminders)
            except Exception:
                self.logger.exception("Reservation reminder cycle failed.")
            await asyncio.sleep(interval_seconds)

    def send_due_reminders(self) -> int:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        due_before = (now + REMINDER_LEAD_TIME).isoformat()
        stale_claim = (now - CLAIM_TIMEOUT).isoformat()

        self.supabase.table("reservations").update({
            "reminder_status": "pending",
            "reminder_claimed_at": None,
        }).eq("reminder_status", "sending").lt(
            "reminder_claimed_at", stale_claim
        ).execute()

        result = self.supabase.table("reservations").select(
            "id, user_email, start_time, end_time, parking_name, spot_id, "
            "guest_name, parking_spots(spot_id)"
        ).eq("status", "active").eq(
            "reminder_status", "pending"
        ).eq(
            "confirmation_email_requested", True
        ).gt("start_time", now_iso).lte("start_time", due_before).execute()

        sent_count = 0
        for reservation in result.data or []:
            reservation_id = reservation["id"]
            claim = self.supabase.table("reservations").update({
                "reminder_status": "sending",
                "reminder_claimed_at": now_iso,
            }).eq("id", reservation_id).eq(
                "status", "active"
            ).eq("reminder_status", "pending").gt(
                "start_time", now_iso
            ).lte("start_time", due_before).eq(
                "confirmation_email_requested", True
            ).execute()

            if not claim.data:
                continue

            email = reservation.get("user_email")
            if not email:
                self._finish_reminder(reservation_id, "skipped")
                self.logger.warning(
                    "Skipping reminder for reservation %s: no user email is stored.",
                    reservation_id,
                )
                continue

            start_time = self._parse_datetime(reservation["start_time"])
            end_time = self._parse_datetime(reservation["end_time"])
            spot_relation = reservation.get("parking_spots")
            spot = (
                spot_relation.get("spot_id")
                if isinstance(spot_relation, dict)
                else reservation.get("spot_id")
            )

            try:
                sent = self.email_sender(
                    to_email=email,
                    spot=str(spot or "—"),
                    parking_name=reservation.get("parking_name") or "Parking",
                    day=start_time.strftime("%d.%m.%Y"),
                    time_start=start_time.strftime("%H:%M"),
                    time_end=end_time.strftime("%H:%M"),
                    guest_name=reservation.get("guest_name"),
                    logger=self.logger,
                )
            except Exception:
                self._finish_reminder(reservation_id, "pending")
                self.logger.exception(
                    "Could not send reminder for reservation %s.",
                    reservation_id,
                )
                continue

            if sent:
                self._finish_reminder(
                    reservation_id,
                    "sent",
                    sent_at=datetime.now(timezone.utc).isoformat(),
                )
                sent_count += 1
            else:
                self._finish_reminder(reservation_id, "pending")

        return sent_count

    def _finish_reminder(
        self,
        reservation_id: str,
        status: str,
        sent_at: str | None = None,
    ) -> None:
        update = {
            "reminder_status": status,
            "reminder_claimed_at": None,
            "reminder_sent_at": sent_at,
        }
        self.supabase.table("reservations").update(update).eq(
            "id", reservation_id
        ).eq("reminder_status", "sending").execute()

    @staticmethod
    def _parse_datetime(value: str) -> datetime:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(PL_TZ)
