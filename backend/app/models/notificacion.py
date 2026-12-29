from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from app.db.database import Base


class DispositivoFCM(Base):
    """Tokens Firebase Cloud Messaging (FCM) registrados para notificaciones push."""

    __tablename__ = "dispositivos_fcm"

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    token = Column(String(512), unique=True, nullable=False, index=True)
    plataforma = Column(String(30), default="android", nullable=False)
    activo = Column(Boolean, default=True, nullable=False)
    fecha_actualizacion = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    usuario = relationship("Usuario")
