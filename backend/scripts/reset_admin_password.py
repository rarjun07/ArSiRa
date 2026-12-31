import argparse
import asyncio
from getpass import getpass

from sqlalchemy import update

from app.core.security import hash_password
from app.db.session import AsyncSessionLocal, engine
from app.models.user import User
from app.repositories.users import get_user_by_username_or_email


async def main() -> None:
    parser = argparse.ArgumentParser(description="Reset an existing CMS admin password.")
    parser.add_argument("--username", required=True, help="Admin username or email")
    args = parser.parse_args()

    try:
        async with AsyncSessionLocal() as session:
            user = await get_user_by_username_or_email(session, args.username)
            if user is None or not user.is_superuser:
                raise SystemExit("Admin account not found.")

            password = getpass("New password: ")
            confirmation = getpass("Confirm new password: ")
            if password != confirmation:
                raise SystemExit("Passwords do not match. Nothing changed.")
            password_length = len(password.encode("utf-8"))
            if password_length < 8 or password_length > 72:
                raise SystemExit("Password must be between 8 and 72 bytes. Nothing changed.")

            await session.execute(
                update(User)
                .where(User.id == user.id)
                .values(
                    hashed_password=hash_password(password),
                    auth_version=User.auth_version + 1,
                )
            )
            await session.commit()
            print(f"Password updated for admin: {user.username}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
