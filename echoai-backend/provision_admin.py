"""Provision the first administrator or unlock an existing one from a trusted console."""

import argparse
from getpass import getpass
from uuid import uuid4

from pydantic import EmailStr, TypeAdapter

from app.main import app  # Initialize and validate configuration.
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.user import AuthSession, PasswordRecovery, User


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("--unlock", action="store_true")
    args = parser.parse_args()
    email = TypeAdapter(EmailStr).validate_python(args.email)
    with SessionLocal() as db:
        admins = db.query(User).filter_by(role="admin")
        if args.unlock:
            admin = admins.filter_by(email=email).first()
            if not admin:
                parser.error("No administrator with that address exists")
        else:
            if admins.first() or db.query(User).filter_by(email=email).first():
                parser.error("The bootstrap account already exists")
            admin = User(id=str(uuid4()), email=email, name="Workspace Administrator", role="admin")
            db.add(admin)
        password = getpass("New administrator password: ")
        if not 8 <= len(password) <= 128 or password != getpass("Repeat the password: "):
            parser.error("Passwords must match and contain 8 to 128 characters")
        admin.hashed_password = hash_password(password)
        admin.status = "active"
        admin.failed_logins = 0
        db.query(AuthSession).filter_by(user_id=admin.id).delete()
        db.query(PasswordRecovery).filter_by(user_id=admin.id).delete()
        db.commit()
    print("Administrator is ready.")


if __name__ == "__main__":
    main()
