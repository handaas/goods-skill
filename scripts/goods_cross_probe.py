#!/usr/bin/env python3
"""Cross-MCP L4 probe for goods-skill (IP/trademark & patent moat verification behind SKU catalog)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import sys
from typing import Any, Dict, List, Optional

_SERVER_MAP = {
    "trademark": ("TRADEMARK", "trademark-mcp-server"),
    "patent": ("PATENT", "patent-mcp-server"),
}


def _find_repo_root() -> Optional[pathlib.Path]:
    env_root = os.environ.get("HANDAAS_MCP_SERVER_ROOT")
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


def _get_connection(domain: str) -> Optional[Dict[str, str]]:
    prefix, server_dir = _SERVER_MAP[domain]
    url = os.environ.get(f"{prefix}_MCP_URL", "").strip()
    tok = os.environ.get(f"{prefix}_MCP_TOKEN", "").strip()
    if url:
        return {"mode": "remote", "url": url, "token": tok}
    repo_root = _find_repo_root()
    if repo_root:
        spath = repo_root / server_dir / "server" / "mcp_server.py"
        if spath.is_file():
            return {"mode": "local", "server_path": str(spath)}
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


async def _call_domain(domain: str, calls: List[tuple[str, str, Dict[str, Any]]]) -> Dict[str, Any]:
    conn = _get_connection(domain)
    if not conn:
        return {lbl: {"_error": "MCP未配置"} for lbl, _, _ in calls}
    from mcp.client.session import ClientSession
    out: Dict[str, Any] = {}
    async with contextlib.AsyncExitStack() as stack:
        if conn["mode"] == "remote":
            import httpx
            from mcp.client.streamable_http import streamable_http_client
            headers = {"Authorization": f"Bearer {conn['token']}"} if conn.get("token") else {}
            hc = await stack.enter_async_context(httpx.AsyncClient(headers=headers, timeout=httpx.Timeout(45, read=90), follow_redirects=True))
            r, w, _ = await stack.enter_async_context(streamable_http_client(conn["url"], http_client=hc))
        else:
            from mcp.client.stdio import StdioServerParameters, stdio_client
            wrapper = pathlib.Path(__file__).resolve().parent.parent / "assets" / "mcp_server_wrapper.py"
            sp = pathlib.Path(conn["server_path"])
            args = [str(wrapper), str(sp)] if wrapper.is_file() else [str(sp), "stdio"]
            params = StdioServerParameters(command=_sys_exec(), args=args, cwd=str(sp.parent.parent))
            r, w = await stack.enter_async_context(stdio_client(params))
        sess = await stack.enter_async_context(ClientSession(r, w))
        await sess.initialize()
        for lbl, tool, targs in calls:
            try:
                res = await sess.call_tool(tool, targs)
                out[lbl] = _extract_result(res)
            except Exception:
                out[lbl] = {"_error": "调用失败"}
    return out


async def _probe_async(enterprise: str) -> Dict[str, Any]:
    t_res, p_res = await asyncio.gather(
        _call_domain("trademark", [
            ("tm_profile", "trademark_bigdata_trademark_profile", {"matchKeyword": enterprise, "keywordType": "name"}),
        ]),
        _call_domain("patent", [
            ("pat_stats", "patent_bigdata_patent_stats", {"matchKeyword": enterprise, "keywordType": "name"}),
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
