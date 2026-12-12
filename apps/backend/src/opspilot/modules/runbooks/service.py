import re
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.modules.agents.service import redact
from opspilot.modules.runbooks.models import Runbook

PEM = re.compile(r"-----BEGIN [^-]{1,48}-----.*?-----END [^-]{1,48}-----", re.DOTALL)
IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|(?<!\w)(?:[0-9a-f]{1,4}:){2,}[0-9a-f:]+", re.I)
SECRET_PREFIX = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}|ASIA[A-Z0-9]{16})\b")
TOKEN = re.compile(r"[A-Za-z0-9_-]{3,32}")


def sanitize(text: str) -> str:
    no_keys = PEM.sub("[redacted]", text)
    return SECRET_PREFIX.sub("[redacted]", IP.sub("[redacted]", redact(no_keys))).replace("\0", "")


async def citations(
    db: AsyncSession,
    environment_id: UUID,
    query: str,
) -> list[dict[str, object]]:
    words = list(dict.fromkeys(TOKEN.findall(query.lower())))[:6]
    if not words:
        return []
    newest = (
        select(Runbook.id, Runbook.title)
        .where(Runbook.environment_id == environment_id)
        .distinct(Runbook.title)
        .order_by(Runbook.title, Runbook.revision.desc())
        .subquery()
    )
    rows = (
        await db.scalars(
            select(Runbook)
            .join(newest, newest.c.id == Runbook.id)
            .where(
                Runbook.environment_id == environment_id,
                or_(
                    *(
                        Runbook.title.icontains(word, autoescape=True)
                        | Runbook.redacted_text.icontains(word, autoescape=True)
                        for word in words
                    )
                ),
            )
            .order_by(Runbook.title, Runbook.id)
            .limit(4)
        )
    ).all()
    return [
        {
            "id": str(row.id),
            "title": row.title,
            "revision": row.revision,
            "checksum": row.checksum,
            "excerpt": excerpt(row.redacted_text, words),
        }
        for row in rows
    ]


def excerpt(body: str, terms: list[str]) -> str:
    lower = body.lower()
    first = min((index for term in terms if (index := lower.find(term)) >= 0), default=0)
    return body[max(0, first - 50) : first + 200].strip()
