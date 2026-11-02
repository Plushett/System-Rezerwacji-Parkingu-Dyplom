import logging
from datetime import datetime, time, timedelta
from postgrest.exceptions import APIError
from supabase import Client
from zoneinfo import ZoneInfo
PL_TZ = ZoneInfo("Europe/Warsaw")

class ReservationCancellationTooLateException(Exception):
    """Raised when a reservation is within three hours of its start time."""

class SpotNotFoundException(Exception):
    """Wyjątek rzucany, gdy brak wolnych miejsc."""
    pass

class OccupiedSpotException(Exception):
    """Wyjątek rzucany, gdy miejsce zostało zajęte w ostatniej chwili."""
    pass

class UserReservationConflictException(Exception):
    """Wyjątek rzucany, gdy użytkownik ma już rezerwację w tym terminie."""
    pass

class ReservationService:
    def __init__(self, supabase_client: Client, logger: logging.Logger):
        self.supabase = supabase_client
        self.logger = logger

    def validate_parking_hours(self, start: datetime, end: datetime) -> bool:
        """Sprawdza, czy rezerwacja mieści się w godzinach 06:00 - 22:30 czasu lokalnego."""
        # Konwersja na czas lokalny (PL) jeśli strefa jest podana lub jej brak
        if start.tzinfo is None:
            start = start.replace(tzinfo=PL_TZ)
        else:
            start = start.astimezone(PL_TZ)

        if end.tzinfo is None:
            end = end.replace(tzinfo=PL_TZ)
        else:
            end = end.astimezone(PL_TZ)

        work_start = time(6, 0)
        work_end = time(22, 30)

        # Sprawdzenie zakresu 06:00 - 22:30
        if not (work_start <= start.time() <= work_end):
            return False
        if not (work_start <= end.time() <= work_end):
            return False

        return True

    def validate_user_parking_access(self, user_group: str, parking_id: str, start_time: datetime) -> bool:
        """Sprawdza uprawnienia użytkownika (RBAC) do konkretnego parkingu."""
        if parking_id in ["P_HW", "P_Pas", "P_D20D21"] and user_group == "student":
            if start_time.weekday() < 5 and start_time.time() < time(14, 30):
                return False

        return True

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

            # Sprawdzamy czy użytkownik ma w ogóle dostęp do tego parkingu
            if not self.validate_user_parking_access(user_group, p_id, start_dt):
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

        # 1. Przypisanie/konwersja strefy czasowej PL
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

        # 2. Twarda walidacja godzin pracy (06:00 - 22:30)
        if not self.validate_parking_hours(start, end):
            raise ValueError("Rezerwacja jest możliwa wyłącznie w godzinach pracy parkingów: 06:00 – 22:30.")

        # 3. Walidacja uprawnień (RBAC)
        if not self.validate_user_parking_access(user_group, parking_id, start):
            raise PermissionError("Brak uprawnień do rezerwacji miejsca na tym parkingu dla Twojej grupy użytkowników.")

        start_iso = start.isoformat()
        end_iso = end.isoformat()
        user_name, user_email = attendees
        user_email = user_email.strip().lower() if user_email else None

        if not is_guest:
            overlapping_user_reservations = self.supabase.table("reservations") \
                .select("id, is_guest") \
                .eq("user_id", user_id) \
                .eq("status", "active") \
                .lt("start_time", end_iso) \
                .gt("end_time", start_iso) \
                .execute()

            has_user_overlap = any(
                not reservation.get("is_guest", False)
                for reservation in overlapping_user_reservations.data
            )

            if not has_user_overlap and user_email:
                overlapping_user_reservations = self.supabase.table("reservations") \
                    .select("id, is_guest") \
                    .eq("user_email", user_email) \
                    .eq("status", "active") \
                    .lt("start_time", end_iso) \
                    .gt("end_time", start_iso) \
                    .execute()
                has_user_overlap = any(
                    not reservation.get("is_guest", False)
                    for reservation in overlapping_user_reservations.data
                )

            if has_user_overlap:
                raise UserReservationConflictException(
                    "Masz już aktywną rezerwację nachodzącą na ten termin."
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
                        "Masz już aktywną rezerwację nachodzącą na ten termin."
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

    def update_reservation_time(self, reservation_id: str, new_start: datetime, new_end: datetime) -> bool:
        try:
            self.supabase.table("reservations").update({
                "start_time": new_start.isoformat(),
                "end_time": new_end.isoformat(),
                "reminder_status": "pending",
                "reminder_claimed_at": None,
                "reminder_sent_at": None,
            }).eq("id", reservation_id).execute()
            return True
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas aktualizacji rezerwacji {reservation_id}: {e}")
            return False

    def cancel_reservation(self, user_id: str, event_id: str) -> bool:
        """Anuluje rezerwację (soft-delete) opierając się na ID wydarzenia oraz e-mailu użytkownika."""
        try:
            # 1. Pobieramy e-mail powiązany z obecnym user_id
            user_res = self.supabase.table("users").select("email").eq("user_id", user_id).execute()
            user_email = user_res.data[0]["email"] if user_res.data else None

            # 2. Pobieramy godzinę rozpoczęcia tylko dla rezerwacji należącej do użytkownika
            query = self.supabase.table("reservations").select("start_time").eq("id", event_id)

            # 3. Jeśli mamy e-mail, autoryzujemy po e-mailu (dzięki czemu skasujesz rezerwację z dowolnej sesji), w przeciwnym razie po user_id
            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            reservation_res = query.execute()
            if not reservation_res.data:
                return False

            start_time = datetime.fromisoformat(
                reservation_res.data[0]["start_time"].replace("Z", "+00:00")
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

            # Keep the cutoff in the update too, in case the deadline passes after the read.
            query = self.supabase.table("reservations") \
                .update({"status": "cancelled"}) \
                .eq("id", event_id) \
                .gte("start_time", cancellation_cutoff.isoformat())
            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            res = query.execute()
            return bool(res.data)
        except ReservationCancellationTooLateException:
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas anulowania rezerwacji {event_id}: {e}")
            return False