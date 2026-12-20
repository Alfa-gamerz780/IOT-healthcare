FROM node:22-slim

ENV NODE_ENV=production \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHON_BIN=/opt/venv/bin/python \
    ML_PROJECT_DIR=/app/iot-health-assessment-ml

# Install Python runtime for the ML bridge
RUN apt-get update && \
    apt-get install -y --no-install-recommends python3 python3-venv && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1. Install Python ML dependencies in an isolated virtualenv
COPY iot-health-assessment-ml/requirements.txt ./iot-health-assessment-ml/requirements.txt
RUN python3 -m venv /opt/venv && \
    /opt/venv/bin/pip install --upgrade pip && \
    /opt/venv/bin/pip install -r ./iot-health-assessment-ml/requirements.txt

# 2. Copy ML package and train model inside container so pickle/sklearn versions always match
COPY iot-health-assessment-ml/src ./iot-health-assessment-ml/src
RUN cd /app/iot-health-assessment-ml && /opt/venv/bin/python -m src.iot_health_ml.train

# 3. Install Node.js backend dependencies
COPY iot-healthcare/backend/package.json iot-healthcare/backend/package-lock.json ./iot-healthcare/backend/
WORKDIR /app/iot-healthcare/backend
RUN npm ci --omit=dev

# 4. Copy backend source & static dashboard pages
COPY iot-healthcare/backend/src ./src
COPY iot-healthcare/backend/public ./public

EXPOSE 10000

CMD ["node", "src/server.js"]
