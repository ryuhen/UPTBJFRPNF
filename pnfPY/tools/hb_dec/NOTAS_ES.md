# hb_dec — decompilador de Harbour/xHarbour (uso local)

Copia de trabajo de [KasperskyLab/hb_dec](https://github.com/KasperskyLab/hb_dec),
la herramienta de ingeniería inversa que se probó para reconstruir el p-code
de `pnf.exe` (Sistema Juan, Harbour + HMG, i386).

> hb_dec se distribuye bajo GNU GPL v2 (ver `GNU GPL v2.txt`). Esta copia se
> conserva solo como herramienta de análisis local; no forma parte del
> programa `pnfPY` ni se usa en tiempo de ejecución.

## Cómo se compiló aquí

Harbour 3.x para Windows requiere un compilador C. En este equipo se usó
`ziglang` (que trae `zig cc`) para no instalar MinGW/BCC:

```bat
python -m pip install ziglang
set PATH=%LOCALAPPDATA%\Programs\Python\Python3x\Scripts;%PATH%
cd pnfPY\tools\hb_dec
:: Genera los encabezados de Harbour y compila con zig cc:
build_hb_dec.bat
```

`build_hb_dec.bat` es solo una ayuda: si Harbour está instalado, basta con

```bat
hbmk2 hb_dec.cpp harbour_decompiler.cpp harbour_helper.cpp pe_helper.cpp writer.cpp -ohb_dec.exe
```

## Estado sobre `pnf.exe`

`hb_dec.exe` **no logra decompilar `pnf.exe`**. El binario legado:

* está compilado con xHarbour/Harbour + HMG (i386),
* no incluye la firma `CPPdebugHook` que `hb_dec` usa para localizar la tabla
  de símbolos,
* en cambio sí expone `hb_vmExecute` y `hb_symb`.

Resultado: `hb symbols find error` y salida vacía.

Por eso el mapa de módulos/procedimientos de `pnf.exe` se reconstruye con
`reversa_pnf.py` (analiza la tabla de símbolos y las cadenas `.prg` en claro),
cuya salida queda en `CASRCE2026\_reversa\`.

## Uso

```bat
hb_dec.exe <archivo.exe> [salida.txt]
```

Solo tiene sentido con ejecutables Harbour que incluyan la tabla de depuración.
