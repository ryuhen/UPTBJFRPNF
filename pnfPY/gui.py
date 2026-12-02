# -*- coding: utf-8 -*-
r"""
pnfPY - Interfaz grafica (Tkinter, incluida en Python; sin dependencias).

Caracteristicas clave:
  * SELECTOR DE SEDE: si el programa detecta una carpeta `sedes\` (o `datos\`)
    con varias subcarpetas, muestra un combo para elegir la sede activa y
    trabaja las cuatro (o mas) sedes a la vez.
  * MODO UNA SOLA DATA: si solo hay una carpeta `DATA\`, trabaja con ella y
    pide al coordinador que indique a que sede pertenece (se guarda en
    `sede.local.json`).
  * BOTON EXPORTAR: copia los DBF de la sede activa a una carpeta con el
    nombre de la sede y la comprime en `<sede>.zip`, listo para enviar al
    director.

Ejecutar:
    python pnf2.py           (sin argumentos)
    python -m gui
"""
from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import Registro, resolver_entorno, guardar_sede_local
from core import exportar as EXP
from core import historial as H
from core import multiusuario as MU
from core import inscripcion as INS
from core import revision_notas as RV
from core import lotes as LT


AZUL = "#1a3a6b"
GRIS = "#f0f0f0"


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("pnfPY - Sistema Academico UPTJFR (multi-sede)")
        self.geometry("980x640")
        self.minsize(860, 560)

        self.reg: Registro | None = None
        self.ds = None            # DataStore de la sede activa
        self.entorno = None
        # DataStore ya cargados por clave de sede: se reutilizan entre clicks
        # en lugar de releer todos los DBF cada vez.
        self._stores: dict[str, object] = {}

        self._construir_ui()
        self.after(100, self._detectar_entorno)

    # ------------------------------------------------------------------ #
    #  UI
    # ------------------------------------------------------------------ #
    def _construir_ui(self) -> None:
        estilo = ttk.Style(self)
        try:
            estilo.theme_use("clam")
        except tk.TclError:
            pass

        # Barra superior: sede + estado
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")

        ttk.Label(top, text="Sede:", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.var_sede = tk.StringVar()
        self.cmb_sede = ttk.Combobox(
            top, textvariable=self.var_sede, state="readonly", width=24,
        )
        self.cmb_sede.pack(side="left", padx=(6, 12))
        self.cmb_sede.bind("<<ComboboxSelected>>", self._on_cambiar_sede)

        self.btn_exportar = ttk.Button(
            top, text="Exportar DBF de la sede (.zip)", command=self._on_exportar,
        )
        self.btn_exportar.pack(side="left", padx=6)

        self.btn_recargar = ttk.Button(
            top, text="Recargar", command=self._detectar_entorno,
        )
        self.btn_recargar.pack(side="left", padx=6)

        self.lbl_estado = ttk.Label(top, text="Detectando...", foreground=AZUL)
        self.lbl_estado.pack(side="right")

        # Pestañas
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.tab_info = ttk.Frame(self.nb, padding=8)
        self.tab_buscar = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_info, text="Informacion de la sede")
        self.nb.add(self.tab_buscar, text="Historial de estudiante")
        self.tab_rev = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_rev, text="Revision de notas")
        self.tab_insc = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_insc, text="Inscripcion (varios usuarios)")
        self.tab_lotes = ttk.Frame(self.nb, padding=8)
        self.nb.add(self.tab_lotes, text="Lotes y reportes")

        self.tanda: MU.RegistroTemporal | None = None

        self._construir_tab_info()
        self._construir_tab_buscar()
        self._construir_tab_rev()
        self._construir_tab_insc()
        self._construir_tab_lotes()

        # Log inferior
        self.txt_log = tk.Text(self, height=6, bg=GRIS, state="disabled",
                               font=("Consolas", 9))
        self.txt_log.pack(fill="x", padx=8, pady=(0, 8))

    def _construir_tab_info(self) -> None:
        self.txt_info = tk.Text(self.tab_info, wrap="word",
                                font=("Consolas", 10))
        self.txt_info.pack(fill="both", expand=True)

    def _construir_tab_buscar(self) -> None:
        fila = ttk.Frame(self.tab_buscar)
        fila.pack(fill="x")
        ttk.Label(fila, text="Cedula:").pack(side="left")
        self.var_ced = tk.StringVar()
        ttk.Entry(fila, textvariable=self.var_ced, width=18).pack(side="left", padx=6)
        ttk.Button(fila, text="Buscar", command=self._on_buscar).pack(side="left")

        cols = ("codigo", "trayecto", "nota", "uc", "pond", "nombre")
        self.tree = ttk.Treeview(self.tab_buscar, columns=cols, show="headings")
        for c, t, w in (
            ("codigo", "Codigo", 130), ("trayecto", "T", 40),
            ("nota", "Nota", 60), ("uc", "UC", 60),
            ("pond", "Ponderado", 90), ("nombre", "Unidad Curricular", 420),
        ):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="center" if c != "nombre" else "w")
        self.tree.pack(fill="both", expand=True, pady=(8, 0))

        self.txt_resumen = tk.Text(self.tab_buscar, height=6, bg=GRIS,
                                   font=("Consolas", 9))
        self.txt_resumen.pack(fill="x", pady=(6, 0))

    # ------------------------------------------------------------------ #
    #  Pestana: revision de notas (solo lectura)
    # ------------------------------------------------------------------ #
    def _construir_tab_rev(self) -> None:
        ttk.Label(
            self.tab_rev,
            text=("Compare lo que esta cargado en el INS####.DBF contra la "
                  "planilla cifrada del docente. Esta pantalla SOLO LEE: para "
                  "grabar use 'importar-carga' (vista previa y respaldo antes)."),
            justify="left", wraplength=900,
        ).pack(anchor="w", pady=(0, 8))

        f = ttk.LabelFrame(self.tab_rev, text="Corte a revisar", padding=8)
        f.pack(fill="x")

        ttk.Label(f, text="Periodo:").grid(row=0, column=0, sticky="w")
        self.var_periodo_rev = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_periodo_rev, width=10).grid(row=0, column=1)
        ttk.Label(f, text="Codigo UC:").grid(row=0, column=2, sticky="w", padx=(12, 2))
        self.var_cod_rev = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_cod_rev, width=20).grid(row=0, column=3)
        ttk.Label(f, text="Clave planilla:").grid(row=0, column=4, sticky="w", padx=(12, 2))
        self.var_clave_rev = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_clave_rev, width=14, show="*").grid(row=0, column=5)

        ttk.Label(f, text="Planilla:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.var_planilla_rev = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_planilla_rev, width=64,
                  state="readonly").grid(row=1, column=1, columnspan=3,
                                         sticky="w", pady=(6, 0))
        ttk.Button(f, text="Elegir .xlsx...",
                   command=self._on_elegir_planilla_rev).grid(
                       row=1, column=4, padx=(6, 2), pady=(6, 0))
        ttk.Button(f, text="Revisar", command=self._on_revisar).grid(
            row=1, column=5, padx=(6, 0), pady=(6, 0))

        cols = ("cedula", "estudiante", "codigo", "uc", "nota_dbf",
                "nota_plan", "asis", "estado", "detalle")
        self.tree_rev = ttk.Treeview(self.tab_rev, columns=cols, show="headings")
        for c, titulo, ancho in (
            ("cedula", "Cedula", 100), ("estudiante", "Estudiante", 190),
            ("codigo", "Codigo UC", 125), ("uc", "Unidad Curricular", 210),
            ("nota_dbf", "Nota DBF", 70), ("nota_plan", "Nota planilla", 85),
            ("asis", "Asis.", 50), ("estado", "Estado", 150),
            ("detalle", "Detalle", 210),
        ):
            self.tree_rev.heading(c, text=titulo)
            self.tree_rev.column(c, width=ancho, anchor="center")
        self.tree_rev.column("estudiante", anchor="w")
        self.tree_rev.column("uc", anchor="w")
        self.tree_rev.column("detalle", anchor="w")
        self.tree_rev.tag_configure("ok", foreground="#1b7a2f")
        self.tree_rev.tag_configure("alerta", foreground="#a33b00")
        self.tree_rev.tag_configure("vacio", foreground="#666666")
        self.tree_rev.pack(fill="both", expand=True, pady=(8, 0))
        self.tree_rev.bind("<Double-1>", lambda _e: self._on_ver_historial_rev())

        self.txt_resumen_rev = tk.Text(self.tab_rev, height=7, bg=GRIS,
                                       font=("Consolas", 9))
        self.txt_resumen_rev.pack(fill="x", pady=(6, 0))

        barra = ttk.Frame(self.tab_rev)
        barra.pack(fill="x", pady=(6, 0))
        ttk.Button(barra, text="Exportar revision a CSV...",
                   command=self._on_exportar_rev).pack(side="left")
        ttk.Button(barra, text="Ver historial del estudiante",
                   command=self._on_ver_historial_rev).pack(side="left", padx=6)

        self._filas_rev: list[RV.FilaRevision] = []
        self._res_rev: RV.ResultadoRevision | None = None

    def _on_elegir_planilla_rev(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Planilla cifrada del docente",
            filetypes=(("Planillas Excel", "*.xlsx"), ("Todos los archivos", "*.*")),
        )
        if ruta:
            self.var_planilla_rev.set(ruta)
            self.var_periodo_rev.set("")
            self.var_cod_rev.set("")

    def _on_revisar(self) -> None:
        if self.ds is None:
            messagebox.showinfo("Revision de notas", "Primero seleccione una sede.")
            return
        for item in self.tree_rev.get_children():
            self.tree_rev.delete(item)
        self._filas_rev = []
        self._res_rev = None
        planilla = self.var_planilla_rev.get().strip() or None
        try:
            res = RV.revisar(
                self.ds,
                periodo=self.var_periodo_rev.get().strip() or None,
                codigo=self.var_cod_rev.get().strip() or None,
                planilla=planilla,
                password=self.var_clave_rev.get().strip() or None,
            )
        except Exception as e:  # pragma: no cover - defensivo en la GUI
            messagebox.showerror("Revision de notas", str(e))
            return
        if not res.ok:
            messagebox.showerror("Revision de notas", res.mensaje)
            return

        self._res_rev = res
        self._filas_rev = res.filas
        alertas = {"diferente", "sin inscripcion", "sin nota en DBF",
                   "sin nota en planilla", "duplicado"}
        for f in res.filas:
            nd = "-" if f.nota_dbf is None else f"{f.nota_dbf:.2f}"
            np = "-" if f.nota_planilla is None else f"{f.nota_planilla:.2f}"
            asis = "-" if f.asistencia is None else f"{f.asistencia:.0f}"
            tag = ("ok" if f.estado == "ok" else
                   "vacio" if f.estado in ("sin nota", "sin planilla") else "alerta")
            self.tree_rev.insert(
                "", "end",
                values=(f.cedula, f.estudiante, f.codigo, f.uc, nd, np, asis,
                        RV.ESTADOS.get(f.estado, f.estado), f.detalle),
                tags=(tag,),
            )
        self.txt_resumen_rev.delete("1.0", "end")
        self.txt_resumen_rev.insert("1.0", RV.resumen_texto(res))
        if any(f.estado in alertas for f in res.filas):
            self.log(f"[revision] {res.mensaje}")
        self.var_periodo_rev.set(res.periodo)
        self.var_cod_rev.set(res.codigo)

    def _on_exportar_rev(self) -> None:
        if self._res_rev is None:
            messagebox.showinfo("Revision de notas", "Haga clic en 'Revisar' primero.")
            return
        ruta = filedialog.asksaveasfilename(
            title="Guardar revision", defaultextension=".csv",
            filetypes=(("CSV", "*.csv"), ("Todos los archivos", "*.*")),
            initialfile=f"revision_{self._res_rev.periodo}.csv",
        )
        if not ruta:
            return
        try:
            RV.exportar_csv(self._res_rev, ruta)
        except OSError as e:
            messagebox.showerror("Revision de notas", str(e))
            return
        self.log(f"[revision] CSV escrito: {ruta}")

    def _on_ver_historial_rev(self) -> None:
        sel = self.tree_rev.selection()
        if not sel:
            messagebox.showinfo("Revision de notas",
                                "Seleccione una fila para ver su historial.")
            return
        ced = str(self.tree_rev.item(sel[0], "values")[0])
        self.var_ced.set(ced)
        self.nb.select(self.tab_buscar)
        self._on_buscar()

    # ------------------------------------------------------------------ #
    #  Pestana: inscripcion con registro temporal (varios usuarios)
    # ------------------------------------------------------------------ #
    def _construir_tab_insc(self) -> None:
        ttk.Label(
            self.tab_insc,
            text=("Cada persona abre SU registro temporal y anota inscripciones. "
                  "Al aplicar, el programa AGREGA los registros a la DATA "
                  "(nunca reemplaza los archivos de la sede)."),
            justify="left", wraplength=880,
        ).pack(anchor="w", pady=(0, 8))

        f1 = ttk.LabelFrame(self.tab_insc, text="1) Abrir registro temporal", padding=8)
        f1.pack(fill="x", pady=4)
        ttk.Label(f1, text="Usuario:").grid(row=0, column=0, sticky="w")
        self.var_usuario = tk.StringVar(value=os.environ.get("USERNAME", ""))
        ttk.Entry(f1, textvariable=self.var_usuario, width=24).grid(row=0, column=1, padx=4)
        ttk.Label(f1, text="Periodo:").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.var_periodo_ins = tk.StringVar()
        ttk.Entry(f1, textvariable=self.var_periodo_ins, width=8).grid(row=0, column=3, padx=4)
        ttk.Button(f1, text="Crear / abrir", command=self._on_abrir_tanda).grid(row=0, column=4, padx=6)
        ttk.Button(f1, text="Cargar tanda existente...",
                   command=self._on_cargar_tanda).grid(row=0, column=5, padx=6)
        self.lbl_tanda = ttk.Label(f1, text="(sin registro abierto)", foreground=AZUL)
        self.lbl_tanda.grid(row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))

        f2 = ttk.LabelFrame(self.tab_insc, text="2) Anotar inscripcion en la tanda", padding=8)
        f2.pack(fill="x", pady=4)
        self.var_ced_ins = tk.StringVar()
        self.var_cod_ins = tk.StringVar()
        self.var_turno_ins = tk.StringVar()
        self.var_sec_ins = tk.StringVar()
        for i, (txt, var, w) in enumerate((
            ("Cedula", self.var_ced_ins, 14), ("Codigo UC", self.var_cod_ins, 20),
            ("Turno", self.var_turno_ins, 5), ("Seccion", self.var_sec_ins, 6),
        )):
            ttk.Label(f2, text=txt).grid(row=0, column=i * 2, sticky="w", padx=(0 if i == 0 else 10, 2))
            ttk.Entry(f2, textvariable=var, width=w).grid(row=0, column=i * 2 + 1, sticky="w")
        ttk.Button(f2, text="Anotar en mi tanda",
                   command=self._on_anotar_ins).grid(row=0, column=8, padx=10)

        f3 = ttk.LabelFrame(self.tab_insc, text="3) Enviar / aplicar a la sede", padding=8)
        f3.pack(fill="x", pady=4)
        ttk.Button(f3, text="Empaquetar mi tanda (.zip)",
                   command=self._on_empaquetar).pack(side="left")
        ttk.Button(f3, text="Cargar un .zip recibido",
                   command=self._on_aplicar_zip).pack(side="left", padx=6)
        ttk.Button(f3, text="Aplicar tanda abierta (AGREGAR)",
                   command=self._on_aplicar_tanda).pack(side="left", padx=6)
        ttk.Button(f3, text="Ver tandas pendientes",
                   command=self._on_listar_tandas).pack(side="left", padx=6)

        self.txt_insc = tk.Text(self.tab_insc, height=10, bg=GRIS, font=("Consolas", 9))
        self.txt_insc.pack(fill="both", expand=True, pady=(6, 0))

    def _log_insc(self, msg: str) -> None:
        self.txt_insc.insert("end", msg + "\n")
        self.txt_insc.see("end")

    def _on_abrir_tanda(self) -> None:
        if self.ds is None or self.reg is None:
            messagebox.showinfo("Registro", "Primero seleccione una sede.")
            return
        usuario = self.var_usuario.get().strip() or "usuario"
        periodo = self.var_periodo_ins.get().strip()
        if not periodo:
            per = self.ds.periodos_disponibles()
            if not per:
                messagebox.showwarning("Registro", "La sede no tiene periodos.")
                return
            periodo = per[-1]
        sede = self.reg.sede(self.var_sede.get())
        if sede is None:
            return
        self.tanda = MU.crear_tanda(sede, usuario, periodo)
        self.lbl_tanda.configure(
            text=f"Registro abierto: {usuario} | {sede.nombre} {periodo}\n{self.tanda.ruta}")
        self.log(f"[registro] creado para {usuario}: {self.tanda.ruta}")
        self._log_insc(f"REGISTRO ABIERTO: {usuario} ({sede.nombre}, {periodo})")
        self._log_insc(f"  {self.tanda.ruta}")

    def _on_cargar_tanda(self) -> None:
        ruta = filedialog.askdirectory(title="Carpeta de un registro temporal")
        if not ruta:
            return
        t = MU.abrir_tanda(ruta)
        if t is None:
            messagebox.showerror("Registro", "La carpeta no contiene REGISTRO.JSON.")
            return
        self.tanda = t
        self.lbl_tanda.configure(text=f"Registro abierto: {t.usuario} | {t.sede_clave} {t.periodo}")
        self._log_insc(f"REGISTRO CARGADO: {t.usuario} -> {len(t.inscripciones())} inscripciones")

    def _store_sede(self, clave: str):
        """Devuelve el DataStore de la sede `clave`, cargandolo solo la 1a vez."""
        k = clave.lower()
        ds = self._stores.get(k)
        if ds is None:
            if self.reg is None:
                raise KeyError("No se detecto el entorno de sedes. Use 'Recargar'.")
            ds = self.reg.cargar(k)      # reutiliza el DataStore del Registro
            self._stores[k] = ds
        return ds

    def _on_anotar_ins(self) -> None:
        if self.tanda is None:
            messagebox.showinfo("Registro", "Abra primero un registro temporal.")
            return
        ced = self.var_ced_ins.get().strip()
        cod = self.var_cod_ins.get().strip()
        turno = self.var_turno_ins.get().strip().upper()
        secc = self.var_sec_ins.get().strip().upper()
        if not (ced and cod and turno and secc):
            messagebox.showinfo("Registro", "Complete cedula, codigo, turno y seccion.")
            return
        try:
            ds = self._store_sede(self.tanda.sede_clave)
        except KeyError as e:
            messagebox.showerror("Registro", str(e))
            return
        periodo = self.tanda.periodo
        sec = ds.seccion(cod, turno, secc, periodo)
        if sec is None:
            messagebox.showerror(
                "Registro",
                f"No existe la seccion {cod} {turno}-{secc} en {periodo}.\n"
                "Revisela con el comando 'oferta'.")
            return
        val = INS.validar(ds, ced, sec, periodo)
        if not val.ok:
            messagebox.showerror("Registro", val.mensaje)
            return
        uc = ds.uc_de(sec.codigo)
        self.tanda.anotar_inscripcion({
            "A_ID": ced, "CARRERA": sec.pnf_codigo, "CODIGO": sec.codigo,
            "TRAYECTO": sec.trayecto, "TRAMO": sec.tramo, "TURNO": sec.turno,
            "SECCION": sec.seccion, "ANO": periodo, "CONDICION": "G",
            "TIPO": uc.tipo if uc else "", "UC": ds.unidades_credito(sec.codigo),
            "ESPECIAL": INS._especial(sec), "A_UNICA": INS._a_unica(ced, sec),
        })
        self.tanda.anotar_cupo(sec.ufo_clave, sec.turno, sec.seccion, periodo, +1)
        self._log_insc(f"ANOTADA: {ced} -> {cod} {turno}-{secc} "
                       f"({len(self.tanda.inscripciones())} en la tanda)")
        for d in val.detalle:
            self._log_insc("   " + d)
        self.var_ced_ins.set("")

    def _on_empaquetar(self) -> None:
        if self.tanda is None:
            messagebox.showinfo("Registro", "Abra primero un registro temporal.")
            return
        self.tanda.cerrar()
        zp = MU.empaquetar(self.tanda)
        self._log_insc(f"PAQUETE: {zp}")
        messagebox.showinfo("Registro", f"Tanda empaquetada:\n{zp}\n\n"
                                        "Envie este .zip a quien administra la sede.")

    def _on_aplicar_zip(self) -> None:
        ruta = filedialog.askopenfilename(title="Paquete de tanda (.zip)",
                                          filetypes=[("ZIP", "*.zip")])
        if not ruta:
            return
        try:
            t = MU.extraer_paquete(ruta)
        except Exception as e:
            messagebox.showerror("Registro", str(e))
            return
        self._aplicar(t)

    def _on_aplicar_tanda(self) -> None:
        if self.tanda is None:
            messagebox.showinfo("Registro", "Abra primero un registro temporal.")
            return
        self._aplicar(self.tanda)

    def _aplicar(self, tanda: MU.RegistroTemporal) -> None:
        sede = Registro().sede(self.var_sede.get() or tanda.sede_clave)
        if sede is None:
            messagebox.showerror("Registro", f"Sede desconocida: {tanda.sede_clave}")
            return
        if not messagebox.askyesno(
                "Aplicar tanda",
                f"Agregar {len(tanda.inscripciones())} inscripcion(es) de "
                f"{tanda.usuario} a {sede.nombre}?\n\n"
                "Se AGREGAN a los archivos existentes (no se reemplazan).\n"
                "Antes se guarda un respaldo en _respaldos\\."):
            return
        res = MU.aplicar_tanda(sede, tanda)
        self._log_insc(("OK: " if res.ok else "ERROR: ") + res.mensaje)
        for d in res.detalle:
            self._log_insc("   " + d)
        self.log(f"[registro] {res.mensaje}")

    def _on_listar_tandas(self) -> None:
        sede = Registro().sede(self.var_sede.get()) if self.var_sede.get() else None
        tandas = MU.listar_tandas(sede)
        self._log_insc(f"--- {len(tandas)} registro(s) temporal(es) ---")
        for t in tandas:
            self._log_insc(f"{t.usuario:<18}{t.sede_clave:<10}{t.periodo:<6}"
                           f"ins={len(t.inscripciones()):<4}anul={len(t.anuladas()):<4}{t.estado}")
            self._log_insc(f"   {t.ruta}")

    # ------------------------------------------------------------------ #
    #  Pestana: lotes y reportes (solo lectura)
    # ------------------------------------------------------------------ #
    def _construir_tab_lotes(self) -> None:
        ttk.Label(
            self.tab_lotes,
            text=("Genera en una sola corrida el listado de notas, las "
                  "constancias y los promedios (Excel + CSV). Es SOLO "
                  "LECTURA: no modifica los DBF de las sedes."),
            justify="left", wraplength=900,
        ).pack(anchor="w", pady=(0, 8))

        f = ttk.LabelFrame(self.tab_lotes, text="Alcance", padding=8)
        f.pack(fill="x", pady=4)

        ttk.Label(f, text="Sedes:").grid(row=0, column=0, sticky="w")
        self.var_lote_sedes = tk.StringVar(value="todas")
        ttk.Entry(f, textvariable=self.var_lote_sedes, width=36).grid(
            row=0, column=1, sticky="w", padx=4)
        ttk.Label(f, text="(todas o lista: barinas,pedraza)",
                  foreground="#666666").grid(row=0, column=2, sticky="w")

        ttk.Label(f, text="Periodo notas:").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        self.var_lote_periodo = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_lote_periodo, width=14).grid(
            row=1, column=1, sticky="w", padx=4, pady=(6, 0))
        ttk.Label(f, text="(vacio = ultimo de cada sede; 'todos' = todos)",
                  foreground="#666666").grid(row=1, column=2, sticky="w",
                                             pady=(6, 0))

        ttk.Label(f, text="PNF:").grid(row=2, column=0, sticky="w",
                                       pady=(6, 0))
        self.var_lote_pnf = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_lote_pnf, width=18).grid(
            row=2, column=1, sticky="w", padx=4, pady=(6, 0))
        ttk.Label(f, text="(codigo; vacio = todos)",
                  foreground="#666666").grid(row=2, column=2, sticky="w",
                                             pady=(6, 0))

        ttk.Label(f, text="Cedulas:").grid(row=3, column=0, sticky="w",
                                           pady=(6, 0))
        self.var_lote_cedulas = tk.StringVar()
        ttk.Entry(f, textvariable=self.var_lote_cedulas, width=52,
                  state="readonly").grid(row=3, column=1, sticky="w",
                                         padx=4, pady=(6, 0))
        ttk.Button(f, text="Elegir CSV/TXT...",
                   command=self._on_elegir_cedulas_lote).grid(
                       row=3, column=2, sticky="w", pady=(6, 0))
        ttk.Button(f, text="Quitar",
                   command=lambda: self.var_lote_cedulas.set("")).grid(
                       row=3, column=3, sticky="w", padx=(6, 0),
                       pady=(6, 0))

        g = ttk.LabelFrame(self.tab_lotes, text="Reportes a generar",
                           padding=8)
        g.pack(fill="x", pady=4)
        self.var_lote_notas = tk.BooleanVar(value=True)
        self.var_lote_constancias = tk.BooleanVar(value=True)
        self.var_lote_promedios = tk.BooleanVar(value=True)
        ttk.Checkbutton(g, text="Listado de notas",
                        variable=self.var_lote_notas).pack(side="left")
        ttk.Checkbutton(g, text="Constancias",
                        variable=self.var_lote_constancias).pack(
                            side="left", padx=(12, 0))
        ttk.Checkbutton(g, text="Promedios",
                        variable=self.var_lote_promedios).pack(
                            side="left", padx=(12, 0))
        self.var_lote_sin_inter = tk.BooleanVar(value=False)
        ttk.Checkbutton(g, text="Excluir intersemestral (INS####I.DBF)",
                        variable=self.var_lote_sin_inter).pack(
                            side="left", padx=(18, 0))

        h = ttk.LabelFrame(self.tab_lotes, text="Salida", padding=8)
        h.pack(fill="x", pady=4)
        ttk.Label(h, text="Carpeta:").grid(row=0, column=0, sticky="w")
        self.var_lote_salida = tk.StringVar()
        ttk.Entry(h, textvariable=self.var_lote_salida, width=62).grid(
            row=0, column=1, sticky="w", padx=4)
        ttk.Button(h, text="Elegir...",
                   command=self._on_elegir_salida_lote).grid(
                       row=0, column=2, padx=4)
        ttk.Label(h, text="Max constancias:").grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        self.var_lote_max = tk.StringVar(value="300")
        ttk.Entry(h, textvariable=self.var_lote_max, width=8).grid(
            row=1, column=1, sticky="w", padx=4, pady=(6, 0))
        ttk.Label(
            h,
            text=("(sobre el limite se generan resumen y CSV, no los bloques "
                  "imprimibles)"),
            foreground="#666666").grid(row=1, column=2, columnspan=2,
                                       sticky="w", pady=(6, 0))

        barra = ttk.Frame(self.tab_lotes)
        barra.pack(fill="x", pady=(6, 0))
        self.btn_lote_generar = ttk.Button(
            barra, text="Generar lote", command=self._on_generar_lote)
        self.btn_lote_generar.pack(side="left")
        self.btn_lote_abrir = ttk.Button(
            barra, text="Abrir carpeta", command=self._on_abrir_carpeta_lote,
            state="disabled")
        self.btn_lote_abrir.pack(side="left", padx=6)

        self.txt_lote = tk.Text(self.tab_lotes, height=9, bg=GRIS,
                                font=("Consolas", 9))
        self.txt_lote.pack(fill="both", expand=True, pady=(6, 0))
        self._ultima_carpeta_lote = ""

    def _on_elegir_cedulas_lote(self) -> None:
        ruta = filedialog.askopenfilename(
            title="Archivo de cedulas (CSV o TXT)",
            filetypes=(("CSV/TXT", "*.csv *.txt"), ("Todos los archivos", "*.*")),
        )
        if ruta:
            self.var_lote_cedulas.set(ruta)

    def _on_elegir_salida_lote(self) -> None:
        ruta = filedialog.askdirectory(
            title="Carpeta donde guardar el lote de reportes")
        if ruta:
            self.var_lote_salida.set(ruta)

    def _on_generar_lote(self) -> None:
        if self.reg is None:
            messagebox.showinfo(
                "Lotes y reportes",
                "Primero detecte el entorno de datos (boton Recargar).")
            return
        tipos = [nombre for nombre, var in (
            ("notas", self.var_lote_notas),
            ("constancias", self.var_lote_constancias),
            ("promedios", self.var_lote_promedios),
        ) if var.get()]
        if not tipos:
            messagebox.showinfo("Lotes y reportes",
                                "Marque al menos un tipo de reporte.")
            return

        sedes = [s.strip() for s in self.var_lote_sedes.get().split(",")
                 if s.strip()] or ["todas"]
        try:
            max_constancias = int(self.var_lote_max.get().strip() or "300")
        except ValueError:
            messagebox.showerror("Lotes y reportes",
                                 "El maximo de constancias debe ser un numero.")
            return
        if max_constancias <= 0:
            messagebox.showerror("Lotes y reportes",
                                 "El maximo de constancias debe ser mayor que 0.")
            return

        cedulas: set[str] = set()
        ruta_cedulas = self.var_lote_cedulas.get().strip()
        if ruta_cedulas:
            try:
                cedulas = LT.leer_cedulas(ruta_cedulas)
            except OSError as e:
                messagebox.showerror("Lotes y reportes", str(e))
                return
            if not cedulas:
                messagebox.showerror(
                    "Lotes y reportes",
                    "El archivo de cedulas no contiene cedulas validas.")
                return

        filtro = LT.FiltroLote(
            sedes=sedes,
            periodo=self.var_lote_periodo.get().strip(),
            pnf=self.var_lote_pnf.get().strip().upper(),
            cedulas=cedulas,
            incluir_intersemestral=not self.var_lote_sin_inter.get(),
        )
        salida = self.var_lote_salida.get().strip() or None

        self.btn_lote_generar.configure(state="disabled")
        self.btn_lote_abrir.configure(state="disabled")
        self.txt_lote.delete("1.0", "end")
        self.txt_lote.insert("1.0", "Generando lote...\n")
        self.log(f"[lotes] inicio: {', '.join(tipos)} | sedes={', '.join(sedes)} | "
                 f"periodo={filtro.periodo or 'ultimo'} | pnf={filtro.pnf or 'todos'}")

        def trabajo():
            try:
                res = LT.generar_lote(
                    self.reg, filtro, tipos, salida,
                    max_constancias_impresas=max_constancias,
                    progreso=lambda m: self.after(
                        0, lambda mensaje=m: self.log(f"[lotes] {mensaje}")),
                )
                self.after(0, lambda: self._lote_terminado(res))
            except Exception as e:  # pragma: no cover - defensivo en la GUI
                self.after(0, lambda: self._lote_error(str(e)))

        threading.Thread(target=trabajo, daemon=True).start()

    def _lote_terminado(self, res: LT.ResultadoLote) -> None:
        self.btn_lote_generar.configure(state="normal")
        lineas = [("OK: " if res.ok else "ERROR: ") + res.mensaje, ""]
        if res.ok:
            lineas.append(f"Carpeta: {res.carpeta}")
            lineas.append("")
            lineas.append("Archivos:")
            lineas += [f"  {os.path.basename(ruta)}" for ruta in res.archivos]
            self._ultima_carpeta_lote = res.carpeta
            self.btn_lote_abrir.configure(state="normal")
            self.log(f"[lotes] {res.mensaje}")
        if res.advertencias:
            lineas += ["", "Advertencias:"]
            lineas += [f"  - {aviso}" for aviso in res.advertencias[:50]]
            if len(res.advertencias) > 50:
                lineas.append(
                    f"  ... y {len(res.advertencias) - 50} mas.")
        self.txt_lote.delete("1.0", "end")
        self.txt_lote.insert("1.0", "\n".join(lineas))
        if res.ok:
            messagebox.showinfo("Lotes y reportes", res.mensaje)
        else:
            messagebox.showerror("Lotes y reportes", res.mensaje)

    def _lote_error(self, mensaje: str) -> None:
        self.btn_lote_generar.configure(state="normal")
        self.txt_lote.delete("1.0", "end")
        self.txt_lote.insert("1.0", "ERROR: " + mensaje)
        self.log(f"[lotes] ERROR: {mensaje}")
        messagebox.showerror("Lotes y reportes", mensaje)

    def _on_abrir_carpeta_lote(self) -> None:
        carpeta = self._ultima_carpeta_lote
        if not carpeta:
            return
        try:
            os.startfile(carpeta)  # type: ignore[attr-defined]
        except Exception as e:  # pragma: no cover - defensivo
            messagebox.showerror("Lotes y reportes",
                                 f"No se pudo abrir la carpeta:\n{e}")

    # ------------------------------------------------------------------ #
    #  Log
    # ------------------------------------------------------------------ #
    def log(self, msg: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", msg + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    # ------------------------------------------------------------------ #
    #  Deteccion de entorno
    # ------------------------------------------------------------------ #
    def _detectar_entorno(self) -> None:
        self.entorno = resolver_entorno()
        self.reg = Registro()
        self._stores.clear()      # las sedes pueden haber cambiado en disco
        self.log(f"[entorno] modo={self.entorno.modo}: {self.entorno.mensaje}")

        if self.entorno.modo == "vacio":
            messagebox.showwarning(
                "Sin datos",
                "No se encontro ninguna carpeta DATA ni 'sedes'.\n\n"
                "Coloque la carpeta DATA junto al programa, o cree una carpeta "
                "'sedes' con una subcarpeta por sede (cada una con su DATA).",
            )
            self.lbl_estado.configure(text="Sin datos")
            return

        claves = self.reg.sedes_disponibles() or self.reg.sedes()
        self.cmb_sede.configure(values=claves)
        if claves:
            self.cmb_sede.set(claves[0])
            self._activar_sede(claves[0])

        if self.entorno.modo == "simple":
            # Pedir al coordinador que declare su sede.
            self._pedir_sede_coordinador()

    def _pedir_sede_coordinador(self) -> None:
        dlg = tk.Toplevel(self)
        dlg.title("Indique su sede")
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(
            dlg,
            text=("El programa esta usando una unica carpeta DATA.\n"
                  "Indique a que sede pertenece para etiquetar bien los datos:"),
            justify="left",
        ).pack(padx=16, pady=(16, 8), anchor="w")
        var = tk.StringVar(value=self.entorno.sedes[0].nombre if self.entorno.sedes else "")
        ent = ttk.Entry(dlg, textvariable=var, width=30)
        ent.pack(padx=16, pady=4, anchor="w")
        ent.focus_set()

        def aceptar():
            nombre = var.get().strip()
            if not nombre:
                return
            guardar_sede_local(nombre)
            self.log(f"[sede] declarada: {nombre} (sede.local.json)")
            dlg.destroy()
            self._detectar_entorno()

        ttk.Button(dlg, text="Guardar", command=aceptar).pack(padx=16, pady=12, anchor="e")

    def _on_cambiar_sede(self, _evt=None) -> None:
        self._activar_sede(self.var_sede.get())

    def _activar_sede(self, clave: str) -> None:
        if not clave:
            return
        self.lbl_estado.configure(text=f"Cargando {clave}...")
        self.cmb_sede.configure(state="disabled")
        self.btn_exportar.configure(state="disabled")
        self.update_idletasks()

        # Generacion: si el usuario cambia de sede mientras otra carga,
        # los resultados de la carga vieja se descartan.
        self._carga_gen = getattr(self, "_carga_gen", 0) + 1
        generacion = self._carga_gen

        def trabajo():
            try:
                ds = self.reg.cambiar(clave)
                self.after(0, lambda: self._fin_carga_generacional(
                    generacion, ds=ds))
            except Exception as e:  # pragma: no cover
                self.after(0, lambda: self._fin_carga_generacional(
                    generacion, error=str(e)))

        threading.Thread(target=trabajo, daemon=True).start()

    def _fin_carga_generacional(self, generacion: int,
                                ds=None, error: str | None = None) -> None:
        """Aplica el resultado de una carga solo si sigue siendo vigente."""
        if generacion != self._carga_gen:
            return  # respuesta vieja: se ignora
        self.cmb_sede.configure(state="readonly")
        self.btn_exportar.configure(state="normal")
        if error is not None:
            self.lbl_estado.configure(text="Error")
            messagebox.showerror("Error", error)
            return
        self.ds = ds
        self._mostrar_info()

    def _mostrar_info(self) -> None:
        if self.ds is None:
            return
        r = self.ds.resumen()
        self.lbl_estado.configure(text=f"{r['sede']} lista")
        lineas = [
            f"SEDE: {r['sede']} ({r['clave']})",
            f"DATA        : {r['data_dir']}",
            "",
            f"Estudiantes : {r['estudiantes']}",
            f"Unidades UC : {r['unidades']}",
            f"PNF         : {r['pnf']}",
            f"Docentes    : {r['docentes']}",
            f"Periodos INS: {r['periodos']}",
            f"Inscripciones: {r['inscripciones']}",
            f"UC sin catalogo: {r['uc_sin_catalogo']}",
        ]
        if r.get("advertencias"):
            lineas.append("")
            lineas.append("Advertencias:")
            lineas += [f"  - {a}" for a in r["advertencias"]]
        self.txt_info.delete("1.0", "end")
        self.txt_info.insert("1.0", "\n".join(lineas))
        self.log(f"[sede] {r['sede']}: {r['estudiantes']} estudiantes, "
                 f"{r['inscripciones']} inscripciones")

    # ------------------------------------------------------------------ #
    #  Historial
    # ------------------------------------------------------------------ #
    def _on_buscar(self) -> None:
        if self.ds is None:
            messagebox.showinfo("Sede", "Primero seleccione/cargue una sede.")
            return
        ced = self.var_ced.get().strip()
        if not ced:
            return
        hist = H.construir_historial(self.ds, ced)
        self.tree.delete(*self.tree.get_children())
        if not hist.items:
            self.txt_resumen.delete("1.0", "end")
            self.txt_resumen.insert("1.0", f"Sin historial para {ced}.")
            return
        for it in hist.items:
            nota = "-" if it.nota is None else f"{it.nota:.0f}"
            self.tree.insert("", "end", values=(
                it.codigo, it.trayecto, nota, it.uc, f"{it.ponderado:.0f}", it.nombre,
            ))
        res = [f"Carrera: {hist.carrera}"]
        if hist.estudiante is not None:
            res.insert(0, f"{hist.estudiante.nombre_completo} (C.I. {hist.estudiante.cedula})")
        for tray in sorted(hist.por_trayecto):
            rr = hist.por_trayecto[tray]
            res.append(f"Trayecto {tray}: {rr.n_uc} UC, {rr.total_uc} creditos, "
                       f"promedio = {rr.promedio}")
        res.append(f"TOTAL: {hist.total.n_uc} UC, {hist.total_uc} creditos, "
                   f"promedio = {hist.total.promedio}")
        sin_ult = H.historial_sin_ultimo_anio(hist)
        if sin_ult is not hist.total:
            res.append(f"Sin ultimo anio ({hist.ultimo_anio}): promedio = {sin_ult.promedio}")
        self.txt_resumen.delete("1.0", "end")
        self.txt_resumen.insert("1.0", "\n".join(res))

    # ------------------------------------------------------------------ #
    #  Exportar
    # ------------------------------------------------------------------ #
    def _on_exportar(self) -> None:
        clave = self.var_sede.get()
        if not clave or self.reg is None:
            messagebox.showinfo("Exportar", "Seleccione una sede primero.")
            return
        sede = self.reg.sede(clave)
        if sede is None:
            return
        destino = filedialog.askdirectory(
            title="Carpeta donde guardar el paquete (.zip)",
        )
        if not destino:
            return
        self.lbl_estado.configure(text="Exportando...")
        self.update_idletasks()

        def trabajo():
            try:
                r = EXP.exportar_sede(sede, destino)
                self.after(0, lambda: self._exportado_ok(r))
            except Exception as e:  # pragma: no cover
                self.after(0, lambda: messagebox.showerror("Error al exportar", str(e)))

        threading.Thread(target=trabajo, daemon=True).start()

    def _exportado_ok(self, r: EXP.ResultadoExport) -> None:
        mb = r.tamano_bytes / (1024 * 1024)
        self.lbl_estado.configure(text="Exportado")
        self.log(f"[export] {r.sede}: {r.n_archivos} DBF -> {r.zip_path} ({mb:.1f} MB)")
        messagebox.showinfo(
            "Exportacion completada",
            f"Sede: {r.sede}\n"
            f"Archivos DBF: {r.n_archivos}\n"
            f"Paquete: {r.zip_path}\n"
            f"Tamano: {mb:.1f} MB\n"
            "Envie este .zip al director. El lo coloca en la carpeta 'sedes' "
            "de su equipo para trabajar la sede.",
        )


def main() -> int:
    App().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
