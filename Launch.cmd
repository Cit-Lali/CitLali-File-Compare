@echo off
setlocal
set "MY_FILECOMPARE_PYTHON=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%MY_FILECOMPARE_PYTHON%" (
    echo The project Python environment was not found.
    echo Follow the setup instructions in README.md.
    pause
    exit /b 1
)

pushd "%~dp0" || exit /b 1
start "" "%MY_FILECOMPARE_PYTHON%" "%~dp0app.py" %*
set "MY_FILECOMPARE_EXIT=%ERRORLEVEL%"
popd
exit /b %MY_FILECOMPARE_EXIT%
