"""Endpoints that exist only with the fake mailbox, to play the other person."""
from datetime import timedelta

from fastapi import FastAPI
from pydantic import BaseModel


class Initial(BaseModel):
    recipient: str
    subject: str = "Hello"
    text: str = "My first note."
    age_hours: float = 0       # pretend it was sent this long ago, so a follow-up can be due now


class Inbound(BaseModel):
    sender: str
    subject: str = ""
    text: str = ""
    thread_id: str | None = None
    headers: dict[str, str] = {}


def mount(app: FastAPI, hf, mailbox_email: str) -> None:
    @app.post("/_fake/initial")
    def initial(body: Initial):
        m = hf.gmail.deliver(sender=mailbox_email, to=body.recipient, subject=body.subject, text=body.text,
                             at=hf.clock.now() - timedelta(hours=body.age_hours))
        return {"thread_id": m.thread_id, "initial_message_id": m.id}

    @app.post("/_fake/inbound")
    def inbound(body: Inbound):
        m = hf.gmail.deliver(to=mailbox_email, **body.model_dump())
        return {"message_id": m.id, "thread_id": m.thread_id}

    @app.get("/_fake/sent")
    def sent():
        return [{"id": m.id, "to": m.recipients, "thread_id": m.thread_id} for m in hf.gmail.accepted()]
