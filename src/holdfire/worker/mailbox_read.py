"""One complete mailbox read, or an exception. A partial read is no read."""
from datetime import timedelta

from ..gmail import port
from ..policy.classify import DAEMONS, PUBLIC_DOMAINS, domain_of


def read(gmail: port.Gmail, mbx: port.MailboxRef, seq: dict, *, need_thread: bool = True) -> tuple:
    after = seq["initial_sent_at"] - timedelta(days=1)
    recipient = seq["recipient_email"]
    messages = {}
    if need_thread:
        for m in gmail.get_thread(mbx, seq["thread_id"]):
            messages[m.id] = m
    senders = [recipient, mbx.email, *DAEMONS]
    if domain_of(recipient) not in PUBLIC_DOMAINS:
        senders.append("@" + domain_of(recipient))
    for sender in senders:
        for message_id in gmail.search_messages(mbx, sender, after):
            if message_id not in messages:
                try:
                    messages[message_id] = gmail.get_message(mbx, message_id)
                except port.NotFound:
                    raise port.MailboxUnavailable("message vanished during the read") from None
    return tuple(sorted(messages.values(), key=lambda m: (m.at, m.id)))
