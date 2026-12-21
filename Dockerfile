FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update && apt-get install -y --no-install-recommends nodejs ffmpeg libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Pre-fetch OpenCV Zoo YuNet + SFace ONNX models (~39MB total) for 0-token local face recognition.
# Validates non-LFS binary size; if unavailable at build time, app falls back cleanly to Option 1 Vision thumbnails.
RUN mkdir -p /app/models \
    && (curl -fsSL --retry 2 --max-time 60 \
         "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" \
         -o /app/models/face_detection_yunet_2023mar.onnx \
         && [ "$(wc -c < /app/models/face_detection_yunet_2023mar.onnx)" -gt 100000 ] \
         && ! head -c 32 /app/models/face_detection_yunet_2023mar.onnx | grep -q "git-lfs" \
         || rm -f /app/models/face_detection_yunet_2023mar.onnx) \
    && (curl -fsSL --retry 2 --max-time 120 \
         "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx" \
         -o /app/models/face_recognition_sface_2021dec.onnx \
         && [ "$(wc -c < /app/models/face_recognition_sface_2021dec.onnx)" -gt 20000000 ] \
         && ! head -c 32 /app/models/face_recognition_sface_2021dec.onnx | grep -q "git-lfs" \
         || rm -f /app/models/face_recognition_sface_2021dec.onnx)

COPY baileys_worker/package.json baileys_worker/package-lock.json ./baileys_worker/
RUN cd baileys_worker && npm ci --omit=dev

COPY . .

ENV PYTHONUNBUFFERED=1
ENV UDO_FACE_MODELS_DIR=/app/models
EXPOSE 8766

CMD ["python", "main_baileys.py", "--cloud"]
