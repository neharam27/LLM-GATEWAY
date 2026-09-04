# The gateway's own container image. Kept deliberately simple — a single
# stage is enough here since we have no compiled dependencies or build
# step; a multi-stage build would add complexity without benefit for a
# pure-Python FastAPI service like this one.

FROM python:3.11-slim

WORKDIR /app

# Copy requirements first, separately from the rest of the source code.
# This is a deliberate layer-caching optimization: Docker caches each
# instruction as a layer, and only re-runs a layer if its inputs changed.
# Since requirements.txt changes far less often than application code,
# this ordering means `docker build` skips the (slow) pip install step on
# every rebuild where you only edited a .py file — only requirements.txt
# changes invalidate that cached layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Now copy the actual application code.
COPY app ./app

EXPOSE 8000

# 0.0.0.0, not 127.0.0.1 — inside a container, binding to localhost only
# would make the server unreachable from OUTSIDE the container (i.e. from
# your host machine, or from other containers on the same Docker network).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
