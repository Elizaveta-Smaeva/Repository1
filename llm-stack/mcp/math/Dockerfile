FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir --timeout 120 --retries 10 "mcp[cli]==1.10.1" "pydantic==2.11.9"

COPY server.py .

# Минимум привилегий: сервер не пишет файлы, только вычисляет
RUN useradd --uid 1000 mcp
USER mcp

EXPOSE 9090
ENTRYPOINT ["python", "server.py"]
