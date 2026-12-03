FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir --timeout 120 --retries 10 "mcp[cli]==1.10.1" "pydantic==2.11.9"

COPY server.py .

RUN useradd --uid 1000 mcp && mkdir -p /data && chown mcp:mcp /data
USER mcp

EXPOSE 9091
VOLUME ["/data"]
ENTRYPOINT ["python", "server.py"]
