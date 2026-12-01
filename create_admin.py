from getpass import getpass

from database import SessionLocal
from router.admin import create_admin


if __name__ == "__main__":
    username = input("Admin username: ").strip()
    password = getpass("Admin password: ")
    with SessionLocal() as db:
        try:
            create_admin(db, username, password)
        except ValueError as error:
            raise SystemExit(str(error))
    print("Admin account created.")
