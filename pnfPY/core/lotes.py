# -*- coding: utf-8 -*-
r"""
pnfPY - LOTES DE REPORTES ACADEMICOS.

Genera, en una sola corrida y SIN escribir en los DBF:

  * LISTADO DE NOTAS   : una fila por estudiante/UC del periodo elegido.
  * CONSTANCIAS        : resumen, detalle y bloques imprimibles por estudiante.
  * PROMEDIOS         : ranking global, por sede y por PNF.

La salida es un libro ``.xlsx`` y archivos ``.csv`` (UTF-8 con BOM, separados
por ``;`` para abrir directo en Excel).

Reglas academicas (las mismas de ``historial.py`` y del sistema legado):

  * Nota minima: 12 general; 16 para el PROYECTO (``UFO.TIPO = 'P'``).
  * Por cada UC se toma la ULTIMA nota; si aprobo alguna vez, la ultima
    aprobada.
  * Promedio general   = suma(nota * UC) / suma(UC) de las UC CON NOTA.
  * Promedio aprobadas = idem, solo UC aprobadas (criterio del ``A_IA``).
  * Promedio cursadas  = idem, todas las UC (las sin nota cuentan como 0,
    criterio historico de la constancia).

Filtros: sede(s), periodo (para el listado), PNF y/o un archivo de cedulas.
Cuando se piden varias sedes, el historial de una misma cedula se une y se
asigna a la sede de su inscripcion mas reciente (igual que el reporte
institucional de promedios).
"""
from __future__ import annotations

import csv
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.properties import PageSetupProperties

from . import historial as H
from .data_store import DataStore, Inscripcion
from .historial import NOTA_MIN, NOTA_MIN_PROYECTO, UCItem
from .registro import Registro
from .sedes import RAIZ


# --------------------------------------------------------------------------- #
#  Constantes
# --------------------------------------------------------------------------- #
TIPOS = ("notas", "constancias", "promedios")
PERIODOS_ULTIMO = {"", "ultimo", "último", "ultima", "última", "last"}
PERIODOS_TODOS = {"todos", "todo", "all", "*"}

AZUL = "1F4E78"
AZUL_CLARO = "DDEBF7"
GRIS = "F2F2F2"
VERDE = "E2EFDA"
ROJO = "FCE4D6"

BORDE = Border(
    left=Side(style="thin", color="BFBFBF"),
    right=Side(style="thin", color="BFBFBF"),
    top=Side(style="thin", color="BFBFBF"),
    bottom=Side(style="thin", color="BFBFBF"),
)
FUENTE_TITULO = Font(bold=True, size=16, color=AZUL)
FUENTE_SUBTITULO = Font(bold=True, size=12, color=AZUL)
FUENTE_ENCABEZADO = Font(bold=True, color="FFFFFF")
RELLENO_ENCABEZADO = PatternFill("solid", fgColor=AZUL)
ALINEACION_CENTRO = Alignment(horizontal="center", vertical="center",
                              wrap_text=True)
ALINEACION_IZQ = Alignment(horizontal="left", vertical="center",
                           wrap_text=True)


# --------------------------------------------------------------------------- #
#  Estructuras
# --------------------------------------------------------------------------- #
@dataclass
class FiltroLote:
    """Filtros de una corrida. Vacio = todo lo disponible."""

    sedes: list[str] = field(default_factory=list)
    periodo: str = ""                       # listado: ultimo / todos / 2025
    pnf: str = ""
    cedulas: set[str] = field(default_factory=set)
    incluir_intersemestral: bool = True


@dataclass
class ItemFicha:
    """Una UC del historial, con la sede y el PNF de donde salio."""

    item: UCItem
    pnf: str
    sede: str


@dataclass
class FichaAlumno:
    cedula: str
    estudiante: str
    sede: str
    sedes: list[str]
    pnf: str
    pnf_nombre: str
    items: list[ItemFicha]
    ultimo_periodo: str = ""


@dataclass
class Estadisticas:
    n_uc: int = 0
    uc_cursadas: int = 0
    uc_aprobadas: int = 0
    uc_sin_nota: int = 0
    uc_nota_cero: int = 0
    creditos_cursados: int = 0
    creditos_aprobados: int = 0
    creditos_con_nota: int = 0
    promedio_general: float | None = None
    promedio_aprobadas: float | None = None
    promedio_cursadas: float | None = None


@dataclass
class FilaNota:
    sede: str
    periodo: str
    cedula: str
    estudiante: str
    pnf: str
    pnf_nombre: str
    trayecto: str
    turno: str
    seccion: str
    codigo: str
    uc: str
    creditos: int
    nota: float | None
    asistencia: float | None
    condicion: str
    tipo: str
    min_nota: int
    estado: str
    observacion: str


@dataclass
class FilaPromedio:
    ficha: FichaAlumno
    stats: Estadisticas
    puesto_global: int = 0
    puesto_sede: int = 0
    puesto_pnf: int = 0


@dataclass
class ResultadoLote:
    ok: bool
    mensaje: str
    carpeta: str = ""
    archivos: list[str] = field(default_factory=list)
    resumen: dict[str, Any] = field(default_factory=dict)
    advertencias: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #
def _norm_cedula(valor: Any) -> str:
    """Normaliza una cedula para comparar (V-12.345.678 -> 12345678)."""
    texto = "" if valor is None else str(valor).strip().upper()
    digitos = "".join(ch for ch in texto if ch.isdigit())
    if digitos:
        return digitos.lstrip("0") or "0"
    return "".join(ch for ch in texto if ch.isalnum())


def _norm_pnf(valor: Any) -> str:
    return "" if valor is None else str(valor).strip().upper()


def _periodo_key(periodo: str) -> tuple[int, str]:
    """Ordena 2024 < 2024I < 2024P < 2025."""
    m = re.match(r"^(\d{4})([A-Z]?)$", str(periodo or "").strip().upper())
    if not m:
        return (0, str(periodo or ""))
    return (int(m.group(1)), m.group(2))


def _tray_key(trayecto: str) -> int:
    try:
        return int(str(trayecto).strip())
    except (TypeError, ValueError):
        return 99


def _fmt(valor: float | None, decimales: int = 2) -> str:
    return "" if valor is None else f"{valor:.{decimales}f}"


def _nombre(ds: DataStore, cedula: str) -> str:
    est = ds.estudiante(cedula)
    return est.nombre_completo if est is not None else ""


def _pnf_de_estudiante(ds: DataStore, cedula: str) -> str:
    cc = ds.cc.get(str(cedula).strip())
    return _norm_pnf(cc.pnf_codigo) if cc else ""


def _pnf_de_item(ds: DataStore, item: UCItem) -> str:
    uc = ds.uc_de(item.codigo)
    if uc is not None and _norm_pnf(uc.pnf_codigo):
        return _norm_pnf(uc.pnf_codigo)
    return _norm_pnf(item.carrera)


def _pnf_nombre(ds: DataStore, pnf: str) -> str:
    objetivo = _norm_pnf(pnf)
    for codigo, fila in ds.pnf.items():
        if _norm_pnf(codigo) != objetivo:
            continue
        nombre = (fila.get("PNF_NOMBRE") or fila.get("NOMBRE")
                  or fila.get("PNF_DESCRI") or "")
        return str(nombre).strip()
    return ""


def _pnf_mas_frecuente(items: Iterable[ItemFicha]) -> str:
    cuenta = Counter(it.pnf for it in items if it.pnf)
    return cuenta.most_common(1)[0][0] if cuenta else ""


def _cedula_en_filtro(cedula: str, filtro: FiltroLote) -> bool:
    return not filtro.cedulas or _norm_cedula(cedula) in filtro.cedulas


def _estado_nota(nota: float | None, min_nota: int) -> str:
    if nota is None:
        return "SIN NOTA"
    if nota == 0:
        return "SIN NOTA (0)"
    return "APROBADO" if nota >= min_nota else "REPROBADO"


def _periodos_listado(ds: DataStore, filtro: FiltroLote) -> list[str]:
    disponibles = ds.periodos_disponibles()
    if not disponibles:
        return []
    pedido = (filtro.periodo or "").strip()
    if pedido.lower() in PERIODOS_ULTIMO:
        return [disponibles[-1]]
    if pedido.lower() in PERIODOS_TODOS:
        return disponibles
    objetivo = pedido.upper()
    return [p for p in disponibles if p.upper() == objetivo]


def _resolver_sedes(reg: Registro, filtro: FiltroLote
                    ) -> tuple[list[str], list[str]]:
    disponibles = set(reg.sedes_disponibles())
    pedidas = [s.strip().lower() for s in filtro.sedes if s and s.strip()]
    if not pedidas or any(s in ("todas", "todo", "all", "*") for s in pedidas):
        return sorted(disponibles), []
    validas = [s for s in pedidas if s in disponibles]
    faltantes = [s for s in pedidas if s not in disponibles]
    return validas, faltantes


def _leer_cedulas(ruta: str) -> set[str]:
    """Lee un .csv/.txt con cedulas.

    Acepta una cedula por linea, o un CSV con columna CEDULA / A_ID /
    IDENTIFICACION / CI. Si no hay encabezado, usa la primera columna.
    """
    with open(ruta, "rb") as fh:
        crudo = fh.read()
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            texto = crudo.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - defensivo
        texto = crudo.decode("utf-8", errors="replace")

    lineas = [ln for ln in texto.splitlines()
              if ln.strip() and not ln.lstrip().startswith("#")]
    if not lineas:
        return set()

    # Detectar separador y encabezado.
    primera = lineas[0]
    separador = "\t" if "\t" in primera else (";" if ";" in primera else ",")
    campos = [c.strip().strip('"').upper() for c in primera.split(separador)]
    buscados = {"CEDULA", "C.I.", "CI", "A_ID", "IDENTIFICACION",
                "IDENTIFICACIÓN", "DOCUMENTO"}
    idx = next((i for i, c in enumerate(campos) if c in buscados), None)
    if idx is not None:
        lineas = lineas[1:]
    else:
        idx = 0

    cedulas: set[str] = set()
    for linea in lineas:
        partes = linea.split(separador)
        if idx >= len(partes):
            continue
        valor = partes[idx].strip().strip('"')
        norm = _norm_cedula(valor)
        if norm:
            cedulas.add(norm)
    return cedulas


def leer_cedulas(ruta: str) -> set[str]:
    """Version publica de :func:`_leer_cedulas` para CLI y GUI."""
    return _leer_cedulas(ruta)


# --------------------------------------------------------------------------- #
#  Recoleccion de datos
# --------------------------------------------------------------------------- #
def _listado_sede(ds: DataStore, filtro: FiltroLote) -> list[FilaNota]:
    periodos = set(_periodos_listado(ds, filtro))
    if not periodos:
        return []

    candidatos: list[tuple[str, Inscripcion, Any, str]] = []
    for cedula, inscripciones in ds.ins.items():
        if not _cedula_en_filtro(cedula, filtro):
            continue
        for ins in inscripciones:
            if ins.periodo not in periodos:
                continue
            uc = ds.uc_de(ins.codigo)
            pnf = (_norm_pnf(ins.carrera)
                   or (_norm_pnf(uc.pnf_codigo) if uc else "")
                   or _pnf_de_estudiante(ds, cedula))
            if filtro.pnf and pnf != filtro.pnf:
                continue
            candidatos.append((cedula, ins, uc, pnf))

    repetidas = Counter((ced, ins.codigo, ins.periodo)
                        for ced, ins, _uc, _pnf in candidatos)

    filas: list[FilaNota] = []
    for cedula, ins, uc, pnf in candidatos:
        min_nota = (NOTA_MIN_PROYECTO
                    if ((uc is not None and _norm_pnf(uc.tipo) == "P")
                        or _norm_pnf(ins.tipo) == "P")
                    else NOTA_MIN)
        observaciones: list[str] = []
        if uc is None:
            observaciones.append("UC no existe en UFO.DBF")
        if repetidas[(cedula, ins.codigo, ins.periodo)] > 1:
            observaciones.append("Inscripcion duplicada en el periodo")
        pnf_nombre = _pnf_nombre(ds, pnf)
        if not pnf_nombre:
            cc = ds.cc.get(cedula)
            if cc is not None and _norm_pnf(cc.pnf_codigo) == pnf:
                pnf_nombre = cc.pnf_nombre
        filas.append(FilaNota(
            sede=ds.sede.nombre,
            periodo=ins.periodo,
            cedula=cedula,
            estudiante=_nombre(ds, cedula),
            pnf=pnf,
            pnf_nombre=pnf_nombre,
            trayecto=ins.trayecto or (uc.trayecto if uc else ""),
            turno=ins.turno,
            seccion=ins.seccion,
            codigo=ins.codigo,
            uc=uc.nombre if uc else "",
            creditos=(uc.uc if uc else ins.uc) or 0,
            nota=ins.nota,
            asistencia=ins.asistencia,
            condicion=ins.condicion,
            tipo=(uc.tipo if uc else ins.tipo),
            min_nota=min_nota,
            estado=_estado_nota(ins.nota, min_nota),
            observacion="; ".join(observaciones),
        ))

    filas.sort(key=lambda f: (f.pnf, f.cedula, f.codigo, f.periodo))
    return filas


def _fichas_sede(ds: DataStore, filtro: FiltroLote
                 ) -> dict[str, FichaAlumno]:
    fichas: dict[str, FichaAlumno] = {}
    for cedula in ds.ins:
        if not _cedula_en_filtro(cedula, filtro):
            continue
        hist = H.construir_historial(ds, cedula)
        if not hist.items:
            continue
        items: list[ItemFicha] = []
        for item in hist.items:
            pnf = _pnf_de_item(ds, item)
            if filtro.pnf and pnf != filtro.pnf:
                continue
            items.append(ItemFicha(item=item, pnf=pnf, sede=ds.sede.nombre))
        if not items:
            continue
        mas_reciente = max(items, key=lambda it: _periodo_key(it.item.periodo))
        fichas[cedula] = FichaAlumno(
            cedula=cedula,
            estudiante=_nombre(ds, cedula),
            sede=ds.sede.nombre,
            sedes=[ds.sede.nombre],
            pnf=(_pnf_mas_frecuente(items)
                 or _pnf_de_estudiante(ds, cedula)),
            pnf_nombre=_pnf_nombre(ds, _pnf_mas_frecuente(items)),
            items=items,
            ultimo_periodo=mas_reciente.item.periodo,
        )
    return fichas


def _mejor_item(actual: ItemFicha, nuevo: ItemFicha) -> ItemFicha:
    """Conserva la version mas conveniente de una UC entre dos sedes."""
    if actual.item.aprobado != nuevo.item.aprobado:
        return nuevo if nuevo.item.aprobado else actual
    clave_actual = (_periodo_key(actual.item.periodo),
                    actual.item.nota if actual.item.nota is not None else -1)
    clave_nuevo = (_periodo_key(nuevo.item.periodo),
                   nuevo.item.nota if nuevo.item.nota is not None else -1)
    return nuevo if clave_nuevo > clave_actual else actual


def _fusionar(destino: dict[str, FichaAlumno], nueva: FichaAlumno) -> None:
    """Une el historial de una cedula que aparece en varias sedes."""
    actual = destino.get(nueva.cedula)
    if actual is None:
        destino[nueva.cedula] = nueva
        return

    por_codigo = {it.item.codigo: it for it in actual.items}
    for item in nueva.items:
        previo = por_codigo.get(item.item.codigo)
        por_codigo[item.item.codigo] = (
            item if previo is None else _mejor_item(previo, item)
        )
    actual.items = list(por_codigo.values())
    actual.sedes = sorted(set(actual.sedes) | set(nueva.sedes))
    actual.estudiante = actual.estudiante or nueva.estudiante

    mas_reciente = max(actual.items,
                       key=lambda it: _periodo_key(it.item.periodo))
    actual.sede = mas_reciente.sede
    actual.ultimo_periodo = mas_reciente.item.periodo
    actual.pnf = (_pnf_mas_frecuente(actual.items)
                  or actual.pnf or nueva.pnf)
    if not actual.pnf_nombre:
        actual.pnf_nombre = nueva.pnf_nombre


def _stats(items: Iterable[ItemFicha]) -> Estadisticas:
    con_credito = [it for it in items if it.item.uc > 0]
    con_nota = [it for it in con_credito if it.item.nota is not None]
    aprobadas = [it for it in con_credito if it.item.aprobado]
    sin_nota = [it for it in con_credito if it.item.nota is None]
    nota_cero = [it for it in con_credito if it.item.nota == 0]

    def ponderado(lista: list[ItemFicha]) -> float:
        return sum((it.item.nota or 0) * it.item.uc for it in lista)

    def creditos(lista: list[ItemFicha]) -> int:
        return sum(it.item.uc for it in lista)

    total_creditos = creditos(con_credito)
    total_ponderado = ponderado(con_credito)
    creditos_nota = creditos(con_nota)
    creditos_aprobados = creditos(aprobadas)

    return Estadisticas(
        n_uc=len(con_credito),
        uc_cursadas=len(con_credito),
        uc_aprobadas=len(aprobadas),
        uc_sin_nota=len(sin_nota),
        uc_nota_cero=len(nota_cero),
        creditos_cursados=total_creditos,
        creditos_aprobados=creditos_aprobados,
        creditos_con_nota=creditos_nota,
        promedio_general=(round(ponderado(con_nota) / creditos_nota, 2)
                          if creditos_nota else None),
        promedio_aprobadas=(round(ponderado(aprobadas) / creditos_aprobados, 2)
                            if creditos_aprobados else None),
        promedio_cursadas=(round(total_ponderado / total_creditos, 2)
                           if total_creditos else None),
    )


def _cargar_datos(reg: Registro, filtro: FiltroLote,
                  tipos: Iterable[str],
                  progreso: Callable[[str], None] | None = None
                  ) -> tuple[list[FilaNota], dict[str, FichaAlumno],
                             dict[str, str], list[str]]:
    sedes, faltantes = _resolver_sedes(reg, filtro)
    advertencias: list[str] = []
    for clave in faltantes:
        advertencias.append(f"Sede no disponible: {clave}")

    filas_notas: list[FilaNota] = []
    fichas: dict[str, FichaAlumno] = {}
    pnf_nombres: dict[str, str] = {}
    necesita_fichas = any(t in ("constancias", "promedios") for t in tipos)

    for clave in sedes:
        if progreso:
            progreso(f"Cargando {clave}...")
        try:
            ds = reg.cargar(clave, filtro.incluir_intersemestral)
        except Exception as e:  # pragma: no cover - defensivo
            advertencias.append(f"{clave}: no se pudo cargar ({e})")
            continue

        for aviso in ds.advertencias:
            advertencias.append(f"{ds.sede.nombre}: {aviso}")
        if ds.faltantes_uc:
            muestra = ", ".join(sorted(ds.faltantes_uc)[:5])
            advertencias.append(
                f"{ds.sede.nombre}: {len(ds.faltantes_uc)} UC sin catalogo "
                f"(ej. {muestra})")
        for codigo, fila in ds.pnf.items():
            nombre = (fila.get("PNF_NOMBRE") or fila.get("NOMBRE")
                      or fila.get("PNF_DESCRI") or "")
            pnf_nombres.setdefault(_norm_pnf(codigo), str(nombre).strip())

        if "notas" in tipos:
            filas_notas.extend(_listado_sede(ds, filtro))
        if necesita_fichas:
            for ficha in _fichas_sede(ds, filtro).values():
                _fusionar(fichas, ficha)

    # Completar el nombre del PNF y avisar de cedulas no encontradas.
    # Se recalcula despues de fusionar: el PNF puede cambiar al unir sedes.
    for ficha in fichas.values():
        ficha.pnf_nombre = (pnf_nombres.get(ficha.pnf, "")
                            or ficha.pnf_nombre)
    if filtro.cedulas:
        encontradas = {_norm_cedula(f.cedula) for f in fichas.values()}
        for faltante in sorted(filtro.cedulas - encontradas):
            advertencias.append(
                f"Cedula sin historial en el corte: {faltante}")

    if "notas" in tipos:
        filas_notas.sort(key=lambda f: (f.sede, f.pnf, f.cedula,
                                        f.codigo, f.periodo))
        if not filas_notas:
            advertencias.append(
                "No hay filas para el listado de notas con los filtros dados.")
    if necesita_fichas and not fichas:
        advertencias.append(
            "No hay estudiantes con historial para los filtros dados.")

    # Sin duplicados y con un limite razonable de ruido.
    advertencias = list(dict.fromkeys(advertencias))
    return filas_notas, fichas, pnf_nombres, advertencias[:300]


def _promedios(fichas: dict[str, FichaAlumno]) -> list[FilaPromedio]:
    filas: list[FilaPromedio] = []
    for ficha in fichas.values():
        stats = _stats(ficha.items)
        if stats.promedio_general is None:
            continue
        filas.append(FilaPromedio(ficha=ficha, stats=stats))

    def clave(fila: FilaPromedio) -> tuple:
        return (-fila.stats.promedio_general,
                -fila.stats.creditos_con_nota,
                fila.ficha.estudiante or fila.ficha.cedula)

    filas.sort(key=clave)
    for puesto, fila in enumerate(filas, 1):
        fila.puesto_global = puesto

    por_sede: dict[str, list[FilaPromedio]] = defaultdict(list)
    por_pnf: dict[str, list[FilaPromedio]] = defaultdict(list)
    for fila in filas:
        por_sede[fila.ficha.sede].append(fila)
        por_pnf[fila.ficha.pnf].append(fila)
    for grupo in por_sede.values():
        grupo.sort(key=clave)
        for puesto, fila in enumerate(grupo, 1):
            fila.puesto_sede = puesto
    for grupo in por_pnf.values():
        grupo.sort(key=clave)
        for puesto, fila in enumerate(grupo, 1):
            fila.puesto_pnf = puesto
    return filas


# --------------------------------------------------------------------------- #
#  Escritura XLSX
# --------------------------------------------------------------------------- #
def _hoja_unica(wb: Workbook, nombre: str) -> str:
    limpio = re.sub(r"[\[\]:*?/\\]", " ", str(nombre)).strip() or "HOJA"
    base = limpio[:31]
    candidato = base
    n = 2
    while candidato in wb.sheetnames:
        sufijo = f" ({n})"
        candidato = base[:31 - len(sufijo)] + sufijo
        n += 1
    return candidato


def _nueva_hoja(wb: Workbook, nombre: str, titulo: str | None = None,
                subtitulo: str | None = None, ncols: int = 1):
    ws = wb.create_sheet(_hoja_unica(wb, nombre))
    ws.sheet_view.showGridLines = False
    fila = 1
    if titulo:
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                       end_column=max(1, ncols))
        celda = ws.cell(fila, 1, titulo)
        celda.font = FUENTE_TITULO
        celda.alignment = ALINEACION_CENTRO
        fila += 1
    if subtitulo:
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                       end_column=max(1, ncols))
        celda = ws.cell(fila, 1, subtitulo)
        celda.font = FUENTE_SUBTITULO
        celda.alignment = ALINEACION_CENTRO
        fila += 1
    return ws, fila


def _anchos(ws, anchos: Iterable[int]) -> None:
    for i, ancho in enumerate(anchos, 1):
        ws.column_dimensions[get_column_letter(i)].width = ancho


def _impresion(ws, *, horizontal: bool = True,
               titulo_filas: str | None = None) -> None:
    ws.page_setup.orientation = "landscape" if horizontal else "portrait"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = 0.3
    ws.page_margins.right = 0.3
    ws.page_margins.top = 0.5
    ws.page_margins.bottom = 0.5
    if titulo_filas:
        ws.print_title_rows = titulo_filas


def _tabla(ws, fila: int, encabezados: list[str], filas: list[list[Any]],
           anchos: Iterable[int], *, congelar: bool = True,
           filtro: bool = True, estilos: dict[int, str] | None = None) -> int:
    """Escribe una tabla con encabezado y devuelve la fila siguiente."""
    estilos = estilos or {}
    for col, titulo in enumerate(encabezados, 1):
        celda = ws.cell(fila, col, titulo)
        celda.font = FUENTE_ENCABEZADO
        celda.fill = RELLENO_ENCABEZADO
        celda.alignment = ALINEACION_CENTRO
        celda.border = BORDE
    fila_header = fila
    for i, valores in enumerate(filas, fila_header + 1):
        for col, valor in enumerate(valores, 1):
            celda = ws.cell(i, col, valor)
            celda.border = BORDE
            celda.alignment = (ALINEACION_IZQ if estilos.get(col) == "texto"
                               else ALINEACION_CENTRO)
            if isinstance(valor, float):
                celda.number_format = "0.00"
            elif isinstance(valor, int):
                celda.number_format = "0"
    ultima = fila_header + len(filas)
    if filtro and filas:
        ws.auto_filter.ref = (
            f"A{fila_header}:{get_column_letter(len(encabezados))}{ultima}")
    if congelar:
        ws.freeze_panes = f"A{fila_header + 1}"
    _anchos(ws, anchos)
    _impresion(ws, titulo_filas=f"{fila_header}:{fila_header}")
    return ultima + 1


def _bloque_texto(ws, fila: int, texto: str, *, bold: bool = False,
                  size: int = 10, color: str = "000000",
                  fill: str | None = None, ncols: int = 10,
                  alto: int | None = None) -> int:
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=ncols)
    celda = ws.cell(fila, 1, texto)
    celda.font = Font(bold=bold, size=size, color=color)
    celda.alignment = ALINEACION_IZQ
    if fill:
        for col in range(1, ncols + 1):
            ws.cell(fila, col).fill = PatternFill("solid", fgColor=fill)
    if alto:
        ws.row_dimensions[fila].height = alto
    return fila + 1


def _hoja_resumen(wb: Workbook, *, filtro: FiltroLote, sedes: list[str],
                  filas_notas: list[FilaNota],
                  fichas: dict[str, FichaAlumno],
                  promedios: list[FilaPromedio],
                  archivos: list[str], advertencias: list[str],
                  max_constancias: int) -> None:
    ws, fila = _nueva_hoja(
        wb, "RESUMEN", "LOTE DE REPORTES ACADEMICOS",
        "UPT Jose Felix Ribas - CASRCE", ncols=8)
    ws.sheet_view.showGridLines = False
    _anchos(ws, [28, 18, 18, 18, 16, 16, 16, 16])

    datos = [
        ("Generado", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("Sedes procesadas", ", ".join(sedes) or "(ninguna)"),
        ("Periodo del listado",
         filtro.periodo or "ultimo de cada sede"),
        ("PNF", filtro.pnf or "TODOS"),
        ("Cedulas filtradas",
         len(filtro.cedulas) if filtro.cedulas else "TODAS"),
        ("Estudiantes con historial", len(fichas)),
        ("Filas de notas", len(filas_notas)),
        ("Estudiantes con promedio", len(promedios)),
        ("Constancias imprimibles",
         (f"{len(fichas)} (limite {max_constancias})"
          if len(fichas) <= max_constancias
          else f"0 (limite {max_constancias}; solo resumen y CSV)")),
    ]
    for etiqueta, valor in datos:
        ws.cell(fila, 1, etiqueta).font = Font(bold=True)
        ws.cell(fila, 1).border = BORDE
        ws.merge_cells(start_row=fila, start_column=2, end_row=fila,
                       end_column=8)
        celda = ws.cell(fila, 2, valor)
        celda.alignment = ALINEACION_IZQ
        celda.border = BORDE
        fila += 1

    fila += 1
    fila = _bloque_texto(ws, fila, "ARCHIVOS GENERADOS", bold=True,
                         size=12, color=AZUL, ncols=8)
    for ruta in archivos:
        fila = _bloque_texto(ws, fila, os.path.basename(ruta), ncols=8)

    fila += 1
    fila = _bloque_texto(ws, fila, "REGLAS APLICADAS", bold=True,
                         size=12, color=AZUL, ncols=8)
    for texto in (
        "Nota minima: 12 general y 16 para el PROYECTO (UFO.TIPO = 'P').",
        "Se usa la ultima nota de cada UC; si aprobo alguna vez, la ultima "
        "aprobada.",
        "Promedio general: UC con nota. Promedio de aprobadas: solo "
        "aprobadas. Promedio de cursadas: todas (sin nota = 0, criterio "
        "legado).",
        "En varias sedes el historial de una cedula se une y se asigna a la "
        "sede de su inscripcion mas reciente.",
        "Este lote NO modifica los DBF: solo lee y escribe reportes.",
    ):
        fila = _bloque_texto(ws, fila, "- " + texto, ncols=8)

    if advertencias:
        fila += 1
        fila = _bloque_texto(ws, fila, "ADVERTENCIAS", bold=True, size=12,
                             color="C00000", ncols=8)
        for aviso in advertencias:
            fila = _bloque_texto(ws, fila, "- " + aviso, ncols=8, size=9,
                                 color="7F0000")


def _hoja_listado(wb: Workbook, filas: list[FilaNota], filtro: FiltroLote
                  ) -> None:
    encabezados = [
        "SEDE", "PERIODO", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE",
        "TRAYECTO", "TURNO", "SECCION", "CODIGO", "UNIDAD CURRICULAR",
        "UC", "NOTA", "ASISTENCIA", "CONDICION", "TIPO", "MIN_NOTA",
        "ESTADO", "OBSERVACION",
    ]
    datos: list[list[Any]] = []
    for f in filas:
        datos.append([
            f.sede, f.periodo, f.cedula, f.estudiante, f.pnf,
            f.pnf_nombre, f.trayecto, f.turno, f.seccion, f.codigo,
            f.uc, f.creditos, f.nota, f.asistencia, f.condicion,
            f.tipo, f.min_nota, f.estado, f.observacion,
        ])
    ws, fila = _nueva_hoja(
        wb, "LISTADO NOTAS", "LISTADO DE NOTAS",
        f"Periodo: {filtro.periodo or 'ultimo de cada sede'} | "
        f"PNF: {filtro.pnf or 'TODOS'} | Filas: {len(filas)}",
        ncols=len(encabezados))
    _tabla(ws, fila, encabezados, datos,
           [14, 9, 12, 30, 12, 30, 8, 7, 8, 18, 36, 5, 7, 9, 16, 8,
            7, 16, 34],
           estilos={4: "texto", 6: "texto", 11: "texto", 19: "texto"})


def _hoja_constancias_resumen(wb: Workbook,
                              fichas: dict[str, FichaAlumno]) -> None:
    encabezados = [
        "SEDE", "SEDES", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE",
        "ULTIMO_PERIODO", "UC_CURSADAS", "UC_APROBADAS", "UC_SIN_NOTA",
        "CREDITOS_CURSADOS", "CREDITOS_APROBADOS", "PROMEDIO_GENERAL",
        "PROMEDIO_APROBADAS", "PROMEDIO_CURSADAS",
    ]
    datos: list[list[Any]] = []
    for ficha in sorted(fichas.values(),
                        key=lambda f: (f.sede, f.pnf, f.estudiante,
                                       f.cedula)):
        st = _stats(ficha.items)
        datos.append([
            ficha.sede, ", ".join(ficha.sedes), ficha.cedula,
            ficha.estudiante, ficha.pnf, ficha.pnf_nombre,
            ficha.ultimo_periodo, st.uc_cursadas, st.uc_aprobadas,
            st.uc_sin_nota, st.creditos_cursados, st.creditos_aprobados,
            st.promedio_general, st.promedio_aprobadas,
            st.promedio_cursadas,
        ])
    ws, fila = _nueva_hoja(
        wb, "CONSTANCIAS RESUMEN", "CONSTANCIAS - RESUMEN",
        f"Estudiantes: {len(datos)}", ncols=len(encabezados))
    _tabla(ws, fila, encabezados, datos,
           [14, 20, 12, 30, 12, 30, 10, 9, 9, 9, 11, 11, 11, 11, 11],
           estilos={4: "texto", 6: "texto"})


def _estado_item(item: ItemFicha) -> str:
    if item.item.nota is None:
        return "SIN NOTA"
    if item.item.nota == 0:
        return "SIN NOTA (0)"
    return "APROBADO" if item.item.aprobado else "REPROBADO"


def _bloque_constancia(ws, fila: int, ficha: FichaAlumno,
                       stats: Estadisticas) -> int:
    ncols = 7
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=ncols)
    celda = ws.cell(fila, 1, "UNIVERSIDAD POLITECNICA TERRITORIAL "
                            "\"JOSE FELIX RIBAS\"")
    celda.font = Font(bold=True, size=12, color=AZUL)
    celda.alignment = ALINEACION_CENTRO
    fila += 1
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=ncols)
    celda = ws.cell(fila, 1, "CONSTANCIA DE NOTAS")
    celda.font = Font(bold=True, size=14, color=AZUL)
    celda.alignment = ALINEACION_CENTRO
    fila += 1
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=ncols)
    celda = ws.cell(fila, 1, f"Sede: {ficha.sede}")
    celda.alignment = ALINEACION_CENTRO
    celda.font = Font(italic=True, size=9, color="595959")
    fila += 2

    info = [
        ("Estudiante", ficha.estudiante or "(sin nombre en ALM)"),
        ("Cedula", ficha.cedula),
        ("PNF", f"{ficha.pnf} - {ficha.pnf_nombre}".strip(" -")),
        ("Ultimo periodo", ficha.ultimo_periodo),
    ]
    for etiqueta, valor in info:
        ws.cell(fila, 1, etiqueta).font = Font(bold=True)
        ws.merge_cells(start_row=fila, start_column=2, end_row=fila,
                       end_column=ncols)
        celda = ws.cell(fila, 2, valor)
        celda.alignment = ALINEACION_IZQ
        fila += 1

    fila += 1
    encabezados = ["TRAYECTO", "CODIGO", "UNIDAD CURRICULAR", "UC",
                   "NOTA", "PERIODO", "ESTADO"]
    for col, titulo in enumerate(encabezados, 1):
        celda = ws.cell(fila, col, titulo)
        celda.font = FUENTE_ENCABEZADO
        celda.fill = RELLENO_ENCABEZADO
        celda.alignment = ALINEACION_CENTRO
        celda.border = BORDE
    fila += 1

    por_trayecto: dict[str, list[ItemFicha]] = defaultdict(list)
    for item in ficha.items:
        por_trayecto[item.item.trayecto or "0"].append(item)

    for trayecto in sorted(por_trayecto, key=_tray_key):
        items = sorted(por_trayecto[trayecto],
                       key=lambda it: it.item.codigo)
        for item in items:
            valores = [
                item.item.trayecto, item.item.codigo, item.item.nombre,
                item.item.uc, item.item.nota, item.item.periodo,
                _estado_item(item),
            ]
            for col, valor in enumerate(valores, 1):
                celda = ws.cell(fila, col, valor)
                celda.border = BORDE
                celda.alignment = (ALINEACION_IZQ if col == 3
                                   else ALINEACION_CENTRO)
                if col == 5 and isinstance(valor, float):
                    celda.number_format = "0.00"
            fila += 1

        resumen = _stats(items)
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                       end_column=3)
        celda = ws.cell(fila, 1, f"Subtotal Trayecto {trayecto}")
        celda.font = Font(bold=True)
        celda.fill = PatternFill("solid", fgColor=GRIS)
        celda.alignment = ALINEACION_IZQ
        for col in range(1, 8):
            ws.cell(fila, col).border = BORDE
            if col > 1:
                ws.cell(fila, col).fill = PatternFill("solid", fgColor=GRIS)
        ws.cell(fila, 4, resumen.creditos_cursados).alignment = ALINEACION_CENTRO
        ws.cell(fila, 6, "Promedio").font = Font(bold=True)
        ws.cell(fila, 6).alignment = ALINEACION_CENTRO
        celda_prom = ws.cell(fila, 7, resumen.promedio_general)
        celda_prom.font = Font(bold=True)
        celda_prom.alignment = ALINEACION_CENTRO
        if resumen.promedio_general is not None:
            celda_prom.number_format = "0.00"
        fila += 1

    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=3)
    celda = ws.cell(fila, 1, "TOTAL PNF")
    celda.font = Font(bold=True)
    celda.fill = PatternFill("solid", fgColor=AZUL_CLARO)
    celda.alignment = ALINEACION_IZQ
    for col in range(1, 8):
        ws.cell(fila, col).border = BORDE
        if col > 1:
            ws.cell(fila, col).fill = PatternFill("solid", fgColor=AZUL_CLARO)
    ws.cell(fila, 4, stats.creditos_cursados).alignment = ALINEACION_CENTRO
    ws.cell(fila, 6, "Promedio general").font = Font(bold=True)
    ws.cell(fila, 6).alignment = ALINEACION_CENTRO
    celda_prom = ws.cell(fila, 7, stats.promedio_general)
    celda_prom.font = Font(bold=True)
    celda_prom.alignment = ALINEACION_CENTRO
    if stats.promedio_general is not None:
        celda_prom.number_format = "0.00"
    fila += 2

    promedios = [
        ("Promedio general (UC con nota)", stats.promedio_general),
        ("Promedio de UC aprobadas", stats.promedio_aprobadas),
        ("Promedio de cursadas (legado)", stats.promedio_cursadas),
    ]
    for etiqueta, valor in promedios:
        ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                       end_column=5)
        ws.cell(fila, 1, etiqueta).font = Font(bold=True)
        ws.cell(fila, 1).alignment = ALINEACION_IZQ
        celda = ws.cell(fila, 6, valor if valor is not None else "-")
        celda.font = Font(bold=True)
        celda.alignment = ALINEACION_CENTRO
        if isinstance(valor, float):
            celda.number_format = "0.00"
        fila += 1

    fila += 2
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=4)
    ws.cell(fila, 1, "______________________________").alignment = ALINEACION_CENTRO
    fila += 1
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=4)
    ws.cell(fila, 1, "Coordinador(a) de CASRCE").alignment = ALINEACION_CENTRO
    fila += 1
    ws.merge_cells(start_row=fila, start_column=1, end_row=fila,
                   end_column=4)
    ws.cell(fila, 1, "Fecha: ____ / ____ / ________").alignment = ALINEACION_CENTRO
    fila += 2
    return fila


def _hoja_constancias(wb: Workbook, fichas: dict[str, FichaAlumno],
                      maximo: int) -> bool:
    if len(fichas) > maximo:
        return False
    ws, fila = _nueva_hoja(wb, "CONSTANCIAS")
    _anchos(ws, [10, 18, 52, 6, 8, 10, 13])
    _impresion(ws, horizontal=False)
    ws.print_options.horizontalCentered = True

    ordenadas = sorted(fichas.values(),
                       key=lambda f: (f.sede, f.pnf, f.estudiante, f.cedula))
    for indice, ficha in enumerate(ordenadas):
        stats = _stats(ficha.items)
        fila = _bloque_constancia(ws, fila, ficha, stats)
        if indice < len(ordenadas) - 1:
            ws.row_breaks.append(Break(id=fila - 1))
    return True


def _encabezado_promedios(*, con_sede: bool, puesto: str) -> list[str]:
    enc = [puesto]
    if con_sede:
        enc.append("SEDE")
    enc.extend([
        "SEDES", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE",
        "PROMEDIO", "UC_CON_NOTA", "CREDITOS_CON_NOTA",
        "PROMEDIO_APROBADAS", "PROMEDIO_CURSADAS", "ULTIMO_PERIODO",
    ])
    return enc


def _datos_promedios(filas: list[FilaPromedio], *, con_sede: bool,
                     puesto: str) -> list[list[Any]]:
    datos: list[list[Any]] = []
    for f in filas:
        fila: list[Any] = [getattr(f, puesto)]
        if con_sede:
            fila.append(f.ficha.sede)
        fila.extend([
            ", ".join(f.ficha.sedes), f.ficha.cedula, f.ficha.estudiante,
            f.ficha.pnf, f.ficha.pnf_nombre, f.stats.promedio_general,
            f.stats.uc_cursadas, f.stats.creditos_con_nota,
            f.stats.promedio_aprobadas, f.stats.promedio_cursadas,
            f.ficha.ultimo_periodo,
        ])
        datos.append(fila)
    return datos


def _hoja_promedios(wb: Workbook, filas: list[FilaPromedio]) -> None:
    # Global
    encabezados = _encabezado_promedios(con_sede=True,
                                        puesto="PUESTO_GLOBAL")
    ws, fila = _nueva_hoja(
        wb, "PROMEDIOS GLOBAL", "PROMEDIOS - RANKING GLOBAL",
        f"Estudiantes: {len(filas)}", ncols=len(encabezados))
    _tabla(ws, fila, encabezados,
           _datos_promedios(filas, con_sede=True, puesto="puesto_global"),
           [10, 14, 20, 12, 30, 12, 30, 10, 9, 10, 12, 12, 10],
           estilos={5: "texto", 7: "texto"})

    # Por sede
    por_sede: dict[str, list[FilaPromedio]] = defaultdict(list)
    for f in filas:
        por_sede[f.ficha.sede].append(f)
    for sede, grupo in sorted(por_sede.items()):
        encabezados = _encabezado_promedios(con_sede=False,
                                            puesto="PUESTO_SEDE")
        ws, fila = _nueva_hoja(
            wb, f"PROMEDIO SEDE {sede}", f"PROMEDIOS - {sede}",
            f"Estudiantes: {len(grupo)}", ncols=len(encabezados))
        _tabla(ws, fila, encabezados,
               _datos_promedios(grupo, con_sede=False,
                                puesto="puesto_sede"),
               [10, 20, 12, 30, 12, 30, 10, 9, 10, 12, 12, 10],
               estilos={4: "texto", 6: "texto"})

    # Por PNF
    por_pnf: dict[str, list[FilaPromedio]] = defaultdict(list)
    for f in filas:
        por_pnf[f.ficha.pnf].append(f)
    for pnf, grupo in sorted(por_pnf.items()):
        etiqueta = pnf or "SIN PNF"
        encabezados = _encabezado_promedios(con_sede=True,
                                            puesto="PUESTO_PNF")
        ws, fila = _nueva_hoja(
            wb, f"PROMEDIO PNF {etiqueta}",
            f"PROMEDIOS - PNF {etiqueta}", f"Estudiantes: {len(grupo)}",
            ncols=len(encabezados))
        _tabla(ws, fila, encabezados,
               _datos_promedios(grupo, con_sede=True, puesto="puesto_pnf"),
               [10, 14, 20, 12, 30, 12, 30, 10, 9, 10, 12, 12, 10],
               estilos={5: "texto", 7: "texto"})


def _hoja_metodologia(wb: Workbook, *, filtro: FiltroLote,
                      sedes: list[str], max_constancias: int) -> None:
    ws, fila = _nueva_hoja(wb, "METODOLOGIA", "METODOLOGIA DEL LOTE",
                           "Reglas, fuentes y alcance", ncols=10)
    _anchos(ws, [18, 18, 18, 18, 18, 18, 18, 18, 18, 18])
    ws.sheet_view.showGridLines = False

    secciones = [
        ("FUENTE DE DATOS", [
            "Se leen los DBF de las sedes indicadas: ALM.DBF (estudiantes), "
            "UFO.DBF (unidades curriculares), PNF.DBF (planes), CC.DBF "
            "(registro academico) y todos los INS####[IP].DBF.",
            "Sedes: " + (", ".join(sedes) or "(ninguna)") + ".",
            "El lote es de SOLO LECTURA: no modifica ningun DBF.",
        ]),
        ("NOTA MINIMA", [
            "12 para todas las unidades curriculares.",
            "16 unicamente para el PROYECTO (UFO.TIPO = 'P').",
        ]),
        ("CONSTANCIA", [
            "Por cada UC se muestra la ULTIMA nota; si el estudiante aprobo "
            "alguna vez, se muestra la ultima aprobada.",
            "Se agrupa por trayecto y se muestra un subtotal por trayecto y "
            "el total del PNF.",
        ]),
        ("PROMEDIOS", [
            "Promedio general: suma(nota x UC) / suma(UC) de las UC CON NOTA.",
            "Promedio de aprobadas: igual formula, solo UC aprobadas "
            "(criterio del A_IA oficial).",
            "Promedio de cursadas: todas las UC; las que no tienen nota "
            "cuentan como 0 (criterio historico de la constancia).",
            "El ranking usa el PROMEDIO GENERAL y desempata por creditos con "
            "nota.",
        ]),
        ("LISTADO DE NOTAS", [
            "Una fila por estudiante y UC en el periodo consultado.",
            "Periodo: " + (filtro.periodo or "ultimo de cada sede") +
            ". Use 'todos' para incluir todos los periodos.",
            "Estado: APROBADO, REPROBADO, SIN NOTA o SIN NOTA (0). El 0 se "
            "marca aparte porque en el legado suele significar 'aun no "
            "cargada'.",
        ]),
        ("CONSOLIDACION MULTI-SEDE", [
            "Si una cedula tiene historial en varias sedes, sus UC se unen. "
            "Para cada UC gana la version aprobada y, entre iguales, la mas "
            "reciente.",
            "El estudiante se asigna a la sede de su inscripcion mas "
            "reciente; la columna SEDES lista todas las sedes donde aparece.",
        ]),
        ("LIMITES", [
            f"Los bloques imprimibles de constancias se generan hasta "
            f"{max_constancias} estudiantes por libro. Sobre ese limite se "
            "generan igual el resumen y los CSV con el detalle.",
            "Los reportes no sustituyen la revision manual de actas ni la "
            "firma del coordinador.",
        ]),
    ]
    for titulo, parrafos in secciones:
        fila = _bloque_texto(ws, fila, titulo, bold=True, size=12,
                             color=AZUL, ncols=10)
        for parrafo in parrafos:
            fila = _bloque_texto(ws, fila, parrafo, ncols=10, size=10,
                                 alto=30)
        fila += 1


def _escribir_csv(ruta: str, encabezados: list[str],
                  filas: Iterable[Iterable[Any]]) -> None:
    with open(ruta, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(encabezados)
        for fila in filas:
            writer.writerow(["" if valor is None else valor for valor in fila])


def _csv_notas(filas: list[FilaNota]) -> tuple[list[str], list[list[Any]]]:
    encabezados = [
        "SEDE", "PERIODO", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE",
        "TRAYECTO", "TURNO", "SECCION", "CODIGO", "UNIDAD CURRICULAR",
        "UC", "NOTA", "ASISTENCIA", "CONDICION", "TIPO", "MIN_NOTA",
        "ESTADO", "OBSERVACION",
    ]
    datos: list[list[Any]] = []
    for f in filas:
        datos.append([
            f.sede, f.periodo, f.cedula, f.estudiante, f.pnf, f.pnf_nombre,
            f.trayecto, f.turno, f.seccion, f.codigo, f.uc, f.creditos,
            _fmt(f.nota), _fmt(f.asistencia, 0) if f.asistencia is not None
            else "", f.condicion, f.tipo, f.min_nota, f.estado,
            f.observacion,
        ])
    return encabezados, datos


def _csv_constancias(fichas: dict[str, FichaAlumno]
                     ) -> tuple[tuple[list[str], list[list[Any]]],
                                tuple[list[str], list[list[Any]]]]:
    enc_resumen = [
        "SEDE", "SEDES", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE",
        "ULTIMO_PERIODO", "UC_CURSADAS", "UC_APROBADAS", "UC_SIN_NOTA",
        "CREDITOS_CURSADOS", "CREDITOS_APROBADOS", "PROMEDIO_GENERAL",
        "PROMEDIO_APROBADAS", "PROMEDIO_CURSADAS",
    ]
    resumen: list[list[Any]] = []
    detalle: list[list[Any]] = []
    enc_detalle = [
        "SEDE", "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE", "TRAYECTO",
        "CODIGO", "UNIDAD CURRICULAR", "UC", "NOTA", "PERIODO", "TIPO",
        "MIN_NOTA", "ESTADO",
    ]
    for ficha in sorted(fichas.values(),
                        key=lambda f: (f.sede, f.pnf, f.estudiante,
                                       f.cedula)):
        st = _stats(ficha.items)
        resumen.append([
            ficha.sede, ", ".join(ficha.sedes), ficha.cedula,
            ficha.estudiante, ficha.pnf, ficha.pnf_nombre,
            ficha.ultimo_periodo, st.uc_cursadas, st.uc_aprobadas,
            st.uc_sin_nota, st.creditos_cursados, st.creditos_aprobados,
            _fmt(st.promedio_general), _fmt(st.promedio_aprobadas),
            _fmt(st.promedio_cursadas),
        ])
        for item in sorted(ficha.items,
                           key=lambda it: (_tray_key(it.item.trayecto),
                                           it.item.codigo)):
            min_nota = NOTA_MIN_PROYECTO if _norm_pnf(item.item.tipo) == "P" \
                else NOTA_MIN
            detalle.append([
                item.sede, ficha.cedula, ficha.estudiante, ficha.pnf,
                ficha.pnf_nombre, item.item.trayecto, item.item.codigo,
                item.item.nombre, item.item.uc, _fmt(item.item.nota),
                item.item.periodo, item.item.tipo, min_nota,
                _estado_item(item),
            ])
    return (enc_resumen, resumen), (enc_detalle, detalle)


def _csv_promedios(filas: list[FilaPromedio]
                   ) -> tuple[list[str], list[list[Any]]]:
    encabezados = [
        "PUESTO_GLOBAL", "PUESTO_SEDE", "PUESTO_PNF", "SEDE", "SEDES",
        "CEDULA", "ESTUDIANTE", "PNF", "PNF_NOMBRE", "PROMEDIO",
        "UC_CON_NOTA", "CREDITOS_CON_NOTA", "PROMEDIO_APROBADAS",
        "PROMEDIO_CURSADAS", "ULTIMO_PERIODO",
    ]
    datos: list[list[Any]] = []
    for f in filas:
        datos.append([
            f.puesto_global, f.puesto_sede, f.puesto_pnf, f.ficha.sede,
            ", ".join(f.ficha.sedes), f.ficha.cedula, f.ficha.estudiante,
            f.ficha.pnf, f.ficha.pnf_nombre, _fmt(f.stats.promedio_general),
            f.stats.uc_cursadas, f.stats.creditos_con_nota,
            _fmt(f.stats.promedio_aprobadas),
            _fmt(f.stats.promedio_cursadas), f.ficha.ultimo_periodo,
        ])
    return encabezados, datos


# --------------------------------------------------------------------------- #
#  API principal
# --------------------------------------------------------------------------- #
def generar_lote(
    reg: Registro,
    filtro: FiltroLote | None = None,
    tipos: Iterable[str] | None = None,
    salida: str | None = None,
    *,
    max_constancias_impresas: int = 300,
    progreso: Callable[[str], None] | None = None,
) -> ResultadoLote:
    """Genera el lote de reportes y devuelve las rutas y el resumen.

    ``salida`` es una carpeta; si se omite se crea
    ``pnfPY/reportes/<fecha_hora>``. No se escribe en los DBF.
    """
    filtro = filtro or FiltroLote()
    tipos = [t for t in (tipos or TIPOS) if t in TIPOS]
    if not tipos:
        return ResultadoLote(False, "No se indico ningun tipo de reporte.")

    sedes, faltantes = _resolver_sedes(reg, filtro)
    if not sedes:
        return ResultadoLote(
            False, "No hay sedes disponibles para los filtros indicados.")

    base = salida or os.path.join(
        RAIZ, "reportes", datetime.now().strftime("%Y%m%d_%H%M%S"))
    try:
        os.makedirs(base, exist_ok=True)
    except OSError as e:
        return ResultadoLote(False, f"No se pudo crear la carpeta: {e}")

    if progreso:
        progreso("Leyendo datos...")
    filas_notas, fichas, _pnf_nombres, advertencias = _cargar_datos(
        reg, filtro, tipos, progreso)
    promedios = _promedios(fichas) if "promedios" in tipos else []

    # Si se pidio un periodo que no existe en ninguna sede, avisar.
    if "notas" in tipos and filtro.periodo.strip().lower() not in (
            PERIODOS_ULTIMO | PERIODOS_TODOS):
        if not any(f.periodo.upper() == filtro.periodo.strip().upper()
                   for f in filas_notas):
            advertencias.insert(
                0, f"El periodo {filtro.periodo!r} no tiene notas en las "
                   f"sedes seleccionadas.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archivos: list[str] = []
    ruta_xlsx = os.path.join(base, f"lote_{stamp}.xlsx")

    # Nombres planificados: el RESUMEN los lista antes de escribir los CSV.
    planificados: list[str] = [ruta_xlsx]
    if "notas" in tipos and filas_notas:
        planificados.append(os.path.join(base, "listado_notas.csv"))
    if "constancias" in tipos and fichas:
        planificados.append(os.path.join(base, "constancias_resumen.csv"))
        planificados.append(os.path.join(base, "constancias_detalle.csv"))
    if "promedios" in tipos and promedios:
        planificados.append(os.path.join(base, "promedios.csv"))

    # --- Excel ---------------------------------------------------------- #
    if progreso:
        progreso("Generando Excel...")
    wb = Workbook()
    wb.remove(wb.active)

    _hoja_resumen(
        wb, filtro=filtro, sedes=sedes, filas_notas=filas_notas,
        fichas=fichas, promedios=promedios, archivos=planificados,
        advertencias=advertencias,
        max_constancias=max_constancias_impresas)

    if "notas" in tipos and filas_notas:
        _hoja_listado(wb, filas_notas, filtro)
    if "constancias" in tipos and fichas:
        _hoja_constancias_resumen(wb, fichas)
        _hoja_constancias(wb, fichas, max_constancias_impresas)
    if "promedios" in tipos and promedios:
        _hoja_promedios(wb, promedios)
    _hoja_metodologia(wb, filtro=filtro, sedes=sedes,
                      max_constancias=max_constancias_impresas)

    wb.save(ruta_xlsx)
    archivos.append(ruta_xlsx)

    # --- CSV ------------------------------------------------------------ #
    if progreso:
        progreso("Generando CSV...")
    if "notas" in tipos and filas_notas:
        enc, datos = _csv_notas(filas_notas)
        ruta = os.path.join(base, "listado_notas.csv")
        _escribir_csv(ruta, enc, datos)
        archivos.append(ruta)
    if "constancias" in tipos and fichas:
        (enc_res, res), (enc_det, det) = _csv_constancias(fichas)
        ruta = os.path.join(base, "constancias_resumen.csv")
        _escribir_csv(ruta, enc_res, res)
        archivos.append(ruta)
        ruta = os.path.join(base, "constancias_detalle.csv")
        _escribir_csv(ruta, enc_det, det)
        archivos.append(ruta)
    if "promedios" in tipos and promedios:
        enc, datos = _csv_promedios(promedios)
        ruta = os.path.join(base, "promedios.csv")
        _escribir_csv(ruta, enc, datos)
        archivos.append(ruta)

    resumen = {
        "sedes": sedes,
        "estudiantes": len(fichas),
        "filas_notas": len(filas_notas),
        "constancias": len(fichas),
        "promedios": len(promedios),
        "constancias_impresas": (len(fichas)
                                 if len(fichas) <= max_constancias_impresas
                                 else 0),
        "archivos": archivos,
    }
    mensaje = (
        f"Lote generado en {base}: {len(fichas)} estudiante(s), "
        f"{len(filas_notas)} fila(s) de notas, {len(promedios)} promedio(s).")
    return ResultadoLote(
        True, mensaje, carpeta=base, archivos=archivos,
        resumen=resumen, advertencias=advertencias)
