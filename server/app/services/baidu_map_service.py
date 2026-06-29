"""百度地图MCP服务封装"""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any, Optional

from hello_agents.tools import MCPTool
from ..config import get_settings
from ..models.schemas import Location, POIInfo, WeatherInfo

# 全局MCP工具实例
_baidu_map_mcp_tool = None
_mcp_call_lock = threading.Lock()

# MCP 原始结果中 JSON 体的最大保留长度（控制传给 LLM 的 token 量）
_MCP_RAW_SNIPPET_LIMIT = 4000
_POI_COMPACT_LIMIT = 12
_HOTEL_COMPACT_LIMIT = 8


def _poi_limits_for_trip(travel_days: int) -> tuple[int, int]:
    """按行程天数裁剪 POI 数量，减少本地 LLM 的 Prompt token。"""
    days = max(1, travel_days)
    if days == 1:
        return 6, 3
    if days <= 3:
        return 8, 5
    return _POI_COMPACT_LIMIT, _HOTEL_COMPACT_LIMIT


def _extract_json_payload(raw: str) -> Any:
    """从 MCP 工具返回文本中提取 JSON 数据。"""
    if not raw:
        return None

    text = raw.strip()
    if text.startswith("工具 "):
        newline_idx = text.find("\n")
        if newline_idx != -1:
            text = text[newline_idx + 1:].strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                return None
    return None


def _compact_poi_items(data: Any, limit: int) -> List[Dict[str, Any]]:
    """压缩 POI 列表，仅保留行程规划需要的字段。"""
    if not isinstance(data, dict):
        return []

    results = data.get("results") or data.get("result") or []
    if not isinstance(results, list):
        return []

    compact_items: List[Dict[str, Any]] = []
    for item in results[:limit]:
        if not isinstance(item, dict):
            continue

        location = item.get("location") or {}
        detail = item.get("detail_info") or {}
        compact_items.append({
            "name": item.get("name", ""),
            "address": item.get("address", ""),
            "location": {
                "longitude": location.get("lng"),
                "latitude": location.get("lat"),
            },
            "uid": item.get("uid", ""),
            "tag": detail.get("tag") or detail.get("classified_poi_tag", ""),
            "rating": detail.get("overall_rating", ""),
        })

    return compact_items


def _compact_weather(data: Any) -> Any:
    """压缩天气数据，优先保留预报列表。"""
    if not isinstance(data, dict):
        return data

    forecasts = data.get("forecasts") or data.get("forecast") or data.get("results")
    if forecasts:
        return {"forecasts": forecasts}

    return data


def get_baidu_map_mcp_tool() -> MCPTool:
    """
    获取百度地图MCP工具实例(单例模式)

    Returns:
        MCPTool实例
    """
    global _baidu_map_mcp_tool

    if _baidu_map_mcp_tool is None:
        settings = get_settings()

        if not settings.baidu_map_api_key:
            raise ValueError("百度地图API Key未配置,请在.env文件中设置BAIDU_MAP_API_KEY")

        _baidu_map_mcp_tool = MCPTool(
            name="baidu_map",
            description="百度地图服务,支持POI搜索、路线规划、天气查询等功能",
            server_command=["uvx", "mcp-server-baidu-maps"],
            env={"BAIDU_MAPS_API_KEY": settings.baidu_map_api_key},
            auto_expand=True
        )

        print("✅ 百度地图MCP工具初始化成功")
        print(f"   工具数量: {len(_baidu_map_mcp_tool._available_tools)}")

        if _baidu_map_mcp_tool._available_tools:
            print("   可用工具:")
            for tool in _baidu_map_mcp_tool._available_tools[:5]:
                print(f"     - {tool.get('name', 'unknown')}")
            if len(_baidu_map_mcp_tool._available_tools) > 5:
                print(f"     ... 还有 {len(_baidu_map_mcp_tool._available_tools) - 5} 个工具")

    return _baidu_map_mcp_tool


class BaiduMapService:
    """百度地图服务封装类"""

    def __init__(self):
        """初始化服务"""
        self.mcp_tool = get_baidu_map_mcp_tool()

    def call_tool_raw(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """直接调用 MCP 工具并返回原始文本（线程安全）。"""
        with _mcp_call_lock:
            return self.mcp_tool.run({
                "action": "call_tool",
                "tool_name": tool_name,
                "arguments": arguments,
            })

    def fetch_trip_context(
        self,
        city: str,
        attraction_keywords: str,
        accommodation: str = "酒店",
        travel_days: int = 1,
    ) -> Dict[str, str]:
        """
        并行拉取行程规划所需的景点、天气、酒店数据（不经过 LLM）。

        Returns:
            包含 attractions / weather / hotels 的 JSON 字符串字典
        """
        tasks = {
            "attractions": (
                "map_search_places",
                {"query": attraction_keywords or "景点", "region": city},
            ),
            "weather": (
                "map_weather",
                {"district_id": city},
            ),
            "hotels": (
                "map_search_places",
                {"query": accommodation or "酒店", "region": city},
            ),
        }

        raw_results: Dict[str, str] = {}

        with ThreadPoolExecutor(max_workers=3) as executor:
            future_map = {
                executor.submit(self.call_tool_raw, tool_name, arguments): key
                for key, (tool_name, arguments) in tasks.items()
            }
            for future in as_completed(future_map):
                key = future_map[future]
                try:
                    raw_results[key] = future.result()
                except Exception as exc:
                    print(f"❌ 获取{key}数据失败: {exc}")
                    raw_results[key] = ""

        attractions_data = _extract_json_payload(raw_results.get("attractions", ""))
        weather_data = _extract_json_payload(raw_results.get("weather", ""))
        hotels_data = _extract_json_payload(raw_results.get("hotels", ""))

        poi_limit, hotel_limit = _poi_limits_for_trip(travel_days)

        return {
            "attractions": json.dumps(
                _compact_poi_items(attractions_data, poi_limit),
                ensure_ascii=False,
            ),
            "weather": json.dumps(
                _compact_weather(weather_data),
                ensure_ascii=False,
            )[:_MCP_RAW_SNIPPET_LIMIT],
            "hotels": json.dumps(
                _compact_poi_items(hotels_data, hotel_limit),
                ensure_ascii=False,
            ),
        }

    def search_poi(self, keywords: str, city: str, citylimit: bool = True) -> List[POIInfo]:
        """
        搜索POI

        Args:
            keywords: 搜索关键词
            city: 城市
            citylimit: 是否限制在城市范围内

        Returns:
            POI信息列表
        """
        try:
            result = self.call_tool_raw(
                "map_search_places",
                {"query": keywords, "region": city},
            )
            print(f"POI搜索结果: {result[:200]}...")
            return []
        except Exception as e:
            print(f"❌ POI搜索失败: {str(e)}")
            return []

    def get_weather(self, city: str) -> List[WeatherInfo]:
        """
        查询天气

        Args:
            city: 城市名称

        Returns:
            天气信息列表
        """
        try:
            result = self.call_tool_raw(
                "map_weather",
                {"district_id": city},
            )
            print(f"天气查询结果: {result[:200]}...")
            return []
        except Exception as e:
            print(f"❌ 天气查询失败: {str(e)}")
            return []

    def plan_route(
        self,
        origin_address: str,
        destination_address: str,
        origin_city: Optional[str] = None,
        destination_city: Optional[str] = None,
        route_type: str = "walking"
    ) -> Dict[str, Any]:
        """
        规划路线

        Args:
            origin_address: 起点地址
            destination_address: 终点地址
            origin_city: 起点城市
            destination_city: 终点城市
            route_type: 路线类型 (walking/driving/transit/riding)

        Returns:
            路线信息
        """
        try:
            model_map = {
                "walking": "walking",
                "driving": "driving",
                "transit": "transit",
                "riding": "riding",
            }

            origin = origin_address
            destination = destination_address
            if origin_city:
                origin = f"{origin_city}{origin_address}"
            if destination_city:
                destination = f"{destination_city}{destination_address}"

            result = self.call_tool_raw(
                "map_directions",
                {
                    "origin": origin,
                    "destination": destination,
                    "model": model_map.get(route_type, "walking"),
                },
            )
            print(f"路线规划结果: {result[:200]}...")

            return {}

        except Exception as e:
            print(f"❌ 路线规划失败: {str(e)}")
            return {}

    def geocode(self, address: str, city: Optional[str] = None) -> Optional[Location]:
        """
        地理编码(地址转坐标)

        Args:
            address: 地址
            city: 城市

        Returns:
            经纬度坐标
        """
        try:
            full_address = f"{city}{address}" if city else address

            result = self.call_tool_raw(
                "map_geocode",
                {"address": full_address},
            )
            print(f"地理编码结果: {result[:200]}...")

            return None

        except Exception as e:
            print(f"❌ 地理编码失败: {str(e)}")
            return None

    def get_poi_detail(self, poi_id: str) -> Dict[str, Any]:
        """
        获取POI详情

        Args:
            poi_id: POI UID

        Returns:
            POI详情信息
        """
        try:
            result = self.call_tool_raw(
                "map_place_details",
                {"uid": poi_id},
            )

            print(f"POI详情结果: {result[:200]}...")

            json_match = re.search(r'\{.*\}', result, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
                return data

            return {"raw": result}

        except Exception as e:
            print(f"❌ 获取POI详情失败: {str(e)}")
            return {}


_baidu_map_service = None


def get_baidu_map_service() -> BaiduMapService:
    """获取百度地图服务实例(单例模式)"""
    global _baidu_map_service

    if _baidu_map_service is None:
        _baidu_map_service = BaiduMapService()

    return _baidu_map_service
