import logging
from datetime import datetime, time, timedelta
from postgrest.exceptions import APIError
from supabase import Client
from zoneinfo import ZoneInfo
PL_TZ = ZoneInfo("Europe/Warsaw")

#Klasy wyjątków dla ReservationService opracowane z wykorzystaniem narzędzi AI
class ReservationCancellationTooLateException(Exception):
    """Raised when a reservation is within three hours of its start time."""

class ReservationEditTooLateException(Exception):
    """Raised when a reservation cannot be edited within three hours of its start."""

class ReservationStartTooSoonException(Exception):
    """Raised when a new reservation starts less than three hours from now."""

class SpotNotFoundException(Exception):
    """Wyjątek rzucany, gdy brak wolnych miejsc."""
    pass

class OccupiedSpotException(Exception):
    """Wyjątek rzucany, gdy miejsce zostało zajęte w ostatniej chwili."""
    pass

class UserReservationConflictException(Exception):
    """Wyjątek rzucany, gdy użytkownik ma już rezerwację w tym terminie."""

    def __init__(self, message: str, conflicting_reservations: list | None = None):
        super().__init__(message)
        self.conflicting_reservations = conflicting_reservations or []

class ReservationService:
    def __init__(self, supabase_client: Client, logger: logging.Logger):
        self.supabase = supabase_client
        self.logger = logger

    def validate_parking_hours(self, start: datetime, end: datetime) -> bool:
        """Sprawdza, czy rezerwacja mieści się w godzinach 05:30 - 22:30 czasu lokalnego."""
        # Normalize both timestamps to Warsaw time.
        if start.tzinfo is None:
            start = start.replace(tzinfo=PL_TZ)
        else:
            start = start.astimezone(PL_TZ)

        if end.tzinfo is None:
            end = end.replace(tzinfo=PL_TZ)
        else:
            end = end.astimezone(PL_TZ)

        work_start = time(5, 30)
        work_end = time(22, 30)

        if not (work_start <= start.time() <= work_end):
            return False
        if not (work_start <= end.time() <= work_end):
            return False

        return True

    def validate_user_parking_access(self, user_group: str, parking_id: str, start_time: datetime) -> bool:
        """Sprawdza uprawnienia użytkownika (RBAC) do konkretnego parkingu."""
        if start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=PL_TZ)
        else:
            start_time = start_time.astimezone(PL_TZ)

        is_student = user_group == "student"
        is_weekend = start_time.weekday() >= 5

        if parking_id == "P_Pol":
            return is_student
        if parking_id in ("P_D20D21", "P_Pas"):
            return not is_student
        if parking_id == "P_HW":
            return not is_student or is_weekend or start_time.time() >= time(17, 0)
        if parking_id == "P_SKS":
            return is_weekend
        return False

    def validate_reservation_start(self, start: datetime) -> None:
        if start.tzinfo is None:
            start = start.replace(tzinfo=PL_TZ)
        else:
            start = start.astimezone(PL_TZ)

        if start < datetime.now(PL_TZ) + timedelta(hours=3):
            raise ReservationStartTooSoonException(
                "Rezerwacji można dokonać najwcześniej na 3 godziny przed jej rozpoczęciem. "
                "Wybierz termin rozpoczynający się co najmniej 3 godziny od teraz."
            )

    def list_available_spots(self, parking_id: str, date, time_start, time_end) -> dict:
        """Zwraca listę wolnych miejsc dla konkretnego parkingu w danym przedziale czasowym."""
        start_iso = datetime.combine(date, time_start).isoformat()
        end_iso = datetime.combine(date, time_end).isoformat()

        spots_res = self.supabase.table("parking_spots") \
            .select("*") \
            .eq("parking_id", parking_id) \
            .eq("is_active", True) \
            .execute()
        
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak miejsc na wybranym parkingu.")

        reservations_res = self.supabase.table("reservations") \
            .select("spot_id") \
            .eq("parking_id", parking_id) \
            .eq("status", "active") \
            .lt("start_time", end_iso) \
            .gt("end_time", start_iso) \
            .execute()
        
        engaged_spot_ids = {r["spot_id"] for r in reservations_res.data}
        free_spots = [s for s in all_spots if s["id"] not in engaged_spot_ids]

        if not free_spots:
            raise SpotNotFoundException("Brak wolnych miejsc w tym terminie na tym parkingu.")

        return {
            "parking_id": parking_id,
            "free_spots_count": len(free_spots),
            "spots": free_spots
        }

    def get_all_parkings_availability(self, date, time_start, time_end, user_group: str = "student") -> list:
        """Pobiera listę wszystkich parkingów i wylicza dla nich wolne miejsca, uwzględniając uprawnienia."""
        parkings_res = self.supabase.table("parkings").select("*").execute()
        results = []

        start_dt = datetime.combine(date, time_start)

        for parking in parkings_res.data:
            p_id = parking["parking_id"]
            p_name = parking["parking_name"]

            end_dt = datetime.combine(date, time_end)
            if (
                not self.validate_parking_hours(start_dt, end_dt)
                or not self.validate_user_parking_access(user_group, p_id, start_dt)
            ):
                results.append({
                    "parking_id": p_id,
                    "parking_name": p_name,
                    "free_count": 0,
                    "access_denied": True
                })
                continue

            try:
                availability = self.list_available_spots(
                    parking_id=p_id,
                    date=date,
                    time_start=time_start,
                    time_end=time_end
                )
                free_count = availability["free_spots_count"]
            except SpotNotFoundException:
                free_count = 0
            except Exception as e:
                self.logger.error(f"Błąd podczas sprawdzania dostępności dla {p_id}: {e}")
                free_count = 0

            results.append({
                "parking_id": p_id,
                "parking_name": p_name,
                "free_count": free_count,
                "access_denied": False
            })

        return results

    def get_user_overlapping_reservations(self, user_id: str, start_time: datetime, end_time: datetime) -> list:
        start_iso = start_time.isoformat()
        end_iso = end_time.isoformat()

        res = self.supabase.table("reservations") \
            .select("id, start_time, end_time, spot_id, parking_id, parking_spots(spot_id)") \
            .eq("user_id", user_id) \
            .eq("status", "active") \
            .lt("start_time", end_iso) \
            .gt("end_time", start_iso) \
            .execute()

        formatted = []
        for r in res.data:
            spot_num = r.get("parking_spots", {}).get("spot_id", "?") if r.get("parking_spots") else "?"
            formatted.append({
                "id": str(r["id"]),
                "start": {"dateTime": r["start_time"]},
                "end": {"dateTime": r["end_time"]},
                "extendedProperties": {"private": {"spot_id": spot_num, "parking_id": r.get("parking_id")}}
            })
        return formatted

    def _get_conflicting_user_reservations(
        self,
        user_id: str,
        user_email: str | None,
        start_iso: str,
        end_iso: str,
    ) -> list:
        columns = (
            "id, is_guest, start_time, end_time, parking_name, spot_id, "
            "parking_spots(spot_id), guest_name"
        )
        query = self.supabase.table("reservations").select(columns).eq(
            "user_id", user_id
        ).eq("status", "active").lt("start_time", end_iso).gt(
            "end_time", start_iso
        )
        reservations = query.execute().data or []
        conflicts = [
            reservation for reservation in reservations
            if not reservation.get("is_guest", False)
        ]

        if not conflicts and user_email:
            reservations = self.supabase.table("reservations").select(
                columns
            ).eq("user_email", user_email).eq("status", "active").lt(
                "start_time", end_iso
            ).gt("end_time", start_iso).execute().data or []
            conflicts = [
                reservation for reservation in reservations
                if not reservation.get("is_guest", False)
            ]

        return conflicts

    @staticmethod
    def _normalize_guest_name(guest_name: str) -> str:
        return " ".join(guest_name.split()).casefold()

    def _get_conflicting_guest_reservations(
        self,
        guest_name: str,
        start_iso: str,
        end_iso: str,
        exclude_reservation_id: str | None = None,
    ) -> list:
        normalized_name = self._normalize_guest_name(guest_name)
        reservations = self.supabase.table("reservations").select(
            "id, guest_name, start_time, end_time, parking_name, spot_id, "
            "parking_spots(spot_id)"
        ).eq("is_guest", True).eq("status", "active").lt(
            "start_time", end_iso
        ).gt("end_time", start_iso).execute().data or []

        return [
            reservation for reservation in reservations
            if reservation.get("id") != exclude_reservation_id
            and self._normalize_guest_name(reservation.get("guest_name") or "")
            == normalized_name
        ]

    def create_reservation(
        self, 
        user_id: str, 
        start: datetime, 
        end: datetime, 
        attendees: tuple, 
        parking_id: str, 
        parking_name: str,
        user_group: str,
        is_guest: bool = False,
        guest_name: str | None = None
    ) -> dict | None:

        #znormalizowane timestampy przed walidacja i zapisaniem do bazy (dziala w bazie nie wiem czemu ale godziny sa dobrze analizowane przez bota i w chacie)
        if start.tzinfo is None:
            start = start.replace(tzinfo=PL_TZ)
        else:
            start = start.astimezone(PL_TZ)

        if end.tzinfo is None:
            end = end.replace(tzinfo=PL_TZ)
        else:
            end = end.astimezone(PL_TZ)

        if end <= start:
            raise ValueError("Godzina zakończenia musi być późniejsza niż godzina rozpoczęcia.")

        self.validate_reservation_start(start)

        if not self.validate_parking_hours(start, end):
            raise ValueError("Rezerwacja jest możliwa wyłącznie w godzinach pracy parkingów: 05:30 – 22:30.")

        if not self.validate_user_parking_access(user_group, parking_id, start):
            raise PermissionError("Brak uprawnień do rezerwacji miejsca na tym parkingu dla Twojej grupy użytkowników w podanych godzinach.")

        start_iso = start.isoformat()
        end_iso = end.isoformat()
        user_name, user_email = attendees
        user_email = user_email.strip().lower() if user_email else None

        if is_guest and guest_name and guest_name.strip():
            guest_conflicts = self._get_conflicting_guest_reservations(
                guest_name,
                start_iso,
                end_iso,
            )
            if guest_conflicts:
                raise UserReservationConflictException(
                    f"Gość **{guest_name.strip()}** ma już aktywną rezerwację "
                    "nachodzącą na ten termin.",
                    guest_conflicts,
                )

        if not is_guest:
            conflicts = self._get_conflicting_user_reservations(
                user_id,
                user_email,
                start_iso,
                end_iso,
            )
            if conflicts:
                raise UserReservationConflictException(
                    "Masz już aktywną rezerwację nachodzącą na ten termin.",
                    conflicts,
                )

        spots_res = self.supabase.table("parking_spots") \
            .select("*") \
            .eq("parking_id", parking_id) \
            .eq("is_active", True) \
            .execute()
            
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak skonfigurowanych miejsc na tym parkingu.")

        reservations_res = self.supabase.table("reservations") \
            .select("spot_id") \
            .eq("parking_id", parking_id) \
            .eq("status", "active") \
            .lt("start_time", end_iso) \
            .gt("end_time", start_iso) \
            .execute()
        
        engaged_spot_ids = {r["spot_id"] for r in reservations_res.data}
        available_spot = next((s for s in all_spots if s["id"] not in engaged_spot_ids), None)

        if not available_spot:
            raise SpotNotFoundException("Brak wolnego miejsca na wybranym parkingu w podanym terminie.")

        insert_data = {
            "user_id": user_id,
            "user_name": user_name,
            "user_email": user_email,
            "parking_id": parking_id,
            "parking_name": parking_name,
            "user_group": user_group,
            "spot_id": available_spot["id"],
            "start_time": start_iso,
            "end_time": end_iso,
            "status": "active",
            "is_guest": is_guest,
            "guest_name": guest_name
        }

        try:
            inserted = self.supabase.table("reservations").insert(insert_data).execute()
        except APIError as error:
            if error.code == "23P01":
                if error.message and "reservations_no_user_overlap" in error.message:
                    raise UserReservationConflictException(
                        "Masz już aktywną rezerwację nachodzącą na ten termin.",
                        self._get_conflicting_user_reservations(
                            user_id,
                            user_email,
                            start_iso,
                            end_iso,
                        ),
                    ) from error
                raise OccupiedSpotException(
                    "Miejsce zostało zajęte przez inną rezerwację."
                ) from error
            raise
        
        if not inserted.data:
            return None

        created_res = inserted.data[0]
        
        return {
            "id": str(created_res["id"]),
            "start": {"dateTime": created_res["start_time"]},
            "end": {"dateTime": created_res["end_time"]},
            "extendedProperties": {
                "private": {
                    "spot_id": available_spot["spot_id"],
                    "parking_id": parking_id,
                    "is_guest": is_guest,
                    "guest_name": guest_name
                }
            }
        }
    def get_upcoming_reservations(self, user_id: str, parking_name: str | None = None, **kwargs) -> list:
        now_iso = datetime.now(PL_TZ).isoformat()
        try:
            user_res = self.supabase.table("users").select("email").eq("user_id", user_id).execute()
            user_email = user_res.data[0]["email"] if user_res.data else None

            query = self.supabase.table("reservations") \
                .select("id, start_time, end_time, spot_id, parking_id, is_guest, guest_name, parking_spots(spot_id), parking_name") \
                .eq("status", "active") \
                .gte("end_time", now_iso)

            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            res = query.order("start_time").execute()
            
            events = []
            for r in (res.data or []):
                spot_num = r.get("parking_spots", {}).get("spot_id") if isinstance(r.get("parking_spots"), dict) else r.get("spot_id")
                events.append({
                    "id": str(r["id"]),
                    "start": {"dateTime": r["start_time"]},
                    "end": {"dateTime": r["end_time"]},
                    "parking_id": r.get("parking_id"),
                    "parking_name": r.get("parking_name"),
                    "is_guest": r.get("is_guest", False),
                    "guest_name": r.get("guest_name"),
                    "extendedProperties": {
                        "private": {
                            "spot_id": spot_num,
                            "parking_id": r["parking_id"]
                        }
                    }
                })
            return events
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas pobierania rezerwacji dla {user_id}: {e}")
            return []

    def update_reservation_time(
        self,
        reservation_id: str,
        new_start: datetime,
        new_end: datetime,
        is_guest: bool | None = None,
        guest_name: str | None = None,
        user_group: str = "student",
    ) -> bool:
        try:
            if new_start.tzinfo is None:
                new_start = new_start.replace(tzinfo=PL_TZ)
            else:
                new_start = new_start.astimezone(PL_TZ)
            if new_end.tzinfo is None:
                new_end = new_end.replace(tzinfo=PL_TZ)
            else:
                new_end = new_end.astimezone(PL_TZ)

            cutoff = datetime.now(PL_TZ) + timedelta(hours=3)
            reservation_res = self.supabase.table("reservations").select(
                "id, start_time, parking_id, is_guest, guest_name"
            ).eq("id", reservation_id).eq("status", "active").execute()
            reservation = next(
                (
                    row for row in (reservation_res.data or [])
                    if row.get("id", reservation_id) == reservation_id
                ),
                None,
            )
            if not reservation:
                return False

            current_start = datetime.fromisoformat(
                reservation["start_time"].replace("Z", "+00:00")
            )
            if current_start.tzinfo is None:
                current_start = current_start.replace(tzinfo=PL_TZ)
            else:
                current_start = current_start.astimezone(PL_TZ)
            if current_start < cutoff or new_start < cutoff:
                raise ReservationEditTooLateException(
                    "Edycja rezerwacji jest możliwa najpóźniej 3 godziny przed jej rozpoczęciem."
                )

            if new_end <= new_start:
                raise ValueError("Godzina zakończenia musi być późniejsza niż godzina rozpoczęcia.")
            if not self.validate_parking_hours(new_start, new_end):
                raise ValueError(
                    "Rezerwacja jest możliwa wyłącznie w godzinach pracy parkingów: 05:30 – 22:30."
                )

            parking_id = reservation.get("parking_id")
            if not parking_id or not self.validate_user_parking_access(
                user_group,
                parking_id,
                new_start,
            ):
                raise PermissionError(
                    "Brak uprawnień do rezerwacji miejsca na tym parkingu dla Twojej grupy użytkowników "
                    "w podanych godzinach."
                )

            updated_is_guest = (
                is_guest if is_guest is not None
                else bool(reservation.get("is_guest", False))
            )
            updated_guest_name = (
                guest_name if guest_name is not None
                else reservation.get("guest_name")
            )
            if updated_is_guest and updated_guest_name and updated_guest_name.strip():
                guest_conflicts = self._get_conflicting_guest_reservations(
                    updated_guest_name,
                    new_start.isoformat(),
                    new_end.isoformat(),
                    exclude_reservation_id=reservation_id,
                )
                if guest_conflicts:
                    raise UserReservationConflictException(
                        f"Gość **{updated_guest_name.strip()}** ma już aktywną "
                        "rezerwację nachodzącą na ten termin.",
                        guest_conflicts,
                    )

            update_data: dict[str, str | bool | None] = {
                "start_time": new_start.isoformat(),
                "end_time": new_end.isoformat(),
                "reminder_status": "pending",
                "reminder_claimed_at": None,
                "reminder_sent_at": None,
            }
            if is_guest is not None:
                update_data["is_guest"] = is_guest
            if guest_name is not None:
                update_data["guest_name"] = guest_name

            result = self.supabase.table("reservations").update(update_data).eq(
                "id",
                reservation_id,
            ).eq("status", "active").gte(
                "start_time", cutoff.isoformat()
            ).select("id").execute()
            return bool(result.data)
        except UserReservationConflictException:
            raise
        except ReservationEditTooLateException:
            raise
        except (PermissionError, ValueError):
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas aktualizacji rezerwacji {reservation_id}: {e}")
            return False

    def update_confirmation_email_status(
        self,
        reservation_id: str,
        requested: bool,
        sent: bool = False,
    ) -> bool:
        try:
            res = self.supabase.table("reservations").update({
                "confirmation_email_requested": requested,
                "confirmation_email_sent": sent,
            }).eq("id", reservation_id).eq("status", "active").execute()
            return bool(res.data)
        except Exception as e:
            if self.logger:
                self.logger.error(
                    f"Błąd podczas zapisywania statusu e-maila rezerwacji "
                    f"{reservation_id}: {e}"
                )
            return False

    def cancel_reservation(self, user_id: str, event_id: str) -> bool:
        return self.cancel_reservation_with_details(user_id, event_id) is not None

    def cancel_reservation_with_details(self, user_id: str, event_id: str) -> dict | None:
        """Anuluje rezerwację (soft-delete) opierając się na ID wydarzenia oraz e-mailu użytkownika."""
        try:
            user_res = self.supabase.table("users").select("email").eq("user_id", user_id).execute()
            user_email = user_res.data[0]["email"] if user_res.data else None

            query = self.supabase.table("reservations").select(
                "start_time, end_time, user_email, parking_name, spot_id, "
                "parking_spots(spot_id), is_guest, guest_name, "
                "confirmation_email_requested, confirmation_email_sent"
            ).eq("id", event_id).eq("status", "active")

            # Use email when available to support a changed Teams session ID.
            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            reservation_res = query.execute()
            if not reservation_res.data:
                return None

            reservation = reservation_res.data[0]
            start_time = datetime.fromisoformat(
                reservation["start_time"].replace("Z", "+00:00")
            )
            if start_time.tzinfo is None:
                start_time = start_time.replace(tzinfo=PL_TZ)
            else:
                start_time = start_time.astimezone(PL_TZ)

            cancellation_cutoff = datetime.now(PL_TZ) + timedelta(hours=3)
            if start_time < cancellation_cutoff:
                raise ReservationCancellationTooLateException(
                    "Anulowanie jest możliwe najpóźniej 3 godziny przed rozpoczęciem rezerwacji."
                )

            # Recheck the cutoff during update to avoid a cancellation race.
            query = self.supabase.table("reservations") \
                .update({"status": "cancelled"}) \
                .eq("id", event_id) \
                .eq("status", "active") \
                .gte("start_time", cancellation_cutoff.isoformat())
            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            res = query.execute()
            return reservation if res.data else None
        except ReservationCancellationTooLateException:
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas anulowania rezerwacji {event_id}: {e}")
            return None