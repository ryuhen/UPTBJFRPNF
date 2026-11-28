# -*- coding: utf-8 -*-
"""
pnfPY - Top N mejores promedios ponderados de TODAS las sedes.

Recorre una lista de carpetas de sedes (cada una con ALM.DBF, INS####.DBF y
UFO.DBF), calcula el promedio ponderado de cada estudiante con la misma regla
del historial (ultima nota aprobada; si nunca aprobo, la ultima reprobada;
nota minima 12 general / 16 proyecto) y devuelve/ordena el top N global.

Uso como script:
    python -m pnfPY.core.top_promedios <carpeta_raiz> [--top 100]

Cada subcarpeta (recursivamente) que contenga ALM.DBF se toma como una sede.
Escribe el resultado en CSV junto al script de ejecucion si se usa como script.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from dataclasses import dataclass, field
from typing import Any

from . import dbf_reader
from .historial import NOTA_MIN, NOTA_MIN_PROYECTO

CAMPOS_ALM = {"A_ID", "A_NOMBRE", "A_APELLIDO", "CEDULA", "NOMBRE", "APELLIDO"}
CAMPOS_INS = {
    "A_ID", "CEDULA", "CODIGO", "NOTA", "UC", "TIPO", "BORRAR", "ANO",
}
CAMPOS_UFO = {"CODIGO", "UFO_TIPO", "TIPO", "UC", "UFO_NOMBRE"}

#: Valores de la marca "anulada" (borrado logico) del sistema legado.
MARCA_BORRADO = {"T", "Y", "1", "S", "SI"}


# --------------------------------------------------------------------------- #
#  Carga minima por sede
# --------------------------------------------------------------------------- #
@dataclass
class SedeCargada:
    nombre: str
    ruta: str
    estudiantes: dict[str, dict[str, str]] = field(default_factory=dict)
    ufo: dict[str, dict[str, Any]] = field(default_factory=dict)
    errores: list[str] = field(default_factory=list)


def _cedula_de(r: dict) -> str:
    return str(r.get("A_ID") or r.get("CEDULA") or "").strip()


def _buscar(path_dir: str, base: str) -> str | None:
    want = base.lower()
    if not os.path.isdir(path_dir):
        return None
    for fn in os.listdir(path_dir):
        if fn.lower() == want + ".dbf":
            return os.path.join(path_dir, fn)
    return None


def cargar_sede(nombre: str, ruta: str) -> SedeCargada:
    sede = SedeCargada(nombre=nombre, ruta=ruta)

    # ALM -> estudiantes
    alm = _buscar(ruta, "ALM")
    if alm:
        try:
            for r in dbf_reader.read_dbf(alm, fields=CAMPOS_ALM).rows:
                ced = _cedula_de(r)
                if not ced:
                    continue
                sede.estudiantes[ced] = {
                    "cedula": ced,
                    "nombre": str(r.get("A_NOMBRE") or r.get("NOMBRE") or "").strip(),
                    "apellido": str(r.get("A_APELLIDO") or r.get("APELLIDO") or "").strip(),
                }
        except Exception as e:
            sede.errores.append(f"ALM: {e}")
    else:
        sede.errores.append("No se encontro ALM.DBF")

    # UFO -> catalogo (tipo P = proyecto, uc)
    ufo = _buscar(ruta, "UFO")
    if ufo:
        try:
            for r in dbf_reader.read_dbf(ufo, fields=CAMPOS_UFO).rows:
                cod = str(r.get("CODIGO") or "").strip()
                if cod:
                    tipo = str(r.get("TIPO") or r.get("UFO_TIPO") or "").strip().upper()
                    # Si el catalogo repite el codigo se conserva el primero.
                    sede.ufo.setdefault(cod, dict(r, TIPO=tipo))
        except Exception as e:
            sede.errores.append(f"UFO: {e}")

    return sede


def _es_proyecto(sede: SedeCargada, codigo: str) -> bool:
    uc = sede.ufo.get(codigo)
    if not uc:
        return False
    tipo = str(uc.get("TIPO") or uc.get("UFO_TIPO") or "").strip().upper()
    return tipo == "P"


def _creditos(sede: SedeCargada, codigo: str) -> int:
    try:
        return int(sede.ufo.get(codigo, {}).get("UC") or 0)
    except (TypeError, ValueError):
        return 0


def leer_notas(sede: SedeCargada) -> dict[str, dict[str, tuple[float, int, str]]]:
    """Lee todos los INS####.DBF de la sede.

    Devuelve {cedula: {codigo_uc: (nota, uc_creditos, periodo)}} conservando la
    ULTIMA nota por UC (la ultima aprobada si aprobo alguna vez, igual que el
    historial academico del sistema).
    """
    elegidas: dict[str, dict[str, tuple[float, int, str, bool]]] = {}
    if not os.path.isdir(sede.ruta):
        sede.errores.append("carpeta inaccesible")
        return {}

    ins_files = sorted(
        fn for fn in os.listdir(sede.ruta)
        if fn.lower().startswith("ins") and fn.lower().endswith(".dbf")
        and any(ch.isdigit() for ch in fn)
    )
    for fn in ins_files:
        anio_txt = "".join(ch for ch in fn[:-4] if ch.isdigit())
        try:
            anio = int(anio_txt[:4])
        except ValueError:
            continue
        periodo = f"{anio}{fn[3+len(anio_txt[:4]):-4].strip().upper()}"
        path = os.path.join(sede.ruta, fn)
        try:
            tabla = dbf_reader.read_dbf(path, fields=CAMPOS_INS)
        except Exception as e:
            sede.errores.append(f"{fn}: {e}")
            continue
        campos = {f.name.upper() for f in tabla.fields}
        trae_uc = "UC" in campos
        for r in tabla.rows:
            if str(r.get("BORRAR") or "").strip().upper() in MARCA_BORRADO:
                continue
            ced = _cedula_de(r)
            cod = str(r.get("CODIGO") or "").strip()
            nota_raw = r.get("NOTA")
            if not ced or not cod:
                continue
            try:
                nota = float(nota_raw) if nota_raw not in (None, "") else None
            except (TypeError, ValueError):
                nota = None
            if nota is None:
                continue
            # Los creditos salen del catalogo (UFO); el INS solo sirve de
            # respaldo cuando no trae la columna UC.
            uc_creditos = 0
            if not trae_uc:
                try:
                    uc_creditos = int(r.get("UC") or 0)
                except (TypeError, ValueError):
                    uc_creditos = 0
            if uc_creditos == 0:
                uc_creditos = _creditos(sede, cod)
            min_nota = NOTA_MIN_PROYECTO if _es_proyecto(sede, cod) else NOTA_MIN
            aprobado = nota >= min_nota
            actual = elegidas.setdefault(ced, {}).get(cod)
            # Elegir: conservar la ultima aprobada; si no hay aprobada, la ultima.
            if actual is None:
                elegidas[ced][cod] = (nota, uc_creditos, periodo, aprobado)
            else:
                if aprobado and not actual[3]:
                    elegidas[ced][cod] = (nota, uc_creditos, periodo, aprobado)
                elif aprobado == actual[3]:
                    elegidas[ced][cod] = (nota, uc_creditos, periodo, aprobado)

    return {
        ced: {cod: (n, uc, per) for cod, (n, uc, per, _a) in ucs.items()}
        for ced, ucs in elegidas.items()
    }


# --------------------------------------------------------------------------- #
#  Calculo del promedio ponderado
# --------------------------------------------------------------------------- #
@dataclass
class FilaPromedio:
    cedula: str
    nombre: str
    sede: str
    promedio: float
    n_uc: int
    total_uc: int


def promedio_estudiante(ucs: dict[str, tuple[float, int, str]]) -> tuple[float, int, int]:
    """(promedio, n_uc, total_creditos). Promedio = suma(nota*uc)/suma(uc)."""
    total_pond = 0.0
    total_uc = 0
    for nota, uc_creditos, _per in ucs.values():
        total_pond += nota * uc_creditos
        total_uc += uc_creditos
    if total_uc <= 0:
        return (0.0, 0, 0)
    return (round(total_pond / total_uc, 2), len(ucs), total_uc)


def calcular_todas(raiz: str) -> list[FilaPromedio]:
    """Recorre recursivamente la carpeta raiz buscando sedes (ALM.DBF).

    Un estudiante sale UNA sola vez aunque su historial aparezca en varias
    sedes: sus notas se unen y gana la sede de la ultima inscripcion, igual
    que en el reporte de consolidacion.
    """
    filas: list[FilaPromedio] = []
    sedes: list[tuple[str, str]] = []
    for dirpath, _dirnames, filenames in os.walk(raiz):
        if any(fn.lower() == "alm.dbf" for fn in filenames):
            nombre = os.path.basename(dirpath.rstrip("\\/"))
            sedes.append((nombre or os.path.basename(raiz), dirpath))

    # cedula -> (notas unidas de todas las sedes, nombre, sede mas reciente)
    unidas: dict[str, tuple[dict[str, tuple[float, int, str]], str, str]] = {}
    for nombre, ruta in sedes:
        sede = cargar_sede(nombre, ruta)
        notas = leer_notas(sede)
        for ced, ucs in notas.items():
            est = sede.estudiantes.get(ced, {})
            nombre_full = f"{est.get('apellido','')}, {est.get('nombre','')}".strip(", ")
            if ced not in unidas:
                unidas[ced] = ({}, nombre_full or ced, nombre)
                unidas[ced][0].update(ucs)
                continue
            acum, nombre_prev, sede_prev = unidas[ced]
            # El periodo mas reciente define la sede del estudiante.
            if _ultimo_periodo(ucs) > _ultimo_periodo(acum):
                sede_prev = nombre
            acum.update(ucs)
            unidas[ced] = (acum, nombre_prev or nombre_full or ced, sede_prev)
        for err in sede.errores:
            print(f"[aviso] {nombre}: {err}", file=sys.stderr)

    for ced, (ucs, nombre_full, sede_nombre) in unidas.items():
        prom, n_uc, total_uc = promedio_estudiante(ucs)
        if total_uc <= 0 or n_uc == 0:
            continue
        filas.append(FilaPromedio(
            cedula=ced, nombre=nombre_full,
            sede=sede_nombre, promedio=prom, n_uc=n_uc, total_uc=total_uc,
        ))
    filas.sort(key=lambda f: (-f.promedio, -f.total_uc, f.nombre))
    return filas


def _ultimo_periodo(ucs: dict[str, tuple[float, int, str]]) -> str:
    return max((per for _n, _uc, per in ucs.values()), default="")


# --------------------------------------------------------------------------- #
#  CLI
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Top N promedios ponderados de todas las sedes")
    ap.add_argument("raiz", help="Carpeta raiz con las sedes")
    ap.add_argument("--top", type=int, default=100)
    ap.add_argument("--salida", default="top_promedios.csv")
    args = ap.parse_args(argv)

    filas = calcular_todas(args.raiz)
    top = filas[: args.top]

    out = os.path.join(os.getcwd(), args.salida)
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["puesto", "cedula", "nombre", "sede", "promedio", "n_uc", "total_uc"])
        for i, f in enumerate(top, 1):
            w.writerow([i, f.cedula, f.nombre, f.sede,
                        f"{f.promedio:.2f}", f.n_uc, f.total_uc])
    print(f"\nTop {len(top)} escrito en: {out}\n")
    for i, f in enumerate(top[:20], 1):
        print(f"{i:>4}. {f.promedio:>6.2f}  {f.nombre:<35} {f.sede:<15} ({f.n_uc} UC)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
