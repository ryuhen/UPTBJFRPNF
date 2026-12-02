# UPTBJFRPNF — Sistema Juan / Socopo (reversa de `pnf.exe` + reimplementación Python)

🔗 **Repositorio:** https://github.com/ryuhen/UPTBJFRPNF

Repo **independiente** del proyecto `CASRCESUPABASE`. Aquí vive todo lo
relacionado con el sistema legado de Control de Estudios de la sede Socopo
(`pnf.exe`, Harbour/xBase, archivos DBF) y su reescritura en Python (`pnfPY`).

El repo original quedó en: `..\` (raíz `CASRCESUPABASE`, remoto
`github.com/ryuhen/CASRCESUPABASE.git`).

---

## Qué SÍ se versiona

| Ruta | Contenido |
|---|---|
| `pnfPY/` | Reimplementación en Python (`gui.py`, `pnf2.py`, `core/`). |
| `BITACORA_pnfNOTAS.md` | Bitácora de ingeniería inversa y decisiones. |
| `analiza_pcode.py` | Escáner de bloques de p-code Harbour dentro del EXE. |
| `reversa_pnf.py` | Extracción de cadenas / firmas del binario. |
| `ErrorLog.Htm`, imágenes, `CONFIG.DBF` de muestra | Recursos de referencia pequeños. |

## Qué NO se versiona (ver `.gitignore`)

- `otros proyectos/` → repos ajenos (`nvm`, `strix`, `DeepSeek-R1`, …).
- `rea/` → clon de `github.com/morluto/rea.git`.
- `DATA/`, `DATA - copia/`, `*.dbf`, `*.cdx` → bases del sistema original
  (**contienen datos personales**: cédulas, nombres, notas).
- `dataestudiantil2026/` → Excel/CSV/PDF con datos de estudiantes.
- `pnf.exe` y `pnf_strings.txt` → binario y volcado de strings (pesados;
  se pueden regenerar con `reversa_pnf.py`).

> Si algún día necesitas versionar el `.exe`, hazlo aparte con
> [Git LFS](https://git-lfs.com) (`git lfs track "*.exe"`), nunca en el
> historial normal.

---

## Uso rápido

```powershell
# Analizar los bloques de p-code del binario
python analiza_pcode.py pnf.exe

# Extraer cadenas del binario
python reversa_pnf.py pnf.exe

# Lanzar la reimplementación en Python
python pnfPY\gui.py
```

---

## Alta de alumnos, inscripción y carga docente

Flujo completo para dar de alta un alumno, inscribirlo por año/período y
enviarle su carga a un docente sin que la universidad pierda la capacidad de
leerla.

```powershell
cd pnfPY
$env:PNFPY_DATOS = "C:\...\CASRCE2026"   # carpeta con las sedes (opcional)

# 1. Alta del alumno (ALM.DBF + CC.DBF)
python pnf2.py alumno-alta --sede barinas --cedula 12345678 `
    --nombres "ANA CAROLINA" --apellidos "PEREZ GOMEZ" --sexo F `
    --fecha-nacimiento 2000-05-10 --pnf 8EK2020 --turno D --previa

# 2. Inscripción masiva por año/período (CSV: cedula,codigo,turno,seccion)
python pnf2.py plantilla-inscripcion --destino inscripcion.csv
python pnf2.py inscribir-masivo inscripcion.csv --sede barinas --periodo 2025 --previa

# 3. Asignación de docente + sobre para correo
python pnf2.py carga-docente-claves
python pnf2.py docente-asignar --sede barinas --periodo 2025 `
    --docente-id 14555666 --docente-nombre "JOSE PEREZ" `
    --correo jperez@uptjfr.edu.ve --seccion "B-EK-1-2020-2:D:A"

# 4. El DOCENTE abre el .pnfcarga y crea/edita SU clave
python pnf2.py carga-docente-abrir carga_14555666_barinas_2025.pnfcarga `
    --confirmar --notas "Carga recibida"

# 5. La UNIVERSIDAD lee sin la clave del docente y carga los DBF
python pnf2.py carga-docente-leer-uc carga_14555666_barinas_2025.pnfcarga
python pnf2.py carga-docente-importar carga_14555666_barinas_2025.pnfcarga `
    --sede barinas --aplicar
```

Cómo funciona el sobre `.pnfcarga`:

- El **contenido** va cifrado con AES-256-GCM.
- La clave de contenido se envuelve dos veces: con **RSA-OAEP-SHA256** para la
  universidad y con **PBKDF2-HMAC-SHA256 (600.000 iteraciones) + AES-GCM** para
  el docente (su clave la elige él).
- La **asignación** (sede, período, docente, secciones) va firmada con
  **Ed25519** por la universidad y es inmutable para el docente; el docente solo
  edita su `respuesta` y sus `notas`, y firma el contenido con su propia clave.
- La universidad detecta cualquier alteración (firma inválida o copia pública
  que no coincide con el contenido descifrado).

Dependencia opcional:

```powershell
python -m pip install cryptography
```

Variables de entorno útiles: `PNFPY_DATOS` (carpeta de sedes),
`PNFPY_LLAVES` (llaves institucionales), `PNFPY_DOCENTES` (registro de huellas
de docentes) y `PNFPY_CLAVE_UC` (protege las llaves RSA/Ed25519 con contraseña).

Toda escritura en DBF guarda antes una copia en `DATA\_respaldos\` y deja un
evento en `DATA\_multiusuario\eventos.log`; los comandos nuevos son
**vista previa** por defecto (`--previa` / sin `--aplicar`).

---

## Pensumes y unidades curriculares

Un **pensum** (plan de estudio) es un registro de `PNF.DBF` (código, nombre,
créditos y títulos) más sus unidades curriculares en `UFO.DBF`. El código del
PNF identifica el plan (`8EK2020`, `5B2011AA`, `5B2008PI`, …) y la `UFO_CLAVE`
se forma automáticamente con `PNF_CODIGO` rellenado a 8 caracteres + el código
de la UC (máximo 20).

```powershell
cd pnfPY

# Consultar (no escriben nada)
python pnf2.py pensum-listar --sede barinas
python pnf2.py pensum-ucs --sede barinas --pnf 8EK2020

# Crear un plan de estudio
python pnf2.py pensum-alta --sede barinas --codigo 1ZZ2026 `
    --nombre "P.N.F. EN PRUEBA" --uc-tsu 110 --uc-ing 195 `
    --titulo-ing "INGENIERO DE PRUEBA" --previa

# Corregir un plan (el código NO se puede cambiar)
python pnf2.py pensum-actualizar --sede barinas --codigo 1ZZ2026 `
    --campo nombre="P.N.F. EN PRUEBA 2026" --campo uc_tsu=112

# Crear y editar unidades curriculares
python pnf2.py uc-alta --sede barinas --pnf 1ZZ2026 --codigo Z-UC-001 `
    --nombre "UNIDAD DE PRUEBA" --trayecto 1 --hta 3 --hti 2 --htt 5 --uc 4 --previa
python pnf2.py uc-actualizar --sede barinas --pnf 1ZZ2026 --codigo Z-UC-001 `
    --campo nombre="UNIDAD DE PRUEBA EDITADA" --campo hti=3 --campo htt=6
```

Campos admitidos en `pensum-actualizar`: `nombre`, `abreviacion`, `cargo`,
`uc_ing`, `uc_tsu`, `titulo_tsu`, `titulo_ing`, `estado`.

Campos admitidos en `uc-actualizar`: `nombre`, `trayecto`, `trayecto_letra`,
`tramo`, `hta`, `hti`, `htt`, `semanas`, `uc`, `tipo`, `habilitada`,
`preladora`, `socio`, `per`, `trama_carga`, `hmg_clave`.

El trayecto numérico se convierte solo a su letra (`0→A`, `1→B`, `2→C`,
`3→E`, `4→F`, `5→G`, `9→D`). El código del PNF y el de la UC son inmutables
porque `INS`, `SEA` y `CC` los referencian: para cambiarlos hay que dar de alta
uno nuevo. Si `HTA + HTI` no coincide con `HTT`, el comando avisa pero permite
la escritura (hay un caso así en los datos legados).

---

## Revisión de notas

La pestaña **Revisión de notas** de `python pnf2.py` (sin argumentos) compara
el `INS####.DBF` de un corte con la planilla cifrada del docente **sin escribir
nada**. Muestra nota actual, nota de la planilla, asistencia y el estado de cada
fila (`OK`, `nota diferente`, `sin nota`, `sin inscripción`, `duplicado`, `UC no
existe`), más el promedio ponderado del corte. Al hacer doble clic en una fila
se abre el historial de ese estudiante.

También funciona por consola:

```powershell
cd pnfPY
python pnf2.py revision-notas --sede barinas --periodo 2025
python pnf2.py revision-notas --sede barinas --planilla "C:\ruta\planilla.xlsx" `
    --csv "C:\ruta\revision.csv"
```

Para **grabar** las notas revisadas se usa el flujo ya existente, que sigue
pidiendo vista previa y haciendo respaldo antes de escribir:

```powershell
python pnf2.py importar-carga "C:\ruta\planilla.xlsx" --sede barinas --previa
python pnf2.py importar-carga "C:\ruta\planilla.xlsx" --sede barinas
```

`NOTA` es un campo `N6.2`, así que los decimales (por ejemplo `14.75`) se
conservan tanto en la revisión como en la importación.

---

## Lotes de reportes (notas, constancias y promedios)

La pestaña **Lotes y reportes** de `python pnf2.py` (sin argumentos) genera en
una sola corrida, y **sin modificar los DBF**, los tres reportes en Excel
(`.xlsx`) y CSV (UTF-8 con BOM, separados por `;`):

* **Listado de notas**: una fila por estudiante y UC del periodo elegido.
* **Constancias**: resumen, detalle y bloques imprimibles por estudiante.
* **Promedios**: ranking global, por sede y por PNF.

También funciona por consola:

```powershell
cd pnfPY

# Una sede y un periodo, los tres reportes
python pnf2.py lotes --sede barinas --periodo 2025 --pnf 8EK2020

# Todas las sedes, ultimo periodo de cada una
python pnf2.py lotes --sede todas --tipos notas,constancias,promedios

# Solo una lista de cedulas (CSV/TXT con una cedula por linea o columna CEDULA)
python pnf2.py lotes --sede todas --cedulas "C:\ruta\cedulas.csv" `
    --salida "C:\ruta\lote"
```

Opciones principales:

| Opción | Descripción |
| --- | --- |
| `--sede` | `todas` (por defecto) o lista separada por comas (`barinas,pedraza`). |
| `--tipos` | `notas`, `constancias`, `promedios` (por defecto los tres). |
| `--periodo` | Periodo del listado de notas. Vacío = último de cada sede; `todos` = todos. |
| `--pnf` | Código de PNF a filtrar (opcional). |
| `--cedulas` | CSV/TXT con cédulas; limita todos los reportes a esas personas. |
| `--salida` | Carpeta de salida. Por defecto `pnfPY/reportes/<fecha_hora>`. |
| `--max-constancias` | Máximo de bloques imprimibles por libro (por defecto 300). |
| `--sin-intersemestral` | No incluir los `INS####I.DBF` en el historial. |

Reglas aplicadas (las mismas de `core/historial.py` y del sistema legado):

* Nota mínima **12** general y **16** para el **PROYECTO** (`UFO.TIPO = 'P'`).
* Por cada UC se toma la última nota; si aprobó alguna vez, la última aprobada.
* **Promedio general**: UC con nota. **Promedio de aprobadas**: solo aprobadas.
  **Promedio de cursadas**: todas; las sin nota cuentan como 0 (criterio legado).
* En varias sedes el historial de una cédula se une: para cada UC gana la
  versión aprobada y, entre iguales, la más reciente. El estudiante se asigna a
  la sede de su inscripción más reciente.

Archivos generados (según los tipos pedidos):

```
lote_AAAAMMDD_HHMMSS.xlsx
listado_notas.csv
constancias_resumen.csv
constancias_detalle.csv
promedios.csv
```

Si hay más estudiantes que `--max-constancias`, el Excel incluye igual el
resumen y los CSV con el detalle, pero omite los bloques imprimibles de
constancias para no crear un libro inmanejable.

---

## Regenerar el repositorio

```powershell
git init
git add .
git commit -m "Inicio: reversa de pnf.exe (Harbour) y reimplementacion pnfPY"
git branch -M main
git remote add origin https://github.com/ryuhen/UPTBJFRPNF.git
git push -u origin main
```
