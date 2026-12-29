from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.push_helper import enviar_push_admins, obtener_tokens_admins, push_disponible
from app.core.security import require_admin
from app.db.database import get_db
from app.models.notificacion import DispositivoFCM
from app.models.usuario import Usuario

router = APIRouter(prefix="/api/notificaciones", tags=["Notificaciones Push Móvil (Admin)"])


class RegistroDispositivoIn(BaseModel):
    token: str = Field(..., min_length=10, max_length=512)
    plataforma: Optional[str] = Field(default="android", max_length=30)


@router.get("/estado")
def estado_notificaciones(
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_admin),
):
    """Indica si Firebase Push está configurado en el servidor y cuántos dispositivos hay activos."""
    activos = len(obtener_tokens_admins(db))
    return {
        "push_configurado": push_disponible(),
        "dispositivos_activos": activos,
    }


@router.post("/registrar-dispositivo", status_code=status.HTTP_200_OK)
def registrar_dispositivo_fcm(
    datos: RegistroDispositivoIn,
    db: Session = Depends(get_db),
    admin_actual: Usuario = Depends(require_admin),
):
    """Registra o reactiva el token FCM del teléfono del Administrador."""
    token_limpio = datos.token.strip()
    if not token_limpio:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El token FCM es obligatorio.",
        )

    existente = db.query(DispositivoFCM).filter(DispositivoFCM.token == token_limpio).first()
    if existente:
        existente.usuario_id = admin_actual.id
        existente.plataforma = (datos.plataforma or "android").strip().lower()
        existente.activo = True
        existente.fecha_actualizacion = datetime.now(timezone.utc)
    else:
        existente = DispositivoFCM(
            usuario_id=admin_actual.id,
            token=token_limpio,
            plataforma=(datos.plataforma or "android").strip().lower(),
            activo=True,
        )
        db.add(existente)

    db.commit()
    return {
        "ok": True,
        "mensaje": "Dispositivo registrado para notificaciones push.",
        "push_configurado": push_disponible(),
    }


@router.delete("/registrar-dispositivo", status_code=status.HTTP_200_OK)
def desactivar_dispositivo_fcm(
    token: str,
    db: Session = Depends(get_db),
    admin_actual: Usuario = Depends(require_admin),
):
    """Desactiva el token FCM al cerrar sesión en la app móvil."""
    disp = (
        db.query(DispositivoFCM)
        .filter(
            DispositivoFCM.token == token.strip(),
            DispositivoFCM.usuario_id == admin_actual.id,
        )
        .first()
    )
    if disp:
        disp.activo = False
        db.commit()
    return {"ok": True}


@router.post("/probar")
def probar_notificacion_push(
    db: Session = Depends(get_db),
    admin_actual: Usuario = Depends(require_admin),
):
    """Envía una notificación push de prueba a todos los celulares Admin registrados."""
    return enviar_push_admins(
        db=db,
        titulo="CASA COCA • Prueba Push",
        cuerpo=f"Notificación en segundo plano activa para {admin_actual.nombre_completo}.",
        data={"tipo": "PRUEBA"},
    )
