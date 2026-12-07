import os
from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from auth_codes import lock_user
from models import ServiceListing
from router import auth


router = APIRouter(prefix="/admin", tags=["admin"])
user_dependency = Annotated[dict, Depends(auth.get_current_user)]


class CreateAdmin(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)
    email: auth.EmailAddress


def create_admin(db, username, password):
    if not username or not password:
        raise ValueError("Username and password are required.")

    return auth.register_account(db, username, password, "admin")


@router.post("/users", status_code=201)
def create_admin_user(
    db: auth.db_dependency,
    new_admin: CreateAdmin,
    setup_key: Annotated[str | None, Header(alias="X-Admin-Setup-Key")] = None,
):
    expected_key = os.getenv("ADMIN_SETUP_KEY")
    if not expected_key or not setup_key or not compare_digest(
        expected_key.encode("utf-8"), setup_key.encode("utf-8")
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing admin setup key")

    admin = auth.register_account(db, new_admin.username, new_admin.password, "admin", new_admin.email)
    auth.send_verification(db, lock_user(db, admin.id))

    return {"id": admin.id, "username": admin.username, "role": admin.role}


@router.delete("/listings/{listing_id}", status_code=204)
def delete_listing_as_admin(user: user_dependency, db: auth.db_dependency, listing_id: int):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    listing = db.query(ServiceListing).filter(ServiceListing.id == listing_id).first()
    if listing is None:
        raise HTTPException(status_code=404, detail="Listing not found")

    db.delete(listing)
    db.commit()
