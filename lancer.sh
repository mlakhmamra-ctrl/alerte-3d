#!/bin/sh
# Lance Kafka, Ollama, PostgreSQL, la simulation et la passerelle. Ensuite : ouvrir godot/project.godot dans Godot et appuyer sur F5.
# ./lancer.sh        -> avec les vrais modèles sur le processeur (premier lancement : téléchargement d'environ 6 Go)
# ./lancer.sh gpu    -> avec les vrais modèles, sur la carte graphique NVIDIA
# ./lancer.sh demo   -> démo en direct sur la carte NVIDIA, accélérée ×5 (09:00 -> 10:00 en 12 min)
# ./lancer.sh api    -> sans Ollama : les agents LLM utilisent les API de LLM_BACKENDS (clés dans .env)
# ./lancer.sh faux   -> sans modèle, avec le faux LLM de test (ne pas présenter comme des résultats LLM)
cd "$(dirname "$0")"
if ! docker info >/dev/null 2>&1; then echo "Docker ne répond pas : lancez Docker Desktop puis recommencez."; exit 1; fi
case "$1" in
  gpu)  set -- -f docker/gpu.yml ;;
  demo) set -- -f docker/gpu.yml -f docker/demo.yml ;;
  api)  set -- -f docker/api.yml ;;
  faux) set -- -f docker/faux.yml ;;
  *)    set -- ;;
esac
docker compose -f docker-compose.yml "$@" up --build
