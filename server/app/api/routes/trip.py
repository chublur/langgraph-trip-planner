"""旅行规划API路由"""

import asyncio

from fastapi import APIRouter, HTTPException
from ...models.schemas import (
    TripRequest,
    TripPlanResponse,
)
from ...agents.trip_planner_agent import get_trip_planner_agent
from ...services.llm_service import MAX_PLAN_RETRIES

router = APIRouter(prefix="/trip", tags=["旅行规划"])


@router.post(
    "/plan",
    response_model=TripPlanResponse,
    summary="生成旅行计划",
    description="根据用户输入的旅行需求,生成详细的旅行计划"
)
async def plan_trip(request: TripRequest):
    """
    生成旅行计划

    LangGraph / MCP / LLM 均为同步阻塞调用，必须放到线程池执行，
    否则会卡死 FastAPI 事件循环，表现为控制台无日志、/health 无响应。
    """
    try:
        print(f"\n{'=' * 60}", flush=True)
        print("📥 收到旅行规划请求:", flush=True)
        print(f"   城市: {request.city}", flush=True)
        print(f"   日期: {request.start_date} - {request.end_date}", flush=True)
        print(f"   天数: {request.travel_days}", flush=True)
        print(f"{'=' * 60}\n", flush=True)

        print("🔄 获取 LangGraph 规划器实例...", flush=True)
        planner = await asyncio.to_thread(get_trip_planner_agent)

        print("🚀 开始执行 LangGraph 工作流（后台线程）...", flush=True)
        trip_plan = await asyncio.to_thread(planner.plan_trip, request)

        print("✅ 旅行计划生成成功,准备返回响应\n", flush=True)

        return TripPlanResponse(
            success=True,
            message="旅行计划生成成功",
            data=trip_plan
        )

    except Exception as e:
        print(f"❌ 生成旅行计划失败: {str(e)}", flush=True)
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"生成旅行计划失败: {str(e)}"
        )


@router.get(
    "/health",
    summary="健康检查",
    description="检查旅行规划服务是否正常"
)
async def health_check():
    """健康检查（轻量接口，不触发规划器初始化）。"""
    return {
        "status": "healthy",
        "service": "trip-planner",
        "engine": "langgraph",
        "workflow": ["fetch_context", "plan_trip", "validate", "fallback"],
        "max_plan_retries": MAX_PLAN_RETRIES,
    }
