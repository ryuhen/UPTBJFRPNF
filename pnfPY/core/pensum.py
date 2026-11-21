# -*- coding: utf-8 -*-
r"""
pnfPY - GESTION DE PENSUMES Y UNIDADES CURRICULARES.

En el sistema legado un *pensum* (plan de estudio) se representa con dos
tablas:

  * ``PNF.DBF`` -> el plan en si (codigo, nombre, creditos y titulos).
  * ``UFO.DBF`` -> las unidades curriculares de ese plan.

El codigo del PNF ya identifica el plan (ej. ``8EK2020``, ``5B2011AA``,
``5B2008PI``). La ``UFO_CLAVE`` se forma con el codigo del PNF rellenado a 8
caracteres mas el codigo de la UC (maximo 20)::

    "8EK2020" + " A-EK-0-2020-1" -> "8EK2020 A-EK-0-2020-1"

Operaciones:

  * ``listar_pensums`` / ``listar_ucs`` -> consultas (sin escribir).
  * ``alta_pensum`` / ``actualizar_pensum`` -> PNF.DBF.
  * ``alta_uc`` / ``actualizar_uc`` -> UFO.DBF.

Seguridad (igual que alumnos/carga_docente):

  * ``previa=True`` valida y describe SIN tocar el DBF.
  * Toda escritura pasa por ``inscripcion._respaldo`` -> copia en
    ``DATA\_respaldos`` y evento en ``_multiusuario\eventos.log``.
  * El codigo de un PNF o de una UC es inmutable: otras tablas (INS, SEA, CC)
    lo referencian. Para cambiarlo hay que dar de alta uno nuevo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import dbf_reader
from . import inscripcion as INS
from .data_store import DataStore


# --------------------------------------------------------------------------- #
#  Resultado
# --------------------------------------------------------------------------- #
@dataclass
class ResultadoPensum:
    ok: bool
    mensaje: str
    codigo: str = ""
    detalle: list[str] = field(default_factory=list)
    respaldo: str | None = None
    escrito: bool = False


# --------------------------------------------------------------------------- #
#  Convenciones del legado
# --------------------------------------------------------------------------- #
#: TRAYECTO numerico -> letra usada en TRAYECTO_L (ver UFO.DBF).
TRAYECTO_LETRA = {
    "0": "A", "1": "B", "2": "C", "3": "E",
    "4": "F", "5": "G", "9": "D",
}

#: Valores observados en UFO.TIPO.
TIPOS_UC = ("C", "P", "A", "T")

#: Campos editables de PNF.DBF (nombre amigable -> campo DBF).
CAMPOS_PNF = {
    "nombre": "PNF_NOMBRE",
    "abreviacion": "PNF_ABREVI",
    "cargo": "PNF_CARGO",
    "uc_ing": "UC_ING",
    "uc_tsu": "UC_TSU",
    "titulo_tsu": "T_TSU",
    "titulo_ing": "T_ING",
    "estado": "ESTADO",
}

#: Campos editables de UFO.DBF (nombre amigable -> campo DBF).
CAMPOS_UC = {
    "nombre": "UFO_NOMBRE",
    "trayecto": "TRAYECTO",
    "trayecto_letra": "TRAYECTO_L",
    "tramo": "TRAMO",
    "hta": "HTA",
    "hti": "HTI",
    "htt": "HTT",
    "semanas": "SEMANAS",
    "uc": "UC",
    "tipo": "TIPO",
    "habilitada": "HABILITADA",
    "preladora": "PRELADORA",
    "socio": "SOCIO",
    "per": "PER",
    "trama_carga": "TRAM_CARGA",
    "hmg_clave": "HMG_CLAVE",
}

_NUMERICOS_UC = {"HTA", "HTI", "HTT", "SEMANAS", "UC"}
_LOGICOS = {"ESTADO", "HABILITADA", "PRELADORA", "SOCIO", "PER"}


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #
def _texto(valor, limite: int | None = None) -> str:
    s = "" if valor is None else " ".join(str(valor).split())
    return s[:limite] if limite else s


def _codigo(valor, limite: int) -> str:
    """Codigo DBF: sin espacios y en mayusculas."""
    return _texto(valor, limite).upper().replace(" ", "")


def _entero(valor, nombre: str, errores: list[str], *,
            obligatorio: bool = False, minimo: int = 0) -> int | None:
    if valor in (None, ""):
        if obligatorio:
            errores.append(f"{nombre} es obligatorio.")
        return None
    try:
        n = int(str(valor).strip())
    except (TypeError, ValueError):
        errores.append(f"{nombre} debe ser un numero entero (se recibio {valor!r}).")
        return None
    if n < minimo:
        errores.append(f"{nombre} no puede ser menor que {minimo}.")
        return None
    return n


def _booleano(valor, por_defecto: bool = False) -> bool:
    if valor in (None, ""):
        return por_defecto
    v = str(valor).strip().upper()
    if v in ("T", "TRUE", "SI", "S", "1", "Y"):
        return True
    if v in ("F", "FALSE", "NO", "N", "0"):
        return False
    return por_defecto


def _ufo_clave(pnf_codigo: str, codigo_uc: str) -> str:
    """Clave UFO tal como la espera el legado: PNF@8 + UC@20."""
    return f"{_codigo(pnf_codigo, 8):<8}{_codigo(codigo_uc, 20):<20}"[:28]


def _diferencias(antes: dict, valores: dict) -> list[str]:
    out = []
    for clave, valor in valores.items():
        previo = antes.get(clave)
        out.append(f"{clave}: {previo!r} -> {valor!r}")
    return out


# --------------------------------------------------------------------------- #
#  Consultas
# --------------------------------------------------------------------------- #
def listar_pensums(ds: DataStore) -> list[dict]:
    """Todos los planes de estudio de la sede (PNF.DBF)."""
    path = ds.sede.archivo("PNF")
    if not path:
        return []
    return [dict(r) for r in dbf_reader.read_dbf(path).rows]


def pensum_existe(ds: DataStore, codigo: str) -> bool:
    return _codigo(codigo, 8) in ds.pnf


def buscar_pensum(ds: DataStore, codigo: str) -> tuple[int, dict] | None:
    path = ds.sede.archivo("PNF")
    if not path:
        return None
    return INS.buscar_registro(path, {"PNF_CODIGO": _codigo(codigo, 8)})


def listar_ucs(ds: DataStore, pnf_codigo: str | None = None) -> list[dict]:
    """Unidades curriculares de UFO.DBF, opcionalmente filtradas por PNF."""
    path = ds.sede.archivo("UFO")
    if not path:
        return []
    filas = [dict(r) for r in dbf_reader.read_dbf(path).rows]
    if pnf_codigo:
        pnf = _codigo(pnf_codigo, 8)
        filas = [r for r in filas if _texto(r.get("PNF_CODIGO")).upper() == pnf]
    filas.sort(key=lambda r: (_texto(r.get("TRAYECTO")), _texto(r.get("CODIGO"))))
    return filas


def buscar_uc(ds: DataStore, pnf_codigo: str, codigo: str
              ) -> tuple[int, dict] | None:
    path = ds.sede.archivo("UFO")
    if not path:
        return None
    return INS.buscar_registro(path, {
        "PNF_CODIGO": _codigo(pnf_codigo, 8),
        "CODIGO": _codigo(codigo, 20),
    })


def resumen_pensum(ds: DataStore, pnf_codigo: str) -> dict:
    """Datos del plan + cantidad de UCs y creditos declarados."""
    pnf = _codigo(pnf_codigo, 8)
    fila = ds.pnf.get(pnf)
    ucs = listar_ucs(ds, pnf)
    return {
        "codigo": pnf,
        "nombre": _texto((fila or {}).get("PNF_NOMBRE")),
        "uc_ing": (fila or {}).get("UC_ING"),
        "uc_tsu": (fila or {}).get("UC_TSU"),
        "unidades": len(ucs),
        "creditos_ucs": sum(int(r.get("UC") or 0) for r in ucs),
    }


# --------------------------------------------------------------------------- #
#  Alta / edicion de pensum (PNF.DBF)
# --------------------------------------------------------------------------- #
def _validar_pensum(ds: DataStore, datos: dict) -> tuple[list[str], dict]:
    errores: list[str] = []
    codigo = _codigo(datos.get("codigo") or datos.get("PNF_CODIGO"), 8)
    if not re.fullmatch(r"[A-Z0-9]{3,8}", codigo):
        errores.append("El codigo del PNF debe tener entre 3 y 8 letras/digitos.")
    if codigo and pensum_existe(ds, codigo):
        errores.append(f"El PNF {codigo} ya existe en PNF.DBF de {ds.sede.nombre}.")

    nombre = _texto(datos.get("nombre") or datos.get("PNF_NOMBRE"), 70)
    if not nombre:
        errores.append("El nombre del pensum es obligatorio.")

    limpios = {
        "PNF_CODIGO": codigo,
        "PNF_NOMBRE": nombre,
        "PNF_ABREVI": _texto(datos.get("abreviacion") or datos.get("PNF_ABREVI"), 20),
        "PNF_CARGO": _texto(datos.get("cargo") or datos.get("PNF_CARGO"), 20),
        "UC_ING": _entero(datos.get("uc_ing") or datos.get("UC_ING"), "UC_ING", errores),
        "UC_TSU": _entero(datos.get("uc_tsu") or datos.get("UC_TSU"), "UC_TSU", errores),
        "T_TSU": _texto(datos.get("titulo_tsu") or datos.get("T_TSU"), 100),
        "T_ING": _texto(datos.get("titulo_ing") or datos.get("T_ING"), 100),
        "ESTADO": _booleano(datos.get("estado") or datos.get("ESTADO"), False),
        "LIMPIAR": "",
    }
    return errores, limpios


def alta_pensum(ds: DataStore, datos: dict, *, previa: bool = False
                ) -> ResultadoPensum:
    """Da de alta un plan de estudio en PNF.DBF."""
    errores, limpios = _validar_pensum(ds, datos)
    codigo = limpios["PNF_CODIGO"]
    if errores:
        return ResultadoPensum(False, "No se puede dar de alta el pensum.",
                               codigo, errores)

    path = ds.sede.archivo("PNF")
    if not path:
        return ResultadoPensum(False, "No existe PNF.DBF en esta sede.", codigo)

    detalle = [
        f"PNF.DBF: {codigo} - {limpios['PNF_NOMBRE']}",
        f"Creditos: TSU {limpios['UC_TSU'] or 0} / ING {limpios['UC_ING'] or 0}",
    ]
    if previa:
        return ResultadoPensum(
            True, "VISTA PREVIA: el pensum se puede dar de alta (no se escribio).",
            codigo, detalle)

    respaldo = INS._respaldo(path, f"alta_pensum_{codigo}")
    try:
        INS.append_registro(path, limpios)
    except Exception as e:  # pragma: no cover - defensivo
        return ResultadoPensum(False, f"No se pudo escribir PNF.DBF: {e}",
                               codigo, respaldo=respaldo)
    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoPensum(True, f"Pensum {codigo} dado de alta.", codigo,
                           detalle, respaldo, True)


def actualizar_pensum(ds: DataStore, codigo: str, cambios: dict, *,
                      previa: bool = False) -> ResultadoPensum:
    """Corrige campos de un plan existente. El codigo NO se puede cambiar."""
    codigo = _codigo(codigo, 8)
    encontrado = buscar_pensum(ds, codigo)
    if encontrado is None:
        return ResultadoPensum(False, f"No existe el PNF {codigo} en esta sede.",
                               codigo)

    indice, fila = encontrado
    errores: list[str] = []
    valores: dict = {}
    for nombre, valor in cambios.items():
        clave = nombre.strip()
        if clave.upper() == "PNF_CODIGO":
            errores.append("El codigo del PNF es inmutable; de alta otro plan.")
            continue
        campo = CAMPOS_PNF.get(clave)
        if campo is None:
            errores.append(f"Campo desconocido: {clave}.")
            continue
        if campo in _NUMERICOS_UC:
            valor = _entero(valor, clave, errores)
        elif campo in _LOGICOS:
            valor = _booleano(valor)
        else:
            valor = _texto(valor)
        valores[campo] = valor
    if errores:
        return ResultadoPensum(False, "No se puede actualizar.", codigo, errores)
    if not valores:
        return ResultadoPensum(False, "No indico ningun campo a cambiar.", codigo)

    detalle = _diferencias(
        {k: fila.get(k) for k in valores}, valores)
    if previa:
        return ResultadoPensum(
            True, "VISTA PREVIA: no se escribio nada.", codigo, detalle)

    path = ds.sede.archivo("PNF")
    respaldo = INS._respaldo(path, f"actualizar_pensum_{codigo}")
    INS.actualizar_registro(path, indice, valores)
    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoPensum(True, f"Pensum {codigo} actualizado.", codigo,
                           detalle, respaldo, True)


# --------------------------------------------------------------------------- #
#  Alta / edicion de unidades curriculares (UFO.DBF)
# --------------------------------------------------------------------------- #
def _validar_uc(ds: DataStore, datos: dict) -> tuple[list[str], dict, list[str]]:
    errores: list[str] = []
    pnf = _codigo(datos.get("pnf_codigo") or datos.get("PNF_CODIGO"), 8)
    if not pnf:
        errores.append("Indique el PNF al que pertenece la UC.")
    elif not pensum_existe(ds, pnf):
        errores.append(f"El PNF {pnf} no existe en PNF.DBF de {ds.sede.nombre}.")

    codigo = _codigo(datos.get("codigo") or datos.get("CODIGO"), 20)
    if not codigo:
        errores.append("El codigo de la UC es obligatorio.")
    elif not re.fullmatch(r"[A-Z0-9_.\-/]+", codigo):
        errores.append("El codigo de la UC solo admite letras, digitos y _ . - /")
    if pnf and codigo and buscar_uc(ds, pnf, codigo) is not None:
        errores.append(f"La UC {codigo} ya existe en el PNF {pnf} (UFO.DBF).")

    nombre = _texto(datos.get("nombre") or datos.get("UFO_NOMBRE"), 100)
    if not nombre:
        errores.append("El nombre de la UC es obligatorio.")

    trayecto = _texto(datos.get("trayecto") or datos.get("TRAYECTO") or "0", 1)
    if trayecto not in TRAYECTO_LETRA:
        errores.append("TRAYECTO debe ser 0, 1, 2, 3, 4, 5 o 9.")
    letra = _texto(datos.get("trayecto_letra") or datos.get("TRAYECTO_L"), 1).upper()
    if not letra:
        letra = TRAYECTO_LETRA.get(trayecto, "")

    tipo = _texto(datos.get("tipo") or datos.get("TIPO") or "C", 1).upper()
    if tipo not in TIPOS_UC:
        errores.append(f"TIPO debe ser uno de {', '.join(TIPOS_UC)}.")

    hta = _entero(datos.get("hta") or datos.get("HTA") or 0, "HTA", errores)
    hti = _entero(datos.get("hti") or datos.get("HTI") or 0, "HTI", errores)
    htt = _entero(datos.get("htt") or datos.get("HTT") or 0, "HTT", errores)
    avisos: list[str] = []
    if None not in (hta, hti, htt) and hta + hti != htt:
        avisos.append(f"Aviso: HTA+HTI ({hta + hti}) no coincide con HTT ({htt}).")

    limpios = {
        "TRAM_CARGA": _texto(datos.get("trama_carga") or datos.get("TRAM_CARGA") or "3", 1),
        "UFO_CLAVE": _ufo_clave(pnf, codigo),
        "PNF_CODIGO": pnf,
        "HMG_CLAVE": _texto(datos.get("hmg_clave") or datos.get("HMG_CLAVE"), 7),
        "TRAYECTO": trayecto,
        "TRAYECTO_L": letra,
        "TRAMO": _texto(datos.get("tramo") or datos.get("TRAMO") or "1", 1),
        "CODIGO": codigo,
        "UFO_NOMBRE": nombre,
        "HTA": hta,
        "HTI": hti,
        "HTT": htt,
        "SEMANAS": _entero(datos.get("semanas") or datos.get("SEMANAS") or 36,
                           "SEMANAS", errores),
        "UC": _entero(datos.get("uc") or datos.get("UC") or 3, "UC", errores),
        "HABILITADA": _booleano(datos.get("habilitada") or datos.get("HABILITADA"), True),
        "PRELADORA": _booleano(datos.get("preladora") or datos.get("PRELADORA"), False),
        "TIPO": tipo,
        "SOCIO": _booleano(datos.get("socio") or datos.get("SOCIO"), False),
        "PER": _booleano(datos.get("per") or datos.get("PER"), True),
    }
    return errores, limpios, avisos


def alta_uc(ds: DataStore, datos: dict, *, previa: bool = False
            ) -> ResultadoPensum:
    """Da de alta una unidad curricular en UFO.DBF."""
    errores, limpios, avisos = _validar_uc(ds, datos)
    codigo = limpios.get("CODIGO", "")
    pnf = limpios.get("PNF_CODIGO", "")
    if errores:
        return ResultadoPensum(False, "No se puede dar de alta la UC.",
                               codigo, [f"{pnf}: {e}" for e in errores])

    path = ds.sede.archivo("UFO")
    if not path:
        return ResultadoPensum(False, "No existe UFO.DBF en esta sede.", codigo)

    detalle = [
        f"UFO.DBF: {pnf} / {codigo} - {limpios['UFO_NOMBRE']}",
        f"UFO_CLAVE: {limpios['UFO_CLAVE']}",
        f"Trayecto {limpios['TRAYECTO']} ({limpios['TRAYECTO_L']}) · "
        f"tramo {limpios['TRAMO']} · {limpios['UC']} UC · tipo {limpios['TIPO']}",
        f"Horas: {limpios['HTA']}A + {limpios['HTI']}I = {limpios['HTT']} · "
        f"{limpios['SEMANAS']} semanas",
    ] + avisos
    if previa:
        return ResultadoPensum(
            True, "VISTA PREVIA: la UC se puede dar de alta (no se escribio).",
            codigo, detalle)

    respaldo = INS._respaldo(path, f"alta_uc_{pnf}_{codigo}")
    try:
        INS.append_registro(path, limpios)
    except Exception as e:  # pragma: no cover - defensivo
        return ResultadoPensum(False, f"No se pudo escribir UFO.DBF: {e}",
                               codigo, respaldo=respaldo)
    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoPensum(True, f"UC {codigo} dada de alta en {pnf}.",
                           codigo, detalle, respaldo, True)


def actualizar_uc(ds: DataStore, pnf_codigo: str, codigo: str, cambios: dict,
                  *, previa: bool = False) -> ResultadoPensum:
    """Corrige campos de una UC. Codigo, PNF y UFO_CLAVE son inmutables."""
    pnf = _codigo(pnf_codigo, 8)
    codigo = _codigo(codigo, 20)
    encontrado = buscar_uc(ds, pnf, codigo)
    if encontrado is None:
        return ResultadoPensum(
            False, f"No existe la UC {codigo} en el PNF {pnf}.", codigo)

    indice, fila = encontrado
    errores: list[str] = []
    avisos: list[str] = []
    valores: dict = {}
    for nombre, valor in cambios.items():
        clave = nombre.strip()
        if clave.upper() in ("CODIGO", "PNF_CODIGO", "UFO_CLAVE"):
            errores.append(f"{clave} es inmutable; de alta otra UC.")
            continue
        campo = CAMPOS_UC.get(clave)
        if campo is None:
            errores.append(f"Campo desconocido: {clave}.")
            continue
        if campo in _NUMERICOS_UC:
            valor = _entero(valor, clave, errores)
        elif campo in _LOGICOS:
            valor = _booleano(valor)
        elif campo == "TIPO":
            valor = _texto(valor, 1).upper()
            if valor not in TIPOS_UC:
                errores.append(f"TIPO debe ser uno de {', '.join(TIPOS_UC)}.")
        else:
            valor = _texto(valor)

        if campo == "TRAYECTO":
            valor = _texto(valor, 1)
            if valor not in TRAYECTO_LETRA:
                errores.append("TRAYECTO debe ser 0, 1, 2, 3, 4, 5 o 9.")
            elif "TRAYECTO_L" not in valores:
                valores["TRAYECTO_L"] = TRAYECTO_LETRA[valor]
        valores[campo] = valor
    if errores:
        return ResultadoPensum(False, "No se puede actualizar.", codigo, errores)
    if not valores:
        return ResultadoPensum(False, "No indico ningun campo a cambiar.", codigo)

    if ("HTA" in valores or "HTI" in valores or "HTT" in valores):
        hta = valores.get("HTA", fila.get("HTA") or 0)
        hti = valores.get("HTI", fila.get("HTI") or 0)
        htt = valores.get("HTT", fila.get("HTT") or 0)
        if int(hta) + int(hti) != int(htt):
            avisos.append(f"Aviso: HTA+HTI ({hta + hti}) no coincide con HTT ({htt}).")

    detalle = _diferencias({k: fila.get(k) for k in valores}, valores) + avisos
    if previa:
        return ResultadoPensum(
            True, "VISTA PREVIA: no se escribio nada.", codigo, detalle)

    path = ds.sede.archivo("UFO")
    respaldo = INS._respaldo(path, f"actualizar_uc_{pnf}_{codigo}")
    INS.actualizar_registro(path, indice, valores)
    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoPensum(True, f"UC {codigo} actualizada.", codigo,
                           detalle, respaldo, True)
