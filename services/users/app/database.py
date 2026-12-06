import os
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

# Database SQLite (configurabile via variabile d'ambiente per Docker)
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./users.db")

# Creazione del motore del database
engine = create_engine(DATABASE_URL)

# Sessioni per comunicare con il database
SessionLocal = sessionmaker(
    autocommit=False,  # le modifiche non vengono salvate da sole
    autoflush=False,   # non invia automaticamente le modifiche pendenti al database
    bind=engine
)

# Classe base per i modelli
Base = declarative_base()


# Questa funzione crea una sessione per ogni richiesta
# e la chiude al termine, anche in caso di errore.
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
