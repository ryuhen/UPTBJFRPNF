# -*- coding: utf-8 -*-
"""
Reporte de los 100 mejores promedios de la UPT "Jose Felix Ribas".

Fuente: CASRCE2026 (DBF de las sedes Barinas, Barinitas, Pedraza y Socopo).

Salida: un libro Excel (.xlsx) con:
    * RESUMEN                  -> fuente de datos y distribucion del Top 100.
    * TOP 100 GENERAL          -> los 100 mejores promedios de la universidad.
    * SEDE <NOMBRE>            -> Top 100 de cada sede (una hoja por sede).
    * TOP 100 POR PNF          -> Top 100 de cada PNF (filtrable por carrera).
    * METODOLOGIA              -> reglas de calculo y alcance del reporte.

Columnas solicitadas:
    NACIONALIDAD, CEDULA, NOMBRE COMPLETO, CARRERA, SEMESTRE O ANO,
    PROMEDIO, TELEFONO CONTACTO.

Reglas de calculo (las mismas del sistema legado):
    * Se recorren TODOS los INS####.DBF / INS####P.DBF / INS####I.DBF.
    * Por cada UC se toma la ULTIMA nota aprobada; si nunca aprobo, la ultima.
    * Nota minima: 12 general, 16 en UC de tipo PROYECTO (TIPO = "P").
    * Las notas 0 o vacias no se consideran (nota aun no cargada).
    * Las unidades de credito se toman del campo UC del INS y, si viene en 0,
      del catalogo UFO.DBF.
    * Promedio = suma(nota x UC) / suma(UC).
    * Solo se rankean alumnos con inscripcion en el ultimo periodo disponible
      de su sede y con un minimo de MIN_CREDITOS creditos validos.
    * Si un alumno aparece en varias sedes, su historial se une y se le asigna
      la sede de su inscripcion mas reciente.

Uso:
    python reporte_top100_universidad.py
    python reporte_top100_universidad.py --raiz "C:\\...\\CASRCE2026" --top 100
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import unicodedata
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from xml.sax.saxutils import escape

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from pnfPY.core import dbf_reader  # noqa: E402

# --------------------------------------------------------------------------- #
#  Configuracion
# --------------------------------------------------------------------------- #
RAIZ_POR_DEFECTO = next(
    (p for p in (BASE / "CASRCE2026", BASE.parent / "CASRCE2026") if p.is_dir()),
    BASE.parent / "CASRCE2026",
)

SEDES = {
    "BARINAS": Path("Data BARINAS"),
    "BARINITAS": Path("Data Barinitas") / "DBF Barinitas",
    "PEDRAZA": Path("Data Pedraza") / "DBF",
    "SOCOPO": Path("Data Socopó") / "Data PNF Socopó",
}

TOP_N = 100
MIN_CREDITOS = 30        # minimo de creditos aprobados/cursados para rankear
NOTA_MIN = 12
NOTA_MIN_PROYECTO = 16
TRAYECTO_MAX = 5

# Nombres de salida (con tildes) por PNF normalizado.
CARRERAS = {
    "AGROALIMENTACION": "PNF EN AGROALIMENTACIÓN",
    "CONSTRUCCION CIVIL": "PNF EN CONSTRUCCIÓN CIVIL",
    "ELECTRICIDAD": "PNF EN ELECTRICIDAD",
    "ELECTRONICA": "PNF EN ELECTRÓNICA",
    "INGENIERIA INDUSTRIAL": "PNF EN INGENIERÍA INDUSTRIAL",
    "MECANICA": "PNF EN MECÁNICA",
    "MEDICINA VETERINARIA": "PNF EN MEDICINA VETERINARIA",
    "NUTRICION Y DIETETICA": "PNF EN NUTRICIÓN Y DIETÉTICA",
    "SISTEMAS E INFORMATICA": "PNF EN SISTEMAS E INFORMÁTICA",
}
CARRERAS_EXCLUIDAS = {"PROGRAMA DE INDUCCION UNIVERSITARIA",
                      "TRAYECTO INICIAL UNICO"}

ENCABEZADO = ["NACIONALIDAD", "CÉDULA", "NOMBRE COMPLETO", "CARRERA",
              "SEMESTRE O AÑO", "PROMEDIO", "TELÉFONO CONTACTO"]


# --------------------------------------------------------------------------- #
#  Utilidades de texto / numeros
# --------------------------------------------------------------------------- #
def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _txt(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _sin_tildes(s: str) -> str:
    s = unicodedata.normalize("NFD", s.upper())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _canon_carrera(nombre: str) -> str:
    """Normaliza el nombre de un PNF: sin plan, sede ni anio."""
    s = _sin_tildes(nombre or "")
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"^P\.?\s*N\.?\s*F\.?\s*(EN)?\s*", "", s.strip())
    s = re.sub(r"\s+(19|20)\d{2}$", "", s.strip())
    s = re.sub(r"\s+", " ", s).strip(" -.,")
    return s.replace("INGENERIA", "INGENIERIA")


def _nombre_carrera(canon: str) -> str:
    return CARRERAS.get(canon, "PNF EN " + canon if canon else "SIN PNF")


def _periodo_orden(sufijo: str) -> int:
    return {"": 0, "I": 1, "P": 2}.get(sufijo, 9)


def _periodo_texto(anio: int, sufijo: str) -> str:
    return f"{anio}{sufijo}" if sufijo else str(anio)


def _trayecto_num(valor: Any) -> int:
    try:
        n = int(str(valor).strip() or 0)
    except ValueError:
        return 0
    return n if 1 <= n <= TRAYECTO_MAX else 0


def _limpiar_cedula(valor: Any) -> str:
    return re.sub(r"\s+", "", _txt(valor)).rstrip(".")


def _nacionalidad(valor: str, cedula: str) -> str:
    v = re.sub(r"\s+", "", _sin_tildes(valor or ""))
    if "COLOMB" in v:
        return "COLOMBIANO(A)"
    if "NICARAG" in v:
        return "NICARAGUENSE"
    if "GAMB" in v:
        return "GAMBIANO(A)"
    if "HONDUR" in v:
        return "HONDUREÑO(A)"
    if "BOLIV" in v:
        return "BOLIVIANO(A)"
    if "EXTRANJ" in v:
        return "EXTRANJERO(A)"
    # VENEZOLANO y sus muchas variantes/erratas en la base.
    if "VENEZ" in v or (v.startswith("V") and ("Z" in v or "NZ" in v)) or "VENZ" in v:
        return "VENEZOLANO(A)"
    ced = _sin_tildes(cedula or "")
    if ced.startswith("E"):
        return "EXTRANJERO(A)"
    if re.match(r"^[VEJPG]?\d", ced):
        return "VENEZOLANO(A)"
    return "SIN DATO"


def _telefono(telefonos: Iterable[str]) -> str:
    for bruto in telefonos:
        t = _txt(bruto)
        m = re.match(r"\(\s*(\d{3,4})\s*\)\s*(.*)", t)
        if m:
            area, resto = m.group(1), re.sub(r"\D", "", m.group(2))
            if len(area + resto) >= 7:
                return f"{area}-{resto}" if resto else area
            continue
        digitos = re.sub(r"\D", "", t)
        if len(digitos) < 7:
            # "0", "(    )", ceros o restos incompletos: no es un telefono util.
            continue
        if len(digitos) == 11 and digitos.startswith("0"):
            return f"{digitos[:4]}-{digitos[4:]}"
        return digitos
    return "SIN DATO"


# --------------------------------------------------------------------------- #
#  Lectura de DBF
# --------------------------------------------------------------------------- #
@dataclass
class Sede:
    nombre: str
    ruta: Path
    alm: dict[str, dict[str, Any]] = field(default_factory=dict)
    pnf: dict[str, str] = field(default_factory=dict)
    ufo: dict[tuple[str, str], tuple[int, str, str]] = field(default_factory=dict)
    ufo_codigo: dict[str, tuple[int, str, str]] = field(default_factory=dict)
    archivos: list[tuple[int, int, str, str, Path]] = field(default_factory=list)
    ultimo_periodo: tuple[int, int, str, str] | None = None
    ultimas_cedulas: set[str] = field(default_factory=set)

    @property
    def periodo_texto(self) -> str:
        if not self.ultimo_periodo:
            return ""
        anio, _orden, sufijo, _archivo = self.ultimo_periodo
        return _periodo_texto(anio, sufijo)

    @property
    def archivo_texto(self) -> str:
        return self.ultimo_periodo[3] if self.ultimo_periodo else ""


def _listar_ins(data_dir: Path) -> list[tuple[int, int, str, str, Path]]:
    """INS####[IP].DBF -> [(anio, orden, sufijo, periodo, ruta)] ordenado."""
    out = []
    for f in data_dir.iterdir():
        low = f.name.lower()
        if not (low.startswith("ins") and low.endswith(".dbf")):
            continue
        stem = f.name[3:-4].upper()
        base = stem.rstrip("IP")
        sufijo = stem[len(base):]
        if len(base) != 4 or not base.isdigit() or sufijo not in ("", "I", "P"):
            continue
        anio = int(base)
        out.append((anio, _periodo_orden(sufijo), sufijo,
                    _periodo_texto(anio, sufijo), f))
    return sorted(out, key=lambda x: (x[0], x[1], x[4].name.upper()))


def _cargar_sede(nombre: str, ruta: Path) -> Sede:
    sede = Sede(nombre=nombre, ruta=ruta)
    if not ruta.is_dir():
        print(f"  ! {nombre}: no existe la carpeta {ruta}")
        return sede

    alm = dbf_reader.find_dbf(str(ruta), "ALM")
    if alm:
        for r in dbf_reader.read_dbf(
                alm, fields={"A_ID", "A_NOMBRE", "A_APELLIDO", "A_NACIONAL",
                             "A_TEL1", "A_TEL2", "A_TEL3"}).rows:
            ced = _limpiar_cedula(r.get("A_ID"))
            if not ced:
                continue
            sede.alm[ced] = {
                "nombres": _txt(r.get("A_NOMBRE")),
                "apellidos": _txt(r.get("A_APELLIDO")),
                "nacionalidad": _txt(r.get("A_NACIONAL")),
                "telefonos": [_txt(r.get(k)) for k in ("A_TEL1", "A_TEL2", "A_TEL3")],
            }
    else:
        print(f"  ! {nombre}: no se encontro ALM.DBF")

    pnf = dbf_reader.find_dbf(str(ruta), "PNF")
    if pnf:
        for r in dbf_reader.read_dbf(pnf, fields={"PNF_CODIGO", "PNF_NOMBRE"}).rows:
            cod = _txt(r.get("PNF_CODIGO"))
            if cod:
                sede.pnf[cod] = _txt(r.get("PNF_NOMBRE"))

    ufo = dbf_reader.find_dbf(str(ruta), "UFO")
    if ufo:
        for r in dbf_reader.read_dbf(
                ufo, fields={"PNF_CODIGO", "CODIGO", "UC", "TIPO", "TRAYECTO"}).rows:
            cod = _txt(r.get("CODIGO"))
            if not cod:
                continue
            datos = (int(_num(r.get("UC")) or 0),
                     _txt(r.get("TIPO")).upper(),
                     _txt(r.get("TRAYECTO")))
            car = _txt(r.get("PNF_CODIGO"))
            sede.ufo[(car, cod)] = datos
            sede.ufo_codigo.setdefault(cod, datos)

    sede.archivos = _listar_ins(ruta)
    return sede


def _creditos(sede: Sede, carrera: str, codigo: str, uc_ins: float | None,
              tipo_ins: str) -> tuple[int, str, str]:
    """(UC, TIPO, TRAYECTO) del INS con respaldo en el catalogo UFO."""
    ufo = sede.ufo.get((carrera, codigo)) or sede.ufo_codigo.get(codigo)
    uc = int(uc_ins or 0)
    tipo = tipo_ins
    trayecto = ""
    if ufo:
        if uc <= 0:
            uc = ufo[0]
        if not tipo:
            tipo = ufo[1]
        trayecto = ufo[2]
    return uc, tipo, trayecto


# --------------------------------------------------------------------------- #
#  Calculo
# --------------------------------------------------------------------------- #
@dataclass
class _MejorUC:
    aprobada_orden: tuple[int, int, int] | None = None
    aprobada_nota: float | None = None
    aprobada_uc: int = 0
    ultima_orden: tuple[int, int, int] | None = None
    ultima_nota: float | None = None
    ultima_uc: int = 0


@dataclass
class Alumno:
    cedula: str
    nombre: str
    nacionalidad: str
    telefono: str
    carrera: str
    carrera_canon: str
    semestre: str
    promedio: float
    promedio_exacto: float
    total_uc: int
    n_uc: int
    aprobadas: int
    sede: str
    ultimo_periodo: str


def _procesar(sedes: dict[str, Sede], pnf_global: dict[str, str]) -> tuple[list[Alumno], dict[str, dict]]:
    # (cedula, carrera_canon, codigo_uc) -> mejor intento
    mejores: dict[tuple[str, str, str], _MejorUC] = {}
    # (cedula, carrera_canon) -> trayecto maximo
    trayectorias: dict[tuple[str, str], int] = {}
    # cedula -> (periodo, secuencia, sede) de su inscripcion mas reciente
    ultimo_alumno: dict[str, tuple[tuple[int, int, int], str]] = {}
    secuencia = 0
    descartes_sin_uc = 0
    descartes_sin_nota = 0

    for sede in sedes.values():
        for anio, orden_p, sufijo, periodo, ruta in sede.archivos:
            if ruta.stat().st_size < 100:
                continue
            try:
                tabla = dbf_reader.read_dbf(
                    str(ruta),
                    fields={"A_ID", "CARRERA", "CODIGO", "TRAYECTO", "NOTA",
                            "UC", "TIPO", "BORRAR"})
            except Exception as e:
                print(f"  ! {sede.nombre}: {ruta.name}: {e}")
                continue

            ceds_archivo: set[str] = set()
            for r in tabla.rows:
                ced = _limpiar_cedula(r.get("A_ID"))
                cod = _txt(r.get("CODIGO"))
                if not ced or not cod:
                    continue
                if r.get("BORRAR") is True:
                    continue
                car = _txt(r.get("CARRERA"))
                ceds_archivo.add(ced)
                secuencia += 1

                orden = (anio, orden_p, secuencia)
                actual = ultimo_alumno.get(ced)
                if actual is None or orden > actual[0]:
                    ultimo_alumno[ced] = (orden, sede.nombre)

                if not car:
                    continue
                canon = _canon_carrera(pnf_global.get(car, car))
                if canon in CARRERAS_EXCLUIDAS or not canon:
                    continue

                nota = _num(r.get("NOTA"))
                if nota is not None and nota <= 0:
                    nota = None
                uc, tipo, tray_ufo = _creditos(
                    sede, car, cod, _num(r.get("UC")), _txt(r.get("TIPO")).upper())

                tray = _trayecto_num(r.get("TRAYECTO")) or _trayecto_num(tray_ufo)
                if tray:
                    clave_tray = (ced, canon)
                    trayectorias[clave_tray] = max(trayectorias.get(clave_tray, 0), tray)

                if nota is None:
                    descartes_sin_nota += 1
                    continue
                if uc <= 0:
                    descartes_sin_uc += 1
                    continue

                clave = (ced, canon, cod)
                mejor = mejores.get(clave)
                if mejor is None:
                    mejor = mejores[clave] = _MejorUC()
                minimo = NOTA_MIN_PROYECTO if tipo == "P" else NOTA_MIN
                if nota >= minimo:
                    if mejor.aprobada_orden is None or orden >= mejor.aprobada_orden:
                        mejor.aprobada_orden = orden
                        mejor.aprobada_nota = nota
                        mejor.aprobada_uc = uc
                if mejor.ultima_orden is None or orden >= mejor.ultima_orden:
                    mejor.ultima_orden = orden
                    mejor.ultima_nota = nota
                    mejor.ultima_uc = uc

            if ceds_archivo:
                sede.ultimo_periodo = (anio, orden_p, sufijo, ruta.name)
                sede.ultimas_cedulas = ceds_archivo

    # Agregados por (cedula, carrera)
    agregados: dict[tuple[str, str], dict[str, int | float]] = {}
    for (ced, canon, _cod), m in mejores.items():
        if m.aprobada_orden is not None and m.aprobada_nota is not None:
            nota, uc = m.aprobada_nota, m.aprobada_uc
            aprobada = 1
        elif m.ultima_nota is not None and m.ultima_uc > 0:
            nota, uc = m.ultima_nota, m.ultima_uc
            aprobada = 0
        else:
            continue
        if uc <= 0:
            continue
        clave = (ced, canon)
        a = agregados.setdefault(clave, {"pond": 0.0, "uc": 0, "nuc": 0, "aprob": 0})
        a["pond"] += nota * uc
        a["uc"] += uc
        a["nuc"] += 1
        a["aprob"] += aprobada

    activos: set[str] = set()
    for sede in sedes.values():
        activos |= sede.ultimas_cedulas

    # Una fila por alumno: su carrera principal (la de mayor carga de UC).
    por_ced: dict[str, list[tuple[str, dict[str, int | float]]]] = defaultdict(list)
    for (ced, canon), a in agregados.items():
        if ced in activos and int(a["uc"]) > 0:
            por_ced[ced].append((canon, a))

    alm_global: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for sede in sedes.values():
        for ced, info in sede.alm.items():
            alm_global[ced].append((sede.nombre, info))

    alumnos: list[Alumno] = []
    for ced, opciones in por_ced.items():
        canon, a = max(
            opciones,
            key=lambda x: (int(x[1]["uc"]), float(x[1]["pond"]) / int(x[1]["uc"]),
                           int(x[1]["nuc"])),
        )
        total_uc = int(a["uc"])
        if total_uc < MIN_CREDITOS:
            continue

        ultimo = ultimo_alumno.get(ced)
        sede_nombre = ultimo[1] if ultimo else ""
        info = _elegir_info(alm_global.get(ced, []), sede_nombre)
        trayecto = trayectorias.get((ced, canon), 0)
        alumnos.append(Alumno(
            cedula=ced,
            nombre=_nombre_completo(info),
            nacionalidad=_nacionalidad(info.get("nacionalidad", ""), ced),
            telefono=_telefono(info.get("telefonos", [])),
            carrera=_nombre_carrera(canon),
            carrera_canon=canon,
            semestre=f"TRAYECTO {trayecto}" if trayecto else "SIN DATO",
            promedio=round(float(a["pond"]) / total_uc, 2),
            promedio_exacto=float(a["pond"]) / total_uc,
            total_uc=total_uc,
            n_uc=int(a["nuc"]),
            aprobadas=int(a["aprob"]),
            sede=sede_nombre,
            ultimo_periodo=(sedes[sede_nombre].periodo_texto if sede_nombre else ""),
        ))

    alumnos.sort(key=lambda x: (-x.promedio_exacto, -x.total_uc,
                                x.nombre or x.cedula, x.cedula))
    extra = {"sin_nota": descartes_sin_nota, "sin_uc": descartes_sin_uc,
             "activos": len(activos), "con_promedio": len(por_ced)}
    return alumnos, extra


def _elegir_info(entradas: list[tuple[str, dict[str, Any]]],
                 sede_pref: str) -> dict[str, Any]:
    if not entradas:
        return {}
    ordenadas = sorted(
        entradas,
        key=lambda e: (e[0] != sede_pref, not e[1].get("nombres"),
                       not e[1].get("apellidos"), not any(e[1].get("telefonos", []))),
    )
    nombres = next((e[1]["nombres"] for e in ordenadas if e[1].get("nombres")), "")
    apellidos = next((e[1]["apellidos"] for e in ordenadas if e[1].get("apellidos")), "")
    nacionalidad = next((e[1]["nacionalidad"] for e in ordenadas
                         if e[1].get("nacionalidad")), "")
    telefonos: list[str] = []
    for _sede, info in ordenadas:
        for t in info.get("telefonos", []):
            if t and t not in telefonos:
                telefonos.append(t)
    return {"nombres": nombres, "apellidos": apellidos,
            "nacionalidad": nacionalidad, "telefonos": telefonos}


def _nombre_completo(info: dict[str, Any]) -> str:
    nombres = " ".join((info.get("nombres") or "").split())
    apellidos = " ".join((info.get("apellidos") or "").split())
    nombre = f"{apellidos} {nombres}".strip()
    # Los DBF se decodifican en latin-1; la Ñ/ñ de CP850 llega como ¥/¤.
    nombre = nombre.replace("¥", "Ñ").replace("¤", "ñ")
    return nombre or "SIN NOMBRE EN ALM"


# --------------------------------------------------------------------------- #
#  Escritor XLSX (solo biblioteca estandar)
# --------------------------------------------------------------------------- #
S_TITLE, S_SUBTITLE, S_NOTE, S_HEADER = 1, 2, 3, 4
S_TEXT, S_CENTER, S_NUM, S_INT = 5, 6, 7, 8
S_SECTION, S_TOTAL_TEXT, S_TOTAL_NUM = 9, 10, 11
S_TOP_TEXT, S_TOP_CENTER, S_TOP_NUM, S_TOP_INT = 12, 13, 14, 15
S_WRAP = 16


@dataclass(frozen=True)
class C:
    valor: Any
    estilo: int = S_TEXT


def _col(n: int) -> str:
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _normalizar_celda(celda: Any) -> tuple[Any, int]:
    if isinstance(celda, C):
        return celda.valor, celda.estilo
    if celda is None:
        return None, 0
    if isinstance(celda, str):
        return celda, S_TEXT
    if isinstance(celda, bool):
        return ("SI" if celda else "NO"), S_TEXT
    if isinstance(celda, int):
        return celda, S_INT
    if isinstance(celda, float):
        return celda, S_NUM
    return celda, S_TEXT


def _limpiar_xml(txt: str) -> str:
    return "".join(c for c in txt if c in "\t\n\r" or ord(c) >= 0x20)


class LibroXlsx:
    def __init__(self) -> None:
        self.hojas: list[tuple[str, str]] = []

    def agregar(self, nombre: str, filas: list[list[Any]], anchos: list[int],
                combinaciones: list[str] | None = None,
                filtro: str | None = None,
                congelar_filas: int | None = None,
                alturas: dict[int, int] | None = None,
                paisaje: bool = True) -> None:
        combinaciones = combinaciones or []
        alturas = alturas or {}
        ncols = max((len(f) for f in filas), default=1)
        ncols = max(ncols, len(anchos))
        ultima_col = _col(ncols)
        ultima_fila = max(len(filas), 1)

        xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
               '<sheetPr><pageSetUpPr fitToPage="1"/></sheetPr>',
               f'<dimension ref="A1:{ultima_col}{ultima_fila}"/>',
               '<sheetViews><sheetView workbookViewId="0">']
        if congelar_filas:
            xml.append(
                f'<pane ySplit="{congelar_filas}" topLeftCell="A{congelar_filas + 1}" '
                'activePane="bottomLeft" state="frozen"/>'
                f'<selection pane="bottomLeft" activeCell="A{congelar_filas + 1}" '
                f'sqref="A{congelar_filas + 1}"/>')
        xml.append('</sheetView></sheetViews>')
        xml.append('<sheetFormatPr defaultRowHeight="15"/>')
        if anchos:
            xml.append('<cols>')
            for i, ancho in enumerate(anchos, 1):
                xml.append(f'<col min="{i}" max="{i}" width="{ancho}" customWidth="1"/>')
            xml.append('</cols>')

        xml.append('<sheetData>')
        for i, fila in enumerate(filas, 1):
            attrs = f' r="{i}"'
            if i in alturas:
                attrs += f' ht="{alturas[i]}" customHeight="1"'
            celdas = []
            for j, celda in enumerate(fila, 1):
                valor, estilo = _normalizar_celda(celda)
                ref = f"{_col(j)}{i}"
                if valor is None or valor == "":
                    if estilo:
                        celdas.append(f'<c r="{ref}" s="{estilo}"/>')
                    continue
                if isinstance(valor, (int, float)):
                    if isinstance(valor, float):
                        if math.isnan(valor) or math.isinf(valor):
                            continue
                        numero = f"{valor:.2f}"
                    else:
                        numero = str(valor)
                    celdas.append(f'<c r="{ref}" s="{estilo}"><v>{numero}</v></c>')
                else:
                    texto = escape(_limpiar_xml(str(valor)))
                    celdas.append(
                        f'<c r="{ref}" s="{estilo}" t="inlineStr">'
                        f'<is><t xml:space="preserve">{texto}</t></is></c>')
            xml.append(f'<row{attrs}>' + "".join(celdas) + '</row>')
        xml.append('</sheetData>')

        if filtro:
            xml.append(f'<autoFilter ref="{filtro}"/>')
        if combinaciones:
            xml.append(f'<mergeCells count="{len(combinaciones)}">')
            for rango in combinaciones:
                xml.append(f'<mergeCell ref="{rango}"/>')
            xml.append('</mergeCells>')
        xml.append('<pageMargins left="0.3" right="0.3" top="0.5" bottom="0.5" '
                   'header="0.2" footer="0.2"/>')
        if paisaje:
            xml.append('<pageSetup paperSize="9" orientation="landscape" '
                       'fitToWidth="1" fitToHeight="0"/>')
        else:
            xml.append('<pageSetup paperSize="1" orientation="portrait" '
                       'fitToWidth="1" fitToHeight="0"/>')
        xml.append('</worksheet>')
        self.hojas.append((nombre, "".join(xml)))

    def guardar(self, ruta: Path) -> None:
        n = len(self.hojas)
        content_types = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        ]
        for i in range(1, n + 1):
            content_types.append(
                f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        content_types.append(
            '<Override PartName="/xl/styles.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>')
        content_types.append('</Types>')

        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>')

        sheets_xml = []
        rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
        for i, (nombre, _xml) in enumerate(self.hojas, 1):
            sheets_xml.append(
                f'<sheet name="{escape(nombre)}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(
                f'<Relationship Id="rId{i}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{i}.xml"/>')
        rels.append(
            f'<Relationship Id="rId{n + 1}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
            'Target="styles.xml"/>')
        rels.append('</Relationships>')

        workbook = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<bookViews><workbookView activeTab="0"/></bookViews>'
            '<sheets>' + "".join(sheets_xml) + '</sheets></workbook>')

        styles = _estilos_xml()

        ruta.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", "".join(content_types))
            z.writestr("_rels/.rels", root_rels)
            z.writestr("xl/workbook.xml", workbook)
            z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
            z.writestr("xl/styles.xml", styles)
            for i, (_nombre, xml) in enumerate(self.hojas, 1):
                z.writestr(f"xl/worksheets/sheet{i}.xml", xml)


def _estilos_xml() -> str:
    def xf(numfmt: int, font: int, fill: int, border: int, *,
           align: str = "", wrap: bool = False) -> str:
        attrs = (f' numFmtId="{numfmt}" fontId="{font}" fillId="{fill}" '
                 f'borderId="{border}" xfId="0"')
        if numfmt:
            attrs += ' applyNumberFormat="1"'
        if font:
            attrs += ' applyFont="1"'
        if fill:
            attrs += ' applyFill="1"'
        if border:
            attrs += ' applyBorder="1"'
        if align or wrap:
            attrs += ' applyAlignment="1"'
            al = []
            if align:
                al.append(f'horizontal="{align}"')
            al.append('vertical="center"')
            if wrap:
                al.append('wrapText="1"')
            return f'<xf{attrs}><alignment {" ".join(al)}/></xf>'
        return f'<xf{attrs}/>'

    xfs = [
        xf(0, 0, 0, 0),                                   # 0 default
        xf(0, 2, 0, 0, align="center"),                   # 1 titulo
        xf(0, 3, 0, 0, align="center"),                   # 2 subtitulo
        xf(0, 4, 0, 0, align="left"),                     # 3 nota
        xf(0, 1, 2, 1, align="center", wrap=True),        # 4 encabezado
        xf(0, 0, 0, 1, align="left"),                     # 5 texto
        xf(0, 0, 0, 1, align="center"),                   # 6 centro
        xf(2, 0, 0, 1, align="center"),                   # 7 promedio
        xf(1, 0, 0, 1, align="center"),                   # 8 entero
        xf(0, 1, 2, 1, align="left"),                     # 9 seccion
        xf(0, 5, 3, 1, align="left"),                     # 10 total texto
        xf(2, 5, 3, 1, align="center"),                   # 11 total numero
        xf(0, 5, 4, 1, align="left"),                     # 12 top texto
        xf(0, 5, 4, 1, align="center"),                   # 13 top centro
        xf(2, 5, 4, 1, align="center"),                   # 14 top promedio
        xf(1, 5, 4, 1, align="center"),                   # 15 top entero
        xf(0, 0, 0, 1, align="left", wrap=True),          # 16 texto wrap
    ]

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="6">'
        '<font><sz val="11"/><color rgb="FF000000"/><name val="Calibri"/><family val="2"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/><family val="2"/></font>'
        '<font><b/><sz val="16"/><color rgb="FF1F4E78"/><name val="Calibri"/><family val="2"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF1F4E78"/><name val="Calibri"/><family val="2"/></font>'
        '<font><i/><sz val="10"/><color rgb="FF595959"/><name val="Calibri"/><family val="2"/></font>'
        '<font><b/><sz val="11"/><color rgb="FF000000"/><name val="Calibri"/><family val="2"/></font>'
        '</fonts>'
        '<fills count="6">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E78"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFDDEBF7"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFF2CC"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF2F2F2"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFBFBFBF"/></left>'
        '<right style="thin"><color rgb="FFBFBFBF"/></right>'
        '<top style="thin"><color rgb="FFBFBFBF"/></top>'
        '<bottom style="thin"><color rgb="FFBFBFBF"/></bottom>'
        '<diagonal/></border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        f'<cellXfs count="{len(xfs)}">' + "".join(xfs) + '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )


# --------------------------------------------------------------------------- #
#  Armado de las hojas
# --------------------------------------------------------------------------- #
def _fila_datos(a: Alumno, puesto: int, *, con_carrera: bool = True,
                con_sede: bool = True, puesto_estilo: int | None = None) -> list[Any]:
    top = puesto <= 3
    e_texto = S_TOP_TEXT if top else S_TEXT
    e_centro = S_TOP_CENTER if top else S_CENTER
    e_num = S_TOP_NUM if top else S_NUM
    e_int = S_TOP_INT if top else S_INT
    fila: list[Any] = [C(puesto, puesto_estilo or e_int), C(a.nacionalidad, e_texto),
                       C(a.cedula, e_centro), C(a.nombre, e_texto)]
    if con_carrera:
        fila.append(C(a.carrera, e_texto))
    fila.extend([C(a.semestre, e_centro), C(a.promedio, e_num),
                 C(a.telefono, e_centro)])
    if con_sede:
        fila.append(C(a.sede, e_centro))
    fila.extend([C(a.n_uc, e_int), C(a.total_uc, e_int)])
    return fila


def _hoja_ranking(libro: LibroXlsx, nombre: str, titulo: str, subtitulo: str,
                  nota: str, alumnos: list[Alumno], *, con_sede: bool,
                  con_carrera: bool = True,
                  encabezado: list[str] | None = None) -> None:
    enc = encabezado or (["PUESTO"] + ENCABEZADO + (["SEDE"] if con_sede else [])
                         + ["UC CURSADAS", "CRÉDITOS"])
    filas: list[list[Any]] = [
        [C(titulo, S_TITLE)],
        [C(subtitulo, S_SUBTITLE)],
        [C(nota, S_NOTE)],
        [],
        [C(t, S_HEADER) for t in enc],
    ]
    for i, a in enumerate(alumnos, 1):
        filas.append(_fila_datos(a, i, con_carrera=con_carrera, con_sede=con_sede))
    ncols = len(enc)
    ultima_col = _col(ncols)
    ultima_fila = len(filas)
    if con_sede and con_carrera:
        anchos = [8, 18, 14, 42, 36, 16, 10, 19, 14, 12, 10]
    elif con_carrera:
        anchos = [8, 18, 14, 42, 36, 16, 10, 19, 12, 10]
    else:
        anchos = [8, 18, 14, 42, 16, 10, 19, 14, 12, 10]
    libro.agregar(
        nombre, filas, anchos,
        combinaciones=[f"A1:{ultima_col}1", f"A2:{ultima_col}2", f"A3:{ultima_col}3"],
        filtro=f"A5:{ultima_col}{ultima_fila}",
        congelar_filas=5,
        alturas={1: 26, 2: 20, 4: 8, 5: 32},
    )


def _hoja_resumen(libro: LibroXlsx, sedes: dict[str, Sede],
                  alumnos: list[Alumno], top: list[Alumno],
                  extra: dict[str, int]) -> None:
    filas: list[list[Any]] = [
        [C("UNIVERSIDAD POLITÉCNICA TERRITORIAL \"JOSÉ FÉLIX RIBAS\"", S_TITLE)],
        [C("RESUMEN DEL REPORTE DE LOS 100 MEJORES PROMEDIOS", S_SUBTITLE)],
        [C(f"Generado: {datetime.now():%d/%m/%Y %H:%M} · "
           f"Alumnos elegibles: {len(alumnos):,} · Escala 1–20", S_NOTE)],
        [],
    ]

    def seccion(texto: str) -> None:
        filas.append([])
        filas.append([C(texto, S_SECTION)])
        filas[-1].extend([C("", S_SECTION)] * 5)

    def encabezados(cols: list[str]) -> None:
        filas.append([C(c, S_HEADER) for c in cols])

    # Fuente por sede
    seccion("FUENTE DE DATOS Y COBERTURA POR SEDE")
    encabezados(["SEDE", "ÚLTIMO PERÍODO", "ARCHIVO INS",
                 "INSCRITOS EN EL PERÍODO", "ALUMNOS ELEGIBLES",
                 "ALUMNOS EN EL TOP 100"])
    en_top = defaultdict(int)
    for a in top:
        en_top[a.sede] += 1
    elegibles_sede = defaultdict(int)
    for a in alumnos:
        elegibles_sede[a.sede] += 1
    for nombre, sede in sedes.items():
        filas.append([C(nombre, S_TEXT),
                      C(sede.periodo_texto or "SIN DATOS", S_CENTER),
                      C(sede.archivo_texto or "—", S_CENTER),
                      C(len(sede.ultimas_cedulas), S_INT),
                      C(elegibles_sede[nombre], S_INT),
                      C(en_top[nombre], S_INT)])
    filas.append([C("TOTAL", S_TOTAL_TEXT),
                  C("", S_TOTAL_TEXT), C("", S_TOTAL_TEXT),
                  C(sum(len(s.ultimas_cedulas) for s in sedes.values()), S_TOTAL_NUM),
                  C(len(alumnos), S_TOTAL_NUM),
                  C(len(top), S_TOTAL_NUM)])

    # Distribucion del top 100 por sede
    seccion("DISTRIBUCIÓN DEL TOP 100 POR SEDE")
    encabezados(["SEDE", "ALUMNOS EN EL TOP 100", "% DEL TOP 100",
                 "MEJOR PUESTO", "MEJOR PROMEDIO", ""])
    for nombre in sedes:
        grupo = [a for a in top if a.sede == nombre]
        if not grupo:
            filas.append([C(nombre, S_TEXT), C(0, S_INT), C("0,0%", S_CENTER),
                          C("—", S_CENTER), C("—", S_CENTER), C("", S_TEXT)])
            continue
        puesto = top.index(grupo[0]) + 1
        filas.append([C(nombre, S_TEXT), C(len(grupo), S_INT),
                      C(f"{len(grupo) / max(len(top), 1):.1%}".replace(".", ","),
                        S_CENTER),
                      C(puesto, S_INT), C(grupo[0].promedio, S_NUM), C("", S_TEXT)])

    # Distribucion por PNF
    seccion("DISTRIBUCIÓN DEL TOP 100 POR PNF")
    encabezados(["CARRERA (PNF)", "ALUMNOS EN EL TOP 100", "% DEL TOP 100",
                 "MEJOR PUESTO", "MEJOR PROMEDIO", "ELEGIBLES EN EL PNF"])
    por_pnf: dict[str, list[Alumno]] = defaultdict(list)
    for a in alumnos:
        por_pnf[a.carrera].append(a)
    for carrera in sorted(por_pnf):
        grupo_top = [a for a in top if a.carrera == carrera]
        if not grupo_top:
            continue
        puesto = top.index(grupo_top[0]) + 1
        filas.append([C(carrera, S_TEXT), C(len(grupo_top), S_INT),
                      C(f"{len(grupo_top) / max(len(top), 1):.1%}".replace(".", ","),
                        S_CENTER),
                      C(puesto, S_INT), C(grupo_top[0].promedio, S_NUM),
                      C(len(por_pnf[carrera]), S_INT)])

    total_insc = sum(len(s.ultimas_cedulas) for s in sedes.values())
    filas.append([])
    filas.append([C("Nota: el Top 100 general se ordena por promedio ponderado; "
                    "los empates se resuelven por mayor cantidad de UC.", S_NOTE)])
    filas.append([C(f"Se excluyen {extra['sin_nota']:,} registros sin nota y "
                    f"{extra['sin_uc']:,} sin créditos. Mínimo para rankear: "
                    f"{MIN_CREDITOS} créditos.", S_NOTE)])
    filas.append([C(f"Los {total_insc:,} inscritos por sede corresponden a "
                    f"{extra['activos']:,} alumnos únicos: "
                    f"{total_insc - extra['activos']:,} registran actividad en más "
                    "de una sede y se cuentan una sola vez en el ranking.", S_NOTE)])

    anchos = [34, 18, 30, 17, 18, 20]
    ncols = 6
    libro.agregar("RESUMEN", filas, anchos,
                  combinaciones=[f"A1:{_col(ncols)}1", f"A2:{_col(ncols)}2",
                                 f"A3:{_col(ncols)}3"],
                  alturas={1: 26, 2: 20, 4: 8})


def _hoja_metodologia(libro: LibroXlsx, sedes: dict[str, Sede],
                      alumnos: list[Alumno], extra: dict[str, int],
                      raiz: Path) -> None:
    filas: list[list[Any]] = [
        [C("METODOLOGÍA DEL REPORTE", S_TITLE)],
        [C("100 mejores promedios · UPT \"José Félix Ribas\"", S_SUBTITLE)],
        [],
    ]

    def titulo(texto: str) -> None:
        filas.append([C(texto, S_SECTION)] + [C("", S_SECTION)] * 3)

    def parrafo(texto: str) -> None:
        filas.append([C(texto, S_WRAP)] + [C("", S_WRAP)] * 3)
        filas.append([C("", S_TEXT)] * 4)

    parrafo(f"Fuente: {raiz}")
    parrafo("Períodos utilizados: " + " · ".join(
        f"{n}: {s.periodo_texto or 'sin datos'} ({s.archivo_texto or '—'})"
        for n, s in sedes.items()))

    titulo("1. UNIVERSO DEL RANKING")
    parrafo("Se incluyen alumnos con al menos una inscripción en el último período "
            "disponible de su sede y con un mínimo de "
            f"{MIN_CREDITOS} créditos en UC con nota. "
            f"Alumnos elegibles en este corte: {len(alumnos):,}.")
    parrafo(f"Alumnos activos únicos (sin duplicar entre sedes): "
            f"{extra['activos']:,}. La suma de inscritos por sede es mayor porque "
            "algunos alumnos tienen actividad en más de una sede. "
            f"Registros descartados por nota vacía/0: {extra['sin_nota']:,}; "
            f"por UC sin créditos: {extra['sin_uc']:,}.")

    titulo("2. CÁLCULO DEL PROMEDIO")
    parrafo("Se recorren todos los archivos INS####.DBF, INS####P.DBF e INS####I.DBF "
            "de cada sede. Por cada UC se toma la última nota aprobada; si el alumno "
            "nunca aprobó, se toma la última nota registrada.")
    parrafo(f"Nota mínima aprobatoria: {NOTA_MIN} general y {NOTA_MIN_PROYECTO} "
            "para UC de proyecto (TIPO = P en UFO.DBF). Las notas 0 o vacías se "
            "consideran 'aún no cargadas' y no se promedian.")
    parrafo("Las unidades de crédito se toman del campo UC de la inscripción y, "
            "cuando viene en 0, del catálogo UFO.DBF. Fórmula: "
            "PROMEDIO = Σ(nota × UC) / Σ(UC).")

    titulo("3. CARRERA, SEDE Y SEMESTRE")
    parrafo("La carrera se normaliza a nivel de PNF: las variantes de plan "
            "(2008, 2010, 2011, 2012, 2014, 2019, 2020, PIU, etc.) se agrupan en "
            "un mismo PNF. Se excluyen los programas de inducción (0PIU) y el "
            "trayecto inicial (0TIU).")
    parrafo("Si un alumno tiene historial en varias sedes, su historial se une y "
            "se le asigna la sede de su inscripción más reciente. El promedio usa "
            "todas las UC válidas de su PNF.")
    parrafo("SEMESTRE O AÑO se informa como TRAYECTO n, tomando el trayecto más "
            "alto válido (1 a 5) del historial del alumno en su PNF; si el INS no "
            "lo trae, se usa el TRAYECTO de UFO.DBF.")

    titulo("4. ORDEN Y DESEMPATES")
    parrafo("El Top 100 general se ordena por promedio ponderado de mayor a menor. "
            "Los empates se resuelven por mayor cantidad de UC cursadas y, si "
            "persiste, por nombre. Los Top 100 por sede y por PNF se calculan de "
            "forma independiente con las mismas reglas.")
    parrafo("Cuando una sede o un PNF tiene menos de 100 alumnos elegibles se "
            "listan todos. Por eso pueden aparecer promedios inferiores a "
            f"{NOTA_MIN}: son alumnos con UC no aprobadas cuya última nota "
            "registrada se incluye en el cálculo.")

    titulo("5. CALIDAD DE DATOS")
    parrafo("Nacionalidad: se normaliza el valor de ALM.DBF (la base contiene "
            "erratas y campos vacíos). Si está vacío, se infiere del prefijo de la "
            "cédula (E = extranjero; V/numérica = venezolano).")
    parrafo("Teléfono: se toma el primer A_TEL1/A_TEL2/A_TEL3 con al menos 7 "
            "dígitos; valores como '0' o áreas vacías se descartan. Si no hay "
            "dato, se muestra 'SIN DATO'.")
    parrafo("El reporte es de apoyo administrativo: antes de publicar un ranking "
            "oficial se recomienda validar los casos sin teléfono y contrastar "
            "con el índice académico de los archivos G00*.DBF.")

    titulo("6. REPRODUCCIÓN")
    parrafo("Ejecutar: python reporte_top100_universidad.py   "
            "(opcional: --raiz RUTA_DE_CASRCE2026 --top 100). "
            f"Los parámetros MIN_CREDITOS={MIN_CREDITOS} y TOP_N={TOP_N} "
            "están al inicio del script.")

    libro.agregar("METODOLOGÍA", filas, [3, 45, 45, 45],
                  combinaciones=[f"A{i}:D{i}" for i in range(1, len(filas) + 1)
                                 if filas[i - 1]],
                  alturas={1: 26, 2: 20}, paisaje=False)


# --------------------------------------------------------------------------- #
#  Principal
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Genera el Excel con los 100 mejores promedios de la UPT.")
    ap.add_argument("--raiz", default=str(RAIZ_POR_DEFECTO),
                    help="Carpeta CASRCE2026 con las cuatro sedes.")
    ap.add_argument("--top", type=int, default=TOP_N,
                    help="Cantidad de puestos del ranking general (default 100).")
    ap.add_argument("--salida", default="",
                    help="Ruta del .xlsx de salida (opcional).")
    args = ap.parse_args(argv)

    raiz = Path(args.raiz).expanduser().resolve()
    if not raiz.is_dir():
        print(f"No existe la carpeta raíz: {raiz}")
        return 1

    print(f"Fuente: {raiz}")
    sedes: dict[str, Sede] = {}
    for nombre, relativo in SEDES.items():
        print(f"Leyendo {nombre} ...")
        sedes[nombre] = _cargar_sede(nombre, raiz / relativo)

    pnf_global: dict[str, str] = {}
    for sede in sedes.values():
        for cod, nombre_pnf in sede.pnf.items():
            pnf_global.setdefault(cod, nombre_pnf)

    print("Calculando promedios ...")
    alumnos, extra = _procesar(sedes, pnf_global)
    if not alumnos:
        print("No se encontraron alumnos con promedio calculable.")
        return 1

    top = alumnos[:max(1, args.top)]

    libro = LibroXlsx()
    _hoja_resumen(libro, sedes, alumnos, top, extra)
    _hoja_ranking(
        libro, "TOP 100 GENERAL",
        "UNIVERSIDAD POLITÉCNICA TERRITORIAL \"JOSÉ FÉLIX RIBAS\"",
        f"TOP {len(top)} MEJORES PROMEDIOS DE LA UNIVERSIDAD",
        "Promedio ponderado por UC · última nota aprobada (mín. 12 / 16 proyecto) · "
        f"mínimo {MIN_CREDITOS} créditos · escala 1–20",
        top, con_sede=True)

    for nombre, sede in sedes.items():
        grupo = [a for a in alumnos if a.sede == nombre]
        if not grupo:
            continue
        _hoja_ranking(
            libro, f"SEDE {nombre}",
            f"SEDE {nombre} · UPT \"JOSÉ FÉLIX RIBAS\"",
            f"TOP {min(len(grupo), args.top)} MEJORES PROMEDIOS DE LA SEDE "
            f"(período {sede.periodo_texto})",
            f"Alumnos elegibles en la sede: {len(grupo)} · "
            f"mínimo {MIN_CREDITOS} créditos · escala 1–20",
            grupo[:max(1, args.top)], con_sede=False)

    # Top por PNF en una sola hoja filtrable.
    por_pnf: dict[str, list[Alumno]] = defaultdict(list)
    for a in alumnos:
        por_pnf[a.carrera].append(a)
    filas_pnf: list[list[Any]] = [
        [C("UNIVERSIDAD POLITÉCNICA TERRITORIAL \"JOSÉ FÉLIX RIBAS\"", S_TITLE)],
        [C("TOP 100 POR PNF (CARRERA)", S_SUBTITLE)],
        [C("Cada PNF tiene su propio ranking. Use el filtro de la columna CARRERA "
           f"(PNF). Mínimo {MIN_CREDITOS} créditos · escala 1–20", S_NOTE)],
        [],
        [C(t, S_HEADER) for t in (
            ["CARRERA (PNF)", "PUESTO EN EL PNF", "NACIONALIDAD", "CÉDULA",
             "NOMBRE COMPLETO", "SEMESTRE O AÑO", "PROMEDIO",
             "TELÉFONO CONTACTO", "SEDE", "UC CURSADAS", "CRÉDITOS"])],
    ]
    for carrera in sorted(por_pnf):
        grupo = por_pnf[carrera][:max(1, args.top)]
        for i, a in enumerate(grupo, 1):
            fila = _fila_datos(a, i, con_carrera=False, con_sede=True)
            filas_pnf.append([C(carrera, S_TEXT)] + fila)
    ultima_fila_datos = len(filas_pnf)
    bajos = sum(1 for a in alumnos if a.promedio < NOTA_MIN)
    if bajos:
        filas_pnf.append([])
        filas_pnf.append([C(
            f"Nota: {bajos} de los {len(alumnos):,} alumnos elegibles tienen "
            f"promedio inferior a {NOTA_MIN} porque se incluyen UC no aprobadas "
            "(última nota registrada) en el cálculo. Aparecen solo en los PNF con "
            "menos de 100 elegibles.", S_NOTE)])
    ancho_pnf = [36, 12, 18, 14, 42, 16, 10, 19, 14, 12, 10]
    libro.agregar(
        "TOP 100 POR PNF", filas_pnf, ancho_pnf,
        combinaciones=["A1:K1", "A2:K2", "A3:K3"],
        filtro=f"A5:K{ultima_fila_datos}",
        congelar_filas=5,
        alturas={1: 26, 2: 20, 4: 8, 5: 32})

    _hoja_metodologia(libro, sedes, alumnos, extra, raiz)

    salida = (Path(args.salida).expanduser() if args.salida
              else raiz / "TOP_100_MEJORES_PROMEDIOS_UPT.xlsx")
    libro.guardar(salida)

    print("\n" + "=" * 78)
    print(f"{'SEDE':<12}{'PERÍODO':>10}{'INSCRITOS':>12}{'ELEGIBLES':>12}{'TOP 100':>10}")
    print("-" * 78)
    for nombre, sede in sedes.items():
        en_top = sum(1 for a in top if a.sede == nombre)
        elegibles = sum(1 for a in alumnos if a.sede == nombre)
        print(f"{nombre:<12}{sede.periodo_texto:>10}"
              f"{len(sede.ultimas_cedulas):>12,}{elegibles:>12,}{en_top:>10}")
    print("-" * 78)
    print(f"{'TOTAL':<12}{'':>10}"
          f"{sum(len(s.ultimas_cedulas) for s in sedes.values()):>12,}"
          f"{len(alumnos):>12,}{len(top):>10}")
    print("=" * 78)
    print(f"\nTop {len(top)} general:")
    for i, a in enumerate(top[:10], 1):
        print(f"{i:>4}. {a.promedio:>6.2f}  {a.nombre:<42} "
              f"{a.carrera:<32} {a.sede}")
    print(f"\nGenerado: {salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
