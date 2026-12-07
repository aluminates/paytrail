FROM node:22-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json ./
RUN npm install --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
RUN pip install uv
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN uv pip install --system -e ".[postgres,s3,audio]"
COPY knowledge ./knowledge
COPY data ./data
COPY sim ./sim
COPY eval ./eval
COPY scripts ./scripts
COPY --from=dashboard /dashboard/dist ./dashboard/dist
RUN python -m data.generate.build
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "paytrail.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
