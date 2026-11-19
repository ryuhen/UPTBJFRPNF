# -*- coding: utf-8 -*-
r"""
pnfPY - ALTA DE ALUMNOS (ALM.DBF / CC.DBF).

Completa el flujo de inscripcion: antes de poder inscribir a alguien en una
seccion, la persona debe existir en el maestro de alumnos de la sede.

Operaciones:

  * ``validar_cedula``      -> normaliza y valida una cedula venezolana.
  * ``alta_alumno``         -> agrega una fila a ALM.DBF (y opcionalmente a
                               CC.DBF, que es el registro academico que usa el
                               legado para saber el PNF/turno del estudiante).
  * ``actualizar_alumno``   -> corrige campos de una ficha existente.
  * ``inscribir_periodo``   -> inscribe a un alumno en varias UC de un periodo.
  * ``inscribir_masivo``    -> procesa un CSV/planilla de inscripcion masiva.

Seguridad:

  * Toda escritura pasa por ``multiusuario.escribir_dbf`` (respaldo previo en
    ``DATA\_respaldos`` y evento en ``_multiusuario\eventos.log``).
  * ``previa=True`` (dry-run) valida y muestra lo que haria SIN tocar el DBF.
  * Nunca se agrega una cedula duplicada, ni se escribe un nombre vacio.
"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from . import dbf_reader
from . import inscripcion as INS
from .data_store import DataStore


# --------------------------------------------------------------------------- #
#  Resultado
# --------------------------------------------------------------------------- #
@dataclass
class ResultadoAlta:
    ok: bool
    mensaje: str
    cedula: str = ""
    detalle: list[str] = field(default_factory=list)
    respaldo: str | None = None
    escrito: bool = False


@dataclass
class ResultadoInscripcion:
    ok: bool
    mensaje: str
    cedula: str = ""
    codigo: str = ""
    detalle: list[str] = field(default_factory=list)
    escrito: bool = False


# --------------------------------------------------------------------------- #
#  Normalizacion / validacion
# --------------------------------------------------------------------------- #
_PREFIJOS = "VEJPG"


def normalizar_cedula(valor) -> str:
    """Deja solo los digitos de la cedula ('V-12.345.678' -> '12345678')."""
    if valor is None:
        return ""
    return re.sub(r"\D", "", str(valor))


def validar_cedula(valor) -> tuple[bool, str]:
    """Valida una cedula venezolana. Devuelve (ok, mensaje)."""
    texto = "" if valor is None else str(valor).strip().upper()
    if not texto:
        return False, "La cedula es obligatoria."
    prefijo = ""
    if texto[0] in _PREFIJOS:
        prefijo = texto[0]
        texto = texto[1:]
    digitos = re.sub(r"\D", "", texto)
    if not digitos:
        return False, "La cedula no contiene digitos."
    if len(digitos) < 5 or len(digitos) > 9:
        return False, (f"La cedula {prefijo}{digitos} tiene {len(digitos)} "
                       "digitos; se esperan entre 5 y 9.")
    if digitos == "0" * len(digitos):
        return False, "La cedula no puede ser todo ceros."
    return True, ""


def _fecha(valor) -> date | None:
    """Interpreta date/datetime/'AAAA-MM-DD'/'DD/MM/AAAA'/'AAAAMMDD'."""
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y%m%d", "%d/%m/%y"):
        try:
            return datetime.strptime(texto, fmt).date()
        except ValueError:
            continue
    return None


def _texto(valor, limite: int | None = None) -> str:
    s = "" if valor is None else " ".join(str(valor).split())
    return s[:limite] if limite else s


def _nacionalidad(valor, sexo: str) -> str:
    v = _texto(valor).upper()
    if v in ("E", "EXTRANJERO", "EXTRANJERA"):
        return "EXTRANJERA" if sexo == "F" else "EXTRANJERO"
    if v in ("V", "VENEZOLANO", "VENEZOLANA", ""):
        return "VENEZOLANA" if sexo == "F" else "VENEZOLANO"
    return v


def _sexo(valor) -> str:
    """Devuelve 'M' o 'F' a partir de M/F/True/False/1/0."""
    if valor in (True, 1, "1"):
        return "M"
    if valor in (False, 0, "0"):
        return "F"
    v = _texto(valor).upper()
    if v.startswith("M") or v.startswith("HOMBRE") or v.startswith("MASC"):
        return "M"
    if v.startswith("F") or v.startswith("MUJER") or v.startswith("FEM"):
        return "F"
    return ""


# --------------------------------------------------------------------------- #
#  Consultas
# --------------------------------------------------------------------------- #
def buscar_alumno(ds: DataStore, cedula: str) -> dict | None:
    """Busca la ficha fisica viva del alumno en ALM.DBF (no solo el indice)."""
    path = ds.sede.archivo("ALM")
    if not path:
        return None
    ced = normalizar_cedula(cedula)
    encontrado = INS.buscar_registro(path, {"A_ID": ced})
    return encontrado[1] if encontrado else None


def alumno_existe(ds: DataStore, cedula: str) -> bool:
    return buscar_alumno(ds, cedula) is not None


def alumnos_sin_cc(ds: DataStore) -> list[str]:
    """Cedulas de ALM que no tienen fila en CC (registro academico)."""
    return [c for c in ds.estudiantes if c not in ds.cc]


# --------------------------------------------------------------------------- #
#  Alta
# --------------------------------------------------------------------------- #
def _validar_alta(ds: DataStore, datos: dict) -> tuple[list[str], dict]:
    """Valida y normaliza los datos de alta. Devuelve (errores, limpios)."""
    errores: list[str] = []
    limpios: dict = {}

    ced_ok, ced_msg = validar_cedula(datos.get("cedula") or datos.get("A_ID"))
    ced = normalizar_cedula(datos.get("cedula") or datos.get("A_ID"))
    limpios["A_ID"] = ced
    if not ced_ok:
        errores.append(ced_msg)

    nombres = _texto(datos.get("nombres") or datos.get("A_NOMBRE"))
    apellidos = _texto(datos.get("apellidos") or datos.get("A_APELLIDO"))
    if not nombres:
        errores.append("Los nombres son obligatorios.")
    if not apellidos:
        errores.append("Los apellidos son obligatorios.")
    if nombres and not re.search(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", nombres):
        errores.append("El nombre no parece texto valido.")
    limpios["A_NOMBRE"] = nombres[:42]
    limpios["A_APELLIDO"] = apellidos[:42]

    sexo = _sexo(datos.get("sexo") or datos.get("A_SEXO"))
    if sexo not in ("M", "F"):
        errores.append("El sexo debe ser M (masculino) o F (femenino).")
    limpios["A_SEXO"] = sexo

    nacimiento = _fecha(datos.get("fecha_nacimiento") or datos.get("A_FNACIMIE"))
    if nacimiento:
        if nacimiento > date.today():
            errores.append("La fecha de nacimiento no puede estar en el futuro.")
        elif nacimiento.year < 1930:
            errores.append("La fecha de nacimiento parece invalida (antes de 1930).")
        limpios["A_FNACIMIE"] = nacimiento
    else:
        limpios["A_FNACIMIE"] = None

    ingreso = _fecha(datos.get("fecha_ingreso") or datos.get("A_FINGRESO"))
    if ingreso is None:
        ingreso = date.today()
    if ingreso > date.today():
        errores.append("La fecha de ingreso no puede estar en el futuro.")
    limpios["A_FINGRESO"] = ingreso
    limpios["A_INGRESO"] = str(ingreso.year)

    limpios["A_ECIVIL"] = _texto(
        datos.get("estado_civil") or datos.get("A_ECIVIL") or "SOLTERO", 10).upper()
    limpios["A_NACIONAL"] = _nacionalidad(
        datos.get("nacionalidad") or datos.get("A_NACIONAL"), sexo)

    for i in (1, 2, 3):
        limpios[f"A_TEL{i}"] = _texto(
            datos.get(f"telefono{i}") or datos.get(f"A_TEL{i}"), 13)

    limpios["A_EDORESID"] = _texto(datos.get("estado_residencia") or datos.get("A_EDORESID"), 40)
    limpios["A_MUNRESID"] = _texto(datos.get("municipio") or datos.get("A_MUNRESID"), 40)
    limpios["A_DIRECCIO"] = _texto(datos.get("direccion") or datos.get("A_DIRECCIO"), 120)
    limpios["A_LNACIMIE"] = _texto(datos.get("lugar_nacimiento") or datos.get("A_LNACIMIE"), 40)

    # PNF/turno solo se usan si se crea el registro academico (CC).
    limpios["PNF_CODIGO"] = _texto(datos.get("pnf_codigo") or datos.get("PNF_CODIGO"))
    limpios["TURNO"] = _texto(datos.get("turno") or datos.get("TURNO")).upper()[:1]

    return errores, limpios


def alta_alumno(ds: DataStore, datos: dict, *, previa: bool = False,
                crear_cc: bool = True) -> ResultadoAlta:
    """Da de alta un alumno en ALM.DBF (y opcionalmente en CC.DBF).

    ``datos`` acepta claves amigables (cedula, nombres, apellidos, sexo,
    fecha_nacimiento, telefono1, pnf_codigo, turno...) o los nombres DBF.

    Con ``previa=True`` no escribe: solo valida y describe lo que haria.
    """
    errores, limpios = _validar_alta(ds, datos)
    ced = limpios.get("A_ID", "")

    if ced and alumno_existe(ds, ced):
        errores.append(f"La cedula {ced} ya existe en ALM.DBF de "
                       f"{ds.sede.nombre}. Use 'alumno-actualizar' para corregirla.")
        return ResultadoAlta(False, "No se puede dar de alta.", cedula=ced,
                             detalle=errores)

    if crear_cc:
        if not limpios.get("PNF_CODIGO"):
            errores.append("Para crear el registro academico (CC) indique el PNF.")
        elif limpios["PNF_CODIGO"] not in ds.pnf:
            errores.append(f"El PNF {limpios['PNF_CODIGO']} no existe en PNF.DBF. "
                           f"Consulte con 'estado' o use --sin-cc.")
        if not limpios.get("TURNO"):
            errores.append("Para crear el registro academico (CC) indique el turno.")

    if errores:
        return ResultadoAlta(False, "No se puede dar de alta.", cedula=ced,
                             detalle=errores)

    alm_path = ds.sede.archivo("ALM")
    if not alm_path:
        return ResultadoAlta(False, "No existe ALM.DBF en esta sede.", cedula=ced)

    if previa:
        return ResultadoAlta(
            True, "VISTA PREVIA: el alumno se puede dar de alta (no se escribio).",
            cedula=ced,
            detalle=[f"ALM.DBF: {limpios['A_APELLIDO']}, {limpios['A_NOMBRE']} "
                     f"(C.I. {ced})",
                     f"Ingreso: {limpios['A_FINGRESO']:%d/%m/%Y} · "
                     f"Sexo: {limpios['A_SEXO']} · {limpios['A_NACIONAL']}",
                     f"CC.DBF: {limpios['PNF_CODIGO']} turno {limpios['TURNO']}"
                     if crear_cc else "CC.DBF: no se creara"],
        )

    respaldo = INS._respaldo(alm_path, f"alta_alumno_{ced}")
    try:
        INS.append_registro(alm_path, _fila_alm(limpios))
    except Exception as e:  # pragma: no cover - defensivo
        return ResultadoAlta(False, f"No se pudo escribir ALM.DBF: {e}", cedula=ced)

    detalle = [f"ALM.DBF: alta de {limpios['A_APELLIDO']}, {limpios['A_NOMBRE']}."]
    if crear_cc:
        cc_path = ds.sede.archivo("CC")
        if not cc_path:
            detalle.append("Aviso: no existe CC.DBF; no se creo el registro academico.")
        else:
            INS._respaldo(cc_path, f"alta_alumno_cc_{ced}")
            try:
                INS.append_registro(cc_path, _fila_cc(ds, limpios))
                detalle.append(f"CC.DBF: {limpios['PNF_CODIGO']} "
                               f"turno {limpios['TURNO']}.")
            except Exception as e:  # pragma: no cover
                detalle.append(f"Aviso: no se pudo escribir CC.DBF: {e}")

    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoAlta(True, f"Alumno {ced} dado de alta.", cedula=ced,
                         detalle=detalle, respaldo=respaldo, escrito=True)


def _fila_alm(d: dict) -> dict:
    return {
        "A_ID": d["A_ID"],
        "A_NOMBRE": d["A_NOMBRE"],
        "A_APELLIDO": d["A_APELLIDO"],
        "A_FNACIMIE": d["A_FNACIMIE"],
        "A_FINGRESO": d["A_FINGRESO"],
        "A_SEXO": d["A_SEXO"] == "M",
        "A_ECIVIL": d["A_ECIVIL"],
        "A_NACIONAL": d["A_NACIONAL"],
        "A_LNACIMIE": d["A_LNACIMIE"],
        "A_TEL1": d["A_TEL1"],
        "A_TEL2": d["A_TEL2"],
        "A_TEL3": d["A_TEL3"],
        "A_EDORESID": d["A_EDORESID"],
        "A_MUNRESID": d["A_MUNRESID"],
        "A_DIRECCIO": d["A_DIRECCIO"],
        "A_INGRESO": d["A_INGRESO"],
        "A_CONDICIO": "",
        "A_SITUACIO": "",
        "ESTADO": False,
        "A_PASSPORT": False,
    }


def _fila_cc(ds: DataStore, d: dict) -> dict:
    pnf = ds.pnf.get(d["PNF_CODIGO"], {})
    return {
        "A_ID": d["A_ID"],
        "PNF_CODIGO": d["PNF_CODIGO"],
        "PNF_NOMBRE": _texto(pnf.get("PNF_NOMBRE"), 100),
        "ACTIVO": True,
        "TURNO": d["TURNO"],
        "A_PROFESIO": False,
        "A_INGRESO": d["A_INGRESO"],
        "A_PASSPORT": False,
        "A_SITUACIO": "R",
    }


# --------------------------------------------------------------------------- #
#  Actualizacion de ficha
# --------------------------------------------------------------------------- #
_CAMPOS_ACTUALIZABLES = {
    "nombres": "A_NOMBRE", "apellidos": "A_APELLIDO",
    "fecha_nacimiento": "A_FNACIMIE", "fecha_ingreso": "A_FINGRESO",
    "telefono1": "A_TEL1", "telefono2": "A_TEL2", "telefono3": "A_TEL3",
    "direccion": "A_DIRECCIO", "estado_residencia": "A_EDORESID",
    "municipio": "A_MUNRESID", "estado_civil": "A_ECIVIL",
    "nacionalidad": "A_NACIONAL", "lugar_nacimiento": "A_LNACIMIE",
    "sexo": "A_SEXO",
}


def actualizar_alumno(ds: DataStore, cedula: str, cambios: dict, *,
                      previa: bool = False) -> ResultadoAlta:
    """Corrige campos de una ficha existente de ALM.DBF."""
    ced = normalizar_cedula(cedula)
    path = ds.sede.archivo("ALM")
    if not path:
        return ResultadoAlta(False, "No existe ALM.DBF.", cedula=ced)
    encontrado = INS.buscar_registro(path, {"A_ID": ced})
    if encontrado is None:
        return ResultadoAlta(False, f"La cedula {ced} no existe en ALM.DBF.",
                             cedula=ced)

    indice, fila = encontrado
    valores: dict = {}
    for clave, valor in cambios.items():
        campo = _CAMPOS_ACTUALIZABLES.get(clave.lower())
        if campo is None and clave.upper() in {f.name for f in
                                               dbf_reader.read_dbf(path).fields}:
            campo = clave.upper()
        if campo is None:
            continue
        if campo == "A_SEXO":
            valores[campo] = _sexo(valor) == "M"
        elif campo in ("A_FNACIMIE", "A_FINGRESO"):
            f = _fecha(valor)
            if f is None:
                return ResultadoAlta(False, f"Fecha invalida para {clave}.",
                                     cedula=ced)
            valores[campo] = f
        else:
            valores[campo] = valor

    if not valores:
        return ResultadoAlta(False, "No se indico ningun campo para actualizar.",
                             cedula=ced)

    detalle = [f"{campo}: {fila.get(campo)!r} -> {valor!r}"
               for campo, valor in valores.items()]
    if previa:
        return ResultadoAlta(True, "VISTA PREVIA: no se escribio nada.",
                             cedula=ced, detalle=detalle)

    INS._respaldo(path, f"actualizar_alumno_{ced}")
    if not INS.actualizar_registro(path, indice, valores):
        return ResultadoAlta(False, "No se pudo actualizar el registro.", cedula=ced)
    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoAlta(True, f"Ficha {ced} actualizada.", cedula=ced,
                         detalle=detalle, escrito=True)


# --------------------------------------------------------------------------- #
#  Inscripcion por periodo (individual y masiva)
# --------------------------------------------------------------------------- #
def inscribir_periodo(ds: DataStore, cedula: str, periodo: str,
                      secciones: list[tuple[str, str, str]], *,
                      forzar: bool = False, previa: bool = False
                      ) -> list[ResultadoInscripcion]:
    """Inscribe a un alumno en varias secciones de un periodo.

    ``secciones``: lista de (codigo_uc, turno, seccion).
    Devuelve un resultado por cada seccion intentada.
    """
    ced = normalizar_cedula(cedula)
    salida: list[ResultadoInscripcion] = []
    for codigo, turno, seccion in secciones:
        sec = ds.seccion(codigo, turno, seccion, periodo)
        if sec is None:
            salida.append(ResultadoInscripcion(
                False, "No existe esa seccion en la oferta.", ced, codigo))
            continue
        if previa:
            val = INS.validar(ds, ced, sec, periodo)
            salida.append(ResultadoInscripcion(
                val.ok, ("Se puede inscribir." if val.ok else val.mensaje),
                ced, codigo, val.detalle, escrito=False))
            continue
        res = INS.inscribir(ds, ced, sec, periodo, forzar=forzar)
        salida.append(ResultadoInscripcion(
            res.ok, res.mensaje, ced, codigo, res.detalle, escrito=res.ok))
    return salida


_COLUMNAS_CSV = ("cedula", "codigo", "turno", "seccion")


def _leer_filas_inscripcion(ruta: str) -> list[dict]:
    """Lee un CSV de inscripcion (separador , o ;)."""
    with open(ruta, "r", encoding="utf-8-sig", newline="") as fh:
        muestra = fh.read(2048)
        fh.seek(0)
        sep = ";" if muestra.count(";") > muestra.count(",") else ","
        lector = csv.DictReader(fh, delimiter=sep)
        filas = []
        for r in lector:
            limpio = {(k or "").strip().lower(): (v or "").strip()
                      for k, v in r.items()}
            if not limpio.get("cedula") and not limpio.get("a_id"):
                continue
            filas.append({
                "cedula": limpio.get("cedula") or limpio.get("a_id", ""),
                "codigo": limpio.get("codigo") or limpio.get("uc", ""),
                "turno": limpio.get("turno", ""),
                "seccion": limpio.get("seccion", ""),
                "periodo": limpio.get("periodo") or limpio.get("ano", ""),
            })
        return filas


def inscribir_masivo(ds: DataStore, periodo: str, filas: list[dict], *,
                     forzar: bool = False, previa: bool = False
                     ) -> list[ResultadoInscripcion]:
    """Inscribe un lote de alumnos (una fila por UC).

    Cada fila puede traer su propio ``periodo`` (columna opcional del CSV);
    si no, se usa el ``periodo`` indicado. Primero valida que la cedula exista
    en ALM; si no, reporta el error y sigue con las demas.

    El lote NO recarga la sede por cada fila: mantiene el indice en memoria y
    lleva su propia cuenta de duplicados y de cupo, de modo que inscribir
    cientos de filas sigue siendo rapido (y es exacto dentro del lote).
    """
    salida: list[ResultadoInscripcion] = []
    previo_diferido = getattr(ds, "refresco_diferido", False)
    escritas: set[tuple[str, str, str]] = set()
    consumo: dict[tuple[str, str, str, str], int] = {}
    if not previa:
        ds.refresco_diferido = True
    try:
        for fila in filas:
            ced = normalizar_cedula(fila.get("cedula"))
            codigo = _texto(fila.get("codigo"))
            turno = _texto(fila.get("turno")).upper()
            seccion = _texto(fila.get("seccion")).upper()
            per = _texto(fila.get("periodo")) or str(periodo)
            if not ced or not codigo:
                salida.append(ResultadoInscripcion(
                    False, "Fila incompleta (falta cedula o codigo).",
                    ced, codigo))
                continue
            if not per:
                salida.append(ResultadoInscripcion(
                    False, "Fila sin periodo (indique --periodo o la columna).",
                    ced, codigo))
                continue
            if ds.estudiante(ced) is None:
                salida.append(ResultadoInscripcion(
                    False, f"La cedula {ced} no esta en ALM.DBF. "
                           "Debe darla de alta primero.", ced, codigo))
                continue

            clave = (ced, per, codigo)
            if clave in escritas:
                salida.append(ResultadoInscripcion(
                    False, "Fila repetida en el lote (misma UC y periodo).",
                    ced, codigo))
                continue

            sec = ds.seccion(codigo, turno, seccion, per)
            if sec is not None and sec.cupo:
                cupo_key = (codigo, turno, seccion, per)
                usado = consumo.get(cupo_key, 0)
                if sec.disponible - usado <= 0:
                    salida.append(ResultadoInscripcion(
                        False, "La seccion no tiene cupo disponible.", ced,
                        codigo))
                    continue

            resultados = inscribir_periodo(
                ds, ced, per, [(codigo, turno, seccion)],
                forzar=forzar, previa=previa)
            salida.extend(resultados)
            if any(r.ok for r in resultados):
                escritas.add(clave)
                if sec is not None and sec.cupo:
                    cupo_key = (codigo, turno, seccion, per)
                    consumo[cupo_key] = consumo.get(cupo_key, 0) + 1
    finally:
        ds.refresco_diferido = previo_diferido
        if not previa and escritas and not previo_diferido:
            ds.refrescar()
    return salida


def inscribir_desde_csv(ds: DataStore, ruta: str, periodo: str, *,
                        forzar: bool = False, previa: bool = False
                        ) -> list[ResultadoInscripcion]:
    """Igual que ``inscribir_masivo`` pero leyendo el CSV desde disco."""
    return inscribir_masivo(ds, periodo, _leer_filas_inscripcion(ruta),
                            forzar=forzar, previa=previa)


def plantilla_inscripcion(ruta: str) -> str:
    """Escribe una plantilla CSV lista para llenar y devuelve su ruta."""
    with open(ruta, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["cedula", "codigo", "turno", "seccion"])
        w.writerow(["12345678", "CODIGO_DE_LA_UC", "D", "A"])
    return ruta
