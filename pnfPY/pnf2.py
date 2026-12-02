# -*- coding: utf-8 -*-
"""
pnfPY - Sistema academico UPTJFR (reimplementacion en Python del legado pnf.exe).

Reescritura del sistema "Sistema Juan" (Harbour/HMG, `pnf.exe`) en Python, con
una diferencia clave: trabaja VARIAS SEDES a la vez mediante carpetas.

    pnfPY\\datos\\barinas\\DATA\\
    pnfPY\\datos\\barinitas\\DATA\\
    pnfPY\\datos\\pedraza\\DATA\\
    pnfPY\\datos\\socopo\\DATA\\

Uso rapido (CLI):

    python pnf2.py sedes                         # lista las sedes detectadas
    python pnf2.py estado --sede socopo          # resumen de una sede
    python pnf2.py buscar 25079140 --sede socopo # datos de un estudiante
    python pnf2.py historial 25079140 --sede socopo

Sin argumentos abre la GUI (Tkinter) con un selector de sede.

Los modulos funcionales (inscripcion, carga academica, notas, grado,
constancias) se van anadiendo sobre este nucleo multi-sede.
"""
from __future__ import annotations

import argparse
import os
import sys

from core import Registro, descubrir_sedes, resolver_entorno
from core import exportar as EXP
from core import inscripcion as INS
from core import carga_notas as CN
from core import historial as H
from core import multiusuario as MU
from core import revision_notas as RV
from core import lotes as LT


# --------------------------------------------------------------------------- #
#  Utilidades de consola
# --------------------------------------------------------------------------- #
def _print_sedes(reg: Registro) -> None:
    if reg.entorno is not None:
        print(f"MODO: {reg.entorno.modo.upper()} - {reg.entorno.mensaje}")
        print("-" * 60)
    print("SEDES DETECTADAS")
    print("-" * 60)
    for fila in reg.resumen():
        if fila.get("cargada"):
            print(f"  [{fila['clave']:>10}] {fila['sede']:<12} "
                  f"{fila['estudiantes']:>6} estudiantes, "
                  f"{fila['unidades']:>4} UC, {fila['periodos']:>2} periodos")
        else:
            estado = "con datos" if fila.get("disponible") else "SIN DATA"
            print(f"  [{fila['clave']:>10}] {fila['sede']:<12} {estado}")
    print("-" * 60)
    for s in descubrir_sedes():
        print(f"  {s.clave:<10} -> {s.data_dir}")


def _cmd_entorno(args: argparse.Namespace) -> int:
    """Muestra como detecta el programa la organizacion de los datos."""
    ent = resolver_entorno()
    print(f"MODO: {ent.modo}")
    print(f"  {ent.mensaje}")
    if ent.modo == "multi":
        print("  Sedes detectadas:")
        for s in ent.sedes:
            print(f"    - {s.clave:<10} {s.nombre:<12} DATA={s.data_dir}")
        print("  -> El programa ofrecera una SELECCION de sede.")
    elif ent.modo == "simple":
        print(f"  DATA unica: {ent.data_dir_simple}")
        print("  -> El programa trabajara con esa DATA y pedira al coordinador")
        print("     que indique a que sede pertenece (se guarda en sede.local.json).")
    else:
        print("  -> No se encontro estructura de datos.")
    return 0


def _cmd_sedes(args: argparse.Namespace) -> int:
    reg = Registro()
    reg.cargar_todas()
    _print_sedes(reg)
    return 0


def _cmd_estado(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    r = ds.resumen()
    print(f"SEDE: {r['sede']} ({r['clave']})")
    print(f"  DATA        : {r['data_dir']}")
    print(f"  Estudiantes : {r['estudiantes']}")
    print(f"  Unidades UC : {r['unidades']}")
    print(f"  PNF         : {r['pnf']}")
    print(f"  Docentes    : {r['docentes']}")
    print(f"  Periodos INS: {r['periodos']}")
    print(f"  Inscripciones: {r['inscripciones']}")
    print(f"  UC sin catalogo: {r['uc_sin_catalogo']}")
    if r["advertencias"]:
        print("  Advertencias:")
        for a in r["advertencias"]:
            print(f"    - {a}")
    return 0


def _cmd_buscar(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    est = ds.estudiante(args.cedula)
    if est is None:
        print(f"No se encontro la cedula {args.cedula} en {ds.sede.nombre}.")
        return 1
    print(f"Cedula    : {est.cedula}")
    print(f"Nombre    : {est.nombre_completo}")
    print(f"Ingreso   : {est.ingreso}")
    print(f"Telefono  : {est.telefono}")
    print(f"Inscripciones: {len(ds.inscripciones(est.cedula))}")
    return 0


def _cmd_historial(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    hist = H.construir_historial(ds, args.cedula)
    if not hist.items:
        print(f"Sin historial para {args.cedula} en {ds.sede.nombre}.")
        return 1

    print(f"CONSTANCIA DE NOTAS - {ds.sede.nombre}")
    if hist.estudiante is not None:
        print(f"Estudiante: {hist.estudiante.nombre_completo} "
              f"(C.I. {hist.estudiante.cedula})")
    print(f"Carrera   : {hist.carrera}")
    print("-" * 78)
    print(f"{'CODIGO':<14}{'UC':>3}{'NOTA':>6}{'UC-CR':>6}{'POND':>7}  NOMBRE")
    print("-" * 78)
    for it in hist.items:
        nota = "-" if it.nota is None else f"{it.nota:.0f}"
        print(f"{it.codigo:<14}{it.trayecto:>3}{nota:>6}{it.uc:>6}"
              f"{it.ponderado:>7.0f}  {it.nombre[:34]}")
    print("-" * 78)
    for tray in sorted(hist.por_trayecto):
        res = hist.por_trayecto[tray]
        print(f"Trayecto {tray}: {res.n_uc} UC, {res.total_uc} creditos, "
              f"promedio = {res.promedio}")
    print(f"TOTAL   : {hist.total.n_uc} UC, {hist.total.total_uc} creditos, "
          f"promedio = {hist.total.promedio}")
    sin_ult = H.historial_sin_ultimo_anio(hist)
    if sin_ult is not hist.total:
        print(f"Sin ultimo anio ({hist.ultimo_anio}): "
              f"promedio = {sin_ult.promedio}")
    return 0


def _cmd_exportar(args: argparse.Namespace) -> int:
    """Exporta los DBF de una (o todas) las sedes y los comprime en .zip."""
    reg = Registro()
    if args.sede and args.sede.lower() != "todas":
        sede = reg.sede(args.sede)
        if sede is None:
            print(f"Sede desconocida: {args.sede}")
            return 1
        sedes = [sede]
    else:
        sedes = [s for s in (reg.sede(k) for k in reg.sedes_disponibles()) if s]

    resultados = EXP.exportar_todas(sedes, args.destino)
    if not resultados:
        print("No se exporto ninguna sede (¿sin carpeta DATA?).")
        return 1
    print("EXPORTACION COMPLETADA")
    print("-" * 60)
    for r in resultados:
        mb = r.tamano_bytes / (1024 * 1024)
        print(f"  {r.sede:<12} {r.n_archivos:>4} DBF -> {r.zip_path}")
        print(f"  {'':<12} paquete: {mb:.1f} MB")
    print("-" * 60)
    print("Envie el/los .zip al director. El los coloca en la carpeta 'sedes'")
    print("o usa: python pnf2.py instalar <zip> --sedes <carpeta>")
    return 0


def _cmd_instalar(args: argparse.Namespace) -> int:
    """Instala un ZIP de sede recibido dentro de la carpeta de sedes."""
    from core.sedes import DATOS_DIR
    carpeta = args.sedes or DATOS_DIR
    os.makedirs(carpeta, exist_ok=True)
    sede = EXP.instalar_desde_zip(args.zip, carpeta)
    print(f"Sede instalada: {sede.nombre} ({sede.clave})")
    print(f"  DATA: {sede.data_dir}")
    print(f"  Valida: {sede.existe_data()}")
    return 0


# --- Inscripcion --------------------------------------------------------- #
def _cmd_oferta(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    secs = INS.oferta(ds, args.periodo, args.trayecto, args.pnf)
    print(f"OFERTA ACADEMICA - {ds.sede.nombre} - periodo {args.periodo}")
    print("-" * 90)
    print(f"{'CODIGO':<14}{'T':>2}{'TUR':>4}{'SEC':>4}{'CUPO':>6}{'INSC':>6}  NOMBRE / DOCENTE")
    print("-" * 90)
    for s in secs:
        print(f"{s.codigo:<14}{s.trayecto:>2}{s.turno:>4}{s.seccion:>4}"
              f"{s.cupo:>6}{s.inscritos:>6}  {s.nombre[:34]}")
        if s.docente:
            print(f"{'':<42}{s.docente[:40]}")
    print("-" * 90)
    print(f"Total secciones: {len(secs)}")
    return 0


def _cmd_inscritos(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    filas = INS.inscritos_por_uc(ds, args.codigo, args.periodo)
    uc = ds.uc_de(args.codigo)
    titulo = uc.nombre if uc else args.codigo
    print(f"INSCRITOS EN {args.codigo} - {titulo}")
    if args.periodo:
        print(f"Periodo: {args.periodo}")
    print("-" * 84)
    print(f"{'CEDULA':<14}{'T':>3}{'TUR':>4}{'SEC':>4}{'NOTA':>6}{'ASIS':>6}  ESTUDIANTE")
    print("-" * 84)
    for f in filas:
        nota = "-" if f["nota"] is None else f"{f['nota']:.0f}"
        asis = "-" if f["asistencia"] is None else f"{f['asistencia']:.0f}"
        print(f"{f['cedula']:<14}{f['trayecto']:>3}{f['turno']:>4}{f['seccion']:>4}"
              f"{nota:>6}{asis:>6}  {f['nombre'][:36]}")
    print("-" * 84)
    print(f"Total: {len(filas)}")
    return 0


def _cmd_inscripcion(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    lista = INS.inscripcion_de(ds, args.cedula, args.periodo)
    est = ds.estudiante(args.cedula)
    print(f"INSCRIPCION - {ds.sede.nombre}")
    if est:
        print(f"{est.nombre_completo} (C.I. {est.cedula})")
    if args.periodo:
        print(f"Periodo: {args.periodo}")
    print("-" * 84)
    print(f"{'CODIGO':<14}{'T':>3}{'TUR':>4}{'SEC':>4}{'NOTA':>6}{'PERIODO':>9}  UC")
    print("-" * 84)
    for i in lista:
        uc = ds.uc_de(i.codigo)
        nota = "-" if i.nota is None else f"{i.nota:.0f}"
        print(f"{i.codigo:<14}{i.trayecto:>3}{i.turno:>4}{i.seccion:>4}"
              f"{nota:>6}{i.periodo:>9}  {(uc.nombre if uc else '')[:32]}")
    print("-" * 84)
    print(f"Total UC: {len(lista)}")
    return 0


def _cmd_inscribir(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    sec = ds.seccion(args.codigo, args.turno, args.seccion, args.periodo)
    if sec is None:
        print("No se encontro esa seccion en la oferta. Revise codigo/turno/"
              "seccion/periodo con el comando 'oferta'.")
        return 1
    res = INS.inscribir(ds, args.cedula, sec, args.periodo, forzar=args.forzar)
    print("OK: " if res.ok else "RECHAZADO: ", res.mensaje)
    for d in res.detalle:
        print("  - " + d)
    return 0 if res.ok else 1


def _cmd_anular(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    res = INS.anular(ds, args.cedula, args.codigo, args.periodo)
    print("OK: " if res.ok else "RECHAZADO: ", res.mensaje)
    return 0 if res.ok else 1


# --- Carga de notas (planilla cifrada) y respaldos ----------------------- #
def _cmd_generar_carga(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    sec = ds.seccion(args.codigo, args.turno, args.seccion, args.periodo)
    if sec is None:
        print("No se encontro esa seccion. Revise con 'oferta'.")
        return 1
    res = CN.generar_planilla(ds, sec, destino=args.destino,
                              password_docente=args.password)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    if res.ruta:
        print(f"  Archivo: {res.ruta}")
        print("  CONTENEDOR CIFRADO CON LA CLAVE MAESTRA (capa 1): el sistema")
        print("  siempre puede reimportarlo. La clave del docente (capa 2) se")
        print("  entrega en el mensaje y queda en el archivo .llave.json.")
    return 0 if res.ok else 1


def _cmd_importar_carga(args: argparse.Namespace) -> int:
    reg = Registro()
    ds = reg.cargar(args.sede)
    res = CN.importar_planilla(ds, args.archivo, args.password, args.periodo,
                               previa=args.previa)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    if res.filas:
        print()
        print(f"{'CEDULA':<12}{'NOTA':>6}{'ANT':>6}{'ASIS':>6}  ESTADO / ESTUDIANTE")
        print("-" * 74)
        for f in res.filas:
            nota = "-" if f["nota"] is None else f"{f['nota']:.2f}"
            ant = ("-" if f["nota_anterior"] in (None, "")
                   else f"{float(f['nota_anterior']):.2f}")
            asis = "-" if f["asistencia"] is None else f"{f['asistencia']:.0f}"
            estado = "OK " if (f["encontrado"] and f["nota"] is not None) else "omite"
            print(f"{f['cedula']:<12}{nota:>6}{ant:>6}{asis:>6}  {estado:<5} {f['nombre'][:34]}")
        print("-" * 74)
        if res.previa:
            print("VISTA PREVIA: no se escribio nada. Repita el comando sin")
            print("--previa para cargar las notas.")
    return 0 if res.ok else 1


def _cmd_revision_notas(args: argparse.Namespace) -> int:
    """Muestra el estado de las notas de un corte (SOLO LECTURA)."""
    reg = Registro()
    ds = reg.cargar(args.sede)
    res = RV.revisar(
        ds, periodo=args.periodo, codigo=args.codigo,
        planilla=args.planilla, password=args.password,
    )
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    if not res.ok:
        return 1
    if res.filas:
        print()
        print(f"{'CEDULA':<12}{'UC':<20}{'NOTA DBF':>10}{'PLANILLA':>10}"
              f"{'ASIS':>6}  ESTADO / ESTUDIANTE")
        print("-" * 104)
        for f in res.filas:
            nd = "-" if f.nota_dbf is None else f"{f.nota_dbf:.2f}"
            np = "-" if f.nota_planilla is None else f"{f.nota_planilla:.2f}"
            asis = "-" if f.asistencia is None else f"{f.asistencia:.0f}"
            print(f"{f.cedula:<12}{f.codigo[:20]:<20}{nd:>10}{np:>10}{asis:>6}  "
                  f"{RV.ESTADOS.get(f.estado, f.estado):<24} {f.estudiante[:30]}")
        print("-" * 104)
    print()
    print(RV.resumen_texto(res))
    if args.csv:
        RV.exportar_csv(res, args.csv)
        print(f"\nCSV escrito: {args.csv}")
    return 0


def _cmd_lotes(args: argparse.Namespace) -> int:
    """Genera lotes de listados, constancias y promedios (SOLO LECTURA)."""
    reg = Registro()
    sedes = [s.strip() for s in (args.sede or "todas").split(",") if s.strip()]
    tipos = [t.strip().lower() for t in (args.tipos or "").split(",") if t.strip()]
    tipos = [t for t in tipos if t in LT.TIPOS]
    if not tipos:
        print("ERROR: indique --tipos notas,constancias,promedios.")
        return 1

    cedulas: set[str] = set()
    if args.cedulas:
        if not os.path.isfile(args.cedulas):
            print(f"ERROR: no existe el archivo de cedulas: {args.cedulas}")
            return 1
        cedulas = LT.leer_cedulas(args.cedulas)
        if not cedulas:
            print(f"ERROR: el archivo no contiene cedulas validas: {args.cedulas}")
            return 1

    filtro = LT.FiltroLote(
        sedes=sedes,
        periodo=(args.periodo or "").strip(),
        pnf=(args.pnf or "").strip().upper(),
        cedulas=cedulas,
        incluir_intersemestral=not args.sin_intersemestral,
    )
    res = LT.generar_lote(
        reg, filtro, tipos, args.salida,
        max_constancias_impresas=args.max_constancias,
        progreso=lambda m: print(f"  {m}"),
    )
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    if not res.ok:
        return 1
    print(f"Carpeta: {res.carpeta}")
    for ruta in res.archivos:
        print(f"  {ruta}")
    if res.advertencias:
        print("Advertencias:")
        for aviso in res.advertencias[:20]:
            print(f"  - {aviso}")
        if len(res.advertencias) > 20:
            print(f"  ... y {len(res.advertencias) - 20} mas.")
    return 0


def _cmd_respaldar(args: argparse.Namespace) -> int:
    reg = Registro()
    sede = reg.sede(args.sede)
    if sede is None:
        print(f"Sede desconocida: {args.sede}")
        return 1
    res = CN.respaldar_sede(sede, args.password, args.destino)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    if res.ruta:
        print(f"  Archivo: {res.ruta}")
    return 0 if res.ok else 1


def _cmd_restaurar(args: argparse.Namespace) -> int:
    from core.sedes import DATOS_DIR
    res = CN.restaurar_respaldo(args.zip, args.password, args.destino or DATOS_DIR)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    return 0 if res.ok else 1


# --------------------------------------------------------------------------- #
#  Multiusuario: registro temporal (tanda) de cada persona
# --------------------------------------------------------------------------- #
def _cmd_registro_crear(args: argparse.Namespace) -> int:
    """Crea una carpeta (tanda) para que una persona inscriba sin tocar la sede."""
    reg = Registro()
    sede = reg.sede(args.sede)
    if sede is None:
        print(f"Sede desconocida: {args.sede}")
        return 1
    tanda = MU.crear_tanda(sede, args.usuario, args.periodo,
                           destino=args.destino, notas=args.notas or "")
    print(f"REGISTRO TEMPORAL CREADO - {sede.nombre} - periodo {args.periodo}")
    print(f"  Usuario : {tanda.usuario}")
    print(f"  Carpeta : {tanda.ruta}")
    print("  Archivos: REGISTRO.JSON, INSCRIPCION.csv, INSCRITOS.csv, ANULADAS.csv")
    print("  Inscriba con: pnf2.py registrar-inscribir ... --registro " + tanda.ruta)
    return 0


def _cmd_registrar_inscribir(args: argparse.Namespace) -> int:
    """Inscribe dentro de la tanda (no escribe en la DATA de la sede)."""
    tanda = MU.abrir_tanda(args.registro)
    if tanda is None:
        print(f"No es un registro temporal valido: {args.registro}")
        return 1
    if tanda.estado == "aplicado":
        print("Ese registro ya fue aplicado a la sede; cree uno nuevo.")
        return 1
    reg = Registro()
    ds = reg.cargar(tanda.sede_clave)
    periodo = args.periodo or tanda.periodo
    sec = ds.seccion(args.codigo, args.turno, args.seccion, periodo)
    if sec is None:
        print("No se encontro esa seccion en la oferta. Revise con 'oferta'.")
        return 1
    # Se valida igual que en la sede, pero SIN escribir en los DBF.
    val = INS.validar(ds, args.cedula, sec, periodo)
    if not val.ok and not args.forzar:
        print("RECHAZADO:", val.mensaje)
        for d in val.detalle:
            print("  - " + d)
        return 1
    uc = ds.uc_de(sec.codigo)
    ced = str(args.cedula).strip()
    tanda.anotar_inscripcion({
        "A_ID": ced,
        "CARRERA": sec.pnf_codigo,
        "CODIGO": sec.codigo,
        "TRAYECTO": sec.trayecto,
        "TRAMO": sec.tramo,
        "TURNO": sec.turno,
        "SECCION": sec.seccion,
        "ANO": periodo,
        "CONDICION": "G",
        "TIPO": uc.tipo if uc else "",
        "UC": ds.unidades_credito(sec.codigo),
        "ESPECIAL": INS._especial(sec),
        "A_UNICA": INS._a_unica(ced, sec),
    })
    tanda.anotar_cupo(sec.ufo_clave, sec.turno, sec.seccion, periodo, +1)
    print(f"OK (anotado en la tanda): {ced} -> {sec.nombre or sec.codigo} "
          f"({sec.turno}-{sec.seccion}) periodo {periodo}")
    for d in val.detalle:
        print("  - " + d)
    print(f"  Total en esta tanda: {len(tanda.inscripciones())} inscripcion(es)")
    return 0


def _cmd_registrar_anular(args: argparse.Namespace) -> int:
    """Anota una anulacion dentro de la tanda (se aplica al fusionar)."""
    tanda = MU.abrir_tanda(args.registro)
    if tanda is None:
        print(f"No es un registro temporal valido: {args.registro}")
        return 1
    tanda.anotar_anulacion(str(args.cedula).strip(), args.codigo,
                           args.periodo or tanda.periodo)
    print(f"Anotada la anulacion de {args.cedula} / {args.codigo}.")
    return 0


def _cmd_registro_estado(args: argparse.Namespace) -> int:
    tanda = MU.abrir_tanda(args.registro)
    if tanda is None:
        print(f"No es un registro temporal valido: {args.registro}")
        return 1
    man = tanda.manifiesto()
    print(f"REGISTRO TEMPORAL - {tanda.usuario} ({tanda.sede_clave}, {tanda.periodo})")
    print(f"  Carpeta    : {tanda.ruta}")
    print(f"  Estado     : {tanda.estado}")
    print(f"  Creado     : {man.get('creado', tanda.creado)}")
    print(f"  Dispositivo: {tanda.dispositivo}")
    print(f"  Inscripciones anotadas: {len(tanda.inscripciones())}")
    print(f"  Anulaciones anotadas  : {len(tanda.anuladas())}")
    print("-" * 70)
    for f in tanda.inscripciones():
        print(f"  {f.get('A_ID',''):<14}{f.get('CODIGO',''):<20}"
              f"{f.get('TURNO','')}{f.get('SECCION',''):<4} {f.get('ANO','')}")
    return 0


def _cmd_registro_listar(args: argparse.Namespace) -> int:
    sede = Registro().sede(args.sede) if args.sede else None
    tandas = MU.listar_tandas(sede)
    print(f"REGISTROS TEMPORALES ({MU.raiz_registros()})")
    print("-" * 80)
    print(f"{'USUARIO':<20}{'SEDE':<12}{'PERIODO':>8}{'INS':>6}{'ANUL':>6}  ESTADO")
    print("-" * 80)
    for t in tandas:
        print(f"{t.usuario[:19]:<20}{t.sede_clave:<12}{t.periodo:>8}"
              f"{len(t.inscripciones()):>6}{len(t.anuladas()):>6}  {t.estado}")
        print(f"    {t.ruta}")
    print("-" * 80)
    print(f"Total: {len(tandas)}")
    return 0


def _cmd_registro_aplicar(args: argparse.Namespace) -> int:
    """Fusiona la tanda en la sede AGREGANDO (nunca reemplazando archivos)."""
    if args.zip:
        try:
            tanda = MU.extraer_paquete(args.zip, args.password)
        except Exception as e:
            print("ERROR:", e)
            return 1
    else:
        tanda = MU.abrir_tanda(args.registro)
        if tanda is None:
            print(f"No es un registro temporal valido: {args.registro}")
            return 1

    sede = Registro().sede(args.sede or tanda.sede_clave)
    if sede is None:
        print(f"Sede desconocida: {args.sede or tanda.sede_clave}")
        return 1

    ins_path = sede.archivo(f"INS{tanda.periodo}")
    if not ins_path:
        print(f"No existe INS{tanda.periodo}.DBF en {sede.nombre}.")
        return 1

    if args.previa:
        print(f"VISTA PREVIA - tanda de {tanda.usuario} -> {sede.nombre}")
        ya = 0
        for f in tanda.inscripciones():
            existe = MU._existe_inscripcion(ins_path, f.get("A_ID", ""),
                                            f.get("CODIGO", ""))
            estado = "OMITIR (ya inscrita)" if existe is not None else "AGREGAR"
            ya += 1 if existe is not None else 0
            print(f"  {f.get('A_ID',''):<14}{f.get('CODIGO',''):<20}{estado}")
        print(f"\nSe agregarian {len(tanda.inscripciones()) - ya}, "
              f"se omitirian {ya}. No se escribio nada.")
        return 0

    res = MU.aplicar_tanda(sede, tanda)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for d in res.detalle:
        print("  - " + d)
    return 0 if res.ok else 1


# --------------------------------------------------------------------------- #
#  Alta de alumnos e inscripcion masiva
# --------------------------------------------------------------------------- #
def _pedir_password(confirmar: bool = False) -> str:
    """Pide una contrasena por teclado (nunca por linea de comandos)."""
    import getpass
    clave = getpass.getpass("Clave: ")
    if confirmar:
        otra = getpass.getpass("Repita la clave: ")
        if clave != otra:
            raise ValueError("Las claves no coinciden.")
    return clave


def _cmd_alumno_alta(args: argparse.Namespace) -> int:
    from core import alumnos as AL
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    datos = {
        "cedula": args.cedula,
        "nombres": args.nombres,
        "apellidos": args.apellidos,
        "sexo": args.sexo,
        "fecha_nacimiento": args.fecha_nacimiento,
        "fecha_ingreso": args.fecha_ingreso,
        "telefono1": args.telefono1,
        "telefono2": args.telefono2,
        "estado_civil": args.estado_civil,
        "nacionalidad": args.nacionalidad,
        "estado_residencia": args.estado,
        "municipio": args.municipio,
        "direccion": args.direccion,
        "lugar_nacimiento": args.lugar_nacimiento,
        "pnf_codigo": args.pnf,
        "turno": args.turno,
    }
    res = AL.alta_alumno(ds, datos, previa=args.previa,
                         crear_cc=not args.sin_cc)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for d in res.detalle:
        print("  - " + d)
    if res.respaldo:
        print(f"  Respaldo: {res.respaldo}")
    if res.ok and args.previa:
        print("\nVuelva a ejecutar sin --previa para escribir en los DBF.")
    return 0 if res.ok else 1


def _cmd_alumno_actualizar(args: argparse.Namespace) -> int:
    from core import alumnos as AL
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    cambios: dict = {}
    for par in args.campo or []:
        if "=" not in par:
            print(f"Formato invalido en --campo: {par!r} (use CAMPO=VALOR)")
            return 1
        clave, valor = par.split("=", 1)
        cambios[clave.strip()] = valor.strip()
    for nombre in ("nombres", "apellidos", "telefono1", "direccion",
                   "municipio", "estado_residencia", "lugar_nacimiento"):
        valor = getattr(args, nombre, None)
        if valor is not None:
            cambios[nombre] = valor
    if not cambios:
        print("Indique al menos un --campo CAMPO=VALOR.")
        return 1
    res = AL.actualizar_alumno(ds, args.cedula, cambios, previa=args.previa)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for d in res.detalle:
        print("  - " + d)
    return 0 if res.ok else 1


def _cmd_inscribir_masivo(args: argparse.Namespace) -> int:
    from core import alumnos as AL
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    if not os.path.isfile(args.archivo):
        print(f"No existe el archivo: {args.archivo}")
        return 1
    filas = AL._leer_filas_inscripcion(args.archivo)
    if not filas:
        print("El archivo no tiene filas con cedula y codigo.")
        return 1
    resultados = AL.inscribir_masivo(ds, args.periodo or "", filas,
                                     forzar=args.forzar, previa=args.previa)
    print(f"INSCRIPCION MASIVA - {ds.sede.nombre}")
    print(f"  Archivo: {args.archivo}")
    print(f"  Filas  : {len(resultados)}")
    print("-" * 84)
    ok = 0
    for r in resultados:
        if r.ok:
            ok += 1
            print(f"  OK      {r.cedula:<12}{r.codigo}")
        else:
            print(f"  ERROR   {r.cedula:<12}{r.codigo}  {r.mensaje}")
        for d in r.detalle:
            print(f"          {d}")
    print("-" * 84)
    print(f"Correctas: {ok} de {len(resultados)}")
    if args.previa:
        print("VISTA PREVIA: no se escribio nada. Quite --previa para aplicar.")
    return 0 if ok == len(resultados) else 1


def _cmd_plantilla_inscripcion(args: argparse.Namespace) -> int:
    from core import alumnos as AL
    destino = args.destino or "plantilla_inscripcion.csv"
    AL.plantilla_inscripcion(destino)
    print(f"Plantilla escrita en: {destino}")
    print("Columnas: cedula, codigo, turno, seccion")
    print("Si inscribe varios periodos, agregue una columna 'periodo'.")
    return 0


# --------------------------------------------------------------------------- #
#  Asignacion de docentes y sobre cifrado
# --------------------------------------------------------------------------- #
def _parsear_seccion(texto: str) -> tuple[str, str, str]:
    """Acepta 'CODIGO:TURNO:SECCION' o 'CODIGO/TURNO/SECCION'."""
    limpio = texto.strip()
    for sep in (":", "/"):
        if sep in limpio:
            partes = [p.strip() for p in limpio.split(sep)]
            if len(partes) >= 3:
                return partes[0], partes[1].upper(), partes[2].upper()
    raise ValueError(f"Seccion invalida: {texto!r} "
                     "(use CODIGO:TURNO:SECCION)")


def _cmd_docente_asignar(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    secciones = []
    for texto in args.seccion or []:
        try:
            codigo, turno, seccion = _parsear_seccion(texto)
        except ValueError as e:
            print(e)
            return 1
        sec = ds.seccion(codigo, turno, seccion, args.periodo)
        if sec is None:
            print(f"No existe la seccion {codigo} {turno}-{seccion} "
                  f"en el periodo {args.periodo} de {ds.sede.nombre}.")
            return 1
        secciones.append(sec)
    if not secciones:
        print("Indique al menos una --seccion CODIGO:TURNO:SECCION.")
        return 1
    docente = {
        "id": args.docente_id,
        "nombre": args.docente_nombre,
        "correo": args.correo,
        "telefono": args.telefono,
        "abreviacion": args.abreviacion,
    }
    res = CD.asignar_docente(ds, docente, secciones, args.periodo,
                             previa=args.previa, destino=args.destino)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    detalle = (res.datos or {}).get("detalle", []) if res.datos else []
    for d in detalle:
        print("  - " + d)
    if res.ruta:
        print(f"  Sobre listo para enviar: {res.ruta}")
        print("  Enviele ese archivo al docente por correo.")
    elif res.ok and args.previa:
        print("VISTA PREVIA: no se escribio el DBF ni se emitio el sobre.")
    return 0 if res.ok else 1


def _cmd_docente_secciones(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    secs = CD.secciones_de_docente(ds, args.docente, args.periodo)
    if not secs:
        print(f"El docente {args.docente} no tiene secciones asignadas"
              + (f" en {args.periodo}" if args.periodo else "") + ".")
        return 1
    print(f"SECCIONES DEL DOCENTE {args.docente} - {ds.sede.nombre}")
    print("-" * 96)
    print(f"{'PERIODO':<8}{'CODIGO':<14}{'TUR':>4}{'SEC':>4}{'CUPO':>6}"
          f"{'INSC':>6}  UC")
    print("-" * 96)
    for s in secs:
        print(f"{s.periodo:<8}{s.codigo:<14}{s.turno:>4}{s.seccion:>4}"
              f"{s.cupo:>6}{s.inscritos:>6}  {s.nombre[:36]}")
    print("-" * 96)
    print(f"Total: {len(secs)} seccion(es)")
    return 0


def _cmd_carga_docente_claves(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    if not CD.CRYPTO_DISPONIBLE:
        print("Falta la libreria 'cryptography'. Instalela con:")
        print("    python -m pip install cryptography")
        return 1
    uni = CD.Universidad(llaves_dir=args.llaves)
    uni.asegurar()
    pub = CD.serialization.load_pem_public_key(uni.clave_publica_firma_pem())
    huella = CD._huella(pub.public_bytes(
        CD.serialization.Encoding.Raw, CD.serialization.PublicFormat.Raw))
    print("LLAVES INSTITUCIONALES")
    print(f"  Carpeta        : {uni.dir}")
    print(f"  RSA privada    : {uni.ruta_privada}")
    print(f"  RSA publica    : {uni.ruta_publica}")
    print(f"  Firma privada  : {uni.ruta_firma_privada}")
    print(f"  Firma publica  : {uni.ruta_firma_publica}")
    print(f"  Huella de firma: {huella}")
    print()
    print("GUARDE la llave privada SOLO en el equipo institucional.")
    print("Si define la variable PNFPY_CLAVE_UC, las llaves se guardan cifradas.")
    return 0


def _cmd_carga_docente_ver(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    try:
        resumen = CD.resumen_sobre(args.archivo)
    except Exception as e:
        print(f"No se pudo leer el sobre: {e}")
        return 1
    print("SOBRE DE CARGA DOCENTE (datos publicos, sin clave)")
    print(f"  Id        : {resumen['id']}")
    print(f"  Creado    : {resumen['creado']}")
    print(f"  Estado    : {resumen['estado']}")
    print(f"  Sede      : {resumen['sede']}")
    print(f"  Periodo   : {resumen['periodo']}")
    print(f"  Docente   : {resumen['docente']}")
    print(f"  Secciones : {resumen['secciones']}")
    print(f"  Abierto por el docente : {'si' if resumen['abierto_por_docente'] else 'no'}")
    print(f"  Firmado por el docente : {'si' if resumen['firmado_por_docente'] else 'no'}")
    return 0


def _cmd_carga_docente_abrir(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    if not CD.CRYPTO_DISPONIBLE:
        print("Falta la libreria 'cryptography'. Instalela con:")
        print("    python -m pip install cryptography")
        return 1
    try:
        password = args.password or _pedir_password(
            confirmar=_es_primera_apertura(args.archivo))
    except (ValueError, EOFError) as e:
        print(f"ERROR: {e}")
        return 1
    if args.nueva_clave == "":
        try:
            args.nueva_clave = _pedir_password(confirmar=True)
        except (ValueError, EOFError) as e:
            print(f"ERROR: {e}")
            return 1
    confirmar = None
    if args.confirmar:
        confirmar = True
    elif args.no_confirmar:
        confirmar = False
    respuesta = {}
    if args.respuesta:
        for par in args.respuesta:
            if "=" not in par:
                print(f"Formato invalido en --respuesta: {par!r} (CLAVE=VALOR)")
                return 1
            k, v = par.split("=", 1)
            respuesta[k.strip()] = v.strip()
    res = CD.abrir_carga(args.archivo, password,
                         nueva_clave=args.nueva_clave,
                         confirmar=confirmar, notas=args.notas,
                         respuesta=respuesta or None,
                         solo_lectura=args.solo_lectura,
                         guardar_como=args.guardar_como,
                         forzar=args.forzar)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for a in res.avisos:
        print("  AVISO: " + a)
    if res.datos:
        _imprimir_datos_carga(res.datos)
    if res.escrito and res.ruta:
        print(f"\nArchivo guardado: {res.ruta}")
        print("Devuelvalo por correo a la universidad.")
    return 0 if res.ok else 1


def _cmd_carga_docente_leer(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    if not CD.CRYPTO_DISPONIBLE:
        print("Falta la libreria 'cryptography'. Instalela con:")
        print("    python -m pip install cryptography")
        return 1
    try:
        password = args.password or _pedir_password()
    except (ValueError, EOFError) as e:
        print(f"ERROR: {e}")
        return 1
    res = CD.leer_carga_docente(args.archivo, password)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for a in res.avisos:
        print("  AVISO: " + a)
    if res.datos:
        _imprimir_datos_carga(res.datos)
    return 0 if res.ok else 1


def _cmd_carga_docente_leer_uc(args: argparse.Namespace) -> int:
    """Lectura institucional: NO necesita la clave del docente."""
    from core import carga_docente as CD
    if not CD.CRYPTO_DISPONIBLE:
        print("Falta la libreria 'cryptography'. Instalela con:")
        print("    python -m pip install cryptography")
        return 1
    try:
        res = CD.Universidad(llaves_dir=args.llaves).leer(args.archivo)
    except Exception as e:
        print(f"ERROR: {e}")
        return 1
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for a in res.avisos:
        print("  AVISO: " + a)
    if res.datos:
        _imprimir_datos_carga(res.datos)
    return 0 if res.ok else 1


def _cmd_carga_docente_importar(args: argparse.Namespace) -> int:
    from core import carga_docente as CD
    reg = Registro()
    try:
        ds = reg.cargar(args.sede)
    except KeyError:
        print(f"Sede desconocida: {args.sede}")
        return 1
    try:
        lectura = CD.Universidad(llaves_dir=args.llaves).leer(args.archivo)
    except Exception as e:
        print(f"ERROR al leer el sobre: {e}")
        return 1
    if not lectura.ok:
        print("ERROR:", lectura.mensaje)
        for a in lectura.avisos:
            print("  AVISO: " + a)
        return 1
    res = CD.importar_carga(ds, lectura, previa=not args.aplicar)
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for a in res.avisos:
        print("  AVISO: " + a)
    print("-" * 92)
    print(f"{'CODIGO':<16}{'TUR':>4}{'SEC':>4}  {'ESTADO':<12} DOCENTE ANTERIOR -> NUEVO")
    print("-" * 92)
    for f in res.filas:
        print(f"{f.codigo:<16}{f.turno:>4}{f.seccion:>4}  {f.estado:<12} "
              f"{(f.nombre_anterior or 'sin docente')[:28]} -> "
              f"{f.nombre_nuevo[:28]}")
    for r in res.respaldos:
        print(f"  Respaldo: {r}")
    if not args.aplicar:
        print("\nVISTA PREVIA: no se escribio nada. Use --aplicar para cargar.")
    return 0 if res.ok else 1


def _es_primera_apertura(ruta: str) -> bool:
    from core import carga_docente as CD
    try:
        return CD.leer_sobre(ruta).get("llave_docente") is None
    except Exception:
        return False


def _imprimir_datos_carga(datos: dict) -> None:
    asignacion = datos.get("asignacion") or {}
    sede = (asignacion.get("sede") or {}).get("nombre", "")
    docente = asignacion.get("docente") or {}
    print("-" * 92)
    print(f"ASIGNACION: {sede} - periodo {asignacion.get('periodo', '')}")
    print(f"Docente   : {docente.get('nombre', '')} (C.I. {docente.get('id', '')})")
    if docente.get("correo"):
        print(f"Correo    : {docente.get('correo')}")
    print(f"{'CODIGO':<16}{'T':>3}{'TUR':>4}{'SEC':>4}{'INSC':>6}  UC")
    for s in asignacion.get("secciones") or []:
        print(f"{s.get('codigo', ''):<16}{s.get('trayecto', ''):>3}"
              f"{s.get('turno', ''):>4}{s.get('seccion', ''):>4}"
              f"{s.get('inscritos', 0):>6}  {s.get('nombre', '')[:34]}")
    respuesta = datos.get("respuesta") or {}
    print(f"Confirmado: {'si' if respuesta.get('confirmado') else 'no'}")
    if respuesta.get("contacto"):
        print(f"Contacto  : {respuesta['contacto']}")
    if datos.get("notas"):
        print(f"Notas     : {datos['notas']}")


# --------------------------------------------------------------------------- #
#  Pensumes (PNF.DBF) y unidades curriculares (UFO.DBF)
# --------------------------------------------------------------------------- #
def _campos_cli(pares: list[str] | None) -> dict:
    """Convierte una lista de 'CAMPO=VALOR' en diccionario."""
    out: dict = {}
    for par in pares or []:
        if "=" not in par:
            raise ValueError(f"Formato invalido en --campo: {par!r} (use CAMPO=VALOR)")
        clave, valor = par.split("=", 1)
        out[clave.strip()] = valor.strip()
    if not out:
        raise ValueError("Indique al menos un --campo CAMPO=VALOR.")
    return out


def _imprimir_resultado_pensum(res) -> None:
    print("OK:" if res.ok else "ERROR:", res.mensaje)
    for d in res.detalle:
        print("  - " + d)
    if res.respaldo:
        print(f"  Respaldo: {res.respaldo}")


def _cmd_pensum_listar(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    filas = PE.listar_pensums(ds)
    print(f"PENSUMES (planes de estudio) - {ds.sede.nombre}")
    print("-" * 100)
    print(f"{'CODIGO':<10}{'NOMBRE':<52}{'UC_TSU':>8}{'UC_ING':>8}{'UCS':>6}")
    print("-" * 100)
    for f in filas:
        nombre = str(f.get("PNF_NOMBRE") or "")[:50]
        print(f"{str(f.get('PNF_CODIGO') or ''):<10}{nombre:<52}"
              f"{f.get('UC_TSU') or 0:>8}{f.get('UC_ING') or 0:>8}"
              f"{len(PE.listar_ucs(ds, f.get('PNF_CODIGO'))):>6}")
    print("-" * 100)
    print(f"Total: {len(filas)} pensum(es)")
    return 0


def _cmd_pensum_alta(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    datos = {
        "codigo": args.codigo,
        "nombre": args.nombre,
        "abreviacion": args.abreviacion,
        "cargo": args.cargo,
        "uc_ing": args.uc_ing,
        "uc_tsu": args.uc_tsu,
        "titulo_tsu": args.titulo_tsu,
        "titulo_ing": args.titulo_ing,
        "estado": args.estado,
    }
    res = PE.alta_pensum(ds, datos, previa=args.previa)
    _imprimir_resultado_pensum(res)
    if res.ok and args.previa:
        print("\nQuite --previa para escribir en PNF.DBF.")
        print("Luego agregue sus UCs con 'uc-alta --pnf %s ...'." % args.codigo.upper())
    return 0 if res.ok else 1


def _cmd_pensum_actualizar(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    try:
        cambios = _campos_cli(args.campo)
    except ValueError as e:
        print(f"ERROR: {e}")
        return 1
    res = PE.actualizar_pensum(ds, args.codigo, cambios, previa=args.previa)
    _imprimir_resultado_pensum(res)
    return 0 if res.ok else 1


def _cmd_pensum_ucs(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    filas = PE.listar_ucs(ds, args.pnf)
    titulo = f"UNIDADES CURRICULARES - {ds.sede.nombre}"
    if args.pnf:
        titulo += f" - PNF {args.pnf.upper()}"
    print(titulo)
    print("-" * 110)
    print(f"{'CODIGO':<22}{'TR':>3}{'TRAM':>5}{'UC':>4}{'HTA':>5}{'HTI':>5}"
          f"{'HTT':>5}{'TIPO':>6}  NOMBRE")
    print("-" * 110)
    for f in filas:
        print(f"{str(f.get('CODIGO') or ''):<22}"
              f"{str(f.get('TRAYECTO') or ''):>3}"
              f"{str(f.get('TRAMO') or ''):>5}"
              f"{f.get('UC') or 0:>4}{f.get('HTA') or 0:>5}"
              f"{f.get('HTI') or 0:>5}{f.get('HTT') or 0:>5}"
              f"{str(f.get('TIPO') or ''):>6}  {str(f.get('UFO_NOMBRE') or '')[:50]}")
    print("-" * 110)
    print(f"Total: {len(filas)} UC(s)")
    return 0


def _cmd_uc_alta(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    datos = {
        "pnf_codigo": args.pnf,
        "codigo": args.codigo,
        "nombre": args.nombre,
        "trayecto": args.trayecto,
        "trayecto_letra": args.trayecto_letra,
        "tramo": args.tramo,
        "hta": args.hta,
        "hti": args.hti,
        "htt": args.htt,
        "semanas": args.semanas,
        "uc": args.uc,
        "tipo": args.tipo,
        "habilitada": args.habilitada,
        "preladora": args.preladora,
        "socio": args.socio,
        "per": args.per,
        "trama_carga": args.trama_carga,
        "hmg_clave": args.hmg_clave,
    }
    res = PE.alta_uc(ds, datos, previa=args.previa)
    _imprimir_resultado_pensum(res)
    if res.ok and args.previa:
        print("\nQuite --previa para escribir en UFO.DBF.")
    return 0 if res.ok else 1


def _cmd_uc_actualizar(args: argparse.Namespace) -> int:
    from core import pensum as PE
    reg = Registro()
    ds = reg.cargar(args.sede)
    try:
        cambios = _campos_cli(args.campo)
    except ValueError as e:
        print(f"ERROR: {e}")
        return 1
    res = PE.actualizar_uc(ds, args.pnf, args.codigo, cambios,
                           previa=args.previa)
    _imprimir_resultado_pensum(res)
    return 0 if res.ok else 1


# --------------------------------------------------------------------------- #
#  GUI (selector de sede)
# --------------------------------------------------------------------------- #
def _gui() -> int:
    try:
        from gui import main as gui_main
    except ImportError as e:
        print(f"No se pudo abrir la GUI ({e}). Use los comandos CLI.")
        return 1
    return gui_main()


# --------------------------------------------------------------------------- #
#  Parser
# --------------------------------------------------------------------------- #
def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="pnf",
        description="Sistema academico UPTJFR (Python, multi-sede).",
    )
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("sedes", help="Lista las sedes detectadas.")
    sp.set_defaults(func=_cmd_sedes)

    sp = sub.add_parser("entorno", help="Muestra como se detectan los datos.")
    sp.set_defaults(func=_cmd_entorno)

    sp = sub.add_parser("exportar",
                        help="Copia los DBF de una sede y los comprime en .zip.")
    sp.add_argument("--sede", default="todas",
                    help="Sede a exportar (por defecto: todas).")
    sp.add_argument("--destino", default=None,
                    help="Carpeta de destino (por defecto: pnfPY\\exportaciones).")
    sp.set_defaults(func=_cmd_exportar)

    sp = sub.add_parser("instalar", help="Instala un .zip de sede recibido.")
    sp.add_argument("zip")
    sp.add_argument("--sedes", default=None,
                    help="Carpeta de sedes donde instalar (por defecto: pnfPY\\datos).")
    sp.set_defaults(func=_cmd_instalar)

    # --- Inscripcion ----------------------------------------------------- #
    sp = sub.add_parser("oferta", help="Muestra la oferta academica de un periodo.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", required=True)
    sp.add_argument("--trayecto", default=None)
    sp.add_argument("--pnf", default=None)
    sp.set_defaults(func=_cmd_oferta)

    sp = sub.add_parser("inscritos", help="Estudiantes inscritos en una UC.")
    sp.add_argument("codigo")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", default=None)
    sp.set_defaults(func=_cmd_inscritos)

    sp = sub.add_parser("inscripcion", help="Inscripciones de un estudiante.")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", default=None)
    sp.set_defaults(func=_cmd_inscripcion)

    sp = sub.add_parser("inscribir", help="Inscribe a un estudiante en una seccion.")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--turno", required=True)
    sp.add_argument("--seccion", required=True)
    sp.add_argument("--periodo", required=True)
    sp.add_argument("--forzar", action="store_true",
                    help="Inscribe aunque la validacion avise.")
    sp.set_defaults(func=_cmd_inscribir)

    sp = sub.add_parser("anular", help="Anula una inscripcion (si no tiene nota).")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--periodo", required=True)
    sp.set_defaults(func=_cmd_anular)

    # --- Alta de alumnos / inscripcion masiva ----------------------------- #
    sp = sub.add_parser("alumno-alta",
                        help="Da de alta un alumno en ALM (y CC) de una sede.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--cedula", required=True)
    sp.add_argument("--nombres", required=True)
    sp.add_argument("--apellidos", required=True)
    sp.add_argument("--sexo", required=True, choices=["M", "F", "m", "f"],
                    help="M = masculino, F = femenino.")
    sp.add_argument("--fecha-nacimiento", default=None,
                    help="AAAA-MM-DD (o DD/MM/AAAA).")
    sp.add_argument("--fecha-ingreso", default=None,
                    help="AAAA-MM-DD (por defecto: hoy).")
    sp.add_argument("--telefono1", default=None)
    sp.add_argument("--telefono2", default=None)
    sp.add_argument("--estado-civil", default=None)
    sp.add_argument("--nacionalidad", default=None)
    sp.add_argument("--estado", default=None, help="Estado de residencia.")
    sp.add_argument("--municipio", default=None)
    sp.add_argument("--direccion", default=None)
    sp.add_argument("--lugar-nacimiento", default=None)
    sp.add_argument("--pnf", default=None, help="Codigo del PNF (para CC.DBF).")
    sp.add_argument("--turno", default=None, help="D / F / N (para CC.DBF).")
    sp.add_argument("--sin-cc", action="store_true",
                    help="No crear la fila en CC.DBF (solo ALM).")
    sp.add_argument("--previa", action="store_true",
                    help="Valida y muestra lo que haria SIN escribir.")
    sp.set_defaults(func=_cmd_alumno_alta)

    sp = sub.add_parser("alumno-actualizar",
                        help="Corrige campos de la ficha de un alumno.")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--campo", action="append", metavar="CAMPO=VALOR",
                    help="Campo a corregir (repetible).")
    sp.add_argument("--nombres", default=None)
    sp.add_argument("--apellidos", default=None)
    sp.add_argument("--telefono1", default=None)
    sp.add_argument("--direccion", default=None)
    sp.add_argument("--municipio", default=None)
    sp.add_argument("--estado-residencia", dest="estado_residencia", default=None)
    sp.add_argument("--lugar-nacimiento", dest="lugar_nacimiento", default=None)
    sp.add_argument("--previa", action="store_true",
                    help="Muestra los cambios SIN escribir.")
    sp.set_defaults(func=_cmd_alumno_actualizar)

    sp = sub.add_parser("inscribir-masivo",
                        help="Inscribe un lote desde un CSV (cedula,codigo,...).")
    sp.add_argument("archivo")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", default=None,
                    help="Periodo por defecto si el CSV no trae columna 'periodo'.")
    sp.add_argument("--forzar", action="store_true",
                    help="Inscribe aunque la validacion avise.")
    sp.add_argument("--previa", action="store_true",
                    help="Valida el lote SIN escribir nada.")
    sp.set_defaults(func=_cmd_inscribir_masivo)

    sp = sub.add_parser("plantilla-inscripcion",
                        help="Escribe una plantilla CSV para inscribir en lote.")
    sp.add_argument("--destino", default=None)
    sp.set_defaults(func=_cmd_plantilla_inscripcion)

    # --- Docentes: asignacion y sobre cifrado ----------------------------- #
    sp = sub.add_parser("docente-asignar",
                        help="Asigna secciones a un docente y emite el sobre.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", required=True)
    sp.add_argument("--docente-id", dest="docente_id", required=True)
    sp.add_argument("--docente-nombre", dest="docente_nombre", required=True)
    sp.add_argument("--correo", default=None)
    sp.add_argument("--telefono", default=None)
    sp.add_argument("--abreviacion", default=None)
    sp.add_argument("--seccion", action="append", metavar="CODIGO:TURNO:SECCION",
                    help="Seccion a asignar (repetible).")
    sp.add_argument("--destino", default=None,
                    help="Ruta del sobre .pnfcarga a generar.")
    sp.add_argument("--previa", action="store_true",
                    help="Muestra la asignacion SIN escribir ni emitir.")
    sp.set_defaults(func=_cmd_docente_asignar)

    sp = sub.add_parser("docente-secciones",
                        help="Secciones ya asignadas a un docente.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--docente", required=True, help="Cedula del docente.")
    sp.add_argument("--periodo", default=None)
    sp.set_defaults(func=_cmd_docente_secciones)

    sp = sub.add_parser("carga-docente-claves",
                        help="Genera/verifica las llaves institucionales.")
    sp.add_argument("--llaves", default=None,
                    help="Carpeta de llaves (por defecto: pnfPY\\datos_institucionales\\llaves).")
    sp.set_defaults(func=_cmd_carga_docente_claves)

    sp = sub.add_parser("carga-docente-ver",
                        help="Datos publicos del sobre (sin ninguna clave).")
    sp.add_argument("archivo")
    sp.set_defaults(func=_cmd_carga_docente_ver)

    sp = sub.add_parser("carga-docente-abrir",
                        help="Abre/edita el sobre como DOCENTE (con su clave).")
    sp.add_argument("archivo")
    sp.add_argument("--password", default=None,
                    help="Clave del docente. Si se omite, se pide por teclado.")
    sp.add_argument("--nueva-clave", dest="nueva_clave", nargs="?", const="",
                    default=None, metavar="CLAVE",
                    help="Cambia la clave (sin valor, la pide por teclado).")
    sp.add_argument("--confirmar", action="store_true",
                    help="Marca la asignacion como confirmada.")
    sp.add_argument("--no-confirmar", dest="no_confirmar", action="store_true",
                    help="Marca la asignacion como NO confirmada.")
    sp.add_argument("--notas", default=None)
    sp.add_argument("--respuesta", action="append", metavar="CLAVE=VALOR",
                    help="Dato de respuesta (repetible).")
    sp.add_argument("--solo-lectura", dest="solo_lectura", action="store_true",
                    help="Solo muestra el contenido, sin reescribir el archivo.")
    sp.add_argument("--guardar-como", dest="guardar_como", default=None)
    sp.add_argument("--forzar", action="store_true",
                    help="Acepta un cambio de identidad del docente.")
    sp.set_defaults(func=_cmd_carga_docente_abrir)

    sp = sub.add_parser("carga-docente-leer",
                        help="Lee el sobre como DOCENTE (con su clave).")
    sp.add_argument("archivo")
    sp.add_argument("--password", default=None)
    sp.set_defaults(func=_cmd_carga_docente_leer)

    sp = sub.add_parser("carga-docente-leer-uc",
                        help="Lee el sobre como UNIVERSIDAD (sin clave docente).")
    sp.add_argument("archivo")
    sp.add_argument("--llaves", default=None)
    sp.set_defaults(func=_cmd_carga_docente_leer_uc)

    sp = sub.add_parser("carga-docente-importar",
                        help="Carga el sobre en SEA/DCT (universidad).")
    sp.add_argument("archivo")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--llaves", default=None)
    sp.add_argument("--aplicar", action="store_true",
                    help="Escribe en los DBF (si se omite, solo vista previa).")
    sp.set_defaults(func=_cmd_carga_docente_importar)

    # --- Pensumes y unidades curriculares -------------------------------- #
    sp = sub.add_parser("pensum-listar",
                        help="Lista los planes de estudio (PNF.DBF).")
    sp.add_argument("--sede", required=True)
    sp.set_defaults(func=_cmd_pensum_listar)

    sp = sub.add_parser("pensum-alta",
                        help="Da de alta un plan de estudio en PNF.DBF.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--codigo", required=True, help="Codigo del PNF (3 a 8 caracteres).")
    sp.add_argument("--nombre", required=True)
    sp.add_argument("--abreviacion", default=None)
    sp.add_argument("--cargo", default=None)
    sp.add_argument("--uc-ing", dest="uc_ing", default=None,
                    help="Creditos requeridos para ingresso.")
    sp.add_argument("--uc-tsu", dest="uc_tsu", default=None,
                    help="Creditos requeridos para TSU.")
    sp.add_argument("--titulo-tsu", dest="titulo_tsu", default=None)
    sp.add_argument("--titulo-ing", dest="titulo_ing", default=None)
    sp.add_argument("--estado", nargs="?", const="1", default=None,
                    help="1/0, si/no (por defecto 0, como el legado).")
    sp.add_argument("--previa", action="store_true",
                    help="Valida y muestra SIN escribir.")
    sp.set_defaults(func=_cmd_pensum_alta)

    sp = sub.add_parser("pensum-actualizar",
                        help="Corrige campos de un plan (el codigo es fijo).")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--campo", action="append", metavar="CAMPO=VALOR",
                    help="Repetible: nombre, abreviacion, uc_ing, uc_tsu, "
                         "titulo_tsu, titulo_ing, estado.")
    sp.add_argument("--previa", action="store_true")
    sp.set_defaults(func=_cmd_pensum_actualizar)

    sp = sub.add_parser("pensum-ucs",
                        help="Lista las UCs de UFO.DBF (todas o de un PNF).")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--pnf", default=None)
    sp.set_defaults(func=_cmd_pensum_ucs)

    sp = sub.add_parser("uc-alta",
                        help="Da de alta una unidad curricular en UFO.DBF.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--pnf", required=True, help="Codigo del pensum al que pertenece.")
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--nombre", required=True)
    sp.add_argument("--trayecto", default="0", help="0,1,2,3,4,5 o 9.")
    sp.add_argument("--trayecto-letra", dest="trayecto_letra", default=None,
                    help="Se deriva de --trayecto si se omite.")
    sp.add_argument("--tramo", default="1")
    sp.add_argument("--hta", default="0", help="Horas teoricas.")
    sp.add_argument("--hti", default="0", help="Horas practicas.")
    sp.add_argument("--htt", default="0", help="Horas totales.")
    sp.add_argument("--semanas", default="36")
    sp.add_argument("--uc", default="3", help="Unidades de credito.")
    sp.add_argument("--tipo", default="C", help="C, P, A o T.")
    sp.add_argument("--habilitada", nargs="?", const="1", default=None)
    sp.add_argument("--preladora", nargs="?", const="1", default=None)
    sp.add_argument("--socio", nargs="?", const="1", default=None)
    sp.add_argument("--per", nargs="?", const="1", default=None)
    sp.add_argument("--trama-carga", dest="trama_carga", default="3")
    sp.add_argument("--hmg-clave", dest="hmg_clave", default=None)
    sp.add_argument("--previa", action="store_true",
                    help="Valida y muestra SIN escribir.")
    sp.set_defaults(func=_cmd_uc_alta)

    sp = sub.add_parser("uc-actualizar",
                        help="Corrige una UC (codigo y PNF son fijos).")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--pnf", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--campo", action="append", metavar="CAMPO=VALOR",
                    help="Repetible: nombre, trayecto, tramo, hta, hti, htt, "
                         "semanas, uc, tipo, habilitada, preladora, socio, per, "
                         "trama_carga, hmg_clave.")
    sp.add_argument("--previa", action="store_true")
    sp.set_defaults(func=_cmd_uc_actualizar)

    # --- Carga de notas / respaldos -------------------------------------- #
    sp = sub.add_parser("generar-carga",
                        help="Genera planilla .xlsx cifrada para un docente/UC.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--turno", required=True)
    sp.add_argument("--seccion", required=True)
    sp.add_argument("--periodo", required=True)
    sp.add_argument("--password", default=None,
                    help="(Opcional) Contraseña a aplicar. Si se omite, se usa "
                         "la CLAVE MAESTRA de la sede, que el sistema conoce.")
    sp.add_argument("--destino", default=None)
    sp.set_defaults(func=_cmd_generar_carga)

    sp = sub.add_parser("importar-carga",
                        help="Importa una planilla llenada y graba las notas.")
    sp.add_argument("archivo")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--password", default=None,
                    help="(Opcional) Contraseña que puso el docente. Si no se "
                         "indica, se intenta con la clave maestra.")
    sp.add_argument("--periodo", default=None)
    sp.add_argument("--previa", action="store_true",
                    help="Muestra las notas que se cargaran SIN escribir nada.")
    sp.set_defaults(func=_cmd_importar_carga)

    sp = sub.add_parser("revision-notas",
                        help="Revisa notas del INS vs. una planilla (SOLO LECTURA).")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--periodo", default=None,
                    help="Periodo a revisar (ej. 2025, 2025P). Por defecto el ultimo.")
    sp.add_argument("--codigo", default=None,
                    help="Codigo de UC a filtrar (opcional).")
    sp.add_argument("--planilla", default=None,
                    help="Planilla .xlsx cifrada del docente (opcional).")
    sp.add_argument("--password", default=None,
                    help="Clave de la planilla si el sistema no puede abrirla.")
    sp.add_argument("--csv", default=None,
                    help="Escribe la revision en este CSV (opcional).")
    sp.set_defaults(func=_cmd_revision_notas)

    sp = sub.add_parser(
        "lotes",
        help="Genera lotes de notas, constancias y promedios (Excel + CSV).")
    sp.add_argument("--sede", default="todas",
                    help="todas o una lista separada por comas (barinas,...).")
    sp.add_argument("--tipos", default="notas,constancias,promedios",
                    help="notas,constancias,promedios (separados por coma).")
    sp.add_argument("--periodo", default=None,
                    help="Periodo del listado de notas (ej. 2025). Por defecto "
                         "el ultimo de cada sede; use 'todos' para todos.")
    sp.add_argument("--pnf", default=None,
                    help="Codigo de PNF a filtrar (opcional).")
    sp.add_argument("--cedulas", default=None,
                    help="CSV/TXT con cedulas (una por linea o columna CEDULA).")
    sp.add_argument("--salida", default=None,
                    help="Carpeta de salida. Por defecto pnfPY/reportes/<fecha>.")
    sp.add_argument("--max-constancias", type=int, default=300,
                    help="Maximo de constancias imprimibles por libro "
                         "(default 300).")
    sp.add_argument("--sin-intersemestral", action="store_true",
                    help="No incluir INS####I.DBF en el historial.")
    sp.set_defaults(func=_cmd_lotes)

    sp = sub.add_parser("respaldar",
                        help="Genera un .zip cifrado (AES) con los DBF de una sede.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--password", required=True)
    sp.add_argument("--destino", default=None)
    sp.set_defaults(func=_cmd_respaldar)

    sp = sub.add_parser("restaurar",
                        help="Restaura un respaldo cifrado dentro de las sedes.")
    sp.add_argument("zip")
    sp.add_argument("--password", required=True)
    sp.add_argument("--destino", default=None)
    sp.set_defaults(func=_cmd_restaurar)

    sp = sub.add_parser("estado", help="Resumen de una sede.")
    sp.add_argument("--sede", required=True)
    sp.set_defaults(func=_cmd_estado)

    # --- Multiusuario: registro temporal --------------------------------- #
    sp = sub.add_parser("registro-crear",
                        help="Crea un registro temporal (tanda) para un usuario.")
    sp.add_argument("--sede", required=True)
    sp.add_argument("--usuario", required=True)
    sp.add_argument("--periodo", required=True)
    sp.add_argument("--destino", default=None)
    sp.add_argument("--notas", default=None)
    sp.set_defaults(func=_cmd_registro_crear)

    sp = sub.add_parser("registrar-inscribir",
                        help="Inscribe dentro de un registro temporal.")
    sp.add_argument("cedula")
    sp.add_argument("--registro", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--turno", required=True)
    sp.add_argument("--seccion", required=True)
    sp.add_argument("--periodo", default=None)
    sp.add_argument("--forzar", action="store_true")
    sp.set_defaults(func=_cmd_registrar_inscribir)

    sp = sub.add_parser("registrar-anular",
                        help="Anota una anulacion dentro de un registro temporal.")
    sp.add_argument("cedula")
    sp.add_argument("--registro", required=True)
    sp.add_argument("--codigo", required=True)
    sp.add_argument("--periodo", default=None)
    sp.set_defaults(func=_cmd_registrar_anular)

    sp = sub.add_parser("registro-estado",
                        help="Muestra el contenido de un registro temporal.")
    sp.add_argument("--registro", required=True)
    sp.set_defaults(func=_cmd_registro_estado)

    sp = sub.add_parser("registro-listar",
                        help="Lista los registros temporales existentes.")
    sp.add_argument("--sede", default=None)
    sp.set_defaults(func=_cmd_registro_listar)

    sp = sub.add_parser("registro-aplicar",
                        help="Fusiona (AGREGA) un registro temporal en la sede.")
    g = sp.add_mutually_exclusive_group(required=True)
    g.add_argument("--registro", default=None)
    g.add_argument("--zip", default=None)
    sp.add_argument("--sede", default=None)
    sp.add_argument("--password", default=None)
    sp.add_argument("--previa", action="store_true",
                    help="Muestra que se agregaria SIN escribir nada.")
    sp.set_defaults(func=_cmd_registro_aplicar)

    sp = sub.add_parser("buscar", help="Datos de un estudiante por cedula.")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.set_defaults(func=_cmd_buscar)

    sp = sub.add_parser("historial", help="Historial y promedio ponderado.")
    sp.add_argument("cedula")
    sp.add_argument("--sede", required=True)
    sp.set_defaults(func=_cmd_historial)

    return p


def _proteger_codigos(argv: list[str]) -> list[str]:
    """Deja que un codigo de UC que empieza por '-' se acepte como valor.

    El legado usa codigos como ``-CC14PIU-1-011``. argparse ve un token que
    empieza por '-' y lo confunde con una opcion. Antes de parsear:

      * ``--codigo <valor>`` (o ``--registro``/``--sede``/``--destino``) se
        convierte en ``--codigo=<valor>``, que es inequivoco;
      * un valor suelto que parece codigo de UC y que es el ULTIMO token se
        deja tal cual precedido de ``--``. Si hay mas argumentos despues, se
        mueve al final para no convertir las opciones siguientes en
        posicionales.
    """
    out: list[str] = []
    sueltos: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("--codigo", "--registro", "--sede", "--destino",
                   "--seccion", "--pnf") and i + 1 < len(argv):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
            continue
        if tok.startswith("-") and not tok.startswith("--") and _parece_codigo(tok):
            sueltos.append(tok)          # se colocan al final, tras '--'
            i += 1
            continue
        out.append(tok)
        i += 1
    if sueltos:
        out.append("--")
        out.extend(sueltos)
    return out


def _parece_codigo(token: str) -> bool:
    """True si el token parece un codigo de UC del legado (no una opcion)."""
    if token.startswith("--"):
        return False
    # '-CC14PIU-1-011' -> lleva guiones internos; '-h' / '-v' no.
    return len(token) > 2 and any(c.isdigit() for c in token)


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        return _gui()
    parser = _parser()
    try:
        args = parser.parse_args(_proteger_codigos(argv))
    except SystemExit:
        raise
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
