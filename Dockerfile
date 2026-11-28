# Coloque este Dockerfile na raiz configurada como Root Directory no Render,
# no mesmo nível da pasta app/ e do requirements.txt.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# LibreOffice é um programa do sistema operacional, não uma biblioteca pip.
# O backend usa o executável `libreoffice` para converter DOCX em PDF.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-writer \
    fonts-liberation \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
