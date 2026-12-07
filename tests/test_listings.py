from datetime import timedelta
from decimal import Decimal
import re

from sqlalchemy.orm import Session


LISTING = {
    "title": "Python tutoring",
    "description": "One beginner lesson",
    "price": "500.25",
    "delivery_days": 2,
}


def login_headers(client, credentials):
    login = client.post("/login", data=credentials)
    assert login.status_code == 202
    assert "access_token" not in login.json()
    otp = re.search(r"\b[0-9]{6}\b", client.sent_mail[-1][2]).group()
    verified = client.post("/login/verify", json={"challenge_id": login.json()["challenge_id"], "otp": otp})
    assert verified.status_code == 200
    assert verified.json()["token_type"] == "bearer"
    return {"Authorization": f"Bearer {verified.json()['access_token']}"}


def verify_latest_email(client):
    token = client.sent_mail[-1][2].splitlines()[2]
    response = client.post("/verify-email", json={"token": token})
    assert response.status_code == 200


def register_and_login(client, username, role="provider"):
    credentials = {"username": username, "password": "test-password"}
    registration = client.post("/users", json={**credentials, "role": role, "email": f"{username}@example.com"})
    assert registration.status_code == 201
    account = registration.json()
    assert set(account) == {"id", "username", "role"}

    verify_latest_email(client)
    return account["id"], login_headers(client, credentials)


def create_admin_and_login(client, db_engine):
    from router.admin import create_admin

    credentials = {"username": "admin", "password": "test-password"}
    with Session(bind=db_engine) as db:
        admin_id = create_admin(db, **credentials).id
    enrolled = client.post("/email/enroll", json={**credentials, "email": "admin@example.com"})
    assert enrolled.status_code == 202
    verify_latest_email(client)
    return admin_id, login_headers(client, credentials)


def test_listing_crud_lifecycle(client, db_engine):
    from models import ServiceListing

    provider_id, headers = register_and_login(client, "owner")

    response = client.get("/listings")
    assert response.status_code == 200
    assert response.json() == []

    response = client.post("/listings", json=LISTING, headers=headers)
    assert response.status_code == 201
    listing_id = response.json()["id"]
    detail_url = f"/listings/{listing_id}"

    with Session(bind=db_engine) as db:
        listing = db.query(ServiceListing).filter(ServiceListing.id == listing_id).one()
        assert listing.provider_id == provider_id
        assert listing.price == Decimal("500.25")

    response = client.get("/listings")
    assert response.status_code == 200
    assert [listing["id"] for listing in response.json()] == [listing_id]

    response = client.get(detail_url)
    assert response.status_code == 200
    assert response.json()["title"] == LISTING["title"]
    assert response.json()["provider_id"] == provider_id

    response = client.patch(detail_url, json={"title": "Advanced Python"}, headers=headers)
    assert response.status_code == 200
    with Session(bind=db_engine) as db:
        listing = db.query(ServiceListing).filter(ServiceListing.id == listing_id).one()
        assert listing.title == "Advanced Python"
        assert listing.description == LISTING["description"]
        assert listing.delivery_days == LISTING["delivery_days"]

    response = client.delete(detail_url, headers=headers)
    assert response.status_code == 204
    assert response.content == b""
    assert client.get(detail_url).status_code == 404
    with Session(bind=db_engine) as db:
        assert db.query(ServiceListing).count() == 0


def test_invalid_listing_and_missing_id(client):
    _, headers = register_and_login(client, "owner")

    response = client.post("/listings", json={**LISTING, "delivery_days": 0}, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "delivery_days"]
    assert client.get("/listings").json() == []

    missing_url = "/listings/999"
    assert client.get(missing_url).status_code == 404
    assert client.patch(missing_url, json={"title": "Updated"}, headers=headers).status_code == 404
    assert client.delete(missing_url, headers=headers).status_code == 404


def test_listing_permissions(client):
    _, owner_headers = register_and_login(client, "owner")
    _, other_headers = register_and_login(client, "other_provider")
    _, customer_headers = register_and_login(client, "customer", role="customer")

    assert client.post("/listings", json=LISTING).status_code == 401
    assert client.post("/listings", json=LISTING, headers=customer_headers).status_code == 403

    created = client.post("/listings", json=LISTING, headers=owner_headers)
    assert created.status_code == 201
    detail_url = f"/listings/{created.json()['id']}"

    response = client.patch(detail_url, json={"title": "Changed"}, headers=other_headers)
    assert response.status_code == 403
    assert client.delete(detail_url, headers=other_headers).status_code == 403
    response = client.get(detail_url)
    assert response.status_code == 200
    assert response.json()["title"] == LISTING["title"]


def test_me_accepts_regular_users_and_admins(client, db_engine):
    user_id, user_headers = register_and_login(client, "student", role="customer")
    admin_id, admin_headers = create_admin_and_login(client, db_engine)

    response = client.get("/me", headers=user_headers)
    assert response.status_code == 200
    assert response.json() == {"id": user_id, "username": "student", "role": "customer"}

    response = client.get("/me", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"id": admin_id, "username": "admin", "role": "admin"}


def test_admin_signup_requires_the_setup_key(client, monkeypatch):
    credentials = {"username": "swagger_admin", "password": "test-password"}
    signup = {**credentials, "email": "swagger-admin@example.com"}
    setup_headers = {"X-Admin-Setup-Key": "test-setup-key"}

    monkeypatch.delenv("ADMIN_SETUP_KEY", raising=False)
    assert client.post("/admin/users", json=signup, headers=setup_headers).status_code == 403

    monkeypatch.setenv("ADMIN_SETUP_KEY", "test-setup-key")
    _, regular_headers = register_and_login(client, "regular", role="customer")
    assert client.post("/admin/users", json=signup, headers=regular_headers).status_code == 403
    assert client.post(
        "/admin/users", json=signup, headers={"X-Admin-Setup-Key": "wrong-key"}
    ).status_code == 403

    response = client.post("/admin/users", json=signup, headers=setup_headers)
    assert response.status_code == 201
    account = response.json()
    assert isinstance(account["id"], int)
    assert account == {"id": account["id"], "username": "swagger_admin", "role": "admin"}
    verify_latest_email(client)
    admin_headers = login_headers(client, credentials)
    assert client.get("/me", headers=admin_headers).json()["role"] == "admin"
    assert client.post("/admin/users", json=signup, headers=setup_headers).status_code == 409


def test_only_admin_can_moderate_listings(client, db_engine):
    from models import User

    _, owner_headers = register_and_login(client, "owner")
    admin_id, admin_headers = create_admin_and_login(client, db_engine)
    signup = client.post("/users", json={
        "username": "other_admin", "password": "123", "role": "admin", "email": "other-admin@example.com",
    })
    assert signup.status_code == 422

    created = client.post("/listings", json=LISTING, headers=owner_headers)
    assert created.status_code == 201
    listing_id = created.json()["id"]
    admin_url = f"/admin/listings/{listing_id}"
    detail_url = f"/listings/{listing_id}"

    response = client.delete(admin_url, headers=owner_headers)
    assert response.status_code == 403
    assert response.json()["detail"] == "Admin access required"
    assert client.get(detail_url).status_code == 200

    response = client.delete(admin_url, headers=admin_headers)
    assert response.status_code == 204
    assert response.content == b""
    assert client.get(detail_url).status_code == 404
    assert client.delete(admin_url, headers=admin_headers).status_code == 404

    with Session(bind=db_engine) as db:
        admin = db.query(User).filter(User.id == admin_id).one()
        admin.role = "customer"
        db.commit()

    assert client.delete(admin_url, headers=admin_headers).status_code == 403


def test_protected_routes_reject_invalid_authentication(client, db_engine):
    from models import User
    from router.auth import create_access_token

    user_id, deleted_user_headers = register_and_login(client, "student", role="customer")
    expired_token = create_access_token("student", user_id, "customer", timedelta(minutes=-1))
    with Session(bind=db_engine) as db:
        user = db.query(User).filter(User.id == user_id).one()
        db.delete(user)
        db.commit()

    for headers in (
        {},
        {"Authorization": "Bearer invalid-token"},
        {"Authorization": f"Bearer {expired_token}"},
        deleted_user_headers,
    ):
        profile = client.get("/me", headers=headers)
        moderation = client.delete("/admin/listings/999", headers=headers)
        for response in (profile, moderation):
            assert response.status_code == 401
            assert response.json()["detail"]
