from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

# Zona horaria oficial de Bolivia (BOT = UTC-4, sin horario de verano)
BOLIVIA_TZ = timezone(timedelta(hours=-4))


def fecha_actual_bolivia() -> date:
    """Devuelve la fecha calendario actual en hora de Bolivia (UTC-4)."""
    return datetime.now(BOLIVIA_TZ).date()


def inicio_dia_bolivia_utc(fecha: date) -> datetime:
    """Convierte las 00:00:00 hora de Bolivia de una fecha a UTC."""
    return datetime.combine(fecha, time.min, tzinfo=BOLIVIA_TZ).astimezone(timezone.utc)


def fin_dia_bolivia_utc(fecha: date) -> datetime:
    """Convierte las 23:59:59.999999 hora de Bolivia de una fecha a UTC."""
    return datetime.combine(fecha, time.max, tzinfo=BOLIVIA_TZ).astimezone(timezone.utc)


def parsear_fecha_iso(valor: Optional[str]) -> Optional[date]:
    """Parsea una fecha YYYY-MM-DD de forma segura; devuelve None si viene vacía o inválida."""
    if not valor or not isinstance(valor, str):
        return None
    limpio = valor.strip()[:10]
    if not limpio:
        return None
    try:
        return date.fromisoformat(limpio)
    except ValueError:
        return None
