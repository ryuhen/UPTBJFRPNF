# -*- coding: utf-8 -*-
r"""
pnfPY - CARGA DOCENTE: asignacion de docentes y sobre cifrado/firmado.

Problema que resuelve
---------------------
La universidad asigna un docente a una o varias secciones (SEA####.DBF) y
necesita enviarle esa carga por correo. El docente debe poder abrir el
documento, crear SU clave y editar SU respuesta; nadie mas deberia poder
editar ese archivo. Pero la universidad, al recibirlo de vuelta, debe poder
leerlo SIN conocer la clave del docente para cargarlo en los DBF.

Solucion (sobre ``.pnfcarga``)
------------------------------
El archivo es un JSON portable (pasa correo y antivirus) con tres capas:

1. **Contenido cifrado** con AES-256-GCM y una clave aleatoria de contenido.
2. **Clave de contenido envuelta dos veces**:
   * para la UNIVERSIDAD con RSA-OAEP-SHA256 (su llave privada nunca sale del
     equipo institucional),
   * para el DOCENTE con una clave derivada de su contrasena
     (PBKDF2-HMAC-SHA256 + AES-GCM). El docente puede crear/cambiar su clave.
3. **Firmas**:
   * Ed25519 de la universidad sobre la ASIGNACION (sede, periodo, docente,
     secciones): el docente no puede alterar a quien fue asignado,
   * Ed25519 del docente sobre el contenido (su clave privada queda envuelta
     con su contrasena): la universidad verifica autoria sin conocerla.

Asi:
  * solo el docente puede editar (necesita su contrasena),
  * la universidad siempre puede leer (usa su llave privada),
  * cualquier alteracion de la asignacion se detecta.

Requisitos: ``pip install cryptography`` (se importa solo cuando se usa).
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from . import inscripcion as INS
from .data_store import DataStore, Seccion

try:  # dependencia opcional: el resto del sistema sigue funcionando sin ella
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    CRYPTO_DISPONIBLE = True
except Exception:  # pragma: no cover - depende del equipo
    CRYPTO_DISPONIBLE = False


# --------------------------------------------------------------------------- #
#  Constantes
# --------------------------------------------------------------------------- #
FORMATO = "PNF-CARGA-DOCENTE"
VERSION = 1
EXTENSION = ".pnfcarga"
ITERACIONES_PBKDF2 = 600_000

_RAIZ_PNF = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR_INSTITUCIONAL = os.path.join(_RAIZ_PNF, "datos_institucionales")
DIR_LLAVES = os.path.join(DIR_INSTITUCIONAL, "llaves")
DIR_DOCENTES = os.path.join(DIR_INSTITUCIONAL, "docentes")

_ERR_CRYPTO = ("Falta la libreria 'cryptography'. Instalela con:\n"
               "    python -m pip install cryptography")


def _requiere_crypto() -> None:
    if not CRYPTO_DISPONIBLE:
        raise RuntimeError(_ERR_CRYPTO)


# --------------------------------------------------------------------------- #
#  Utilidades
# --------------------------------------------------------------------------- #
def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(texto: str) -> bytes:
    return base64.b64decode(texto.encode("ascii"))


def _canon(obj) -> bytes:
    """JSON canonico (claves ordenadas) para firmar/verificar y como AAD."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _huella(clave_publica: bytes) -> str:
    return hashlib.sha256(clave_publica).hexdigest()


def _ahora() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def _texto(valor, limite: int | None = None) -> str:
    s = "" if valor is None else " ".join(str(valor).split())
    return s[:limite] if limite else s


def _escribir_json_atomico(ruta: str, datos: dict) -> None:
    """Escribe el sobre de forma atomica (nunca deja un archivo a medias)."""
    os.makedirs(os.path.dirname(os.path.abspath(ruta)) or ".", exist_ok=True)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def leer_sobre(ruta: str) -> dict:
    """Lee el JSON del sobre y valida que sea del formato esperado."""
    with open(ruta, "r", encoding="utf-8") as fh:
        sobre = json.load(fh)
    if sobre.get("formato") != FORMATO:
        raise ValueError("El archivo no es una carga docente .pnfcarga valida.")
    if int(sobre.get("version", 0)) > VERSION:
        raise ValueError("El archivo fue creado con una version mas nueva. "
                         "Actualice pnfPY.")
    return sobre


# --------------------------------------------------------------------------- #
#  Resultados
# --------------------------------------------------------------------------- #
@dataclass
class ResultadoCarga:
    ok: bool
    mensaje: str
    ruta: str | None = None
    datos: dict | None = None
    avisos: list[str] = field(default_factory=list)
    escrito: bool = False


@dataclass
class FilaImportacion:
    codigo: str
    turno: str
    seccion: str
    encontrado: bool
    docente_anterior: str = ""
    nombre_anterior: str = ""
    nombre_nuevo: str = ""
    estado: str = ""


@dataclass
class ResultadoImportacion:
    ok: bool
    mensaje: str
    filas: list[FilaImportacion] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    respaldos: list[str] = field(default_factory=list)
    escrito: bool = False


# --------------------------------------------------------------------------- #
#  Llaves de la universidad
# --------------------------------------------------------------------------- #
class Universidad:
    """Llaves institucionales (RSA para leer + Ed25519 para firmar).

    La llave privada se guarda en ``pnfPY/datos_institucionales/llaves`` y NO
    debe salir del equipo de la universidad. Puede protegerse con una
    contrasena mediante la variable de entorno ``PNFPY_CLAVE_UC``.
    """

    def __init__(self, llaves_dir: str | None = None, passphrase: str | None = None):
        _requiere_crypto()
        self.dir = (llaves_dir or os.environ.get("PNFPY_LLAVES")
                    or DIR_LLAVES)
        self.passphrase = passphrase or os.environ.get("PNFPY_CLAVE_UC") or None
        self._privada: rsa.RSAPrivateKey | None = None
        self._firma: ed25519.Ed25519PrivateKey | None = None

    # -- rutas ---------------------------------------------------------- #
    @property
    def ruta_privada(self) -> str:
        return os.path.join(self.dir, "uc_privada.pem")

    @property
    def ruta_publica(self) -> str:
        return os.path.join(self.dir, "uc_publica.pem")

    @property
    def ruta_firma_privada(self) -> str:
        return os.path.join(self.dir, "uc_firma_privada.pem")

    @property
    def ruta_firma_publica(self) -> str:
        return os.path.join(self.dir, "uc_firma_publica.pem")

    # -- generacion / carga --------------------------------------------- #
    def asegurar(self) -> None:
        """Genera el juego de llaves si no existe (una sola vez)."""
        os.makedirs(self.dir, exist_ok=True)
        if not os.path.isfile(self.ruta_privada):
            privada = rsa.generate_private_key(public_exponent=65537, key_size=3072)
            self._guardar_privada(privada)
            with open(self.ruta_publica, "wb") as fh:
                fh.write(privada.public_key().public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo))
        if not os.path.isfile(self.ruta_firma_privada):
            firma = ed25519.Ed25519PrivateKey.generate()
            self._guardar_firma(firma)
            with open(self.ruta_firma_publica, "wb") as fh:
                fh.write(firma.public_key().public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo))

    def _guardar_privada(self, privada: rsa.RSAPrivateKey) -> None:
        if self.passphrase:
            enc = serialization.BestAvailableEncryption(self.passphrase.encode())
        else:
            enc = serialization.NoEncryption()
        with open(self.ruta_privada, "wb") as fh:
            fh.write(privada.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8, enc))

    def _guardar_firma(self, firma: ed25519.Ed25519PrivateKey) -> None:
        if self.passphrase:
            enc = serialization.BestAvailableEncryption(self.passphrase.encode())
        else:
            enc = serialization.NoEncryption()
        with open(self.ruta_firma_privada, "wb") as fh:
            fh.write(firma.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8, enc))

    def _cargar_privada(self) -> rsa.RSAPrivateKey:
        if self._privada is None:
            if not os.path.isfile(self.ruta_privada):
                self.asegurar()
            with open(self.ruta_privada, "rb") as fh:
                self._privada = serialization.load_pem_private_key(
                    fh.read(), password=(self.passphrase.encode()
                                         if self.passphrase else None))
        return self._privada

    def _cargar_firma(self) -> ed25519.Ed25519PrivateKey:
        if self._firma is None:
            if not os.path.isfile(self.ruta_firma_privada):
                self.asegurar()
            with open(self.ruta_firma_privada, "rb") as fh:
                self._firma = serialization.load_pem_private_key(
                    fh.read(), password=(self.passphrase.encode()
                                         if self.passphrase else None))
        return self._firma

    def clave_publica_firma_pem(self) -> bytes:
        self.asegurar()
        with open(self.ruta_firma_publica, "rb") as fh:
            return fh.read()

    # -- lectura / firma ------------------------------------------------ #
    def abrir_clave_contenido(self, sobre: dict) -> bytes:
        envuelta = sobre.get("llave_uc") or {}
        try:
            valor = _unb64(envuelta.get("valor", ""))
        except Exception as exc:
            raise ValueError("La llave de la universidad esta corrupta.") from exc
        return self._cargar_privada().decrypt(
            valor,
            padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),
                         algorithm=hashes.SHA256(), label=None))

    def firmar(self, datos: dict) -> dict:
        firma = self._cargar_firma()
        return {
            "algoritmo": "Ed25519",
            "clave_publica": _b64(self.clave_publica_firma_pem()),
            "firma": _b64(firma.sign(_canon(datos))),
            "fecha": _ahora(),
        }

    def leer(self, ruta: str) -> ResultadoCarga:
        """Lee un sobre usando SOLO la llave de la universidad."""
        sobre = leer_sobre(ruta)
        avisos: list[str] = []
        try:
            clave = self.abrir_clave_contenido(sobre)
        except Exception as exc:
            return ResultadoCarga(
                False, f"No se pudo abrir el sobre con la llave institucional: {exc}",
                ruta=ruta)
        datos = _descifrar_contenido(sobre, clave)
        avisos.extend(_verificar_firmas(sobre, datos))
        return ResultadoCarga(True, "Sobre leido con la llave de la universidad.",
                              ruta=ruta, datos=datos, avisos=avisos)

    # -- emision -------------------------------------------------------- #
    def emitir(self, ds: DataStore, docente: dict, secciones: list[dict],
               periodo: str, *, destino: str | None = None,
               respuesta: dict | None = None,
               notas: str = "") -> ResultadoCarga:
        """Crea el sobre de asignacion para enviar al docente por correo."""
        self.asegurar()
        periodo = str(periodo).strip()
        if not periodo:
            return ResultadoCarga(False, "Indique el periodo (ej. 2025).")
        docente_n = _normalizar_docente(docente)
        if not docente_n["id"]:
            return ResultadoCarga(False, "La cedula del docente es obligatoria.")
        if not docente_n["nombre"]:
            return ResultadoCarga(False, "El nombre del docente es obligatorio.")
        secciones_n = [_normalizar_seccion(s, periodo) for s in secciones]
        secciones_n = sorted(
            (s for s in secciones_n if s.get("codigo")),
            key=lambda s: (s.get("codigo", ""), s.get("turno", ""),
                           s.get("seccion", "")))
        if not secciones_n:
            return ResultadoCarga(False, "No hay secciones para asignar.")

        asignacion = {
            "sede": {"clave": ds.sede.clave, "nombre": ds.sede.nombre},
            "periodo": periodo,
            "docente": docente_n,
            "secciones": secciones_n,
        }
        contenido = {
            "asignacion": asignacion,
            "respuesta": respuesta or {"confirmado": False, "secciones": [],
                                       "contacto": {}},
            "notas": notas or "",
        }

        clave_contenido = secrets.token_bytes(32)
        sobre = {
            "formato": FORMATO,
            "version": VERSION,
            "id": uuid.uuid4().hex,
            "creado": _ahora(),
            "estado": "emitido",
            "asignacion_publica": asignacion,   # copia legible (verificable)
            "contenido": _cifrar_contenido(contenido, clave_contenido),
            "llave_uc": {
                "metodo": "RSA-OAEP-SHA256",
                "valor": _b64(self._cargar_privada().public_key().encrypt(
                    clave_contenido,
                    padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                 algorithm=hashes.SHA256(), label=None))),
            },
            "llave_docente": None,
            "llave_uc_publica": _b64(
                self._cargar_privada().public_key().public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo)),
            "firma_uc": self.firmar(asignacion),
            "firma_docente": None,
            "revisiones": [{"fecha": _ahora(), "accion": "emision",
                            "autor": "universidad"}],
        }
        ruta = destino or _nombre_salida(ds, docente_n, periodo)
        _escribir_json_atomico(ruta, sobre)
        return ResultadoCarga(
            True, "Carga docente emitida. Envie el archivo al docente.",
            ruta=ruta, datos=contenido, escrito=True)


# --------------------------------------------------------------------------- #
#  Cifrado / descifrado del contenido
# --------------------------------------------------------------------------- #
def _cifrar_contenido(contenido: dict, clave: bytes) -> dict:
    nonce = secrets.token_bytes(12)
    aad = b"PNF-CARGA-DOCENTE/contenido"
    cifrado = AESGCM(clave).encrypt(nonce, _canon(contenido), aad)
    return {"algoritmo": "AES-256-GCM", "nonce": _b64(nonce),
            "cifrado": _b64(cifrado)}


def _descifrar_contenido(sobre: dict, clave: bytes) -> dict:
    bloque = sobre.get("contenido") or {}
    try:
        nonce = _unb64(bloque["nonce"])
        cifrado = _unb64(bloque["cifrado"])
    except Exception as exc:
        raise ValueError("El contenido cifrado esta incompleto.") from exc
    aad = b"PNF-CARGA-DOCENTE/contenido"
    claro = AESGCM(clave).decrypt(nonce, cifrado, aad)
    return json.loads(claro.decode("utf-8"))


def _verificar_firmas(sobre: dict, datos: dict) -> list[str]:
    """Verifica la firma institucional y la del docente. Devuelve avisos."""
    from cryptography.exceptions import InvalidSignature
    avisos: list[str] = []

    asignacion = datos.get("asignacion", {})
    firma_uc = sobre.get("firma_uc") or {}
    if not firma_uc.get("firma"):
        avisos.append("El sobre no tiene firma institucional.")
    else:
        try:
            publica = serialization.load_pem_public_key(
                _unb64(firma_uc["clave_publica"]))
            publica.verify(_unb64(firma_uc["firma"]), _canon(asignacion))
        except InvalidSignature:
            avisos.append("FIRMA INSTITUCIONAL INVALIDA: la asignacion fue "
                          "alterada despues de emitirse.")
        except Exception as exc:  # pragma: no cover
            avisos.append(f"No se pudo verificar la firma institucional: {exc}")

    expuesta = sobre.get("asignacion_publica")
    if expuesta is not None and _canon(expuesta) != _canon(asignacion):
        avisos.append("La asignacion descifrada no coincide con la copia "
                      "publica del sobre (posible manipulacion).")

    firma_doc = sobre.get("firma_docente") or {}
    if firma_doc.get("firma"):
        try:
            publica = ed25519.Ed25519PublicKey.from_public_bytes(
                _unb64(firma_doc["clave_publica"]))
            publica.verify(_unb64(firma_doc["firma"]),
                           _canon(_cuerpo_firmado_docente(sobre, datos)))
        except InvalidSignature:
            avisos.append("FIRMA DEL DOCENTE INVALIDA: el contenido no "
                          "corresponde a lo que firmo el docente.")
        except Exception as exc:  # pragma: no cover
            avisos.append(f"No se pudo verificar la firma del docente: {exc}")

    return avisos


# --------------------------------------------------------------------------- #
#  Identidad del docente (creada por el, protegida con su clave)
# --------------------------------------------------------------------------- #
def _derivar_kek(password: str, salt: bytes, iteraciones: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt,
                     iterations=iteraciones)
    return kdf.derive(password.encode("utf-8"))


def _envolver_con_clave(valor: bytes, kek: bytes, aad: bytes) -> tuple[str, str]:
    nonce = secrets.token_bytes(12)
    return _b64(nonce), _b64(AESGCM(kek).encrypt(nonce, valor, aad))


def _desenvolver_con_clave(nonce_b64: str, valor_b64: str, kek: bytes,
                           aad: bytes) -> bytes:
    return AESGCM(kek).decrypt(_unb64(nonce_b64), _unb64(valor_b64), aad)


def _crear_identidad_docente(password: str) -> dict:
    """Genera el par Ed25519 del docente y lo envuelve con su contrasena."""
    privada = ed25519.Ed25519PrivateKey.generate()
    publica = privada.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    semilla = privada.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption())
    salt = secrets.token_bytes(16)
    kek = _derivar_kek(password, salt, ITERACIONES_PBKDF2)
    aad = b"PNF-CARGA-DOCENTE/llave-docente"
    nonce, envuelta = _envolver_con_clave(semilla, kek, aad)
    return {
        "algoritmo": "Ed25519",
        "clave_publica": _b64(publica),
        "huella": _huella(publica),
        "cifrado": "PBKDF2-HMAC-SHA256+AES-256-GCM",
        "salt": _b64(salt),
        "iteraciones": ITERACIONES_PBKDF2,
        "nonce_privada": nonce,
        "privada_envuelta": envuelta,
    }


def _abrir_identidad_docente(identidad: dict, password: str) -> bytes:
    """Devuelve la semilla privada Ed25519 del docente (o lanza ValueError)."""
    try:
        salt = _unb64(identidad["salt"])
        iteraciones = int(identidad.get("iteraciones", ITERACIONES_PBKDF2))
    except Exception as exc:
        raise ValueError("Los datos de la clave del docente estan corruptos.") from exc
    kek = _derivar_kek(password, salt, iteraciones)
    aad = b"PNF-CARGA-DOCENTE/llave-docente"
    try:
        return _desenvolver_con_clave(identidad["nonce_privada"],
                                      identidad["privada_envuelta"], kek, aad)
    except Exception as exc:
        raise ValueError("Contrasena incorrecta o archivo alterado.") from exc


def _envolver_clave_contenido_docente(clave: bytes, password: str) -> dict:
    salt = secrets.token_bytes(16)
    kek = _derivar_kek(password, salt, ITERACIONES_PBKDF2)
    aad = b"PNF-CARGA-DOCENTE/clave-contenido"
    nonce, envuelta = _envolver_con_clave(clave, kek, aad)
    return {
        "metodo": "PBKDF2-HMAC-SHA256+AES-256-GCM",
        "salt": _b64(salt),
        "iteraciones": ITERACIONES_PBKDF2,
        "nonce": nonce,
        "valor": envuelta,
    }


def _abrir_clave_contenido_docente(bloque: dict, password: str) -> bytes:
    try:
        salt = _unb64(bloque["salt"])
        iteraciones = int(bloque.get("iteraciones", ITERACIONES_PBKDF2))
    except Exception as exc:
        raise ValueError("Los datos de la clave del sobre estan corruptos.") from exc
    kek = _derivar_kek(password, salt, iteraciones)
    aad = b"PNF-CARGA-DOCENTE/clave-contenido"
    try:
        return _desenvolver_con_clave(bloque["nonce"], bloque["valor"], kek, aad)
    except Exception as exc:
        raise ValueError("Contrasena incorrecta o archivo alterado.") from exc


def _cuerpo_firmado_docente(sobre: dict, datos: dict) -> dict:
    return {
        "id": sobre.get("id"),
        "asignacion": datos.get("asignacion", {}),
        "respuesta": datos.get("respuesta", {}),
        "notas": datos.get("notas", ""),
    }


# --------------------------------------------------------------------------- #
#  Registro de huellas de docentes (anti-suplantacion)
# --------------------------------------------------------------------------- #
def _ruta_registro_docente(cedula: str) -> str:
    limpio = "".join(ch for ch in str(cedula) if ch.isalnum()) or "docente"
    carpeta = os.environ.get("PNFPY_DOCENTES") or DIR_DOCENTES
    return os.path.join(carpeta, f"{limpio}.json")


def _verificar_huella_docente(cedula: str, huella: str, nombre: str,
                              forzar: bool = False) -> tuple[bool, str]:
    ruta = _ruta_registro_docente(cedula)
    if not os.path.isfile(ruta):
        return True, ""
    try:
        with open(ruta, "r", encoding="utf-8") as fh:
            registro = json.load(fh)
    except (OSError, ValueError):
        return True, ""
    if registro.get("huella") == huella:
        return True, ""
    if forzar:
        return True, "Aviso: se reemplazo la huella registrada del docente."
    return False, ("La clave publica del docente no coincide con la registrada "
                   "en este equipo. Si el docente realmente cambio de equipo o "
                   "de clave, use --forzar.")


def _guardar_registro_docente(cedula: str, huella: str, nombre: str) -> None:
    ruta = _ruta_registro_docente(cedula)
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    datos = {"cedula": str(cedula), "nombre": nombre, "huella": huella,
             "actualizado": _ahora()}
    if os.path.isfile(ruta):
        try:
            with open(ruta, "r", encoding="utf-8") as fh:
                previo = json.load(fh)
            datos["primera_vez"] = previo.get("primera_vez", datos["actualizado"])
        except (OSError, ValueError):
            pass
    else:
        datos["primera_vez"] = datos["actualizado"]
    with open(ruta, "w", encoding="utf-8") as fh:
        json.dump(datos, fh, ensure_ascii=False, indent=2)


# --------------------------------------------------------------------------- #
#  Abrir/editar el sobre (lado DOCENTE)
# --------------------------------------------------------------------------- #
def abrir_carga(ruta: str, password: str, *, nueva_clave: str | None = None,
                confirmar: bool | None = None, notas: str | None = None,
                respuesta: dict | None = None, solo_lectura: bool = False,
                guardar_como: str | None = None, forzar: bool = False
                ) -> ResultadoCarga:
    """Abre el sobre con la clave del docente y, si se pide, lo edita.

    * Primera vez: crea la identidad del docente con ``password``.
    * Veces siguientes: exige la misma clave para poder editar.
    * ``confirmar``/``notas``/``respuesta`` aplican cambios.
    * ``solo_lectura=True`` solo muestra el contenido (no reescribe).

    La universidad NO necesita esta funcion: usa ``Universidad.leer``.
    """
    _requiere_crypto()
    sobre = leer_sobre(ruta)
    if not password:
        return ResultadoCarga(False, "Debe indicar la clave del docente.", ruta=ruta)

    identidad = sobre.get("llave_docente")
    primera_vez = identidad is None

    if primera_vez:
        if len(password) < 8:
            return ResultadoCarga(
                False, "La clave debe tener al menos 8 caracteres.", ruta=ruta)
        # El docente aun no tiene contenido cifrado a su nombre. La asignacion
        # viaja en claro y firmada por la universidad; se toma esa copia y se
        # verifica su firma ANTES de crear la identidad del docente.
        asignacion = sobre.get("asignacion_publica") or {}
        if not asignacion:
            return ResultadoCarga(False, "El sobre no trae la asignacion.",
                                  ruta=ruta)
        avisos_previos = _verificar_firma_institucional(sobre, asignacion)
        if any("INVALIDA" in a for a in avisos_previos):
            return ResultadoCarga(False, avisos_previos[0], ruta=ruta)
        datos = {
            "asignacion": asignacion,
            "respuesta": {"confirmado": False, "secciones": [],
                          "contacto": {}},
            "notas": "",
        }
        sobre["llave_docente"] = _crear_identidad_docente(password)
    else:
        ok_huella, aviso = _verificar_huella_docente(
            _cedula_docente(sobre), identidad.get("huella", ""),
            _nombre_docente(sobre), forzar=forzar)
        if not ok_huella:
            return ResultadoCarga(False, aviso, ruta=ruta)
        try:
            clave_contenido = _abrir_clave_contenido_docente(
                identidad.get("clave_contenido") or {}, password)
            datos = _descifrar_contenido(sobre, clave_contenido)
        except ValueError as exc:
            return ResultadoCarga(False, str(exc), ruta=ruta)
        if aviso:
            sobre.setdefault("revisiones", []).append(
                {"fecha": _ahora(), "accion": "huella_reemplazada",
                 "autor": "docente"})

    # Cambios permitidos al docente: su respuesta y notas (NO la asignacion).
    respuesta_actual = dict(datos.get("respuesta") or {})
    cambios = False
    if respuesta:
        respuesta_actual.update(respuesta)
        cambios = True
    if confirmar is not None:
        respuesta_actual["confirmado"] = bool(confirmar)
        cambios = True
    if notas is not None and notas != datos.get("notas", ""):
        datos["notas"] = notas
        cambios = True
    datos["respuesta"] = respuesta_actual

    if solo_lectura:
        return ResultadoCarga(True, "Carga leida (sin cambios).", ruta=ruta,
                              datos=datos,
                              avisos=_verificar_firmas(sobre, datos))
    if not primera_vez and not cambios and not nueva_clave:
        return ResultadoCarga(True, "Carga leida (sin cambios).", ruta=ruta,
                              datos=datos,
                              avisos=_verificar_firmas(sobre, datos))

    # Re-cifrar con clave NUEVA y volver a envolver para universidad y docente.
    clave_nueva = secrets.token_bytes(32)
    password_efectiva = nueva_clave or password
    if nueva_clave:
        if len(nueva_clave) < 8:
            return ResultadoCarga(
                False, "La nueva clave debe tener al menos 8 caracteres.",
                ruta=ruta)
        sobre["llave_docente"] = _crear_identidad_docente(nueva_clave)
        sobre["revisiones"] = sobre.get("revisiones", []) + [
            {"fecha": _ahora(), "accion": "cambio_de_clave", "autor": "docente"}]
    sobre["llave_docente"]["clave_contenido"] = \
        _envolver_clave_contenido_docente(clave_nueva, password_efectiva)
    sobre["contenido"] = _cifrar_contenido(datos, clave_nueva)
    sobre["llave_uc"] = _envolver_para_universidad(sobre, clave_nueva)

    # Firma del docente sobre el contenido editado.
    semilla = _abrir_identidad_docente(sobre["llave_docente"], password_efectiva)
    privada = ed25519.Ed25519PrivateKey.from_private_bytes(semilla)
    publica = privada.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    sobre["firma_docente"] = {
        "algoritmo": "Ed25519",
        "clave_publica": _b64(publica),
        "firma": _b64(privada.sign(_canon(_cuerpo_firmado_docente(sobre, datos)))),
        "fecha": _ahora(),
    }
    sobre["estado"] = "editado"
    sobre["revisiones"] = sobre.get("revisiones", []) + [
        {"fecha": _ahora(), "accion": "edicion" if cambios else "apertura",
         "autor": "docente"}]

    _guardar_registro_docente(_cedula_docente(sobre),
                              _huella(publica), _nombre_docente(sobre))
    destino = guardar_como or ruta
    _escribir_json_atomico(destino, sobre)
    return ResultadoCarga(True, "Carga abierta y guardada." if primera_vez
                          else "Carga actualizada y firmada por el docente.",
                          ruta=destino, datos=datos, escrito=True)


def _verificar_firma_institucional(sobre: dict, asignacion: dict) -> list[str]:
    """Verifica solo la firma Ed25519 de la universidad sobre la asignacion."""
    from cryptography.exceptions import InvalidSignature
    firma_uc = sobre.get("firma_uc") or {}
    if not firma_uc.get("firma"):
        return ["El sobre no tiene firma institucional."]
    try:
        publica = serialization.load_pem_public_key(
            _unb64(firma_uc["clave_publica"]))
        publica.verify(_unb64(firma_uc["firma"]), _canon(asignacion))
    except InvalidSignature:
        return ["FIRMA INSTITUCIONAL INVALIDA: la asignacion fue alterada."]
    except Exception as exc:  # pragma: no cover
        return [f"No se pudo verificar la firma institucional: {exc}"]
    return []


def _envolver_para_universidad(sobre: dict, clave: bytes) -> dict:
    """Envuelve la clave para la universidad con su llave publica RSA.

    La llave publica viaja DENTRO del sobre (no es secreta), de modo que el
    docente puede re-cifrar en su propio equipo sin tener las llaves de la
    universidad.
    """
    pem = sobre.get("llave_uc_publica")
    if not pem:
        raise ValueError("El sobre no incluye la llave publica de la "
                         "universidad; no se puede re-cifrar para ella.")
    publica = serialization.load_pem_public_key(_unb64(pem))
    return {
        "metodo": "RSA-OAEP-SHA256",
        "valor": _b64(publica.encrypt(
            clave,
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                         algorithm=hashes.SHA256(), label=None))),
    }


# --------------------------------------------------------------------------- #
#  Normalizacion de docente / secciones
# --------------------------------------------------------------------------- #
def _normalizar_docente(docente) -> dict:
    if isinstance(docente, str):
        docente = {"id": docente}
    docente = docente or {}
    ced = "".join(ch for ch in str(docente.get("id") or docente.get("cedula")
                                  or docente.get("D_ID") or "") if ch.isdigit())
    return {
        "id": ced,
        "nombre": _texto(docente.get("nombre") or docente.get("D_NOMBRE"), 88).upper(),
        "correo": _texto(docente.get("correo") or docente.get("D_CORREO"), 60),
        "telefono": _texto(docente.get("telefono") or docente.get("D_TEL1"), 12),
        "abreviacion": _texto(docente.get("abreviacion")
                              or docente.get("D_ABREVIA") or "PROF", 6).upper(),
    }


def _normalizar_seccion(seccion, periodo: str) -> dict:
    if isinstance(seccion, Seccion):
        return {
            "codigo": seccion.codigo,
            "turno": seccion.turno,
            "seccion": seccion.seccion,
            "pnf_codigo": seccion.pnf_codigo,
            "ufo_clave": seccion.ufo_clave,
            "nombre": seccion.nombre,
            "trayecto": seccion.trayecto,
            "tramo": seccion.tramo,
            "periodo": seccion.periodo or periodo,
            "cupo": seccion.cupo,
            "inscritos": seccion.inscritos,
        }
    s = dict(seccion or {})
    return {
        "codigo": _texto(s.get("codigo") or s.get("CODIGO")),
        "turno": _texto(s.get("turno") or s.get("TURNO")).upper(),
        "seccion": _texto(s.get("seccion") or s.get("SECCION")).upper(),
        "pnf_codigo": _texto(s.get("pnf_codigo") or s.get("PNF_CODIGO")),
        "ufo_clave": _texto(s.get("ufo_clave") or s.get("UFO_CLAVE")),
        "nombre": _texto(s.get("nombre") or s.get("UFO_NOMBRE"), 100),
        "trayecto": _texto(s.get("trayecto") or s.get("TRAYECTO")),
        "tramo": _texto(s.get("tramo") or s.get("TRAMO")),
        "periodo": _texto(s.get("periodo") or s.get("ANO") or periodo),
        "cupo": int(s.get("cupo") or s.get("CUPO") or 0),
        "inscritos": int(s.get("inscritos") or s.get("INSCRITOS") or 0),
    }


def _cedula_docente(sobre: dict) -> str:
    return ((sobre.get("asignacion_publica") or {}).get("docente") or {}).get("id", "")


def _nombre_docente(sobre: dict) -> str:
    return ((sobre.get("asignacion_publica") or {}).get("docente") or {}).get("nombre", "")


def _nombre_salida(ds: DataStore, docente: dict, periodo: str) -> str:
    carpeta = os.path.join(_RAIZ_PNF, "cargas_docentes")
    os.makedirs(carpeta, exist_ok=True)
    base = f"carga_{docente['id'] or 'docente'}_{ds.sede.clave}_{periodo}"
    return os.path.join(carpeta, base + EXTENSION)


# --------------------------------------------------------------------------- #
#  Asignacion desde los datos de la sede
# --------------------------------------------------------------------------- #
def secciones_de_docente(ds: DataStore, docente_id: str,
                         periodo: str | None = None) -> list[Seccion]:
    """Secciones que ya tiene asignadas un docente en la oferta."""
    ced = "".join(ch for ch in str(docente_id) if ch.isdigit())
    out = []
    periodos = [periodo] if periodo else ds.periodos_disponibles()
    for p in periodos:
        for sec in ds.secciones_periodo(p):
            if sec.docente_id == ced:
                out.append(sec)
    return out


def asignar_docente(ds: DataStore, docente: dict, secciones: list[Seccion],
                    periodo: str, *, previa: bool = False,
                    destino: str | None = None,
                    actualizar_dbf: bool = True) -> ResultadoCarga:
    """Asigna el docente en SEA####.DBF y emite el sobre para el correo.

    Con ``previa=True`` no escribe nada: solo informa lo que haria.
    """
    docente_n = _normalizar_docente(docente)
    if not docente_n["id"] or not docente_n["nombre"]:
        return ResultadoCarga(False, "Indique cedula y nombre del docente.")

    periodos = {s.periodo for s in secciones}
    if any(p != str(periodo) for p in periodos):
        return ResultadoCarga(
            False, "Todas las secciones deben pertenecer al periodo indicado.")

    if actualizar_dbf:
        res = _escribir_asignacion_dbf(ds, docente_n, secciones, str(periodo),
                                       previa=previa)
        if not res.ok:
            return res
        if previa:
            return res

    uni = Universidad()
    return uni.emitir(ds, docente_n, list(secciones), str(periodo),
                      destino=destino)


def _escribir_asignacion_dbf(ds: DataStore, docente: dict,
                             secciones: list[Seccion], periodo: str, *,
                             previa: bool) -> ResultadoCarga:
    sea_path = ds.sede.archivo(f"SEA{periodo}")
    if not sea_path:
        return ResultadoCarga(False, f"No existe SEA{periodo}.DBF en la sede.")
    detalle: list[str] = []
    pendientes: list[tuple[int, dict]] = []
    for sec in secciones:
        criterios = {
            "UFO_CLAVE": sec.ufo_clave,
            "TURNO": sec.turno,
            "SECCION": sec.seccion,
        }
        encontrado = INS.buscar_registro(sea_path, criterios)
        if encontrado is None:
            detalle.append(f"AVISO: no se encontro la seccion "
                           f"{sec.codigo} {sec.turno}-{sec.seccion} en SEA{periodo}.")
            continue
        indice, fila = encontrado
        anterior = str(fila.get("D_ID") or "").strip()
        if anterior == docente["id"] and \
                str(fila.get("D_NOMBRE") or "").strip() == docente["nombre"]:
            detalle.append(f"{sec.codigo} {sec.turno}-{sec.seccion}: ya estaba "
                           f"asignada a {docente['nombre']}.")
            continue
        detalle.append(
            f"{sec.codigo} {sec.turno}-{sec.seccion}: "
            f"{(fila.get('D_NOMBRE') or 'sin docente')} -> {docente['nombre']}")
        pendientes.append((indice, {"D_ID": docente["id"],
                                    "D_NOMBRE": docente["nombre"]}))

    if previa:
        return ResultadoCarga(
            True, f"VISTA PREVIA: {len(pendientes)} seccion(es) se asignarian "
                  f"(no se escribio nada).", datos={"detalle": detalle})
    if not pendientes:
        return ResultadoCarga(True, "Las secciones ya estaban asignadas.",
                              datos={"detalle": detalle})

    INS._respaldo(sea_path, f"asignar_docente_{docente['id']}")
    for indice, valores in pendientes:
        INS.actualizar_registro(sea_path, indice, valores)

    # Registrar/actualizar al docente en DCT (maestro de docentes).
    dct_path = ds.sede.archivo("DCT")
    if dct_path:
        existente = INS.buscar_registro(dct_path, {"D_ID": docente["id"]})
        if existente is None:
            INS._respaldo(dct_path, f"alta_docente_{docente['id']}")
            INS.append_registro(dct_path, {
                "D_ID": docente["id"],
                "D_NOMBRE": docente["nombre"],
                "D_ABREVIA": docente.get("abreviacion") or "PROF",
                "D_CORREO": docente.get("correo") or "",
                "D_TEL1": docente.get("telefono") or "",
                "D_AUXILIAR": False,
            })
            detalle.append("DCT.DBF: docente agregado al maestro.")
        else:
            cambios = {}
            if docente.get("correo"):
                cambios["D_CORREO"] = docente["correo"]
            if docente.get("telefono"):
                cambios["D_TEL1"] = docente["telefono"]
            if cambios:
                INS._respaldo(dct_path, f"actualizar_docente_{docente['id']}")
                INS.actualizar_registro(dct_path, existente[0], cambios)

    if not getattr(ds, "refresco_diferido", False):
        ds.refrescar()
    return ResultadoCarga(True, f"Docente asignado en {len(pendientes)} "
                                f"seccion(es).", datos={"detalle": detalle},
                          escrito=True)


# --------------------------------------------------------------------------- #
#  Importar el sobre a los DBF (lado UNIVERSIDAD)
# --------------------------------------------------------------------------- #
def importar_carga(ds: DataStore, lectura: ResultadoCarga | dict, *,
                   previa: bool = True) -> ResultadoImportacion:
    """Carga en SEA####.DBF (y DCT.DBF) la asignacion de un sobre leido.

    La universidad usa ``Universidad().leer(ruta)`` y pasa el resultado aqui.
    No necesita la clave del docente. Con ``previa=True`` no escribe.
    """
    if isinstance(lectura, ResultadoCarga):
        if not lectura.ok or not lectura.datos:
            return ResultadoImportacion(False, lectura.mensaje)
        datos = lectura.datos
        avisos = list(lectura.avisos)
    else:
        datos = lectura
        avisos = []

    asignacion = datos.get("asignacion") or {}
    docente = _normalizar_docente(asignacion.get("docente") or {})
    periodo = str(asignacion.get("periodo") or "").strip()
    sede_sobre = (asignacion.get("sede") or {}).get("clave", "")
    if not docente["id"] or not docente["nombre"]:
        return ResultadoImportacion(False, "El sobre no trae un docente valido.")
    if not periodo:
        return ResultadoImportacion(False, "El sobre no indica el periodo.")
    if sede_sobre and sede_sobre.lower() != ds.sede.clave.lower():
        avisos.append(f"El sobre fue emitido para la sede {sede_sobre}, pero se "
                      f"esta importando en {ds.sede.clave}.")

    sea_path = ds.sede.archivo(f"SEA{periodo}")
    if not sea_path:
        return ResultadoImportacion(
            False, f"No existe SEA{periodo}.DBF en {ds.sede.nombre}.")

    filas: list[FilaImportacion] = []
    pendientes: list[tuple[int, dict]] = []
    for sec in asignacion.get("secciones") or []:
        sec_n = _normalizar_seccion(sec, periodo)
        criterios = {
            "UFO_CLAVE": sec_n["ufo_clave"],
            "TURNO": sec_n["turno"],
            "SECCION": sec_n["seccion"],
        }
        if not sec_n["ufo_clave"]:
            criterios = {
                "PNF_CODIGO": sec_n["pnf_codigo"],
                "TURNO": sec_n["turno"],
                "SECCION": sec_n["seccion"],
            }
        encontrado = INS.buscar_registro(sea_path, criterios)
        if encontrado is None:
            filas.append(FilaImportacion(
                sec_n["codigo"], sec_n["turno"], sec_n["seccion"], False,
                nombre_nuevo=docente["nombre"], estado="no encontrada"))
            continue
        indice, fila = encontrado
        anterior_id = str(fila.get("D_ID") or "").strip()
        anterior_nombre = str(fila.get("D_NOMBRE") or "").strip()
        sin_cambios = (anterior_id == docente["id"] and
                       anterior_nombre == docente["nombre"])
        filas.append(FilaImportacion(
            sec_n["codigo"], sec_n["turno"], sec_n["seccion"], True,
            docente_anterior=anterior_id,
            nombre_anterior=anterior_nombre,
            nombre_nuevo=docente["nombre"],
            estado="sin cambios" if sin_cambios else "actualizar"))
        if not sin_cambios:
            pendientes.append((indice, {"D_ID": docente["id"],
                                        "D_NOMBRE": docente["nombre"]}))

    if not filas:
        return ResultadoImportacion(False, "El sobre no trae secciones.",
                                    avisos=avisos)

    respaldos: list[str] = []
    if not previa and pendientes:
        r = INS._respaldo(sea_path, f"importar_carga_{docente['id']}")
        if r:
            respaldos.append(r)
        for indice, valores in pendientes:
            INS.actualizar_registro(sea_path, indice, valores)

        dct_path = ds.sede.archivo("DCT")
        if dct_path:
            existente = INS.buscar_registro(dct_path, {"D_ID": docente["id"]})
            if existente is None:
                r = INS._respaldo(dct_path, f"alta_docente_{docente['id']}")
                if r:
                    respaldos.append(r)
                INS.append_registro(dct_path, {
                    "D_ID": docente["id"],
                    "D_NOMBRE": docente["nombre"],
                    "D_ABREVIA": docente.get("abreviacion") or "PROF",
                    "D_CORREO": docente.get("correo") or "",
                    "D_TEL1": docente.get("telefono") or "",
                    "D_AUXILIAR": False,
                })
            else:
                cambios = {}
                if docente.get("correo"):
                    cambios["D_CORREO"] = docente["correo"]
                if docente.get("telefono"):
                    cambios["D_TEL1"] = docente["telefono"]
                if cambios:
                    r = INS._respaldo(dct_path,
                                      f"actualizar_docente_{docente['id']}")
                    if r:
                        respaldos.append(r)
                    INS.actualizar_registro(dct_path, existente[0], cambios)

        if not getattr(ds, "refresco_diferido", False):
            ds.refrescar()

    if not pendientes:
        return ResultadoImportacion(
            True, "Las secciones del sobre ya coinciden con los DBF "
                  "(nada que cambiar).", filas=filas, avisos=avisos)
    mensaje = (f"VISTA PREVIA: se actualizarian {len(pendientes)} seccion(es)."
               if previa else
               f"Carga importada: {len(pendientes)} seccion(es) actualizada(s).")
    return ResultadoImportacion(True, mensaje, filas=filas, avisos=avisos,
                                respaldos=respaldos, escrito=not previa)


def leer_carga_docente(ruta: str, password: str) -> ResultadoCarga:
    """Lectura del sobre por parte del DOCENTE con su clave."""
    _requiere_crypto()
    sobre = leer_sobre(ruta)
    identidad = sobre.get("llave_docente")
    if not identidad:
        return ResultadoCarga(
            False, "Este archivo aun no tiene clave de docente. Abralo con "
                   "'carga-docente-abrir' para crear su clave.", ruta=ruta)
    try:
        clave = _abrir_clave_contenido_docente(
            identidad.get("clave_contenido") or {}, password)
        datos = _descifrar_contenido(sobre, clave)
    except ValueError as exc:
        return ResultadoCarga(False, str(exc), ruta=ruta)
    return ResultadoCarga(True, "Carga leida con la clave del docente.",
                          ruta=ruta, datos=datos,
                          avisos=_verificar_firmas(sobre, datos))


def resumen_sobre(ruta: str) -> dict:
    """Datos visibles SIN ninguna clave (para correo/registro)."""
    sobre = leer_sobre(ruta)
    asignacion = sobre.get("asignacion_publica") or {}
    docente = asignacion.get("docente") or {}
    return {
        "id": sobre.get("id"),
        "creado": sobre.get("creado"),
        "estado": sobre.get("estado"),
        "sede": (asignacion.get("sede") or {}).get("nombre", ""),
        "periodo": asignacion.get("periodo", ""),
        "docente": f"{docente.get('nombre', '')} (C.I. {docente.get('id', '')})",
        "secciones": len(asignacion.get("secciones") or []),
        "abierto_por_docente": sobre.get("llave_docente") is not None,
        "firmado_por_docente": (sobre.get("firma_docente") or {}).get("firma") is not None,
    }
