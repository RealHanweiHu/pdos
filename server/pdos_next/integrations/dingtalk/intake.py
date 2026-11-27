"""One DingTalk message → a progress-intake original (D687 third entry; offline until D64).

A bound person who sends 小Pai a direct DingTalk message that starts with an explicit
intake word (“进展：”, “记一下：”, “整理：”) is handing over their own words, the same as
pasting them in PDOS (P149; not an external trigger, v1.1 §06.4). This module is the pure
mapping from that one verified message to what PDOS would register and start:

- the original, formatted exactly like the thread excerpt (`[发送时间] 我（名字）：…`, one
  line per non-empty line) so relative dates are read from the send day;
- the person's own `evidence.artifact.register` command for it, with ids derived from
  the application and DingTalk message id so a redelivered callback files nothing twice;
- the progress_intake goal text.

It never decides the project: a DingTalk run is personal (no category binding), so the
caller must bind the project from a server fact before anything starts. Group messages,
messages without an intake word and empty or oversize text map to None. Nothing is sent,
stored or started here, and no real DingTalk call is made.
"""

import re
from datetime import UTC
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from .ports import SingleMessage

MAX_TEXT = 20000
TRIGGER = re.compile(r"^\s*(?:进展|记一下|整理)\s*[:：]\s*")
GOAL = (
    "把我从钉钉发来的这条消息整理进本项目：逐条抽出事实，能对上对象的准备候选，"
    "对不上的记为观察。"
)
SOURCE_LABEL = "本人从钉钉发给小Pai 的消息"


def intake_text(event):
    """The message body after its intake word, or None when it is not an intake message."""
    if not isinstance(event, SingleMessage) or event.conversation_kind != "direct":
        return None
    match = TRIGGER.match(event.text or "")
    if match is None:
        return None
    body = event.text[match.end():].strip()
    return body or None


def _sent(received_at, timezone):
    instant = received_at if received_at.tzinfo else received_at.replace(tzinfo=UTC)
    return instant.astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M")


def excerpt(event, sender_name, received_at, *, timezone="Asia/Shanghai"):
    """The original text as the thread excerpt writes it; None when not an intake message."""
    body = intake_text(event)
    if body is None:
        return None
    prefix = f"[{_sent(received_at, timezone)}] 我（{sender_name}）："
    lines = [prefix + line.strip() for line in body.splitlines() if line.strip()]
    zone = "北京时间" if timezone == "Asia/Shanghai" else timezone
    text = "\n".join(
        [
            f"钉钉消息摘录：1 条消息。行首是发送时间（{zone}）和发送人，“我”是发这条消息的本人。",
            *lines,
        ]
    )
    if len(text) > MAX_TEXT:
        return None
    return text


def _ids(event):
    base = uuid5(NAMESPACE_URL, f"pdos:dingtalk-intake:{event.application_id}:{event.message_id}")
    return uuid5(base, "command"), f"dingtalk-intake:{base}"


def mapping(
    event,
    *,
    sender_name,
    received_at,
    category_id,
    product_id,
    product_revision,
    project_id,
    visibility,
    timezone="Asia/Shanghai",
):
    """The register command and run start fields for one intake message, or None."""
    text = excerpt(event, sender_name, received_at, timezone=timezone)
    if text is None:
        return None
    command_id, key = _ids(event)
    stamp = _sent(received_at, timezone)
    return {
        "source_command": {
            "command_id": str(command_id),
            "idempotency_key": key,
            "category_id": str(UUID(str(category_id))),
            "product_id": str(UUID(str(product_id))),
            "expected_revision": int(product_revision),
            "operation": "evidence.artifact.register",
            "source_read_set": [],
            "payload": {
                "title": f"钉钉消息 · {stamp}"[:200],
                "content": text,
                "source_label": SOURCE_LABEL,
                "visibility": "category" if visibility == "category" else "private",
            },
        },
        "start": {
            "goal": GOAL,
            "project_id": str(UUID(str(project_id))),
            "product_id": str(UUID(str(product_id))),
            "skill": "progress_intake",
            "channel": "dingtalk",
            "envelope_sha256": event.envelope_sha256,
        },
    }
