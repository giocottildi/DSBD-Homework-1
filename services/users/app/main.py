import hashlib
import os

from fastapi import FastAPI, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from services.users.app.database import Base, engine, get_db
from services.users.app.models import User
from services.users.app.schemas import UserCreate, UserResponse

# Creazione delle tabelle mancanti
Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Users Service",
    description="Microservizio per la gestione degli utenti",
    version="1.0.0"
)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    pwd_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}:{pwd_hash.hex()}"


@app.get("/")
def home():
    return {"message": "Users Service is running!"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
def create_user(user: UserCreate, db: Session = Depends(get_db)):
    existing_user = db.query(User).filter(
        User.email == user.email
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Email già registrata"
        )

    new_user = User(
        email=user.email,
        name=user.name,
        pwd=hash_password(user.pwd)
    )
    db.add(new_user)
    try:
        db.commit()
        db.refresh(new_user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Email già registrata"
        )

    return new_user


@app.get("/users/{email}/exists")
def user_exists(email: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(
        User.email == email
    ).first()

    return {
        "email": email,
        "exists": user is not None
    }


@app.delete("/users/{email}")
def delete_user(email: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(
        User.email == email
    ).first()
    if user is None:
        raise HTTPException(
            status_code=404,
            detail="Utente non trovato"
        )
    db.delete(user)
    db.commit()
    return {
        "message": "Utente eliminato correttamente",
        "email": email
    }


@app.get("/users/id/{user_id}/exists")
def user_exists_by_id(user_id: int, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()

    return {
        "user_id": user_id,
        "exists": user is not None
    }
