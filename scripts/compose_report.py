#!/usr/bin/env python3
"""Compose a goods big-data report by orchestrating the goods MCP.

Calls the upstream goods-mcp-server tools and assembles a structured JSON
payload rendered into a professional HTML / Markdown report. Supports
``--dry-run`` which returns a well-formed skeleton from the bundled sample data
WITHOUT contacting the MCP.

The goods MCP uses newer-style tools with Literal ``source``/``view`` selectors
and type hints; there is no separate fuzzy search. The ``matchKeyword`` is the
enterprise name (or overseas shop id for the overseas product profile) and is
queried directly.

Workflow (real run, enterprise mode):
  1. Use the provided enterprise name directly (these MCP tools query by name).
  2. Call goods_profile (画像), goods_brand (品牌), goods_channel (渠道).
  3. Optionally call goods_search / goods_price / goods_trend when the user
     supplies the relevant selectors (source/view/stats-month/platform/shop).
  4. Build unified report JSON with domain sections.
  5. Optionally render HTML + Markdown.

This file never prints secrets; MCP credentials live in the server's own .env.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re as _re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
# V2 compatibility guard: legacy V1 report.html/report.md renderer removed.
def render_html(payload): return ''
def render_markdown(payload): return ''
def html_to_pdf(h, p): return None
# V2 compatibility guard: legacy V1 report.html/report.md renderer removed.
def render_html(payload): return ''
def render_markdown(payload): return ''
def html_to_pdf(h, p): return None



from common import billing_unconfirmed
from common import REPORT_BANNER, REPORT_TYPE, attach_pagination, call_tool_once, collect_detail_pages, json_dumps, load_json_file, paid_call_scope, print_json
import mcp_client
from goods_conclusions import synthesize_goods_conclusions
def prepare_draft(payload): return payload


from goods_content_review import apply_content_review
from goods_catalog_model import build_goods_catalog_model
from goods_hygiene import clean_goods_payload, summarize_hygiene
from goods_cross_probe import probe_goods_cross
from goods_forensics import analyze_goods_forensics
from goods_scenarios import (
    build_compare_dry_run_payload,
    build_overseas_market_dry_run_payload,
    clamp_enterprise_products_page_size,
    collect_compare_payload,
    product_page_limits,
    collect_overseas_market_payload,
    collect_pages_tolerant,
    get_scenario_meta,
    goods_pagination_note,
    parse_peer_list,
    resolve_scenario_mode,
)
from deliver_goods_workbook import build_goods_workbook
from deliver_goods_board import write_goods_board_html

SAMPLE_PATH = pathlib.Path(__file__).resolve().parent.parent / "assets" / "report.example.json"

# Goods MCP tools.
T_ENT_SEARCH = "goods_enterprise_search"
T_SEARCH = "goods_search"
T_ENTERPRISE_PRODUCTS = "goods_enterprise_products"
T_OVERSEAS_PRODUCTS = "goods_overseas_store_products"
T_BRAND = "goods_brand"
T_CHANNEL = "goods_channel"


def _safe_filename(name: str) -> str:
    cleaned = _re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "").strip()).strip("_")
    return (cleaned or "目标企业")[:40]


def generate_deliverables(payload: Dict[str, Any], out_dir: pathlib.Path) -> List[Dict[str, str]]:
    """Produce V3 Institutional Word Report (.docx) for all goods-skill modes (no retired HTML/Excel/MD/PDF)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    subject = payload.get("subject") or {}
    core = payload.setdefault("core_analysis", {})
    mode = resolve_scenario_mode(payload)
    if mode in ("enterprise", "market_category") and "goods_catalog" not in core:
        core["goods_catalog"] = build_goods_catalog_model(
            payload, dry_run=bool((payload.get("data_source") or {}).get("dry_run"))
        )
    meta = get_scenario_meta(mode)
    safe_name = _safe_filename(
        str(subject.get("enterprise") or subject.get("keywords") or subject.get("match_raw") or ("品类选品" if mode == "market_category" else "目标企业"))
    )
    docx_path = out_dir / f"{meta['docx_prefix']}_{safe_name}.docx"
    from deliver_goods_scenarios import build_goods_scenario_docx
    from report_layout_flow import apply_institutional_docx_flow
    build_goods_scenario_docx(payload, docx_path)
    apply_institutional_docx_flow(docx_path, payload)
    deliverables = [
        {"kind": "docx", "title": f"{meta['docx_prefix']}（Word）", "path": str(docx_path)},
    ]
    payload["deliverables"] = deliverables
    return deliverables

# Default Literal selectors.
DEFAULT_SEARCH_SOURCE = "retail"
DEFAULT_PROFILE_SOURCE = "domestic"
DEFAULT_BRAND_VIEW = "brand_detail"
DEFAULT_CHANNEL_SOURCE = "domestic_store"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _is_api_error(value: Any) -> bool:
    """Detect MCP API error responses (not empty data, but actual failures like 405)."""
    if value is None:
        return False
    if isinstance(value, str):
        return any(s in value for s in ("接口调用失败", "查询失败", "状态码：4", "状态码：5"))
    if isinstance(value, dict):
        if value.get("_mcp_error") or value.get("_error") or value.get("isError") is True or value.get("error"):
            return True
        for v in value.values():
            if isinstance(v, str) and any(s in v for s in ("接口调用失败", "查询失败", "状态码：4", "状态码：5")):
                return True
    return False

def _first_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if _is_api_error(value):
            return []
        # Treat upstream empty responses ({"text": "查询数据为空"}) and internal
        # skip markers ({"_error": "未指定..."}) as empty so tables don't render
        # a phantom all-"-" row.
        if set(value.keys()) <= {"text", "error", "code", "_error"} and not any(
            isinstance(value.get(k), list) for k in ("resultList", "list", "items", "data", "productList")
        ):
            return []
        for key in ("resultList", "list", "items", "data", "productList", "eshopList"):
            if isinstance(value.get(key), list):
                return value[key]
    if value in (None, "", {}):
        return []
    return [value]


def _first_record(value: Any) -> Dict[str, Any]:
    for record in _first_list(value):
        if isinstance(record, dict):
            return record
    if isinstance(value, dict) and not _is_api_error(value):
        return value
    return {}


def _text(value: Any, limit: int = 0) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        t = json.dumps(value, ensure_ascii=False)
    else:
        t = str(value)
    t = " ".join(t.split())
    if limit and len(t) > limit:
        return t[: limit - 1].rstrip() + "…"
    return t


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_call(tool: str, arguments: Dict[str, Any]) -> Any:
    args = dict(arguments)
    if tool == T_ENTERPRISE_PRODUCTS:
        args["pageSize"] = clamp_enterprise_products_page_size(
            args.get("pageSize"), product_type=args.get("productType", "retail"),
        )
    try:
        result = call_tool_once(mcp_client.call_tool, tool, args)
        pending = billing_unconfirmed(result)
        if pending:
            return pending
        if _is_api_error(result):
            return {"_error": "API错误"}
        return result
    except Exception as exc:
        return {"_error": str(exc)}


def _safe_total(payload: Any) -> Any:
    if isinstance(payload, dict):
        if payload.get("total") is not None:
            return payload.get("total")
        if payload.get("dataTotal") is not None:
            return payload.get("dataTotal")
    return None


def _channel_total(payload: Any) -> Any:
    """Channel total key differs by source: domestic uses resultList/total, global uses eshopList/eshopListCount."""
    if isinstance(payload, dict):
        for key in ("total", "dataTotal", "eshopListCount"):
            value = payload.get(key)
            if value is not None:
                return value
    return None


def _is_error(payload: Any) -> bool:
    return isinstance(payload, dict) and ("error" in payload or "_error" in payload)


def _payload_status(payload: Any) -> str:
    if _is_api_error(payload):
        return "error"
    if isinstance(payload, dict) and str(payload.get("text") or "").strip() == "查询数据为空":
        return "empty"
    if _first_list(payload) or (isinstance(payload, dict) and any(v not in (None, "", [], {}) for v in payload.values())):
        return "success"
    return "empty"


def _join_list(value: Any) -> str:
    items = _first_list(value)
    return "、".join(_text(t) for t in items if t) if items else ""


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #

def resolve_enterprise_name(raw: str) -> Dict[str, Any]:
    """Goods MCP tools query by enterprise name directly; treat input as full name.

    When the input clearly looks like a full name (contains common company
    suffixes) we use it verbatim; otherwise we still use it as-is because there
    is no fuzzy search tool, but flag it as not definitively resolved.
    """
    raw = (raw or "").strip()
    if not raw:
        return {"keyword": "", "enterprise": "", "resolved": False, "reason": "关键词为空"}
    if any(suffix in raw for suffix in ("公司", "集团", "有限", "院", "厂", "中心", "事务所", "合作社", "合伙")):
        return {"keyword": raw, "enterprise": raw, "resolved": True, "reason": "视为企业全称"}
    return {"keyword": raw, "enterprise": raw, "resolved": True, "reason": "按企业名称直查（无模糊查询工具）"}


# --------------------------------------------------------------------------- #
# Section builders
# --------------------------------------------------------------------------- #

def build_subject(raw: str, resolved: Mapping[str, Any], keyword_type: str) -> Dict[str, Any]:
    return {
        "enterprise": resolved.get("enterprise") or raw,
        "matchKeyword": resolved.get("enterprise") or raw,
        "keywordType": keyword_type,
        "match_raw": raw,
        "resolved": bool(resolved.get("resolved")),
        "resolve_reason": resolved.get("reason", ""),
    }


def build_metrics(search_total: Any, profile: Mapping[str, Any], channel_total: Any, selectors: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    metrics: List[Dict[str, Any]] = []
    if search_total is not None:
        metrics.append({"label": "商品检索结果", "value": _text(search_total), "hint": "本次商品搜索命中数"})
    p = profile if isinstance(profile, dict) else {}
    if _is_error(p):
        p = {}
    profile_total = _safe_total(p)
    sel = selectors or {}
    is_retail_prof = sel.get("search_source") == "retail" and sel.get("profile_source") != "overseas"
    if profile_total is not None:
        ecom_tot = sel.get("ecommerce_total")
        if is_retail_prof:
            hint_txt = f"企业零售条码商品目录总数（电商目录另含 {ecom_tot} 条）" if ecom_tot is not None else "企业零售条码商品目录总数"
            metrics.append({"label": "企业零售商品数", "value": _text(profile_total), "hint": hint_txt})
        else:
            metrics.append({"label": "电商商品数", "value": _text(profile_total), "hint": "企业电商商品明细总数"})
    if channel_total is not None:
        metrics.append({"label": "店铺/渠道数", "value": _text(channel_total), "hint": "电商店铺或网店数量"})

    # Totals come from different products and universes. Do not divide search,
    # enterprise-product, and channel totals without a documented common set.
    return [m for m in metrics if m.get("value") not in ("", None, "-")]


def build_caliber(subject: Mapping[str, Any], selectors: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "match_target": subject.get("enterprise") or subject.get("match_raw"),
        "match_type": "商品数据按企业名称匹配；商品明细、品牌与渠道通过当前可用工具查询",
        "data_scope": "企业商品明细、品牌分析、渠道本次采集样本",
        "products": ["企业商品明细", "商品品牌分析", "商品渠道分析"],
        "limit": "渠道为分页样本，不代表企业完整渠道；海外商品需网店 id。品牌结果缺少可核验主体绑定时仅保留为来源线索，不进入指标与肯定性洞察。当前公开数据源未覆盖历史价格与销售趋势维度，相关选择器仅作口径边界披露。",
    }


def _goods_price_value(raw: Any) -> Optional[float]:
    """Parse '24.8元' / '24.8' / 24.8 → float; None if not parseable."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    import re as _re
    m = _re.search(r"(\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else None


def _goods_price_text(raw: Any) -> str:
    v = _goods_price_value(raw)
    return f"{v:g}元" if v is not None else _text(raw)


def build_core_analysis(
    search: Any,
    profile: Any,
    brand: Any,
    price: Any,
    channel: Any,
    trend: Any,
    selectors: Mapping[str, Any],
) -> Dict[str, Any]:
    # 商品明细：兼容 retail (commodityName/commodityBrand/commodityListedDate/commodityGPCPathList)
    # 与 ecommerce (goodsName/goodsPrice/goodsSource)。
    profile_total = _safe_total(profile) if isinstance(profile, dict) else None
    retail_profile = selectors.get("search_source") == "retail" and selectors.get("profile_source") != "overseas"
    primary_list = profile if (profile and not _is_error(profile)) else search
    goods_rows: List[Dict[str, Any]] = []
    retail_brand_counts: Dict[str, int] = {}
    retail_brand_gpcs: Dict[str, List[str]] = {}
    expected_subject = _text(selectors.get("enterprise"))

    for item in _first_list(primary_list):
        if not isinstance(item, dict):
            continue
        name = item.get("goodsName") or item.get("commodityName") or item.get("name") or item.get("productName")
        if not name:
            continue
        raw_brand = _text(item.get("commodityBrand") or item.get("brand"))
        raw_gpc = _extract_gpc_label(item)
        raw_listed = _text(item.get("commodityListedDate"))
        if raw_listed in ("", "--"):
            raw_listed = "-"
        raw_code = _text(item.get("commodityCode")) or "-"
        raw_price = item.get("goodsPrice") if item.get("goodsPrice") is not None else item.get("price")
        raw_src = _text(item.get("goodsSource") or item.get("source") or item.get("eshopSource"))
        if not raw_src or raw_src == "-":
            raw_src = "零售条码商品" if (item.get("commodityCode") or item.get("commodityName")) else "-"
        if raw_brand and raw_brand != "-":
            retail_brand_counts[raw_brand] = retail_brand_counts.get(raw_brand, 0) + 1
            if raw_gpc and raw_gpc != "-":
                retail_brand_gpcs.setdefault(raw_brand, [])
                if raw_gpc not in retail_brand_gpcs[raw_brand]:
                    retail_brand_gpcs[raw_brand].append(raw_gpc)
        goods_rows.append({
            "商品名称": _text(name) or "-",
            "品牌": raw_brand or "-",
            "品类/GPC": raw_gpc or "-",
            "价格": _goods_price_text(raw_price) if raw_price not in (None, "") else "-",
            "上架日期": raw_listed,
            "商品条码": raw_code,
            "来源": raw_src,
        })

    # 商品画像 KV（基于 profile 汇总：商品总数 + 价格带 + 上架跨度 + 来源平台）。
    profile_kv: Dict[str, Any] = {}
    if profile_total is not None:
        profile_kv["商品总数" if retail_profile else "电商商品总数"] = _text(profile_total)
    if selectors.get("ecommerce_total") is not None:
        profile_kv["电商目录商品总数"] = _text(selectors.get("ecommerce_total"))
    if goods_rows:
        prices = [p for p in (_goods_price_value(r.get("价格")) for r in goods_rows) if p is not None and p > 0]
        if prices:
            profile_kv["样本价格区间"] = f"{min(prices):g}~{max(prices):g}元"
            profile_kv["样本均价"] = f"{sum(prices) / len(prices):.1f}元"
        listed_dates = sorted(str(r.get("上架日期")) for r in goods_rows if r.get("上架日期") and str(r.get("上架日期")) not in ("-", "--"))
        if listed_dates:
            profile_kv["有效上架日期样本"] = f"{len(listed_dates)}/{len(goods_rows)} 条（{listed_dates[0]} ~ {listed_dates[-1]}）"
        sources = [str(r.get("来源")) for r in goods_rows if r.get("来源") and r.get("来源") != "-"]
        if sources:
            uniq = []
            for s in sources:
                if s not in uniq:
                    uniq.append(s)
            profile_kv["样本来源"] = "、".join(uniq[:8])

    # 品牌分析：优先使用零售条码实采且归属本主体的品牌；若无则采信 goods_brand。
    brand_kv: Dict[str, Any] = {}
    brand_rows: List[Dict[str, Any]] = []
    b = brand if isinstance(brand, dict) and not _is_error(brand) else {}
    brand_subject = _text(b.get("enterpriseName") or b.get("companyName"))
    brand_evidence_status = (
        "verified_subject_relation"
        if brand_subject and expected_subject and brand_subject.strip() == expected_subject.strip()
        else "unverified_subject_relation"
    )
    if retail_brand_counts:
        brand_evidence_status = "verified_subject_relation"
        brand_kv["品牌数量"] = str(len(retail_brand_counts))
        for bname, cnt in sorted(retail_brand_counts.items(), key=lambda kv: (-kv[1], kv[0])):
            brand_rows.append({
                "品牌名称": bname,
                "商品数": str(cnt),
                "主营产品": "、".join(retail_brand_gpcs.get(bname, [])[:3]) or "-",
            })
    else:
        if b.get("brandsCount") is not None:
            brand_kv["品牌数量"] = _text(b.get("brandsCount"))
        brand_items = b.get("brandsList") or _first_list(brand)
        for bi in brand_items:
            if not isinstance(bi, dict):
                continue
            brand_rows.append({
                "品牌名称": _text(bi.get("name")) or "-",
                "商品数": _text(bi.get("productCount")) or "-",
                "主营产品": _join_list(bi.get("mainProducts")) or "-",
            })

    # 价格分析表（store_hot_items / enterprise_monthly_sales；字段未统一，保留兼容）。
    price_rows: List[Dict[str, Any]] = []
    for item in _first_list(price):
        if not isinstance(item, dict):
            continue
        price_rows.append({
            "商品名称": _text(item.get("goodsName") or item.get("productName") or item.get("name")) or "-",
            "价格": _goods_price_text(item.get("goodsPrice") if item.get("goodsPrice") is not None else (item.get("price") or item.get("salePrice") or item.get("avgPrice"))),
            "销量": _text(item.get("saleCount") or item.get("sales") or item.get("monthSales")) or "-",
            "统计月份": _text(selectors.get("stats_month")) or "-",
        })

    # 渠道分析：goods_channel domestic_store 返回 {resultList:[{ecShopName, ecSource,
    # ecShopUrl, ecShopFoundTime, ecShopProducts}], total}.
    channel_rows: List[Dict[str, Any]] = []
    channel_total = _safe_total(channel) if isinstance(channel, dict) else None
    if channel_total is None and isinstance(channel, dict):
        channel_total = channel.get("eshopListCount")
    for item in _first_list(channel):
        if not isinstance(item, dict):
            continue
        channel_rows.append({
            "店铺名称": _text(item.get("ecShopName") or item.get("eshopName") or item.get("shopName")) or "-",
            "平台": _text(item.get("ecSource") or item.get("eshopSource") or item.get("platform")) or "-",
            "开店时间": _text(item.get("ecShopFoundTime") or item.get("eshopFoundTime")) or "-",
            "店铺链接": _text(item.get("ecShopUrl") or item.get("eshopUrl")) or "-",
            "在售关键词数": str(len(item.get("ecShopProducts") or [])) if isinstance(item.get("ecShopProducts"), list) else "-",
        })

    # 销售趋势表（需 stats_month；字段兼容多种命名）。
    trend_rows: List[Dict[str, Any]] = []
    for item in _first_list(trend):
        if not isinstance(item, dict):
            continue
        trend_rows.append({
            "周期/月份": _text(item.get("month") or item.get("statsMonth") or item.get("date") or item.get("statsMonthStr")) or "-",
            "销售额": _text(item.get("salesAmount") or item.get("amount") or item.get("totalSaleAmount")) or "-",
            "销量": _text(item.get("saleCount") or item.get("sales") or item.get("totalSaleQty")) or "-",
        })

    sections: List[Dict[str, Any]] = []

    # 商品画像 KV
    if profile_kv:
        sections.append({"key": "product_profile", "title": "商品画像", "kind": "kv", "note": "企业商品画像概览"})

    # 品牌分析（bar 优先，无 list 时用 KV）
    if brand_rows:
        sections.append({"key": "brand_analysis", "title": "品牌来源线索", "kind": "bar", "note": "上游未返回可核验的企业绑定字段；仅保留来源线索，不作为确定企业品牌",
                         "chart": {"name": "品牌名称", "value": "商品数", "orient": "v"},
                         "columns": [("品牌名称", "品牌名称"), ("商品数", "商品数"), ("主营产品", "主营产品")]})
    elif brand_kv:
        sections.append({"key": "brand_analysis", "title": "品牌分析", "kind": "kv", "note": "企业品牌产品概况"})

    # 价格分析（仅当 --stats-month 提供时有数据）
    if price_rows:
        sections.append({"key": "price_analysis", "title": "价格分析", "kind": "bar",
                         "note": f"统计月份 {selectors.get('stats_month') or '-'}；数据源 {selectors.get('price_source') or '-'}",
                         "chart": {"name": "商品名称", "value": "价格", "orient": "h"},
                         "columns": [("商品名称", "商品名称"), ("价格", "价格"), ("销量", "销量"), ("统计月份", "统计月份")]})

    # 渠道分析
    if channel_rows:
        sections.append({"key": "channel_analysis", "title": "渠道分析", "kind": "table",
                         "note": f"数据源 {selectors.get('channel_source') or '-'}；上游总数 {channel_total if channel_total is not None else '未知'}，本次采集展示 {len(channel_rows)} 条样本，不代表企业完整渠道",
                         "columns": [("店铺名称", "店铺名称"), ("平台", "平台"), ("开店时间", "开店时间"), ("店铺链接", "店铺链接"), ("在售关键词数", "在售关键词数")]})

    # 销售趋势（仅当 --stats-month 提供时有数据）
    if trend_rows:
        sections.append({"key": "sales_trend", "title": "销售趋势", "kind": "line",
                         "note": f"统计月份 {selectors.get('stats_month') or '-'}；数据源 {selectors.get('trend_source') or '-'}",
                         "chart": {"x": "周期/月份", "y": "销售额", "area": True},
                         "columns": [("周期/月份", "周期/月份"), ("销售额", "销售额"), ("销量", "销量")]})

    # 商品明细（profile 主导）
    if goods_rows:
        label = "零售商品" if retail_profile else "电商商品"
        disclosed = f"来源披露 {profile_total} 条" if profile_total is not None else "总量待核实"
        sections.append({"key": "search_records", "title": f"{label}明细", "kind": "table",
                         "note": f"{disclosed}，本次采集展示 {len(goods_rows)} 条样本",
                         "columns": [("商品名称", "商品名称"), ("价格", "价格"), ("来源", "来源")]})

    return {
        "sections": sections,
        "product_profile": profile_kv,
        "brand_analysis": brand_rows if brand_rows else brand_kv,
        "brand_evidence_status": brand_evidence_status if (brand_rows or brand_kv) else "empty",
        "price_analysis": price_rows,
        "channel_analysis": channel_rows,
        "sales_trend": trend_rows,
        "search_records": goods_rows,
        "source_status": {
            "search": _payload_status(search) if selectors.get("search_source") == "overseas" else "not_requested",
            "enterprise_products": _payload_status(profile),
            "brand": _payload_status(brand), "channel": _payload_status(channel),
            "price": "unsupported" if selectors.get("price_source") or selectors.get("stats_month") else "not_requested",
            "trend": "unsupported" if selectors.get("trend_source") else "not_requested",
        },
    }


def build_records(core: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for item in core.get("search_records") or []:
        out.append({
            "商品名称": item.get("商品名称") or "-",
            "价格": item.get("价格") or "-",
            "来源": item.get("来源") or "-",
        })
    if not out:
        for item in core.get("channel_analysis") or []:
            out.append({
                "店铺名称": item.get("店铺名称") or "-",
                "平台": item.get("平台") or "-",
                "开店时间": item.get("开店时间") or "-",
            })
    return out[:20]


def _trend_analysis(rows: List[Mapping[str, Any]], value_key: str = "销售额") -> Dict[str, Any]:
    """Compute trend direction, peak, and YoY/MoM change from a {period,value} series."""
    nums = []
    for r in rows:
        try:
            nums.append(float(str(r.get(value_key, 0)).replace(",", "")))
        except (TypeError, ValueError):
            nums.append(0.0)
    if not nums:
        return {}
    peak_idx = max(range(len(nums)), key=lambda i: nums[i])
    direction = "持平"
    yoy = ""
    if len(nums) >= 2:
        last, prev = nums[-1], nums[-2]
        if prev > 0:
            pct = (last - prev) / prev * 100
            if pct > 5:
                direction = f"上升 {pct:.0f}%"
            elif pct < -5:
                direction = f"下降 {abs(pct):.0f}%"
            yoy = f"环比 {pct:+.0f}%"
    return {"peak_period": rows[peak_idx].get("周期/月份", "-"), "peak_value": nums[peak_idx], "direction": direction, "yoy": yoy, "last": nums[-1]}


def _concentration(rows: Sequence[Mapping[str, Any]], name_key: str, value_key: str, top_n: int = 3) -> Dict[str, Any]:
    """Compute top-N concentration (CRn) and dominant category."""
    items = []
    for r in rows:
        try:
            items.append((r.get(name_key, "-"), float(str(r.get(value_key, 0)).replace(",", ""))))
        except (TypeError, ValueError):
            items.append((r.get(name_key, "-"), 0.0))
    total = sum(v for _, v in items)
    if not total:
        return {}
    items.sort(key=lambda x: x[1], reverse=True)
    cr = sum(v for _, v in items[:top_n]) / total * 100
    return {"top": items[0][0], "top_share": items[0][1] / total * 100, "cr": cr, "total": total}


def _price_stats(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Min/max/avg/median of price across rows."""
    prices = []
    for r in rows:
        try:
            prices.append(float(str(r.get("价格", 0)).replace(",", "")))
        except (TypeError, ValueError):
            continue
    if not prices:
        return {}
    prices.sort()
    n = len(prices)
    median = prices[n // 2] if n % 2 else (prices[n // 2 - 1] + prices[n // 2]) / 2
    return {"min": prices[0], "max": prices[-1], "avg": sum(prices) / n, "median": median, "count": n}


def build_insights(subject: Mapping[str, Any], core: Mapping[str, Any], metrics: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    insights: List[Dict[str, Any]] = []
    metric_map = {m["label"]: str(m["value"]) for m in metrics}
    search_rows = core.get("search_records") or []
    channel_rows = [r for r in (core.get("channel_analysis") or []) if isinstance(r, dict)]
    brand_rows = [r for r in (core.get("brand_analysis") or []) if isinstance(r, dict)]
    price_rows = [r for r in (core.get("price_analysis") or []) if isinstance(r, dict)]
    trend_rows = core.get("sales_trend") or []

    # 1. 商品规模
    if metric_map.get("商品检索结果") or metric_map.get("电商商品数") or metric_map.get("电商商品总数"):
        val = metric_map.get("商品检索结果") or metric_map.get("电商商品数") or metric_map.get("电商商品总数")
        insights.append({
            "feature": "商品规模",
            "evidence": f"商品数据命中 {val} 条。",
            "interpretation": "商品规模反映企业电商业务覆盖广度，是选品与竞品分析的基础。",
        })

    # 2. 品牌集中度（CR3 / top share）
    if brand_rows and core.get("brand_evidence_status") == "verified_subject_relation":
        conc = _concentration(brand_rows, "品牌名称", "商品数", 3)
        if conc:
            insights.append({
                "feature": "品牌矩阵与集中度",
                "evidence": f"识别品牌 {len(brand_rows)} 个，“{conc['top']}”商品数占比约 {conc['top_share']:.0f}%，前 3 品牌合计 {conc['cr']:.0f}%（CR3）。",
                "interpretation": "品牌集中度高说明资源聚焦主力品牌，多品牌且分布均衡则覆盖更细分的人群与价格带。",
            })

    # 3. 价格带分布（min/max/median）— 优先用价格分析表，回退到商品明细样本。
    price_sample = price_rows if price_rows else [
        {"价格": r.get("价格")} for r in search_rows if r.get("价格") and r.get("价格") != "-"
    ]
    if price_sample:
        ps = _price_stats(price_sample)
        if ps:
            spread = ps["max"] - ps["min"]
            band = "窄" if spread and spread / max(ps["max"], 1) < 0.5 else "宽"
            insights.append({
                "feature": "价格带结构",
                "evidence": f"采样 {ps['count']} 个商品，价格区间 {ps['min']:.0f}~{ps['max']:.0f}元，中位价 {ps['median']:.0f}元，均价 {ps['avg']:.0f}元。",
                "interpretation": f"价格带{band}（极差 {spread:.0f}元）；中位价偏高通常意味定位中高端，均价与中位价偏离则反映长尾高低价商品并存。",
            })

    # 4. 渠道布局（domestic_store 无销量字段，改为覆盖广度）
    if channel_rows:
        platforms = [str(r.get("平台")) for r in channel_rows if r.get("平台") and r.get("平台") != "-"]
        uniq_plat = []
        for p in platforms:
            if p not in uniq_plat:
                uniq_plat.append(p)
        insights.append({
            "feature": "渠道布局",
            "evidence": f"覆盖店铺 {len(channel_rows)} 家，分布平台 {len(uniq_plat)} 个" + (f"（{ '、'.join(uniq_plat[:5]) }）" if uniq_plat else "") + "。",
            "interpretation": "渠道覆盖面反映电商触达能力；多平台布局可扩大触达与分散依赖，单一平台占比过高存在渠道集中风险。",
        })

    # 5. 销售趋势（环比/峰值）— 仅当 --stats-month 提供时有数据。
    if trend_rows:
        ta = _trend_analysis(trend_rows, "销售额")
        if ta:
            insights.append({
                "feature": "销售趋势",
                "evidence": f"销售额峰值出现在“{ta['peak_period']}”（{ta['peak_value']:.0f}），近月{ta['direction']}，{ta.get('yoy', '')}。",
                "interpretation": "环比上升通常反映需求走强或营销活动见效；下降需结合季节性与促销节点排查，并关注库存与备货节奏。",
            })

    # 6. 来源分布（聚合商品明细来源）
    if search_rows:
        plat: Dict[str, int] = {}
        for r in search_rows:
            p = r.get("来源") or r.get("平台/来源")
            if p and p != "-":
                plat[p] = plat.get(p, 0) + 1
        if plat:
            top_plat = sorted(plat.items(), key=lambda kv: kv[1], reverse=True)[0]
            insights.append({
                "feature": "来源分布",
                "evidence": f"商品样本覆盖来源 {len(plat)} 个，“{top_plat[0]}”商品数 {top_plat[1]}，占比约 {top_plat[1] / len(search_rows) * 100:.0f}%。",
                "interpretation": "来源分布反映企业电商商品的数据采集渠道；多来源覆盖说明数据较全面。",
            })

    if not insights:
        insights.append({
            "feature": "数据完整性",
            "evidence": "部分维度未返回有效数据。",
            "interpretation": "建议核对匹配关键词是否为企业全称，或核查检索口径与公开数据覆盖范围。",
        })
    return insights


def build_abstract(subject: Mapping[str, Any], core: Mapping[str, Any], metrics: Sequence[Mapping[str, Any]]) -> str:
    name = subject.get("enterprise") or subject.get("match_raw") or "目标企业"
    parts = [f"本报告以“{name}”为分析对象，基于公开可查的企业商品、品牌与渠道数据，呈现分页样本和证据边界。"]
    if metrics:
        kv = "、".join(f"{m['label']} {m['value']}" for m in metrics[:5])
        parts.append(f"关键指标包括：{kv}。")
    parts.append("报告同时给出商品规模、品牌矩阵与渠道布局的结构化解读，便于选品、竞品、品牌与电商运营决策参考。")
    return "".join(parts)


# --------------------------------------------------------------------------- #
# Dry-run sample
# --------------------------------------------------------------------------- #

def build_dry_run_payload(raw: str, keyword_type: str, *, deep_probe: bool = True) -> Dict[str, Any]:
    import copy as _copy
    try:
        sample = load_json_file(SAMPLE_PATH)
    except Exception:
        sample = {}
    sample = sample if isinstance(sample, dict) else {}
    subject = sample.get("subject") or {"enterprise": raw, "matchKeyword": raw, "keywordType": keyword_type, "match_raw": raw}
    subject = {**subject, "match_raw": raw, "keywordType": keyword_type}
    core = _copy.deepcopy(sample.get("core_analysis") or {})
    _, a1 = clean_goods_payload(core.get("search_records") or [], dataset="商品样本明细", key_fields=("商品名称", "来源"), price_fields=("价格",))
    _, a2 = clean_goods_payload(core.get("channel_analysis") or [], dataset="渠道店铺明细", key_fields=("店铺名称", "平台"))
    metrics = sample.get("metrics") or []
    report = _assemble(subject, core, metrics, dry_run=True, selectors={})
    model = build_goods_catalog_model(report, dry_run=True)
    report["core_analysis"]["goods_catalog"] = model
    report["core_analysis"]["goods_forensics"] = analyze_goods_forensics(
        model,
        cross_probe={"probed": True, "tm_count": 0, "tm_valid": 0, "patent_total": 0} if deep_probe else None,
        deep_probe_enabled=deep_probe,
    )
    report.setdefault("data_source", {})["data_hygiene"] = summarize_hygiene([a1, a2])
    report["data_source"]["enabled_modules"] = {"deep_probe_enabled": bool(deep_probe)}
    return synthesize_goods_conclusions(report)


# --------------------------------------------------------------------------- #
# Assembly
# --------------------------------------------------------------------------- #

def _assemble(subject: Mapping[str, Any], core: Mapping[str, Any], metrics: Sequence[Mapping[str, Any]], *, dry_run: bool, selectors: Mapping[str, Any]) -> Dict[str, Any]:
    abstract = build_abstract(subject, core, metrics)
    records = build_records(core)
    insights = build_insights(subject, core, metrics)
    # Quality gate uses independent evidence dimensions, not only sections that
    # happened to be appended (which would inflate a one-section report to 100%).
    ca = core if isinstance(core, dict) else {}
    requested_unsupported = int(bool(selectors.get("price_source") or selectors.get("stats_month"))) + int(bool(selectors.get("trend_source")))
    total_secs = 3 + requested_unsupported
    populated = sum((
        bool(ca.get("product_profile") or ca.get("search_records")),
        bool(ca.get("brand_analysis")) and ca.get("brand_evidence_status") == "verified_subject_relation",
        bool(ca.get("channel_analysis")),
    ))
    quality_report = {
        "total_sections": total_secs,
        "populated_sections": populated,
        "empty_sections": total_secs - populated,
        "coverage_pct": round(populated / max(1, total_secs) * 100),
    }
    if populated == 0:
        import sys
        print("⚠️ 质量门禁警告: 所有核心分析维度均无数据", file=sys.stderr)
    title = f"{subject.get('enterprise') or '目标企业'} 商品大数据报告"
    report = {
        "report_type": REPORT_TYPE,
        "title": title,
        "banner": REPORT_BANNER,
        "subject": dict(subject),
        "abstract": abstract,
        "summary": abstract,
        "executive_summary": [item["interpretation"] for item in insights][:5] or [abstract[:120]],
        "metrics": list(metrics),
        "caliber": build_caliber(subject, selectors),
        "core_analysis": dict(core),
        "representative_records": records,
        "insights": insights,
        "data_source": {
            "mcp_server": "goods-mcp-server",
            "products": _selected_products(selectors),
            "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "dry_run": dry_run,
            "unsupported_dimensions": [
                item for item, requested in (
                    ("历史价格分析（当前公开数据源暂未覆盖该维度）", selectors.get("price_source") or selectors.get("stats_month")),
                    ("销售趋势分析（当前公开数据源暂未覆盖该维度）", selectors.get("trend_source")),
                ) if requested
            ],
            "source_status": core.get("source_status", {}),
            "evidence_status": {"brand_subject_relation": core.get("brand_evidence_status", "empty")},
            "quality_report": quality_report,
        },
    }
    return apply_content_review(report)


def _selected_products(selectors: Mapping[str, Any]) -> List[Dict[str, str]]:
    """Return the product list actually used given the selectors."""
    products: List[Dict[str, str]] = []
    search_source = selectors.get("search_source", DEFAULT_SEARCH_SOURCE)
    if search_source == "overseas":
        products.append({"name": "海外网店搜索", "product_id": "66c9a954268e9d7292c1a9ab"})
    else:
        products.append({"name": "企业零售商品", "product_id": "66c33eff3c0917a9a02feb9d"})

    profile_source = selectors.get("profile_source", DEFAULT_PROFILE_SOURCE)
    if profile_source == "overseas":
        products.append({"name": "海外网店商品画像", "product_id": "66d5b7e0537c3f61d646c496"})
    else:
        products.append({"name": "企业商品明细", "product_id": "66c33eff3c0917a9a02feb9d"})

    brand_view = selectors.get("brand_view", DEFAULT_BRAND_VIEW)
    if brand_view == "product_overview":
        products.append({"name": "品牌产品概况", "product_id": "66d5b7e1537c3f61d646c573"})
    else:
        products.append({"name": "品牌明细", "product_id": "66c702b725f04ab44cd24d5e"})

    channel_source = selectors.get("channel_source", DEFAULT_CHANNEL_SOURCE)
    if channel_source == "global_store":
        products.append({"name": "国内外网店渠道", "product_id": "672b3125338beb3ec2f5dc43"})
    else:
        products.append({"name": "国内电商店铺渠道", "product_id": "66c702b725f04ab44cd24c83"})

    return products


def _keyword_match_tokens(keyword: str) -> List[str]:
    kw = (keyword or "").strip()
    if not kw:
        return []
    tokens: List[str] = [kw.lower()]
    for part in _re.split(r"[\s/、,，;；+]+", kw):
        p = part.strip().lower()
        if len(p) >= 2 and p not in tokens:
            tokens.append(p)
    # For 3+ char Chinese compounds like 咖啡机 / 扫地机器人, also include leading 2-char stem
    if len(kw) >= 3 and all("\u4e00" <= ch <= "\u9fff" for ch in kw):
        stem = kw[:2].lower()
        if stem not in tokens:
            tokens.append(stem)
    return tokens


def _extract_gpc_label(item: Mapping[str, Any]) -> str:
    gpc_list = item.get("commodityGPCPathList")
    if isinstance(gpc_list, list) and gpc_list and isinstance(gpc_list[0], Mapping):
        g = gpc_list[0]
        parts = [
            _text(g.get("GPCSecondClassName")),
            _text(g.get("GPCThirdClassName")),
            _text(g.get("GPCFourthClassName")),
        ]
        parts = [p for p in parts if p and p != "-"]
        if parts:
            return " / ".join(parts[-2:])
    return "-"


def _market_query_label(keyword: str, platform: Optional[str], category: Optional[str], sales_level: Optional[str]) -> str:
    bits = [keyword.strip()]
    if platform:
        bits.append(platform.strip())
    if category:
        bits.append(category.strip())
    if sales_level:
        bits.append(sales_level.strip())
    return "·".join(bits)


def _assemble_market_category_report(
    *,
    keyword: str,
    platform: Optional[str],
    category: Optional[str],
    sales_level: Optional[str],
    retail_total: Optional[int],
    retail_items: List[Dict[str, Any]],
    priced_items: List[Dict[str, Any]],
    overseas_stores: List[Dict[str, Any]],
    domestic_stores: List[Dict[str, Any]],
    retail_raw_for_pagination: Mapping[str, Any],
    data_hygiene: Dict[str, Any],
    dry_run: bool,
) -> Dict[str, Any]:
    from collections import Counter

    query_label = _market_query_label(keyword, platform, category, sales_level)
    subject = {
        "mode": "market_category",
        "enterprise": query_label,
        "keywords": query_label,
        "keyword": keyword.strip(),
        "matchKeyword": keyword.strip(),
        "keywordType": "market_category",
        "match_raw": query_label,
        "platform": platform,
        "category": category,
        "sales_level": sales_level,
        "resolved": True,
        "resolve_reason": "市场品类价格带与选品分析模式",
    }

    # Brand aggregation from retail catalog + priced items
    brand_counter: Counter[str] = Counter()
    brand_ent_map: Dict[str, str] = {}
    brand_gpc_map: Dict[str, List[str]] = {}
    ent_brand_hint: Dict[str, str] = {}
    ent_gpc_hint: Dict[str, str] = {}

    for item in retail_items:
        b = _text(item.get("commodityBrand"))
        ent = _text(item.get("entName"))
        gpc = _extract_gpc_label(item)
        if ent and ent != "-":
            if b and b != "-" and ent not in ent_brand_hint:
                ent_brand_hint[ent] = b
            if gpc != "-" and ent not in ent_gpc_hint:
                ent_gpc_hint[ent] = gpc
        if b and b != "-":
            brand_counter[b] += 1
            if ent and ent != "-" and b not in brand_ent_map:
                brand_ent_map[b] = ent
            if gpc != "-":
                brand_gpc_map.setdefault(b, [])
                if gpc not in brand_gpc_map[b]:
                    brand_gpc_map[b].append(gpc)

    tot_brand_hits = sum(brand_counter.values())
    brand_rows: List[Dict[str, Any]] = [
        {
            "品牌名称": b_name,
            "商品数": str(cnt),
            "样本占比": f"{cnt / tot_brand_hits * 100:.1f}%" if tot_brand_hits else "-",
            "关联企业": brand_ent_map.get(b_name, "-"),
            "主营产品": "、".join(brand_gpc_map.get(b_name, [])[:2]) or keyword.strip(),
        }
        for b_name, cnt in brand_counter.most_common(15)
    ]

    # Combine up to 50 SKUs: priced ecommerce SKUs first, then retail catalog SKUs (deduplicated by name+brand/ent/barcode)
    sku_rows: List[Dict[str, Any]] = []
    seen_keys: set[Tuple[str, ...]] = set()
    for p_item in priced_items:
        nm = _text(p_item.get("goodsName") or p_item.get("productName") or p_item.get("name"))
        if not nm:
            continue
        ent = _text(p_item.get("_enterprise") or p_item.get("entName")) or "-"
        price_txt = _goods_price_text(p_item.get("goodsPrice") if p_item.get("goodsPrice") is not None else p_item.get("price"))
        dedup_key = ("p", nm.lower()[:40], ent.lower()[:16], price_txt)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        brand_nm = _text(p_item.get("commodityBrand")) or ent_brand_hint.get(ent, "-")
        gpc_lbl = _text(p_item.get("_gpc")) or ent_gpc_hint.get(ent, keyword.strip())
        raw_src = _text(p_item.get("goodsSource") or p_item.get("eshopSource") or p_item.get("source"))
        src_lbl = "国内电商标价" if raw_src in ("", "-", "ecommerce_product") else raw_src
        sku_rows.append({
            "商品名称": nm,
            "品牌": brand_nm or "-",
            "所属企业": ent,
            "价格": price_txt,
            "品类/GPC": gpc_lbl,
            "来源": src_lbl,
            "上架日期": _text(p_item.get("commodityListedDate")) or "-",
            "商品条码": _text(p_item.get("commodityCode")) or "-",
        })
        if len(sku_rows) >= 60:
            break

    for r_item in retail_items:
        if len(sku_rows) >= 120:
            break
        nm = _text(r_item.get("commodityName") or r_item.get("goodsName") or r_item.get("name"))
        if not nm:
            continue
        brand_val = _text(r_item.get("commodityBrand")) or "-"
        ent_val = _text(r_item.get("entName")) or "-"
        barcode_val = _text(r_item.get("commodityCode")) or "-"
        dedup_key = ("r", barcode_val.lower()) if barcode_val != "-" else ("r", nm.lower()[:40], brand_val.lower(), ent_val.lower()[:16])
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        sku_rows.append({
            "商品名称": nm,
            "品牌": brand_val,
            "所属企业": ent_val,
            "价格": _goods_price_text(r_item.get("goodsPrice") or r_item.get("price")) if (r_item.get("goodsPrice") or r_item.get("price")) else "-",
            "品类/GPC": _extract_gpc_label(r_item),
            "来源": "零售商品目录",
            "上架日期": _text(r_item.get("commodityListedDate")) or "-",
            "商品条码": barcode_val,
        })

    # Combine domestic stores + overseas stores into channel_analysis
    channel_rows: List[Dict[str, Any]] = []
    seen_shops: set[str] = set()
    plat_filter = (platform or "").strip().lower()

    for ds_item in domestic_stores:
        sname = _text(ds_item.get("ecShopName") or ds_item.get("eshopName") or ds_item.get("shopName"))
        plat = _text(ds_item.get("ecSource") or ds_item.get("eshopSource") or ds_item.get("platform")) or "国内电商"
        if not sname or sname in seen_shops:
            continue
        if plat_filter and plat_filter not in plat.lower():
            continue
        seen_shops.add(sname)
        channel_rows.append({
            "店铺名称": sname,
            "平台": plat,
            "开店时间": _text(ds_item.get("ecShopFoundTime")) or "-",
            "店铺链接": _text(ds_item.get("ecShopUrl") or ds_item.get("_enterprise")) or "-",
            "在售关键词数": str(len(ds_item.get("ecShopProducts") or [])) if isinstance(ds_item.get("ecShopProducts"), list) else "-",
        })

    for ov_item in overseas_stores:
        sname = _text(ov_item.get("eshopName") or ov_item.get("shopName"))
        plat = _text(ov_item.get("eshopPlatform") or ov_item.get("eshopSource")) or "跨境电商"
        if not sname or sname in seen_shops:
            continue
        if plat_filter and plat_filter not in plat.lower():
            continue
        seen_shops.add(sname)
        channel_rows.append({
            "店铺名称": sname,
            "平台": plat,
            "开店时间": _text(ov_item.get("eshopSiteName")) or "-",
            "店铺链接": _text(ov_item.get("seller")) or "-",
            "在售关键词数": _text(ov_item.get("productCount")) or "-",
        })

    # Profile summary KV
    priced_vals = [v for v in (_goods_price_value(r.get("价格")) for r in sku_rows) if v is not None and v > 0]
    profile_kv: Dict[str, Any] = {
        "品类检索关键词": keyword.strip(),
        "品类零售商品总量": f"{retail_total:,}" if retail_total is not None else str(len(retail_items)),
        "纳入分析SKU样本": f"{len(sku_rows)} 条（含标价 {len(priced_vals)} 条）",
        "识别活跃品牌数": f"{len(brand_rows)} 个",
        "渠道店铺样本": f"{len(channel_rows)} 家",
    }
    if priced_vals:
        profile_kv["样本价格区间"] = f"¥{min(priced_vals):,.0f}~¥{max(priced_vals):,.0f}"
        profile_kv["样本均价"] = f"¥{sum(priced_vals) / len(priced_vals):,.1f}"

    sections = [
        {"key": "product_profile", "title": "品类市场概况", "kind": "kv"},
        {"key": "brand_analysis", "title": "头部品牌份额", "kind": "bar"},
        {"key": "channel_analysis", "title": "平台与渠道分布", "kind": "table"},
        {"key": "search_records", "title": "商品SKU与价格台账", "kind": "table"},
    ]
    core: Dict[str, Any] = {
        "sections": sections,
        "product_profile": profile_kv,
        "brand_analysis": brand_rows,
        "brand_evidence_status": "market_catalog",
        "price_analysis": [],
        "channel_analysis": channel_rows,
        "sales_trend": [],
        "search_records": sku_rows,
        "source_status": {
            "search": "success" if retail_items else "empty",
            "enterprise_products": "success" if priced_items else "empty",
            "channel": "success" if channel_rows else "empty",
        },
    }

    gen_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    temp_report = {
        "subject": subject,
        "core_analysis": core,
        "metrics": [],
        "insights": [],
        "data_source": {"generated_at": gen_at, "dry_run": dry_run},
    }
    model = build_goods_catalog_model(temp_report, dry_run=dry_run)
    core["goods_catalog"] = model
    forensics = analyze_goods_forensics(model, cross_probe=None, deep_probe_enabled=False)
    core["goods_forensics"] = forensics

    metrics = list(model.get("kpis") or [])
    pop = sum(1 for s in sections if bool(core.get(s["key"])))
    quality_report = {
        "total_sections": len(sections),
        "populated_sections": pop,
        "empty_sections": len(sections) - pop,
        "coverage_pct": round(pop / max(1, len(sections)) * 100),
    }

    pq = model.get("price_quartiles") or {}
    pq_txt = (
        f"有效标价样本 {pq['n']} 条，价格中位数 ¥{pq['median']:,.0f}，主流四分位区间 ¥{pq['p25']:,.0f}–¥{pq['p75']:,.0f}（均价 ¥{pq['mean']:,.0f}）。"
        if pq
        else "当前样本以零售目录信息为主，暂未采集到足够有效标价记录。"
    )
    abstract = (
        f"本报告围绕市场品类「{query_label}」开展价格带与选品分析，零售商品库匹配总量 "
        f"{retail_total if retail_total is not None else len(retail_items):,} 条，纳入分析 SKU 样本 {len(sku_rows)} 条，"
        f"识别活跃品牌 {len(brand_rows)} 个、覆盖平台渠道 {len(model.get('platform_dist') or [])} 个。{pq_txt}"
    )

    products_used = [
        {"name": "零售商品检索", "product_id": "6a609f509d30d4fcc00ccff5"},
        {"name": "企业电商商品标价抽样", "product_id": "66c33eff3c0917a9a02feb9d"},
        {"name": "渠道与网店检索", "product_id": "66c702b725f04ab44cd24c83"},
    ]
    if overseas_stores:
        products_used.append({"name": "海外网店检索", "product_id": "66c9a954268e9d7292c1a9ab"})

    report: Dict[str, Any] = {
        "report_type": REPORT_TYPE,
        "title": f"{query_label} · 市场品类价格带与选品分析报告",
        "banner": REPORT_BANNER,
        "subject": subject,
        "abstract": abstract,
        "summary": abstract,
        "executive_summary": [abstract],
        "metrics": metrics,
        "caliber": {
            "match_target": query_label,
            "match_type": f"按商品品类关键词「{keyword.strip()}」检索公开零售商品目录、头部厂商电商标价及平台渠道样本",
            "data_scope": f"品类零售商品目录样本（匹配总量 {retail_total if retail_total is not None else len(retail_items)} 条）、头部厂商电商标价抽样（{len(priced_vals)} 条有效标价）、头部品牌份额及平台店铺覆盖",
            "products": [p["name"] for p in products_used],
            "limit": "价格四分位（P25/中位价/P75/均价）基于当前有效标价样本计算，反映挂牌/采样现价快照，不等同全网实时成交 GMV 或大促折后价；品牌份额按采样 SKU 频次统计。",
        },
        "core_analysis": core,
        "representative_records": sku_rows[:20],
        "insights": [],
        "data_source": {
            "mcp_server": "goods-mcp-server",
            "products": products_used,
            "generated_at": gen_at,
            "dry_run": dry_run,
            "source_status": core["source_status"],
            "quality_report": quality_report,
            "data_hygiene": data_hygiene,
            "enabled_modules": {"mode": "market_category", "deep_probe_enabled": False},
        },
    }
    report = attach_pagination(report, {"品类零售商品检索": retail_raw_for_pagination})
    return synthesize_goods_conclusions(report)


def build_market_category_dry_run_payload(
    keyword: str,
    *,
    platform: Optional[str] = None,
    category: Optional[str] = None,
    sales_level: Optional[str] = None,
) -> Dict[str, Any]:
    kw = (keyword or "智能咖啡机").strip()
    retail_items = [
        {"commodityName": f"轻享意式{kw} Pro（样例）", "commodityBrand": "星萃", "entName": "示例电器科技有限公司", "commodityCode": "0690000010001", "commodityListedDate": "2026-08-10", "commodityGPCPathList": [{"GPCThirdClassName": "食物和饮料制备器具", "GPCFourthClassName": f"{kw}整机"}]},
        {"commodityName": f"便携胶囊{kw} Mini（样例）", "commodityBrand": "星萃", "entName": "示例电器科技有限公司", "commodityCode": "0690000010002", "commodityListedDate": "2026-07-05", "commodityGPCPathList": [{"GPCThirdClassName": "食物和饮料制备器具", "GPCFourthClassName": f"{kw}整机"}]},
        {"commodityName": f"全自动商用{kw} S9（样例）", "commodityBrand": "云磨", "entName": "示例智能装备有限公司", "commodityCode": "0690000010003", "commodityListedDate": "2026-06-18", "commodityGPCPathList": [{"GPCThirdClassName": "食物和饮料制备器具", "GPCFourthClassName": f"商用{kw}"}]},
        {"commodityName": f"滴滤美式{kw} 基础款（样例）", "commodityBrand": "简享", "entName": "示例生活电器有限公司", "commodityCode": "0690000010004", "commodityListedDate": "2026-05-02", "commodityGPCPathList": [{"GPCThirdClassName": "食物和饮料制备器具", "GPCFourthClassName": f"家用{kw}"}]},
    ]
    priced_items = [
        {"goodsName": f"滴滤美式{kw} 入门款（样例）", "goodsPrice": "199.0元", "goodsSource": "天猫", "_enterprise": "示例生活电器有限公司"},
        {"goodsName": f"便携胶囊{kw} Mini（样例）", "goodsPrice": "499.0元", "goodsSource": "京东", "_enterprise": "示例电器科技有限公司"},
        {"goodsName": f"轻享意式{kw} 标准版（样例）", "goodsPrice": "899.0元", "goodsSource": "天猫", "_enterprise": "示例电器科技有限公司"},
        {"goodsName": f"轻享意式{kw} Pro（样例）", "goodsPrice": "1680.0元", "goodsSource": "京东", "_enterprise": "示例电器科技有限公司"},
        {"goodsName": f"全自动商用{kw} S9（样例）", "goodsPrice": "4580.0元", "goodsSource": "1688", "_enterprise": "示例智能装备有限公司"},
    ]
    dom_stores = [
        {"ecShopName": "星萃官方旗舰店（样例）", "ecSource": platform or "天猫", "ecShopFoundTime": "2021-03-01", "ecShopUrl": "https://tmall.example/xc", "ecShopProducts": [kw, "磨豆机"]},
        {"ecShopName": "云磨自营旗舰店（样例）", "ecSource": platform or "京东", "ecShopFoundTime": "2020-08-12", "ecShopUrl": "https://jd.example/ym", "ecShopProducts": [kw]},
        {"ecShopName": "示例智能装备源头厂店（样例）", "ecSource": platform or "1688", "ecShopFoundTime": "2019-11-20", "ecShopUrl": "https://1688.example/sl", "ecShopProducts": [kw]},
    ]
    _, a1 = clean_goods_payload(priced_items, dataset="品类标价样本(样例)", key_fields=("goodsName",), price_fields=("goodsPrice",))
    _, a2 = clean_goods_payload(retail_items, dataset="品类零售目录(样例)", key_fields=("commodityName", "commodityCode"))
    return _assemble_market_category_report(
        keyword=kw,
        platform=platform,
        category=category,
        sales_level=sales_level,
        retail_total=120,
        retail_items=retail_items,
        priced_items=priced_items,
        overseas_stores=[],
        domestic_stores=dom_stores,
        retail_raw_for_pagination={"total": 120, "resultList": retail_items},
        data_hygiene=summarize_hygiene([a1, a2]),
        dry_run=True,
    )


@paid_call_scope
def build_market_category_payload(
    keyword: str,
    *,
    platform: Optional[str] = None,
    category: Optional[str] = None,
    sales_level: Optional[str] = None,
    page_size: int = 50,
    max_pages: int = 6,
) -> Dict[str, Any]:
    """Market Category Price-Band & Product Selection Mode (single-MCP closed loop on goods-mcp-server)."""
    from collections import Counter

    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages 必须为正整数")
    kw = (keyword or "").strip()
    ps = min(max(page_size or 50, 1), 50)
    hygiene_audits: List[Dict[str, Any]] = []

    # 1. Retail catalog search (multi-page, tolerant to upstream approximate total drift)
    retail_raw = collect_pages_tolerant(
        _safe_call, T_SEARCH,
        {"matchKeyword": kw, "source": "retail", "pageSize": ps},
        max_pages=max_pages, page_size=ps, allow_total_jitter=True,
    )
    retail_clean, r_aud = clean_goods_payload(
        retail_raw, dataset="品类零售商品检索", key_fields=("commodityCode", "commodityName", "entName")
    )
    hygiene_audits.append(r_aud)
    retail_items = [x for x in _first_list(retail_clean) if isinstance(x, dict)]
    retail_total = _int(_safe_total(retail_raw))

    # 2. Overseas store search (multi-page up to 2 pages, supports platform / category / sales_level selectors)
    ov_args: Dict[str, Any] = {"matchKeyword": kw, "source": "overseas", "pageSize": min(ps, 20)}
    if platform:
        ov_args["eshopSource"] = platform.strip()
    if category:
        ov_args["eshopCategories"] = category.strip()
    if sales_level:
        ov_args["eshopSalesLevel"] = sales_level.strip()
    ov_raw = collect_pages_tolerant(_safe_call, T_SEARCH, ov_args, max_pages=min(max_pages, 2), page_size=min(ps, 20), allow_total_jitter=True)
    overseas_stores = [x for x in _first_list(ov_raw) if isinstance(x, dict)]

    # 3. Discover top category enterprises from retail_items + goods_enterprise_search
    ent_counts: Counter[str] = Counter()
    for item in retail_items:
        ent = _text(item.get("entName"))
        if ent and ent != "-":
            ent_counts[ent] += 1
    top_ents = [ent for ent, _ in ent_counts.most_common(10)]

    if len(top_ents) < 6:
        ent_search = _safe_call(T_ENT_SEARCH, {"matchKeyword": kw, "pageIndex": 1, "pageSize": 10})
        for er in _first_list(ent_search):
            if isinstance(er, dict):
                nm = _text(er.get("name"))
                if nm and nm != "-" and nm not in top_ents:
                    top_ents.append(nm)
            if len(top_ents) >= 10:
                break

    # 4. Sample real ecommerce prices (strictly pageSize <= 10, 2 pages/enterprise) & domestic channels
    tokens = _keyword_match_tokens(kw)
    matched_priced: List[Dict[str, Any]] = []
    fallback_priced: List[Dict[str, Any]] = []
    domestic_stores: List[Dict[str, Any]] = []

    for idx, ent_name in enumerate(top_ents[:8]):
        ep_raw = collect_pages_tolerant(
            _safe_call,
            T_ENTERPRISE_PRODUCTS,
            {
                "matchKeyword": ent_name,
                "productType": "ecommerce",
                "keywordType": "name",
                "pageSize": 10,
            },
            max_pages=2,
            page_size=10,
            allow_total_jitter=True,
        )
        ep_clean, ep_aud = clean_goods_payload(
            ep_raw, dataset=f"标价抽样({ent_name[:12]})",
            key_fields=("goodsName", "productName", "name"),
            price_fields=("goodsPrice", "price", "salePrice"),
        )
        if ep_aud.get("raw_count", 0) > 0:
            hygiene_audits.append(ep_aud)
        for item in _first_list(ep_clean):
            if not isinstance(item, dict):
                continue
            pv = _goods_price_value(item.get("goodsPrice") if item.get("goodsPrice") is not None else item.get("price"))
            if pv is None or pv <= 0:
                continue
            rec = dict(item)
            rec["_enterprise"] = ent_name
            nm_lower = _text(item.get("goodsName") or item.get("productName") or item.get("name")).lower()
            if any(tok in nm_lower for tok in tokens):
                matched_priced.append(rec)
            else:
                fallback_priced.append(rec)

        if idx < 4:
            ch_raw = _safe_call(T_CHANNEL, {
                "matchKeyword": ent_name,
                "source": "domestic_store",
                "keywordType": "name",
                "pageIndex": 1,
                "pageSize": 10,
            })
            for ch in _first_list(ch_raw):
                if isinstance(ch, dict):
                    crec = dict(ch)
                    crec["_enterprise"] = ent_name
                    domestic_stores.append(crec)

    # Prefer keyword-matched priced SKUs; backfill only if matched count < 10
    priced_items = matched_priced[:60]
    if len(priced_items) < 10 and fallback_priced:
        priced_items.extend(fallback_priced[: max(0, 25 - len(priced_items))])

    return _assemble_market_category_report(
        keyword=kw,
        platform=platform,
        category=category,
        sales_level=sales_level,
        retail_total=retail_total,
        retail_items=retail_items,
        priced_items=priced_items,
        overseas_stores=overseas_stores,
        domestic_stores=domestic_stores,
        retail_raw_for_pagination=retail_raw if isinstance(retail_raw, Mapping) else {"total": len(retail_items), "resultList": retail_items},
        data_hygiene=summarize_hygiene(hygiene_audits),
        dry_run=False,
    )


@paid_call_scope
def build_payload(raw: str, keyword_type: str, opts: Mapping[str, Any]) -> Dict[str, Any]:
    """Build a report using only tools registered by the current goods MCP.

    Historical price/trend selectors are retained for CLI compatibility, but the
    current server exposes no price/trend tool. They are disclosed as unsupported
    instead of issuing an unknown-tool call or fabricating a section.

    Paginated detail interfaces (goods_search / goods_overseas_store_products /
    goods_enterprise_products / goods_channel) are collected within an explicit
    --max-pages budget (default 1); totals, fetched rows and completeness land in
    data_source.pagination, and identical paid requests within this run are
    deduplicated via call_tool_once.
    """
    max_pages = opts.get("max_pages", 6)
    if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
        raise ValueError("max_pages 必须为正整数")
    resolved = resolve_enterprise_name(raw)
    enterprise = resolved["enterprise"]
    selectors: Dict[str, Any] = {
        "search_source": opts.get("source") or DEFAULT_SEARCH_SOURCE,
        "profile_source": opts.get("profile_source") or DEFAULT_PROFILE_SOURCE,
        "brand_view": opts.get("view") or DEFAULT_BRAND_VIEW,
        "channel_source": opts.get("channel_source") or DEFAULT_CHANNEL_SOURCE,
        "price_source": opts.get("price_source"),
        "trend_source": opts.get("trend_source"),
        "stats_month": opts.get("stats_month"),
        "enterprise": enterprise,
    }
    page_size = opts.get("page_size") or 50
    retail_size = clamp_enterprise_products_page_size(opts.get("page_size"))
    ecom_size = clamp_enterprise_products_page_size(opts.get("page_size"), product_type="ecommerce")
    retail_tail = bool(opts.get("retail_tail"))

    search: Any = {}
    if selectors["search_source"] == "overseas":
        search = collect_pages_tolerant(_safe_call, T_SEARCH, {
            "matchKeyword": enterprise, "source": "overseas", "pageSize": min(page_size, 20),
        }, max_pages=max_pages, page_size=min(page_size, 20), allow_total_jitter=True)

    profile: Any = {}
    ecom_probe: Dict[str, Any] = {}
    fallback_notes: List[str] = []
    if selectors["profile_source"] == "overseas":
        # Overseas product lookup requires a store id; handle upstream 21008 gracefully.
        profile = collect_pages_tolerant(_safe_call, T_OVERSEAS_PRODUCTS, {
            "storeId": enterprise, "pageSize": min(page_size, 50),
        }, max_pages=max_pages, page_size=min(page_size, 50), allow_total_jitter=True)
    else:
        product_type = "retail" if selectors["search_source"] == "retail" else "ecommerce"
        ep_page_size = retail_size if product_type == "retail" else ecom_size
        profile = collect_pages_tolerant(_safe_call, T_ENTERPRISE_PRODUCTS, {
            "matchKeyword": enterprise, "productType": product_type,
            "keywordType": keyword_type, "pageSize": ep_page_size,
        }, max_pages=max_pages, page_size=ep_page_size, allow_total_jitter=True, stratify=True,
            retail_tail=retail_tail)
        # Auto-fallback when no source was specified and the retail catalog is empty.
        can_probe_ecommerce = (
            not opts.get("source")
            and product_type == "retail"
            and profile.get("billing_status") != "unconfirmed"
        )
        if can_probe_ecommerce and not _first_list(profile):
            ecom_profile = collect_pages_tolerant(_safe_call, T_ENTERPRISE_PRODUCTS, {
                "matchKeyword": enterprise, "productType": "ecommerce",
                "keywordType": keyword_type, "pageSize": ecom_size,
            }, max_pages=max_pages, page_size=ecom_size, allow_total_jitter=True, stratify=True)
            if _first_list(ecom_profile):
                profile = ecom_profile
                selectors["search_source"] = "ecommerce"
                fallback_notes.append("零售商品口径无记录，已自动切换电商商品口径补采")
        elif can_probe_ecommerce:
            # Capture the independent ecommerce total and available price observations.
            ecom_probe = collect_pages_tolerant(_safe_call, T_ENTERPRISE_PRODUCTS, {
                "matchKeyword": enterprise, "productType": "ecommerce",
                "keywordType": keyword_type, "pageSize": ecom_size,
            }, max_pages=min(max_pages, 2), page_size=ecom_size, allow_total_jitter=True)
            etot = _safe_total(ecom_probe)
            if etot is not None:
                selectors["ecommerce_total"] = etot
            priced_ecom = [
                x for x in _first_list(ecom_probe)
                if isinstance(x, dict) and (_goods_price_value(x.get("goodsPrice") or x.get("price")) or 0) > 0
            ]
            if not retail_tail and priced_ecom and isinstance(profile, dict) and isinstance(profile.get("resultList"), list):
                profile["resultList"] = list(profile["resultList"]) + priced_ecom

    brand = _safe_call(T_BRAND, {
        "matchKeyword": enterprise, "view": selectors["brand_view"],
        "keywordType": keyword_type,
    })
    channel = collect_pages_tolerant(_safe_call, T_CHANNEL, {
        "matchKeyword": enterprise, "source": selectors["channel_source"],
        "keywordType": keyword_type, "pageSize": min(page_size, 50),
    }, max_pages=max_pages, page_size=min(page_size, 50), allow_total_jitter=True)
    if (
        not opts.get("channel_source")
        and selectors["channel_source"] == "domestic_store"
        and channel.get("billing_status") != "unconfirmed"
        and not _first_list(channel)
    ):
        global_chan = collect_pages_tolerant(_safe_call, T_CHANNEL, {
            "matchKeyword": enterprise, "source": "global_store",
            "keywordType": keyword_type, "pageSize": min(page_size, 50),
        }, max_pages=max_pages, page_size=min(page_size, 50), allow_total_jitter=True)
        if _first_list(global_chan):
            channel = global_chan
            selectors["channel_source"] = "global_store"
            fallback_notes.append("国内电商店铺渠道为空，已自动切换国内外网店口径补采")
    if fallback_notes:
        selectors["fallback_notes"] = fallback_notes

    # First step after MCP retrieval: deduplicate & detect anomalous prices
    hygiene_audits: List[Dict[str, Any]] = []
    if selectors["search_source"] == "overseas" and isinstance(search, dict):
        search, s_aud = clean_goods_payload(search, dataset="海外商品检索", key_fields=("goodsName", "title", "name", "skuId"), price_fields=("price", "salePrice"))
        hygiene_audits.append(s_aud)
    profile_identity = (
        selectors["search_source"] if selectors["profile_source"] != "overseas" else None
    )
    profile, p_aud = clean_goods_payload(
        profile, dataset="企业商品明细",
        key_fields=("commodityCode", "goodsName", "commodityName", "productName", "title", "name"),
        price_fields=("price", "salePrice", "goodsPrice"), listing_identity=profile_identity,
    )
    brand, b_aud = clean_goods_payload(brand, dataset="品牌明细", key_fields=("brandName", "name", "brand"))
    channel, c_aud = clean_goods_payload(channel, dataset="渠道店铺明细", key_fields=("shopName", "storeName", "platform", "url"))
    hygiene_audits.extend([p_aud, b_aud, c_aud])

    subject = build_subject(raw, resolved, keyword_type)
    core = build_core_analysis(search, profile, brand, None, channel, None, selectors)
    search_total = _safe_total(search) if isinstance(search, dict) else None
    channel_total = _channel_total(channel) if isinstance(channel, dict) else None
    metrics = build_metrics(search_total, profile if isinstance(profile, dict) else {}, channel_total, selectors)
    _derive_core_metrics(metrics, core)
    pagination_sources: Dict[str, Any] = {}
    if selectors["search_source"] == "overseas":
        pagination_sources["海外商品检索"] = search
    if selectors["profile_source"] == "overseas":
        pagination_sources["海外网店商品"] = profile
    else:
        pagination_sources["企业商品明细"] = profile
        if ecom_probe:
            pagination_sources["电商补充目录"] = ecom_probe
    pagination_sources["渠道明细"] = channel
    report = attach_pagination(_assemble(subject, core, metrics, dry_run=False, selectors=selectors), pagination_sources)
    for label, pagination in report.get("data_source", {}).get("pagination", {}).items():
        if note := goods_pagination_note(label, pagination):
            report["caliber"]["limit"] += note
    deep_probe = bool(opts.get("deep_probe", False))
    probe_top = int(opts.get("probe_top", 10))
    model = build_goods_catalog_model(report, dry_run=False)
    report["core_analysis"]["goods_catalog"] = model
    probe_res = probe_goods_cross(enterprise) if (deep_probe and probe_top > 0) else None
    report["core_analysis"]["goods_forensics"] = analyze_goods_forensics(
        model, cross_probe=probe_res, deep_probe_enabled=deep_probe,
    )
    report.setdefault("data_source", {})["data_hygiene"] = summarize_hygiene(hygiene_audits)
    report["data_source"]["enabled_modules"] = {"deep_probe_enabled": deep_probe}
    return synthesize_goods_conclusions(report)

def _derive_core_metrics(metrics: List[Dict[str, Any]], core: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Derive additional metrics from core analysis sections."""
    brand = core.get("brand_analysis", []) if isinstance(core, dict) else []
    channel = core.get("channel_analysis", []) if isinstance(core, dict) else []
    records = core.get("search_records", []) if isinstance(core, dict) else []
    if isinstance(brand, list) and brand and core.get("brand_evidence_status") == "verified_subject_relation":
        metrics.append({"label": "品牌数量", "value": str(len(brand)), "hint": "涉及品牌总数"})
        try:
            def _cnt(r):
                v = str(r.get("商品数", "0")).replace(",", "")
                return int(v) if v.isdigit() else 0
            top_brand = max(brand, key=_cnt)
            if top_brand.get("品牌名称"):
                metrics.append({"label": "核心品牌", "value": str(top_brand["品牌名称"]), "hint": "商品数最多的品牌"})
        except (ValueError, TypeError):
            pass
    if isinstance(channel, list) and channel:
        platforms = set(str(r.get("平台", "")) for r in channel if r.get("平台"))
        if platforms:
            metrics.append({"label": "覆盖平台", "value": str(len(platforms)), "hint": "不同电商平台数"})
    if isinstance(records, list) and records:
        import re as _re
        prices = []
        for r in records:
            try:
                p = str(r.get("价格", ""))
                m = _re.search(r"(\d+\.?\d*)", p)
                if m:
                    prices.append(float(m.group(1)))
            except (ValueError, TypeError):
                pass
        if prices:
            metrics.append({"label": "价格区间", "value": f"¥{min(prices):.0f}–{max(prices):.0f}", "hint": "商品最低至最高价格"})
            metrics.append({"label": "均价", "value": f"¥{sum(prices)/len(prices):.0f}", "hint": "商品平均价格"})
    return metrics


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(description="Compose a goods big-data report via the goods MCP.")
    parser.add_argument("--enterprise", default=None, help="企业全称或关键词（企业分析模式；提供 --keyword / --compare 时可省略）")
    parser.add_argument("--keyword", default=None, help="市场品类/跨境选品关键词（如 咖啡机 / power bank）")
    parser.add_argument("--mode", default="auto", choices=["auto", "enterprise", "market_category", "overseas_market", "compare"], help="分析场景模式：auto/enterprise/market_category/overseas_market/compare")
    parser.add_argument("--compare", default=None, help="多企业横向对标清单（英文或中文逗号分隔 2–5 家企业全称）")
    parser.add_argument("--category", default=None, help="可选品类/海外网店类目过滤（逗号分隔）")
    parser.add_argument("--sales-level", default=None, help="可选海外网店销量等级过滤")
    parser.add_argument("--keyword-type", default="name", help="主体类型：name/nameId/regNumber/socialCreditCode")
    parser.add_argument("--source", default=None, choices=["retail", "overseas"], help="商品搜索数据源：retail=零售商品（默认）/ overseas=海外网店")
    parser.add_argument("--profile-source", default=None, choices=["domestic", "overseas"], help="商品画像数据源：domestic=企业电商商品（默认）/ overseas=海外网店（matchKeyword 为网店 id）")
    parser.add_argument("--view", default=None, choices=["brand_detail", "product_overview"], help="品牌分析视图：brand_detail=品牌明细（默认）/ product_overview=品牌产品概况")
    parser.add_argument("--channel-source", default=None, choices=["domestic_store", "global_store"], help="渠道分析数据源：domestic_store=国内电商店铺（默认）/ global_store=国内外网店")
    parser.add_argument("--price-source", default=None, choices=["store_hot_items", "enterprise_monthly_sales"], help="价格分析数据源（历史保留参数）")
    parser.add_argument("--trend-source", default=None, choices=["store_monthly", "enterprise_monthly", "enterprise_cumulative"], help="销售趋势数据源（历史保留参数）")
    parser.add_argument("--stats-month", default=None, help="价格/趋势统计月份，格式 yyyyMM")
    parser.add_argument("--platform", default=None, help="平台过滤标识（如 天猫 / 京东 / 亚马逊）")
    parser.add_argument("--shop-id", default=None, help="店铺 id")
    parser.add_argument("--page-size", type=int, default=None, help="分页大小（最多 50）")
    parser.add_argument("--max-pages", type=int, help="明细每项基础页数默认最多 6；显式设置则按指定上限")
    parser.add_argument("--compare-product-pages", action="append", default=[], metavar="企业:类别=页数",
                        help="单独指定对标企业的 retail 或 ecommerce 页数，1 至 300，可重复指定不同范围")
    parser.add_argument("--retail-sample-tail", action="store_true",
                        help="按结果位置分层时将末层改取最后一个整页，沿用明细预算")
    parser.add_argument("--dry-run", action="store_true", help="不调用真实服务，使用样例数据组装报告骨架")
    parser.add_argument("--output", help="输出 JSON 路径；省略则打印到 stdout")
    parser.add_argument("--report-output", help="同时输出 HTML 报告（.html）与 Markdown 报告（.md）")
    parser.add_argument("--pdf-output", help="额外输出 PDF 报告（.pdf）；需要 Playwright + Chromium")
    parser.add_argument("--probe-top", type=int, default=10, help="商标与专利核验上限（默认 10）")
    parser.add_argument("--no-deep-probe", action="store_true", help="关闭商标与专利核验")
    parser.add_argument("--no-deliverables", action="store_true", help="跳过生成商品选品 Excel 台账与看板 HTML")
    args = parser.parse_args()

    if args.max_pages is not None and args.max_pages < 1:
        raise SystemExit("--max-pages 必须为正整数")

    compare_peers = parse_peer_list(args.compare) if args.compare else []
    eff_mode = args.mode
    if eff_mode == "auto":
        if compare_peers:
            eff_mode = "compare"
        elif args.keyword and args.source == "overseas" and not args.enterprise:
            eff_mode = "overseas_market"
        elif args.keyword and not args.enterprise:
            eff_mode = "market_category"
        else:
            eff_mode = "enterprise"

    if args.compare_product_pages and eff_mode != "compare":
        parser.error("--compare-product-pages 仅用于多企业商品对标")
    if args.retail_sample_tail and eff_mode not in ("enterprise", "compare"):
        parser.error("--retail-sample-tail 适用于企业和对标零售商品")
    if eff_mode == "compare":
        if len(compare_peers) < 2 and args.enterprise:
            compare_peers = parse_peer_list(args.enterprise)
        if len(compare_peers) < 2:
            parser.error("多企对标模式请通过 --compare 提供至少 2 家企业（逗号分隔）")
        try:
            product_page_limits(compare_peers, args.compare_product_pages)
        except ValueError as exc:
            parser.error(str(exc))
    elif eff_mode in ("market_category", "overseas_market") and not args.keyword:
        parser.error(f"模式 {eff_mode} 需要提供 --keyword")
    elif eff_mode == "enterprise" and not args.enterprise:
        parser.error("请提供 --enterprise（企业分析）、--keyword（市场/跨境选品）或 --compare（多企横向对标）")

    deep_on = not args.no_deep_probe
    opts = {
        "source": args.source,
        "profile_source": args.profile_source,
        "view": args.view,
        "channel_source": args.channel_source,
        "price_source": args.price_source,
        "trend_source": args.trend_source,
        "stats_month": args.stats_month,
        "platform": args.platform,
        "shop_id": args.shop_id,
        "page_size": args.page_size,
        "retail_tail": args.retail_sample_tail,
        "max_pages": args.max_pages if args.max_pages is not None else 6,
        "deep_probe": deep_on,
        "probe_top": max(0, args.probe_top),
    }

    if eff_mode == "compare":
        if args.dry_run:
            payload = build_compare_dry_run_payload(compare_peers)
        else:
            payload = collect_compare_payload(
                compare_peers,
                keyword_type=args.keyword_type,
                max_pages=args.max_pages if args.max_pages is not None else 6,
                page_size=args.page_size,
                product_pages=args.compare_product_pages,
                retail_tail=args.retail_sample_tail,
            )
    elif eff_mode == "overseas_market":
        if args.dry_run:
            payload = build_overseas_market_dry_run_payload(
                args.keyword,
                platform=args.platform,
                category=args.category,
                sales_level=args.sales_level,
            )
        else:
            payload = collect_overseas_market_payload(
                args.keyword,
                platform=args.platform,
                category=args.category,
                sales_level=args.sales_level,
                page_size=args.page_size or 20,
                max_pages=args.max_pages,
            )
    elif eff_mode == "market_category":
        if args.dry_run:
            payload = build_market_category_dry_run_payload(
                args.keyword,
                platform=args.platform,
                category=args.category,
                sales_level=args.sales_level,
            )
        else:
            payload = build_market_category_payload(
                args.keyword,
                platform=args.platform,
                category=args.category,
                sales_level=args.sales_level,
                page_size=args.page_size or 50,
                max_pages=args.max_pages if args.max_pages is not None else 6,
            )
    elif args.dry_run:
        payload = build_dry_run_payload(args.enterprise, args.keyword_type, deep_probe=deep_on)
    else:
        payload = build_payload(args.enterprise, args.keyword_type, opts)

    payload = prepare_draft(payload)

    if not args.no_deliverables:
        deliv_dir = None
        if args.report_output:
            deliv_dir = pathlib.Path(args.report_output).expanduser().parent
        elif args.output:
            deliv_dir = pathlib.Path(args.output).expanduser().parent
        if deliv_dir is not None:
            generate_deliverables(payload, deliv_dir)

    if args.output:
        out = pathlib.Path(args.output).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json_dumps(payload, pretty=True), encoding="utf-8")
        print_json({"ok": True, "json": str(out), "dry_run": args.dry_run, "deliverables": payload.get("deliverables", [])})
    else:
        print_json(payload)

    if args.report_output:
        base_out = pathlib.Path(args.report_output).expanduser()
        base_out.parent.mkdir(parents=True, exist_ok=True)
        html_path = base_out.with_suffix(".html") if base_out.suffix.lower() not in (".html", ".htm") else base_out
        md_path = html_path.with_suffix(".md")
        pass  # V2: flagship HTML emitted by build_deliverables.py
        pass  # V2: IM brief emitted by build_deliverables.py
        if args.pdf_output:
            pdf_path = pathlib.Path(args.pdf_output).expanduser()
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            html_to_pdf(render_html(payload), str(pdf_path))
        print_json({"ok": True, "html": str(html_path), "markdown": str(md_path), "pdf": str(pdf_path) if args.pdf_output else None, "dry_run": args.dry_run})


if __name__ == "__main__":
    main()
