FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8000
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY fgraf_mcp ./fgraf_mcp

# Keyrir ekki sem root
RUN useradd --uid 10001 --no-create-home app
USER 10001

EXPOSE 8000
CMD ["python", "-m", "fgraf_mcp"]
