@echo off
title Chroma Server

set "CHROMA_DATA_DIR=%~dp0data\chroma_db"
if not exist "%CHROMA_DATA_DIR%" mkdir "%CHROMA_DATA_DIR%"

set "CHROMA_DATA_DOCKER=%CHROMA_DATA_DIR:\=/%"

docker rm -f my_ai_chroma >nul 2>nul
docker run --name my_ai_chroma --rm -p 8000:8000 -v "%CHROMA_DATA_DOCKER%:/data" chromadb/chroma:latest
