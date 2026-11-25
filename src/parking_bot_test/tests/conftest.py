"""Wspólne fixtury i raport śledzenia wymagań.

Dostosowanie do projektu: jeśli struktura katalogów jest inna niż  <root>/src/{bot,services,...}
oraz <root>/prediction, zmień ścieżki w sekcji PATHS.
"""
import asyncio
import csv
import logging
import os
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

# ---------------------------------------------------------------- PATHS
ROOT = Path(__file__).resolve().parents[2]      # = src/
CODE_ROOT = ROOT / "parking_bot"                # tu leżą bot/, services/, language_processing/, config/
for p in (CODE_ROOT, ROOT):                     # ROOT (src) potrzebny dla prediction/
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
sys.path.insert(0, str(Path(__file__).parent))

try:  # w środowisku bez zainstalowanego `supabase` wystarczy atrapa typu Client
    import supabase  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    stub = types.ModuleType("supabase")
    stub.Client = type("Client", (), {})
    stub.create_client = lambda *a, **k: None
    sys.modules["supabase"] = stub

from fakes import FakeSupabase  # noqa: E402
from helpers import PL  # noqa: E402

from bot.teams_handler import TeamsMessageHandler  # noqa: E402
from services.auth_service import AuthService  # noqa: E402
from services.reservation_service import ReservationService  # noqa: E402
import services.reservation_service as reservation_module  # noqa: E402
import bot.teams_handler as handler_module  # noqa: E402

REPORT_DIR = Path(__file__).parent / "reports"


# ---------------------------------------------------------------- fixtury bazowe
@pytest.fixture
def logger():
    return logging.getLogger("tests")


@pytest.fixture
def db():
    return FakeSupabase(spots_per_parking=3)


@pytest.fixture
def svc(db, logger):
    return ReservationService(db, logger)


@pytest.fixture
def auth(db, logger):
    return AuthService(db, logger)


class FrozenClock:
    """Zamraża datetime.now() w module reservation_service (3-godzinne reguły)."""

    def __init__(self, monkeypatch, now: datetime):
        self.now = now
        clock = self

        class _DT(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.now.astimezone(tz) if tz else clock.now.replace(tzinfo=None)

        monkeypatch.setattr(reservation_module, "datetime", _DT)

    def set(self, now):
        self.now = now


@pytest.fixture
def clock(monkeypatch):
    """Domyślnie wtorek 1.12.2026 08:00 (Warszawa)."""
    return FrozenClock(monkeypatch, datetime(2026, 12, 1, 8, 0, tzinfo=PL))


# ---------------------------------------------------------------- bot
class FakePredictor:
    def __init__(self):
        self.value, self.error, self.calls = 0.5, None, []

    def predict_occupancy(self, target_date, is_event=False):
        self.calls.append((target_date, is_event))
        if self.error:
            raise self.error
        return self.value


class Outbox:
    def __init__(self):
        self.confirmations, self.cancellations, self.fail = [], [], False


@pytest.fixture
def outbox(monkeypatch):
    box = Outbox()

    def confirm(**kw):
        box.confirmations.append(kw)
        return not box.fail

    def cancel(**kw):
        box.cancellations.append(kw)
        return not box.fail

    monkeypatch.setattr(handler_module, "send_reservation_email", confirm)
    monkeypatch.setattr(handler_module, "send_reservation_cancellation_email", cancel)
    return box


@pytest.fixture
def predictor(monkeypatch):
    fake = FakePredictor()
    monkeypatch.setattr(handler_module, "ParkingPredictor", lambda: fake)
    return fake


@pytest.fixture
def handler(db, svc, auth, logger, predictor, outbox):
    return TeamsMessageHandler(svc, auth, logger)


def render(item) -> str:
    if isinstance(item, str):
        return item
    if getattr(item, "attachments", None):
        return "[załącznik: " + ", ".join(a.name or "" for a in item.attachments) + "]"
    return str(getattr(item, "text", item))


class Chat:
    """Symulacja rozmowy jednego użytkownika (zamiast Bot Framework Emulator)."""

    def __init__(self, handler, user_id="u1", name="Jan Kowalski", email=None):
        self.handler, self.user_id, self.name, self.email = handler, user_id, name, email
        self.last_raw: list = []

    def say(self, text: str) -> str:
        sent: list = []

        async def send_activity(activity):
            sent.append(activity)

        activity = SimpleNamespace(
            text=text,
            timestamp=datetime.now(timezone.utc),
            from_property=SimpleNamespace(id=self.user_id, name=self.name, role="user", email=self.email),
        )
        ctx = SimpleNamespace(activity=activity, send_activity=send_activity)
        asyncio.run(self.handler.handle_message(ctx, {}))
        self.last_raw = sent
        return "\n".join(render(x) for x in sent)


@pytest.fixture
def make_chat(handler, db):
    """make_chat('u1', role='student') -> zarejestrowany użytkownik gotowy do rozmowy."""

    def factory(user_id="u1", role="student", email=None, name="Jan Kowalski", greeted=True, register=True):
        email = email or f"{user_id}@student.pwr.edu.pl"
        if register:
            db.add_user(user_id, email, name, role)
        if greeted:
            handler.greeted_users[user_id] = True
        return Chat(handler, user_id, name, email)

    return factory


@pytest.fixture
def chat(make_chat):
    return make_chat("u1")


# ---------------------------------------------------------------- śledzenie wymagań (5.3.1)
_results: dict[str, list] = {}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" or (rep.when == "setup" and rep.skipped):
        reqs = []
        for m in item.iter_markers("req"):
            reqs.extend(m.args)
        status = "xfail (znany błąd)" if hasattr(rep, "wasxfail") and rep.skipped else (
            "xpass" if hasattr(rep, "wasxfail") and rep.passed else rep.outcome)
        for r in reqs:
            _results.setdefault(r, []).append((item.nodeid.split("::", 1)[-1], status))


def pytest_sessionfinish(session, exitstatus):
    if not _results:
        return
    REPORT_DIR.mkdir(exist_ok=True)
    with open(REPORT_DIR / "traceability.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["wymaganie", "liczba_testow", "passed", "failed", "xfail_znany_blad", "testy"])
        for req in sorted(_results):
            rows = _results[req]
            cnt = lambda s: sum(1 for _, st in rows if st == s)
            w.writerow([req, len(rows), cnt("passed"), cnt("failed"), cnt("xfail (znany błąd)"),
                        " | ".join(n for n, _ in rows)])
