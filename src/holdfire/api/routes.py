"""FastAPI endpoints (specification section C)."""
import hashlib
import json
import uuid
from datetime import timedelta

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..domain.errors import ApiError, NotFoundError
from ..gmail import port
from ..observability import log
from ..policy.classify import address

HEARTBEAT_STALE = timedelta(seconds=90)


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_no: int = Field(ge=1, le=2)
    delay_hours: int = Field(ge=0, le=24 * 365)
    body: str = Field(min_length=1, max_length=20000)


class CreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_email: str = Field(max_length=254)
    thread_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")
    initial_message_id: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")
    steps: list[StepIn] = Field(min_length=1, max_length=2)

    @field_validator("recipient_email")
    @classmethod
    def email(cls, v):
        a = address(v)
        if a != v.strip().lower() or a.count("@") != 1 or any(c in a for c in ' <>,;:"(){}'):
            raise ValueError("must be one bare email address")
        return a

    @field_validator("steps")
    @classmethod
    def numbering(cls, v):
        if sorted(s.step_no for s in v) != list(range(1, len(v) + 1)):
            raise ValueError("steps must be numbered 1, or 1 and 2")
        return v


class ResolveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(mark_sent|confirm_not_sent|override_and_retry|stop|dismiss)$")
    expected_version: int
    accept_duplicate_risk: bool = Field(default=False, strict=True)
    note: str | None = Field(default=None, max_length=1000)
    observation_id: str | None = None


def error(status, code, message):
    return JSONResponse({"error": code, "message": message}, status_code=status)


def create_app(hf) -> FastAPI:
    app = FastAPI(title="Holdfire", version="1.0")

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return error(e.status, e.code, e.message)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError):
        fields = ", ".join(sorted({".".join(str(p) for p in x["loc"][1:]) or "body" for x in e.errors()}))
        return error(400, "invalid_request", f"Invalid: {fields}")

    # Middleware rather than an exception handler, so the server never prints a traceback that
    # could quote a database value or message text.
    @app.middleware("http")
    async def contain(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as e:
            log.emit("api_error", exception_type=type(e).__name__)
            return error(500, "internal_error", "Something went wrong.")

    def mailbox(authorization: str = Header(default="")):
        scheme, _, token = authorization.partition(" ")
        row = hf.api.mailbox_for_token(token) if scheme.lower() == "bearer" and token else None
        if not row:
            raise ApiError(401, "unauthorized", "A valid bearer token is required.")
        return row

    def as_uuid(value: str, what: str):
        try:
            return uuid.UUID(value)
        except ValueError:
            raise NotFoundError(what) from None

    @app.post("/v1/sequences", status_code=201)
    def create(body: CreateIn, mbx=Depends(mailbox), idempotency_key: str = Header(default="")):
        if not 1 <= len(idempotency_key) <= 200:
            raise ApiError(400, "idempotency_key_required", "Send an Idempotency-Key header.")
        request_hash = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
        # A session lock, not a transaction: the Gmail read below happens with nothing held open.
        with hf.db.advisory_lock(f"idem:{mbx['id']}:{idempotency_key}") as got:
            if not got:
                raise ApiError(409, "request_in_progress", "A request with this key is still running.")
            stored = hf.api.stored_response(mbx["id"], idempotency_key)
            if stored:
                if stored["request_hash"] != request_hash:
                    raise ApiError(422, "idempotency_key_reused", "This key was used with a different request.")
                return JSONResponse(stored["response_body"], status_code=stored["response_status"])
            ref = hf.mailbox_ref(mbx)
            try:
                initial = hf.gmail.get_message(ref, body.initial_message_id)
            except port.NotFound:
                raise ApiError(422, "initial_message_not_found", "No such message in this mailbox.") from None
            except (port.MailboxUnavailable, port.AuthRevoked):
                raise ApiError(409, "mailbox_unavailable", "The mailbox cannot be read now. Retry.") from None
            if initial.thread_id != body.thread_id or initial.sender != mbx["email"] \
                    or body.recipient_email not in initial.recipients:
                raise ApiError(422, "initial_message_mismatch",
                               "The message does not match this thread, sender and recipient.")
            allowed = getattr(hf.gmail, "allowed", None)
            if allowed is not None and body.recipient_email not in allowed:
                raise ApiError(422, "recipient_not_allowed", "Add your test address to the allow-list.")
            return JSONResponse(hf.api.create_sequence(
                mailbox_id=mbx["id"], key=idempotency_key, request_hash=request_hash,
                recipient=body.recipient_email, thread_id=body.thread_id,
                initial_message_id=body.initial_message_id, initial_sent_at=initial.at,
                steps=[s.model_dump() for s in body.steps]), status_code=201)

    @app.get("/v1/sequences/{sequence_id}")
    def read(sequence_id: str, mbx=Depends(mailbox)):
        return hf.api.get_sequence(mbx["id"], as_uuid(sequence_id, "Sequence"))

    @app.post("/v1/sequences/{sequence_id}/cancel")
    def cancel(sequence_id: str, mbx=Depends(mailbox)):
        return hf.api.cancel(mbx["id"], as_uuid(sequence_id, "Sequence"))

    @app.post("/v1/steps/{step_id}/resolve")
    def resolve(step_id: str, body: ResolveIn, mbx=Depends(mailbox)):
        return hf.api.resolve(mbx["id"], as_uuid(step_id, "Step"), **body.model_dump())

    @app.get("/healthz")
    def healthz():
        try:
            with hf.db.tx() as t:
                seen = t.one("SELECT max(seen_at) AS at FROM worker_heartbeats")["at"]
                now = t.now
        except Exception:
            return JSONResponse({"database": False, "worker": False}, status_code=503)
        alive = bool(seen and now - seen < HEARTBEAT_STALE)
        return JSONResponse({"database": True, "worker": alive}, status_code=200 if alive else 503)

    return app
