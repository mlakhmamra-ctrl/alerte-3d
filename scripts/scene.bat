@echo off
rem Rejoue une scene enregistree dans Godot, avec ses explications (sans Docker, sans appel a un LLM).
rem La scene s arrete a chaque moment explique : Espace pour continuer.
rem   scripts\scene.bat              scene a 100 habitants (20 avec un LLM), vue generale   (docs\scenes\scene_rumeur_100.md)
rem   scripts\scene.bat 30           scene a 30 habitants (2 avec un LLM), vue generale     (docs\scenes\scene_rumeur.md)
rem   scripts\scene.bat agent [A06]  scene a 30, par les yeux d un habitant (A06 Adam par defaut ; A07 Maya, A09 Ines...)
rem Godot : indiquez son emplacement avec  set GODOT=C:\chemin\Godot.exe  avant de lancer ce fichier.
cd /d "%~dp0.."
if not defined GODOT set "GODOT=%~dp0..\..\Godot_v4.7.2-stable_win64.exe"
if not exist "%GODOT%" (
  echo Godot introuvable : %GODOT%
  echo Indiquez son emplacement :  set GODOT=C:\chemin\Godot.exe
  pause
  exit /b 1
)
if /i "%1"=="agent" goto :agent
if "%1"=="30" (
  python tools\rejouer_3d.py data\runs\scene_rumeur.jsonl --explications data\runs\scene_rumeur_explications.json --fin 09:30 --vitesse 10 --godot "%GODOT%"
) else (
  python tools\rejouer_3d.py data\runs\scene_rumeur_100.jsonl --explications data\runs\scene_rumeur_100_explications.json --fin 09:40 --vitesse 10 --godot "%GODOT%"
)
if errorlevel 1 pause
exit /b

:agent
set "AGENT=%~2"
if "%AGENT%"=="" set "AGENT=A06"
set "TESTS="
if exist "data\runs\scene_rumeur_tests_%AGENT%.json" set "TESTS=--tests data\runs\scene_rumeur_tests_%AGENT%.json"
python tools\rejouer_3d.py data\runs\scene_rumeur.jsonl --suivre %AGENT% %TESTS% --fin 09:30 --vitesse 10 --godot "%GODOT%"
if errorlevel 1 pause
