"""FastAPI主应用"""

import asyncio
import sys
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from ..config import get_settings, validate_config, print_config
from .routes import trip, poi, map as map_routes

# 获取配置
settings = get_settings()

# 创建FastAPI应用
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="基于 LangGraph 的智能旅行规划助手 API",
    docs_url="/docs",
    redoc_url="/redoc"
)

# 配置CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """记录每个 HTTP 请求（立即刷新，便于在控制台观察）。"""
    start = time.perf_counter()
    print(f"→ {request.method} {request.url.path}", flush=True)
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    print(f"← {response.status_code} {request.url.path} ({elapsed:.2f}s)", flush=True)
    return response

# 注册路由
app.include_router(trip.router, prefix="/api")
app.include_router(poi.router, prefix="/api")
app.include_router(map_routes.router, prefix="/api")


@app.on_event("startup")
async def startup_event():
    """应用启动事件"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)

    print("\n" + "=" * 60, flush=True)
    print(f"🚀 {settings.app_name} v{settings.app_version}", flush=True)
    print("=" * 60, flush=True)

    print_config()

    try:
        validate_config()
        print("\n✅ 配置验证通过", flush=True)
    except ValueError as e:
        print(f"\n❌ 配置验证失败:\n{e}", flush=True)
        print("\n请检查 server/.env 并确保所有必要的配置项都已设置", flush=True)
        raise

    # 后台预加载 LangGraph / MCP，避免首个请求长时间阻塞且无日志
    asyncio.create_task(asyncio.to_thread(_warmup_trip_planner))

    print("\n" + "=" * 60, flush=True)
    print("📚 API文档: http://localhost:8000/docs", flush=True)
    print("📖 ReDoc文档: http://localhost:8000/redoc", flush=True)
    print("=" * 60 + "\n", flush=True)


def _warmup_trip_planner() -> None:
    """在后台线程预加载规划器（MCP + LangGraph）。"""
    try:
        print("⏳ 后台预加载 LangGraph 规划器...", flush=True)
        from ..agents.trip_planner_agent import get_trip_planner_agent

        get_trip_planner_agent()
        print("✅ LangGraph 规划器预加载完成", flush=True)
    except Exception as exc:
        print(f"⚠️ LangGraph 规划器预加载失败: {exc}", flush=True)


@app.on_event("shutdown")
async def shutdown_event():
    """应用关闭事件"""
    print("\n" + "="*60)
    print("👋 应用正在关闭...")
    print("="*60 + "\n")


@app.get("/")
async def root():
    """根路径"""
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "status": "running",
        "docs": "/docs",
        "redoc": "/redoc"
    }


@app.get("/health")
async def health():
    """健康检查"""
    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version
    }


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        "app.api.main:app",
        host=settings.host,
        port=settings.port,
        reload=True
    )

