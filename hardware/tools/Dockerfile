# Two images: the default one designs and checks (KiCad, build123d, PrusaSlicer), target firmware compiles (PlatformIO).
FROM kicad/kicad:10.0.9 AS base
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv && rm -rf /var/lib/apt/lists/*

FROM base AS cad
RUN python3 -m venv /opt/cad && /opt/cad/bin/pip install --no-cache-dir build123d==0.15.0

FROM base AS firmware
ENV PLATFORMIO_CORE_DIR=/opt/pio-core PATH=/opt/pio/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
RUN python3 -m venv /opt/pio && /opt/pio/bin/pip install --no-cache-dir platformio==6.2.0
# Building an empty sketch stores the compiler in the image, so later builds work offline.
RUN mkdir -p /tmp/warm/src && cd /tmp/warm \
    && printf '[env:c3]\nplatform = espressif32@9.0.0\nboard = esp32-c3-devkitm-1\nframework = arduino\n' > platformio.ini \
    && printf '#include <Arduino.h>\nvoid setup() {}\nvoid loop() {}\n' > src/main.cpp \
    && /opt/pio/bin/pio run -j 4 && rm -rf /tmp/warm && chown -R 1000:1000 /opt/pio-core
USER 1000
WORKDIR /work

FROM base
RUN apt-get update && apt-get install -y --no-install-recommends prusa-slicer libgl1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=cad /opt/cad /opt/cad
ENV PATH=/opt/cad/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
USER 1000
WORKDIR /work
