# The 3D worker for a Jetson Nano with JetPack 4.6. The NVIDIA runtime adds the CUDA, TensorRT and
# video decoder libraries of the host, so the image must keep the same Ubuntu release as the host.
FROM ubuntu:18.04
RUN apt-get update && apt-get install -y --no-install-recommends bubblewrap ffmpeg python3 \
    gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
    && rm -rf /var/lib/apt/lists/*
# Only the plugins frames.py uses. Scanning all NVIDIA plugins without a desktop crashes the decoder at exit.
RUN mkdir -p /vt3d/gst && cd /vt3d/gst && \
    for name in coreelements videorate isomp4 videoparsersbad nvvideo4linux2 nvvidconv; do \
    ln -s "/usr/lib/aarch64-linux-gnu/gstreamer-1.0/libgst$name.so" .; done
ENV NVIDIA_VISIBLE_DEVICES=all NVIDIA_DRIVER_CAPABILITIES=all
# From rarely to often changed, so an update only rebuilds the last layers.
COPY bundle /vt3d/bundle
COPY models /vt3d/models
COPY gpu /vt3d/gpu
COPY pipeline /vt3d/pipeline
COPY server/server.py server/worker.py /vt3d/server/
ENTRYPOINT ["nice", "-n", "10", "python3", "-B", "/vt3d/server/worker.py", \
    "--pipeline", "/vt3d/pipeline/run-jetson.sh", "--work-dir", "/work"]
CMD ["--presets", "fast", "preview", "detail"]
