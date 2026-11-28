# -*- coding: utf-8 -*-
r"""
pnfPY - REVISION DE NOTAS (consulta, comparacion y exportacion).

Este modulo NO escribe DBF. Su trabajo es dejar visible, antes de importar
una planilla, que es lo que realmente esta cargado en el INS####.DBF:

  * nota actual del DBF vs. nota traida en la planilla cifrada del docente;
  * asistencia, UC, trayecto, turno y seccion;
  * filas sin nota, no inscritas, duplicadas o con codigo de UC inexistente;
  * promedio ponderado de lo que queda en el corte revisado.

La regla de promedio y de nota minima es la misma de ``historial.py``:
aprobado >= 12 (16 si la UC es de proyecto), promedio = suma(nota x UC) /
suma(UC). La importacion real se hace con ``carga_notas.importar_planilla``
(vista previa primero y respaldo antes de escribir).
"""
from __future__ import annotations

import csv
import os
from collections import Counter
from dataclasses import dataclass, field

from . import carga_notas as CN
from .data_store import DataStore


# --------------------------------------------------------------------------- #
#  Resultado
# --------------------------------------------------------------------------- #
@dataclass
class FilaRevision:
    cedula: str
    estudiante: str
    codigo: str
    uc: str
    trayecto: str
    turno: str
    seccion: str
    nota_dbf: float | None
    nota_planilla: float | None
    asistencia: float | None
    creditos: int
    estado: str
    detalle: str = ""


@dataclass
class ResultadoRevision:
    ok: bool
    mensaje: str
    periodo: str = ""
    codigo: str = ""
    filas: list[FilaRevision] = field(default_factory=list)
    conteos: dict[str, int] = field(default_factory=dict)
    promedio: float | None = None
    creditos: int = 0


#: Etiquetas amigables para los estados (clave interna -> texto en reportes).
ESTADOS = {
    "ok": "OK (nota coincide)",
    "con nota": "CON NOTA EN DBF",
    "sin nota": "SIN NOTA EN DBF",
    "sin planilla": "SIN PLANILLA",
    "sin nota en planilla": "SIN NOTA EN PLANILLA",
    "sin nota en DBF": "SIN NOTA EN DBF",
    "diferente": "NOTA DIFERENTE",
    "sin inscripcion": "SIN INSCRIPCION",
    "duplicado": "INSCRIPCION DUPLICADA",
}


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #
def _numero(valor) -> float | None:
    if valor in (None, ""):
        return None
    try:
        return float(str(valor).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _planilla(ds: DataStore, ruta: str, password: str | None
              ) -> tuple[dict, dict, list[dict]] | None:
    """Lee la planilla COMPLETA en memoria y borra el temporal descifrado."""
    lectura, tmp = CN._leer_planilla(ds, ruta, password)
    if tmp:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return lectura


def _nombre(ds: DataStore, cedula: str) -> str:
    est = ds.estudiante(cedula)
    return est.nombre_completo if est is not None else ""


def _estado(nota_dbf: float | None, nota_plan: float | None,
            hay_planilla: bool) -> str:
    if not hay_planilla:
        return "con nota" if nota_dbf is not None else "sin nota"
    if nota_plan is None:
        return "sin nota en planilla"
    if nota_dbf is None:
        return "sin nota en DBF"
    if abs(float(nota_dbf) - float(nota_plan)) > 0.001:
        return "diferente"
    return "ok"


# --------------------------------------------------------------------------- #
#  Revision
# --------------------------------------------------------------------------- #
def revisar(ds: DataStore, *, periodo: str | None = None,
            codigo: str | None = None, planilla: str | None = None,
            password: str | None = None) -> ResultadoRevision:
    """Compara el INS del periodo con la planilla (si se indico).

    Es una operacion de SOLO LECTURA: no modifica DBF ni planillas.
    """
    ctx: dict = {}
    filas_planilla: list[dict] = []

    if planilla:
        if not os.path.isfile(planilla):
            return ResultadoRevision(False, f"No existe la planilla: {planilla}")
        lectura = _planilla(ds, planilla, password)
        if lectura is None:
            return ResultadoRevision(
                False, "No se encontro la columna CEDULA en la planilla.")
        ctx, _columnas, filas_planilla = lectura
        codigo = codigo or CN._extraer_codigo(str(ctx.get("unidad curricular", "")))
        periodo = periodo or str(ctx.get("periodo", "")).strip()
        if not codigo or not periodo:
            sec = CN._seccion_desde_nombre(ds, os.path.basename(planilla))
            if sec is not None:
                codigo = codigo or sec.codigo
                periodo = periodo or sec.periodo

    periodo = str(periodo or "").strip()
    if not periodo:
        disponibles = ds.periodos_disponibles()
        if not disponibles:
            return ResultadoRevision(False, "La sede no tiene periodos disponibles.")
        periodo = disponibles[-1]
    codigo = str(codigo or "").strip().upper()

    por_cedula: dict[str, dict] = {}
    for f in filas_planilla:
        ced = str(f.get("cedula") or "").strip()
        if ced:
            por_cedula[ced] = f

    filas: list[FilaRevision] = []
    vistos: set[tuple[str, str]] = set()
    repetidos: set[tuple[str, str]] = set()
    encontradas: set[str] = set()

    for cedula, inscripciones in ds.ins.items():
        for ins in inscripciones:
            if ins.periodo != periodo:
                continue
            if codigo and ins.codigo != codigo:
                continue
            clave = (cedula, ins.codigo)
            if clave in vistos:
                repetidos.add(clave)
            vistos.add(clave)

            uc = ds.uc_de(ins.codigo)
            plan = por_cedula.get(cedula)
            nota_dbf = ins.nota
            nota_plan = _numero(plan.get("nota")) if plan else None
            asis = _numero(plan.get("asistencia")) if plan else None
            estado = _estado(nota_dbf, nota_plan, bool(planilla))
            detalle = []
            if uc is None:
                detalle.append("UC no existe en UFO.DBF")
            if ins.borrar:
                detalle.append("Inscripcion marcada para borrar")
            filas.append(FilaRevision(
                cedula=cedula,
                estudiante=_nombre(ds, cedula),
                codigo=ins.codigo,
                uc=uc.nombre if uc else "",
                trayecto=ins.trayecto or (uc.trayecto if uc else ""),
                turno=ins.turno,
                seccion=ins.seccion,
                nota_dbf=nota_dbf,
                nota_planilla=nota_plan,
                asistencia=asis,
                creditos=(uc.uc if uc else ins.uc) or 0,
                estado=estado,
                detalle="; ".join(detalle),
            ))
            if plan:
                encontradas.add(cedula)

    # Filas de la planilla que no tienen inscripcion en este corte.
    for ced, plan in por_cedula.items():
        if ced in encontradas:
            continue
        uc = ds.uc_de(codigo) if codigo else None
        filas.append(FilaRevision(
            cedula=ced,
            estudiante=_nombre(ds, ced) or str(plan.get("nombre") or ""),
            codigo=codigo,
            uc=uc.nombre if uc else "",
            trayecto="",
            turno="",
            seccion="",
            nota_dbf=None,
            nota_planilla=_numero(plan.get("nota")),
            asistencia=_numero(plan.get("asistencia")),
            creditos=uc.uc if uc else 0,
            estado="sin inscripcion",
        ))

    for fila in filas:
        if (fila.cedula, fila.codigo) in repetidos:
            fila.estado = "duplicado"
            fila.detalle = "; ".join(
                x for x in (fila.detalle, "Varias filas para la misma cedula/UC") if x)

    filas.sort(key=lambda f: (f.codigo, f.cedula))
    conteos = dict(Counter(f.estado for f in filas))

    total = sum(f.creditos for f in filas if f.nota_dbf is not None)
    pond = sum((f.nota_dbf or 0) * f.creditos for f in filas if f.nota_dbf is not None)
    promedio = round(pond / total, 2) if total else None

    detalle = [f"{n} {ESTADOS.get(k, k).lower()}" for k, n in sorted(conteos.items())]
    mensaje = (f"{len(filas)} fila(s) revisadas en {periodo}"
               + (f" / PNF {codigo}" if codigo else ""))
    if detalle:
        mensaje += " · " + ", ".join(detalle)

    return ResultadoRevision(
        True, mensaje, periodo=periodo, codigo=codigo, filas=filas,
        conteos=conteos, promedio=promedio, creditos=total,
    )


# --------------------------------------------------------------------------- #
#  Salidas
# --------------------------------------------------------------------------- #
def exportar_csv(res: ResultadoRevision, ruta: str) -> str:
    """Escribe la revision en CSV (UTF-8 con BOM, listo para Excel)."""
    with open(ruta, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow([
            "PERIODO", "CEDULA", "ESTUDIANTE", "CODIGO UC", "UNIDAD CURRICULAR",
            "TRAYECTO", "TURNO", "SECCION", "NOTA DBF", "NOTA PLANILLA",
            "ASISTENCIA", "CREDITOS", "ESTADO", "DETALLE",
        ])
        for f in res.filas:
            w.writerow([
                res.periodo, f.cedula, f.estudiante, f.codigo, f.uc,
                f.trayecto, f.turno, f.seccion,
                "" if f.nota_dbf is None else f"{f.nota_dbf:.2f}",
                "" if f.nota_planilla is None else f"{f.nota_planilla:.2f}",
                "" if f.asistencia is None else f"{f.asistencia:.0f}",
                f.creditos, ESTADOS.get(f.estado, f.estado), f.detalle,
            ])
    return ruta


def resumen_texto(res: ResultadoRevision) -> str:
    lineas = [res.mensaje]
    if res.promedio is not None:
        lineas.append(
            f"Promedio del corte: {res.promedio:.2f} "
            f"({res.creditos} creditos con nota).")
    else:
        lineas.append("Promedio del corte: sin creditos con nota.")
    if res.conteos:
        lineas.append("Detalle:")
        for clave, n in sorted(res.conteos.items()):
            lineas.append(f"  {ESTADOS.get(clave, clave)}: {n}")
    return "\n".join(lineas)
