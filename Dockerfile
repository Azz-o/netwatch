# syntax=docker/dockerfile:1

# ---------- Stage 1: Dependency Builder ----------
FROM python:3.12-slim AS builder

WORKDIR /build

COPY requirements.txt .
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt


# ---------- Stage 2: Lean Production Runtime ----------
FROM python:3.12-slim AS prod

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NETWATCH_DB_URL="sqlite:////app/data/netwatch.db"

WORKDIR /app

# libpcap0.8 for Scapy L2 frames; libcap2-bin grants CAP_NET_RAW to Python for non-root execution
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpcap0.8 libcap2-bin \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /wheels /wheels
COPY requirements.txt .
RUN pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
    && rm -rf /wheels

# Grant raw socket capability to the real Python binary so non-root user can run ARP & ICMP
RUN setcap cap_net_raw+ep "$(readlink -f /usr/local/bin/python3)" \
    && useradd --create-home --uid 1000 --shell /usr/sbin/nologin netwatch \
    && mkdir -p /app/data

COPY app ./app
COPY frontend ./frontend
COPY scripts ./scripts
COPY tests/fixtures ./tests/fixtures

RUN chown -R netwatch:netwatch /app

USER netwatch

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]


# ---------- Stage 3: Development & Testing ----------
FROM prod AS dev

USER root

COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt

COPY . .

CMD ["pytest"]

