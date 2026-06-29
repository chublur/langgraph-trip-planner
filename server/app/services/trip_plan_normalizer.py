"""旅行计划 JSON 规范化：修复 LLM 常见格式偏差，并从 MCP 数据补全缺失字段。"""

import json
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ..models.schemas import (
    TripRequest,
    TripPlan,
    DayPlan,
    Attraction,
    Meal,
    Location,
    Hotel,
    WeatherInfo,
    Budget,
)

MEAL_TYPE_MAP = {
    "breakfast": "breakfast",
    "早餐": "breakfast",
    "lunch": "lunch",
    "午餐": "lunch",
    "dinner": "dinner",
    "晚餐": "dinner",
    "snack": "snack",
    "小吃": "snack",
}

DEFAULT_VISIT_DURATION = 90
DEFAULT_MEAL_COST = 50


def extract_json_from_response(response: str) -> Dict[str, Any]:
    """从 LLM 响应中提取 JSON 对象。"""
    if "```json" in response:
        json_start = response.find("```json") + 7
        json_end = response.find("```", json_start)
        json_str = response[json_start:json_end].strip()
    elif "```" in response:
        json_start = response.find("```") + 3
        json_end = response.find("```", json_start)
        json_str = response[json_start:json_end].strip()
    elif "{" in response and "}" in response:
        json_start = response.find("{")
        json_end = response.rfind("}") + 1
        json_str = response[json_start:json_end]
    else:
        raise ValueError("响应中未找到 JSON 数据")

    json_str = json_str.strip()
    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", json_str, re.DOTALL)
        if match:
            return json.loads(match.group())
        raise


def _parse_location(raw: Any) -> Optional[Dict[str, float]]:
    """统一经纬度字段为 {longitude, latitude}。"""
    if not isinstance(raw, dict):
        return None

    lng = raw.get("longitude") or raw.get("lng")
    lat = raw.get("latitude") or raw.get("lat")
    if lng is None or lat is None:
        return None

    return {"longitude": float(lng), "latitude": float(lat)}


def _normalize_meals(raw_meals: Any, city: str) -> List[Dict[str, Any]]:
    """将 meals 统一为数组格式。"""
    if isinstance(raw_meals, list):
        meals: List[Dict[str, Any]] = []
        for item in raw_meals:
            if not isinstance(item, dict):
                continue
            meal_type = item.get("type") or "lunch"
            meals.append({
                "type": MEAL_TYPE_MAP.get(meal_type, meal_type),
                "name": item.get("name") or f"{city}餐饮推荐",
                "address": item.get("address"),
                "description": item.get("description") or item.get("name") or "当地特色美食",
                "estimated_cost": int(item.get("estimated_cost") or DEFAULT_MEAL_COST),
            })
        return meals

    if isinstance(raw_meals, dict):
        meals = []
        for key, value in raw_meals.items():
            meal_type = MEAL_TYPE_MAP.get(key.lower(), key.lower())
            if meal_type not in {"breakfast", "lunch", "dinner", "snack"}:
                meal_type = "lunch"
            name = value if isinstance(value, str) else (
                value.get("name") if isinstance(value, dict) else str(value)
            )
            meals.append({
                "type": meal_type,
                "name": name or f"{city}餐饮",
                "description": f"推荐品尝: {name}" if name else "当地特色美食",
                "estimated_cost": DEFAULT_MEAL_COST,
            })
        return meals

    return [
        {"type": "breakfast", "name": f"{city}早餐", "description": "当地特色早餐", "estimated_cost": 30},
        {"type": "lunch", "name": f"{city}午餐", "description": "当地特色午餐", "estimated_cost": 50},
        {"type": "dinner", "name": f"{city}晚餐", "description": "当地特色晚餐", "estimated_cost": 80},
    ]


def _normalize_attraction(raw: Dict[str, Any], city: str, poi_lookup: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """规范化单个景点，并从 MCP 缓存补全地址与坐标。"""
    name = raw.get("name") or f"{city}景点"
    poi = poi_lookup.get(name) or {}

    location = _parse_location(raw.get("location")) or _parse_location(poi.get("location"))
    if not location:
        location = {"longitude": 113.2644, "latitude": 23.1291}

    rating = raw.get("rating") or poi.get("rating")
    if rating == "":
        rating = None
    elif rating is not None:
        try:
            rating = float(rating)
        except (TypeError, ValueError):
            rating = None

    return {
        "name": name,
        "address": raw.get("address") or poi.get("address") or f"{city}市",
        "location": location,
        "visit_duration": int(raw.get("visit_duration") or DEFAULT_VISIT_DURATION),
        "description": raw.get("description") or poi.get("tag") or f"{name}是{city}值得一游的目的地",
        "category": raw.get("category") or poi.get("tag") or "景点",
        "rating": rating,
        "poi_id": raw.get("poi_id") or raw.get("uid") or poi.get("uid") or "",
        "ticket_price": int(raw.get("ticket_price") or 0),
    }


def _normalize_hotel(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None

    location = _parse_location(raw.get("location"))
    return {
        "name": raw.get("name") or "推荐酒店",
        "address": raw.get("address") or "",
        "location": location,
        "price_range": raw.get("price_range") or "",
        "rating": str(raw.get("rating") or ""),
        "distance": raw.get("distance") or "",
        "type": raw.get("type") or "",
        "estimated_cost": int(raw.get("estimated_cost") or 300),
    }


def _build_poi_lookup(context: Optional[Dict[str, str]]) -> Dict[str, Dict[str, Any]]:
    lookup: Dict[str, Dict[str, Any]] = {}
    if not context:
        return lookup

    for key in ("attractions", "hotels"):
        try:
            items = json.loads(context.get(key, "[]"))
        except json.JSONDecodeError:
            items = []
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("name"):
                    lookup[item["name"]] = item
    return lookup


def _default_weather_for_trip(request: TripRequest, context: Optional[Dict[str, str]]) -> List[Dict[str, Any]]:
    """从 MCP 天气或默认值生成 weather_info。"""
    weather_list: List[Dict[str, Any]] = []

    if context and context.get("weather"):
        try:
            weather_data = json.loads(context["weather"])
            forecasts = weather_data.get("forecasts") if isinstance(weather_data, dict) else None
            if isinstance(forecasts, list):
                start = datetime.strptime(request.start_date, "%Y-%m-%d")
                for i in range(request.travel_days):
                    day_date = (start + timedelta(days=i)).strftime("%Y-%m-%d")
                    forecast = forecasts[i] if i < len(forecasts) else forecasts[-1]
                    if isinstance(forecast, dict):
                        weather_list.append({
                            "date": forecast.get("date") or day_date,
                            "day_weather": forecast.get("text_day") or forecast.get("day_weather") or "晴",
                            "night_weather": forecast.get("text_night") or forecast.get("night_weather") or "多云",
                            "day_temp": forecast.get("high") or forecast.get("day_temp") or 25,
                            "night_temp": forecast.get("low") or forecast.get("night_temp") or 18,
                            "wind_direction": forecast.get("wd_day") or forecast.get("wind_direction") or "",
                            "wind_power": forecast.get("wc_day") or forecast.get("wind_power") or "",
                        })
        except (json.JSONDecodeError, TypeError, ValueError):
            pass

    if not weather_list:
        start = datetime.strptime(request.start_date, "%Y-%m-%d")
        for i in range(request.travel_days):
            weather_list.append({
                "date": (start + timedelta(days=i)).strftime("%Y-%m-%d"),
                "day_weather": "晴",
                "night_weather": "多云",
                "day_temp": 25,
                "night_temp": 18,
                "wind_direction": "",
                "wind_power": "",
            })

    return weather_list


def normalize_trip_plan_data(
    data: Dict[str, Any],
    request: TripRequest,
    context: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """将 LLM 原始 JSON 规范化为可通过 TripPlan 校验的结构。"""
    poi_lookup = _build_poi_lookup(context)
    start_date = datetime.strptime(request.start_date, "%Y-%m-%d")

    normalized_days: List[Dict[str, Any]] = []
    raw_days = data.get("days") or []

    if not isinstance(raw_days, list):
        raw_days = []

    for index, raw_day in enumerate(raw_days):
        if not isinstance(raw_day, dict):
            continue

        day_index = raw_day.get("day_index")
        if day_index is None:
            day_index = index
        elif isinstance(day_index, int) and day_index > 0 and index == 0 and day_index == len(raw_days):
            day_index = index
        elif isinstance(day_index, int) and day_index >= 1 and index == 0:
            day_index = day_index - 1

        current_date = raw_day.get("date") or (start_date + timedelta(days=index)).strftime("%Y-%m-%d")

        accommodation = raw_day.get("accommodation")
        hotel_raw = raw_day.get("hotel")
        if isinstance(accommodation, dict):
            hotel_raw = hotel_raw or accommodation
            accommodation = request.accommodation
        if not accommodation:
            accommodation = request.accommodation

        raw_attractions = raw_day.get("attractions") or []
        attractions = [
            _normalize_attraction(item, request.city, poi_lookup)
            for item in raw_attractions
            if isinstance(item, dict)
        ]

        normalized_days.append({
            "date": current_date,
            "day_index": int(day_index),
            "description": raw_day.get("description") or f"第{index + 1}天行程",
            "transportation": raw_day.get("transportation") or request.transportation,
            "accommodation": accommodation,
            "hotel": _normalize_hotel(hotel_raw),
            "attractions": attractions,
            "meals": _normalize_meals(raw_day.get("meals"), request.city),
        })

    if not normalized_days:
        normalized_days = [
            day.model_dump()
            for day in build_plan_from_mcp_context(request, context).days
        ]

    weather_info = data.get("weather_info")
    if not isinstance(weather_info, list) or not weather_info:
        weather_info = _default_weather_for_trip(request, context)

    budget = data.get("budget")
    if not isinstance(budget, dict):
        budget = _estimate_budget(normalized_days)

    return {
        "city": data.get("city") or request.city,
        "start_date": data.get("start_date") or request.start_date,
        "end_date": data.get("end_date") or request.end_date,
        "days": normalized_days,
        "weather_info": weather_info,
        "overall_suggestions": data.get("overall_suggestions") or f"祝您在{request.city}旅途愉快，注意出行安全。",
        "budget": budget,
    }


def _estimate_budget(days: List[Dict[str, Any]]) -> Dict[str, int]:
    total_attractions = 0
    total_hotels = 0
    total_meals = 0

    for day in days:
        for attr in day.get("attractions") or []:
            total_attractions += int(attr.get("ticket_price") or 0)
        hotel = day.get("hotel") or {}
        total_hotels += int(hotel.get("estimated_cost") or 0)
        for meal in day.get("meals") or []:
            total_meals += int(meal.get("estimated_cost") or 0)

    total_transportation = 50 * len(days)
    return {
        "total_attractions": total_attractions,
        "total_hotels": total_hotels,
        "total_meals": total_meals,
        "total_transportation": total_transportation,
        "total": total_attractions + total_hotels + total_meals + total_transportation,
    }


def build_plan_from_mcp_context(request: TripRequest, context: Optional[Dict[str, str]]) -> TripPlan:
    """校验全部失败时，用真实 MCP 数据构建可用行程（非虚假占位）。"""
    poi_lookup = _build_poi_lookup(context)

    try:
        attractions_pool = json.loads((context or {}).get("attractions", "[]"))
    except json.JSONDecodeError:
        attractions_pool = []

    try:
        hotels_pool = json.loads((context or {}).get("hotels", "[]"))
    except json.JSONDecodeError:
        hotels_pool = []

    if not isinstance(attractions_pool, list):
        attractions_pool = []
    if not isinstance(hotels_pool, list):
        hotels_pool = []

    start_date = datetime.strptime(request.start_date, "%Y-%m-%d")
    days: List[DayPlan] = []
    poi_index = 0

    for i in range(request.travel_days):
        current_date = start_date + timedelta(days=i)
        day_attractions: List[Attraction] = []

        for _ in range(min(3, max(1, len(attractions_pool) - poi_index))):
            if poi_index >= len(attractions_pool):
                break
            poi = attractions_pool[poi_index]
            poi_index += 1
            if isinstance(poi, dict):
                day_attractions.append(Attraction(**_normalize_attraction(poi, request.city, poi_lookup)))

        if not day_attractions and attractions_pool:
            poi = attractions_pool[0]
            if isinstance(poi, dict):
                day_attractions.append(Attraction(**_normalize_attraction(poi, request.city, poi_lookup)))

        hotel_data = hotels_pool[i % len(hotels_pool)] if hotels_pool else None
        hotel = _normalize_hotel(hotel_data) if isinstance(hotel_data, dict) else None

        days.append(
            DayPlan(
                date=current_date.strftime("%Y-%m-%d"),
                day_index=i,
                description=f"第{i + 1}天{request.city}行程（基于地图真实POI推荐）",
                transportation=request.transportation,
                accommodation=request.accommodation,
                hotel=Hotel(**hotel) if hotel else None,
                attractions=day_attractions,
                meals=[
                    Meal(type="breakfast", name=f"{request.city}早餐", description="推荐品尝当地早点", estimated_cost=30),
                    Meal(type="lunch", name=f"{request.city}午餐", description="推荐品尝当地午餐", estimated_cost=50),
                    Meal(type="dinner", name=f"{request.city}晚餐", description="推荐品尝当地晚餐", estimated_cost=80),
                ],
            )
        )

    weather_info = [WeatherInfo(**w) for w in _default_weather_for_trip(request, context)]
    day_dicts = [d.model_dump() for d in days]

    return TripPlan(
        city=request.city,
        start_date=request.start_date,
        end_date=request.end_date,
        days=days,
        weather_info=weather_info,
        overall_suggestions=f"本行程基于百度地图真实POI数据生成，建议提前确认开放时间与预约要求。",
        budget=Budget(**_estimate_budget(day_dicts)),
    )


def parse_and_validate_trip_plan(
    response: str,
    request: TripRequest,
    context: Optional[Dict[str, str]] = None,
) -> TripPlan:
    """提取 JSON → 规范化 → Pydantic 校验。"""
    data = extract_json_from_response(response)
    normalized = normalize_trip_plan_data(data, request, context)
    return TripPlan(**normalized)
