"""任务中心接口（技术设计 8）：列表与历史、手动触发、取消、警告级确认、日志。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from workbench.api.deps import TasksDep
from workbench.tasks import RunInfo, TaskConflict, TaskError, TaskNotFound, TaskTypeInfo

router = APIRouter(prefix="/api/tasks")


class TasksOverview(BaseModel):
    types: list[TaskTypeInfo]
    runs: list[RunInfo]


class RunRequest(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class LogLine(BaseModel):
    ts: str | None = None
    level: str = "info"
    text: str


def _err(e: TaskError) -> HTTPException:
    if isinstance(e, TaskNotFound):
        return HTTPException(404, str(e))
    if isinstance(e, TaskConflict):
        return HTTPException(409, str(e))
    return HTTPException(400, str(e))


@router.get("", response_model=TasksOverview)
def overview(tasks: TasksDep, limit: int = 50) -> TasksOverview:
    return TasksOverview(types=tasks.types(), runs=tasks.runs(max(1, min(limit, 200))))


@router.post("/{task}/run", response_model=RunInfo, status_code=202)
def run_task(task: str, tasks: TasksDep, body: RunRequest | None = None) -> RunInfo:
    try:
        return tasks.start(task, (body or RunRequest()).params)
    except TaskError as e:
        raise _err(e) from e


@router.get("/runs/{run_id}", response_model=RunInfo)
def get_run(run_id: str, tasks: TasksDep) -> RunInfo:
    try:
        return tasks.get(run_id)
    except TaskError as e:
        raise _err(e) from e


@router.post("/runs/{run_id}/cancel", response_model=RunInfo)
def cancel(run_id: str, tasks: TasksDep) -> RunInfo:
    try:
        return tasks.cancel(run_id)
    except TaskError as e:
        raise _err(e) from e


@router.post("/runs/{run_id}/confirm", response_model=RunInfo)
def confirm(run_id: str, tasks: TasksDep) -> RunInfo:
    try:
        return tasks.confirm(run_id)
    except TaskError as e:
        raise _err(e) from e


@router.get("/runs/{run_id}/log", response_model=list[LogLine])
def run_log(run_id: str, tasks: TasksDep) -> list[LogLine]:
    return [LogLine.model_validate(x) for x in tasks.log_lines(run_id)]
