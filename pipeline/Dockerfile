FROM ubuntu:24.04@sha256:71ce974fca8456629225ce15108a7d8907a5a24da3afc1d45936d043dbf0d8eb

ARG DEBIAN_FRONTEND=noninteractive
ENV LC_ALL=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
         colmap=3.9.1-2build2 ffmpeg python3 python3-pip \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o 65534 -g 65534 /app /capture-photos /out \
    && touch /capture-video
COPY pipeline/requirements.txt /app/
RUN pip install --no-cache-dir --break-system-packages --only-binary :all: -r /app/requirements.txt
COPY .cache/models/isnet-general-use.onnx /app/isnet-general-use.onnx
RUN echo '60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a  /app/isnet-general-use.onnx' | sha256sum -c - \
    && chmod 644 /app/isnet-general-use.onnx
COPY pipeline/*.py mat/*.py mat/*.png /app/
ENV QT_QPA_PLATFORM=offscreen PYTHONDONTWRITEBYTECODE=1 HOME=/tmp XDG_CACHE_HOME=/tmp
RUN colmap matches_importer -h 2>&1 | grep -q match_list_path \
    && cd /app && python3 -c 'import cv2, fast_simplification, onnxruntime, scipy.ndimage, skimage.measure, mat'
USER 65534:65534
WORKDIR /app
ENTRYPOINT ["/usr/bin/python3", "/app/pipeline.py"]
