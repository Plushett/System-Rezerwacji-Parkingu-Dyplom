"""Dodatkowe testy uzupełniające opisane wymagania rozdziału 5."""

import time
from datetime import date
from types import SimpleNamespace

import pytest
from cachetools import TTLCache

from language_processing import parser_mock as prs
from prediction.prediction_model import (
    ParkingPredictor,
    PredictionDateOutOfRangeError,
)


REF = date(2026, 11, 25)


# ---------------------------------------------------------------- 5.1: parser i stabilność
@pytest.mark.req("FR-04", "SYS-05", "NFR-07")
def test_parser_is_deterministic_over_repeated_calls():
    text = "zarezerwuj miejsce w sobotę 10:00-12:00 przy polince dla gościa Jan Nowak"
    baseline = prs.parse(text, REF)
    for _ in range(100):
        assert prs.parse(text, REF) == baseline


@pytest.mark.req("FR-04", "NFR-06")
def test_parser_response_stays_below_three_seconds():
    started = time.perf_counter()
    for i in range(100):
        prs.parse(
            f"zarezerwuj miejsce 2026-12-{15 + i % 10:02d} od 10 do 12",
            REF,
        )
    elapsed = time.perf_counter() - started
    assert elapsed < 3.0


@pytest.mark.req("FR-04")
@pytest.mark.parametrize(
    "text,expected",
    [
        ("usuń rezerwację i zasady", "delete_reservation"),
        ("edytuj rezerwację i pokaż zasady", "edit_reservation"),
        ("moje rezerwacje i prognoza na jutro", "list_reservations"),
    ],
)
def test_parser_intent_priority(text, expected):
    assert prs.parse(text, REF).type == expected


# ---------------------------------------------------------------- 5.1: dialog wieloetapowy
@pytest.mark.req("FR-06", "FR-19")
def test_pending_reservation_dialog_can_switch_to_new_intent(make_chat, db):
    chat = make_chat("switch-user")

    chat.say("zarezerwuj miejsce")
    out = chat.say("moje rezerwacje")

    assert "nadchodzących rezerwacji" in out
    assert db.reservations(user_id="switch-user") == []


def test_expired_dialog_session_is_removed(make_chat, handler):
    now = [0.0]
    handler.sessions = TTLCache(maxsize=1000, ttl=1000, timer=lambda: now[0])
    chat = make_chat("expired-user")

    chat.say("zarezerwuj miejsce")
    assert "expired-user" in handler.sessions

    now[0] = 1001
    assert "expired-user" not in handler.sessions
    assert "nadchodzących rezerwacji" in chat.say("moje rezerwacje")


# ---------------------------------------------------------------- 5.1: kontrakt predykcji
@pytest.mark.req("FR-21")
def test_prediction_contract_clamps_result_and_rejects_outside_calendar():
    predictor = ParkingPredictor()

    fake_model = type(
        "FakeModel",
        (),
        {
            "feature_names_in_": ["date"],
            "predict": lambda self, features: [-0.25],
        },
    )()
    predictor.model = fake_model

    import prediction.prediction_model as prediction_module

    original_build_features = prediction_module.build_features
    prediction_module.build_features = lambda row: row
    try:
        target = predictor.calendar_start
        low = predictor.predict_occupancy(target)
        assert 0.0 <= low <= 1.0
        assert low == 0.0

        predictor.model.predict = lambda features: [1.25]
        high = predictor.predict_occupancy(target)
        assert 0.0 <= high <= 1.0
        assert high == 1.0

        before = target.fromordinal(target.toordinal() - 1)
        with pytest.raises(PredictionDateOutOfRangeError):
            predictor.predict_occupancy(before)
    finally:
        prediction_module.build_features = original_build_features


# ---------------------------------------------------------------- 5.2: kontrola /api/messages z poprawną aktywnością
@pytest.mark.req("SYS-03")
def test_http_endpoint_accepts_valid_message_activity(db, svc, auth, logger, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from bot.teams_bot import TeamsBotApp

    app = FastAPI()
    teams_app = TeamsBotApp(svc, app, {}, auth, logger)

    async def process_activity(activity, auth_header, callback):
        sent = []

        async def send_activity(value):
            sent.append(value)

        turn_context = SimpleNamespace(
            activity=activity,
            send_activity=send_activity,
        )
        await callback(turn_context)
        return None

    monkeypatch.setattr(teams_app.adapter, "process_activity", process_activity)
    client = TestClient(app)

    body = {
        "type": "message",
        "text": "pomoc",
        "channelId": "msteams",
        "from": {
            "id": "endpoint-user",
            "name": "Test User",
            "role": "user",
            "email": "endpoint-user@student.pwr.edu.pl",
        },
        "recipient": {"id": "parking-bot", "name": "Parking Bot"},
        "conversation": {"id": "endpoint-conversation"},
        "serviceUrl": "https://smba.trafficmanager.net/teams/",
    }

    response = client.post(
        "/api/messages",
        json=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code in (200, 201)
