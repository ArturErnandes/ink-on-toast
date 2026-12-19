"""Read-only status from the shared database. This service never connects to CUPS."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from common.archived_edition import Edition, PublicationState
from common.news import ResearchRequest, Source, SourceTopic, Topic
from common.print_job import PrintJob, State
from common.telegram import Material

from .ui import MATERIALS, REQUESTS, Screen, back

PRINT_STATE = {
    State.SUBMITTING: "идёт отправка",
    State.UNKNOWN: "результат неизвестен",
    State.PENDING: "в очереди",
    State.HELD: "на удержании",
    State.PROCESSING: "в обработке",
    State.STOPPED: "остановлено",
    State.CANCELED: "отменено",
    State.ABORTED: "прервано",
    State.COMPLETED: "CUPS завершил задание",
    State.COMPLETED_WITH_WARNINGS: "завершено с предупреждениями",
    State.COMPLETED_WITH_ERRORS: "завершено с ошибками",
}


def status(session: Session) -> Screen:
    feeds = session.scalar(
        select(func.count(Source.key.distinct()))
        .select_from(Source)
        .join(SourceTopic)
        .join(Topic)
        .where(Source.enabled, Source.kind != "telegram", Topic.enabled)
    )
    materials = session.scalar(select(func.count()).select_from(Material).where(~Material.removed))
    requests = session.scalar(
        select(func.count()).select_from(ResearchRequest).where(ResearchRequest.state == "queued")
    )
    issue = session.scalar(
        select(func.max(Edition.number)).where(Edition.state == PublicationState.READY)
    )
    job = session.scalar(select(PrintJob).order_by(PrintJob.updated_at.desc()).limit(1))
    lines = [
        f"Активных лент — {feeds}.",
        f"Материалов для отбора — {materials}.",
        f"Запросов в очереди — {requests}.",
        "",
        f"Последний выпуск в архиве — № {issue:03d}." if issue else "Готовых выпусков пока нет.",
        f"Журнал печати · № {job.issue_number:03d} · {PRINT_STATE[job.state]}."
        if job
        else "Журнал печати пуст.",
    ]
    return Screen("Статус", "\n".join(lines), "status", [[REQUESTS, MATERIALS], back()])
