@echo off
rem Scene 1 : la rumeur vue par les yeux d un habitant (enregistrement, sans Docker, sans LLM).
rem La scene s arrete a chaque decision et l explique : Espace pour continuer. Voir docs\scenes\scene_rumeur.md
rem lancer_agent.bat        : Adam (A06), LLM, avec les resultats des tests
rem lancer_agent.bat A07    : un autre habitant (A07 Maya, A09 Ines, A04 Karim...)
rem Autre emplacement de Godot :  set GODOT=C:\chemin\Godot.exe   avant de lancer ce fichier.
cd /d "%~dp0"
set "AGENT=%~1"
if "%AGENT%"=="" set "AGENT=A06"
if not defined GODOT set "GODOT=%~dp0..\Godot_v4.7.2-stable_win64.exe"
if not exist "%GODOT%" (
  echo Godot introuvable : %GODOT%
  echo Indiquez son emplacement :  set GODOT=C:\chemin\Godot.exe
  pause
  exit /b 1
)
set "TESTS="
if exist "data\runs\scene_rumeur_tests_%AGENT%.json" set "TESTS=--tests data\runs\scene_rumeur_tests_%AGENT%.json"
python tools\rejouer_3d.py data\runs\scene_rumeur.jsonl --suivre %AGENT% %TESTS% --fin 09:30 --vitesse 10 --godot "%GODOT%"
if errorlevel 1 pause
