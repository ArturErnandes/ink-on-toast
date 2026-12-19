"""Read-only status from the shared database. This service never connects to CUPS."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.archived_edition import Edition, PublicationState
from common.news import ResearchRequest, Source, SourceTopic, Topic
from common.print_job import PrintJob, State
from common.telegram import Material

from .ui import MAIN, MATERIALS, NEW_REQUEST, REQUESTS, Line, Lines, Screen, plural

PRINT_STATE = {
    State.SUBMITTING: "Задание отправляется на печать.",
    State.UNKNOWN: "Результат неизвестен.",
    State.PENDING: "Задание в очереди.",
    State.HELD: "Задание отложено.",
    State.PROCESSING: "Задание в работе.",
    State.STOPPED: "Печать остановлена.",
    State.CANCELED: "Задание отменено.",
    State.ABORTED: "Печать прервана.",
    State.COMPLETED: "CUPS завершил задание.",
    State.COMPLETED_WITH_WARNINGS: "Задание завершено с предупреждениями.",
    State.COMPLETED_WITH_ERRORS: "Задание завершено с ошибками.",
}


def status(session: Session) -> Screen:
    feeds = session.scalars(
        select(func.count(Source.key.distinct()))
        .select_from(Source)
        .join(SourceTopic)
        .join(Topic)
        .where(Source.enabled, Source.kind != "telegram", Topic.enabled)
    ).one()
    materials = session.scalars(
        select(func.count()).select_from(Material).where(~Material.removed)
    ).one()
    requests = session.scalars(
        select(func.count()).select_from(ResearchRequest).where(ResearchRequest.state == "queued")
    ).one()
    issue = session.scalar(
        select(Edition)
        .where(Edition.state == PublicationState.READY)
        .order_by(Edition.number.desc())
        .limit(1)
    )
    job = session.scalar(
        select(PrintJob).order_by(PrintJob.updated_at.desc(), PrintJob.issue_number.desc()).limit(1)
    )

    lines: Lines = [
        "",
        Line(
            plural(feeds, "активная лента", "активные ленты", "активных лент"),
            str(feeds),
            "sources",
        ),
        Line(
            plural(materials, "материал", "материала", "материалов") + " для отбора",
            str(materials),
            "paper",
        ),
        Line(
            plural(requests, "запрос", "запроса", "запросов") + " в очереди", str(requests), "queue"
        ),
        "",
    ]
    if issue:
        lines.append(Line(f"· № {issue.number:03d} · {issue.date:%d.%m.%Y}", bold="В архиве"))
    else:
        lines.append("В архиве пока нет выпусков.")
    if job:
        lines.extend([Line(f"· № {job.issue_number:03d}", bold="Печать"), PRINT_STATE[job.state]])
    elif issue:
        lines.append("Заданий на печать пока нет.")

    rows = [[MATERIALS, REQUESTS], [MAIN]]
    if not materials and not requests:
        rows.insert(0, [NEW_REQUEST])
    return Screen("Статус газеты", lines, "status", rows)
