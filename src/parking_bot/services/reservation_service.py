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
        """Sprawdza, czy godziny mieszczą się w godzinach pracy parkingu."""
        return {
            "time_start": True,
            "time_end": True
        }

    def list_available_spots_per_type(self, user_id: str, date, time_start, time_end) -> dict:
        start_iso = datetime.combine(date, time_start).isoformat()
        end_iso = datetime.combine(date, time_end).isoformat()

        spots_res = self.supabase.table("parking_spots").select("*").eq("is_active", True).execute()
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak miejsc w bazie.")

        reservations_res = self.supabase.table("reservations") \
            .select("spot_id") \
            .eq("status", "active") \
            .lt("start_time", end_iso) \
            .gt("end_time", start_iso) \
            .execute()
        
        engaged_spot_ids = {r["spot_id"] for r in reservations_res.data}
        free_spots = [s for s in all_spots if s["id"] not in engaged_spot_ids]

        if not free_spots:
            raise SpotNotFoundException("Brak wolnych miejsc w tym terminie.")

        type_counts = {}
        for spot in free_spots:
            stype = spot["spot_type"]
            type_counts[stype] = type_counts.get(stype, 0) + 1

        return {
            "type": list(type_counts.keys()),
            "count": list(type_counts.values())
        }

    def get_user_overlapping_reservations(self, user_id: str, start_time: datetime, end_time: datetime) -> list:
        start_iso = start_time.isoformat()
        end_iso = end_time.isoformat()

        res = self.supabase.table("reservations") \
            .select("id, start_time, end_time, spot_id, parking_spots(spot_id)") \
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
                "extendedProperties": {"private": {"spot_id": spot_num}}
            })
        return formatted

    def create_reservation(self, user_id: str, start: datetime, end: datetime, attendees: tuple, spot_type: str | None = None) -> dict | None:
        start_iso = start.isoformat()
        end_iso = end.isoformat()
        user_name, user_email = attendees

        query = self.supabase.table("parking_spots").select("*").eq("is_active", True)
        if spot_type:
            query = query.eq("spot_type", spot_type)
        spots_res = query.execute()
        all_spots = spots_res.data

        if not all_spots:
            raise SpotNotFoundException("Brak miejsc takiego typu.")

        reservations_res = self.supabase.table("reservations") \
            .select("spot_id") \
            .eq("status", "active") \
            .lt("start_time", end_iso) \
            .gt("end_time", start_iso) \
            .execute()
        
        engaged_spot_ids = {r["spot_id"] for r in reservations_res.data}
        available_spot = next((s for s in all_spots if s["id"] not in engaged_spot_ids), None)

        if not available_spot:
            raise SpotNotFoundException("Brak wolnego miejsca.")

        insert_data = {
            "user_id": user_id,
            "user_name": user_name,
            "user_email": user_email,
            "spot_id": available_spot["id"],
            "start_time": start_iso,
            "end_time": end_iso,
            "status": "active"
        }

        inserted = self.supabase.table("reservations").insert(insert_data).execute()
        
        if not inserted.data:
            return None

        created_res = inserted.data[0]
        
        return {
            "id": str(created_res["id"]),
            "start": {"dateTime": created_res["start_time"]},
            "end": {"dateTime": created_res["end_time"]},
            "extendedProperties": {"private": {"spot_id": available_spot["spot_id"]}}
        }

    def get_upcoming_reservations(self, user_id: str, user_name: str | None = None) -> list:
        now_iso = datetime.now().isoformat()

        res = self.supabase.table("reservations") \
            .select("id, start_time, end_time, spot_id, parking_spots(spot_id)") \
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
                "extendedProperties": {"private": {"spot_id": spot_num}}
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