FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --timeout 120 --retries 10 -r requirements.txt

COPY app/ ./app/

# Контейнер работает от root: ему нужен доступ к /var/run/docker.sock,
# GID которого зависит от хоста. Сам контейнер не публикует портов и работает
# только во внутренней сети llm-stack-net.
ENTRYPOINT ["python", "-u", "app/discovery.py"]
