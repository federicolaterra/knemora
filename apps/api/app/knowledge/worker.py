from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import Document, DocumentVersion, KnowledgeCompilationJob
from app.knowledge.compiler import KnowledgeCompiler
from app.knowledge.types import CompilationStatus
from app.llm import LLMProvider

logger = logging.getLogger(__name__)

FINISHED = (CompilationStatus.COMPLETED, CompilationStatus.FAILED)


class CompilationWorker:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        settings: Settings,
        provider: LLMProvider,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.provider = provider
        self._task: asyncio.Task[None] | None = None
        self._current_job_id: uuid.UUID | None = None

    def wake(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain())

    async def stop(self) -> None:
        if self._task is None or self._task.done():
            return
        interrupted = self._current_job_id
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        if interrupted is None:
            return
        with self.session_factory() as session:
            job = session.get(KnowledgeCompilationJob, interrupted)
            if job is not None and job.status == CompilationStatus.FAILED:
                job.status = CompilationStatus.QUEUED
                job.error = None
                job.finished_at = None
                session.commit()

    async def _drain(self) -> None:
        while (claim := self._next_job()) is not None:
            job_id, owner_id, version_id = claim
            self._current_job_id = job_id
            with self.session_factory() as session:
                try:
                    await KnowledgeCompiler(
                        session=session, settings=self.settings, provider=self.provider
                    ).compile(owner_id=owner_id, document_version_id=version_id)
                except Exception as exc:
                    session.rollback()
                    logger.exception(
                        "knowledge_compilation_worker_failed", extra={"job_id": str(job_id)}
                    )
                    job = session.get(KnowledgeCompilationJob, job_id)
                    if job is None or job.status in FINISHED:
                        continue
                    job.status = CompilationStatus.FAILED
                    job.error = f"Knowledge compilation failed: {type(exc).__name__}."
                    job.finished_at = datetime.now(UTC)
                    session.commit()

    def _next_job(self) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID] | None:
        with self.session_factory() as session:
            row = session.execute(
                select(KnowledgeCompilationJob.id, Document.owner_id, DocumentVersion.id)
                .join(
                    DocumentVersion,
                    KnowledgeCompilationJob.document_version_id == DocumentVersion.id,
                )
                .join(Document, DocumentVersion.document_id == Document.id)
                .where(
                    KnowledgeCompilationJob.status.not_in(FINISHED),
                    Document.deleted_at.is_(None),
                )
                .order_by(KnowledgeCompilationJob.started_at, KnowledgeCompilationJob.id)
                .limit(1)
            ).one_or_none()
            return None if row is None else (row[0], row[1], row[2])
