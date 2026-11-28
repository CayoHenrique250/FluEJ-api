FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/fluej

# LibreOffice é um pacote do sistema operacional; pip não o instala.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer \
        fonts-liberation \
        fonts-dejavu-core \
        fontconfig \
    && command -v libreoffice \
    && libreoffice --headless --version \
    && rm -rf /var/lib/apt/lists/*

# Executa a API sem privilégios de root.
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin fluej

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=fluej:fluej . .

USER fluej

# Confirma novamente no container de execução e inicia o FastAPI.
CMD ["sh", "-c", "command -v libreoffice && libreoffice --headless --version && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
