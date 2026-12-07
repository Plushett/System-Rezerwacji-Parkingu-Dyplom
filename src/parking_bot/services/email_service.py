import logging
import os
import smtplib
from email.message import EmailMessage
from urllib.request import urlopen


# Obsługa e-maili została opracowana z pomocą narzędzi AI.
def _send_email(
    to_email: str,
    subject: str,
    body: str,
    logger: logging.Logger | None,
    attachment_url: str | None = None,
    attachment_name: str | None = None,
) -> bool:
    sender_email = os.getenv("PWR_EMAIL")
    sender_password = os.getenv("PWR_EMAIL_APP_PASSWORD")
    if not sender_email or not sender_password:
        if logger:
            logger.error("Email not sent: PWR_EMAIL and PWR_EMAIL_APP_PASSWORD must be configured.")
        return False

    message = EmailMessage()
    message["From"] = sender_email
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)

    try:
        if attachment_url:
            with urlopen(attachment_url, timeout=10) as response:
                attachment_data = response.read()
            if not attachment_data.startswith(b"\x89PNG\r\n\x1a\n"):
                if logger:
                    logger.error("Email not sent: parking map is not a valid PNG.")
                return False
            message.add_attachment(
                attachment_data,
                maintype="image",
                subtype="png",
                filename=attachment_name or "parking-map.png",
            )

        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
            server.login(sender_email, sender_password)
            server.send_message(message)
    except (OSError, smtplib.SMTPException):
        if logger:
            logger.exception("Could not send email to %s.", to_email)
        return False

    return True


def send_reservation_email(
    to_email: str,
    spot: str,
    parking_name: str,
    day: str,
    time_start: str,
    time_end: str,
    guest_name: str | None = None,
    logger: logging.Logger | None = None,
    attachment_url: str | None = None,
    attachment_name: str | None = None,
) -> bool:
    body = (
        "Cześć!\n\n"
        "Potwierdzamy rezerwację miejsca parkingowego na Politechnice Wrocławskiej.\n\n"
    )
    if guest_name:
        body += f"Rezerwacja dla gościa: {guest_name}\n"
    body += (
        f"Data: {day}\n"
        f"Godziny: {time_start} – {time_end}\n"
        f"Parking: {parking_name}\n"
        f"Miejsce: {spot}\n\n"
        "Dziękujemy za korzystanie z systemu rezerwacji."
    )
    return _send_email(
        to_email,
        "Potwierdzenie rezerwacji miejsca parkingowego - PWr",
        body,
        logger,
        attachment_url=attachment_url,
        attachment_name=attachment_name,
    )


def send_reservation_reminder(
    to_email: str,
    spot: str,
    parking_name: str,
    day: str,
    time_start: str,
    time_end: str,
    guest_name: str | None = None,
    logger: logging.Logger | None = None,
) -> bool:
    body = (
        "Cześć!\n\n"
        "Przypominamy o nadchodzącej rezerwacji miejsca parkingowego "
        "na Politechnice Wrocławskiej.\n\n"
    )
    if guest_name:
        body += f"Rezerwacja dla gościa: {guest_name}\n"
    body += (
        f"Data: {day}\n"
        f"Godziny: {time_start} – {time_end}\n"
        f"Parking: {parking_name}\n"
        f"Miejsce: {spot}\n\n"
        "Do zobaczenia!"
    )
    return _send_email(
        to_email,
        "Przypomnienie o rezerwacji parkingu - PWr",
        body,
        logger,
    )


def send_reservation_cancellation_email(
    to_email: str,
    spot: str,
    parking_name: str,
    day: str,
    time_start: str,
    time_end: str,
    guest_name: str | None = None,
    logger: logging.Logger | None = None,
) -> bool:
    body = (
        "Cześć!\n\n"
        "Informujemy, że Twoja rezerwacja miejsca parkingowego "
        "na Politechnice Wrocławskiej została anulowana.\n\n"
    )
    if guest_name:
        body += f"Rezerwacja dla gościa: {guest_name}\n"
    body += (
        f"Data: {day}\n"
        f"Godziny: {time_start} – {time_end}\n"
        f"Parking: {parking_name}\n"
        f"Miejsce: {spot}\n\n"
        "Dziękujemy za korzystanie z systemu rezerwacji."
    )
    return _send_email(
        to_email,
        "Anulowanie rezerwacji miejsca parkingowego - PWr",
        body,
        logger,
    )
