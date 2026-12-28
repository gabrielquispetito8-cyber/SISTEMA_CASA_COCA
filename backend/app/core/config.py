import os
from pathlib import Path
from dotenv import load_dotenv

# Cargar siempre el archivo .env ubicado en la carpeta backend/
ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(dotenv_path=ENV_PATH)


class Settings:
    PROJECT_NAME: str = "CASA COCA - Sistema de Gestión y POS API"
    VERSION: str = "1.0.0"

    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./tienda_local.db")
    SECRET_KEY: str = os.getenv(
        "SECRET_KEY", "clave_secreta_super_segura_sistema_tienda_2026"
    )
    ALGORITHM: str = os.getenv("ALGORITHM", "HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "480")
    )

    @property
    def sqlalchemy_database_url(self) -> str:
        # Compatibilidad automática con Railway/Supabase y SQLAlchemy 2.1+ usando psycopg2
        url = self.DATABASE_URL
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg2://", 1)
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+psycopg2://", 1)
        return url


settings = Settings()
