import asyncio
import os
from pathlib import Path
from secrets import token_urlsafe

from dotenv import dotenv_values

from app.core.config import AppSettings
from app.core.db import create_database_engine, create_session_factory
from app.services.knowledge import build_embedding_client
from app.services.seed import DEMO_USERNAME, seed_demo_operator
from app.services.seed_catalog import seed_catalog
from app.services.seed_stage2 import APPROVER_USERNAME, seed_stage2_sandbox
from app.services.seed_stage4 import seed_stage4_sandbox
from app.services.seed_stage5a import seed_stage5a_sandbox
from app.services.seed_stage5b import seed_stage5b_sandbox
from app.services.seed_stage6 import ADMIN_USERNAME, seed_stage6_sandbox


def _resolve_passwords() -> tuple[str, str, str]:
    credentials_file = Path(__file__).resolve().parents[2] / ".env.demo-login"
    file_vals = dotenv_values(credentials_file) if credentials_file.exists() else {}

    op_pwd = os.getenv("DEMO_LOGIN_PASSWORD") or file_vals.get("DEMO_LOGIN_PASSWORD") or token_urlsafe(24)
    ap_pwd = os.getenv("DEMO_APPROVER_PASSWORD") or file_vals.get("DEMO_APPROVER_PASSWORD") or token_urlsafe(24)
    ad_pwd = os.getenv("DEMO_ADMIN_PASSWORD") or file_vals.get("DEMO_ADMIN_PASSWORD") or token_urlsafe(24)

    if credentials_file.parent.exists() and not credentials_file.exists():
        descriptor = os.open(credentials_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(
                f"DEMO_LOGIN_USERNAME={DEMO_USERNAME}\n"
                f"DEMO_LOGIN_PASSWORD={op_pwd}\n"
                f"DEMO_APPROVER_USERNAME={APPROVER_USERNAME}\n"
                f"DEMO_APPROVER_PASSWORD={ap_pwd}\n"
                f"DEMO_ADMIN_USERNAME={ADMIN_USERNAME}\n"
                f"DEMO_ADMIN_PASSWORD={ad_pwd}\n"
            )
    elif credentials_file.exists() and "DEMO_ADMIN_PASSWORD" not in file_vals:
        with credentials_file.open("a", encoding="utf-8") as file:
            file.write(
                f"DEMO_ADMIN_USERNAME={ADMIN_USERNAME}\n"
                f"DEMO_ADMIN_PASSWORD={ad_pwd}\n"
            )

    return op_pwd, ap_pwd, ad_pwd


async def seed_all_sandbox() -> dict[str, object]:
    settings = AppSettings.load()
    op_pwd, ap_pwd, ad_pwd = _resolve_passwords()
    engine = create_database_engine(settings.require_database_url())
    sessions = create_session_factory(engine)
    embedding_client = build_embedding_client(settings) if settings.dashscope_api_key else None
    try:
        async with sessions.begin() as session:
            s1 = await seed_demo_operator(session, op_pwd)
        async with sessions.begin() as session:
            s_cat = await seed_catalog(session)
        async with sessions.begin() as session:
            s2 = await seed_stage2_sandbox(session, ap_pwd)
        async with sessions.begin() as session:
            s4 = await seed_stage4_sandbox(session)
        async with sessions.begin() as session:
            s5a = await seed_stage5a_sandbox(session)
        s5b = await seed_stage5b_sandbox(sessions, embedding_client=embedding_client)
        async with sessions.begin() as session:
            s6 = await seed_stage6_sandbox(session, ad_pwd)
        return {
            "seed": s1,
            "catalog": s_cat,
            "stage2": s2,
            "stage4": s4,
            "stage5a": s5a,
            "stage5b": s5b,
            "stage6": s6,
        }
    finally:
        await engine.dispose()


if __name__ == "__main__":
    result = asyncio.run(seed_all_sandbox())
    print(f"Seed all completed: {result}")
