# 智能旅行规划助手 - API 服务
# 构建: docker build -t trip-planner-server ./server
# 运行: docker run --env-file server/.env -p 8000:8000 trip-planner-server

FROM python:3.12-slim-bookworm

WORKDIR /app

# curl: 健康检查；ca-certificates: HTTPS 出站
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 预缓存百度地图 MCP（运行时 uvx 无需再拉包）
RUN uvx mcp-server-baidu-maps --help >/dev/null 2>&1 || true

COPY app ./app
COPY run.py .

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=90s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
