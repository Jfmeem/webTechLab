import re

from sqlalchemy.orm import Session


SIGNUP = {"username": "student", "password": "first-password", "email": "student@example.com"}
LOGIN = {"username": SIGNUP["email"], "password": SIGNUP["password"]}


def register_verified_account(client):
    assert client.post("/users", json=SIGNUP).status_code == 201
    token = client.sent_mail[-1][2].splitlines()[2]
    assert client.post("/verify-email", json={"token": token}).status_code == 200


def request_reset(client):
    response = client.post("/forgot-password", json={"email": SIGNUP["email"]})
    assert response.status_code == 202
    assert set(response.json()) == {"message"}
    assert client.sent_mail[-1][0] == SIGNUP["email"]
    assert client.sent_mail[-1][1] == "Reset your SkillSwap password"
    return client.sent_mail[-1][2].splitlines()[2]


def start_login(client, credentials):
    response = client.post("/login", data=credentials)
    assert response.status_code == 202
    otp = re.search(r"\b[0-9]{6}\b", client.sent_mail[-1][2]).group()
    return {"challenge_id": response.json()["challenge_id"], "otp": otp}


def test_forgot_password_does_not_reveal_accounts(client):
    assert client.post("/users", json=SIGNUP).status_code == 201
    email_token = client.sent_mail[-1][2].splitlines()[2]
    unverified = client.post("/forgot-password", json={"email": SIGNUP["email"]})
    unknown = client.post("/forgot-password", json={"email": "unknown@example.com"})
    assert unverified.status_code == unknown.status_code == 202
    assert unverified.json() == unknown.json()
    assert len(client.sent_mail) == 1

    assert client.post("/verify-email", json={"token": email_token}).status_code == 200
    request_reset(client)
    repeated = client.post("/forgot-password", json={"email": SIGNUP["email"]})
    assert repeated.status_code == 202
    assert repeated.json() == unknown.json()
    assert len(client.sent_mail) == 2


def test_reset_is_single_use_and_revokes_sessions_and_pending_logins(client, db_engine):
    from models import AuthChallenge

    register_verified_account(client)
    login = client.post("/login/verify", json=start_login(client, LOGIN))
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/me", headers=headers).status_code == 200

    with Session(bind=db_engine) as db:
        challenge = db.query(AuthChallenge).filter_by(purpose="login").one()
        challenge.sent_at = 0
        db.commit()
    pending_login = start_login(client, LOGIN)

    token = request_reset(client)
    assert client.post("/verify-email", json={"token": token}).status_code == 401
    body = {"token": token, "new_password": "next-password"}
    assert client.post("/reset-password", json={**body, "token": token + "wrong"}).status_code == 401
    assert client.post("/reset-password", json=body).status_code == 200
    assert client.sent_mail[-1][1] == "Your SkillSwap password changed"
    assert client.post("/reset-password", json=body).status_code == 401
    assert client.get("/me", headers=headers).status_code == 401
    assert client.post("/login/verify", json=pending_login).status_code == 401
    assert client.post("/login", data=LOGIN).status_code == 401
    new_login = start_login(client, {**LOGIN, "password": body["new_password"]})
    assert client.post("/login/verify", json=new_login).status_code == 200


def test_expired_reset_token_leaves_password_unchanged(client, db_engine):
    from models import AuthChallenge

    register_verified_account(client)
    token = request_reset(client)
    with Session(bind=db_engine) as db:
        challenge = db.query(AuthChallenge).filter_by(purpose="password_reset").one()
        challenge.expires_at = 0
        db.commit()

    assert client.post("/reset-password", json={"token": token, "new_password": "next-password"}).status_code == 401
    assert client.post("/login", data=LOGIN).status_code == 202
