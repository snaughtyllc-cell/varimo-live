# Licence authority only: no ffmpeg, no Node, no rendering.
# Small so it deploys fast and does not move when Studio does.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    VARIANT_LICENCE_DATA=/data \
    PORT=8080

WORKDIR /app
COPY pyproject.toml ./
COPY variant_maker ./variant_maker

RUN pip install --no-cache-dir ".[server]"

VOLUME ["/data"]
EXPOSE 8080
CMD ["python", "-m", "variant_maker.server.licence_service"]
