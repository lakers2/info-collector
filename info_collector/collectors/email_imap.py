from __future__ import annotations

import imaplib
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage, Message
from email.parser import BytesParser
from email.utils import parseaddr

from ..config import SourceConfig, env_value
from ..types import CollectedItem
from .common import compact_text, html_to_text, parse_datetime


def collect_imap(source: SourceConfig) -> list[CollectedItem]:
    host = str(source.options.get("host") or "imap.gmail.com")
    port = int(source.options.get("port", 993))
    username = env_value(str(source.options.get("username_env") or "NEWSLETTER_EMAIL"))
    password = env_value(str(source.options.get("password_env") or "NEWSLETTER_APP_PASSWORD"))
    mailbox = str(source.options.get("mailbox") or "INBOX")
    limit = int(source.options.get("limit", 25))
    since_days = int(source.options.get("since_days", 2))
    search = str(source.options.get("search") or "")

    if not username or not password:
        raise RuntimeError("IMAP username/password environment variables are not set")

    since = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%d-%b-%Y")
    query_parts = [f'SINCE "{since}"']
    if search:
        query_parts.append(search)
    query = "(" + " ".join(query_parts) + ")"

    with imaplib.IMAP4_SSL(host, port) as conn:
        conn.login(username, password)
        status, _ = conn.select(mailbox, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Could not select mailbox {mailbox}")
        status, data = conn.search(None, query)
        if status != "OK":
            raise RuntimeError(f"IMAP search failed for {source.id}")
        ids = data[0].split()[-limit:]
        items: list[CollectedItem] = []
        for message_id in reversed(ids):
            status, fetched = conn.fetch(message_id, "(RFC822)")
            if status != "OK" or not fetched:
                continue
            raw = fetched[0][1]
            message = BytesParser(policy=policy.default).parsebytes(raw)
            items.append(_message_to_item(source, message, message_id.decode("utf-8")))
        conn.logout()
    return items


def _message_to_item(source: SourceConfig, message: Message, imap_id: str) -> CollectedItem:
    subject = str(message.get("subject") or "(no subject)")
    from_header = str(message.get("from") or "")
    author_name, author_email = parseaddr(from_header)
    author = author_name or author_email or from_header or source.name
    msg_id = str(message.get("message-id") or imap_id)
    body = _extract_body(message)
    published = parse_datetime(str(message.get("date") or ""))
    return CollectedItem(
        source_id=source.id,
        kind=source.kind,
        category=source.category,
        title=subject,
        content=compact_text(body, max_chars=16000),
        author=author,
        external_id=msg_id,
        published_at=published,
        raw={
            "message_id": msg_id,
            "from": from_header,
            "date": str(message.get("date") or ""),
        },
        tags=["newsletter", "email"],
        importance=0.6,
    )


def _extract_body(message: Message) -> str:
    if isinstance(message, EmailMessage):
        plain = message.get_body(preferencelist=("plain",))
        if plain:
            return plain.get_content()
        html = message.get_body(preferencelist=("html",))
        if html:
            return html_to_text(html.get_content())

    if message.is_multipart():
        texts: list[str] = []
        htmls: list[str] = []
        for part in message.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("content-disposition") or "")
            if "attachment" in disposition:
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            if content_type == "text/plain":
                texts.append(text)
            elif content_type == "text/html":
                htmls.append(html_to_text(text))
        return "\n\n".join(texts or htmls)

    payload = message.get_payload(decode=True)
    if not payload:
        return ""
    charset = message.get_content_charset() or "utf-8"
    text = payload.decode(charset, errors="replace")
    if message.get_content_type() == "text/html":
        return html_to_text(text)
    return text

