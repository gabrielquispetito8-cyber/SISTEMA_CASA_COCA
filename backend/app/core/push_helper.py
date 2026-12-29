import base64
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session, joinedload

from app.db.database import SessionLocal
from app.models.notificacion import DispositivoFCM, NotificacionAdmin
from app.models.usuario import Rol, Usuario

try:
    import firebase_admin
    from firebase_admin import credentials, messaging

    _FIREBASE_PKG_OK = True
except ImportError:
    firebase_admin = None
    credentials = None
    messaging = None
    _FIREBASE_PKG_OK = False

_firebase_inicializado = False
_firebase_intentado = False


def _asegurar_firebase() -> bool:
    """Inicializa Firebase Admin SDK una sola vez si existe FIREBASE_SERVICE_ACCOUNT_JSON."""
    global _firebase_inicializado, _firebase_intentado

    if _firebase_inicializado:
        return True
    if _firebase_intentado or not _FIREBASE_PKG_OK:
        return False

    _firebase_intentado = True
    raw_cred = (os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON") or "").strip()
    local_json = Path(__file__).resolve().parent.parent.parent / "firebase-service-account.json"

    try:
        if firebase_admin._apps:
            _firebase_inicializado = True
            return True

        cred_obj = None
        if raw_cred:
            if raw_cred.startswith("{"):
                cred_obj = credentials.Certificate(json.loads(raw_cred))
            elif os.path.isfile(raw_cred):
                cred_obj = credentials.Certificate(raw_cred)
            else:
                decoded = base64.b64decode(raw_cred).decode("utf-8")
                cred_obj = credentials.Certificate(json.loads(decoded))
        elif local_json.is_file():
            cred_obj = credentials.Certificate(str(local_json))
        else:
            return False

        firebase_admin.initialize_app(cred_obj)
        _firebase_inicializado = True
        return True
    except Exception:
        return False


def push_disponible() -> bool:
    return _asegurar_firebase()


def obtener_tokens_admins(db: Session) -> List[DispositivoFCM]:
    return (
        db.query(DispositivoFCM)
        .join(Usuario, Usuario.id == DispositivoFCM.usuario_id)
        .join(Rol, Rol.id == Usuario.rol_id)
        .options(joinedload(DispositivoFCM.usuario))
        .filter(
            DispositivoFCM.activo.is_(True),
            Usuario.activo.is_(True),
            Rol.nombre == "ADMIN",
        )
        .all()
    )


def enviar_push_admins(
    db: Session,
    titulo: str,
    cuerpo: str,
    data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Guarda la notificación en la bandeja del Admin y la envía por FCM a sus teléfonos."""
    tipo_evento = str((data or {}).get("tipo") or "GENERAL")[:50]
    try:
        db.add(
            NotificacionAdmin(
                titulo=titulo[:160],
                cuerpo=cuerpo,
                tipo=tipo_evento,
                leida=False,
            )
        )
        db.commit()
    except Exception:
        db.rollback()

    dispositivos = obtener_tokens_admins(db)
    tokens = [d.token for d in dispositivos if d.token]

    if not _asegurar_firebase():
        return {
            "push_configurado": False,
            "enviados": 0,
            "fallidos": 0,
            "tokens_objetivo": len(tokens),
            "detalle": "Falta configurar FIREBASE_SERVICE_ACCOUNT_JSON en el servidor.",
        }

    if not tokens:
        return {
            "push_configurado": True,
            "enviados": 0,
            "fallidos": 0,
            "tokens_objetivo": 0,
            "detalle": "No hay dispositivos de Administrador registrados todavía.",
        }

    data_str = {str(k): str(v) for k, v in (data or {}).items()}
    message = messaging.MulticastMessage(
        notification=messaging.Notification(title=titulo, body=cuerpo),
        data=data_str,
        android=messaging.AndroidConfig(
            priority="high",
            notification=messaging.AndroidNotification(
                channel_id="casa_coca_alertas",
                sound="default",
            ),
        ),
        tokens=tokens,
    )

    try:
        resp = messaging.send_each_for_multicast(message)
        desactivados = 0
        for idx, send_resp in enumerate(resp.responses):
            if not send_resp.success and send_resp.exception is not None:
                err_code = getattr(send_resp.exception, "code", "") or str(send_resp.exception)
                if "UNREGISTERED" in err_code.upper() or "NOT_FOUND" in err_code.upper():
                    dispositivos[idx].activo = False
                    desactivados += 1
        if desactivados > 0:
            db.commit()

        return {
            "push_configurado": True,
            "enviados": resp.success_count,
            "fallidos": resp.failure_count,
            "tokens_objetivo": len(tokens),
            "detalle": "Notificación enviada.",
        }
    except Exception as exc:
        return {
            "push_configurado": True,
            "enviados": 0,
            "fallidos": len(tokens),
            "tokens_objetivo": len(tokens),
            "detalle": f"Error enviando FCM: {exc}",
        }


def enviar_push_admins_segundo_plano(
    titulo: str,
    cuerpo: str,
    data: Optional[Dict[str, Any]] = None,
) -> None:
    """Registra la notificación en BD y ejecuta el envío push sin bloquear el POS."""
    db = SessionLocal()
    try:
        enviar_push_admins(db=db, titulo=titulo, cuerpo=cuerpo, data=data)
    except Exception:
        pass
    finally:
        db.close()
