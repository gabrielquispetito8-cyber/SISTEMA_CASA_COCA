from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from typing import Any, Iterable, List, Optional, Sequence
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.timezone_helper import BOLIVIA_TZ


@dataclass(frozen=True)
class ColumnaExcel:
    titulo: str
    tipo: str = "text"  # 'text' | 'center' | 'int' | 'money' | 'pct'
    sumar: bool = False
    ancho_min: int = 12
    ancho_max: int = 44


def formatear_fecha_bolivia(dt: Optional[datetime]) -> str:
    """Formatea una fecha/hora a dd/mm/yyyy HH:MM:SS en zona horaria de Bolivia (UTC-4)."""
    if dt is None:
        return "-"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BOLIVIA_TZ).strftime("%d/%m/%Y %H:%M:%S")


def _normalizar_valor(val: Any, tipo: str) -> Any:
    if val is None:
        return 0 if tipo in ("int", "money", "pct") else "-"
    if tipo == "int":
        return int(val)
    if tipo in ("money", "pct"):
        if isinstance(val, Decimal):
            return float(val)
        return float(val)
    return str(val)


def crear_libro_corporativo() -> Workbook:
    """Crea un Workbook limpio eliminando la hoja por defecto."""
    wb = Workbook()
    default_ws = wb.active
    if default_ws is not None:
        wb.remove(default_ws)
    return wb


def agregar_hoja_corporativa(
    wb: Workbook,
    nombre_hoja: str,
    titulo_reporte: str,
    subtitulo: str,
    columnas: Sequence[ColumnaExcel],
    filas: Iterable[Sequence[Any]],
    color_acento: str = "047857",
    etiqueta_totales: str = "TOTALES GENERALES",
) -> None:
    """
    Agrega una hoja con diseño corporativo de CASA COCA:
    banner superior, subtítulo con rango/fecha Bolivia, encabezados estilizados,
    formato numérico/moneda, fila de totales con =SUM() y ajuste de anchos.
    """
    safe_title = nombre_hoja[:31]
    ws = wb.create_sheet(title=safe_title)
    ws.views.sheetView[0].showGridLines = True

    total_cols = max(1, len(columnas))
    last_col_letter = get_column_letter(total_cols)

    # Estilos reutilizables
    fill_brand = PatternFill("solid", fgColor="0F172A")
    fill_title = PatternFill("solid", fgColor="1E293B")
    fill_sub = PatternFill("solid", fgColor="F1F5F9")
    fill_header = PatternFill("solid", fgColor=color_acento)
    fill_zebra = PatternFill("solid", fgColor="F8FAFC")
    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_total = PatternFill("solid", fgColor="ECFDF5")

    font_brand = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    font_title = Font(name="Calibri", size=11, bold=True, color="E2E8F0")
    font_sub = Font(name="Calibri", size=9.5, italic=True, color="475569")
    font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_data = Font(name="Calibri", size=10, color="0F172A")
    font_total = Font(name="Calibri", size=10.5, bold=True, color="065F46")

    thin_side = Side(style="thin", color="CBD5E1")
    med_top = Side(style="medium", color=color_acento)
    border_data = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    border_header = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    border_total = Border(left=thin_side, right=thin_side, top=med_top, bottom=med_top)

    # Fila 1: Marca
    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = "CASA COCA — SISTEMA DE GESTIÓN Y PUNTO DE VENTA"
    ws["A1"].font = font_brand
    ws["A1"].fill = fill_brand
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[1].height = 26

    # Fila 2: Título del reporte
    ws.merge_cells(f"A2:{last_col_letter}2")
    ws["A2"] = titulo_reporte
    ws["A2"].font = font_title
    ws["A2"].fill = fill_title
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[2].height = 22

    # Fila 3: Subtítulo / Metadata
    ws.merge_cells(f"A3:{last_col_letter}3")
    ws["A3"] = subtitulo
    ws["A3"].font = font_sub
    ws["A3"].fill = fill_sub
    ws["A3"].alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[3].height = 19

    # Fila 4: Separador
    ws.row_dimensions[4].height = 8

    # Fila 5: Encabezados de tabla
    header_row = 5
    ws.row_dimensions[header_row].height = 25
    anchos = [max(col.ancho_min, len(col.titulo) + 4) for col in columnas]

    for col_idx, col in enumerate(columnas, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=col.titulo)
        cell.font = font_header
        cell.fill = fill_header
        cell.border = border_header
        horiz = (
            "right"
            if col.tipo in ("money", "pct")
            else ("center" if col.tipo in ("center", "int") else "left")
        )
        cell.alignment = Alignment(horizontal=horiz, vertical="center", wrap_text=True)

    # Filas de datos
    filas_lista: List[Sequence[Any]] = list(filas)
    data_start_row = header_row + 1
    current_row = data_start_row

    for idx_fila, fila in enumerate(filas_lista):
        ws.row_dimensions[current_row].height = 20
        row_fill = fill_zebra if idx_fila % 2 == 1 else fill_white

        for col_idx, col in enumerate(columnas, start=1):
            raw_val = fila[col_idx - 1] if (col_idx - 1) < len(fila) else None
            val = _normalizar_valor(raw_val, col.tipo)
            cell = ws.cell(row=current_row, column=col_idx, value=val)
            cell.font = font_data
            cell.fill = row_fill
            cell.border = border_data

            if col.tipo == "money":
                cell.number_format = '"Bs. "#,##0.00'
                cell.alignment = Alignment(horizontal="right", vertical="center")
                texto_len = len(f"Bs. {val:,.2f}") + 3
            elif col.tipo == "int":
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="center", vertical="center")
                texto_len = len(f"{val:,}") + 3
            elif col.tipo == "pct":
                cell.number_format = '0.0"%"'
                cell.alignment = Alignment(horizontal="right", vertical="center")
                texto_len = len(f"{val:.1f}%") + 3
            elif col.tipo == "center":
                cell.alignment = Alignment(horizontal="center", vertical="center")
                texto_len = len(str(val)) + 3
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                texto_len = len(str(val)) + 3

            if texto_len > anchos[col_idx - 1]:
                anchos[col_idx - 1] = min(col.ancho_max, texto_len)

        current_row += 1

    data_end_row = current_row - 1

    # Fila de Totales con fórmula =SUM(...) si aplica
    tiene_sumas = any(col.sumar for col in columnas)
    if tiene_sumas and filas_lista:
        ws.row_dimensions[current_row].height = 23
        label_col = 1
        for col_idx, col in enumerate(columnas, start=1):
            col_letter = get_column_letter(col_idx)
            if col.sumar and col.tipo in ("int", "money"):
                formula = f"=SUM({col_letter}{data_start_row}:{col_letter}{data_end_row})"
                cell = ws.cell(row=current_row, column=col_idx, value=formula)
                cell.number_format = '"Bs. "#,##0.00' if col.tipo == "money" else "#,##0"
                cell.alignment = Alignment(
                    horizontal="right" if col.tipo == "money" else "center",
                    vertical="center",
                )
            elif col_idx == label_col:
                cell = ws.cell(row=current_row, column=col_idx, value=etiqueta_totales)
                cell.alignment = Alignment(horizontal="left", vertical="center")
            else:
                cell = ws.cell(row=current_row, column=col_idx, value="")

            cell.font = font_total
            cell.fill = fill_total
            cell.border = border_total

    # Ajuste final de anchos, inmovilización de encabezado y autofiltro
    for col_idx, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(col_idx)].width = min(48, ancho + 2)

    ws.freeze_panes = f"A{data_start_row}"
    if filas_lista:
        ws.auto_filter.ref = f"A{header_row}:{last_col_letter}{data_end_row}"


def respuesta_excel(wb: Workbook, nombre_archivo: str) -> StreamingResponse:
    """Serializa el libro de Excel a bytes en memoria y retorna una respuesta descargable."""
    stream = BytesIO()
    wb.save(stream)
    stream.seek(0)
    headers = {
        "Content-Disposition": f'attachment; filename="{nombre_archivo}"',
        "Access-Control-Expose-Headers": "Content-Disposition",
    }
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )
