"""Create the first workspace and administrator from a trusted local terminal."""

import argparse
import asyncio
import sys
from getpass import getpass

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from opspilot.core.config import Settings
from opspilot.core.db import create_database_engine
from opspilot.modules.identity.models import Membership, User, Workspace
from opspilot.modules.identity.schemas import Name, NewPassword
from opspilot.modules.identity.security import hash_password


async def bootstrap(name: str, email: str, password: str) -> bool:
    settings = Settings()  # type: ignore[call-arg]  # BaseSettings reads the database credentials.
    engine = create_database_engine(settings)
    try:
        async with AsyncSession(engine) as db, db.begin():
            await db.execute(text("SELECT pg_advisory_xact_lock(266510024)"))
            if await db.scalar(select(Workspace.id).limit(1)) is not None:
                return False
            workspace = Workspace(name=name)
            user = User(email=email.lower(), password_hash=await hash_password(password))
            db.add_all([workspace, user])
            await db.flush()
            db.add(
                Membership(
                    workspace_id=workspace.id, user_id=user.id, role="ADMIN", can_approve=False
                )
            )
            return True
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--password-stdin", action="store_true", help="Read one password line from stdin"
    )
    options = parser.parse_args()

    try:
        name = TypeAdapter[Name](Name).validate_python(options.workspace)
        email = TypeAdapter[EmailStr](EmailStr).validate_python(options.email)
        raw = (
            sys.stdin.readline(258).removesuffix("\n").removesuffix("\r")
            if options.password_stdin
            else getpass("Administrator password: ")
        )
        password = TypeAdapter[NewPassword](NewPassword).validate_python(raw)
    except ValidationError:
        raise SystemExit(
            "Provide a workspace name, a valid email, and a 12–256 character password."
        ) from None

    if not asyncio.run(bootstrap(name, email, password.get_secret_value())):
        raise SystemExit("A workspace already exists. Sign in as an existing administrator.")
    print("Workspace and administrator created.")


if __name__ == "__main__":
    main()
