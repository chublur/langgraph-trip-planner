"""基于 LangGraph 的旅行规划工作流"""

import json
import time
from typing import Any, Dict, Literal, Optional, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from ..models.schemas import TripRequest, TripPlan
from ..services.baidu_map_service import get_baidu_map_service
from ..services.llm_service import MAX_PLAN_RETRIES, get_chat_model
from ..services.trip_plan_normalizer import (
    build_plan_from_mcp_context,
    parse_and_validate_trip_plan,
)

PLANNER_SYSTEM_PROMPT = """你是行程规划专家。根据已提供的景点、天气、酒店数据生成旅行计划。

**硬性要求:**
1. 只能使用输入数据中的真实景点/酒店/坐标，禁止编造
2. 只输出纯 JSON，不要 markdown 代码块，不要解释文字
3. weather_info 必须覆盖每一天，温度为纯数字
4. 每天 2-3 个景点；meals 必须是数组，每项含 type/name/description/estimated_cost
5. day_index 从 0 开始；accommodation 必须是字符串（住宿偏好），酒店详情放 hotel 对象
6. 每个 attraction 必须包含: name, address, location{longitude,latitude}, visit_duration, description

JSON 顶层字段: city, start_date, end_date, days, weather_info, overall_suggestions, budget
"""


class TripPlannerState(TypedDict, total=False):
    """LangGraph 工作流状态"""

    request: Dict[str, Any]
    context: Dict[str, str]
    planner_response: str
    trip_plan: Dict[str, Any]
    validation_error: str
    retry_count: int
    step: str
    timing: Dict[str, float]


def _build_planner_prompt(request: Dict[str, Any], context: Dict[str, str], validation_error: str = "") -> str:
    """构建行程规划用户提示词。"""
    preferences = request.get("preferences") or []
    prompt = f"""请根据以下真实数据生成{request['city']}的{request['travel_days']}天旅行计划。

**基本信息:**
- 城市: {request['city']}
- 日期: {request['start_date']} 至 {request['end_date']}
- 天数: {request['travel_days']}天
- 交通方式: {request.get('transportation', '')}
- 住宿: {request.get('accommodation', '')}
- 偏好: {', '.join(preferences) if preferences else '无'}

**景点数据(JSON):**
{context.get('attractions', '[]')}

**天气数据(JSON):**
{context.get('weather', '{}')}

**酒店数据(JSON):**
{context.get('hotels', '[]')}

**要求:**
1. 景点和酒店必须从上述 JSON 中选择，坐标使用其中的 location
2. 每天安排 2-3 个景点
3. meals 格式示例: [{{"type":"breakfast","name":"店名","description":"描述","estimated_cost":30}}, ...]
4. accommodation 填字符串"{request.get('accommodation', '')}"，酒店对象放 hotel 字段
5. 只返回 JSON，不要其他文字
"""
    if request.get("free_text_input"):
        prompt += f"\n**额外要求:** {request['free_text_input']}"
    if validation_error:
        prompt += f"\n**上次生成失败，请修正:** {validation_error}"

    return prompt


class LangGraphTripPlanner:
    """LangGraph 旅行规划器：fetch_context → plan → validate → (retry|fallback)"""

    def __init__(self) -> None:
        print("🔄 开始初始化 LangGraph 旅行规划工作流...")

        self.map_service = get_baidu_map_service()
        self.llm = get_chat_model()
        self.graph = self._build_graph()

        print("✅ LangGraph 工作流初始化成功")
        print("   节点: fetch_context → plan_trip → validate → [retry|fallback]")

    def _build_graph(self):
        """构建并编译状态图。"""
        workflow = StateGraph(TripPlannerState)

        workflow.add_node("fetch_context", self._fetch_context_node)
        workflow.add_node("plan_trip", self._plan_trip_node)
        workflow.add_node("validate", self._validate_node)
        workflow.add_node("fallback", self._fallback_node)

        workflow.add_edge(START, "fetch_context")
        workflow.add_edge("fetch_context", "plan_trip")
        workflow.add_edge("plan_trip", "validate")
        workflow.add_conditional_edges(
            "validate",
            self._route_after_validate,
            {
                "end": END,
                "retry": "plan_trip",
                "fallback": "fallback",
            },
        )
        workflow.add_edge("fallback", END)

        return workflow.compile()

    def _fetch_context_node(self, state: TripPlannerState) -> TripPlannerState:
        """节点1: 并行拉取百度地图 MCP 数据（无 LLM）。"""
        request = state["request"]
        keywords = (request.get("preferences") or ["景点"])[0]

        print("📍 [fetch_context] 并行拉取景点 / 天气 / 酒店...")
        start = time.perf_counter()

        context = self.map_service.fetch_trip_context(
            city=request["city"],
            attraction_keywords=keywords,
            accommodation=request.get("accommodation") or "酒店",
            travel_days=request.get("travel_days") or 1,
        )

        elapsed = time.perf_counter() - start
        timing = state.get("timing", {})
        timing["mcp"] = elapsed

        print(f"   完成，耗时 {elapsed:.1f}s")
        print(f"   景点: {len(json.loads(context['attractions']))} 条，酒店: {len(json.loads(context['hotels']))} 条")

        return {
            **state,
            "context": context,
            "step": "context_ready",
            "timing": timing,
        }

    def _plan_trip_node(self, state: TripPlannerState) -> TripPlannerState:
        """节点2: LLM 生成行程 JSON。"""
        retry_count = state.get("retry_count", 0)
        print(f"📋 [plan_trip] LLM 生成行程 (第 {retry_count + 1} 次)...")

        start = time.perf_counter()
        prompt = _build_planner_prompt(
            state["request"],
            state.get("context", {}),
            state.get("validation_error", ""),
        )

        response = self.llm.invoke([
            SystemMessage(content=PLANNER_SYSTEM_PROMPT),
            HumanMessage(content=prompt),
        ])
        content = response.content if isinstance(response.content, str) else str(response.content)

        elapsed = time.perf_counter() - start
        timing = state.get("timing", {})
        timing[f"llm_attempt_{retry_count + 1}"] = elapsed

        print(f"   完成，耗时 {elapsed:.1f}s")
        print(f"   预览: {content[:200]}...")

        return {
            **state,
            "planner_response": content,
            "step": "planned",
            "timing": timing,
        }

    def _validate_node(self, state: TripPlannerState) -> TripPlannerState:
        """节点3: 规范化并校验 TripPlan。"""
        print("🔍 [validate] 规范化并校验行程 JSON...")
        request = TripRequest(**state["request"])

        try:
            trip_plan = parse_and_validate_trip_plan(
                state.get("planner_response", ""),
                request,
                state.get("context"),
            )
            print("   ✅ 校验通过")

            return {
                **state,
                "trip_plan": trip_plan.model_dump(),
                "validation_error": "",
                "step": "validated",
            }
        except Exception as exc:
            retry_count = state.get("retry_count", 0) + 1
            error_msg = str(exc)
            print(f"   ❌ 校验失败: {error_msg[:500]}")

            return {
                **state,
                "validation_error": error_msg,
                "retry_count": retry_count,
                "step": "validation_failed",
            }

    def _route_after_validate(
        self, state: TripPlannerState
    ) -> Literal["end", "retry", "fallback"]:
        """条件路由: 成功结束 / 重试规划 / 降级备用方案。"""
        if state.get("trip_plan"):
            return "end"

        if state.get("retry_count", 0) <= MAX_PLAN_RETRIES:
            print(f"   ↻ 将重试规划 (已尝试 {state.get('retry_count', 0)} 次)")
            return "retry"

        print("   ⚠️ 超过最大重试次数，使用备用方案")
        return "fallback"

    def _fallback_node(self, state: TripPlannerState) -> TripPlannerState:
        """节点4: 用 MCP 真实数据构建行程（不再返回虚假占位）。"""
        print("🛟 [fallback] 使用 MCP 真实 POI 数据构建行程...")
        request = TripRequest(**state["request"])

        try:
            plan = parse_and_validate_trip_plan(
                state.get("planner_response", ""),
                request,
                state.get("context"),
            )
            print("   ✅ 规范化后修复成功")
        except Exception:
            plan = build_plan_from_mcp_context(request, state.get("context"))
            print(f"   ✅ 已从 MCP 构建行程，景点数: {sum(len(d.attractions) for d in plan.days)}")

        return {
            **state,
            "trip_plan": plan.model_dump(),
            "step": "fallback_mcp",
        }

    def plan_trip(self, request: TripRequest) -> TripPlan:
        """执行 LangGraph 工作流并返回旅行计划。"""
        total_start = time.perf_counter()

        print(f"\n{'=' * 60}")
        print("🚀 LangGraph 工作流开始...")
        print(f"目的地: {request.city} | {request.start_date} ~ {request.end_date}")
        print(f"{'=' * 60}\n")

        try:
            final_state = self.graph.invoke({
                "request": request.model_dump(),
                "retry_count": 0,
                "timing": {},
            })

            trip_plan_data = final_state.get("trip_plan")
            if not trip_plan_data:
                return build_plan_from_mcp_context(request, final_state.get("context"))

            total_elapsed = time.perf_counter() - total_start
            timing = final_state.get("timing", {})
            print(f"{'=' * 60}")
            print(f"✅ 旅行计划生成完成! 总耗时 {total_elapsed:.1f}s")
            print(f"   步骤耗时: {timing}")
            print(f"   最终步骤: {final_state.get('step')}")
            print(f"{'=' * 60}\n")

            return TripPlan(**trip_plan_data)

        except Exception as exc:
            print(f"❌ LangGraph 工作流失败: {exc}")
            import traceback
            traceback.print_exc()
            return build_plan_from_mcp_context(request, None)

    @staticmethod
    def _create_fallback_plan(request: TripRequest) -> TripPlan:
        """兼容保留：委托给 MCP 真实数据构建。"""
        return build_plan_from_mcp_context(request, None)


_trip_planner: Optional[LangGraphTripPlanner] = None


def get_trip_planner_agent() -> LangGraphTripPlanner:
    """获取 LangGraph 旅行规划器实例（单例）。"""
    global _trip_planner

    if _trip_planner is None:
        _trip_planner = LangGraphTripPlanner()

    return _trip_planner
