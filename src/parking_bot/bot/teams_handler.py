import asyncio
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import language_processing.parser_mock as prs
from bot.session import Session
from cachetools import TTLCache
from config.settings import PL_TZ, VOCABULARY
from language_processing.intent_schema import (
    CONFIDENCE_THRESHOLD,
    PARAM_QUESTIONS,
    REQUIRED_PARAMS,
)
from services.auth_service import AuthService
from services.email_service import send_reservation_email
from services.reservation_service import (
    OccupiedSpotException,
    ReservationService,
    ReservationCancellationTooLateException,
    SpotNotFoundException,
    UserReservationConflictException,
)
from botbuilder.core import TurnContext
from botbuilder.schema import Activity, Attachment

SOURCE_DIR = str(Path(__file__).resolve().parents[2])
if SOURCE_DIR not in sys.path:
    sys.path.insert(0, SOURCE_DIR)

from prediction.prediction_model import ParkingPredictor

PARKING_MAPS = {
    "P_D20D21": (
        "D20D21.png",
        "https://mhcldgrgctttvhaqcrue.supabase.co/storage/v1/object/public/parking-maps/D20D21.png",
    ),
    "P_HW": (
        "Wronskiego.png",
        "https://mhcldgrgctttvhaqcrue.supabase.co/storage/v1/object/public/parking-maps/Wronskiego.png",
    ),
    "P_Pol": (
        "Polinka.png",
        "https://mhcldgrgctttvhaqcrue.supabase.co/storage/v1/object/public/parking-maps/Polinka.png",
    ),
}


class TeamsMessageHandler:
    def __init__(
        self,
        reservation_service: ReservationService,
        auth_service: AuthService,
        logger: logging.Logger,
    ):
        self.reservation_service = reservation_service
        self.auth_service = auth_service
        self.logger = logger
        self.parking_predictor = ParkingPredictor()
        self.processed_events = TTLCache(maxsize=100000, ttl=3600)
        self.sessions: TTLCache[str, Session] = TTLCache(maxsize=1000, ttl=1000)
        self.list_cache: TTLCache[str, dict[int, dict]] = TTLCache(maxsize=1000, ttl=1000)
        self._tz_cache: TTLCache[str, ZoneInfo] = TTLCache(maxsize=1000, ttl=3600)

    def _get_user_tz(self, user_id: str) -> ZoneInfo:
        return PL_TZ

    def _format_day(self, dt: datetime) -> str:
        return dt.strftime("%A %d.%m").capitalize()

    def _assemble_params(self, params: dict) -> dict:
        cleaned = {}
        for k, v in params.items():
            if isinstance(v, tuple):
                cleaned[k] = v[0]
            else:
                cleaned[k] = v
        return cleaned

    async def handle_message(self, turn_context: TurnContext, config: dict) -> None:
        try:
            activity = turn_context.activity
            user_id = activity.from_property.id
            text = activity.text
            event_ts = activity.timestamp.timestamp() if activity.timestamp else datetime.now().timestamp()

            if not text or activity.from_property.role == "bot":
                return

            user_name = activity.from_property.name or "Użytkownik"
            user_email = getattr(activity.from_property, "email", None)
            user_email = user_email.strip().lower() if user_email else None

            session = self.sessions.get(user_id)

            if session and session.intent_type == "register_user":
                await self._handle_registration_flow(turn_context, user_id, user_name, text, session)
                return

            is_registered = self.auth_service.is_user_registered(user_id)
            if not is_registered and user_email:
                existing_user = self.auth_service.get_user_by_email(user_email)
                if existing_user:
                    is_registered = self.auth_service.register_user(
                        user_id=user_id,
                        email=user_email,
                        name=user_name,
                        role=existing_user.get("role", "student"),
                    )

            if not is_registered:
                self.logger.info(f"[{user_id}] Użytkownik nieurejestrowany — rozpoczynam proces rejestracji.")
                normalized_email = user_email.strip().lower() if user_email else None
                has_university_email = normalized_email and (
                    normalized_email.endswith("@student.pwr.edu.pl")
                    or normalized_email.endswith("@pwr.edu.pl")
                )
                initial_step = "awaiting_role" if has_university_email else "awaiting_email"
                collected = {"email": normalized_email} if has_university_email else {}

                self.sessions[user_id] = Session(
                    intent_type="register_user",
                    collected_params=collected,
                    pending_param=initial_step,
                    required_params=[initial_step],
                    created_at=datetime.now(tz=PL_TZ)
                )

                if initial_step == "awaiting_email":
                    await turn_context.send_activity(
                        "👋 Cześć! Wygląda na to, że korzystasz z systemu po raz pierwszy.\n"
                        "Podaj swój adres e-mail (np. w domenie Politechniki Wrocławskiej):"
                    )
                else:
                    await turn_context.send_activity(
                        f"👋 Cześć {user_name}! Wygląda na to, że korzystasz z systemu po raz pierwszy.\n"
                        "Powiedz mi, jaką pełnisz rolę na uczelni?\n"
                        "Wpisz jedną z opcji: **student**, **phd** (doktorant) lub **staff** (pracownik):"
                    )
                return

            user_metadata = {
                "user_name": user_name,
                "user_email": self.auth_service.get_user(user_id).get("email"),
            }

            if session and session.pending_param == "awaiting_email_consent":
                if prs.parse_confirmation(text):
                    user_email = user_metadata.get("user_email")
                    if user_email:
                        reservation_data = session.collected_params
                        success = await asyncio.to_thread(
                            send_reservation_email,
                            to_email=user_email,
                            spot=reservation_data["spot"],
                            parking_name=reservation_data["parking_name"],
                            day=reservation_data["day"],
                            time_start=reservation_data["time_start"],
                            time_end=reservation_data["time_end"],
                            guest_name=reservation_data.get("guest_name"),
                            attachment_url=reservation_data.get("map_url"),
                            attachment_name=reservation_data.get("map_name"),
                            logger=self.logger,
                        )
                        if success:
                            await turn_context.send_activity(
                                f"✅ Wysłano potwierdzenie na adres: `{user_email}`."
                            )
                        else:
                            await turn_context.send_activity(
                                "⚠️ Nie udało się wysłać potwierdzenia e-mail."
                            )
                    else:
                        await turn_context.send_activity(
                            "⚠️ Nie posiadam Twojego adresu e-mail w bazie."
                        )
                else:
                    await turn_context.send_activity(
                        "👍 Oki, pomijam wysyłanie e-maila."
                    )

                del self.sessions[user_id]
                return

            if not session:
                self.logger.info(f"[{user_id}] brak sesji — parsowanie: '{text}'")
                intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())

                if intent is None:
                    self.logger.info(f"[{user_id}] parser nie rozpoznał komendy")
                    await turn_context.send_activity(VOCABULARY["unrecognized_command"].format(text=text))
                    return

                if isinstance(intent, dict):
                    intent_type = intent.get("intent")
                    raw_params = intent.get("params", {})
                else:
                    intent_type = getattr(intent, "type", None)
                    raw_params = getattr(intent, "params", {})

                params = {k: v for k, v in raw_params.items() if v is not None}
                self.logger.info(f"[{user_id}] rozpoznano intent={intent_type}, params={params}")

                required_params = self._compute_required_params(intent_type, params, str(event_ts))

            else:
                new_intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())
                
                if prs.parse_cancel(text):
                    del self.sessions[user_id]
                    await turn_context.send_activity("Jasne, anulowałem. 👍")
                    return

                elif new_intent is not None and (new_intent.type if not isinstance(new_intent, dict) else new_intent.get("intent")) != session.intent_type:
                    del self.sessions[user_id]
                    intent_type = new_intent.type if not isinstance(new_intent, dict) else new_intent.get("intent")
                    raw_p = new_intent.params if not isinstance(new_intent, dict) else new_intent.get("params", {})
                    params = {k: v for k, v in raw_p.items() if v is not None}
                    required_params = self._compute_required_params(intent_type, params, str(event_ts))
                    session = None

                elif session.pending_confirmation:
                    if prs.parse_confirmation(text):
                        if session.intent_type == "delete_reservation":
                            await self._delete_by_id(turn_context, user_id, session.pending_confirmation["reservation_id"], self.list_cache.get(user_id, {}))
                            return
                        elif session.intent_type == "reserve_spot" or session.intent_type == "show_available":
                            params = session.pending_confirmation["params"]
                            if session.pending_confirmation.get("type") == "hours_change":
                                params["time_start"], params["time_end"] = params["time_end"], params["time_start"]
                            del self.sessions[user_id]
                            if session.intent_type == "reserve_spot":
                                await self._handle_reserve(turn_context, user_metadata, params, user_id)
                            else:
                                await self._handle_show_awailable(turn_context, user_id, params)
                            return
                    else:
                        await turn_context.send_activity("W porządku, zostawiam wszystko tak, jak było. 👍")
                        del self.sessions[user_id]
                        return
                else:
                    intent_type = session.intent_type
                    params = session.collected_params
                    required_params = session.required_params
                    time_range = (
                        prs.parse_time_range(text)
                        if intent_type == "reserve_spot" and session.pending_param == "time_start"
                        else None
                    )
                    if time_range:
                        params["time_start"], params["time_end"] = time_range
                    else:
                        parsed_val = prs.parse_single(
                            param=session.pending_param,
                            text=text,
                            reference_date=datetime.now(tz=PL_TZ).date(),
                        )
                        params[session.pending_param] = parsed_val

            for req_param in required_params:
                raw_p = params.get(req_param, (None, 0.0))
                if isinstance(raw_p, tuple) and len(raw_p) == 2:
                    param_value, param_likelyhood = raw_p
                else:
                    param_value = raw_p
                    param_likelyhood = 1.0

                if param_value is None or not isinstance(param_likelyhood, (int, float)) or param_likelyhood < CONFIDENCE_THRESHOLD:
                    question = PARAM_QUESTIONS.get(intent_type, {}).get(req_param, f"Podaj wartość dla {req_param}:")
                    if session and req_param == session.pending_param:
                        question = f"Nie zrozumiałem. 🤔 {question}"

                    self.sessions[user_id] = Session(
                        intent_type=intent_type, 
                        collected_params=params, 
                        pending_param=req_param, 
                        required_params=required_params, 
                        created_at=datetime.now(tz=PL_TZ)
                    )
                    await turn_context.send_activity(question)
                    return

            self.sessions.pop(user_id, None)
            params = self._assemble_params(params=params)
            await self._handle_action(intent_type=intent_type, params=params, turn_context=turn_context, user_id=user_id, user_metadata=user_metadata)

        except Exception as e:
            await turn_context.send_activity(f"😵 Ups, coś poszło nie tak: {e}")
            self.logger.exception(f"[{user_id}] Błąd: {e}")

    def _compute_required_params(self, intent_type: str, params: dict, event_ts: str) -> list[str]:
        if intent_type == "delete_reservation":
            if params.get("reservation_id", (None, 0.0))[0] is not None:
                return ["reservation_id"]
            return []

        if intent_type == "edit_reservation":
            return ["reservation_index", "date", "time_start", "time_end"]

        if intent_type == "show_available":
            if params.get("duration", (None, 0.0))[0] is not None:
                return ["date", "time_start", "duration"]
            return ["date", "time_start", "time_end"]

        if intent_type == "show_rules":
            return []

        return REQUIRED_PARAMS.get(intent_type, [])

    async def _handle_action(self, intent_type: str, params: dict, turn_context: TurnContext, user_id: str, user_metadata: dict):
        match intent_type:
            case "list_reservations":
                await self._handle_list(turn_context=turn_context, user_id=user_id, user_name=user_metadata.get("user_name"))
            case "delete_reservation":
                await self._handle_delete(turn_context=turn_context, user_id=user_id, params=params, user_name=user_metadata.get("user_name"))
            case "reserve_spot":
                await self._handle_reserve(turn_context=turn_context, user_metadata=user_metadata, params=params, user_id=user_id)
            case "edit_reservation":
                await self._handle_edit(turn_context=turn_context, user_metadata=user_metadata, params=params, user_id=user_id)
            case "show_available":
                await self._handle_show_awailable(turn_context=turn_context, user_id=user_id, params=params)
            case "show_rules":
                await self._handle_show_rules(turn_context=turn_context, user_id=user_id)
            case "predict_occupancy":
                await self._handle_predict_occupancy(turn_context=turn_context, params=params)

    async def _handle_predict_occupancy(self, turn_context: TurnContext, params: dict) -> None:
        target_date = date.fromisoformat(params["date"])
        is_event = bool(params.get("is_event", False))
        occupancy = self.parking_predictor.predict_occupancy(
            target_date=target_date,
            is_event=is_event,
        )
        occupancy_percent = round(occupancy * 100)

        if occupancy_percent < 40:
            icon, level = "🟢", "niskie"
        elif occupancy_percent < 70:
            icon, level = "🟡", "umiarkowane"
        else:
            icon, level = "🔴", "wysokie"

        event_note = " (dzień wydarzenia)" if is_event else ""
        await turn_context.send_activity(
            f"📊 Prognozowane obłożenie parkingu na **{target_date:%d.%m.%Y}**"
            f"{event_note}: {icon} **{occupancy_percent}%** ({level})."
        )

    async def _handle_registration_flow(self, turn_context: TurnContext, user_id: str, user_name: str, text: str, session: Session):
        """Obsługuje szybką rejestrację nowego użytkownika z automatycznym doborem roli na podstawie domeny e-mail."""
        text = text.strip().lower()

        if session.pending_param == "awaiting_role":
            role_aliases = {
                "student": "student",
                "phd": "phd",
                "doktorant": "phd",
                "staff": "staff",
                "pracownik": "staff",
            }
            role = role_aliases.get(text)
            email = session.collected_params.get("email", "").strip().lower()

            if not role:
                await turn_context.send_activity(
                    "Wybierz jedną z ról: **student**, **phd** (doktorant) lub **staff** (pracownik):"
                )
                return

            success = self.auth_service.register_user(
                user_id=user_id,
                email=email,
                name=user_name,
                role=role,
            )
            if success:
                del self.sessions[user_id]
                await turn_context.send_activity(
                    f"✅ **Rejestracja zakończona sukcesem!** Przypisałem Ci rolę: **{role}**.\n"
                    "Możesz teraz korzystać z systemu rezerwacji. Napisz np. *'zarezerwuj mi miejsce jutro'* "
                    "lub *'jakie miejsca są wolne'*! 🅿️"
                )
            else:
                await turn_context.send_activity(
                    "❌ Wystąpił błąd podczas zapisu w bazie danych. Spróbuj ponownie."
                )
            return

        if session.pending_param == "awaiting_email":
            is_student_email = text.endswith("@student.pwr.edu.pl")
            is_staff_email = text.endswith("@pwr.edu.pl") and not is_student_email
            
            if not (is_student_email or is_staff_email):
                await turn_context.send_activity(
                    "⚠️ Adres e-mail musi należeć do domeny Politechniki Wrocławskiej:\n"
                    "• **@student.pwr.edu.pl** (dla studentów)\n"
                    "• **@pwr.edu.pl** (dla pracowników i doktorantów)\n\n"
                    "Podaj poprawny e-mail uczelniany:"
                )
                return
            
            normalized_role = "student" if is_student_email else "staff"
            role_display_name = "student" if is_student_email else "pracownik / doktorant"
            
            success = self.auth_service.register_user(
                user_id=user_id,
                email=text,
                name=user_name,
                role=normalized_role
            )

            if success:
                del self.sessions[user_id]
                await turn_context.send_activity(
                    f"✅ **Rejestracja zakończona sukcesem!** Na podstawie adresu e-mail przypisałem Ci rolę: **{role_display_name}**.\n"
                    "Możesz teraz korzystać z systemu rezerwacji. Napisz np. *'zarezerwuj mi miejsce jutro'* lub *'jakie miejsca są wolne'*! 🅿️"
                )
            else:
                await turn_context.send_activity("❌ Wystąpił błąd podczas zapisu w bazie danych. Spróbuj ponownie.")
            return

    async def _handle_list(self, turn_context: TurnContext, user_id: str, user_name: str | None = None) -> None:
        events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
        if not events:
            await turn_context.send_activity(VOCABULARY["no_reservation"])
            return

        self.list_cache[user_id] = {}
        user_tz = self._get_user_tz(user_id)
        lines = ["🅿️ **Oto Twoje nadchodzące rezerwacje:**\n"]
        
        for i, ev in enumerate(events, 1):
            start_raw = ev["start"].get("dateTime", ev["start"].get("date"))
            end_raw = ev["end"].get("dateTime")
            dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00")).astimezone(user_tz)
            dt_end = datetime.fromisoformat(end_raw.replace("Z", "+00:00")).astimezone(user_tz)

            spot = ev.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
            parking_name = ev.get("parking_name", "-")
            is_guest = ev.get("is_guest", False)
            guest_name = ev.get("guest_name")

            day = self._format_day(dt)
            hours = f"{dt.strftime('%H:%M')}–{dt_end.strftime('%H:%M')}"
            
            guest_str = f"  *(Gość: {guest_name})*" if is_guest and guest_name else ("  *(Gość)*" if is_guest else "")

            lines.append(f"{i}.  **{day}** |  {hours} |  `{parking_name}` |  Miejsce: **{spot}**{guest_str}")
            
            self.list_cache[user_id][i] = {
                "id": ev["id"],
                "time_start": dt.strftime("%H:%M"),
                "time_end": dt_end.strftime("%H:%M"),
                "spot": spot,
                "parking_name": parking_name,
                "is_guest": is_guest,
                "guest_name": guest_name
            }

        await turn_context.send_activity("\n".join(lines))

    async def _handle_show_rules(self, turn_context: TurnContext, user_id: str) -> None:
        rules_text = (
            "📜 **Zasady korzystania z systemu rezerwacji miejsc parkingowych:**\n\n"
            "1. Każdy użytkownik może mieć maksymalnie 3 aktywne rezerwacje w tym samym czasie.\n"
            "2. Rezerwacje można anulować do 30 minut przed planowanym rozpoczęciem.\n"
            "3. W przypadku konfliktu rezerwacji (np. brak dostępnych miejsc), system poinformuje o tym i zasugeruje alternatywne terminy.\n"
            "4. Użytkownicy powinni korzystać z systemu zgodnie z regulaminem uczelni i zasadami bezpieczeństwa.\n"
            "5. Wszelkie próby obejścia systemu lub nadużycia mogą skutkować blokadą konta.\n\n"
            "Dziękujemy za przestrzeganie zasad i życzymy udanych rezerwacji! 🅿️"
        )
        await turn_context.send_activity(rules_text)

    async def _handle_delete(self, turn_context: TurnContext, user_id: str, params: dict, user_name: str | None = None) -> None:
        idx = params.get("reservation_id")
        user_list_cache = self.list_cache.get(user_id, {})
        
        events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
        if not events:
            await turn_context.send_activity(VOCABULARY["no_reservation"])
            return

        if len(events) == 1 and idx is None:
            await self._delete_by_id(turn_context, user_id, events[0]["id"], user_list_cache)
            return

        try:
            idx = int(idx) if idx is not None else None
        except (TypeError, ValueError):
            idx = None

        if idx and idx in user_list_cache:
            await self._delete_by_id(turn_context, user_id, user_list_cache[idx]["id"], user_list_cache)
        else:
            await self._handle_list(turn_context=turn_context, user_id=user_id, user_name=user_name)
            self.sessions[user_id] = Session(
                intent_type="delete_reservation",
                collected_params={},
                pending_param="reservation_index" if "reservation_index" in REQUIRED_PARAMS.get("delete_reservation", []) else "reservation_id",
                required_params=["reservation_id"],
                created_at=datetime.now(tz=PL_TZ)
            )
            await turn_context.send_activity("🤔 Podaj numer rezerwacji z powyższej listy, którą chcesz usunąć:")

    async def _delete_by_id(self, turn_context: TurnContext, user_id: str, reservation_id: str, user_list_cache: dict) -> None:
        try:
            success = self.reservation_service.cancel_reservation(user_id=user_id, event_id=reservation_id)
        except ReservationCancellationTooLateException as e:
            await turn_context.send_activity(f"❌ {e}")
            return

        await turn_context.send_activity("🗑️ Rezerwacja została pomyślnie anulowana." if success else "❌ Nie udało się anulować rezerwacji.")

    async def _handle_edit(self, turn_context: TurnContext, user_metadata: dict, params: dict, user_id: str) -> None:
        self.logger.info(f"[{user_id}] edycja rezerwacji (akcja), params={params}")
        
        user_reservations = self.list_cache.get(user_id, {})
        
        raw_index = params.get("reservation_index")
        try:
            reservation_index = int(raw_index) if raw_index is not None else None
        except (ValueError, TypeError):
            reservation_index = None

        if reservation_index is None and len(user_reservations) == 1:
            reservation_index = 1

        if reservation_index is None or reservation_index not in user_reservations:
            await self._handle_list(turn_context, user_id, user_metadata.get("user_name"))
            await turn_context.send_activity("✏️ Podaj numer rezerwacji, którą chcesz edytować:")
            return

        res_info = user_reservations[reservation_index]
        res_id = res_info["id"]

        date_str = params.get("date")
        time_start_str = str(params.get("time_start", ""))
        time_end_str = str(params.get("time_end", ""))

        # Accept both "20" and "20:00" input formats.
        def normalize_time(t_str: str) -> str:
            t_str = t_str.strip()
            if t_str.isdigit():
                return f"{int(t_str):02d}:00"
            if len(t_str) == 4 and t_str[:2].isdigit() and t_str[2:] == "00":
                return f"{t_str[:2]}:00"
            return t_str

        time_start_str = normalize_time(time_start_str)
        time_end_str = normalize_time(time_end_str)

        user_tz = self._get_user_tz(user_id)
        
        # Resolve relative dates that may have been stored in the session.
        if date_str == "jutro":
            date_val = (datetime.now(tz=user_tz) + timedelta(days=1)).strftime("%Y-%m-%d")
        elif date_str == "pojutrze":
            date_val = (datetime.now(tz=user_tz) + timedelta(days=2)).strftime("%Y-%m-%d")
        elif date_str == "dzisiaj":
            date_val = datetime.now(tz=user_tz).strftime("%Y-%m-%d")
        else:
            date_val = date_str

        try:
            new_start = datetime.strptime(f"{date_val} {time_start_str}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)
            new_end = datetime.strptime(f"{date_val} {time_end_str}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)
        except ValueError as ve:
            self.logger.error(f"Błąd parsowania daty/godziny przy edycji: {ve} (date={date_val}, start={time_start_str}, end={time_end_str})")
            await turn_context.send_activity("⚠️ Nie udało się rozpoznać daty lub godzin. Podaj je w formacie YYYY-MM-DD i HH:MM (np. *2026-10-23 12:00*).")
            return

        success = self.reservation_service.update_reservation_time(res_id, new_start, new_end)
        if success:
            day_str = self._format_day(new_start)
            await turn_context.send_activity(
                f"✅ Zaktualizowano rezerwację nr {reservation_index}!\n📅 Nowy termin: **{day_str}**, **{new_start.strftime('%H:%M')} – {new_end.strftime('%H:%M')}**."
            )
            if user_id in self.list_cache:
                del self.list_cache[user_id]
        else:
            await turn_context.send_activity("❌ Wystąpił błąd podczas aktualizacji rezerwacji w bazie danych.")

    async def _handle_reserve(self, turn_context: TurnContext, user_metadata: dict, params: dict, user_id: str) -> None:
        date_str = params.get("date")
        time_start_str = params.get("time_start")
        time_end_str = params.get("time_end")

        user_tz = self._get_user_tz(user_id)
        time_start = datetime.strptime(f"{date_str} {time_start_str}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)
        time_end = datetime.strptime(f"{date_str} {time_end_str}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)

        db_user = self.auth_service.get_user(user_id)
        user_group = db_user.get("role", "student") if db_user else "student"
        
        parking_id = params.get("parking_id", "P_Pol")
        is_guest = params.get("is_guest", False)
        guest_name = params.get("guest_name")

        parking_names_map = {
            "P_Pol": "Parking przy Polince",
            "P_Pas": "Parking przy pasażu",
            "P_HW": "Parking przy Hoene-Wrońskiego",
            "P_SKS": "Parking SKS",
            "P_D20D21": "Parking przy budynkach D-20 i D-21"
        }
        parking_name = parking_names_map.get(parking_id, "Parking przy Polince")

        if is_guest and not guest_name:
            try:
                self.reservation_service.list_available_spots(
                    parking_id=parking_id,
                    date=time_start.date(),
                    time_start=time_start.timetz(),
                    time_end=time_end.timetz(),
                )
            except SpotNotFoundException:
                await turn_context.send_activity(
                    "😕 Brak wolnych miejsc w tym terminie."
                )
                return

            self.sessions[user_id] = Session(
                intent_type="reserve_spot",
                collected_params=params,
                pending_param="guest_name",
                required_params=["date", "time_start", "time_end", "guest_name"],
                created_at=datetime.now(tz=user_tz)
            )
            await turn_context.send_activity("👤 Rejestrujesz miejsce dla gościa. Podaj imię i nazwisko gościa:")
            return
        try:
            event = self.reservation_service.create_reservation(
                user_id=user_id,
                start=time_start,
                end=time_end,
                attendees=(user_metadata["user_name"], user_metadata["user_email"]),
                parking_id=parking_id,
                parking_name=parking_name,
                user_group=user_group,
                is_guest=is_guest,
                guest_name=guest_name
            )
        except SpotNotFoundException:
            await turn_context.send_activity("😕 Brak wolnych miejsc w tym terminie.")
            return
        except UserReservationConflictException:
            await turn_context.send_activity(
                "⚠️ Masz już rezerwację w tym terminie. Wybierz inne godziny."
            )
            return
        except OccupiedSpotException:
            await turn_context.send_activity("😕 Ktoś przed chwilą zajął to miejsce.")
            return

        spot = event.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
        day = self._format_day(time_start)
        guest_info = f"\n👥 Gość: *{guest_name}*" if is_guest and guest_name else ""
        
        await turn_context.send_activity(
            f"✅ Zarezerwowałem miejsce!{guest_info}\n📅 {day}\n🕐 {time_start.strftime('%H:%M')} – {time_end.strftime('%H:%M')}\n🚗 Miejsce *{spot}* ({parking_name})"
        )

        parking_map = PARKING_MAPS.get(parking_id)
        if parking_map:
            map_name, map_url = parking_map
            await turn_context.send_activity(
                Activity(
                    type="message",
                    attachments=[
                        Attachment(
                            content_type="image/png",
                            content_url=map_url,
                            name=map_name,
                        )
                    ],
                )
            )

        self.sessions[user_id] = Session(
            intent_type="reserve_spot",
            collected_params={
                "spot": spot, 
                "parking_name": parking_name, 
                "day": day, 
                "time_start": time_start.strftime('%H:%M'), 
                "time_end": time_end.strftime('%H:%M'),
                "guest_name": guest_name if is_guest else None,
                "map_url": parking_map[1] if parking_map else None,
                "map_name": parking_map[0] if parking_map else None,
            },
            pending_param="awaiting_email_consent",
            required_params=["awaiting_email_consent"],
            created_at=datetime.now(tz=user_tz)
        )
        
        await turn_context.send_activity("📧 Czy chcesz otrzymać potwierdzenie tej rezerwacji na swój uczelniany e-mail? (Napisz **tak** lub **nie**)")

    async def _handle_show_awailable(self, turn_context: TurnContext, user_id: str, params: dict) -> None:
        user_tz = self._get_user_tz(user_id=user_id)
        date_val = datetime.strptime(params.get("date"), "%Y-%m-%d").date()
        time_start = datetime.strptime(params.get("time_start"), "%H:%M").time().replace(tzinfo=user_tz)
        time_end = datetime.strptime(params.get("time_end"), "%H:%M").time().replace(tzinfo=user_tz)

        # Use the registered role when checking parking access.
        db_user = self.auth_service.get_user(user_id)
        user_group = db_user.get("role", "student") if db_user else "student"

        parkings_availability = self.reservation_service.get_all_parkings_availability(
            date=date_val, time_start=time_start, time_end=time_end, user_group=user_group
        )
        
        lines = [f"🅿️ *Wolne miejsca w dniu {date_val.strftime('%d.%m.%Y')} ({time_start.strftime('%H:%M')}–{time_end.strftime('%H:%M')}):*\n"]
        for p in parkings_availability:
            count = p["free_count"]
            icon = "✅" if count > 0 else "❌"
            lines.append(f"{icon} **{p['parking_name']}**: wolnych: **{count}**\n")

        await turn_context.send_activity("\n".join(lines))