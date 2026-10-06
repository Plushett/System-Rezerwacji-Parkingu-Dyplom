import json
from datetime import UTC, date, datetime, time, timedelta
from logging import Logger

import polars as pl
from cachetools import TTLCache
from config.settings import PARKING_CONFIG_PATH, PL_TZ
from exceptions.occupied_spot_exception import OccupiedSpotException

# EXCEPTIONS
from exceptions.spot_not_found_exception import SpotNotFoundException
from googleapiclient.discovery import build
from language_processing.intent_schema import PARKING_RESERVATION_AVAILABLE_HOURS
from services.auth_service import AuthService


class CalendarService:
    def __init__(self, auth_service: AuthService, token_dir: str = "config", logger: Logger = None):
        self.auth_service = auth_service
        self.token_dir = token_dir
        self.parking_config = self._load_parking_config()
        self._service_cache = TTLCache(maxsize=100, ttl=3600)
        self.logger = logger

    def _get_calendar_service(self, user_id: str):
        """Return a cached Google Calendar API service object for the given user.

        Builds the service on first call and caches it for up to 1 hour.
        Raises PermissionError if the user has no valid credentials.

        Args:
            user_id (str): Slack user ID to build the service for.

        Returns:
            Resource: An authorized Google Calendar API service object.

        Raises:
            PermissionError: If no valid credentials are available for the user.
        """
        if user_id not in self._service_cache:
            creds = self.auth_service.get_valid_credentials(user_id)
            if creds is None:
                raise PermissionError(f"No valid credentials for user {user_id}")
            self._service_cache[user_id] = build("calendar", "v3", credentials=creds)
        return self._service_cache[user_id]

    def _load_parking_config(self) -> dict:
        try:
            with open(PARKING_CONFIG_PATH, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {"spots": []}

    def create_reservation(self, user_id: str, start: datetime, end: datetime, attendees: tuple[str, str] = None, spot: str = None, spot_type: str | None = None, source: str = "Slack"):
        """Create a parking reservation event in the user's Google Calendar.

        Automatically selects the first available parking spot for the requested
        time window. Optionally adds an attendee to the calendar event.

        Args:
            user_id (str): Slack user ID used to retrieve the Google Calendar service.
            start (datetime): Timezone-aware start datetime of the reservation.
            end (datetime): Timezone-aware end datetime of the reservation.
            user_name (str, optional): Display name of the user, used in the event summary.
            attendees (tuple[str, str], optional): Tuple of (display_name, email) for the attendee.

        Returns:
            dict: The created Google Calendar event resource, or None if creation failed.

        Raises:
            SpotNotFoundException: If no parking spot is free for the requested period.
            OccupiedSpotException: If the selected spot becomes occupied between selection and insertion.
        """
        service = self._get_calendar_service(user_id)
        try:
            # check free spot
            if spot:
                free_spot = spot
            else:
                free_spot = self.get_first_available_spot(user_id=user_id, start_time=start, end_time=end, spot_type=spot_type)

            attendee = {}
            if attendees:
                if attendees[0]:
                    attendee["displayName"] = attendees[0]
                    slack_user_name = attendees[0]
                if attendees[1]:
                    attendee["email"] = attendees[1]
                if attendee:  # tylko jeśli cokolwiek mamy
                    attendee["responseStatus"] = "accepted"
            else:
                slack_user_name = "?"

            event_payload = {
                "start": {
                    "dateTime": start.isoformat(),
                    "timeZone": str(start.tzinfo),
                },
                "end": {
                    "dateTime": end.isoformat(),
                    "timeZone": str(end.tzinfo),
                },
                **({"attendees": [attendee]} if attendee else {}),
                "extendedProperties": {
                    "private": {
                        "created_by_slack_user_id": user_id,
                        "created_by_slack_user_name": slack_user_name,
                        "spot_id": free_spot,
                        "source": source,
                    }
                },
                "summary": f"Parking {free_spot} for {slack_user_name or 'unknown user'} from {start.strftime('%H:%M')} to {end.strftime('%H:%M')} at {start.strftime('%Y-%m-%d')}",
            }

            # obsługa równoległych rezerwacji
            if not self.verify_spot_is_free(user_id=user_id, spot=free_spot, start_time=start, end_time=end):
                created = service.events().insert(calendarId="primary", body=event_payload).execute()
                return created
        except SpotNotFoundException:
            raise
        except OccupiedSpotException:
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd tworzenia rezerwacji: {e}")
            return None

    @staticmethod
    def _is_users_reservation(event: dict, user_id: str, user_name: str | None) -> bool:
        """Czy rezerwacja należy do danego użytkownika.

        Rezerwacje z bota (source=Slack) dopasowujemy po user_id autora.
        Rezerwacje z panelu recepcji (source=Reception) tworzone są tokenem
        recepcji/admina, więc user_id nic nie mówi o właścicielu — tam liczy
        się wyłącznie wpisana ręcznie nazwa (porównanie bez wielkości liter).
        """
        private = event.get("extendedProperties", {}).get("private", {})
        if private.get("source") == "Reception":
            return bool(user_name) and (private.get("created_by_slack_user_name") or "").strip().lower() == user_name.strip().lower()
        return private.get("created_by_slack_user_id") == user_id

    def get_upcoming_reservations(self, user_id: str, user_name: str | None = None, max_results: int = 100) -> list:
        service = self._get_calendar_service(user_id)
        now = datetime.now(UTC).isoformat()
        try:
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=now,
                    maxResults=max_results,
                    singleEvents=True,
                    orderBy="startTime",
                    q="Parking",
                )
                .execute()
            )
            return [ev for ev in result.get("items", []) if self._is_users_reservation(ev, user_id, user_name)]
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd pobierania listy: {e}")
            return []

    def cancel_reservation(self, user_id: str, event_id: str) -> bool:
        service = self._get_calendar_service(user_id)
        try:
            service.events().delete(calendarId="primary", eventId=event_id).execute()
            return True
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd usuwania rezerwacji: {e}")
            return False

    def get_user_overlapping_reservations(self, user_id: str, start_time, end_time) -> list:
        service = self._get_calendar_service(user_id)
        try:
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=start_time.replace(tzinfo=PL_TZ).isoformat(),
                    timeMax=end_time.replace(tzinfo=PL_TZ).isoformat(),
                    singleEvents=True,
                    q="Parking",
                    privateExtendedProperty=f"created_by_slack_user_id={user_id}",
                )
                .execute()
            )
            return result.get("items", [])

        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd sprawdzania nakładających się rezerwacji: {e}")
            return []

    def get_first_available_spot(self, user_id: str, start_time, end_time, spot_type: str | None = None):
        service = self._get_calendar_service(user_id)
        all_spots = [s["id"] for s in self.parking_config.get("spots", []) if spot_type is None or s.get("type") == spot_type]

        t_min = start_time.replace(tzinfo=PL_TZ).isoformat()
        t_max = end_time.replace(tzinfo=PL_TZ).isoformat()

        try:
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=t_min,
                    timeMax=t_max,
                    singleEvents=True,
                    q="Parking",
                )
                .execute()
            )
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd pobierania listy: {e}")
            return None

        occupied = [ev["extendedProperties"]["private"]["spot_id"] for ev in result.get("items", []) if ev.get("extendedProperties", {}).get("private", {}).get("spot_id")]
        spot = next((spot for spot in all_spots if spot not in occupied), None)

        if not spot:
            raise SpotNotFoundException(user_id=user_id, logger=self.logger)

        return spot

    def get_admin_events(self, user_id: str) -> list:
        service = self._get_calendar_service(user_id)

        now = datetime.now(PL_TZ).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=now,
                maxResults=250,
                singleEvents=True,
                orderBy="startTime",
                q="Parking",
            )
            .execute()
        )

        formatted = []
        for ev in result.get("items", []):
            priv = ev.get("extendedProperties", {}).get("private", {})

            attendees = ev.get("attendees") or []
            attendie = None
            if attendees:
                attendie = attendees[0].get("displayName") or attendees[0].get("email")
            creator = priv.get("created_by_slack_user_name")
            user_display = attendie or creator or "?"

            datetime_start = ev.get("start", {}).get("dateTime")
            datetime_end = ev.get("end", {}).get("dateTime")
            if not datetime_start:
                # wydarzenie całodniowe (samo "date") – pomijamy, panel pokazuje godzinowe
                continue

            dt = datetime.fromisoformat(datetime_start).astimezone(PL_TZ)
            dt_end = datetime.fromisoformat(datetime_end).astimezone(PL_TZ) if datetime_end else None

            spot_id = priv.get("spot_id")
            source = priv.get("source") 
            formatted.append(
                {
                    "user": user_display,
                    "date": dt.strftime("%Y-%m-%d"),
                    "time": dt.strftime("%H:%M"),
                    "end_time": dt_end.strftime("%H:%M") if dt_end else None,
                    "event_id": ev.get("id"),
                    "spot_id": spot_id,
                    "source": source,
                    "raw_datetime": dt,
                }
            )

        return sorted(formatted, key=lambda x: x["raw_datetime"])

    def find_nearest_reservation(self, user_id: str, datetime_start: datetime, threshold_minutes: int = 20, user_name: str | None = None):
        service = self._get_calendar_service(user_id=user_id)

        window_start = datetime_start.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=PL_TZ).isoformat()
        window_end = datetime_start.replace(hour=23, minute=59, second=59, microsecond=0, tzinfo=PL_TZ).isoformat()

        try:
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=window_start,
                    timeMax=window_end,
                    singleEvents=True,
                    orderBy="startTime",
                    q="Parking",
                )
                .execute()
            )
        except Exception as e:
            if self.logger:
                self.logger.error(f"Błąd pobierania listy: {e}")
            return None

        events = result.get("items", [])
        if not events:
            return None

        datetime_start_aware = datetime_start.replace(tzinfo=PL_TZ)
        threshold = timedelta(minutes=threshold_minutes)

        candidates = []
        for ev in events:
            if not self._is_users_reservation(ev, user_id, user_name):
                continue
            start_raw = ev["start"].get("dateTime", ev["start"].get("date"))
            dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00")).astimezone(PL_TZ)
            if abs((dt - datetime_start_aware).total_seconds()) <= threshold.total_seconds():
                candidates.append((ev, dt))

        if not candidates:
            return None

        return min(candidates, key=lambda x: abs((x[1] - datetime_start_aware).total_seconds()))[0]

    def verify_spot_is_free(self, user_id: str, spot: str, start_time: datetime, end_time: datetime):
        service = self._get_calendar_service(user_id)
        try:
            result = (
                service.events()
                .list(
                    calendarId="primary",
                    timeMin=start_time.replace(tzinfo=PL_TZ).isoformat(),
                    timeMax=end_time.replace(tzinfo=PL_TZ).isoformat(),
                    singleEvents=True,
                    q="Parking",
                    privateExtendedProperty=f"spot_id={spot}",
                )
                .execute()
            )
            occupied = len(result.get("items", [])) > 0
            if occupied:
                raise OccupiedSpotException(logger=self.logger, spot_id=spot, start=start_time, end=end_time)
            else:
                return False

        except OccupiedSpotException:
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"Spot occupation check error: {e}")
            return False

    def list_parking_spots(self):
        places = self.parking_config.get("spots", [])
        return places

    def list_available_spots(self, user_id: str, date: date, time_start: time, time_end: time) -> list:
        try:
            service = self._get_calendar_service(user_id)
            start_dt = datetime.combine(date, time_start).replace(tzinfo=PL_TZ)
            end_dt = datetime.combine(date, time_end).replace(tzinfo=PL_TZ)

            occupied = {
                ev.get("extendedProperties", {}).get("private", {}).get("spot_id")
                for ev in (
                    service.events()
                    .list(
                        calendarId="primary",
                        timeMin=start_dt.isoformat(),
                        timeMax=end_dt.isoformat(),
                        singleEvents=True,
                        q="Parking",
                    )
                    .execute()
                ).get("items", [])
            } - {None}

            spots = [s for s in self.parking_config.get("spots", []) if s["id"] not in occupied]
            self.logger.info(f"Wolne miejsca {date} od {time_start} do {time_end}: {spots}")

            if not spots:
                raise SpotNotFoundException(user_id=user_id, logger=self.logger)
            return spots

        except Exception as e:
            if self.logger:
                self.logger.error(f"get_free_spots error: {e}")
            return []

    def list_available_spots_per_type(self, user_id: str, date: date, time_start: time, time_end: time) -> dict:
        spots = self.list_available_spots(
            user_id=user_id,
            date=date,
            time_start=time_start,
            time_end=time_end,
        )

        if not spots:
            raise SpotNotFoundException(user_id=user_id, logger=self.logger)

        spots = pl.DataFrame(data=spots, schema={"id": pl.String, "type": pl.String, "description": pl.String})

        spots = spots.group_by("type").agg(pl.len().alias("count")).sort(by="type", descending=True)

        spots = spots.with_columns(pl.col("type").str.to_titlecase())

        spots = spots.to_dict(as_series=False)

        return spots

    @staticmethod
    def validate_parking_hours(start: time, end: time) -> dict[str, bool]:
        parking_start = PARKING_RESERVATION_AVAILABLE_HOURS["hour_start"]
        parking_end = PARKING_RESERVATION_AVAILABLE_HOURS["hour_end"]
        return {
            "time_start": start >= parking_start,
            "time_end": end <= parking_end,
        }