@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo === 1/3  Instalando as dependencias ===
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto erro

set "ICONE="
if exist "icone.ico" (
    set "ICONE=--icon icone.ico"
    echo Usando o icone: icone.ico
) else (
    echo Sem icone.ico nesta pasta: o executavel usara o icone padrao.
)

echo.
echo === 2/3  Gerando o executavel (pode levar alguns minutos) ===
python -m PyInstaller --noconfirm --clean --onefile --windowed --name BaixaXML %ICONE% --collect-all ttkbootstrap --copy-metadata ttkbootstrap --hidden-import PIL._tkinter_finder run.py
if errorlevel 1 goto erro

echo.
echo === 3/3  Pronto! ===
echo O executavel esta em: %~dp0dist\BaixaXML.exe
pause
exit /b 0

:erro
echo.
echo Algo deu errado. Leia a mensagem acima e, se precisar, copie e envie para analise.
pause
exit /b 1
