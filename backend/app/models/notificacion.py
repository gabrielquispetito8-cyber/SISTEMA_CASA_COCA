from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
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


class NotificacionAdmin(Base):
    """Historial persistente de notificaciones enviadas al panel móvil de Administración."""

    __tablename__ = "notificaciones_admin"

    id = Column(Integer, primary_key=True, index=True)
    titulo = Column(String(160), nullable=False)
    cuerpo = Column(Text, nullable=False)
    tipo = Column(String(50), default="GENERAL", nullable=False, index=True)
    leida = Column(Boolean, default=False, nullable=False, index=True)
    fecha_creacion = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )
