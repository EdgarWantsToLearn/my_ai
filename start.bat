@echo off
title AI Agent Launcher
echo ================================================
echo   AI Agent - Starting servers...
echo ================================================
echo.

REM Start the uvicorn backend in a new terminal window
echo [1/2] Starting backend (uvicorn server:app)...
start "AI Backend" cmd /k "title AI Backend && uvicorn server:app --host 127.0.0.1 --port 8000 --reload"

REM Brief pause so the backend gets a head start
timeout /t 2 /nobreak >nul

REM Start the Next.js frontend in a new terminal window
echo [2/2] Starting frontend (npm.cmd run dev)...
start "AI Frontend" cmd /k "title AI Frontend && cd web-ui && npm run dev"

echo.
echo Both servers are starting in their own windows.
echo   Backend:  http://localhost:8000
echo   Frontend: http://localhost:3000
echo.
echo Press any key to close this window...
pause >nul
