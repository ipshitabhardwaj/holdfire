"""JSON logs. Only identifiers, classifications and counts: never bodies, subjects or secrets."""
import json
import logging
import sys

logger = logging.getLogger("holdfire")
_SECRET_KEYS = {"body", "text", "subject", "token", "refresh_token", "access_token",
                "client_secret", "authorization", "credentials", "note", "api_token"}
WARN = {"crossed_reply", "duplicate_detected", "classification_violation", "review_required",
        "stale_write_rejected"}


def redact(value):
    if isinstance(value, dict):
        return {k: "[redacted]" if k.lower() in _SECRET_KEYS else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record):
        out = {"level": record.levelname.lower(), "event": record.getMessage(),
               **redact(getattr(record, "fields", {}))}
        if record.exc_info:
            out["exception_type"] = record.exc_info[0].__name__   # no message: it may quote mail
        return json.dumps(out, default=str)


def configure(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.handlers[:] = [handler]
    logger.setLevel(level)
    logger.propagate = False
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def emit(event: str, **fields) -> None:
    logger.log(logging.WARNING if event in WARN else logging.INFO, event,
               extra={"fields": {k: v for k, v in fields.items() if v is not None}})
