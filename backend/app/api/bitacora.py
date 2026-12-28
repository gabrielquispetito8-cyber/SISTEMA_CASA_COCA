from datetime import date
from typing import List, Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.excel_export import (
    ColumnaExcel,
    agregar_hoja_corporativa,
    crear_libro_corporativo,
    formatear_fecha_bolivia,
    respuesta_excel,
)
from app.core.security import require_admin
from app.core.timezone_helper import (
    fecha_actual_bolivia,
    fin_dia_bolivia_utc,
    inicio_dia_bolivia_utc,
)
from app.db.database import get_db
from app.models.bitacora import BitacoraActividad
from app.models.usuario import Usuario
from app.schemas.bitacora import BitacoraActividadOut, ResumenBitacoraOut

router = APIRouter(
    prefix="/api/bitacora",
    tags=["CU05 - Bitácora de Actividades del Sistema (Admin)"],
)


@router.get("/resumen", response_model=ResumenBitacoraOut)
def obtener_resumen_bitacora(
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_admin),
):
    """CU05: Devuelve los indicadores clave (KPIs) de la bitácora de auditoría (Solo ADMIN)."""
    hoy_inicio = inicio_dia_bolivia_utc(fecha_actual_bolivia())

    total_eventos = db.query(func.count(BitacoraActividad.id)).scalar() or 0

    eventos_hoy = (
        db.query(func.count(BitacoraActividad.id))
        .filter(BitacoraActividad.fecha_registro >= hoy_inicio)
        .scalar()
        or 0
    )

    accesos_exitosos = (
        db.query(func.count(BitacoraActividad.id))
        .filter(BitacoraActividad.accion == "INICIO_SESION")
        .scalar()
        or 0
    )

    alertas_criticas = (
        db.query(func.count(BitacoraActividad.id))
        .filter(BitacoraActividad.nivel.in_(["WARNING", "CRITICAL"]))
        .scalar()
        or 0
    )

    return ResumenBitacoraOut(
        total_eventos=int(total_eventos),
        eventos_hoy=int(eventos_hoy),
        accesos_exitosos=int(accesos_exitosos),
        alertas_criticas=int(alertas_criticas),
    )


@router.get("/", response_model=List[BitacoraActividadOut])
def listar_bitacora(
    buscar: Optional[str] = Query(
        default=None, description="Buscar en descripción, acción o usuario"
    ),
    modulo: Optional[str] = Query(
        default=None,
        description="Filtrar por módulo (AUTENTICACION, USUARIOS, VENTAS, CAJA, INVENTARIO, CATALOGO)",
    ),
    nivel: Optional[str] = Query(
        default=None, description="Filtrar por nivel (INFO, SUCCESS, WARNING, CRITICAL)"
    ),
    usuario_id: Optional[int] = Query(default=None),
    fecha_inicio: Optional[date] = Query(default=None),
    fecha_fin: Optional[date] = Query(default=None),
    limite: int = Query(default=150, le=500),
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_admin),
):
    """CU05: Consulta el historial completo de actividades del sistema con filtros avanzados (Solo ADMIN)."""
    query = db.query(BitacoraActividad).options(
        joinedload(BitacoraActividad.usuario).joinedload(Usuario.rol)
    )

    if modulo and modulo.strip() and modulo.upper() != "TODOS":
        query = query.filter(BitacoraActividad.modulo == modulo.strip().upper())

    if nivel and nivel.strip() and nivel.upper() != "TODOS":
        query = query.filter(BitacoraActividad.nivel == nivel.strip().upper())

    if usuario_id is not None:
        query = query.filter(BitacoraActividad.usuario_id == usuario_id)

    if fecha_inicio:
        query = query.filter(
            BitacoraActividad.fecha_registro >= inicio_dia_bolivia_utc(fecha_inicio)
        )

    if fecha_fin:
        query = query.filter(
            BitacoraActividad.fecha_registro <= fin_dia_bolivia_utc(fecha_fin)
        )

    if buscar and buscar.strip():
        patron = f"%{buscar.strip()}%"
        query = query.outerjoin(Usuario, BitacoraActividad.usuario_id == Usuario.id).filter(
            or_(
                BitacoraActividad.descripcion.ilike(patron),
                BitacoraActividad.accion.ilike(patron),
                BitacoraActividad.modulo.ilike(patron),
                Usuario.nombre_completo.ilike(patron),
                Usuario.username.ilike(patron),
            )
        )

    return query.order_by(BitacoraActividad.fecha_registro.desc()).limit(limite).all()


@router.get("/exportar/excel")
def exportar_bitacora_excel(
    buscar: Optional[str] = Query(default=None),
    modulo: Optional[str] = Query(default=None),
    nivel: Optional[str] = Query(default=None),
    usuario_id: Optional[int] = Query(default=None),
    fecha_inicio: Optional[date] = Query(default=None),
    fecha_fin: Optional[date] = Query(default=None),
    limite: int = Query(default=500, le=1000),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
):
    """Exporta el registro de bitácora de auditoría a un archivo Excel (.xlsx) real."""
    eventos = listar_bitacora(
        buscar=buscar,
        modulo=modulo,
        nivel=nivel,
        usuario_id=usuario_id,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        limite=limite,
        db=db,
        _=current_user,
    )

    hoy_str = fecha_actual_bolivia().isoformat()
    wb = crear_libro_corporativo()
    agregar_hoja_corporativa(
        wb=wb,
        nombre_hoja="Bitácora de Auditoría",
        titulo_reporte="BITÁCORA DE ACTIVIDADES Y SEGURIDAD DEL SISTEMA",
        subtitulo=f"Fecha: {fecha_actual_bolivia().strftime('%d/%m/%Y')} | Eventos: {len(eventos)} | Módulo: {modulo or 'TODOS'}",
        columnas=[
            ColumnaExcel("ID", "int", ancho_min=8),
            ColumnaExcel("Fecha y Hora (Bolivia)", "center", ancho_min=20),
            ColumnaExcel("Usuario", "text", ancho_min=22),
            ColumnaExcel("Username", "center", ancho_min=14),
            ColumnaExcel("Rol", "center", ancho_min=12),
            ColumnaExcel("Módulo", "center", ancho_min=16),
            ColumnaExcel("Acción", "center", ancho_min=20),
            ColumnaExcel("Nivel", "center", ancho_min=12),
            ColumnaExcel("IP Origen", "center", ancho_min=15),
            ColumnaExcel("Descripción del Evento", "text", ancho_min=42, ancho_max=60),
        ],
        filas=[
            (
                ev.id,
                formatear_fecha_bolivia(ev.fecha_registro),
                ev.usuario.nombre_completo if ev.usuario else "Sistema",
                ev.usuario.username if ev.usuario else "-",
                ev.usuario.rol.nombre if (ev.usuario and ev.usuario.rol) else "-",
                ev.modulo,
                ev.accion,
                ev.nivel,
                ev.ip_origen or "127.0.0.1",
                ev.descripcion,
            )
            for ev in eventos
        ],
        color_acento="334155",
    )

    return respuesta_excel(wb, f"bitacora_actividades_casa_coca_{hoy_str}.xlsx")
