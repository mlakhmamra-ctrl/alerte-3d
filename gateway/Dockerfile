FROM python:3.12-slim
WORKDIR /app
COPY gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# voix Piper françaises (téléchargées une fois, à la construction de l'image) : « siwis », une seule voix de femme pour le narrateur et la mairie
RUN mkdir voix && python -c "import urllib.request as u; b='https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/fr/fr_FR/'; [u.urlretrieve(b + v + '/medium/fr_FR-' + v + '-medium.onnx' + x, 'voix/fr_FR-' + v + '-medium.onnx' + x) for v in ('siwis',) for x in ('', '.json')]"
# même calcul d'indicateurs que la simulation : une seule source de vérité
COPY sim/indicators.py gateway/main.py ./
CMD ["python", "-u", "main.py"]
