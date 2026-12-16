"""Counting + history persistence."""
from sqlalchemy import func, select

from models import TaskHistory, TaskResult, utcnow


async def counts(s, task_id: int) -> dict:
    rows = (await s.execute(
        select(TaskResult.status, func.count()).where(TaskResult.task_id == task_id)
        .group_by(TaskResult.status))).all()
    c = {"success": 0, "failed": 0, "review": 0, "skipped": 0, "pending": 0}
    for status, n in rows:
        key = "pending" if status == "processing" else status
        c[key] = c.get(key, 0) + n
    return c


async def upsert(s, task) -> TaskHistory:
    c = await counts(s, task.id)
    h = await s.scalar(select(TaskHistory).where(TaskHistory.task_id == task.id))
    if not h:
        h = TaskHistory(task_id=task.id)
        s.add(h)
    h.owner_id = task.created_by
    h.kind = task.kind
    h.bot_username = task.bot_username
    h.session_label = task.session_label
    h.excel_name = task.excel_name
    h.sheet_name = task.sheet_name
    h.total_rows = task.total
    h.success_rows = c["success"]
    h.failed_rows = c["failed"]
    h.review_rows = c["review"]
    h.skipped_rows = c["skipped"]
    h.started_at = task.started_at
    h.ended_at = task.finished_at or utcnow()
    h.duration_seconds = task.run_seconds or 0.0
    h.final_status = task.status
    return h
