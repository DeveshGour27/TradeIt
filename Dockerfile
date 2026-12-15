FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 10001 studio && mkdir /app/data && chown studio /app/data
COPY pyproject.toml README.md LICENSE providers.yaml ./
COPY src src
COPY strategies strategies
RUN pip install --no-cache-dir ".[hosted,ml]"
USER studio
EXPOSE 8000
CMD ["uvicorn","src.studio.hosted:app","--host","0.0.0.0","--port","8000"]
