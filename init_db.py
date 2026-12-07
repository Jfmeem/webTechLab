from sqlalchemy import inspect, text

import models
from database import engine


def init_db():
    with engine.begin() as connection:
        if connection.dialect.name == "postgresql" and inspect(connection).has_table("users"):
            connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS email VARCHAR(254)"))
            connection.execute(text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT FALSE"
            ))
            connection.execute(text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 0"
            ))
            connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users (email)"))
        models.Base.metadata.create_all(bind=connection)


if __name__ == "__main__":
    init_db()
    print("SkillSwap tables are ready.")
