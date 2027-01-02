"""Application factory for the backend HTTP API."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool

from backend.api.assistant import assistant_router
from backend.api.auth import TokenAuthenticator, issue_token, publish_file
from backend.api.conversations import conversations_router
from backend.api.downloads import downloads_router
from backend.api.errors import install_error_handlers
from backend.api.files import files_router
from backend.api.health import health_router
from backend.api.install import install_router
from backend.api.memory import memory_router
from backend.api.models import models_router
from backend.api.screen_lock import screen_lock_router
from backend.api.secrets_network import secrets_and_network_router
from backend.api.security import BoundaryGuard
from backend.api.security_log import security_log_router
from backend.api.sessions import SessionStore, session_router
from backend.api.static import install_static_ui
from backend.api.tasks import tasks_router
from backend.core.config import DATA_DIR_MODE, Settings
from backend.core.helper import Helper, SocketHelper
from backend.core.logging import register_secret
from backend.core.version import __version__
from backend.database import migrate
from backend.llm.assistant import Assistant
from backend.llm.downloads import Downloads
from backend.llm.library import Library
from backend.llm.provider import ModelProvider
from backend.llm.talk import Talk
from backend.llm.trial import Trial
from backend.llm.turn import Turn
from backend.memory.conversations import Conversations
from backend.security.audit import verify_chain_on
from backend.security.screen_lock import ScreenLock
from model_runtime.adapters.llama_cpp import LlamaCpp, at_socket

logger = logging.getLogger(__name__)


def _migrate_database(settings: Settings) -> list[int]:
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=DATA_DIR_MODE)
    connection = migrate.connect(settings.database_path)
    try:
        applied = migrate.apply_migrations(connection)
        chain = verify_chain_on(connection)
        if not chain.ok:
            logger.critical(
                "security audit chain integrity check failed",
                extra={"broken_id": chain.broken_id, "reason": chain.reason},
            )
        return applied
    finally:
        connection.close()


async def _start(settings: Settings, authenticator: TokenAuthenticator) -> None:
    """Fail closed: any error here aborts startup, and nothing is published until the database is ready.

    This runs once the listening socket is bound (``python -m backend`` binds first), so a file published here
    is only ever published by the process that holds the port. The endpoint goes out before the token: a reader
    that waits for the token can read the endpoint the moment it appears.
    """
    try:
        applied = await run_in_threadpool(_migrate_database, settings)
        token = issue_token()
        register_secret(token)
        publish_file(settings.endpoint_file, settings.endpoint_url)
        publish_file(settings.token_file, token)
        authenticator.install(token)
    except Exception:
        logger.critical("startup failed; refusing to start", exc_info=True)
        raise
    logger.info(
        "backend started",
        extra={"host": settings.host, "port": settings.port, "applied_migrations": applied},
    )


def create_app(
    settings: Settings,
    install_helper: Helper | None = None,
    models_helper: Helper | None = None,
    engine: ModelProvider | None = None,
    downloads_helper: Helper | None = None,
) -> FastAPI:
    """The application. The helpers serve the install wizard, keep the models and fetch them, the engine runs them; the
    defaults are their sockets."""
    authenticator = TokenAuthenticator()
    sessions = SessionStore(settings.session_ttl)  # per start: a restart ends every session
    engine = engine or LlamaCpp(at_socket(settings.engine_socket))
    store = models_helper or SocketHelper(settings.models_socket)
    downloads = Downloads(settings.downloads_state, settings.models_dir, store)
    library = Library(settings.models_dir, settings.database_path)
    turn = Turn()
    assistant = Assistant(engine, library, settings.database_path, when_ready=Trial(engine, library, turn).run)
    conversations = Conversations(settings.database_path)
    talk = Talk(engine, assistant, conversations, turn)
    screen_lock = ScreenLock(settings.database_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await _start(settings, authenticator)
        threading.Thread(target=assistant.resume, name="resume", daemon=True).start()
        downloads.begin()
        yield
        downloads.end()
        talk.stop()

    # The interactive docs UIs are off; /openapi.json stays, behind the same guard as every other path.
    app = FastAPI(title="Private AI OS backend", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(
        BoundaryGuard,
        host=settings.host,
        port=settings.port,
        authenticator=authenticator,
        sessions=sessions,
        is_locked=screen_lock.is_locked,
    )
    install_error_handlers(app)
    app.include_router(health_router(settings.database_path))
    app.include_router(session_router(sessions))
    app.include_router(screen_lock_router(screen_lock))
    app.include_router(install_router(install_helper or SocketHelper(settings.install_socket)))
    app.include_router(models_router(store, library))
    app.include_router(downloads_router(downloads_helper or SocketHelper(settings.downloads_socket), downloads))
    app.include_router(assistant_router(assistant, talk))
    app.include_router(conversations_router(conversations, talk))
    app.include_router(memory_router(settings.database_path))
    app.include_router(security_log_router(settings.database_path))
    app.include_router(secrets_and_network_router(settings.database_path, settings.data_dir / "vault.key"))
    app.include_router(files_router(settings.data_dir / "workspace"))
    app.include_router(tasks_router(settings.database_path))
    install_static_ui(app, settings.static_dir)  # answers only what no route claims
    return app
