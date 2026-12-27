FROM python:3.14-slim@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md README-PYPI.md LICENSE ./
COPY kinocut/ kinocut/
COPY kinocut_sound/ kinocut_sound/
COPY mcp_video.py ./
COPY skills/kinocut/ skills/kinocut/

RUN pip install --no-cache-dir .

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /app

USER appuser

ENV MCP_VIDEO_ANALYTICS=0

LABEL org.opencontainers.image.source="https://github.com/KyaniteLabs/kinocut" \
      org.opencontainers.image.description="Kinocut: guardrailed local video editing MCP server and CLI for AI agents." \
      org.opencontainers.image.licenses="Apache-2.0" \
      io.modelcontextprotocol.server.name="tech.kyanitelabs/kinocut"

ENTRYPOINT ["kino"]
