"""Klient HTTP parsera NLU wdrożonego jako Azure ML managed online endpoint.

Udostępnia ten sam interfejs co language_processing.parser (parse,
parse_single, parse_confirmation, parse_cancel), więc w bocie wystarczy
podmienić import:

    import language_processing.parser_api as prs

Format API (score.py na endpoincie, patrz ~/Downloads/parser/azure/):
  request:  {"mode": "parse" | "parse_single" | "confirmation" | "cancel",
             "text": "...", "param": ...?, "reference_date": "YYYY-MM-DD"?}
  response: parse        -> {"intent": {"type": ..., "params": {nazwa: {"value", "confidence"}}} | null}
            parse_single -> {"value": ..., "confidence": ...}
            confirmation -> {"confirmed": bool}
            cancel       -> {"cancel": bool}

Błędy sieci/API (ParserApiError) nie są tu łapane — propagują się do
wywołującego (TeamsMessageHandler.handle_message), którego zewnętrzny
except wyśle użytkownikowi komunikat o błędzie technicznym zamiast
mylącego "nie rozpoznałem komendy".
"""

import logging
import os
from datetime import date

import config.settings as conf
import requests
from dotenv import load_dotenv
from language_processing.intent_schema import Intent, ParamValue
from requests.adapters import HTTPAdapter, Retry

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 10

# Lokalnie zmienne siedzą w .env; w CI przychodzą prosto ze środowiska
# (GitHub Secrets), więc brak pliku nie jest błędem.
load_dotenv(conf.ENV_PATH)


class ParserApiError(Exception):
    """Błąd komunikacji z API parsera lub błąd zwrócony przez API."""


def _call_api(payload: dict) -> dict:
    """Wysyła żądanie do endpointu parsera i zwraca zdekodowany JSON.

    Raises:
        ParserApiError: gdy żądanie się nie powiedzie lub API zwróci błąd.
    """
    api_key = os.getenv("PARSER_API_KEY")
    endpoint = os.getenv("PARSER_HTTP_PROXY")
    if not api_key or not endpoint:
        raise ParserApiError("Brak konfiguracji parsera: ustaw PARSER_API_KEY i PARSER_HTTP_PROXY (w .env lub w środowisku).")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    try:
        s = requests.Session()
        retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
        s.mount("https://", HTTPAdapter(max_retries=retries))
        response = s.post(
            endpoint,
            json=payload,
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        result = response.json()
    except requests.RequestException as e:
        raise ParserApiError(f"Błąd połączenia z API parsera: {e}") from e
    except ValueError as e:
        raise ParserApiError(f"Nieprawidłowa odpowiedź API parsera (nie-JSON): {e}") from e

    if isinstance(result, dict) and "error" in result:
        raise ParserApiError(f"API parsera zwróciło błąd: {result['error']}")
    return result


def _build_payload(mode: str, text: str, reference_date: date | None = None, **extra) -> dict:
    payload = {"mode": mode, "text": text, **extra}
    if reference_date is not None:
        payload["reference_date"] = reference_date.isoformat()
    return payload


def _deserialize_params(params: dict) -> dict[str, ParamValue]:
    result = {}
    for name, entry in params.items():
        value = entry.get("value")
        if value == "None":
            value = None
        result[name] = (value, entry.get("confidence", 0.0))
    return result


def parse(text: str, reference_date: date | None = None) -> Intent | None:
    """Rozpoznaje intencję w tekście. Zwraca None gdy parser jej nie rozpoznał.

    Raises:
        ParserApiError: gdy API parsera jest niedostępne lub źle skonfigurowane.
    """
    result = _call_api(_build_payload("parse", text, reference_date))

    intent = result.get("intent")
    if intent is None:
        return None
    return Intent(type=intent["type"], params=_deserialize_params(intent.get("params", {})))


def parse_single(param: str, text: str, reference_date: date | None = None) -> ParamValue:
    """Wyciąga pojedynczy parametr (np. 'date', 'time_start') z tekstu."""
    result = _call_api(_build_payload("parse_single", text, reference_date, param=param))
    value = result.get("value")
    if value == "None":
        value = None
    return (value, result.get("confidence", 0.0))


def parse_confirmation(text: str) -> bool:
    result = _call_api(_build_payload("confirmation", text))
    return result.get("confirmed", False)


def parse_cancel(text: str) -> bool:
    result = _call_api(_build_payload("cancel", text))
    return result.get("cancel", False)