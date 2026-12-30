# syntax=docker/dockerfile:1.7
FROM ubuntu:24.04@sha256:71ce974fca8456629225ce15108a7d8907a5a24da3afc1d45936d043dbf0d8eb AS base

ARG DEBIAN_FRONTEND=noninteractive
ENV LC_ALL=C.UTF-8
# Use the frozen Noble release pocket for the shared runtime ABI.
RUN rm /etc/apt/sources.list.d/ubuntu.sources \
    && . /etc/os-release \
    && case "$(dpkg --print-architecture)" in \
         amd64) mirror=http://archive.ubuntu.com/ubuntu ;; \
         arm64) mirror=http://ports.ubuntu.com/ubuntu-ports ;; \
         *) exit 1 ;; \
       esac \
    && echo "deb $mirror $VERSION_CODENAME main universe" > /etc/apt/sources.list

FROM base AS mvs-amd64
COPY data/OpenMVS_Ubuntu_x64.zip /tmp/openmvs.zip
RUN apt-get update && apt-get install -y --no-install-recommends unzip \
    && echo '7104ae1ddd6ca38fbca9e0e4a70b20af59e21e0b497eb7181c864fbf38ca8d00  /tmp/openmvs.zip' | sha256sum -c - \
    && unzip -j /tmp/openmvs.zip InterfaceCOLMAP DensifyPointCloud ReconstructMesh TextureMesh -d /opt/openmvs/bin \
    && mkdir /opt/openmvs/lib

FROM base AS mvs-arm64
ARG MVS_BUILD_THREADS=2
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates git cmake ninja-build g++ pkg-config \
    libboost-iostreams-dev libboost-program-options-dev libboost-serialization-dev libboost-system-dev \
    libeigen3-dev libcgal-dev libopencv-dev libnanoflann-dev libpng-dev libjpeg-dev libtiff-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --branch v2.4.0 --depth 1 --recurse-submodules https://github.com/cdcseacave/openMVS.git /src/openmvs \
    && git clone --branch 2025.07 --depth 1 https://github.com/cnr-isti-vclab/vcglib.git /src/vcglib \
    && cmake -S /src/openmvs -B /build -G Ninja \
       -DCMAKE_BUILD_TYPE=Release -DVCG_ROOT=/src/vcglib \
       -DOpenMVS_USE_CUDA=OFF -DOpenMVS_USE_SSE=OFF -DOpenMVS_USE_CERES=OFF \
       -DOpenMVS_BUILD_VIEWER=OFF -DOpenMVS_USE_PYTHON=OFF -DOpenMVS_USE_BREAKPAD=OFF \
       -DOpenMVS_ENABLE_IPO=OFF -DOpenMVS_ENABLE_TESTS=OFF \
    && cmake --build /build --parallel "$MVS_BUILD_THREADS" \
       --target InterfaceCOLMAP DensifyPointCloud ReconstructMesh TextureMesh \
    && mkdir -p /opt/openmvs/bin /opt/openmvs/lib \
    && for executable in InterfaceCOLMAP DensifyPointCloud ReconstructMesh TextureMesh; do \
         binary="$(find /build -name "$executable" -type f -executable -print -quit)"; \
         test -n "$binary" && install -s "$binary" "/opt/openmvs/bin/$executable" || exit 1; \
       done \
    && ldd /opt/openmvs/bin/* | awk '$2 == "=>" && $3 ~ /^\// { print $3 }' | sort -u \
       | while read -r library; do \
           case "${library##*/}" in \
             libc.so.*|libm.so.*|libpthread.so.*|librt.so.*|libdl.so.*|libresolv.so.*|libutil.so.*|libanl.so.*|libgcc_s.so.*|libstdc++.so.*|libgomp.so.*) ;; \
             *) cp -H "$library" /opt/openmvs/lib/ ;; \
           esac; \
         done

FROM mvs-${TARGETARCH} AS mvs

FROM base AS runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
    colmap=3.9.1-2build2 ffmpeg python3 python3-numpy python3-scipy python3-opencv python3-pil \
    libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 65534 -g 65534 /app /capture-photos /out \
    && touch /capture-video
COPY --from=mvs /opt/openmvs /opt/openmvs
COPY pipeline/pipeline.py pipeline/frames.py pipeline/geometry.py pipeline/export.py /app/
ENV PATH=/opt/openmvs/bin:$PATH \
    LD_LIBRARY_PATH=/opt/openmvs/lib \
    QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 HOME=/tmp XDG_CACHE_HOME=/tmp
RUN colmap feature_extractor -h > /tmp/colmap-help 2>&1 \
    && grep -q SiftExtraction.use_gpu /tmp/colmap-help \
    && colmap exhaustive_matcher -h > /tmp/colmap-help 2>&1 \
    && grep -q ExhaustiveMatching.block_size /tmp/colmap-help \
    && ldd /opt/openmvs/bin/* > /tmp/mvs-libs \
    && if grep -q 'not found' /tmp/mvs-libs; then cat /tmp/mvs-libs; exit 1; fi \
    && rm -f /tmp/colmap-help /tmp/mvs-libs
USER 65534:65534
WORKDIR /app
ENTRYPOINT ["/usr/bin/python3", "/app/pipeline.py"]
