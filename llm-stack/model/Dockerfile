FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir --timeout 120 --retries 10 "huggingface_hub[hf_transfer]==0.35.3"

COPY download.py .

ENTRYPOINT ["python", "-u", "download.py"]
