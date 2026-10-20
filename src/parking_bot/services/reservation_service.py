import logging
from datetime import datetime, time
from supabase import Client
from zoneinfo import ZoneInfo
PL_TZ = ZoneInfo("Europe/Warsaw")

class SpotNotFoundException(Exception):
    """Wyjątek rzucany, gdy brak wolnych miejsc."""
    pass

class OccupiedSpotException(Exception):
    """Wyjątek rzucany, gdy miejsce zostało zajęte w ostatniej chwili."""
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
        # P_HW: tylko dla pracowników i doktorantów (staff, phd)
        if parking_id == "P_HW" and user_group == "student":
            return False
            
        # P_Pas (Pasaż) lub inne restrykcyjne: przykładowa reguła dla studenta w tygodniu
        if parking_id in ["P_Pas", "P_D20D21"] and user_group == "student":
            # Załóżmy, że student może w tygodniu w godzinach pracy tylko po 14:30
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

        # 2. Twarda walidacja godzin pracy (06:00 - 22:30)
        if not self.validate_parking_hours(start, end):
            raise ValueError("Rezerwacja jest możliwa wyłącznie w godzinach pracy parkingów: 06:00 – 22:30.")

        # 3. Walidacja uprawnień (RBAC)
        if not self.validate_user_parking_access(user_group, parking_id, start):
            raise PermissionError("Brak uprawnień do rezerwacji miejsca na tym parkingu dla Twojej grupy użytkowników.")

        start_iso = start.isoformat()
        end_iso = end.isoformat()
        user_name, user_email = attendees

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
            "user_group": user_group,
            "spot_id": available_spot["id"],
            "start_time": start_iso,
            "end_time": end_iso,
            "status": "active",
            "is_guest": is_guest,
            "guest_name": guest_name
        }

        inserted = self.supabase.table("reservations").insert(insert_data).execute()
        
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
    def get_upcoming_reservations(self, user_id: str, **kwargs) -> list:
        """Pobiera nadchodzące aktywne rezerwacje użytkownika na podstawie jego adresu e-mail (odporne na zmianę ID sesji)."""
        now_iso = datetime.now(PL_TZ).isoformat()
        try:
            # 1. Sprawdzamy e-mail powiązany z aktualnym user_id w tabeli users
            user_res = self.supabase.table("users").select("email").eq("user_id", user_id).execute()
            user_email = user_res.data[0]["email"] if user_res.data else None

            # 2. Budujemy zapytanie do rezerwacji
            query = self.supabase.table("reservations") \
                .select("id, start_time, end_time, spot_id, parking_id, is_guest, guest_name, parking_spots(spot_id)") \
                .eq("status", "active") \
                .gte("end_time", now_iso)

            # 3. Jeśli znamy e-mail, szukamy po nim (łączy wszystkie sesje!), w przeciwnym razie po user_id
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

    def cancel_reservation(self, user_id: str, event_id: str) -> bool:
        """Anuluje rezerwację (soft-delete) opierając się na ID wydarzenia oraz e-mailu użytkownika."""
        try:
            # 1. Pobieramy e-mail powiązany z obecnym user_id
            user_res = self.supabase.table("users").select("email").eq("user_id", user_id).execute()
            user_email = user_res.data[0]["email"] if user_res.data else None

            # 2. Budujemy zapytanie aktualizujące status na 'cancelled'
            query = self.supabase.table("reservations") \
                .update({"status": "cancelled"}) \
                .eq("id", event_id)

            # 3. Jeśli mamy e-mail, autoryzujemy po e-mailu (dzięki czemu skasujesz rezerwację z dowolnej sesji), w przeciwnym razie po user_id
            if user_email:
                query = query.eq("user_email", user_email)
            else:
                query = query.eq("user_id", user_id)

            res = query.execute()
            return len(res.data) > 0
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd podczas anulowania rezerwacji {event_id}: {e}")
            return False