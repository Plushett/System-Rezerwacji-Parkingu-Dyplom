import logging
from datetime import datetime
from supabase import Client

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

    def validate_parking_hours(self, start, end) -> dict:
        """Sprawdza, czy godziny mieszczą się w godzinach pracy parkingu (6:00 - 22:30)."""
        # Możesz tutaj dodać właściwą walidację czasową
        return {
            "time_start": True,
            "time_end": True
        }

    def list_available_spots(self, parking_id: str, date, time_start, time_end) -> dict:
        """Zwraca listę wolnych miejsc dla konkretnego parkingu w danym przedziale czasowym."""
        start_iso = datetime.combine(date, time_start).isoformat()
        end_iso = datetime.combine(date, time_end).isoformat()

        # Pobieramy aktywne miejsca dla wybranego parkingu
        spots_res = self.supabase.table("parking_spots") \
            .select("*") \
            .eq("parking_id", parking_id) \
            .eq("is_active", True) \
            .execute()
        
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak miejsc na wybranym parkingu.")

        # Pobieramy zajęte rezerwacje w tym przedziale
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

    def get_all_parkings_availability(self, date, time_start, time_end) -> list:
        """Pobiera listę wszystkich parkingów i wylicza dla nich wolne miejsca."""
        # 1. Pobieramy wszystkie parkingi z bazy
        parkings_res = self.supabase.table("parkings").select("*").execute()
        results = []

        for parking in parkings_res.data:
            p_id = parking["parking_id"]
            p_name = parking["parking_name"]

            try:
                # 2. Wywołujemy istniejącą metodę sprawdzania miejsc dla pojedynczego parkingu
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
                "free_count": free_count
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
        start_iso = start.isoformat()
        end_iso = end.isoformat()
        user_name, user_email = attendees

        # Pobierz aktywne miejsca dla danego parkingu
        spots_res = self.supabase.table("parking_spots") \
            .select("*") \
            .eq("parking_id", parking_id) \
            .eq("is_active", True) \
            .execute()
            
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak skonfigurowanych miejsc na tym parkingu.")

        # Sprawdź zajętość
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

    def get_upcoming_reservations(self, user_id: str, user_name: str | None = None) -> list:
        now_iso = datetime.now().isoformat()

        res = self.supabase.table("reservations") \
            .select("id, start_time, end_time, spot_id, parking_id, is_guest, guest_name, parking_spots(spot_id)") \
            .eq("user_id", user_id) \
            .eq("status", "active") \
            .gte("end_time", now_iso) \
            .order("start_time") \
            .execute()

        formatted = []
        for r in res.data:
            spot_num = r.get("parking_spots", {}).get("spot_id", "?") if r.get("parking_spots") else "?"
            formatted.append({
                "id": str(r["id"]),
                "start": {"dateTime": r["start_time"]},
                "end": {"dateTime": r["end_time"]},
                "extendedProperties": {
                    "private": {
                        "spot_id": spot_num,
                        "parking_id": r.get("parking_id"),
                        "is_guest": r.get("is_guest"),
                        "guest_name": r.get("guest_name")
                    }
                }
            })
        return formatted

    def cancel_reservation(self, user_id: str, event_id: str) -> bool:
        try:
            res = self.supabase.table("reservations") \
                .update({"status": "cancelled"}) \
                .eq("id", event_id) \
                .eq("user_id", user_id) \
                .execute()
            return len(res.data) > 0
        except Exception as e:
            self.logger.error(f"Błąd podczas anulowania rezerwacji {event_id}: {e}")
            return False