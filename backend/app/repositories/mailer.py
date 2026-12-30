"""Sends plain-text email."""

import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol


class MailUnavailable(Exception):
    """Carries only the kind of failure: a mail server's message can quote addresses."""


@dataclass(frozen=True)
class Email:
    to: str
    reply_to: str
    subject: str
    body: str


class Mailer(Protocol):
    def send(self, message: Email) -> None: ...


class SmtpMailer:
    """Without encryption or sign-in: enough for the local test inbox only."""

    def __init__(self, host: str | None, port: int, sender: str, *, timeout_seconds: float) -> None:
        self._host = host
        self._port = port
        self._sender = sender
        self._timeout = timeout_seconds

    def send(self, message: Email) -> None:
        if not self._host:
            raise MailUnavailable("No mail server is set")
        try:
            mail = EmailMessage()
            mail["From"] = self._sender
            mail["To"] = message.to
            mail["Reply-To"] = message.reply_to
            mail["Subject"] = message.subject
            mail.set_content(message.body)
            with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as server:
                server.send_message(mail)
        except (OSError, smtplib.SMTPException, ValueError) as error:
            raise MailUnavailable(type(error).__name__) from None
