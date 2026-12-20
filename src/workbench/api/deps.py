from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from workbench.events import EventBus
from workbench.state import AppState
from workbench.tasks import TaskManager


def get_state(request: Request) -> AppState:
    return request.app.state.wb


def get_tasks(request: Request) -> TaskManager:
    return request.app.state.tasks


def get_bus(request: Request) -> EventBus:
    return request.app.state.bus


StateDep = Annotated[AppState, Depends(get_state)]
TasksDep = Annotated[TaskManager, Depends(get_tasks)]
BusDep = Annotated[EventBus, Depends(get_bus)]
