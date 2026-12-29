from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
import uuid
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.core.bitacora_helper import registrar_evento_bitacora
from app.core.push_helper import enviar_push_admins_segundo_plano
from app.core.excel_export import (
    ColumnaExcel,
    agregar_hoja_corporativa,
    crear_libro_corporativo,
    formatear_fecha_bolivia,
    respuesta_excel,
)
from app.core.security import require_admin, require_empleado_or_admin
from app.core.timezone_helper import (
    BOLIVIA_TZ,
    fecha_actual_bolivia,
    fin_dia_bolivia_utc,
    inicio_dia_bolivia_utc,
    parsear_fecha_iso,
)
from app.db.database import get_db
from app.models.catalogo import Producto
from app.models.inventario import MovimientoInventario
from app.models.usuario import Usuario
from app.models.venta import Cliente, DetalleVenta, SesionCaja, Venta
from app.schemas.venta import ClienteCreate, ClienteOut, VentaCreate, VentaOut

router = APIRouter(prefix="/api/ventas", tags=["Ventas y Punto de Venta (POS)"])


# =============================================================================
# GESTIÓN DE CLIENTES EN MOSTRADOR
# =============================================================================
@router.get("/clientes", response_model=List[ClienteOut])
def listar_clientes(
    buscar: Optional[str] = Query(default=None, description="Buscar por NIT/CI o nombre"),
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_empleado_or_admin),
):
    """Permite al empleado buscar clientes por documento o nombre al facturar."""
    query = db.query(Cliente)
    if buscar:
        patron = f"%{buscar.strip()}%"
        query = query.filter(
            (Cliente.documento_identidad.ilike(patron))
            | (Cliente.nombre_completo.ilike(patron))
        )
    return query.order_by(Cliente.id).limit(50).all()


@router.post(
    "/clientes", response_model=ClienteOut, status_code=status.HTTP_201_CREATED
)
def registrar_cliente(
    datos: ClienteCreate,
    db: Session = Depends(get_db),
    _: Usuario = Depends(require_empleado_or_admin),
):
    """Registra un nuevo cliente rápidamente desde el Punto de Venta."""
    existente = (
        db.query(Cliente)
        .filter(Cliente.documento_identidad == datos.documento_identidad)
        .first()
    )
    if existente:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Ya existe un cliente registrado con ese documento (NIT/CI)",
        )
    cliente = Cliente(**datos.model_dump())
    db.add(cliente)
    db.commit()
    db.refresh(cliente)
    return cliente


# =============================================================================
# REGISTRO Y CONSULTA DE VENTAS (POS)
# =============================================================================
@router.post("/", response_model=VentaOut, status_code=status.HTTP_201_CREATED)
def registrar_venta(
    datos: VentaCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_empleado_or_admin),
):
    """
    Registra una venta completa en el Punto de Venta (POS):
    1. Verifica que haya productos en el carrito y stock suficiente.
    2. Descuenta el stock de cada producto automáticamente.
    3. Guarda el precio de venta y el costo histórico para reportes exactos de ganancia.
    4. Registra cada salida en el Kardex (movimientos_inventario).
    5. Si el empleado tiene una sesión de caja abierta, suma el importe a su turno.
    """
    if not datos.items:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La venta debe incluir al menos un producto.",
        )

    # Buscar sesión de caja abierta del usuario
    sesion_caja = (
        db.query(SesionCaja)
        .filter(
            SesionCaja.usuario_id == current_user.id,
            SesionCaja.estado == "ABIERTA",
        )
        .first()
    )

    # Validar que un empleado no pueda vender si la caja no está abierta
    if current_user.rol and current_user.rol.nombre == "EMPLEADO" and not sesion_caja:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No puedes realizar una venta porque tu caja está cerrada. Debes abrir tu turno de caja en el módulo de Caja y Movimientos antes de comenzar a vender.",
        )

    fecha_str = datetime.now(BOLIVIA_TZ).strftime("%Y%m%d")
    comprobante_temporal = f"TMP-{uuid.uuid4().hex[:20]}"

    subtotal_acumulado = Decimal("0.00")
    detalles_a_crear: List[DetalleVenta] = []
    movimientos_pendientes: List[dict] = []
    alertas_stock_bajo: List[str] = []

    for item in datos.items:
        producto = (
            db.query(Producto)
            .filter(Producto.id == item.producto_id, Producto.activo.is_(True))
            .with_for_update()
            .first()
        )
        if not producto:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"El producto con ID {item.producto_id} no existe o está inactivo.",
            )
        is_paquete = (item.tipo_empaque or "").upper() == "PAQUETE" and (
            producto.tiene_paquete or (producto.unidades_por_paquete and producto.unidades_por_paquete > 1)
        )
        factor = max(1, producto.unidades_por_paquete or 1) if is_paquete else 1
        unidades_reales = item.cantidad * factor

        if producto.stock_actual < unidades_reales:
            tipo_desc = f"{item.cantidad} {producto.nombre_paquete or 'paquete(s)'} ({unidades_reales} uds)" if is_paquete else f"{item.cantidad} uds"
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Stock insuficiente para '{producto.nombre}'. "
                    f"Disponible: {producto.stock_actual} uds., Solicitado: {tipo_desc}."
                ),
            )

        if item.precio_unitario is not None and item.precio_unitario > Decimal("0.00"):
            precio_unit = Decimal(str(item.precio_unitario))
        elif is_paquete and producto.precio_paquete_venta:
            precio_unit = Decimal(str(producto.precio_paquete_venta))
        else:
            precio_unit = Decimal(str(producto.precio_venta))

        if is_paquete and producto.precio_paquete_compra:
            costo_unit = Decimal(str(producto.precio_paquete_compra))
        else:
            costo_unit = Decimal(str(producto.precio_compra or 0)) * factor

        desc_linea = Decimal(str(item.descuento_linea))
        subtotal_linea = (precio_unit * item.cantidad) - desc_linea

        if subtotal_linea < Decimal("0.00"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"El descuento en '{producto.nombre}' no puede superar el precio.",
            )

        stock_anterior = producto.stock_actual
        producto.stock_actual -= unidades_reales
        if producto.stock_actual <= (producto.stock_minimo or 0):
            alertas_stock_bajo.append(f"{producto.nombre} ({producto.stock_actual} uds.)")

        subtotal_acumulado += subtotal_linea

        detalles_a_crear.append(
            DetalleVenta(
                producto_id=producto.id,
                cantidad=item.cantidad,
                precio_unitario=precio_unit,
                costo_unitario=costo_unit,
                descuento_linea=desc_linea,
                subtotal_linea=subtotal_linea,
                tipo_empaque="PAQUETE" if is_paquete else "UNIDAD",
                unidades_empaque=factor,
                cantidad_empaque=item.cantidad,
            )
        )

        ref_empaque = f" ({item.cantidad} {producto.nombre_paquete or 'paq.'} x{factor} uds)" if is_paquete else ""
        movimientos_pendientes.append(
            {
                "producto_id": producto.id,
                "usuario_id": current_user.id,
                "tipo_movimiento": "VENTA",
                "cantidad": unidades_reales,
                "stock_anterior": stock_anterior,
                "stock_resultante": producto.stock_actual,
                "ref_empaque": ref_empaque,
            }
        )

    descuento_global = Decimal(str(datos.descuento_global))
    impuestos = Decimal(str(datos.impuestos))
    total_venta = subtotal_acumulado - descuento_global + impuestos

    if total_venta < Decimal("0.00"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El total de la venta no puede ser negativo.",
        )

    nueva_venta = Venta(
        numero_comprobante=comprobante_temporal,
        sesion_caja_id=sesion_caja.id if sesion_caja else None,
        usuario_id=current_user.id,
        cliente_id=datos.cliente_id,
        subtotal=subtotal_acumulado,
        descuento=descuento_global,
        impuestos=impuestos,
        total=total_venta,
        metodo_pago=datos.metodo_pago.upper(),
        estado="COMPLETADA",
        detalles=detalles_a_crear,
    )

    db.add(nueva_venta)
    db.flush()  # Asigna el ID atómico de BD antes de generar el correlativo final

    numero_comprobante = f"V-{fecha_str}-{nueva_venta.id:05d}"
    nueva_venta.numero_comprobante = numero_comprobante

    for mov in movimientos_pendientes:
        db.add(
            MovimientoInventario(
                producto_id=mov["producto_id"],
                usuario_id=mov["usuario_id"],
                tipo_movimiento=mov["tipo_movimiento"],
                cantidad=mov["cantidad"],
                stock_anterior=mov["stock_anterior"],
                stock_resultante=mov["stock_resultante"],
                referencia=f"Venta {numero_comprobante}{mov['ref_empaque']}",
            )
        )

    # Actualizar acumulados en la sesión de caja abierta
    if sesion_caja:
        if nueva_venta.metodo_pago == "EFECTIVO":
            sesion_caja.total_ventas_efectivo = Decimal(
                str(sesion_caja.total_ventas_efectivo)
            ) + total_venta
        else:
            sesion_caja.total_ventas_otros = Decimal(
                str(sesion_caja.total_ventas_otros)
            ) + total_venta
        sesion_caja.monto_final_esperado = (
            Decimal(str(sesion_caja.monto_inicial))
            + Decimal(str(sesion_caja.total_ventas_efectivo))
            + sesion_caja.total_ingresos
            - sesion_caja.total_egresos
        )

    # Registrar auditoría en la misma transacción (sin commit separado)
    registrar_evento_bitacora(
        db=db,
        modulo="VENTAS",
        accion="REGISTRAR_VENTA",
        descripcion=f"Venta {numero_comprobante} registrada por '{current_user.nombre_completo}' por un total de Bs. {total_venta} ({nueva_venta.metodo_pago}).",
        usuario_id=current_user.id,
        nivel="SUCCESS",
        commit=False,
    )

    # Un solo commit atómico para venta, detalles, movimientos, sesión de caja y bitácora
    db.commit()

    # Cargar la venta completa con todas sus relaciones para la respuesta
    venta_db = (
        db.query(Venta)
        .options(
            joinedload(Venta.detalles).joinedload(DetalleVenta.producto),
            joinedload(Venta.cliente),
            joinedload(Venta.usuario),
        )
        .filter(Venta.id == nueva_venta.id)
        .first()
    )

    background_tasks.add_task(
        enviar_push_admins_segundo_plano,
        f"Nueva venta • Bs. {total_venta:.2f}",
        f"{numero_comprobante} ({nueva_venta.metodo_pago}) por {current_user.nombre_completo}.",
        {"tipo": "NUEVA_VENTA", "venta_id": nueva_venta.id},
    )
    if alertas_stock_bajo:
        background_tasks.add_task(
            enviar_push_admins_segundo_plano,
            "Alerta de Stock Bajo",
            "Reponer: " + ", ".join(alertas_stock_bajo[:3]),
            {"tipo": "STOCK_BAJO"},
        )
    return venta_db


@router.get("/", response_model=List[VentaOut])
def listar_ventas(
    limite: int = Query(default=100, le=500),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_empleado_or_admin),
):
    """
    Si es EMPLEADO: devuelve sus ventas realizadas.
    Si es ADMIN: devuelve todas las ventas de la tienda.
    """
    query = (
        db.query(Venta)
        .options(
            joinedload(Venta.detalles).joinedload(DetalleVenta.producto),
            joinedload(Venta.cliente),
            joinedload(Venta.usuario),
        )
    )
    if current_user.rol.nombre != "ADMIN":
        query = query.filter(Venta.usuario_id == current_user.id)
    return query.order_by(Venta.fecha_venta.desc()).limit(limite).all()


@router.get("/exportar/excel")
def exportar_ventas_excel(
    buscar: Optional[str] = Query(default=None),
    estado: Optional[str] = Query(default=None),
    fecha_desde: Optional[str] = Query(default=None),
    fecha_hasta: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_empleado_or_admin),
):
    """Exporta el historial de ventas filtrado a un archivo Excel (.xlsx) real."""
    query = db.query(Venta).options(
        joinedload(Venta.detalles).joinedload(DetalleVenta.producto),
        joinedload(Venta.cliente),
        joinedload(Venta.usuario),
    )
    if current_user.rol.nombre != "ADMIN":
        query = query.filter(Venta.usuario_id == current_user.id)

    if estado and estado.upper() != "TODAS":
        query = query.filter(Venta.estado == estado.upper())

    dt_desde = parsear_fecha_iso(fecha_desde)
    if dt_desde:
        query = query.filter(Venta.fecha_venta >= inicio_dia_bolivia_utc(dt_desde))

    dt_hasta = parsear_fecha_iso(fecha_hasta)
    if dt_hasta:
        query = query.filter(Venta.fecha_venta <= fin_dia_bolivia_utc(dt_hasta))

    if buscar and buscar.strip():
        patron = f"%{buscar.strip()}%"
        query = query.outerjoin(Venta.cliente).outerjoin(Venta.usuario).filter(
            or_(
                Venta.numero_comprobante.ilike(patron),
                Cliente.nombre_completo.ilike(patron),
                Cliente.documento_identidad.ilike(patron),
                Usuario.nombre_completo.ilike(patron),
            )
        )

    ventas_db = query.order_by(Venta.fecha_venta.desc()).limit(500).all()

    hoy_str = fecha_actual_bolivia().isoformat()
    wb = crear_libro_corporativo()
    agregar_hoja_corporativa(
        wb=wb,
        nombre_hoja="Historial de Ventas",
        titulo_reporte="HISTORIAL Y SUPERVISIÓN DE VENTAS (POS)",
        subtitulo=f"Fecha de exportación: {fecha_actual_bolivia().strftime('%d/%m/%Y')} | Registros: {len(ventas_db)} | Estado: {estado or 'TODAS'}",
        columnas=[
            ColumnaExcel("N° Comprobante", "center", ancho_min=18),
            ColumnaExcel("Fecha y Hora (Bolivia)", "center", ancho_min=20),
            ColumnaExcel("Cajero", "text", ancho_min=20),
            ColumnaExcel("Cliente", "text", ancho_min=22),
            ColumnaExcel("NIT / CI", "center", ancho_min=14),
            ColumnaExcel("Método Pago", "center", ancho_min=14),
            ColumnaExcel("Subtotal (Bs.)", "money", sumar=True, ancho_min=16),
            ColumnaExcel("Descuento (Bs.)", "money", sumar=True, ancho_min=16),
            ColumnaExcel("Total (Bs.)", "money", sumar=True, ancho_min=16),
            ColumnaExcel("Estado", "center", ancho_min=14),
        ],
        filas=[
            (
                v.numero_comprobante,
                formatear_fecha_bolivia(v.fecha_venta),
                v.usuario_nombre or "Cajero",
                v.cliente_nombre or "Cliente Mostrador",
                v.cliente_documento or "S/N",
                v.metodo_pago,
                v.subtotal if v.estado == "COMPLETADA" else 0,
                v.descuento if v.estado == "COMPLETADA" else 0,
                v.total if v.estado == "COMPLETADA" else 0,
                v.estado,
            )
            for v in ventas_db
        ],
        color_acento="2563EB",
    )

    return respuesta_excel(wb, f"historial_ventas_casa_coca_{hoy_str}.xlsx")


@router.get("/{venta_id}", response_model=VentaOut)
def obtener_venta(
    venta_id: int,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_empleado_or_admin),
):
    """Obtiene los detalles completos de una venta por su ID."""
    venta = (
        db.query(Venta)
        .options(
            joinedload(Venta.detalles).joinedload(DetalleVenta.producto),
            joinedload(Venta.cliente),
            joinedload(Venta.usuario),
        )
        .filter(Venta.id == venta_id)
        .first()
    )
    if not venta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"La venta con ID #{venta_id} no existe.",
        )
    if current_user.rol.nombre != "ADMIN" and venta.usuario_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para ver los detalles de la venta de otro usuario.",
        )
    return venta


@router.post("/{venta_id}/anular", response_model=VentaOut)
def anular_venta(
    venta_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(require_admin),
):
    """Anula una venta y reintegra automáticamente los productos al stock (Solo ADMIN)."""
    venta = (
        db.query(Venta)
        .options(
            joinedload(Venta.detalles).joinedload(DetalleVenta.producto),
            joinedload(Venta.cliente),
            joinedload(Venta.usuario),
        )
        .filter(Venta.id == venta_id)
        .first()
    )
    if not venta:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Venta no encontrada",
        )
    if venta.estado == "ANULADA":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Esta venta ya fue anulada previamente",
        )

    for detalle in venta.detalles:
        producto = (
            db.query(Producto)
            .filter(Producto.id == detalle.producto_id)
            .with_for_update()
            .first()
        )
        if producto:
            factor = max(1, getattr(detalle, "unidades_empaque", 1) or 1)
            es_paquete = (getattr(detalle, "tipo_empaque", "UNIDAD") or "UNIDAD").upper() == "PAQUETE"
            unidades_reales = detalle.cantidad * (factor if es_paquete else 1)

            stock_ant = producto.stock_actual
            producto.stock_actual += unidades_reales
            ref_pkg = (
                f" ({detalle.cantidad} {producto.nombre_paquete or 'paq.'} x{factor} uds)"
                if es_paquete
                else ""
            )
            db.add(
                MovimientoInventario(
                    producto_id=producto.id,
                    usuario_id=current_user.id,
                    tipo_movimiento="ANULACION",
                    cantidad=unidades_reales,
                    stock_anterior=stock_ant,
                    stock_resultante=producto.stock_actual,
                    referencia=f"Anulación de {venta.numero_comprobante}{ref_pkg}",
                )
            )

    # Si la venta pertenece a una caja que sigue ABIERTA, revertir el importe de sus totales
    if venta.sesion_caja_id:
        sesion_caja = (
            db.query(SesionCaja)
            .options(joinedload(SesionCaja.movimientos))
            .filter(SesionCaja.id == venta.sesion_caja_id)
            .first()
        )
        if sesion_caja and sesion_caja.estado == "ABIERTA":
            total_anulado = Decimal(str(venta.total or "0.00"))
            if (venta.metodo_pago or "").upper() == "EFECTIVO":
                sesion_caja.total_ventas_efectivo = max(
                    Decimal("0.00"),
                    Decimal(str(sesion_caja.total_ventas_efectivo)) - total_anulado,
                )
            else:
                sesion_caja.total_ventas_otros = max(
                    Decimal("0.00"),
                    Decimal(str(sesion_caja.total_ventas_otros)) - total_anulado,
                )
            sesion_caja.monto_final_esperado = (
                Decimal(str(sesion_caja.monto_inicial))
                + Decimal(str(sesion_caja.total_ventas_efectivo))
                + sesion_caja.total_ingresos
                - sesion_caja.total_egresos
            )

    venta.estado = "ANULADA"
    registrar_evento_bitacora(
        db=db,
        modulo="VENTAS",
        accion="ANULAR_VENTA",
        descripcion=f"El administrador '{current_user.nombre_completo}' anuló la venta {venta.numero_comprobante} (Bs. {venta.total}) y reintegró el stock.",
        usuario_id=current_user.id,
        nivel="CRITICAL",
        commit=False,
    )
    db.commit()
    db.refresh(venta)
    background_tasks.add_task(
        enviar_push_admins_segundo_plano,
        f"Venta anulada • {venta.numero_comprobante}",
        f"Anulada por {current_user.nombre_completo} (Bs. {venta.total}). Stock reintegrado.",
        {"tipo": "VENTA_ANULADA", "venta_id": venta.id},
    )
    return venta
