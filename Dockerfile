# Two stages: Node builds the web UI, then only its static output is copied
# into the small Python image that runs the gateway. The final image has no
# Node, no node_modules, and serves the UI and the API from one address.

# --- Stage 1: build the web UI ---------------------------------------------
FROM node:20-slim AS web
WORKDIR /web
# package files first, so `npm ci` is cached until the dependencies change
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- Stage 2: the gateway ---------------------------------------------------
FROM python:3.11-slim

WORKDIR /app

# requirements.txt changes far less often than the code, so copying it on its
# own lets Docker reuse the (slow) pip install layer on most rebuilds.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# app/core/frontend.py looks for /app/frontend/dist
COPY --from=web /web/dist ./frontend/dist

EXPOSE 8000

# 0.0.0.0, not 127.0.0.1: inside a container, binding to localhost would make
# the server unreachable from the host. (docker-compose publishes the port on
# 127.0.0.1 only, so it is still not reachable from your network.)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
