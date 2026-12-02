import argparse
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.core.config import AppSettings
from app.core.db import create_database_engine, create_session_factory
from app.mcp_server.server import create_mcp_asgi_dispatcher, create_mcp_server


def create_standalone_mcp_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        settings = AppSettings.load()
        application.state.settings = settings
        engine = create_database_engine(settings.require_database_url())
        application.state.database_engine = engine
        application.state.session_factory = create_session_factory(engine)
        mcp_server = create_mcp_server(streamable_http_path="/")
        application.state.mcp_subapp = mcp_server.streamable_http_app()
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
            await engine.dispose()

    mcp_app = FastAPI(title="CommerceAgent MCP Server", lifespan=lifespan)
    dispatcher = create_mcp_asgi_dispatcher(
        get_subapp=lambda app_obj: getattr(app_obj.state, "mcp_subapp", None),
        get_session_factory=lambda app_obj: getattr(app_obj.state, "session_factory", None),
        get_settings=lambda app_obj: getattr(app_obj.state, "settings", AppSettings.load()),
    )
    mcp_app.mount("/mcp", dispatcher)
    return mcp_app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run standalone CommerceAgent MCP Streamable HTTP Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7625)
    args = parser.parse_args()
    uvicorn.run(create_standalone_mcp_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
