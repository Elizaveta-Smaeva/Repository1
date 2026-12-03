#!/usr/bin/env python3
"""
Контейнер-хранилище весов модели (llm-stack.role=model).

Скачивает веса модели из Hugging Face (или зеркала HF_ENDPOINT) один раз
в общий volume /models, создаёт файл-маркер готовности (MARKER_FILE),
по которому vLLM понимает, что можно стартовать, и продолжает работать
как хранилище весов (sleep). При повторном запуске скачивание пропускается.
"""
import logging
import os
import subprocess
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
LOG = logging.getLogger("model-download")

REPO = os.environ.get("MODEL_REPO", "Qwen/Qwen2.5-3B-Instruct")
MODEL_DIR = os.environ.get("MODEL_DIR", "/models/" + REPO.split("/")[-1])
MARKER = os.environ.get("MARKER_FILE", "/models/.ready")

os.makedirs(MODEL_DIR, exist_ok=True)

if os.path.exists(MARKER):
    LOG.info("Маркер %s уже существует — веса загружены ранее, скачивание не требуется", MARKER)
else:
    LOG.info("Скачивание %s -> %s", REPO, MODEL_DIR)
    env = dict(os.environ)
    if not env.get("HF_ENDPOINT"):
        env.pop("HF_ENDPOINT", None)
    else:
        LOG.info("Используется зеркало Hugging Face: %s", env["HF_ENDPOINT"])
    subprocess.run(
        [
            "python3", "-c",
            "from huggingface_hub import snapshot_download;"
            f"snapshot_download(repo_id='{REPO}', local_dir='{MODEL_DIR}',"
            " allow_patterns=['*.json','*.safetensors','*.txt','tokenizer*'],"
            " max_workers=8)",
        ],
        check=True,
        env=env,
    )
    # маркер — атомарно, только после успешного скачивания
    with open(MARKER + ".tmp", "w") as f:
        f.write(REPO)
    os.replace(MARKER + ".tmp", MARKER)
    LOG.info("Готово: маркер %s создан — vLLM может стартовать", MARKER)

# Контейнер остаётся жить как хранилище весов
while True:
    time.sleep(3600)
