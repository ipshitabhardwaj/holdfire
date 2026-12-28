@echo off
cd /d "%~dp0"
if not exist "%USERPROFILE%\.holdfire-env.bat" (echo Missing %USERPROFILE%\.holdfire-env.bat - see README.md, section Web demo. && pause && exit /b 1)
call "%USERPROFILE%\.holdfire-env.bat"
call "%USERPROFILE%\.holdfire-venv\Scripts\activate.bat"
set HOLDFIRE_GMAIL=real
docker compose up -d --wait db
if errorlevel 1 (echo Start Docker Desktop, then try again. && pause && exit /b 1)
holdfire web-demo
pause
