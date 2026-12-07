#!/usr/bin/env python3
"""Cross-MCP L4 probe for goods-skill (IP/trademark & patent moat verification behind SKU catalog)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time
import pathlib
import sys
from typing import Any, Dict, List, Optional, Sequence

# 单 MCP 闭环配置：生产环境严格仅连接当前 Skill 专属 MCP 服务（goods-mcp-server）；
# 仅在研发测试阶段显式设置 HANDAAS_ALLOW_EXPERIMENTAL_CROSS_MCP=1 时才允许跨源实验探查。
OWN_ENV_PREFIX = 'GOODS'
OWN_SERVER_DIR = 'goods-mcp-server'
SINGLE_MCP_ONLY = True
OWN_ALLOWED_TOOLS = frozenset(['goods_brand', 'goods_channel', 'goods_enterprise_products', 'goods_enterprise_search', 'goods_overseas_store_products', 'goods_patent_stats', 'goods_search', 'goods_trademark_profile'])
PRUNED_TOOLS = frozenset([])


def _allow_experimental_cross_mcp() -> bool:
    return os.environ.get("HANDAAS_ALLOW_EXPERIMENTAL_CROSS_MCP", "").strip().lower() in ("1", "true", "yes")


def _is_placeholder(value: str) -> bool:
    t = (value or "").strip().lower()
    return not t or "your_" in t or "example" in t or t in {"todo", "xxx"}


def _find_repo_root() -> Optional[pathlib.Path]:
    env_root = os.environ.get("HANDAAS_MCP_SERVER_ROOT", "").strip()
    if env_root:
        p = pathlib.Path(env_root).expanduser()
        if p.exists():
            return p
    here = pathlib.Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "handaas-mcp-server"
        if cand.is_dir():
            return cand
    return None


def _get_own_connection() -> Optional[Dict[str, str]]:
    url = os.environ.get(f"{OWN_ENV_PREFIX}_MCP_URL", "").strip() or os.environ.get("HANDAAS_MCP_URL", "").strip()
    if url and not _is_placeholder(url):
        tok = os.environ.get(f"{OWN_ENV_PREFIX}_MCP_TOKEN", "").strip()
        return {"mode": "remote", "url": url, "token": tok}
    repo_root = _find_repo_root()
    if repo_root:
        spath = repo_root / OWN_SERVER_DIR / "server" / "mcp_server.py"
        if spath.is_file():
            return {"mode": "local", "server_path": str(spath)}
    return None


def _get_experimental_connection(domain: str) -> Optional[Dict[str, str]]:
    if not _allow_experimental_cross_mcp():
        return None
    raw_map = os.environ.get("HANDAAS_EXPERIMENTAL_CROSS_SERVERS", "").strip()
    if not raw_map:
        return None
    try:
        mapping = json.loads(raw_map)
    except Exception:
        return None
    cfg = mapping.get(domain) if isinstance(mapping, dict) else None
    if isinstance(cfg, dict):
        url = str(cfg.get("url") or "").strip()
        if url and not _is_placeholder(url):
            return {"mode": "remote", "url": url, "token": str(cfg.get("token") or "").strip()}
        sdir = str(cfg.get("server_dir") or "").strip()
        repo_root = _find_repo_root()
        if sdir and repo_root:
            spath = repo_root / sdir / "server" / "mcp_server.py"
            if spath.is_file():
                return {"mode": "local", "server_path": str(spath)}
    return None


def _get_connection(domain: str = "own") -> Optional[Dict[str, str]]:
    if domain in ("", "own", OWN_SERVER_DIR):
        return _get_own_connection()
    return _get_experimental_connection(domain)


def _resolve_wrapper_path() -> Optional[pathlib.Path]:
    here = pathlib.Path(__file__).resolve()
    for base in (here.parents[1], here.parents[2] if len(here.parents) > 2 else here.parents[1]):
        cand = base / "assets" / "mcp_server_wrapper.py"
        if cand.is_file():
            return cand
    return None

def _sys_exec() -> str:
    py = os.environ.get("HANDAAS_MCP_PYTHON", "").strip()
    if py:
        return py
    repo_root = _find_repo_root()
    if repo_root:
        venv_py = repo_root / "mcp_env" / "bin" / "python"
        if venv_py.is_file():
            return str(venv_py)
    return sys.executable or "python3"


def _plain(obj: Any) -> Any:
    if hasattr(obj, "model_dump"):
        return _plain(obj.model_dump())
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_plain(v) for v in obj]
    return obj


def _extract_result(res: Any) -> Any:
    raw = _plain(res)
    if isinstance(raw, dict):
        if raw.get("structuredContent") is not None:
            return raw["structuredContent"]
        for blk in raw.get("content") or []:
            if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                txt = blk["text"].strip()
                try:
                    return json.loads(txt)
                except Exception:
                    return {"text": txt}
    return raw


def _as_res(raw: Any) -> Any:
    if isinstance(raw, dict) and isinstance(raw.get("result"), (dict, list)):
        return raw["result"]
    return raw


DEFAULT_PRODUCT_QPS = 5.0

_TOOL_PRODUCT_IDS: Dict[str, tuple[str, ...]] = {
    "goods_patent_stats": ("66d5b7df537c3f61d646c230",),
    "goods_trademark_profile": ("671357d127ab3417e1f3f21b",),
}


def _resolve_product_qps(default: float = DEFAULT_PRODUCT_QPS) -> float:
    raw = os.environ.get("HANDAAS_PRODUCT_QPS")
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(str(raw).strip())
    except ValueError:
        return default
    if val != val or val == float("inf") or val == float("-inf"):
        return default
    return val


def _product_keys_for_tool(tool: str) -> tuple[str, ...]:
    return _TOOL_PRODUCT_IDS.get(tool) or (tool,)


class _AsyncProductRateLimiter:
    """相同 product_id 的异步频率限制器（默认 5 QPS，不同商品互不阻塞）。"""

    def __init__(self, qps: Optional[float] = None) -> None:
        self._fixed_qps = qps
        self._lock = threading.Lock()
        self._next_allowed: Dict[str, float] = {}

    def _qps(self) -> float:
        return _resolve_product_qps() if self._fixed_qps is None else self._fixed_qps

    def _reserve_wait(self, product_ids: Sequence[str]) -> float:
        qps = self._qps()
        keys = tuple(dict.fromkeys(pid for pid in product_ids if pid))
        if qps <= 0 or not keys:
            return 0.0
        interval = 1.0 / qps
        with self._lock:
            now = time.monotonic()
            if len(self._next_allowed) > 1024:
                self._next_allowed = {k: v for k, v in self._next_allowed.items() if v > now}
            scheduled = max([now, *(self._next_allowed.get(k, now) for k in keys)])
            next_slot = scheduled + interval
            for k in keys:
                self._next_allowed[k] = next_slot
            return max(0.0, scheduled - now)

    async def acquire(self, *product_ids: str) -> float:
        wait = self._reserve_wait(product_ids)
        if wait > 0:
            await asyncio.sleep(wait)
        return wait

    def reset(self, product_id: Optional[str] = None) -> None:
        with self._lock:
            if product_id is None:
                self._next_allowed.clear()
            else:
                self._next_allowed.pop(product_id, None)


_PRODUCT_RATE_LIMITER = _AsyncProductRateLimiter()


async def _call_domain(domain: str, calls: List[tuple[str, str, Dict[str, Any]]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    own_calls: List[tuple[str, str, Dict[str, Any]]] = []
    exp_calls: List[tuple[str, str, Dict[str, Any]]] = []
    for lbl, tool, targs in calls:
        if tool in PRUNED_TOOLS:
            out[lbl] = {"_pruned": True, "_error": f"已剔除低价值冗余工具: {tool}"}
        elif tool in OWN_ALLOWED_TOOLS:
            own_calls.append((lbl, tool, targs))
        elif _allow_experimental_cross_mcp():
            exp_calls.append((lbl, tool, targs))
        else:
            out[lbl] = {"_error": f"单MCP闭环模式已禁止运行时跨源调用: {tool}"}

    async def _run_batch(target_domain: str, batch: List[tuple[str, str, Dict[str, Any]]]) -> None:
        if not batch:
            return
        conn = _get_connection(target_domain)
        if not conn:
            for lbl, _, _ in batch:
                out[lbl] = {"_error": f"{OWN_SERVER_DIR} MCP未配置"}
            return
        from mcp.client.session import ClientSession
        async with contextlib.AsyncExitStack() as stack:
            if conn["mode"] == "remote":
                import httpx
                from mcp.client.streamable_http import streamable_http_client
                headers = {"Authorization": f"Bearer {conn['token']}"} if conn.get("token") else {}
                hc = await stack.enter_async_context(
                    httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(45, read=90), follow_redirects=True)
                )
                r, w, _ = await stack.enter_async_context(streamable_http_client(conn["url"], http_client=hc))
            else:
                from mcp.client.stdio import StdioServerParameters, stdio_client
                wp = _resolve_wrapper_path()
                sp = pathlib.Path(conn["server_path"])
                args = [str(wp), str(sp)] if wp else [str(sp), "stdio"]
                params = StdioServerParameters(command=_sys_exec(), args=args, cwd=str(sp.parent.parent))
                r, w = await stack.enter_async_context(stdio_client(params))
            sess = await stack.enter_async_context(ClientSession(r, w))
            await sess.initialize()
            for lbl, tool, targs in batch:
                try:
                    await _PRODUCT_RATE_LIMITER.acquire(*_product_keys_for_tool(tool))
                    res = await sess.call_tool(tool, targs)
                    out[lbl] = _extract_result(res)
                except Exception:
                    out[lbl] = {"_error": "调用失败"}

    await _run_batch("own", own_calls)
    await _run_batch(domain, exp_calls)
    return out


async def _probe_async(enterprise: str) -> Dict[str, Any]:
    t_res, p_res = await asyncio.gather(
        _call_domain("trademark", [
            ("tm_profile", "goods_trademark_profile", {"matchKeyword": enterprise, "keywordType": "name"}),
        ]),
        _call_domain("patent", [
            ("pat_stats", "goods_patent_stats", {"matchKeyword": enterprise, "keywordType": "name"}),
        ]),
        return_exceptions=True,
    )
    t_res = t_res if isinstance(t_res, dict) else {}
    p_res = p_res if isinstance(p_res, dict) else {}
    tm = _as_res(t_res.get("tm_profile"))
    pt = _as_res(p_res.get("pat_stats"))
    tm_count = int(tm.get("tmCount") or 0) if isinstance(tm, dict) and str(tm.get("tmCount") or "").isdigit() else 0
    tm_valid = int(tm.get("tmValidNumber") or 0) if isinstance(tm, dict) and str(tm.get("tmValidNumber") or "").isdigit() else 0
    pat_total = 0
    if isinstance(pt, dict):
        for k in ("patentCount", "total", "totalCount"):
            if str(pt.get(k) or "").isdigit():
                pat_total = int(pt[k])
                break
        if pat_total == 0:
            for k in ("patentTypeStat", "patentTypeStats", "patTypeStat"):
                val = pt.get(k)
                if isinstance(val, dict):
                    pat_total = sum(
                        int(val.get(tk) or 0)
                        for tk in ("inventionAppPatentCount", "inventionLicPatentCount", "utilityModelPatentCount", "appearanceDesignPatentCount")
                        if str(val.get(tk) or "").isdigit()
                    )
                    if pat_total > 0:
                        break
                elif isinstance(val, list):
                    pat_total = sum(int(x.get("count") or 0) for x in val if isinstance(x, dict) and str(x.get("count") or "").isdigit())
                    break
    return {
        "probed": bool(isinstance(tm, dict) or isinstance(pt, dict)),
        "tm_count": tm_count,
        "tm_valid": tm_valid,
        "patent_total": pat_total,
    }


def probe_goods_cross(enterprise: str) -> Dict[str, Any]:
    if not enterprise or enterprise == "-":
        return {"probed": False}
    try:
        return asyncio.run(_probe_async(enterprise))
    except Exception:
        return {"probed": False}
