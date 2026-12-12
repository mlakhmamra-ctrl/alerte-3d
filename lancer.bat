@echo off
rem Lance Kafka, Ollama, PostgreSQL, la simulation et la passerelle. Ensuite : ouvrir godot\project.godot dans Godot et appuyer sur F5.
rem   lancer.bat        avec les vrais modeles sur le processeur (premier lancement : telechargement d environ 6 Go)
rem   lancer.bat gpu    avec les vrais modeles, calcules sur la carte graphique NVIDIA
rem   lancer.bat demo   demo en direct sur la carte NVIDIA, acceleree x5 (09:00 -> 10:00 en 12 min)
rem   lancer.bat api    sans Ollama : les agents LLM utilisent les API de LLM_BACKENDS (cles dans .env)
rem   lancer.bat faux   sans modele, avec le faux LLM de test (ne pas presenter comme des resultats LLM)
cd /d "%~dp0"
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker ne repond pas : lancez Docker Desktop puis recommencez.
  pause
  exit /b 1
)
set "VARIANTE="
if /i "%1"=="gpu"  set "VARIANTE=-f docker/gpu.yml"
if /i "%1"=="demo" set "VARIANTE=-f docker/gpu.yml -f docker/demo.yml"
if /i "%1"=="api"  set "VARIANTE=-f docker/api.yml"
if /i "%1"=="faux" set "VARIANTE=-f docker/faux.yml"
docker compose -f docker-compose.yml %VARIANTE% up --build
pause
