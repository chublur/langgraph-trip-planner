"""LLM服务模块 - LangChain ChatOpenAI"""

import os
from typing import Any, Optional, Tuple
from urllib.parse import urlparse

import httpx
from langchain_openai import ChatOpenAI

from ..config import get_settings

_chat_model: Optional[ChatOpenAI] = None

MAX_PLAN_RETRIES = int(os.getenv("MAX_PLAN_RETRIES", "2"))


def _is_local_llm_base_url(base_url: str) -> bool:
    """是否为本地 Ollama 等地址（应绕过系统 HTTP 代理）。"""
    try:
        host = (urlparse(base_url).hostname or "").lower()
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1"}


def _build_local_http_clients(timeout: float) -> Tuple[httpx.Client, httpx.AsyncClient]:
    """本地 LLM 专用客户端：忽略 HTTP_PROXY，避免代理未启动时连不上 localhost。"""
    timeout_config = httpx.Timeout(timeout, connect=30.0)
    return (
        httpx.Client(trust_env=False, timeout=timeout_config),
        httpx.AsyncClient(trust_env=False, timeout=timeout_config),
    )


def get_chat_model() -> ChatOpenAI:
    """获取 LangChain ChatOpenAI 实例（单例）。"""
    global _chat_model

    if _chat_model is None:
        get_settings()

        model = os.getenv("LLM_MODEL_ID")
        api_key = os.getenv("LLM_API_KEY")
        base_url = os.getenv("LLM_BASE_URL")
        timeout = float(os.getenv("LLM_TIMEOUT", "120"))
        max_tokens = os.getenv("LLM_MAX_TOKENS")

        if not model or not api_key or not base_url:
            raise ValueError("请在.env中配置 LLM_MODEL_ID、LLM_API_KEY、LLM_BASE_URL")

        kwargs: dict[str, Any] = {
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "temperature": 0.3,
            "timeout": timeout,
        }
        if max_tokens:
            kwargs["max_tokens"] = int(max_tokens)

        if _is_local_llm_base_url(base_url):
            http_client, http_async_client = _build_local_http_clients(timeout)
            kwargs["http_client"] = http_client
            kwargs["http_async_client"] = http_async_client

        _chat_model = ChatOpenAI(**kwargs)

        print("✅ LLM服务初始化成功 (LangChain ChatOpenAI)")
        print(f"   模型: {model}")
        print(f"   地址: {base_url}")
        if _is_local_llm_base_url(base_url):
            print("   本地模式: 已绕过 HTTP 代理 (trust_env=False)")

    return _chat_model


def reset_llm() -> None:
    """重置 LLM 实例。"""
    global _chat_model
    _chat_model = None
