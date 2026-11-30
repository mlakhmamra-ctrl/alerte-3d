@echo off
rem Scene 2 : la meme simulation en vue generale, avec les explications XAI (enregistrement, sans Docker, sans LLM).
rem La scene s arrete a chaque moment explique : Espace pour continuer. Voir docs\scenes\scene_rumeur.md
rem Autre emplacement de Godot :  set GODOT=C:\chemin\Godot.exe   avant de lancer ce fichier.
cd /d "%~dp0"
if not defined GODOT set "GODOT=%~dp0..\Godot_v4.7.2-stable_win64.exe"
if not exist "%GODOT%" (
  echo Godot introuvable : %GODOT%
  echo Indiquez son emplacement :  set GODOT=C:\chemin\Godot.exe
  pause
  exit /b 1
)
python tools\rejouer_3d.py data\runs\scene_rumeur.jsonl --explications data\runs\scene_rumeur_explications.json --fin 09:30 --vitesse 10 --godot "%GODOT%"
if errorlevel 1 pause
