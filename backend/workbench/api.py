from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from workbench.config import Settings
from workbench.db import Database
from workbench.runtime.artifacts import ArtifactStore


def database(request: Request) -> Database:
    return request.app.state.database


def settings(request: Request) -> Settings:
    return request.app.state.settings


def artifacts(request: Request) -> ArtifactStore:
    return request.app.state.artifacts


def session(request: Request) -> Iterator[Session]:
    with database(request).transaction() as value:
        yield value
