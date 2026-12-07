import hmac
from secrets import token_urlsafe
from time import time

from fastapi import HTTPException

from models import AuthChallenge, User


RESEND_SECONDS = 30
MAX_ATTEMPTS = 5


def _digest(key, identifier, secret):
    return hmac.digest(key.encode(), f"skillswap:challenge:{identifier}:{secret}".encode(), "sha256").hex()


def lock_user(db, user_id):
    return db.query(User).filter(User.id == user_id).populate_existing().with_for_update().first()


def issue_challenge(db, user_id, purpose, secret, key, lifetime):
    # The caller holds the user row lock until it commits.
    now = int(time())
    challenge = db.get(AuthChallenge, (user_id, purpose))
    if challenge and challenge.sent_at + RESEND_SECONDS > now:
        raise HTTPException(status_code=429, detail="Wait 30 seconds before requesting another email")
    if challenge is None:
        challenge = AuthChallenge(user_id=user_id, purpose=purpose)
        db.add(challenge)

    challenge.identifier = token_urlsafe(24)
    challenge.digest = _digest(key, challenge.identifier, secret)
    challenge.sent_at = now
    challenge.expires_at = now + lifetime
    challenge.attempts_left = MAX_ATTEMPTS
    return challenge.identifier


def consume_challenge(db, identifier, purpose, secret, key):
    query = db.query(AuthChallenge).filter(
        AuthChallenge.identifier == identifier, AuthChallenge.purpose == purpose
    )
    user_id = query.with_entities(AuthChallenge.user_id).scalar()
    if user_id is None:
        raise HTTPException(status_code=401, detail="Invalid or expired verification code")

    user = lock_user(db, user_id)
    challenge = query.populate_existing().first()
    if user is None or challenge is None or challenge.expires_at <= int(time()) or challenge.attempts_left <= 0:
        raise HTTPException(status_code=401, detail="Invalid or expired verification code")

    if not hmac.compare_digest(challenge.digest, _digest(key, identifier, secret)):
        challenge.attempts_left -= 1
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid or expired verification code")

    challenge.attempts_left = 0
    return user
