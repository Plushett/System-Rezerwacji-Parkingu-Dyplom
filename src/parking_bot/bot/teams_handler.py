import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import language_processing.parser_mock as prs
from bot.session import Session
from cachetools import TTLCache
from config.settings import PL_TZ, VOCABULARY
from exceptions.occupied_spot_exception import OccupiedSpotException
from exceptions.spot_not_found_exception import SpotNotFoundException
from language_processing.intent_schema import (
    CONFIDENCE_THRESHOLD,
    PARAM_QUESTIONS,
    PARKING_RESERVATION_AVAILABLE_HOURS,
    REQUIRED_PARAMS,
)
from services.auth_service import AuthService
from services.reservation_service import ReservationService
from botbuilder.core import TurnContext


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
        self.processed_events = TTLCache(maxsize=100000, ttl=3600)
        self.sessions: TTLCache[str, Session] = TTLCache(maxsize=1000, ttl=1000)
        self.list_cache: TTLCache[str, dict[int, str]] = TTLCache(maxsize=1000, ttl=1000)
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

            # --- INTERCEPTOR AUTORYZACJI I REJESTRACJI ---
            session = self.sessions.get(user_id)

            # Jeśli użytkownik jest w trakcie rejestracji (oczekujemy na email lub rolę)
            if session and session.intent_type == "register_user":
                await self._handle_registration_flow(turn_context, user_id, user_name, text, session)
                return

            # Sprawdzenie w AuthService, czy użytkownik istnieje w bazie
            if not self.auth_service.is_user_registered(user_id):
                self.logger.info(f"[{user_id}] Użytkownik nieurejestrowany — rozpoczynam proces rejestracji.")
                
                # Jeśli mamy email z Teams, zapisujemy go w sesji i od razu pytamy o rolę
                # Jeśli nie mamy (np. w emulatorze), najpierw pytamy o email
                initial_step = "awaiting_email" if not user_email else "awaiting_role"
                collected = {"email": user_email} if user_email else {}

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
            # ---------------------------------------------

            user_metadata = {
                "user_name": user_name,
                "user_email": self.auth_service.get_user(user_id).get("email"),
            }

            # 1. Brak sesji (standardowe przetwarzanie)
            if not session:
                self.logger.info(f"[{user_id}] brak sesji — parsowanie: '{text}'")
                intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())

                if intent is None:
                    self.logger.info(f"[{user_id}] parser nie rozpoznał komendy")
                    await turn_context.send_activity(VOCABULARY["unrecognized_command"].format(text=text))
                    return

                params = {k: v for k, v in intent.params.items() if v is not None}
                intent_type = intent.type
                self.logger.info(f"[{user_id}] rozpoznano intent={intent_type}, params={params}")

                required_params = self._compute_required_params(intent_type, params, str(event_ts))
                self.logger.info(f"Ustalono wymagane parametry: {required_params}")

            # 2. Sesja aktywna
            else:
                new_intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())
                
                if prs.parse_cancel(text):
                    del self.sessions[user_id]
                    self.logger.info(f"[{user_id}] user przerwał sesję {session.intent_type}")
                    await turn_context.send_activity("Jasne, anulowałem. 👍 Jakbyś jeszcze czegoś potrzebował, pisz śmiało.")
                    return

                elif new_intent is not None and new_intent.type != session.intent_type:
                    self.logger.info(f"[{user_id}] nowa komenda w trakcie sesji ({session.intent_type} → {new_intent.type}) — porzucam sesję")
                    del self.sessions[user_id]
                    intent_type = new_intent.type
                    params = {k: v for k, v in new_intent.params.items() if v is not None}
                    required_params = self._compute_required_params(intent_type, params, str(event_ts))
                    session = None

                elif session.pending_confirmation:
                    continiue_to_params_check = False
                    self.logger.info(f"[{user_id}] pending_confirmation — odpowiedź: '{text}'")
                    if prs.parse_confirmation(text):
                        if session.intent_type == "delete_reservation":
                            self.logger.info(f"[{user_id}] potwierdzono usunięcie reservation_id={session.pending_confirmation['reservation_id']}")
                            await self._delete_by_id(turn_context, user_id, session.pending_confirmation["reservation_id"], self.list_cache.get(user_id, {}))
                            return

                        elif session.intent_type == "reserve_spot":
                            if session.pending_confirmation.get("type") in ["hours_change", "time_start_change_confirm", "overlap"]:
                                self.logger.info(f"[{user_id}] potwierdzono akcję rezerwacji")
                                params = session.pending_confirmation["params"]
                                if session.pending_confirmation.get("type") == "hours_change":
                                    params["time_start"], params["time_end"] = params["time_end"], params["time_start"]
                                del self.sessions[user_id]
                                await self._handle_reserve(turn_context=turn_context, user_metadata=user_metadata, params=params, user_id=user_id)
                                return

                        elif session.intent_type == "show_available":
                            if session.pending_confirmation.get("type") == "hours_change":
                                self.logger.info(f"[{user_id}] potwierdzono zamianę godzin — wykonuję handle_show_available")
                                params = session.pending_confirmation["params"]
                                params["time_start"], params["time_end"] = params["time_end"], params["time_start"]
                                del self.sessions[user_id]
                                await self._handle_show_awailable(turn_context=turn_context, user_id=user_id, params=params)
                                return

                    else:
                        if session.pending_confirmation.get("type") == "hours_change":
                            await turn_context.send_activity("Okej, anulowałem akcję. Jeśli chcesz, spróbuj jeszcze raz z innymi godzinami. 🅿️")
                        else:
                            await turn_context.send_activity("W porządku, zostawiam wszystko tak, jak było. 👍")

                    del self.sessions[user_id]
                    if not continiue_to_params_check:
                        return

                else:
                    intent_type = session.intent_type
                    params = session.collected_params
                    required_params = session.required_params
                    params[session.pending_param] = prs.parse_single(param=session.pending_param, text=text, reference_date=datetime.now(tz=PL_TZ).date())

            # Sprawdź spójność parametrów
            for req_param in required_params:
                param_value = params.get(req_param, (None, 0.0))[0]
                param_likelyhood = params.get(req_param, (None, 0.0))[1]

                if param_value is None or param_likelyhood < 0.6:
                    question = PARAM_QUESTIONS[intent_type][req_param]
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
            await turn_context.send_activity(
                f"😵 Ups, coś poszło nie tak po mojej stronie. Treść błędu: {e}"
            )
            self.logger.exception(f"[{user_id}] Błąd podczas przetwarzania wiadomości w Teams: {e}")

    async def _handle_registration_flow(self, turn_context: TurnContext, user_id: str, user_name: str, text: str, session: Session):
        """Obsługuje konwersacyjny proces rejestracji nowego użytkownika (fallback maila + rola)."""
        text = text.strip().lower()
        
        if session.pending_param == "awaiting_email":
            # Walidacja formatu oraz domeny PWr
            if "@" not in text or not (text.endswith("@pwr.edu.pl") or text.endswith(".pwr.edu.pl")):
                await turn_context.send_activity(
                    "⚠️ Adres e-mail musi należeć do domeny Politechniki Wrocławskiej "
                    "(`pwr.edu.pl` lub `student.pwr.edu.pl`). Podaj poprawny e-mail uczelniany:"
                )
                return
            
            session.collected_params["email"] = text
            session.pending_param = "awaiting_role"
            session.required_params = ["awaiting_role"]
            
            await turn_context.send_activity(
                f"Dzięki! Zapisałem e-mail: **{text}**.\n"
                "Teraz powiedz mi, jaką pełnisz rolę na uczelni?\n"
                "Wpisz jedną z opcji: **student**, **phd** (doktorant) lub **staff** (pracownik):"
            )
            return

        elif session.pending_param == "awaiting_role":
            role_map = {
                "student": "student",
                "doktorant": "phd",
                "doktoranci": "phd",
                "phd": "phd",
                "pracownik": "staff",
                "pracownicy": "staff",
                "staff": "staff"
            }
            
            normalized_role = role_map.get(text.lower())
            if not normalized_role:
                await turn_context.send_activity("⚠️ Nie rozpoznaję takiej roli. Wybierz spośród: **student**, **phd** (doktorant) lub **staff** (pracownik).")
                return

            email = session.collected_params.get("email")
            
            # Zapisujemy użytkownika w bazie przez AuthService
            success = self.auth_service.register_user(
                user_id=user_id,
                email=email,
                name=user_name,
                role=normalized_role
            )

            if success:
                del self.sessions[user_id]
                await turn_context.send_activity(
                    f"✅ **Rejestracja zakończona sukcesem!** Twoja rola to: **{normalized_role}**.\n"
                    "Możesz teraz korzystać z systemu rezerwacji. Napisz np. *'zarezerwuj mi miejsce jutro'* lub *'jakie miejsca są wolne'*! 🅿️"
                )
            else:
                await turn_context.send_activity("❌ Wystąpił błąd podczas zapisu w bazie danych. Spróbuj napisać jeszcze raz.")
                del self.sessions[user_id]

    def _compute_required_params(self, intent_type: str, params: dict, event_ts: str) -> list[str]:
        if intent_type == "delete_reservation":
            if params.get("reservation_id", (None, 0.0))[0] is not None:
                return ["reservation_id"]
            if params.get("date", (None, 0.0))[0] is not None or params.get("time_start", (None, 0.0))[0] is not None:
                return ["date", "time_start"]
            return []

        if intent_type == "show_available":
            if params.get("duration", (None, 0.0))[0] is not None:
                return ["date", "time_start", "duration"]
            return ["date", "time_start", "time_end"]

        return REQUIRED_PARAMS[intent_type]

    async def _handle_action(self, intent_type: str, params: dict, turn_context: TurnContext, user_id: str, user_metadata: dict):
        match intent_type:
            case "list_reservations":
                await self._handle_list(turn_context=turn_context, user_id=user_id, user_name=user_metadata.get("user_name"))

            case "delete_reservation":
                await self._handle_delete(turn_context=turn_context, user_id=user_id, params=params, user_name=user_metadata.get("user_name"))

            case "reserve_spot":
                await self._handle_reserve(turn_context=turn_context, user_metadata=user_metadata, params=params, user_id=user_id)

            case "show_available":
                await self._handle_show_awailable(turn_context=turn_context, user_id=user_id, params=params)

    async def _handle_show_awailable(self, turn_context: TurnContext, user_id: str, params: dict) -> None:
        user_tz = self._get_user_tz(user_id=user_id)

        duration = params.get("duration")
        date_val = datetime.strptime(params.get("date"), "%Y-%m-%d").date()
        time_start = datetime.strptime(params.get("time_start"), "%H:%M").time().replace(tzinfo=user_tz)
        time_end = datetime.strptime(params.get("time_end"), "%H:%M").time().replace(tzinfo=user_tz) if params.get("time_end") else None

        if duration:
            time_end = (datetime.combine(date_val, time_start) + timedelta(minutes=duration)).time()
            params["time_end"] = time_end.strftime("%H:%M")

        if time_start > time_end:
            self.sessions[user_id] = Session(
                intent_type="show_available",
                collected_params={},
                pending_param=None,
                required_params=[],
                pending_confirmation={"type": "hours_change", "params": params},
                created_at=datetime.now(tz=PL_TZ),
            )
            await turn_context.send_activity(
                f"🤔 Chyba zamieniły Ci się godziny — *{time_start.strftime('%H:%M')}* jest później niż *{time_end.strftime('%H:%M')}*.\n"
                f"Mam pokazać wolne miejsca od *{time_end.strftime('%H:%M')}* do *{time_start.strftime('%H:%M')}*? (tak/nie)"
            )
            return

        try:
            parkings_availability = self.reservation_service.get_all_parkings_availability(
                date=date_val, time_start=time_start, time_end=time_end
            )
        except Exception as e:
            await turn_context.send_activity("😕 Wystąpił błąd podczas sprawdzania dostępności miejsc.")
            return

        lines = [f"🅿️ *Wolne miejsca na kampusie w dniu {date_val.strftime('%d.%m.%Y')} ({time_start.strftime('%H:%M')}–{time_end.strftime('%H:%M')}):*\n"]
        for p in parkings_availability:
            count = p["free_count"]
            icon = "✅" if count > 0 else "❌"
            lines.append(f"{icon} **{p['parking_name']}**: wolnych miejsc: **{count}**")

        await turn_context.send_activity("\n".join(lines))

    async def _handle_reserve(self, turn_context: TurnContext, user_metadata: dict, params: dict, user_id: str) -> None:
        self.logger.info(f"[{user_id}] rezerwacja miejsca, params={params}")
        date_str = params.get("date")

        user_tz = self._get_user_tz(user_id)
        time_start = datetime.strptime(f"{date_str} {params.get('time_start')}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)
        time_end = datetime.strptime(f"{date_str} {params.get('time_end')}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)

        # Pobieramy rolę użytkownika z bazy za pomocą AuthService
        db_user = self.auth_service.get_user(user_id)
        user_group = db_user.get("role", "student") if db_user else "student"

        parking_id = params.get("parking_id", "P_Pol")
        is_guest = params.get("is_guest", False)
        guest_name = params.get("guest_name")

        try:
            event = self.reservation_service.create_reservation(
                user_id=user_id,
                start=time_start,
                end=time_end,
                attendees=(user_metadata["user_name"], user_metadata["user_email"]),
                parking_id=parking_id,
                user_group=user_group,
                is_guest=is_guest,
                guest_name=guest_name
            )
        except SpotNotFoundException:
            await turn_context.send_activity("😕 Przykro mi, nie znalazłem żadnego wolnego miejsca w tym terminie na wskazanym parkingu.")
            return
        except OccupiedSpotException:
            await turn_context.send_activity("😕 Ktoś dosłownie przed chwilą zajął ostatnie miejsce. Spróbuj za chwilę.")
            return

        if not event:
            await turn_context.send_activity(VOCABULARY["create_reservation_error"])
            return

        spot = event.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
        day = time_start.strftime("%A %d.%m").capitalize()
        await turn_context.send_activity(
            f"✅ *Gotowe, zarezerwowałem Ci miejsce!*\n\n📅 {day}\n🕐 {time_start.strftime('%H:%M')} – {time_end.strftime('%H:%M')}\n🚗 Miejsce *{spot}*\n\nMiłego parkowania! 🚙"
        )

    async def _handle_list(self, turn_context: TurnContext, user_id: str, user_name: str | None = None) -> None:
        events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
        if not events:
            await turn_context.send_activity(VOCABULARY["no_reservation"])
            return

        self.list_cache[user_id] = {}
        user_tz = self._get_user_tz(user_id)
        rows = [f"{'Nr':<4}{'Data':<26}{'Godziny':<14}{'Miejsce'}"]
        for i, ev in enumerate(events, 1):
            start_raw = ev["start"].get("dateTime", ev["start"].get("date"))
            end_raw = ev["end"].get("dateTime")
            dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00")).astimezone(user_tz)
            dt_end = datetime.fromisoformat(end_raw.replace("Z", "+00:00")).astimezone(user_tz)

            spot = ev.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
            day = self._format_day(dt)
            hours = f"{dt.strftime('%H:%M')}–{dt_end.strftime('%H:%M')}"

            rows.append(f"{f'{i}.':<4}{day:<26}{hours:<14}{spot}")
            self.list_cache[user_id][i] = {
                "id": ev["id"],
                "day": day,
                "time_start": dt.strftime("%H:%M"),
                "time_end": dt_end.strftime("%H:%M"),
                "spot": spot,
            }

        table = "\n".join(rows)
        await turn_context.send_activity(f"🅿️ *Proszę bardzo, oto Twoje nadchodzące rezerwacje:*\n```{table}```")

    async def _delete_by_id(self, turn_context: TurnContext, user_id: str, reservation_id: str, user_list_cache: dict) -> None:
        success = self.reservation_service.cancel_reservation(user_id=user_id, event_id=reservation_id)
        if success:
            await turn_context.send_activity("🗑️ Rezerwacja została pomyślnie anulowana.")
        else:
            await turn_context.send_activity("❌ Nie udało się anulować rezerwacji.")

    async def _handle_delete(self, turn_context: TurnContext, user_id: str, params: dict, user_name: str | None = None) -> None:
        idx = params.get("reservation_id")
        user_list_cache = self.list_cache.get(user_id, {})
        
        # Pobieramy aktualne nadchodzące rezerwacje użytkownika z serwisu
        events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
        
        if not events:
            await turn_context.send_activity(VOCABULARY["no_reservation"])
            return

        # Jeśli użytkownik ma dokładnie jedną rezerwację, a nie podano konkretnego numeru -> usuwamy ją automatycznie!
        if len(events) == 1 and idx is None:
            single_event_id = events[0]["id"]
            success = self.reservation_service.cancel_reservation(user_id=user_id, event_id=single_event_id)
            if success:
                await turn_context.send_activity("🗑️ Masz tylko jedną aktywną rezerwację — została ona pomyślnie anulowana.")
            else:
                await turn_context.send_activity("❌ Nie udało się anulować rezerwacji.")
            return

        # Jeśli rezerwacji jest wiele lub podano indeks:
        if idx is not None:
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = None

        if idx and idx in user_list_cache:
            cached = user_list_cache[idx]
            await self._delete_by_id(turn_context, user_id, cached["id"], user_list_cache)
        else:
            # Jeśli nie podano numeru, a rezerwacji jest > 1, wyświetlamy listę i pytamy o numer
            await self._handle_list(turn_context=turn_context, user_id=user_id, user_name=user_name)
            self.sessions[user_id] = Session(
                intent_type="delete_reservation",
                collected_params={},
                pending_param="reservation_id",
                required_params=["reservation_id"],
                created_at=datetime.now(tz=PL_TZ)
            )
            await turn_context.send_activity("🤔 Podaj numer rezerwacji z powyższej listy, którą chcesz usunąć:")