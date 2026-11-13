from io import BytesIO
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

SOURCE_DIR = Path(__file__).resolve().parents[2] / "parking_bot"
sys.path.insert(0, str(SOURCE_DIR))

from config.settings import get_config
from services.email_service import send_reservation_email, send_reservation_reminder
from services.reservation_reminder_service import ReservationReminderService
import services.email_service as email_service_module


class ReminderQuery:
    def __init__(self, database):
        self.database = database
        self.filters = []
        self.selected = None
        self.updated = None

    def select(self, columns):
        self.selected = columns
        return self

    def update(self, values):
        self.updated = values
        return self

    def eq(self, column, value):
        self.filters.append(("eq", column, value))
        return self

    def lt(self, column, value):
        self.filters.append(("lt", column, value))
        return self

    def gt(self, column, value):
        self.filters.append(("gt", column, value))
        return self

    def lte(self, column, value):
        self.filters.append(("lte", column, value))
        return self

    def execute(self):
        rows = [row for row in self.database.rows if self._matches(row)]
        if self.updated is not None:
            for row in rows:
                row.update(self.updated)
            return Mock(data=rows)
        return Mock(data=rows)

    def _matches(self, row):
        for operation, column, value in self.filters:
            actual = row.get(column)
            if operation == "eq" and actual != value:
                return False
            if operation in {"lt", "gt", "lte"}:
                actual_dt = datetime.fromisoformat(actual.replace("Z", "+00:00"))
                value_dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if operation == "lt" and not actual_dt < value_dt:
                    return False
                if operation == "gt" and not actual_dt > value_dt:
                    return False
                if operation == "lte" and not actual_dt <= value_dt:
                    return False
        return True


class ReminderDatabase:
    def __init__(self, rows):
        self.rows = rows

    def table(self, _table_name):
        return ReminderQuery(self)


def test_due_reminder_is_sent_and_not_sent_twice():
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    reservation = {
        "id": "reservation-1",
        "status": "active",
        "reminder_status": "pending",
        "reminder_claimed_at": None,
        "reminder_sent_at": None,
        "user_email": "user@example.com",
        "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=1)).isoformat(),
        "parking_name": "Parking PWr",
        "spot_id": "spot-1",
        "guest_name": "Jan Baryłka",
        "parking_spots": {"spot_id": "A1"},
    }
    database = ReminderDatabase([reservation])
    email_sender = Mock(return_value=True)
    service = ReservationReminderService(database, Mock(), email_sender)

    assert service.send_due_reminders() == 1

    assert reservation["reminder_status"] == "sent"
    assert reservation["reminder_sent_at"] is not None
    email_sender.assert_called_once()
    assert email_sender.call_args.kwargs["to_email"] == "user@example.com"
    assert email_sender.call_args.kwargs["spot"] == "A1"
    assert email_sender.call_args.kwargs["guest_name"] == "Jan Baryłka"

    assert service.send_due_reminders() == 0
    email_sender.assert_called_once()


def test_reminder_is_not_due_more_than_three_hours_before_start():
    start = datetime.now(timezone.utc) + timedelta(hours=3, minutes=30)
    reservation = {
        "id": "reservation-early",
        "status": "active",
        "reminder_status": "pending",
        "reminder_claimed_at": None,
        "reminder_sent_at": None,
        "user_email": "user@example.com",
        "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=1)).isoformat(),
        "parking_name": "Parking PWr",
        "spot_id": "A1",
        "parking_spots": None,
    }
    email_sender = Mock(return_value=True)
    service = ReservationReminderService(
        ReminderDatabase([reservation]),
        Mock(),
        email_sender,
    )

    assert service.send_due_reminders() == 0
    email_sender.assert_not_called()
    assert reservation["reminder_status"] == "pending"


def test_failed_reminder_send_returns_reservation_to_pending():
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    reservation = {
        "id": "reservation-2",
        "status": "active",
        "reminder_status": "pending",
        "reminder_claimed_at": None,
        "reminder_sent_at": None,
        "user_email": "user@example.com",
        "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=1)).isoformat(),
        "parking_name": "Parking PWr",
        "spot_id": "A1",
        "parking_spots": None,
    }
    email_sender = Mock(return_value=False)
    service = ReservationReminderService(
        ReminderDatabase([reservation]),
        Mock(),
        email_sender,
    )

    assert service.send_due_reminders() == 0

    assert reservation["reminder_status"] == "pending"
    assert reservation["reminder_claimed_at"] is None
    assert reservation["reminder_sent_at"] is None
    email_sender.assert_called_once()


def test_reminder_email_uses_pwr_gmail_smtp_configuration(monkeypatch):
    monkeypatch.setenv("PWR_EMAIL", "parking-bot@pwr.edu.pl")
    monkeypatch.setenv("PWR_EMAIL_APP_PASSWORD", "configured-app-password")
    smtp = Mock()
    smtp_context = Mock()
    smtp_context.__enter__ = Mock(return_value=smtp)
    smtp_context.__exit__ = Mock(return_value=False)
    smtp_client = Mock(return_value=smtp_context)
    monkeypatch.setattr(email_service_module.smtplib, "SMTP_SSL", smtp_client)

    assert send_reservation_reminder(
        to_email="user@student.pwr.edu.pl",
        spot="A1",
        parking_name="Parking PWr",
        day="03.11.2026",
        time_start="09:00",
        time_end="10:00",
    )

    smtp_client.assert_called_once_with("smtp.gmail.com", 465, timeout=20)
    smtp.login.assert_called_once_with(
        "parking-bot@pwr.edu.pl",
        "configured-app-password",
    )
    message = smtp.send_message.call_args.args[0]
    assert message["To"] == "user@student.pwr.edu.pl"
    assert "Przypomnienie" in message["Subject"]
    assert "03.11.2026" in message.get_content()


def test_guest_reservation_confirmation_email_includes_guest_name(monkeypatch):
    monkeypatch.setenv("PWR_EMAIL", "parking-bot@gmail.com")
    monkeypatch.setenv("PWR_EMAIL_APP_PASSWORD", "configured-app-password")
    smtp = Mock()
    smtp_context = Mock()
    smtp_context.__enter__ = Mock(return_value=smtp)
    smtp_context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(
        email_service_module.smtplib,
        "SMTP_SSL",
        Mock(return_value=smtp_context),
    )

    assert send_reservation_email(
        to_email="user@example.com",
        spot="A1",
        parking_name="Parking PWr",
        day="03.11.2026",
        time_start="09:00",
        time_end="10:00",
        guest_name="Jan Baryłka",
    )

    message = smtp.send_message.call_args.args[0]
    assert "Rezerwacja dla gościa: Jan Baryłka" in message.get_content()


def test_reservation_confirmation_attaches_parking_map_png(monkeypatch):
    monkeypatch.setenv("PWR_EMAIL", "parking-bot@gmail.com")
    monkeypatch.setenv("PWR_EMAIL_APP_PASSWORD", "configured-app-password")
    smtp = Mock()
    smtp_context = Mock()
    smtp_context.__enter__ = Mock(return_value=smtp)
    smtp_context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(
        email_service_module.smtplib,
        "SMTP_SSL",
        Mock(return_value=smtp_context),
    )
    map_data = b"\x89PNG\r\n\x1a\nparking map"
    opened_url = Mock(return_value=BytesIO(map_data))
    monkeypatch.setattr(email_service_module, "urlopen", opened_url)

    assert send_reservation_email(
        to_email="user@example.com",
        spot="A1",
        parking_name="Parking przy Polince",
        day="03.11.2026",
        time_start="09:00",
        time_end="10:00",
        attachment_url="https://example.com/Polinka.png",
        attachment_name="Polinka.png",
    )

    opened_url.assert_called_once_with("https://example.com/Polinka.png", timeout=10)
    message = smtp.send_message.call_args.args[0]
    attachment = next(message.iter_attachments())
    assert attachment.get_filename() == "Polinka.png"
    assert attachment.get_content_type() == "image/png"
    assert attachment.get_payload(decode=True) == map_data


def test_email_is_not_attempted_without_sender_credentials(monkeypatch):
    monkeypatch.delenv("PWR_EMAIL", raising=False)
    monkeypatch.delenv("PWR_EMAIL_APP_PASSWORD", raising=False)
    smtp_client = Mock()
    monkeypatch.setattr(email_service_module.smtplib, "SMTP_SSL", smtp_client)

    assert not send_reservation_reminder(
        to_email="user@example.com",
        spot="A1",
        parking_name="Parking PWr",
        day="03.11.2026",
        time_start="09:00",
        time_end="10:00",
        logger=Mock(),
    )

    smtp_client.assert_not_called()


def test_app_configuration_can_load_from_host_environment_without_dotenv_file(
    monkeypatch,
    tmp_path,
):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-key")

    config = get_config(tmp_path / "missing.env")

    assert config["SUPABASE_URL"] == "https://example.supabase.co"
    assert config["SUPABASE_KEY"] == "test-key"
