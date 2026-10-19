import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import language_processing.parser_api as prs
from bot.session import Session
from cachetools import TTLCache
from config.settings import PL_TZ, VOCABULARY
from exceptions.occupied_spot_exception import OccupiedSpotException
from exceptions.spot_not_found_exception import SpotNotFoundException
from language_processing.intent_schema import CONFIDENCE_THRESHOLD, PARAM_QUESTIONS, PARKING_RESERVATION_AVAILABLE_HOURS, REQUIRED_PARAMS, SIZE_TO_SPOT_TYPE, SPOT_TYPE_PL
from services.auth_service import AuthService
#from services.calendar_service import CalendarService
from services.reservation_service import ReservationService
from slack_sdk import WebClient


class MessageHandler:
    def __init__(
        self,
        slack_client: WebClient,
        reservation_service: ReservationService,
        auth_service: AuthService,
        logger: logging.Logger,
    ):
        self.slack_client = slack_client
        self.reservation_service = reservation_service
        self.auth_service = auth_service
        self.logger = logger
        self.processed_events = TTLCache(maxsize=100000, ttl=3600)
        self.sessions: TTLCache[str, Session] = TTLCache(maxsize=1000, ttl=1000)
        self.list_cache: TTLCache[str, dict[int, str]] = TTLCache(maxsize=1000, ttl=1000)
        self._tz_cache: TTLCache[str, ZoneInfo] = TTLCache(maxsize=1000, ttl=3600)

    def handle_message(self, payload: dict, config: dict, bot_id: str) -> None:
        try:
            event = payload.get("event", {})

            # handle repetitions
            event_msg_id = event.get("client_msg_id") or event.get("ts")
            if event_msg_id in self.processed_events:
                return
            self.processed_events[event_msg_id] = True

            channel_id = event.get("channel")
            user_id = event.get("user")
            text = event.get("text")
            event_ts = event.get("ts")

            if not text or bot_id == user_id or "subtype" in event:
                return
            
            try:
                profile = self.slack_client.users_info(user=user_id)["user"]["profile"]
                user_metadata = {
                    "user_name": profile.get("real_name"),
                    "user_email": profile.get("email"),
                }
            except Exception as e:
                self.logger.warning(f"[{user_id}] nie udało się pobrać profilu użytkownika ze Slacka: {e}")
                user_metadata = {
                    "user_name": None,
                    "user_email": None,
                }


            # check if user is authorized
            if not self.auth_service.is_user_authorized(user_id=user_id):
                auth_link = f"{config['NGROK_URL']}/auth?user_id={user_id}&channel_id={channel_id}"
                self.logger.info(f"Unauthorized user {user_id} attempted to interact. Auth link: {auth_link}")
                print(f"Unauthorized user {user_id} attempted to interact. Auth link: {auth_link}")
                self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_message"].format(auth_link=auth_link))
                return

            session = self.sessions.get(user_id)

            # 1. brak sesji
            if not session:
                self.logger.info(f"[{user_id}] brak sesji — parsowanie: '{text}'")
                intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())

                # czy wiadomość została zrozumiana
                if intent is None:
                    self.logger.info(f"[{user_id}] parser nie rozpoznał komendy")
                    self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["unrecognized_command"].format(text=text))
                    return

                params = {k: v for k, v in intent.params.items() if v is not None}
                intent_type = intent.type
                self.logger.info(f"[{user_id}] rozpoznano intent={intent_type}, params={params}")

                # Ustawienie wymaganych parametrów
                required_params = self._compute_required_params(intent_type, params, event_ts)
                self.logger.info(f"Ustalono wymagane parametry: {required_params}")

            # 2. sesja aktywna
            else:
                new_intent = prs.parse(text=text, reference_date=datetime.now(tz=PL_TZ).date())
                # user chce przerwać aktywną sesję
                if prs.parse_cancel(text):
                    del self.sessions[user_id]
                    self.logger.info(f"[{user_id}] user przerwał sesję {session.intent_type}")
                    self.slack_client.chat_postMessage(channel=channel_id, text="Jasne, anulowałem. 👍 Jakbyś jeszcze czegoś potrzebował, pisz śmiało.")
                    return

                # user zmienił zdanie i wpisał nową komendę zamiast odpowiedzi

                elif new_intent is not None and new_intent.type != session.intent_type:
                    self.logger.info(f"[{user_id}] nowa komenda w trakcie sesji ({session.intent_type} → {new_intent.type}) — porzucam sesję")
                    del self.sessions[user_id]
                    intent_type = new_intent.type
                    params = {k: v for k, v in new_intent.params.items() if v is not None}
                    required_params = self._compute_required_params(intent_type, params, event_ts)
                    session = None

                # oczekiwanie na potwierdzenie (np. "czy na pewno chcesz usunąć?")
                elif session.pending_confirmation:
                    continiue_to_params_check = False
                    self.logger.info(f"[{user_id}] pending_confirmation — odpowiedź: '{text}'")
                    if prs.parse_confirmation(text):
                        if session.intent_type == "delete_reservation":
                            self.logger.info(f"[{user_id}] potwierdzono usunięcie reservation_id={session.pending_confirmation['reservation_id']}")
                            self._delete_by_id(channel_id, user_id, session.pending_confirmation["reservation_id"], self.list_cache.get(user_id, {}))

                        elif session.intent_type == "reserve_spot":
                            if session.pending_confirmation.get("type") == "hours_change":
                                self.logger.info(f"[{user_id}] potwierdzono zamianę godzin — wykonuję rezerwację")
                                params = session.pending_confirmation["params"]
                                params["time_start"], params["time_end"] = params["time_end"], params["time_start"]
                                del self.sessions[user_id]
                                self._handle_reserve(channel_id=channel_id, user_metadata=user_metadata, params=params, user_id=user_id)
                                return

                            elif session.pending_confirmation.get("type") == "time_start_change_confirm":
                                self.logger.info(f"[{user_id}] potwierdzono zamianę time_start — wykonuję rezerwację")
                                params = session.pending_confirmation["params"]
                                del self.sessions[user_id]
                                self._handle_reserve(channel_id=channel_id, user_metadata=user_metadata, params=params, user_id=user_id)
                                return

                            elif session.pending_confirmation.get("type") == "overlap":
                                self.logger.info(f"[{user_id}] potwierdzono rezerwację mimo nakładających się — wykonuję")
                                del self.sessions[user_id]
                                self._handle_reserve(channel_id=channel_id, user_metadata=user_metadata, params=session.pending_confirmation["params"], user_id=user_id)
                                return

                            elif session.pending_confirmation.get("type") == "reserve_from_given_available":
                                self.logger.info(f"[{user_id}] potwierdzono rezerwację (from available) - sprawdzam w odpowiedzi type miejsca.")
                                required_params = session.required_params
                                params = session.collected_params
                                intent_type = session.intent_type
                                params[session.pending_param] = prs.parse_single(param=session.pending_param, text=text, reference_date=datetime.now(tz=PL_TZ).date())
                                continiue_to_params_check = True

                        elif session.intent_type == "show_available":
                            if session.pending_confirmation.get("type") == "hours_change":
                                self.logger.info(f"[{user_id}] potwierdzono zamianę godzin — wykonuję handle_show_available")
                                params = session.pending_confirmation["params"]
                                params["time_start"], params["time_end"] = params["time_end"], params["time_start"]
                                del self.sessions[user_id]
                                self._handle_show_awailable(channel_id=channel_id, user_id=user_id, params=params)
                                return

                    else:
                        if session.pending_confirmation.get("type") == "hours_change":
                            self.logger.info(f"[{user_id}] odrzucono zamianę godzin — anuluję rezerwację")
                            self.slack_client.chat_postMessage(channel=channel_id, text="Okej, anulowałem rezerwację. Jeśli chcesz, spróbuj jeszcze raz z innymi godzinami. 🅿️")
                        else:
                            self.logger.info(f"[{user_id}] anulowano usunięcie")
                            self.slack_client.chat_postMessage(channel=channel_id, text="W porządku, zostawiam wszystko tak, jak było. 👍")

                    del self.sessions[user_id]
                    self.logger.info(f"[{user_id}] sesja usunięta po potwierdzeniu")

                    if not continiue_to_params_check:
                        return

                else:
                    intent_type = session.intent_type
                    params = session.collected_params
                    required_params = session.required_params
                    self.logger.info(f"[{user_id}] aktywna sesja intent={intent_type}, pending={session.pending_param} — odpowiedź: '{text}'")
                    params[session.pending_param] = prs.parse_single(param=session.pending_param, text=text, reference_date=datetime.now(tz=PL_TZ).date())
                    self.logger.info(f"[{user_id}] uzupełniono '{session.pending_param}' = {params[session.pending_param]}")

            # sprawdź spójność — dopytaj o pierwszy brakujący param i zatrzymaj
            for req_param in required_params:
                param_value = params.get(req_param, (None, 0.0))[0]
                param_likelyhood = params.get(req_param, (None, 0.0))[1]

                if param_value is None or param_likelyhood < 0.6:
                    self.logger.info(f"[{user_id}] brakujący param '{req_param}' (value={param_value}, conf={param_likelyhood}) — tworzenie/aktualizacja sesji")

                    question = PARAM_QUESTIONS[intent_type][req_param]
                    if session and req_param == session.pending_param:
                        question = f"Nie zrozumiałem. 🤔 {question}"

                    self.sessions[user_id] = Session(intent_type=intent_type, collected_params=params, pending_param=req_param, required_params=required_params, created_at=datetime.now(tz=PL_TZ))
                    self.slack_client.chat_postMessage(channel=channel_id, text=question)
                    return

            self.logger.info(f"[{user_id}] wszystkie params OK — wykonuję akcję: {intent_type}")

            self.sessions.pop(user_id, None)

            # ujednolicenie parametrów do single value
            params = self._assemble_params(params=params)

            self._handle_action(intent_type=intent_type, params=params, channel_id=channel_id, user_id=user_id, user_metadata=user_metadata)
        except Exception as e:
            self.slack_client.chat_postMessage(
                channel=channel_id, text=f"😵 Ups, coś poszło nie tak po mojej stronie. Spróbuj jeszcze raz za chwilę — jeśli problem będzie się powtarzał, napisz `anuluj` i zacznij od nowa. Treść błędu: {e}"
            )
            self.logger.exception(f"[{user_id}] Błąd podczas przetwarzania wiadomości: {e}")

    def _compute_required_params(self, intent_type: str, params: dict, event_ts: str) -> list[str]:
        if intent_type == "delete_reservation":
            if params.get("reservation_id", (None, 0.0))[0] is not None:
                return ["reservation_id"]
            if params.get("date", (None, 0.0))[0] is not None or params.get("time_start", (None, 0.0))[0] is not None:
                return ["date", "time_start"]
            return []

        if intent_type == "show_available":
            # if params.get("date", (None, 0.0))[0] is None:
            # params["date"] = (self._resolve_date(event_ts), 1)
            # self.logger.info(f"Show Available: Zmieniono date z none na {params['date'][0]}")
            if params.get("duration", (None, 0.0))[0] is not None:
                return ["date", "time_start", "duration"]
            return ["date", "time_start", "time_end"]

        return REQUIRED_PARAMS[intent_type]

    def _handle_action(self, intent_type: str, params: dict, channel_id: str, user_id:str, user_metadata: dict):

        match intent_type:
            ### obsłuz wyświetlenie listy rezerwacji
            case "list_reservations":
                self._handle_list(channel_id=channel_id, user_id=user_id, user_name=user_metadata.get("user_name"))

            case "delete_reservation":
                self._handle_delete(channel_id=channel_id, user_id=user_id, params=params, user_name=user_metadata.get("user_name"))

            case "reserve_spot":
                self._handle_reserve(channel_id=channel_id, user_metadata=user_metadata, params=params, user_id=user_id)

            case "show_available":
                self._handle_show_awailable(channel_id=channel_id, user_id=user_id, params=params)

    def _handle_show_awailable(self, channel_id: str, user_id: str, params: dict) -> None:
        user_tz = self._get_user_tz(user_id=user_id)

        duration = params.get("duration")
        date = datetime.strptime(params.get("date"), "%Y-%m-%d").date()
        time_start = datetime.strptime(params.get("time_start"), "%H:%M").time().replace(tzinfo=user_tz)
        time_end = datetime.strptime(params.get("time_end"), "%H:%M").time().replace(tzinfo=user_tz) if params.get("time_end") else None

        # sprawdź czy jest duration
        if duration:
            time_end = (datetime.combine(date, time_start) + timedelta(minutes=duration)).time()
            params["time_end"] = time_end.strftime("%H:%M")

        if time_start > time_end:
            self.logger.info(f"[{user_id}] godziny na odwrót ({time_start} > {time_end}) — pytam o zamianę")
            self.sessions[user_id] = Session(
                intent_type="show_available",
                collected_params={},
                pending_param=None,
                required_params=[],
                pending_confirmation={"type": "hours_change", "params": params},
                created_at=datetime.now(tz=PL_TZ),
            )
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=(
                    f"🤔 Chyba zamieniły Ci się godziny — *{time_start.strftime('%H:%M')}* jest później niż *{time_end.strftime('%H:%M')}*.\n"
                    f"Mam pokazać wolne miejsca od *{time_end.strftime('%H:%M')}* do *{time_start.strftime('%H:%M')}*? (tak/nie)"
                ),
            )
            return

        time_correctness = self.reservation_service.validate_parking_hours(start=time_start, end=time_end)
        if not time_correctness["time_start"] or not time_correctness["time_end"]:
            ph_start = PARKING_RESERVATION_AVAILABLE_HOURS["hour_start"]
            ph_end = PARKING_RESERVATION_AVAILABLE_HOURS["hour_end"]
            adjustments = []
            if not time_correctness["time_start"] and not time_correctness["time_end"]:
                time_start, time_end = ph_start, ph_end
                adjustments.append(f"Sprawdzam dostępność w pełnych godzinach pracy parkingu (*{ph_start.strftime('%H:%M')}–{ph_end.strftime('%H:%M')}*).")
            elif not time_correctness["time_start"]:
                time_start = ph_start
                adjustments.append(f"Godzina rozpoczęcia jest przed otwarciem — sprawdzam od *{ph_start.strftime('%H:%M')}*.")
            else:
                time_end = ph_end
                adjustments.append(f"Godzina zakończenia przekracza zamknięcie — sprawdzam do *{ph_end.strftime('%H:%M')}*.")
            self.slack_client.chat_postMessage(channel=channel_id, text="🕐 " + adjustments[0])

        try:
            spots = self.reservation_service.list_available_spots_per_type(user_id=user_id, date=date, time_start=time_start, time_end=time_end)
        except SpotNotFoundException:
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=f"😕 Przykro mi, nie znalazłem żadnych wolnych miejsc w dniu *{date.strftime('%d.%m.%Y')}* w godzinach *{time_start.strftime('%H:%M')}–{time_end.strftime('%H:%M')}*.",
            )
            return

        lines = [f"🅿️ *Znalazłem wolne miejsca {date.strftime('%d.%m.%Y')} {time_start.strftime('%H:%M')}–{time_end.strftime('%H:%M')}:*\n"]
        for i, type in enumerate(spots["type"]):
            size_icon = {"Compact": "🔹", "Standard": "🔷", "Accessible": "♿"}.get(type, "🚗")
            lines.append(f"{size_icon} Miejsce *{type}* — wolnych: *{spots['count'][i]}*")

        # utwórz sesję dla przypadku, jeśli user będzie chciał zarezerwować miejsce w podanych godzinach
        self.sessions[user_id] = Session(
            intent_type="reserve_spot",
            collected_params=params,
            pending_param="size",
            pending_confirmation={"type": "reserve_from_given_available"},
            required_params=["size"],
            created_at=datetime.now(tz=PL_TZ),
        )

        lines.append("\nChcesz, żebym któreś dla Ciebie zarezerwował? 🙂")

        self.slack_client.chat_postMessage(channel=channel_id, text="\n".join(lines))

    def _handle_list(self, channel_id: str, user_id: str, user_name: str | None = None) -> None:
        self.logger.info(f"[{user_id}] pobieranie listy rezerwacji")
        try:
            events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
        except PermissionError:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_error"])
            return

        if not events:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["no_reservation"])
            return

        # utwórz instancje cachu dla listy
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
        self.slack_client.chat_postMessage(channel=channel_id, text=f"🅿️ *Proszę bardzo, oto Twoje nadchodzące rezerwacje:*\n```{table}```")

    def _handle_reserve(self, channel_id: str, user_metadata: dict, params: dict, user_id: str) -> None:
        self.logger.info(f"[{user_id}] rezerwacja miejsca, params={params}")
        date = params.get("date")

        user_tz = self._get_user_tz(user_id)
        time_start = datetime.strptime(f"{date} {params.get('time_start')}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)
        time_end = datetime.strptime(f"{date} {params.get('time_end')}", "%Y-%m-%d %H:%M").replace(tzinfo=user_tz)

        if time_start > time_end:
            ts_str = time_start.strftime("%H:%M")
            te_str = time_end.strftime("%H:%M")
            self.logger.info(f"[{user_id}] godziny na odwrót ({ts_str} > {te_str}) — pytam o zamianę")
            self.sessions[user_id] = Session(
                intent_type="reserve_spot",
                collected_params={},
                pending_param=None,
                required_params=[],
                pending_confirmation={"type": "hours_change", "params": params},
                created_at=datetime.now(tz=PL_TZ),
            )
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=f"🤔 Chyba zamieniły Ci się godziny — *{ts_str}* jest później niż *{te_str}*.\nMam zarezerwować od *{te_str}* do *{ts_str}*? (tak/nie)",
            )
            return

        duration = time_end - time_start

        if duration < timedelta(minutes=15):
            self.logger.info(f"[{user_id}] rezerwacja za krótka: {duration}")
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=f"⏱️ Mogę rezerwować na minimum *15 minut*, a Twoja rezerwacja trwałaby tylko {int(duration.total_seconds() // 60)} min. Podaj mi proszę trochę dłuższy przedział. 🙂",
            )
            return

        # sprawdź czy user ma juz w tych godzinach zarezerwowane miejsce (chyba że już potwierdził)
        if not params.get("overlap_confirmed"):
            previous_active_reservations = self.reservation_service.get_user_overlapping_reservations(user_id=user_id, start_time=time_start, end_time=time_end)

            if len(previous_active_reservations) > 0:
                self.logger.info(f"[{user_id}] {len(previous_active_reservations)} nakładających się rezerwacji — pytam o potwierdzenie")

                lines = ["⚠️ *W tych godzinach masz już rezerwację:*\n"]
                for ev in previous_active_reservations:
                    ev_start = datetime.fromisoformat(ev["start"]["dateTime"])
                    ev_end = datetime.fromisoformat(ev["end"]["dateTime"])
                    spot = ev.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
                    lines.append(f"📅 {ev_start.strftime('%A %d.%m').capitalize()}  🕐 {ev_start.strftime('%H:%M')}–{ev_end.strftime('%H:%M')}  🚗 Miejsce *{spot}*")
                lines.append("\nCzy mimo to mam zarezerwować kolejne miejsce? (tak/nie)")

        # odrzuć rezerwację która już by się skończyła (start w przeszłości jest OK dopóki end jest w przyszłości)
        if time_end <= datetime.now(tz=PL_TZ):
            self.logger.info(f"[{user_id}] rezerwacja w przeszłości: {time_start} – {time_end}")
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text="⏪ Ten termin już minął, a niestety nie umiem rezerwować w przeszłości. 🙂 Podaj mi proszę jakiś przyszły termin.",
            )
            return
        elif time_start < datetime.now(tz=PL_TZ) and not params.get("start_adjusted_to_now"):
            self.logger.info(f"[{user_id}] time_start w przeszłości: {time_start}")

            time_start = datetime.now(tz=PL_TZ)
            params["time_start"] = time_start.strftime("%H:%M")
            params["date"] = time_start.strftime("%Y-%m-%d")
            params["start_adjusted_to_now"] = True
            self.sessions[user_id] = Session(
                intent_type="reserve_spot",
                collected_params={},
                pending_param=None,
                required_params=[],
                pending_confirmation={"type": "time_start_change_confirm", "params": params},
                created_at=datetime.now(tz=PL_TZ),
            )
            self.slack_client.chat_postMessage(channel=channel_id, text="🕐 Podana godzina rozpoczęcia już minęła — mam zarezerwować od teraz? (tak/nie)")
            return

        # sprawdź czy miejsce jest w godzinach pracy parkingu (zawsze w PL_TZ bo parking jest w Polsce)
        start_pl = time_start.astimezone(PL_TZ).time().replace(tzinfo=None)
        end_pl = time_end.astimezone(PL_TZ).time().replace(tzinfo=None)
        parking_start = PARKING_RESERVATION_AVAILABLE_HOURS["hour_start"].replace(tzinfo=None)
        parking_end = PARKING_RESERVATION_AVAILABLE_HOURS["hour_end"].replace(tzinfo=None)
        if start_pl < parking_start or end_pl > parking_end:
            self.logger.info(f"[{user_id}] rezerwacja w godzinach poza okresem pracy parkingu: {time_start} – {time_end}")
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=(
                    f"🕐 Parking działa w godzinach *{PARKING_RESERVATION_AVAILABLE_HOURS['hour_start'].strftime('%H:%M')}"
                    f"–{PARKING_RESERVATION_AVAILABLE_HOURS['hour_end'].strftime('%H:%M')}* — podaj mi proszę godziny w tym przedziale. 🙂"
                ),
            )
            return

        # sprawdź czy user ma juz w tych godzinach zarezerwowane miejsce (chyba że już potwierdził)
        if not params.get("overlap_confirmed"):
            previous_active_reservations = self.reservation_service.get_user_overlapping_reservations(user_id=user_id, start_time=time_start, end_time=time_end)

            if len(previous_active_reservations) > 0:
                self.logger.info(f"[{user_id}] {len(previous_active_reservations)} nakładających się rezerwacji — pytam o potwierdzenie")

                lines = ["⚠️ *W tych godzinach masz już rezerwację:*\n"]
                for ev in previous_active_reservations:
                    ev_start = datetime.fromisoformat(ev["start"]["dateTime"])
                    ev_end = datetime.fromisoformat(ev["end"]["dateTime"])
                    spot = ev.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
                    lines.append(f"📅 {ev_start.strftime('%A %d.%m').capitalize()}  🕐 {ev_start.strftime('%H:%M')}–{ev_end.strftime('%H:%M')}  🚗 Miejsce *{spot}*")
                lines.append("\nCzy mimo to mam zarezerwować kolejne miejsce? (tak/nie)")

                self.sessions[user_id] = Session(
                    intent_type="reserve_spot",
                    collected_params={},
                    pending_param=None,
                    required_params=[],
                    pending_confirmation={"type": "overlap", "params": {**params, "overlap_confirmed": True}},
                    created_at=datetime.now(tz=PL_TZ),
                )
                self.slack_client.chat_postMessage(channel=channel_id, text="\n".join(lines))
                return



        # preferencja rozmiaru miejsca (opcjonalna) — "any"/None/nieznana wartość = dowolne miejsce
        spot_type = SIZE_TO_SPOT_TYPE.get(params.get("size"))

        try:
            event = self.reservation_service.create_reservation(
                user_id=user_id, start=time_start, end=time_end, attendees=(user_metadata["user_name"], user_metadata["user_email"]), spot_type=spot_type
            )
        except SpotNotFoundException:
            if spot_type:
                self.slack_client.chat_postMessage(channel=channel_id, text=f"😕 Przykro mi, nie znalazłem żadnego wolnego miejsca *{SPOT_TYPE_PL[spot_type]}* w tym terminie.")
            else:
                self.slack_client.chat_postMessage(channel=channel_id, text="😕 Przykro mi, nie znalazłem żadnego wolnego miejsca w tym terminie.")
            return
        except OccupiedSpotException:
            self.slack_client.chat_postMessage(channel=channel_id, text="😕 Ojej — ktoś dosłownie przed chwilą zajął ostatnie miejsce. Spróbuj proszę jeszcze raz za moment.")
            return
        except PermissionError:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_error"])
            return

        if not event:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["create_reservation_error"])
            return

        spot = event.get("extendedProperties", {}).get("private", {}).get("spot_id", "?")
        day = time_start.strftime("%A %d.%m").capitalize()
        self.slack_client.chat_postMessage(
            channel=channel_id,
            text=f"✅ *Gotowe, zarezerwowałem Ci miejsce!*\n\n📅 {day}\n🕐 {time_start.strftime('%H:%M')} – {time_end.strftime('%H:%M')}\n🚗 Miejsce *{spot}*\n\nMiłego parkowania! 🚙",
        )

    def _handle_delete(self, channel_id: str, user_id: str, params: dict, user_name: str | None = None) -> None:
        self.logger.info(f"[{user_id}] usuwanie rezerwacji, params={params}")
        idx = params.get("reservation_id")
        if idx is not None:
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = None
        user_list_cache = self.list_cache.get(user_id, {})

        if idx is not None and not params.get("time_start") and not params.get("date"):
            if not user_list_cache:
                try:
                    events = self.reservation_service.get_upcoming_reservations(user_id=user_id, user_name=user_name)
                except PermissionError:
                    self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_error"])
                    return
                user_list_cache = {}
                for i, ev in enumerate(events, 1):
                    start_raw = ev["start"].get("dateTime", ev["start"].get("date"))
                    end_raw = ev["end"].get("dateTime")
                    dt = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
                    dt_end = datetime.fromisoformat(end_raw.replace("Z", "+00:00"))
                    user_list_cache[i] = {
                        "id": ev["id"],
                        "day": dt.strftime("%A %d.%m").capitalize(),
                        "time_start": dt.strftime("%H:%M"),
                        "time_end": dt_end.strftime("%H:%M"),
                        "spot": ev.get("extendedProperties", {}).get("private", {}).get("spot_id", "?"),
                    }
                self.list_cache[user_id] = user_list_cache

            cached = user_list_cache.get(idx)
            if not cached:
                self.slack_client.chat_postMessage(channel=channel_id, text=f"🤔 Hmm, nie znalazłem rezerwacji nr {idx}. Wpisz `lista`, a pokażę Ci aktualne numery.")
                return

            self._delete_by_id(channel_id, user_id, cached["id"], user_list_cache)
        else:
            time_start = params.get("time_start")
            date_start = params.get("date")

            # brak jakichkolwiek parametrów — pokaż listę i zapytaj którą usunąc
            if not date_start or not time_start:
                self.logger.info(f"[{user_id}] usuń bez parametrów — pokazuję listę i pytam o numer")
                self._handle_list(channel_id=channel_id, user_id=user_id, user_name=user_name)

                if not self.list_cache.get(user_id):
                    return  # brak rezerwacji — _handle_list juz poinformował

                self.sessions[user_id] = Session(
                    intent_type="delete_reservation", collected_params={}, pending_param="reservation_id", required_params=["reservation_id"], created_at=datetime.now(tz=PL_TZ)
                )
                self.slack_client.chat_postMessage(channel=channel_id, text="Którą rezerwację mam usunąć? Podaj mi proszę numer z listy. 🙂")
                return

            # obsługa usuwanie po dacie i czasie startu
            datetime_start = datetime.strptime(f"{date_start} {time_start}", "%Y-%m-%d %H:%M")
            self._delete_by_datetime_start(channel_id=channel_id, user_id=user_id, datetime_start=datetime_start, user_list_cache=user_list_cache, user_name=user_name)

    def _delete_by_datetime_start(self, channel_id: str, user_id: str, datetime_start: datetime, user_list_cache: dict, user_name: str | None = None) -> None:
        try:
            event = self.reservation_service.find_nearest_reservation(user_id=user_id, datetime_start=datetime_start, user_name=user_name)
        except PermissionError:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_error"])
            return

        if not event:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["reservation_not_found_by_datetime"])
            return

        reservation_id = event["id"]

        # dopisz event do cache jeśli go tam nie ma, żeby potwierdzenie miało dane (data, godziny, miejsce)
        if not any(v["id"] == reservation_id for v in user_list_cache.values()):
            dt = datetime.fromisoformat(event["start"]["dateTime"].replace("Z", "+00:00"))
            dt_end = datetime.fromisoformat(event["end"]["dateTime"].replace("Z", "+00:00"))
            new_idx = max(user_list_cache.keys(), default=0) + 1
            user_list_cache[new_idx] = {
                "id": reservation_id,
                "day": dt.strftime("%A %d.%m").capitalize(),
                "time_start": dt.strftime("%H:%M"),
                "time_end": dt_end.strftime("%H:%M"),
                "spot": event.get("extendedProperties", {}).get("private", {}).get("spot_id", "?"),
            }
            self.list_cache[user_id] = user_list_cache

        self._delete_by_id(channel_id, user_id, reservation_id, user_list_cache)

    def _delete_by_id(self, channel_id: str, user_id: str, reservation_id: str, user_list_cache: dict) -> None:
        self.logger.info(f"[{user_id}] _delete_by_id reservation_id={reservation_id}")
        ev_data = next((v for v in user_list_cache.values() if v["id"] == reservation_id), {})

        if not self.sessions.get(user_id) or not self.sessions[user_id].pending_confirmation:
            self.logger.info(f"[{user_id}] brak pending_confirmation — tworzę sesję i pytam o potwierdzenie usunięcia {reservation_id}")
            self.sessions[user_id] = Session(
                intent_type="delete_reservation",
                collected_params={},
                pending_param=None,
                required_params=[],
                pending_confirmation={"reservation_id": reservation_id},
                created_at=datetime.now(tz=PL_TZ),
            )
            details = f"📅 {ev_data.get('day', '?')}  🕐 {ev_data.get('time_start', '?')}–{ev_data.get('time_end', '?')}  🚗 Miejsce *{ev_data.get('spot', '?')}*"
            self.slack_client.chat_postMessage(channel=channel_id, text=f"Tak dla pewności — na pewno mam usunąć tę rezerwację? (tak/nie)\n\n{details}")
            return

        self.logger.info(f"[{user_id}] potwierdzenie aktywne — usuwam event {reservation_id} z kalendarza")
        try:
            deleted = self.reservation_service.cancel_reservation(user_id=user_id, event_id=reservation_id)
        except PermissionError:
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["auth_error"])
            return

        if deleted:
            self.logger.info(f"[{user_id}] usunięto event {reservation_id}, aktualizuję list_cache")
            self.slack_client.chat_postMessage(
                channel=channel_id,
                text=(
                    f"🗑️ *Zrobione — usunąłem rezerwację.*\n\n"
                    f"📅 {ev_data.get('day', '?')}  🕐 {ev_data.get('time_start', '?')}–{ev_data.get('time_end', '?')}  🚗 Miejsce *{ev_data.get('spot', '?')}*"
                ),
            )
            self.list_cache[user_id] = {k: v for k, v in user_list_cache.items() if v["id"] != reservation_id}
        else:
            self.logger.warning(f"[{user_id}] nie udało się usunąć eventu {reservation_id}")
            self.slack_client.chat_postMessage(channel=channel_id, text=VOCABULARY["reservation_deleting_error"])

    def handle_error(self, error):
        self.logger.error(f"Error handling Slack event: {error}")

    def _get_user_tz(self, user_id: str) -> ZoneInfo:
        if user_id not in self._tz_cache:
            try:
                tz_str = self.slack_client.users_info(user=user_id)["user"].get("tz", "Europe/Warsaw")
                self._tz_cache[user_id] = ZoneInfo(tz_str)
            except (ZoneInfoNotFoundError, Exception):
                self._tz_cache[user_id] = PL_TZ
        return self._tz_cache[user_id]

    @staticmethod
    def _format_day(dt: datetime) -> str:
        if dt.tzinfo is not None:
            dt = dt.astimezone(PL_TZ)
        day = dt.strftime("%A %d.%m").capitalize()
        today = datetime.now(tz=PL_TZ).date()
        if dt.date() == today:
            day += " (TODAY)"
        elif dt.date() == today + timedelta(days=1):
            day += " (TOMORROW)"
        return day

    @staticmethod
    def _resolve_date(msg_dt: str) -> date:
        msg_dt = datetime.fromtimestamp(timestamp=float(msg_dt), tz=PL_TZ).time()

        if msg_dt > PARKING_RESERVATION_AVAILABLE_HOURS["hour_end"]:
            return datetime.now(tz=PL_TZ).date() + timedelta(days=1)
        else:
            return datetime.now(tz=PL_TZ).date()

    @staticmethod
    def _assemble_params(params: dict) -> dict:
        for k, v in params.items():
            if isinstance(v, tuple):
                value, confidence = v
                params[k] = value if confidence >= CONFIDENCE_THRESHOLD else None
        return params