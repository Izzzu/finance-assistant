# Local Accountant in server mode, for Azure Container Apps (behind Easy Auth).
#   docker build -t local-accountant .        (or in Azure: az acr build -t local-accountant:<tag> .)
# Local mode doesn't need this: uv run start.py
FROM python:3.13.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.6.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

WORKDIR /app
# Dependencies first, exactly as locked (hash-checked), without dev tools. Cached until uv.lock changes.
# Only for a local test build on a network that blocks PyPI's file host: pass a package mirror with
#   UV_INDEX_URL=<mirror> docker compose up --build
# That build resolves through the mirror (same versions where it has them). Don't deploy it.
COPY pyproject.toml uv.lock ./
ARG UV_INDEX_URL=
RUN if [ -z "$UV_INDEX_URL" ]; then uv sync --frozen --no-dev --no-install-project; \
    else uv sync --no-dev --no-install-project; fi

COPY app ./app
COPY start.py ./

# Not root. /data holds the working copies of the user databases (the saved copies are in Blob Storage).
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app && mkdir /data && chown app /data
USER 10001

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    ORT_DISABLE_TELEMETRY=1 \
    LOCAL_ACCOUNTANT_MODE=server \
    FINANCE_DATA_DIR=/data
EXPOSE 8765
CMD ["python", "start.py", "--host", "0.0.0.0", "--port", "8765", "--no-browser"]
