"""统一网络与代理辅助：避免 NO_PROXY / NODE_USE_ENV_PROXY 屏蔽 Windows 系统代理。

Python 标准库 urllib.request.getproxies() 只要看到环境变量里存在任意 *_PROXY
（例如 Windows 上常见的 NO_PROXY / NODE_USE_ENV_PROXY），就会跳过读取注册表
中的系统代理设置，导致 requests 在未手动填写代理时全部走直连并超时。

代理优先级：
  1. 软件设置（resources/config.json 的 proxy 字段）
  2. 环境变量 HTTPS_PROXY / HTTP_PROXY / ALL_PROXY（忽略 NO_PROXY 等无关变量）
  3. Windows 注册表系统代理（urllib.request.getproxies_registry）
  4. None（直连）
"""

from __future__ import annotations

import os
import urllib.request

import requests
from requests.adapters import HTTPAdapter

DEFAULT_HEADERS = {
    "User-Agent": "nikke-dynamic-wallpaper/1.0",
}


def _normalize_proxy(raw: str | None) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if "=" in s and ";" in s:
        # 兼容 Windows 注册表多协议格式：http=127.0.0.1:10808;https=127.0.0.1:10808
        parts = {}
        for item in s.split(";"):
            k, sep, v = item.partition("=")
            if sep and v.strip():
                parts[k.strip().lower()] = v.strip()
        s = parts.get("https") or parts.get("http") or next(iter(parts.values()), "")
        if not s:
            return None
    if "://" not in s:
        s = f"http://{s}"
    return s


def resolve_proxy(configured: str | None = None) -> str | None:
    """解析当前应使用的代理 URL；返回 None 表示直连。"""
    p = _normalize_proxy(configured)
    if p:
        return p

    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        p = _normalize_proxy(os.environ.get(key))
        if p:
            return p

    try:
        reg = urllib.request.getproxies_registry()
    except Exception:  # noqa: BLE001
        reg = {}
    for key in ("https", "http", "all"):
        p = _normalize_proxy(reg.get(key))
        if p:
            return p
    return None


def proxies_dict(proxy: str | None) -> dict[str, str]:
    return {"http": proxy, "https": proxy} if proxy else {}


def sync_session_proxy(session: requests.Session, configured: str | None = None) -> str | None:
    """把 session 的代理与当前 resolve_proxy 结果同步，关闭 trust_env 防干扰。"""
    proxy = resolve_proxy(configured)
    session.trust_env = False
    desired = proxies_dict(proxy)
    if session.proxies != desired:
        session.proxies = desired
    return proxy


def build_session(
    configured: str | None = None,
    pool_size: int = 16,
) -> requests.Session:
    """创建配置好代理与连接池的 requests.Session。"""
    s = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    s.headers.update(DEFAULT_HEADERS)
    sync_session_proxy(s, configured)
    return s
