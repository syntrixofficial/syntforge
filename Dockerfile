# syntax=docker/dockerfile:1
# Targets: api (small) and worker (carries the engineering toolchain).

FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npx ng build

FROM python:3.13-slim AS api
RUN useradd --uid 10001 --create-home syntforge
WORKDIR /srv
COPY engine/ engine/
COPY api/ api/
RUN pip install --no-cache-dir ./engine "./api[vercel]"
COPY --from=web /web/dist/web/browser /srv/web
ENV SF_WEB_DIR=/srv/web PYTHONUNBUFFERED=1
WORKDIR /srv/api
USER syntforge
EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import os, urllib.request as u; u.urlopen(f'http://localhost:{os.environ.get(\"PORT\", 8000)}/healthz', timeout=3)"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --proxy-headers"]

# KiCad's 3D library is 4.6 GB. The catalogue uses about 25 parts of it.
FROM ubuntu:26.04 AS models
RUN apt-get update && apt-get install -y --no-install-recommends kicad-footprints kicad-packages3d python3
COPY deploy/pick_models.py /
COPY engine/syntforge /engine
RUN python3 /pick_models.py /engine /usr/share/kicad /models

# ESP-IDF, compiler and emulator, without the history, the documentation and the libraries for other chips.
FROM ubuntu:26.04 AS esp
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates unzip xz-utils python3 python3-venv
ARG IDF=5.5.1
ARG CROSSTOOL=14.2.0_20241119
ARG QEMU=9.2.2-20250817
RUN set -eux; g=https://github.com/espressif; mkdir -p /opt/esp/tc /opt/esp/rom; cd /opt/esp; \
    curl -fsSLo idf.zip $g/esp-idf/releases/download/v$IDF/esp-idf-v$IDF.zip; \
    unzip -q idf.zip -x "*/.git/*" "esp-idf-v$IDF/examples/*" "esp-idf-v$IDF/docs/*"; rm idf.zip; \
    mv esp-idf-v$IDF idf; rm -rf idf/.git; echo v$IDF > idf/version.txt; \
    curl -fsSL $g/crosstool-NG/releases/download/esp-$CROSSTOOL/riscv32-esp-elf-$CROSSTOOL-x86_64-linux-gnu.tar.xz | tar xJ -C tc \
      --exclude=riscv32-esp-elf/picolibc --exclude=riscv32-esp-elf/bin/riscv32-esp-elf-lto-dump; \
    find tc -type d -name "rv32*" -path "*/lib/*" ! -name "rv32imc_zicsr_zifencei" -prune -exec rm -rf {} +; \
    curl -fsSL $g/qemu/releases/download/esp-develop-$QEMU/qemu-riscv32-softmmu-esp_develop_$(echo $QEMU | tr - _)-x86_64-linux-gnu.tar.xz | tar xJ; \
    curl -fsSL $g/esp-rom-elfs/releases/download/20241011/esp-rom-elfs-20241011.tar.gz | tar xz -C rom; \
    python3 -m venv py; py/bin/pip install --no-cache-dir -r idf/tools/requirements/requirements.core.txt

# Ubuntu 26.04 ships KiCad 9, whose command line runs the real ERC and DRC.
FROM ubuntu:26.04 AS worker
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      kicad kicad-symbols kicad-footprints openscad \
      gcc-avr avr-libc make cppcheck g++ libsimavr-dev libelf-dev \
      python3 python3-venv cmake ninja-build ccache git ca-certificates \
      libusb-1.0-0 libslirp0 libpixman-1-0 libsdl2-2.0-0 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=esp /opt/esp /opt/esp
COPY --from=models /models /usr/share/kicad/3dmodels
COPY deploy/esp-env.sh /opt/esp/env.sh
COPY deploy/syntforge-worker /usr/local/bin/syntforge-worker
RUN useradd --uid 10001 --create-home syntforge
WORKDIR /srv
COPY engine/ engine/
COPY api/ api/
RUN g++ -O3 -std=c++17 -o /usr/local/bin/sfroute engine/native/sfroute.cpp \
    && python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir ./engine "./api[vercel]"
ENV PATH=/opt/venv/bin:$PATH SYNTFORGE_ROUTER=/usr/local/bin/sfroute SYNTFORGE_KICAD_PYTHON=/usr/bin/python3 \
    SYNTFORGE_TOOL_HOME=/tmp CCACHE_DIR=/var/cache/ccache PYTHONUNBUFFERED=1
# Build machines started on demand may run as another user, so the shared folders are writable like /tmp.
RUN install -d -m 1777 /var/cache/ccache && install -d -o syntforge /var/lib/syntforge
WORKDIR /srv/api
USER syntforge
CMD ["syntforge-worker"]
