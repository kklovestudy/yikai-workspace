"""任务框架（技术设计第 7 节）。"""

from workbench.tasks.manager import (
    RunInfo,
    TaskBlocked,
    TaskCancelled,
    TaskConflict,
    TaskContext,
    TaskDef,
    TaskError,
    TaskManager,
    TaskNotFound,
    TaskTypeInfo,
)

__all__ = [
    "RunInfo",
    "TaskBlocked",
    "TaskCancelled",
    "TaskConflict",
    "TaskContext",
    "TaskDef",
    "TaskError",
    "TaskManager",
    "TaskNotFound",
    "TaskTypeInfo",
]
