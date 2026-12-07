import re

from sqlalchemy.orm import Session


SIGNUP = {"username": "student", "password": "sample-password", "email": "student@example.com"}
LOGIN = {"username": SIGNUP["email"], "password": SIGNUP["password"]}


def register_and_get_token(client):
    assert client.post("/users", json=SIGNUP).status_code == 201
    assert client.sent_mail[-1][0] == SIGNUP["email"]
    return client.sent_mail[-1][2].splitlines()[2]


def begin_login(client):
    response = client.post("/login", data=LOGIN)
    assert response.status_code == 202
    assert "access_token" not in response.json()
    assert client.sent_mail[-1][0] == SIGNUP["email"]
    otp = re.search(r"\b[0-9]{6}\b", client.sent_mail[-1][2]).group()
    return {"challenge_id": response.json()["challenge_id"], "otp": otp}


def test_email_verification_and_otp_are_required_and_single_use(client):
    email_token = register_and_get_token(client)
    assert client.post("/login", data=LOGIN).status_code == 403
    assert client.post("/login", data={**LOGIN, "password": "wrong"}).status_code == 401
    assert client.post("/verify-email", json={"token": email_token + "wrong"}).status_code == 401
    assert client.post("/verify-email", json={"token": email_token}).status_code == 200
    assert client.post("/verify-email", json={"token": email_token}).status_code == 401

    login_code = begin_login(client)
    assert client.post("/login", data=LOGIN).status_code == 429
    assert client.get("/me", headers={"Authorization": f"Bearer {login_code['challenge_id']}"}).status_code == 401
    response = client.post("/login/verify", json=login_code)
    assert response.status_code == 200
    access_token = response.json()["access_token"]
    assert client.get("/me", headers={"Authorization": f"Bearer {access_token}"}).status_code == 200
    assert client.post("/login/verify", json=login_code).status_code == 401


def test_wrong_codes_lock_the_challenge_and_expired_codes_fail(client, db_engine):
    from models import AuthChallenge

    token = register_and_get_token(client)
    assert client.post("/verify-email", json={"token": token}).status_code == 200
    login_code = begin_login(client)

    wrong_otp = "000000" if login_code["otp"] != "000000" else "111111"
    for _ in range(5):
        response = client.post("/login/verify", json={**login_code, "otp": wrong_otp})
        assert response.status_code == 401
    assert client.post("/login/verify", json=login_code).status_code == 401

    with Session(bind=db_engine) as db:
        challenge = db.query(AuthChallenge).filter_by(purpose="login").one()
        challenge.sent_at = 0
        db.commit()

    new_code = begin_login(client)
    assert new_code["challenge_id"] != login_code["challenge_id"]
    assert client.post("/login/verify", json=login_code).status_code == 401
    with Session(bind=db_engine) as db:
        challenge = db.query(AuthChallenge).filter_by(purpose="login").one()
        challenge.expires_at = 0
        db.commit()

    assert client.post("/login/verify", json=new_code).status_code == 401
