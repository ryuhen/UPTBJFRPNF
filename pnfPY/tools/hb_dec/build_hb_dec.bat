@echo off
REM =====================================================================
REM  Compila hb_dec.exe (KasperskyLab/hb_dec) en Windows.
REM  Requiere Harbour (hbmk2) o, alternativamente, zig cc + fuentes de
REM  Harbour para los encabezados.
REM =====================================================================
setlocal

where hbmk2 >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [1/1] Compilando con hbmk2...
    hbmk2 hb_dec.cpp harbour_decompiler.cpp harbour_helper.cpp pe_helper.cpp writer.cpp -ohb_dec.exe
    if errorlevel 1 goto :error
    echo Listo: hb_dec.exe
    exit /b 0
)

where zig >nul 2>&1
if %ERRORLEVEL%==0 (
    echo hbmk2 no esta instalado.
    echo zig se encontro, pero hb_dec necesita los encabezados de Harbour
    echo ^(hbapi.h, hbvm.h, hbstack.h...) en .\include.
    echo Coloque ahi los encabezados de su instalacion de Harbour y compile
    echo cada .cpp con:
    echo     zig c++ -Iinclude -c harbour_decompiler.cpp
    echo y enlace con:
    echo     zig c++ -o hb_dec.exe *.obj
    exit /b 1
)

echo No se encontro hbmk2 ni zig.
echo Instale Harbour (https://harbour.github.io/) o:
echo     python -m pip install ziglang
goto :error

:error
echo.
echo Fallo la compilacion. Vea NOTAS_ES.md.
exit /b 1
