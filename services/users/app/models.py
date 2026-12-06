from sqlalchemy import Column, Integer, String
from services.users.app.database import Base


class User(Base):
    __tablename__ = "users"
    # sqlite_autoincrement impedisce a SQLite di riutilizzare l'id di un utente cancellato
    __table_args__ = {"sqlite_autoincrement": True}

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    pwd = Column(String, nullable=False)
