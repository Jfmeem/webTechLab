from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Integer, Numeric, String, false

from database import Base


class ServiceListing(Base):
    __tablename__ = "service_listings"

    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    description = Column(String, nullable=False)
    price = Column(Numeric, nullable=False)
    delivery_days = Column(Integer, nullable=False)
    provider_id = Column(Integer, ForeignKey("users.id"), nullable=False)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    hash_password = Column(String, nullable=False)
    role = Column(String, nullable=False, default="customer")
    email = Column(String(254), unique=True, index=True)
    email_verified = Column(Boolean, nullable=False, server_default=false())
    session_version = Column(Integer, nullable=False, server_default="0")


class AuthChallenge(Base):
    __tablename__ = "auth_challenges"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    purpose = Column(String(20), primary_key=True)
    identifier = Column(String(64), nullable=False, unique=True)
    digest = Column(String(64), nullable=False)
    sent_at = Column(BigInteger, nullable=False)
    expires_at = Column(BigInteger, nullable=False)
    attempts_left = Column(Integer, nullable=False)
