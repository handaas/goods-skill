#!/usr/bin/env python3
"""Multi-scenario analytical models & single-MCP collectors for `goods-skill`.

Supports two high-value commerce intelligence scenarios beyond standard single-enterprise
and domestic category analysis (100% single-MCP closed loop on `goods-mcp-server`):
  1. `overseas_market` — Cross-border overseas category selection, `eshopSalesLevel` &
     `eshopStarLevel`/favorable-rate stratification, platform/site concentration,
     benchmark storefront selection pool, and category price-band reference calibration.
  2. `compare` — Multi-peer SKU matrix, `commodityListedDate` launch cadence waves,
     `goods_channel` domestic/overseas store tenure, `goods_brand` + retail brand
     portfolio, and `goods_patent_stats` + `goods_trademark_profile` R&D/brand moat.

Strict upstream boundaries enforced:
  - `goods_enterprise_products` is ALWAYS clamped to `pageSize <= 10` with multi-page iteration.
  - `goods_search(source="overseas")` tolerates upstream approximate-total jitter across pages.
  - `goods_overseas_store_products` parameter limits are handled gracefully and disclosed cleanly.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import re
from collections import Counter
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from common import billing_unconfirmed
from common import REPORT_BANNER, REPORT_TYPE, adaptive_tail_pages, call_tool_once, collect_detail_pages, large_page_plan, paid_call_scope
from goods_catalog_model import _adaptive_price_bands, _compute_price_quartiles, extract_launch_cadence
from goods_hygiene import clean_goods_payload, goods_pagination_note, listing_key, summarize_hygiene
import mcp_client
from v2_visual_kit import sanitize_scope_copy

# --------------------------------------------------------------------------- #
# Scenario metadata & filename registry
# --------------------------------------------------------------------------- #

SCENARIO_META: Dict[str, Dict[str, str]] = {
    "enterprise": {
        "label": "企业商品矩阵与价格带分析",
        "html_prefix": "商品选品与渠道看板",
        "xlsx_prefix": "商品选品与价格台账",
        "docx_prefix": "企业商品矩阵分析专报",
        "brief_prefix": "商品价格带速报",
        "cover_tag": "企业商品矩阵与渠道分析 · 专项决策报告",
        "report_title_suffix": "商品矩阵与价格带分析",
    },
    "market_category": {
        "label": "品类市场价格带与选品分析",
        "html_prefix": "品类价格带与选品看板",
        "xlsx_prefix": "品类价格带与选品台账",
        "docx_prefix": "品类价格带与选品专报",
        "brief_prefix": "商品价格带速报",
        "cover_tag": "品类市场价格带与选品 · 专项决策报告",
        "report_title_suffix": "市场品类价格带与选品分析",
    },
    "overseas_market": {
        "label": "跨境海外选品与销量口碑分层分析",
        "html_prefix": "跨境海外选品与渠道看板",
        "xlsx_prefix": "跨境海外选品与渠道台账",
        "docx_prefix": "跨境海外选品与渠道格局专报",
        "brief_prefix": "跨境海外选品速报",
        "cover_tag": "跨境海外选品与渠道分层 · 专项决策报告",
        "report_title_suffix": "跨境海外选品与渠道格局分析",
    },
    "compare": {
        "label": "多企业商品矩阵与品牌商标与专利对标",
        "html_prefix": "竞争企业商品与知识产权对比",
        "xlsx_prefix": "竞品商品与知产对标台账",
        "docx_prefix": "竞争企业商品与知识产权比较报告",
        "brief_prefix": "竞争企业商品与知识产权摘要",
        "cover_tag": "多企商品矩阵与商标与专利 · 专项决策报告",
        "report_title_suffix": "多企业商品与知识产权对比",
    },
}

T_ENT_SEARCH = "goods_enterprise_search"
T_SEARCH = "goods_search"
T_ENTERPRISE_PRODUCTS = "goods_enterprise_products"
T_BRAND = "goods_brand"
T_CHANNEL = "goods_channel"
T_PATENT_STATS = "goods_patent_stats"
T_TRADEMARK_PROFILE = "goods_trademark_profile"

MAX_ENTERPRISE_PRODUCTS_PAGE_SIZE = 10

_SHORT_NAME_STRIP = (
    "创新科技股份有限公司",
    "科技有限责任公司",
    "技术股份有限公司",
    "科技股份有限公司",
    "技术有限公司",
    "股份有限公司",
    "集团有限公司",
    "有限责任公司",
    "有限公司",
)


def resolve_scenario_mode(payload: Mapping[str, Any]) -> str:
    ds = payload.get("data_source") or {}
    core = payload.get("core_analysis") or {}
    subj = payload.get("subject") or {}
    for raw in (ds.get("scenario_mode"), core.get("scenario_mode"), subj.get("mode")):
        val = str(raw or "").strip().lower()
        if val in SCENARIO_META:
            return val
    if core.get("overseas_market"):
        return "overseas_market"
    if core.get("peer_compare"):
        return "compare"
    return "enterprise"


def get_scenario_meta(mode: str) -> Dict[str, str]:
    return dict(SCENARIO_META.get(mode, SCENARIO_META["enterprise"]))


def clamp_enterprise_products_page_size(
    page_size: Optional[int], default: int = 10, *, product_type: str = "retail",
) -> int:
    """Apply the separate retail and ecommerce page limits."""
    try:
        val = int(page_size) if page_size is not None else default
    except (TypeError, ValueError):
        val = default
    limit = 50 if product_type == "ecommerce" else MAX_ENTERPRISE_PRODUCTS_PAGE_SIZE
    return min(max(val, 1), limit)


def short_enterprise_name(name: str) -> str:
    s = str(name or "").strip()
    if len(s) <= 8:
        return s
    s2 = re.sub(r"^(?:深圳|上海|北京|杭州|浙江|广州|江苏|合肥|成都|武汉|长沙|中国)", "", s)
    for suf in _SHORT_NAME_STRIP:
        if s2.endswith(suf) and len(s2) - len(suf) >= 2:
            return s2[: -len(suf)]
    for suf in _SHORT_NAME_STRIP:
        if s.endswith(suf) and len(s) - len(suf) >= 2:
            return s[: -len(suf)]
    return s[:10]


def format_catalog_count(count: Optional[int]) -> str:
    return f"{count:,}" if count is not None else "待核实"


def parse_peer_list(raw: str) -> List[str]:
    parts = [p.strip() for p in re.split(r"[,，;；\n]+", str(raw or "")) if p.strip()]
    out: List[str] = []
    for p in parts:
        if p not in out:
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# Low-level safe MCP & tolerant pagination helpers
# --------------------------------------------------------------------------- #

def _text(val: Any, default: str = "-") -> str:
    if val in (None, "", [], {}):
        return default
    if isinstance(val, (dict, list)):
        s = json.dumps(val, ensure_ascii=False)
    else:
        s = str(val)
    s = " ".join(s.split()).strip()
    return s if s and s != "--" else default


def _int_val(val: Any) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float) and val.is_integer():
        return int(val)
    s = str(val).replace(",", "").strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return None


def _float_val(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _is_api_error(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, str):
        return any(k in val for k in ("接口调用失败", "查询失败", "状态码：4", "状态码：5", "必须在 1 到 10"))
    if isinstance(val, dict):
        if val.get("_mcp_error") or val.get("_error") or val.get("isError") is True:
            return True
        err = val.get("error")
        if err and "数据为空" not in str(err):
            return True
        for v in val.values():
            if isinstance(v, str) and any(k in v for k in ("接口调用失败", "状态码：4", "状态码：5", "必须在 1 到 10")):
                return True
    return False


def _extract_rows(payload: Any) -> List[Dict[str, Any]]:
    if isinstance(payload, list):
        return [dict(x) for x in payload if isinstance(x, Mapping)]
    if isinstance(payload, Mapping):
        if _is_api_error(payload):
            return []
        for k in ("resultList", "eshopList", "list", "items", "data", "productList", "brandsList"):
            if isinstance(payload.get(k), list):
                return [dict(x) for x in payload[k] if isinstance(x, Mapping)]
    return []


def _extract_total(payload: Any) -> Optional[int]:
    if isinstance(payload, Mapping):
        for k in ("total", "dataTotal", "eshopListCount", "brandsCount"):
            v = _int_val(payload.get(k))
            if v is not None:
                return v
    return None


def _safe_call(tool: str, arguments: Dict[str, Any]) -> Any:
    args = dict(arguments)
    if tool == T_ENTERPRISE_PRODUCTS:
        args["pageSize"] = clamp_enterprise_products_page_size(
            args.get("pageSize"), product_type=args.get("productType", "retail"),
        )
    try:
        res = call_tool_once(mcp_client.call_tool, tool, args)
        pending = billing_unconfirmed(res)
        if pending:
            return pending
        if _is_api_error(res):
            return {"_error": "API错误"}
        return res
    except Exception as exc:
        return {"_error": str(exc)}


def collect_pages_tolerant(
    call: Callable[[str, Dict[str, Any]], Any],
    tool: str,
    arguments: Dict[str, Any],
    *,
    max_pages: int = 6,
    page_size: Optional[int] = None,
    allow_total_jitter: bool = True,
    stratify: bool = False,
    retail_tail: bool = False,
) -> Dict[str, Any]:
    """Multi-page detail collector that tolerates upstream ES approximate-total drift."""
    args = dict(arguments)
    kind = args.get("productType", "retail")
    if tool == T_ENTERPRISE_PRODUCTS:
        size = clamp_enterprise_products_page_size(
            page_size if page_size is not None else args.get("pageSize"), product_type=kind,
        )
        args["pageSize"] = size
    else:
        size = int(page_size if page_size is not None else (args.get("pageSize") or 20))
        size = max(1, size)
        args["pageSize"] = size

    # Product pages must stop on count drift even when the budget permits a full scan.
    if tool == T_ENTERPRISE_PRODUCTS or (stratify and max_pages >= 3 and os.environ.get("HANDAAS_STRATIFIED_PAGES") == "1"):
        disclosed: Optional[int] = None
        rejected_size: Optional[int] = None
        expected_size: Optional[int] = None
        rejected_reason = ""
        checked = 0
        selected_pages: List[int] = []

        def page_error(payload: Any) -> bool:
            nonlocal disclosed, rejected_size, expected_size, rejected_reason, checked
            if _is_api_error(payload):
                return True
            checked += 1
            total = _extract_total(payload)
            if total is not None and disclosed is not None and total != disclosed:
                return False
            if total is not None:
                disclosed = total
            if tool != T_ENTERPRISE_PRODUCTS:
                return False
            meta = payload.get("meta") if isinstance(payload, Mapping) else None
            if isinstance(meta, Mapping) and meta.get("totalCapped") is True:
                return False
            count = len(_extract_rows(payload))
            if isinstance(meta, Mapping) and meta.get("truncated"):
                rejected_size = count
                rejected_reason = "truncated_page"
                return True
            if kind == "ecommerce" and size > 10 and total is not None:
                n = selected_pages[checked - 1] if selected_pages else checked
                expected = max(0, min(size, total - (n - 1) * size))
                if count != expected:
                    rejected_size = count
                    expected_size = expected
                    rejected_reason = "page_size_mismatch"
                    return True
            return False

        def position_plan(rows: List[Any], total_pages: int, budget: int) -> List[int]:
            selected_pages[:] = large_page_plan(rows, total_pages, budget)
            if selected_pages and retail_tail and kind == "retail" and disclosed is not None:
                last_full_page = disclosed // size
                if last_full_page > selected_pages[-2]:
                    selected_pages[-1] = last_full_page
            return selected_pages

        result = collect_detail_pages(
            call, tool, args, get_rows=_extract_rows, get_total=_extract_total,
            is_error=page_error, max_pages=max_pages, page_size=size,
            page_plan=position_plan if stratify else None,
        )
        if tool == T_ENTERPRISE_PRODUCTS:
            info = result["_pagination"]
            products = result["resultList"]
            distinct = len({listing_key(row, kind) for row in products})
            info.update(distinct_records=distinct, duplicate_records=len(products) - distinct)
            info["record_identity"] = "barcode" if kind == "retail" else "exact_listing"
            if rejected_size is not None:
                info.update(source_exhausted=False, stop_reason=rejected_reason,
                            upstream_total=disclosed, latest_total=disclosed,
                            rows_fetched=info["rows_fetched"] + rejected_size,
                            expected_page_rows=expected_size, rejected_page_rows=rejected_size,
                            remaining_rows=None, remaining_pages=None, unfetched_rows=None)
            if kind == "retail":
                if retail_tail and selected_pages and disclosed is not None:
                    last_full = disclosed // size
                    if selected_pages[-1] == last_full and last_full in info["sampled_pages"]:
                        info["last_full_page_sampled"] = last_full
                missing = sum(listing_key(row, kind)[0] != "barcode" for row in products)
                info["missing_barcode_rows"] = missing
                if missing and info["source_exhausted"]:
                    info.update(source_exhausted=False, stop_reason="barcode_unverified",
                                remaining_rows=None, remaining_pages=None, unfetched_rows=None)
            if distinct < len(products) and info["stop_reason"] in ("total_exhausted", "max_pages", "stratified_budget"):
                info.update(source_exhausted=False, stop_reason="duplicate_records",
                            remaining_rows=None, remaining_pages=None, unfetched_rows=None)
        return result

    rows: List[Dict[str, Any]] = []
    seen_fp: Dict[str, int] = {}
    first_payload: Dict[str, Any] = {}
    first_total: Optional[int] = None
    latest_total: Optional[int] = None
    pages = succeeded = 0
    reason = "max_pages"
    failed_page: Optional[int] = None
    repeated_from: Optional[int] = None
    pending = None

    for page_index in range(1, max(1, int(max_pages)) + 1):
        payload = call(tool, {**args, "pageIndex": page_index})
        pages += 1
        pending = billing_unconfirmed(payload)
        if pending:
            reason, failed_page = "billing_unconfirmed", page_index
            break
        if page_index == 1 and isinstance(payload, Mapping):
            first_payload = dict(payload)
        if _is_api_error(payload):
            reason, failed_page = "error", page_index
            break
        page_rows = _extract_rows(payload)
        cur_total = _extract_total(payload)
        if cur_total is not None:
            latest_total = cur_total
            if first_total is None:
                first_total = cur_total
            elif not allow_total_jitter and cur_total != first_total:
                reason = "total_changed"
                break
        if not page_rows:
            reason = "empty_page" if rows else "empty"
            break
        fp = hashlib.sha256(
            json.dumps(page_rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if fp in seen_fp:
            reason, repeated_from = "repeated_page", seen_fp[fp]
            break
        seen_fp[fp] = page_index
        rows.extend(page_rows)
        succeeded += 1
        if cur_total is not None and len(rows) >= cur_total:
            reason = "total_exhausted"
            break
        if len(page_rows) < size and (cur_total is None or len(rows) >= cur_total):
            reason = "total_exhausted"
            break

    eff_total = first_total if first_total is not None else latest_total
    complete = eff_total is not None and len(rows) >= eff_total and reason == "total_exhausted"
    remaining = max(eff_total - len(rows), 0) if eff_total is not None else None
    info = {
        "page_size": size,
        "max_pages": max_pages,
        "upstream_total": eff_total,
        "latest_total": latest_total,
        "total_pages": (eff_total + size - 1) // size if eff_total is not None else None,
        "pages_fetched": pages,
        "pages_succeeded": succeeded,
        "rows_fetched": len(rows),
        "rows_scanned": len(rows),
        "remaining_rows": remaining,
        "source_exhausted": complete,
        "stop_reason": reason,
        "failed_page": failed_page,
        "repeated_from_page": repeated_from,
    }
    out = dict(first_payload)
    if pending:
        info["billing_status"] = "unconfirmed"
        if not rows:
            out = pending
        else:
            out["billing_status"] = "unconfirmed"
    elif reason == "error" and not rows:
        out = {"_error": "明细接口调用失败"}
    out["resultList"] = rows
    if eff_total is not None:
        out["total"] = eff_total
    out["_pagination"] = info
    return out


def _extract_gpc_label(item: Mapping[str, Any]) -> str:
    gpc_list = item.get("commodityGPCPathList")
    if isinstance(gpc_list, list) and gpc_list and isinstance(gpc_list[0], Mapping):
        g = gpc_list[0]
        parts = [
            _text(g.get("GPCSecondClassName"), ""),
            _text(g.get("GPCThirdClassName"), ""),
            _text(g.get("GPCFourthClassName"), ""),
        ]
        parts = [p for p in parts if p and p != "-"]
        if parts:
            return " / ".join(parts[-2:])
    return "-"


def _clean_date_str(val: Any) -> str:
    s = _text(val, "")
    if not s or s == "-":
        return "-"
    m = re.search(r"((?:19|20)\d{2})[-/.年](\d{1,2})(?:[-/.月](\d{1,2}))?", s)
    if not m:
        m2 = re.search(r"\b((?:19|20)\d{2})\b", s)
        return m2.group(1) if m2 else "-"
    yr, mo = int(m.group(1)), int(m.group(2))
    dy = int(m.group(3)) if m.group(3) else None
    if not (1 <= mo <= 12):
        return "-"
    if dy is not None and 1 <= dy <= 31:
        return f"{yr:04d}-{mo:02d}-{dy:02d}"
    return f"{yr:04d}-{mo:02d}"


def _calc_tenure_years(date_str: str, ref_year: int = 2026) -> Optional[float]:
    if not date_str or date_str == "-":
        return None
    m = re.match(r"^((?:19|20)\d{2})(?:-(\d{2}))?", date_str)
    if not m:
        return None
    yr = int(m.group(1))
    mo = int(m.group(2)) if m.group(2) else 6
    now = dt.date.today()
    cur_val = now.year + (now.month - 0.5) / 12.0
    if cur_val < ref_year:
        cur_val = float(ref_year) + 0.5
    diff = cur_val - (yr + (mo - 0.5) / 12.0)
    return round(max(0.1, diff), 1) if diff > 0 else 0.1


# =========================================================================== #
# SCENARIO 1: OVERSEAS CROSS-BORDER CATEGORY SELECTION (`overseas_market`)
# =========================================================================== #

_SALES_LEVEL_ORDER = ("高销量", "中等销量", "低销量", "未披露")
_STAR_BUCKET_ORDER = ("4.8–5.0星（顶尖口碑）", "4.0–4.7星（良好口碑）", "4.0星以下（待改善）", "未披露星级")
_FAV_BUCKET_ORDER = ("好评率≥95%", "好评率85%–95%", "好评率>0%–85%", "好评率0%", "未披露好评率")
_HOT_KW_STOPWORDS = frozenset({
    "for", "and", "with", "the", "of", "to", "in", "on", "at", "by", "or", "from", "all", "new",
    "pro", "max", "plus", "hot", "sale", "best", "top", "good", "other", "其他", "通用",
})


def _norm_sales_level(val: Any) -> str:
    s = _text(val, "")
    if not s or s == "-":
        return "未披露"
    if "高" in s:
        return "高销量"
    if "中" in s:
        return "中等销量"
    if "低" in s:
        return "低销量"
    return s


def _star_bucket(star_val: Optional[float]) -> str:
    if star_val is None or star_val <= 0:
        return "未披露星级"
    if star_val >= 4.8:
        return "4.8–5.0星（顶尖口碑）"
    if star_val >= 4.0:
        return "4.0–4.7星（良好口碑）"
    return "4.0星以下（待改善）"


def _fav_bucket(fav_val: Optional[float]) -> str:
    if fav_val is None:
        return "未披露好评率"
    pct = fav_val * 100.0 if fav_val <= 1.0 else fav_val
    if pct >= 95.0:
        return "好评率≥95%"
    if pct >= 85.0:
        return "好评率85%–95%"
    if pct > 0.0:
        return "好评率>0%–85%"
    return "好评率0%"


def _score_overseas_store(rec: Mapping[str, Any]) -> float:
    score = 0.0
    sl = rec.get("sales_level", "未披露")
    score += {"高销量": 42.0, "中等销量": 24.0, "低销量": 8.0}.get(sl, 0.0)
    if rec.get("op_status_code") == 1:
        score += 12.0
    star = rec.get("star_num")
    if isinstance(star, (int, float)) and star > 0:
        score += min(20.0, (float(star) / 5.0) * 20.0)
    fav = rec.get("fav_pct_num")
    if isinstance(fav, (int, float)) and fav > 0:
        score += min(18.0, (float(fav) / 100.0) * 18.0)
    ev = int(rec.get("eval_count") or 0)
    if ev > 0:
        score += min(12.0, math.log10(ev + 1) * 3.5)
    rk = str(rec.get("rank_percent") or "")
    if "前20%" in rk:
        score += 10.0
    elif "20%~40%" in rk:
        score += 6.0
    if int(rec.get("product_count") or 0) >= 10:
        score += 4.0
    return round(score, 1)


def build_overseas_market_model(
    *,
    keyword: str,
    overseas_total: Optional[int],
    overseas_rows: Sequence[Mapping[str, Any]],
    retail_total: Optional[int],
    retail_rows: Sequence[Mapping[str, Any]],
    priced_rows: Sequence[Mapping[str, Any]],
    pagination: Mapping[str, Any],
    data_hygiene: Mapping[str, Any],
    platform_filter: Optional[str] = None,
    category_filter: Optional[str] = None,
    sales_level_filter: Optional[str] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Assemble complete structured model for `overseas_market` cross-border selection."""
    normalized_stores: List[Dict[str, Any]] = []
    sales_cnt: Counter[str] = Counter()
    star_cnt: Counter[str] = Counter()
    fav_cnt: Counter[str] = Counter()
    plat_cnt: Counter[str] = Counter()
    site_cnt: Counter[str] = Counter()
    rank_cnt: Counter[str] = Counter()
    region_cnt: Counter[str] = Counter()
    kw_cnt: Counter[str] = Counter()
    cat_cnt: Counter[str] = Counter()

    active_n = 0
    inactive_n = 0
    linked_ent_n = 0
    star_vals: List[float] = []
    fav_vals: List[float] = []

    for r in overseas_rows:
        name = _text(r.get("eshopName") or r.get("shopName") or r.get("name"))
        if name == "-":
            continue
        plat = _text(r.get("eshopPlatform") or r.get("eshopSource"), "其他跨境平台")
        site = _text(r.get("eshopSiteName"), "未标注站点")
        sales_lvl = _norm_sales_level(r.get("eshopSalesLevel"))
        star_num = _float_val(r.get("eshopStarLevel"))
        if star_num is not None and (star_num <= 0 or star_num > 5.0):
            star_num = None
        fav_raw = _float_val(r.get("eshopFavorableRate"))
        fav_pct_num: Optional[float] = None
        if fav_raw is not None:
            fav_pct_num = round(fav_raw * 100.0, 1) if fav_raw <= 1.0 else round(min(100.0, fav_raw), 1)
        eval_cnt = _int_val(r.get("eshopEvaluationCount")) or 0
        prod_cnt = _int_val(r.get("productCount"))
        rank_pct = _text(r.get("rankPercent"))
        if rank_pct in ("0", "0.0"):
            rank_pct = "-"
        op_code = _int_val(r.get("operationStatus"))
        op_label = "在营" if op_code == 1 else ("停业/异常" if op_code == 0 else "未披露")
        if op_code == 1:
            active_n += 1
        elif op_code == 0:
            inactive_n += 1
        region = _text(r.get("sellerRegion"), "海外/未标注")
        ent_name = _text(r.get("enterpriseName"))
        if ent_name != "-":
            linked_ent_n += 1
        prods = [str(p).strip() for p in (r.get("eshopProducts") or []) if str(p).strip()] if isinstance(r.get("eshopProducts"), list) else []
        cats = [str(c).strip() for c in (r.get("eshopCategories") or []) if str(c).strip()] if isinstance(r.get("eshopCategories"), list) else []
        for kw_item in prods[:8]:
            clean_kw = kw_item.rstrip("….").strip()
            if len(clean_kw) >= 2 and clean_kw.lower() not in _HOT_KW_STOPWORDS:
                kw_cnt[clean_kw] += 1
        for c_item in cats[:6]:
            cat_cnt[c_item] += 1

        sales_cnt[sales_lvl] += 1
        star_cnt[_star_bucket(star_num)] += 1
        fav_cnt[_fav_bucket(fav_raw)] += 1
        plat_cnt[plat] += 1
        if site != "未标注站点":
            site_cnt[site] += 1
        if rank_pct != "-":
            rank_cnt[rank_pct] += 1
        region_cnt[region] += 1
        if star_num is not None:
            star_vals.append(star_num)
        if fav_pct_num is not None and fav_pct_num > 0:
            fav_vals.append(fav_pct_num)

        rec = {
            "store_id": _text(r.get("_id")),
            "store_name": name,
            "platform": plat,
            "site": site,
            "sales_level": sales_lvl,
            "star_num": star_num,
            "star_display": f"{star_num:.1f}★" if star_num is not None else "-",
            "fav_pct_num": fav_pct_num,
            "fav_display": f"{fav_pct_num:.1f}%" if fav_pct_num is not None else "-",
            "eval_count": eval_cnt,
            "product_count": prod_cnt,
            "product_count_display": str(prod_cnt) if prod_cnt is not None else "-",
            "rank_percent": rank_pct,
            "op_status_code": op_code,
            "op_status": op_label,
            "seller_region": region,
            "seller": _text(r.get("seller")),
            "enterprise_name": ent_name,
            "hot_products": "、".join(prods[:4]) or "-",
            "categories": "、".join(cats[:3]) or "-",
        }
        rec["benchmark_score"] = _score_overseas_store(rec)
        normalized_stores.append(rec)

    tot_n = len(normalized_stores)
    sales_dist = [
        {"level": lvl, "count": sales_cnt.get(lvl, 0), "share_pct": f"{sales_cnt.get(lvl, 0) / max(1, tot_n) * 100:.1f}%"}
        for lvl in _SALES_LEVEL_ORDER
        if sales_cnt.get(lvl, 0) > 0
    ]
    star_dist = [
        {"bucket": b, "count": star_cnt.get(b, 0), "share_pct": f"{star_cnt.get(b, 0) / max(1, tot_n) * 100:.1f}%"}
        for b in _STAR_BUCKET_ORDER
        if star_cnt.get(b, 0) > 0
    ]
    fav_dist = [
        {"bucket": b, "count": fav_cnt.get(b, 0), "share_pct": f"{fav_cnt.get(b, 0) / max(1, tot_n) * 100:.1f}%"}
        for b in _FAV_BUCKET_ORDER
        if fav_cnt.get(b, 0) > 0
    ]
    plat_dist: List[Dict[str, Any]] = [
        {"platform": p, "count": c, "share_pct": f"{c / max(1, tot_n) * 100:.1f}%"}
        for p, c in plat_cnt.most_common(10)
    ]
    site_dist = [
        {"site": s, "count": c, "share_pct": f"{c / max(1, sum(site_cnt.values())) * 100:.1f}%"}
        for s, c in site_cnt.most_common(10)
    ]
    hot_keywords: List[Dict[str, Any]] = [
        {"keyword": k, "count": c}
        for k, c in kw_cnt.most_common(12)
    ]
    top_categories = [
        {"category": k, "count": c}
        for k, c in cat_cnt.most_common(8)
    ]

    # Benchmark selection pool (high-sales + high-rating/favorable + active)
    ranked_stores = sorted(
        normalized_stores,
        key=lambda x: (-x["benchmark_score"], -(x["eval_count"] or 0), -(x["product_count"] or 0), x["store_name"]),
    )
    benchmark_stores = [
        s for s in ranked_stores
        if s["op_status_code"] != 0 and (
            s["sales_level"] in ("高销量", "中等销量")
            or (s["star_num"] is not None and s["star_num"] >= 4.0)
            or (s["fav_pct_num"] is not None and s["fav_pct_num"] >= 85.0)
        )
    ][:25]
    if not benchmark_stores:
        benchmark_stores = ranked_stores[:15]

    # Reference price-band calibration from category retail & export manufacturer ecommerce SKUs
    ref_skus: List[Dict[str, Any]] = []
    ref_prices: List[float] = []
    seen_sku: set[Tuple[str, str]] = set()
    for p_item in priced_rows:
        nm = _text(p_item.get("goodsName") or p_item.get("commodityName") or p_item.get("name"))
        if nm == "-":
            continue
        pv = _float_val(p_item.get("goodsPrice") if p_item.get("goodsPrice") is not None else p_item.get("price"))
        if pv is None or pv <= 0 or pv >= 1_000_000:
            continue
        ent = _text(p_item.get("_enterprise") or p_item.get("entName"))
        dk = (nm.lower()[:36], ent.lower()[:16])
        if dk in seen_sku:
            continue
        seen_sku.add(dk)
        ref_prices.append(pv)
        ref_skus.append({
            "name": nm,
            "brand": _text(p_item.get("commodityBrand") or p_item.get("_brand")),
            "enterprise": ent,
            "price_num": pv,
            "price_display": f"¥{pv:,.1f}",
            "tier": "入门引流(<¥100)" if pv < 100 else ("大众走量(¥100–299)" if pv < 300 else ("中高端(¥300–599)" if pv < 600 else "高值大功率(≥¥600)")),
            "source": _text(p_item.get("_source_label") or "品类出口厂商电商标价"),
        })
    ref_skus.sort(key=lambda x: x["price_num"])
    price_quartiles = _compute_price_quartiles(ref_prices)
    price_bands = _adaptive_price_bands(ref_prices)

    # Core rates & summaries
    high_sales_n = sales_cnt.get("高销量", 0)
    mid_sales_n = sales_cnt.get("中等销量", 0)
    high_sales_pct = round(high_sales_n / max(1, tot_n) * 100.0, 1)
    high_mid_pct = round((high_sales_n + mid_sales_n) / max(1, tot_n) * 100.0, 1)
    active_pct = round(active_n / max(1, tot_n) * 100.0, 1)
    cn_seller_n = region_cnt.get("中国卖家", 0)
    cn_seller_pct = round(cn_seller_n / max(1, tot_n) * 100.0, 1)
    avg_star = round(sum(star_vals) / len(star_vals), 2) if star_vals else None
    avg_fav = round(sum(fav_vals) / len(fav_vals), 1) if fav_vals else None
    high_fav_n = fav_cnt.get("好评率≥95%", 0) + fav_cnt.get("好评率85%–95%", 0)
    plat_cr3 = round(sum(p["count"] for p in plat_dist[:3]) / max(1, tot_n) * 100.0, 1) if plat_dist else 0.0
    top1_plat = plat_dist[0] if plat_dist else {"platform": "-", "count": 0, "share_pct": "-"}

    pq_display = (
        f"¥{price_quartiles['p25']:,.0f}–¥{price_quartiles['p75']:,.0f}"
        if price_quartiles else "-"
    )
    pq_med = f"¥{price_quartiles['median']:,.1f}" if price_quartiles else "-"

    kpis = [
        {
            "label": "海外市场池总量",
            "value": f"{overseas_total:,} 家" if overseas_total is not None else f"{tot_n} 家",
            "hint": f"跨境检索「{keyword}」匹配海外网店池总量（多页抽样 {tot_n} 家）",
        },
        {
            "label": "高销量梯队占比",
            "value": f"{high_sales_pct:.1f}%",
            "hint": f"高销量 {high_sales_n} 家、中等销量 {mid_sales_n} 家（中高销量合计 {high_mid_pct:.1f}%）",
        },
        {
            "label": "平台集中度(CR3)",
            "value": f"约 {plat_cr3:.1f}%",
            "hint": f"覆盖 {len(plat_dist)} 个跨境平台，Top1「{top1_plat['platform']}」占 {top1_plat['share_pct']}",
        },
        {
            "label": "口碑好评/星级",
            "value": f"均好评 {avg_fav:.1f}%" if avg_fav is not None else (f"均星 {avg_star:.1f}★" if avg_star is not None else "-"),
            "hint": f"≥85%好评 {high_fav_n} 家｜已披露星级 {len(star_vals)} 家（均 {avg_star:.2f}★）" if avg_star is not None else f"≥85%好评 {high_fav_n} 家",
        },
        {
            "label": "中国卖家与在营率",
            "value": f"{cn_seller_pct:.1f}% / {active_pct:.1f}%",
            "hint": f"标明中国卖家 {cn_seller_n} 家｜关联国内主体 {linked_ent_n} 家｜在营 {active_n}/{tot_n} 家",
        },
        {
            "label": "品类参考价(P25–P75)",
            "value": pq_display,
            "hint": f"中位价 {pq_med}（同品类主力出口厂商 {len(ref_prices)} 条有效标价校准）" if price_quartiles else "当前未匹配到同品类参考标价",
        },
    ]

    # Executive Highlights (4 structured decision cards)
    top3_plats_str = "、".join(f"{p['platform']}({p['share_pct']})" for p in plat_dist[:3]) or "-"
    top_sites_str = "、".join(f"{s['site']}({s['count']}家)" for s in site_dist[:4]) or "多国站点分散分布"
    top_kws_str = "、".join(k["keyword"] for k in hot_keywords[:5]) or keyword
    top_bm = benchmark_stores[0] if benchmark_stores else None

    exec_highlights: List[Dict[str, str]] = [
        {
            "tone": "ok" if high_mid_pct >= 55 else "navy",
            "tag": "跨境景气与销量分层",
            "title": f"海外池超 {overseas_total or tot_n:,} 家，中高销量合计占 {high_mid_pct:.1f}%",
            "body": (
                f"针对「{keyword}」多页实采 {tot_n} 家去重跨境店铺，其中「高销量」{high_sales_n} 家（{high_sales_pct:.1f}%）、"
                f"「中等销量」{mid_sales_n} 家，在营率 {active_pct:.1f}%（检出停业/异常 {inactive_n} 家）。"
                f"头部需求具备规模基础，建议优先围绕高销量且高好评标杆店铺拆解爆款卖点与规格切入。"
            ),
        },
        {
            "tone": "warn" if plat_cr3 >= 70 else "accent",
            "tag": "平台与国家站点格局",
            "title": f"覆盖 {len(plat_dist)} 个跨境平台，CR3 约 {plat_cr3:.1f}%（Top1「{top1_plat['platform']}」）",
            "body": (
                f"前三平台为 {top3_plats_str}；已标注国家站点集中在 {top_sites_str}。"
                f"样本中明确标注「中国卖家」{cn_seller_n} 家（{cn_seller_pct:.1f}%），可核对其境内经营主体 {linked_ent_n} 家，"
                f"建议结合亚马逊欧美高溢价站点与东南亚虾皮/速卖通走量站点制定差异化铺货策略。"
            ),
        },
        {
            "tone": "navy",
            "tag": "口碑星级与标杆选品",
            "title": (
                f"口碑表现稳健（均好评 {avg_fav:.1f}% / 均星 {avg_star:.2f}★），锁定 {len(benchmark_stores)} 家标杆"
                if (avg_fav is not None and avg_star is not None)
                else f"口碑与排名筛选锁定 {len(benchmark_stores)} 家高价值标杆店铺"
            ),
            "body": (
                f"已披露好评率样本中 ≥85% 高好评占 {high_fav_n} 家，高频出单热词聚焦「{top_kws_str}」。"
                + (
                    f"标杆首位「{top_bm['store_name']}」（{top_bm['platform']}·{top_bm['site']}，{top_bm['sales_level']}，"
                    f"好评 {top_bm['fav_display']} / 星级 {top_bm['star_display']}），建议作为重点跟进对标样板。"
                    if top_bm else "建议优先跟踪高评价量与高好评率在营店铺。"
                )
            ),
        },
        {
            "tone": "accent" if price_quartiles else "warn",
            "tag": "价格带校准与供应链",
            "title": (
                f"同品类出口厂商参考价格带 {pq_display}（中位价 {pq_med}）"
                if price_quartiles else "跨境单店实时挂牌价边界与选品核验建议"
            ),
            "body": (
                f"结合同品类零售目录（匹配 {retail_total or len(retail_rows):,} 条）及主力制造企业电商标价样本 {len(ref_prices)} 条校准，"
                f"价格分布在 ¥{price_quartiles['min']:,.0f}~¥{price_quartiles['max']:,.0f}，均价 ¥{price_quartiles['mean']:,.1f}。"
                f"建议按 P25–P75 主流区间核算跨境物流、关税与广告投放后的净毛利空间，避开低价红海。"
                if price_quartiles
                else "当前跨境海外检索以店铺销量等级、好评率、星级与排名分位为主，建议对标杆店铺重点 ASIN/链接补充终端实时零售价核验。"
            ),
        },
    ]

    # Data hygiene findings_and_actions (exact per-dataset arithmetic)
    hyg_dict = dict(data_hygiene or {})
    findings_and_actions: List[Dict[str, str]] = []
    ds_audits = [a for a in (hyg_dict.get("datasets") or []) if isinstance(a, Mapping)]
    ov_aud = next((a for a in ds_audits if "跨境" in str(a.get("dataset") or "")), {})
    ov_raw_c = int(ov_aud.get("raw_count") or tot_n)
    ov_ded_c = int(ov_aud.get("dedup_removed") or 0)
    raw_c = int(hyg_dict.get("raw_records") or ov_raw_c)
    dedup_c = int(hyg_dict.get("dedup_removed") or ov_ded_c)
    anom_c = int(hyg_dict.get("anomaly_count") or 0)
    if ov_ded_c > 0:
        findings_and_actions.append({
            "问题类型": "跨境分页重复店铺去重",
            "发现情况": f"在多页采集的 {ov_raw_c} 条原始跨境店铺记录中，检出 {ov_ded_c} 条跨页重复记录。",
            "处理方式": f"已按店铺唯一标识与平台名称自动去重归并，保留 {tot_n} 家唯一跨境样本参与分层统计。",
        })
    elif dedup_c > 0:
        findings_and_actions.append({
            "问题类型": "跨数据源重复记录去重",
            "发现情况": f"在原始采集的 {raw_c} 条全口径明细中，检出 {dedup_c} 条重复记录。",
            "处理方式": f"已按主键规则自动去重归并，确保每家店铺与每条参考标价仅计入一次。",
        })
    if inactive_n > 0:
        findings_and_actions.append({
            "问题类型": "停业/异常店铺隔离标定",
            "发现情况": f"在 {tot_n} 家跨境样本中检出 {inactive_n} 家经营状态为「停业/异常」的历史店铺。",
            "处理方式": "已保留在全量分布中如实披露存活率，并自动从「高销量·高口碑标杆选品池」中剔除，避免干扰选品决策。",
        })
    unrated_star = star_cnt.get("未披露星级", 0)
    if unrated_star > 0:
        findings_and_actions.append({
            "问题类型": "跨平台星级/好评率口径差异",
            "发现情况": f"速卖通、中国制造网国际站等平台侧重好评率/销量分级，样本中 {unrated_star}/{tot_n} 家未返回独立星级字段。",
            "处理方式": "已采取「星级 + 好评率 + 销量分级 + 排名分位」四维互补口径综合评定口碑，绝不将缺失星级误记为 0 星。",
        })
    if anom_c > 0:
        findings_and_actions.append({
            "问题类型": "参考标价异常值拦截",
            "发现情况": f"在同品类价格带校准样本中检出 {anom_c} 处零价或极端占位标价。",
            "处理方式": "已自动剥离异常占位价，仅对正数有效标价计算 P25 / 中位价 / P75 四分位。",
        })
    if not findings_and_actions:
        findings_and_actions.append({
            "问题类型": "多页样本核查通过",
            "发现情况": f"已完成 {tot_n} 家跨境样本及 {len(ref_prices)} 条参考标价的规范化核查，未发现严重重复污染。",
            "处理方式": "全部有效记录已直接进入分层建模与标杆筛选。",
        })
    hyg_dict["findings_and_actions"] = findings_and_actions
    if not hyg_dict.get("summary_text"):
        hyg_dict["summary_text"] = f"核查原始跨境与参考标价记录 {raw_c} 条，有效可用 {tot_n + len(ref_prices)} 条，去重 {dedup_c} 条，隔离停业店铺 {inactive_n} 家。"

    # Formal 3-part caliber
    ov_pag = (pagination.get("海外跨境选品检索") or {}) if isinstance(pagination, Mapping) else {}
    filter_bits = [
        f"平台={platform_filter}" if platform_filter else "",
        f"类目={category_filter}" if category_filter else "",
        f"销量等级={sales_level_filter}" if sales_level_filter else "",
    ]
    filter_note = f"（已附加筛选：{'、'.join(b for b in filter_bits if b)}）" if any(filter_bits) else ""
    data_scope = (
        f"分析对象为跨境商品关键词「{keyword}」{filter_note}；覆盖海外网店公开检索池（匹配总量约 {overseas_total or tot_n:,} 家，"
        f"本次多页采样 {ov_pag.get('pages_fetched', 6)} 页、去重有效 {tot_n} 家）及同品类零售与出口制造企业标价样本（{len(ref_prices)} 条有效标价）。"
    )
    reference_basis = (
        "公开跨境电商平台网店与商品索引数据（覆盖亚马逊、速卖通、虾皮、中国制造网国际站、eBay、OZON 等平台的销量分级、星级、好评率、排名分位与站点分布），"
        "以及同品类公开零售商品目录与主力出口制造企业电商标价快照。"
    )
    attention_points = [
        "海外单店商品明细接口边界：当前海外单店商品逐条明细接口存在上游参数校验限制，因此本报告海外端聚焦店铺级销量分级、星级/好评率、排名分位与热销词分布，价格带采用同品类零售及主力出口制造企业标价样本交叉校准。",
        "分页近似总量与抽样口径：海外检索池总量由检索引擎动态估算（跨页存在小幅波动属正常现象），多页样本反映靠前活跃店铺的结构特征，不直接等同全网 GMV。",
        "跨平台评价字段差异：亚马逊等站侧重五星评分，速卖通/B2B 平台侧重好评率与销量分级；“-”表示该平台未公开对应字段，不代表零评分或无销量。",
        "选品落地核验：标杆店铺与参考价格带服务于出海品类初筛与供应链寻源，正式立项前请结合目标站点实时前台售价、专利/认证合规（UL/CE/FCC）及头程物流成本综合测算。",
    ]
    if ov_pag.get("stop_reason") == "total_changed":
        first_total, latest_total = ov_pag.get("upstream_total"), ov_pag.get("latest_total")
        if isinstance(first_total, int) and isinstance(latest_total, int):
            attention_points.insert(1, f"检索总量由 {first_total:,} 家变为 {latest_total:,} 家，已停止翻页并保留变化前的样本。")
    if any(isinstance(meta, Mapping) and meta.get("billing_status") == "unconfirmed" for meta in pagination.values()):
        attention_points.append("部分明细计费待确认，已停止对应范围的后续分页并保留已获取样本。")
    caliber_formal = {
        "data_scope": data_scope,
        "reference_basis": reference_basis,
        "attention_points": attention_points,
        "attention_text": " ".join(f"{i}. {pt}" for i, pt in enumerate(attention_points, start=1)),
    }

    return {
        "keyword": keyword,
        "subject_name": f"{keyword}（跨境海外选品）",
        "overseas_total": overseas_total or tot_n,
        "retail_total": retail_total or len(retail_rows),
        "sample_count": tot_n,
        "active_count": active_n,
        "inactive_count": inactive_n,
        "active_pct": active_pct,
        "cn_seller_count": cn_seller_n,
        "cn_seller_pct": cn_seller_pct,
        "linked_enterprise_count": linked_ent_n,
        "avg_star": avg_star,
        "avg_favorable_pct": avg_fav,
        "platform_cr3_pct": plat_cr3,
        "kpis": kpis,
        "executive_highlights": exec_highlights,
        "sales_level_dist": sales_dist,
        "star_level_dist": star_dist,
        "favorable_rate_dist": fav_dist,
        "platform_dist": plat_dist,
        "site_dist": site_dist,
        "hot_keywords": hot_keywords,
        "top_categories": top_categories,
        "price_quartiles": price_quartiles,
        "price_bands": price_bands,
        "benchmark_stores": benchmark_stores,
        "all_stores": normalized_stores,
        "reference_skus": ref_skus,
        "caliber_formal": caliber_formal,
        "data_hygiene": hyg_dict,
        "dry_run": dry_run,
    }


def _assemble_overseas_market_payload(
    *,
    keyword: str,
    model: Dict[str, Any],
    pagination: Dict[str, Any],
    dry_run: bool,
    platform_filter: Optional[str] = None,
    category_filter: Optional[str] = None,
    sales_level_filter: Optional[str] = None,
) -> Dict[str, Any]:
    gen_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    cf = model["caliber_formal"]
    hl = model["executive_highlights"]
    subject = {
        "mode": "overseas_market",
        "enterprise": keyword,
        "keywords": keyword,
        "keyword": keyword,
        "matchKeyword": keyword,
        "keywordType": "overseas_market",
        "match_raw": keyword,
        "platform": platform_filter,
        "category": category_filter,
        "sales_level": sales_level_filter,
        "resolved": True,
        "resolve_reason": "跨境海外选品与销量口碑分层分析",
    }
    products_used = [
        {"name": "海外网店与跨境商品检索", "product_id": "66c9a954268e9d7292c1a9ab"},
        {"name": "品类零售商品检索", "product_id": "6a609f509d30d4fcc00ccff5"},
        {"name": "主力制造企业电商标价抽样", "product_id": "66c33eff3c0917a9a02feb9d"},
    ]
    pop = sum(1 for k in ("sales_level_dist", "platform_dist", "favorable_rate_dist", "benchmark_stores", "reference_skus") if model.get(k))
    quality_report = {
        "total_sections": 5,
        "populated_sections": pop,
        "empty_sections": 5 - pop,
        "coverage_pct": round(pop / 5 * 100),
    }
    abstract = (
        f"本报告按商品关键词「{keyword}」整理境外店铺、销量与评价记录，匹配海外市场池总量约 {model['overseas_total']:,} 家，"
        f"多页实采去重 {model['sample_count']} 家跨境店铺，覆盖 {len(model['platform_dist'])} 个平台，"
        f"筛选出 {len(model['benchmark_stores'])} 家高销量·高口碑标杆店铺，并结合 {len(model['reference_skus'])} 条同品类有效标价完成价格带校准。"
    )
    billing_pending = any(
        isinstance(meta, Mapping) and meta.get("billing_status") == "unconfirmed"
        for meta in pagination.values()
    )
    return {
        "schema_version": "v2",
        "report_type": REPORT_TYPE,
        "title": f"{keyword} · 跨境海外选品与渠道格局分析报告",
        "banner": REPORT_BANNER,
        "subject": subject,
        "abstract": abstract,
        "summary": abstract,
        "executive_highlights": hl,
        "executive_summary": [f"【{c['tag']}】{c['title']}；{c['body']}" for c in hl],
        "metrics": list(model["kpis"]),
        "caliber": {
            "match_target": keyword,
            "match_type": f"按跨境出海品类关键词「{keyword}」开展多页海外网店检索与同品类标价校准",
            "data_scope": cf["data_scope"],
            "reference_basis": cf["reference_basis"],
            "products": [p["name"] for p in products_used],
            "limit": cf["attention_text"],
        },
        "core_analysis": {
            "scenario_mode": "overseas_market",
            "overseas_market": model,
        },
        "representative_records": model["benchmark_stores"][:20],
        "insights": [
            {"feature": c["tag"], "evidence": c["title"], "interpretation": c["body"]}
            for c in hl
        ],
        "data_source": {
            "mcp_server": "goods-mcp-server",
            "scenario_mode": "overseas_market",
            "products": products_used,
            "generated_at": gen_at,
            "dry_run": dry_run,
            "pagination": pagination,
            "data_hygiene": model["data_hygiene"],
            "quality_report": quality_report,
            "enabled_modules": {"mode": "overseas_market", "deep_probe_enabled": False},
            **({"billing_status": "unconfirmed"} if billing_pending else {}),
        },
    }


@paid_call_scope
def collect_overseas_market_payload(
    keyword: str,
    *,
    platform: Optional[str] = None,
    category: Optional[str] = None,
    sales_level: Optional[str] = None,
    page_size: int = 20,
    max_pages: Optional[int] = None,
) -> Dict[str, Any]:
    """Collect real live single-MCP data for `overseas_market` cross-border selection."""
    kw = (keyword or "power bank").strip()
    ps = min(max(int(page_size or 20), 1), 50)
    mp = max(1, int(max_pages or 6))
    tail_pages = adaptive_tail_pages() if max_pages is None else 0
    hygiene_audits: List[Dict[str, Any]] = []
    pagination: Dict[str, Any] = {}

    # 1. Stop at the first changed total and retain the preceding stable pages.
    ov_args: Dict[str, Any] = {"matchKeyword": kw, "source": "overseas", "pageSize": ps}
    if platform:
        ov_args["eshopSource"] = platform.strip()
    if category:
        ov_args["eshopCategories"] = category.strip()
    if sales_level:
        ov_args["eshopSalesLevel"] = sales_level.strip()

    ov_raw = collect_detail_pages(
        _safe_call, T_SEARCH, ov_args,
        get_rows=_extract_rows, get_total=_extract_total, is_error=_is_api_error,
        max_pages=mp, tail_pages=tail_pages,
    )
    if isinstance(ov_raw.get("_pagination"), dict):
        pagination["海外跨境选品检索"] = ov_raw["_pagination"]
    ov_clean, ov_aud = clean_goods_payload(
        ov_raw, dataset="海外跨境店铺样本", key_fields=("_id", "eshopName", "eshopPlatform")
    )
    hygiene_audits.append(ov_aud)
    ov_rows = _extract_rows(ov_clean)
    ov_total = _extract_total(ov_raw)

    # 2. Complementary retail catalog for identifying domestic manufacturers.
    ret_raw = collect_detail_pages(
        _safe_call, T_SEARCH, {"matchKeyword": kw, "source": "retail", "pageSize": 50},
        get_rows=_extract_rows, get_total=_extract_total, is_error=_is_api_error,
        max_pages=1, tail_pages=tail_pages,
    )
    if isinstance(ret_raw.get("_pagination"), dict):
        pagination["同品类零售目录参考"] = ret_raw["_pagination"]
    ret_clean, ret_aud = clean_goods_payload(
        ret_raw, dataset="同品类零售参考", key_fields=("commodityCode", "commodityName", "entName")
    )
    if ret_aud.get("raw_count", 0) > 0:
        hygiene_audits.append(ret_aud)
    ret_rows = _extract_rows(ret_clean)
    ret_total = _extract_total(ret_raw)

    # 3. Sample real prices from top category retail manufacturers + linked overseas domestic entities (pageSize <= 10!)
    ent_counter: Counter[str] = Counter()
    ent_brand_map: Dict[str, str] = {}
    for rr in ret_rows:
        e = _text(rr.get("entName"), "")
        b = _text(rr.get("commodityBrand"), "")
        if e and e != "-":
            ent_counter[e] += 1
            if b and b != "-" and e not in ent_brand_map:
                ent_brand_map[e] = b
    cand_ents = [e for e, _ in ent_counter.most_common(5)]
    for orow in ov_rows:
        if len(cand_ents) >= 7:
            break
        e = _text(orow.get("enterpriseName"), "")
        if e and e != "-" and e not in cand_ents:
            cand_ents.append(e)

    priced_rows: List[Dict[str, Any]] = []
    for ent in cand_ents[:6]:
        ep_raw = collect_pages_tolerant(
            _safe_call,
            T_ENTERPRISE_PRODUCTS,
            {"matchKeyword": ent, "productType": "ecommerce", "keywordType": "name", "pageSize": 10},
            max_pages=2,
            page_size=10,
            allow_total_jitter=True,
        )
        ep_clean, ep_aud = clean_goods_payload(
            ep_raw,
            dataset=f"参考标价({short_enterprise_name(ent)})",
            key_fields=("goodsName", "name"),
            price_fields=("goodsPrice", "price"),
        )
        if ep_aud.get("raw_count", 0) > 0:
            hygiene_audits.append(ep_aud)
        for item in _extract_rows(ep_clean):
            pv = _float_val(item.get("goodsPrice") if item.get("goodsPrice") is not None else item.get("price"))
            if pv is None or pv <= 0:
                continue
            rec = dict(item)
            rec["_enterprise"] = ent
            rec["_brand"] = ent_brand_map.get(ent, "-")
            rec["_source_label"] = "出口制造企业电商标价"
            priced_rows.append(rec)

    model = build_overseas_market_model(
        keyword=kw,
        overseas_total=ov_total,
        overseas_rows=ov_rows,
        retail_total=ret_total,
        retail_rows=ret_rows,
        priced_rows=priced_rows,
        pagination=pagination,
        data_hygiene=summarize_hygiene(hygiene_audits),
        platform_filter=platform,
        category_filter=category,
        sales_level_filter=sales_level,
        dry_run=False,
    )
    return _assemble_overseas_market_payload(
        keyword=kw,
        model=model,
        pagination=pagination,
        dry_run=False,
        platform_filter=platform,
        category_filter=category,
        sales_level_filter=sales_level,
    )


def build_overseas_market_dry_run_payload(
    keyword: str = "power bank",
    *,
    platform: Optional[str] = None,
    category: Optional[str] = None,
    sales_level: Optional[str] = None,
) -> Dict[str, Any]:
    kw = (keyword or "power bank").strip()
    ov_rows = [
        {"_id": "dry_ov_1", "eshopName": "ApexPower Official Store", "eshopPlatform": platform or "亚马逊", "eshopSiteName": "美国站", "eshopSalesLevel": "高销量", "eshopStarLevel": "4.9", "eshopFavorableRate": 0.98, "eshopEvaluationCount": 1420, "productCount": 68, "rankPercent": "前20%", "operationStatus": 1, "sellerRegion": "中国卖家", "enterpriseName": "深圳示例电源科技有限公司", "eshopProducts": ["MagSafe Power Bank", "100W PD Fast Charge", "Solar Power Bank"], "eshopCategories": ["电子数码", "手机通讯"]},
        {"_id": "dry_ov_2", "eshopName": "VoltGo Global Store", "eshopPlatform": "速卖通", "eshopSiteName": "巴西站", "eshopSalesLevel": "高销量", "eshopStarLevel": "4.8", "eshopFavorableRate": 0.94, "eshopEvaluationCount": 3620, "productCount": 115, "rankPercent": "前20%", "operationStatus": 1, "sellerRegion": "中国卖家", "enterpriseName": "东莞示例智造电子有限公司", "eshopProducts": ["20000mAh Power Bank", "Mini Power Bank", "USB-C Fast Charge"], "eshopCategories": ["电子数码", "户外运动"]},
        {"_id": "dry_ov_3", "eshopName": "ChargeHub MY", "eshopPlatform": "虾皮", "eshopSiteName": "虾皮马来西亚站", "eshopSalesLevel": "中等销量", "eshopStarLevel": "4.6", "eshopFavorableRate": 0.91, "eshopEvaluationCount": 510, "productCount": 42, "rankPercent": "20%~40%", "operationStatus": 1, "sellerRegion": "中国卖家", "enterpriseName": "广州示例跨境商贸有限公司", "eshopProducts": ["Magnetic Wireless Power Bank", "Mini Power Bank"], "eshopCategories": ["电子数码"]},
        {"_id": "dry_ov_4", "eshopName": "EuroEnergy Factory", "eshopPlatform": "中国制造网国际站", "eshopSiteName": "德国站", "eshopSalesLevel": "中等销量", "eshopFavorableRate": 0.89, "eshopEvaluationCount": 85, "productCount": 90, "rankPercent": "20%~40%", "operationStatus": 1, "sellerRegion": "中国卖家", "enterpriseName": "深圳示例能源工业有限公司", "eshopProducts": ["OEM Power Bank", "65W Laptop Power Bank"], "eshopCategories": ["电子数码", "家装建材"]},
        {"_id": "dry_ov_5", "eshopName": "LegacyCell Shop", "eshopPlatform": "亚马逊", "eshopSiteName": "英国站", "eshopSalesLevel": "低销量", "eshopStarLevel": "3.8", "eshopFavorableRate": 0.78, "eshopEvaluationCount": 14, "productCount": 6, "rankPercent": "倒数20%", "operationStatus": 0, "sellerRegion": "海外/未标注", "eshopProducts": ["Basic Power Bank"], "eshopCategories": ["电子数码"]},
    ]
    priced_rows = [
        {"goodsName": "示例 10000mAh 磁吸无线快充移动电源", "goodsPrice": "129.0元", "_enterprise": "深圳示例电源科技有限公司", "_brand": "ApexPower"},
        {"goodsName": "示例 20000mAh 65W PD 笔记本充电宝", "goodsPrice": "249.0元", "_enterprise": "东莞示例智造电子有限公司", "_brand": "VoltGo"},
        {"goodsName": "示例 5000mAh 口袋迷你自带线电源", "goodsPrice": "79.0元", "_enterprise": "深圳示例电源科技有限公司", "_brand": "ApexPower"},
        {"goodsName": "示例 25000mAh 140W 户外双向快充电源", "goodsPrice": "399.0元", "_enterprise": "深圳示例能源工业有限公司", "_brand": "EuroEnergy"},
    ]
    pagination = {
        "海外跨境选品检索": {"page_size": 20, "max_pages": 6, "upstream_total": 31500, "pages_fetched": 1, "rows_scanned": len(ov_rows), "source_exhausted": False, "stop_reason": "dry_run"},
    }
    _, a1 = clean_goods_payload(ov_rows, dataset="海外跨境店铺样本(演练)", key_fields=("_id", "eshopName"))
    _, a2 = clean_goods_payload(priced_rows, dataset="参考标价(演练)", key_fields=("goodsName",), price_fields=("goodsPrice",))
    model = build_overseas_market_model(
        keyword=kw,
        overseas_total=31500,
        overseas_rows=ov_rows,
        retail_total=73,
        retail_rows=[],
        priced_rows=priced_rows,
        pagination=pagination,
        data_hygiene=summarize_hygiene([a1, a2]),
        platform_filter=platform,
        category_filter=category,
        sales_level_filter=sales_level,
        dry_run=True,
    )
    return _assemble_overseas_market_payload(
        keyword=kw,
        model=model,
        pagination=pagination,
        dry_run=True,
        platform_filter=platform,
        category_filter=category,
        sales_level_filter=sales_level,
    )


# =========================================================================== #
# SCENARIO 2: MULTI-PEER SKU MATRIX, LAUNCH CADENCE & IP MOAT (`compare`)
# =========================================================================== #

def _parse_patent_stats(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, Mapping) or _is_api_error(raw):
        return {
            "total": 0, "invention_app": 0, "invention_lic": 0,
            "utility_model": 0, "appearance_design": 0, "authorized": 0,
            "invention_pct": 0.0, "yearly_app": {},
        }
    pts = raw["patentTypeStat"] if isinstance(raw.get("patentTypeStat"), Mapping) else {}
    inv_app = _int_val(pts.get("inventionAppPatentCount")) or 0
    inv_lic = _int_val(pts.get("inventionLicPatentCount")) or 0
    util = _int_val(pts.get("utilityModelPatentCount")) or 0
    design = _int_val(pts.get("appearanceDesignPatentCount")) or 0
    total = inv_app + inv_lic + util + design
    if total == 0:
        total = _int_val(raw.get("patentCount") or raw.get("total")) or 0

    authorized = 0
    for row in (raw.get("patentDivAppLegalStat") or []):
        if isinstance(row, Mapping) and str(row.get("patentDivAppLegal") or "").strip() == "授权":
            authorized = _int_val(row.get("patentCount")) or 0
            break

    yearly_app: Dict[str, int] = {}
    for row in (raw.get("patentTypeAppTimeStat") or []):
        if not isinstance(row, Mapping):
            continue
        yr = str(row.get("year") or "").strip()
        if not re.fullmatch(r"(?:19|20)\d{2}", yr):
            continue
        cnt = (
            (_int_val(row.get("inventionAppPatentCount")) or 0)
            + (_int_val(row.get("inventionLicPatentCount")) or 0)
            + (_int_val(row.get("utilityModelPatentCount")) or 0)
            + (_int_val(row.get("appearanceDesignPatentCount")) or 0)
        )
        yearly_app[yr] = cnt

    inv_pct = round((inv_app + inv_lic) / max(1, total) * 100.0, 1) if total > 0 else 0.0
    return {
        "total": total,
        "invention_app": inv_app,
        "invention_lic": inv_lic,
        "utility_model": util,
        "appearance_design": design,
        "authorized": authorized,
        "invention_pct": inv_pct,
        "yearly_app": yearly_app,
    }


def _parse_trademark_profile(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, Mapping) or _is_api_error(raw):
        return {
            "total": 0, "valid": 0, "invalid": 0, "this_year": 0,
            "valid_pct": 0.0, "nice_classes": 0,
        }
    total = _int_val(raw.get("tmCount")) or 0
    valid = _int_val(raw.get("tmValidNumber")) or 0
    invalid = _int_val(raw.get("tmInvalidNumber")) or 0
    this_year = _int_val(raw.get("tmNumberThisYear")) or 0
    types = raw["tmTypeList"] if isinstance(raw.get("tmTypeList"), list) else []
    return {
        "total": total,
        "valid": valid,
        "invalid": invalid,
        "this_year": this_year,
        "valid_pct": round(valid / max(1, total) * 100.0, 1) if total > 0 else 0.0,
        "nice_classes": len(types),
    }


def build_compare_model(
    peer_inputs: Sequence[Mapping[str, Any]],
    *,
    data_hygiene: Mapping[str, Any],
    pagination: Mapping[str, Any],
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Assemble Multi-Peer SKU Matrix, Launch Cadence, Channel Tenure, Brand & IP Moat model."""
    peers: List[Dict[str, Any]] = []
    all_launch_years: set[str] = set()
    all_patent_years: set[str] = set()
    channel_ledger: List[Dict[str, Any]] = []
    sku_ledger: List[Dict[str, Any]] = []

    for pi in peer_inputs:
        name = _text(pi.get("name"))
        sname = short_enterprise_name(name)
        retail_total = _int_val(pi.get("retail_total"))
        ecom_total = _int_val(pi.get("ecom_total"))
        retail_rows = [dict(x) for x in (pi.get("retail_rows") or []) if isinstance(x, Mapping)]
        ecom_rows = [dict(x) for x in (pi.get("ecom_rows") or []) if isinstance(x, Mapping)]
        dom_ch = [dict(x) for x in (pi.get("domestic_channels") or []) if isinstance(x, Mapping)]
        glo_ch = [dict(x) for x in (pi.get("global_channels") or []) if isinstance(x, Mapping)]
        glo_overview = pi["global_overview"] if isinstance(pi.get("global_overview"), Mapping) else {}
        brand_raw = pi["brand_raw"] if isinstance(pi.get("brand_raw"), Mapping) else {}
        pat = _parse_patent_stats(pi.get("patent_raw"))
        tm = _parse_trademark_profile(pi.get("trademark_raw"))

        # 1. Retail SKU cadence, GPC & verified retail brands
        retail_brand_cnt: Counter[str] = Counter()
        gpc_cnt: Counter[str] = Counter()
        norm_retail_skus: List[Dict[str, Any]] = []
        for rr in retail_rows:
            nm = _text(rr.get("commodityName") or rr.get("goodsName") or rr.get("name"))
            if nm == "-":
                continue
            br = _text(rr.get("commodityBrand"))
            if br != "-":
                retail_brand_cnt[br] += 1
            gpc = _extract_gpc_label(rr)
            if gpc != "-":
                gpc_cnt[gpc] += 1
            ld = _clean_date_str(rr.get("commodityListedDate"))
            sku_obj = {
                "enterprise": name,
                "short_name": sname,
                "name": nm,
                "brand": br,
                "gpc": gpc,
                "listed_date": ld,
                "price_num": None,
                "price_display": "-",
                "source": "零售条码商品",
                "barcode": _text(rr.get("commodityCode")),
            }
            norm_retail_skus.append(sku_obj)

        lc = extract_launch_cadence(norm_retail_skus)
        launch_year_map = {x["period"]: x["count"] for x in lc["yearly_series"]}
        for y in launch_year_map:
            all_launch_years.add(y)

        # 2. Ecommerce prices
        ecom_prices: List[float] = []
        norm_ecom_skus: List[Dict[str, Any]] = []
        for er in ecom_rows:
            nm = _text(er.get("goodsName") or er.get("productName") or er.get("name"))
            if nm == "-":
                continue
            pv = _float_val(er.get("goodsPrice") if er.get("goodsPrice") is not None else er.get("price"))
            if pv is not None and pv > 0 and pv < 1_000_000:
                ecom_prices.append(pv)
            else:
                pv = None
            raw_src = _text(er.get("goodsSource"), "电商商品")
            src_lbl = "电商标价商品" if raw_src in ("ecommerce_product", "commodity") else raw_src
            norm_ecom_skus.append({
                "enterprise": name,
                "short_name": sname,
                "name": nm,
                "brand": retail_brand_cnt.most_common(1)[0][0] if retail_brand_cnt else "-",
                "gpc": "-",
                "listed_date": "-",
                "price_num": pv,
                "price_display": f"¥{pv:,.1f}" if pv is not None else "-",
                "source": src_lbl,
                "barcode": "-",
            })
        pq = _compute_price_quartiles(ecom_prices)

        # Keep up to 20 priced ecommerce + 20 retail SKUs per peer in unified ledger
        priced_sub = [x for x in norm_ecom_skus if x["price_num"] is not None][:20]
        sku_ledger.extend(priced_sub)
        sku_ledger.extend(norm_retail_skus[: max(15, 30 - len(priced_sub))])

        # 3. Channels & Tenure (merge domestic_store + global_store; enrich duplicate shop with tenure/products!)
        seen_ch_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        peer_stores: List[Dict[str, Any]] = []
        open_dates: List[str] = []
        platforms: set[str] = set()
        max_op_years: List[float] = []

        for ch in dom_ch:
            sn = _text(ch.get("ecShopName") or ch.get("shopName"))
            pl = _text(ch.get("ecSource") or ch.get("platform"), "国内电商")
            if sn == "-":
                continue
            dk = (sn.lower(), pl.lower())
            if dk in seen_ch_map:
                continue
            ot = _clean_date_str(ch.get("ecShopFoundTime"))
            ten = _calc_tenure_years(ot)
            if ot != "-":
                open_dates.append(ot)
            if ten is not None:
                max_op_years.append(ten)
            platforms.add(pl)
            kws = ch["ecShopProducts"] if isinstance(ch.get("ecShopProducts"), list) else []
            store_obj = {
                "enterprise": name,
                "short_name": sname,
                "shop_name": sn,
                "platform": pl,
                "region_type": "国内店铺",
                "found_time": ot,
                "tenure_years": ten,
                "tenure_display": f"{ten:.1f}年" if ten is not None else "-",
                "product_or_kw_count": str(len(kws)) if kws else "-",
                "hot_products": "、".join(str(x) for x in kws[:5]) or "-",
                "url": _text(ch.get("ecShopUrl")),
            }
            seen_ch_map[dk] = store_obj
            peer_stores.append(store_obj)
            channel_ledger.append(store_obj)

        for gch in glo_ch:
            sn = _text(gch.get("eshopName") or gch.get("shopName"))
            pl = _text(gch.get("eshopPlatform") or gch.get("eshopSource"), "全渠道网店")
            if sn == "-":
                continue
            dk = (sn.lower(), pl.lower())
            ot = _clean_date_str(gch.get("eshopFoundTime"))
            op_yr = _float_val(gch.get("eshopOperateYear"))
            ten = _calc_tenure_years(ot) or (round(op_yr, 1) if op_yr and op_yr > 0 else None)
            if ot != "-":
                open_dates.append(ot)
            if ten is not None:
                max_op_years.append(ten)
            platforms.add(pl)
            kws = gch["eshopProducts"] if isinstance(gch.get("eshopProducts"), list) else []
            pcnt = _int_val(gch.get("productCount"))
            if dk in seen_ch_map:
                existing = seen_ch_map[dk]
                if existing["found_time"] == "-" and ot != "-":
                    existing["found_time"] = ot
                if existing["tenure_years"] is None and ten is not None:
                    existing["tenure_years"] = ten
                    existing["tenure_display"] = f"{ten:.1f}年"
                if existing["hot_products"] == "-" and kws:
                    existing["hot_products"] = "、".join(str(x) for x in kws[:5])
                if existing["product_or_kw_count"] == "-" and pcnt is not None:
                    existing["product_or_kw_count"] = str(pcnt)
                continue
            is_foreign = pl in ("速卖通", "亚马逊", "虾皮", "eBay", "OZON", "TradeKey", "海外直播店", "独立站")
            store_obj = {
                "enterprise": name,
                "short_name": sname,
                "shop_name": sn,
                "platform": pl,
                "region_type": "海外跨境店" if is_foreign else "国内店铺",
                "found_time": ot,
                "tenure_years": ten,
                "tenure_display": f"{ten:.1f}年" if ten is not None else "-",
                "product_or_kw_count": str(pcnt) if pcnt is not None else (str(len(kws)) if kws else "-"),
                "hot_products": "、".join(str(x) for x in kws[:5]) or "-",
                "url": _text(gch.get("eshopUrl")),
            }
            seen_ch_map[dk] = store_obj
            peer_stores.append(store_obj)
            channel_ledger.append(store_obj)

        dom_store_cnt = _int_val(glo_overview.get("domesticEshopCount")) or sum(1 for s in peer_stores if s["region_type"] == "国内店铺")
        for_store_cnt = _int_val(glo_overview.get("foreignEshopCount")) or sum(1 for s in peer_stores if s["region_type"] == "海外跨境店")
        total_store_cnt = max(len(peer_stores), dom_store_cnt + for_store_cnt)
        earliest_store = min(open_dates) if open_dates else "-"
        longest_tenure = max(max_op_years) if max_op_years else None

        # 4. Brand Portfolio (combine goods_brand + verified retail commodityBrand + global_store brands)
        gb_list = [x for x in (brand_raw.get("brandsList") or []) if isinstance(x, Mapping)] if not _is_api_error(brand_raw) else []
        gb_names = [_text(x.get("name")) for x in gb_list if _text(x.get("name")) != "-"]
        ov_brands = [str(x).strip() for x in (glo_overview.get("domesticEshopBrandList") or []) if str(x).strip() and str(x).strip() != "其他"]
        merged_brands: List[str] = []
        for b in [k for k, _ in retail_brand_cnt.most_common(8)] + gb_names + ov_brands:
            if b != "-" and b.lower() not in {x.lower() for x in merged_brands}:
                merged_brands.append(b)
        brand_source_note = (
            f"品牌库 {len(gb_names)} 个 + 零售条码实采 {len(retail_brand_cnt)} 个"
            if gb_names else f"零售条码/店铺实采 {len(merged_brands)} 个（品牌专项库未收录）"
        )

        # Patent yearly years tracking (recent 6 years)
        for y in pat["yearly_app"]:
            if int(y) >= 2020:
                all_patent_years.add(y)

        top_gpcs = [f"{g}({c})" for g, c in gpc_cnt.most_common(3)]
        recent_2y_launches = sum(v for y, v in launch_year_map.items() if y >= "2024")
        recent_2y_pct = round(recent_2y_launches / max(1, lc["dated_count"]) * 100.0, 1) if lc["dated_count"] > 0 else 0.0

        peers.append({
            "name": name,
            "short_name": sname,
            "retail_total": retail_total,
            "ecom_total": ecom_total,
            "combined_sku_total": retail_total + ecom_total if retail_total is not None and ecom_total is not None else None,
            "retail_sample_n": len(norm_retail_skus),
            "ecom_sample_n": len(norm_ecom_skus),
            "priced_sample_n": len(ecom_prices),
            "price_quartiles": pq,
            "price_median_display": f"¥{pq['median']:,.1f}" if pq else "未公开标价",
            "price_range_display": f"¥{pq['min']:,.0f}~¥{pq['max']:,.0f}" if pq else "-",
            "launch_cadence": lc,
            "launch_year_map": launch_year_map,
            "recent_2y_launches": recent_2y_launches,
            "recent_2y_pct": recent_2y_pct,
            "domestic_store_count": dom_store_cnt,
            "foreign_store_count": for_store_cnt,
            "total_store_count": total_store_cnt,
            "platform_count": len(platforms),
            "platforms_display": "、".join(sorted(platforms)[:6]) or "-",
            "earliest_store_date": earliest_store,
            "longest_tenure_years": longest_tenure,
            "longest_tenure_display": f"{longest_tenure:.1f} 年" if longest_tenure is not None else "-",
            "brand_registry_count": len(gb_names),
            "verified_brands": merged_brands[:8],
            "brands_display": "、".join(merged_brands[:5]) or "-",
            "brand_source_note": brand_source_note,
            "top_gpc_display": "、".join(top_gpcs) or "-",
            "gpc_dist": [{"category": g, "count": c} for g, c in gpc_cnt.most_common(6)],
            "patent": pat,
            "trademark": tm,
        })

    # Compute 5-Dimension Relative Radar Scores (normalized to max=100 across peers)
    def _norm_rel(vals: List[float]) -> List[int]:
        mx = max(vals) if vals else 0.0
        if mx <= 0:
            return [50 for _ in vals]
        return [max(15, min(100, round(v / mx * 100))) for v in vals]

    sku_scores = _norm_rel([math.log10(max(1, p["combined_sku_total"] or 0) + 10) for p in peers])
    chan_scores = _norm_rel([p["total_store_count"] * 2.0 + p["platform_count"] * 3.0 + (p["longest_tenure_years"] or 0.0) for p in peers])
    brand_scores = _norm_rel([math.log10(max(1, p["trademark"]["valid"]) + 10) * 18.0 + p["trademark"]["nice_classes"] * 0.5 + len(p["verified_brands"]) * 3.0 for p in peers])
    patent_scores = _norm_rel([math.log10(max(1, p["patent"]["total"]) + 10) * 20.0 + p["patent"]["invention_pct"] * 0.4 for p in peers])
    fresh_scores = _norm_rel([p["recent_2y_pct"] * 0.7 + math.log10(max(1, p["trademark"]["this_year"]) + 1) * 15.0 for p in peers])

    for idx, p in enumerate(peers):
        p["radar_scores"] = [
            sku_scores[idx] if p["combined_sku_total"] is not None else None,
            chan_scores[idx], brand_scores[idx], patent_scores[idx], fresh_scores[idx],
        ]

    shared_launch_years = sorted(all_launch_years)[-10:]
    shared_patent_years = sorted(all_patent_years)[-7:]

    subject_name = " vs ".join(p["short_name"] for p in peers) if peers else "多企业商品对标"

    # Top-level comparison metrics
    top_sku_peer = max(peers, key=lambda x: x["combined_sku_total"]) if (
        peers and all(p["combined_sku_total"] is not None for p in peers)
    ) else None
    top_chan_peer = max(peers, key=lambda x: x["total_store_count"]) if peers else None
    top_pat_peer = max(peers, key=lambda x: x["patent"]["total"]) if peers else None
    top_tm_peer = max(peers, key=lambda x: x["trademark"]["valid"]) if peers else None
    top_fresh_peer = max(peers, key=lambda x: x["recent_2y_pct"]) if peers else None

    kpis = [
        {
            "label": "对标企业数量",
            "value": f"{len(peers)} 家",
            "hint": " vs ".join(p["short_name"] for p in peers),
        },
        {
            "label": "目录披露记录数领先",
            "value": f"{top_sku_peer['short_name']} ({top_sku_peer['combined_sku_total']:,})" if top_sku_peer else "-",
            "hint": " / ".join(
                f"{p['short_name']} 零售{format_catalog_count(p['retail_total'])}+电商{format_catalog_count(p['ecom_total'])}"
                for p in peers
            ),
        },
        {
            "label": "渠道布局领先",
            "value": f"{top_chan_peer['short_name']} ({top_chan_peer['total_store_count']}店)" if top_chan_peer else "-",
            "hint": " / ".join(f"{p['short_name']} 国内{p['domestic_store_count']}·海外{p['foreign_store_count']}({p['longest_tenure_display']})" for p in peers),
        },
        {
            "label": "近期上新活跃",
            "value": f"{top_fresh_peer['short_name']} ({top_fresh_peer['recent_2y_pct']:.0f}%)" if top_fresh_peer else "-",
            "hint": " / ".join(f"{p['short_name']} 峰值{p['launch_cadence']['peak_period']}({p['launch_cadence']['peak_count']}款)" for p in peers),
        },
        {
            "label": "专利研发壁垒",
            "value": f"{top_pat_peer['short_name']} ({top_pat_peer['patent']['total']:,}件)" if top_pat_peer else "-",
            "hint": " / ".join(f"{p['short_name']} {p['patent']['total']:,}件(发明{p['patent']['invention_pct']:.0f}%)" for p in peers),
        },
        {
            "label": "有效商标",
            "value": f"{top_tm_peer['short_name']} ({top_tm_peer['trademark']['valid']:,}件)" if top_tm_peer else "-",
            "hint": " / ".join(f"{p['short_name']} 有效{p['trademark']['valid']:,}/{p['trademark']['total']:,}件" for p in peers),
        },
    ]

    # Executive Highlights (4 structured peer comparison insights)
    sku_comp_txt = "；".join(
        f"「{p['short_name']}」零售目录 {format_catalog_count(p['retail_total'])} / 电商目录 {format_catalog_count(p['ecom_total'])}"
        + (f"（电商中位价 {p['price_median_display']}，覆盖 {p['priced_sample_n']} 条标价）" if p["priced_sample_n"] else "（电商公开目录暂未标价）")
        for p in peers
    )
    cadence_comp_txt = "；".join(
        f"「{p['short_name']}」有效上架日期 {p['launch_cadence']['dated_count']}/{p['launch_cadence']['total_count']} 款"
        f"（跨度 {p['launch_cadence']['earliest_date']}~{p['launch_cadence']['latest_date']}，峰值 {p['launch_cadence']['peak_period']} 上新 {p['launch_cadence']['peak_count']} 款）"
        for p in peers
    )
    chan_comp_txt = "；".join(
        f"「{p['short_name']}」识别店铺 {p['total_store_count']} 家（国内 {p['domestic_store_count']} / 海外 {p['foreign_store_count']}，覆盖 {p['platforms_display']}，最早开店 {p['earliest_store_date']}）"
        for p in peers
    )
    ip_comp_txt = "；".join(
        f"「{p['short_name']}」专利 {p['patent']['total']:,} 件（发明占 {p['patent']['invention_pct']:.1f}%、外观 {p['patent']['appearance_design']:,} 件）、有效商标 {p['trademark']['valid']:,} 件（近一年申请 {p['trademark']['this_year']} 件）"
        for p in peers
    )

    exec_highlights = [
        {
            "tone": "navy",
            "tag": "SKU 矩阵与标价格局",
            "title": (
                f"{top_sku_peer['short_name']}的披露目录记录数居首" if top_sku_peer else "商品目录披露与样本比较"
            ),
            "body": f"{sku_comp_txt}。建议结合各自核心 GPC 类目与公开标价区间，区分垂直单品深耕与全生态多品类扩张路径。",
        },
        {
            "tone": "ok",
            "tag": "SKU 上架时间对标",
            "title": f"基于上架日期追踪新品发布波次，「{top_fresh_peer['short_name'] if top_fresh_peer else '-'}」近两年上新占比更高",
            "body": f"{cadence_comp_txt}。比较上架日期前，应确认商品条码由母公司、子公司还是其他企业备案。",
        },
        {
            "tone": "accent",
            "tag": "渠道广度与开店资历",
            "title": f"「{top_chan_peer['short_name'] if top_chan_peer else '-'}」直营与出海多平台渠道沉淀更深",
            "body": f"{chan_comp_txt}。多平台直营矩阵与长达数年的老店资历可显著降低单渠道获客波动，是品牌抗周期复购的重要底座。",
        },
        {
            "tone": "warn",
            "tag": "专利与品牌商标",
            "title": f"知产底座高度分化：发明技术壁垒 vs 外观与品类防御并重",
            "body": f"{ip_comp_txt}。建议围绕高专利密度品类评估技术溢价与专利 FTO 边界，同时核对多品牌商标尼斯分类全覆盖防线。",
        },
    ]

    # Data hygiene findings_and_actions
    hyg_dict = dict(data_hygiene or {})
    findings_and_actions: List[Dict[str, str]] = []
    raw_c = int(hyg_dict.get("raw_records") or 0)
    cln_c = int(hyg_dict.get("clean_records") or 0)
    dedup_c = int(hyg_dict.get("dedup_removed") or 0)
    anom_c = int(hyg_dict.get("anomaly_count") or 0)
    if dedup_c > 0:
        findings_and_actions.append({
            "问题类型": "多企多页明细去重",
            "发现情况": f"在各对标企业多页采集的 {raw_c} 条商品与渠道明细中，检出 {dedup_c} 条重复记录。",
            "处理方式": f"已按企业+条码/商品名称及店铺唯一键去重，保留 {cln_c} 条有效记录入账对比。",
        })
    unpriced_peers = [p["short_name"] for p in peers if p["priced_sample_n"] == 0]
    if unpriced_peers:
        findings_and_actions.append({
            "问题类型": "部分企业电商公开标价缺失",
            "发现情况": f"「{'、'.join(unpriced_peers)}」当前电商商品目录以分销/规格条目为主，未附带公开挂牌价格字段。",
            "处理方式": "已诚实标注「未公开标价」且不以 0 元充数，仅对具备真实有效标价的企业计算价格四分位。",
        })
    empty_brand_peers = [p["short_name"] for p in peers if p["brand_registry_count"] == 0]
    if empty_brand_peers:
        findings_and_actions.append({
            "问题类型": "品牌专项库覆盖补充校准",
            "发现情况": f"「{'、'.join(empty_brand_peers)}」在美业/细分品牌专项库未收录明细记录。",
            "处理方式": "已自动融合零售商品条码实采品牌与国内外店铺品牌清单完成交叉补全，并清晰披露来源口径。",
        })
    if anom_c > 0:
        findings_and_actions.append({
            "问题类型": "异常标价隔离",
            "发现情况": f"检出 {anom_c} 处零价或极端异常标价记录。",
            "处理方式": "已在计算均价与分位前剔除异常占位价，避免扭曲价格带对比。",
        })
    if not findings_and_actions:
        findings_and_actions.append({
            "问题类型": "多企数据一致性核查通过",
            "发现情况": f"已完成 {len(peers)} 家对标企业共 {cln_c or raw_c} 条商品、渠道与知产数据的统一口径核查。",
            "处理方式": "全部有效记录已直接纳入横向矩阵与可视化图表。",
        })
    hyg_dict["findings_and_actions"] = findings_and_actions
    if not hyg_dict.get("summary_text"):
        hyg_dict["summary_text"] = f"核查 {len(peers)} 家企业商品与渠道原始明细 {raw_c} 条，有效可用 {cln_c} 条，去重 {dedup_c} 条，异常标价标注 {anom_c} 处。"

    # Formal 3-part caliber
    data_scope = (
        f"分析对象为 {len(peers)} 家对标企业（{'、'.join(p['name'] for p in peers)}）；"
        f"统一采集各主体多页零售条码商品（单页严格≤10条，含上架日期与 GPC 分类）、电商商品标价快照、国内外电商渠道店铺与开店时间、品牌矩阵及全量公开专利与商标概况。"
    )
    reference_basis = (
        "公开商品条码零售目录（含上架日期与 GPC 国际商品分类）、电商平台商品明细与标价快照、国内外电商店铺渠道及开店资历记录，"
        "以及国家知识产权局公开专利结构与商标注册状态统计数据。"
    )
    position_samples = [
        f"{label}取得第 {'、'.join(map(str, info['sampled_pages']))} 页"
        for label, info in pagination.items()
        if info.get("collection_mode") == "stratified_page_position" and info.get("sampled_pages")
    ]
    page_scope = (
        "按来源返回顺序分段取页（" + "，".join(position_samples) + "）。上新节奏、类目和价格统计以本次样本为限。"
        if position_samples else
        "企业零售商品明细单页最多 10 条。上新日期与主力类目以本次采集的靠前记录为限。"
    )
    attention_points = [
        "单主体工商口径边界：本对比严格按输入的单个法定企业名称匹配数据；大型科技集团往往通过多家全资子公司或生态链企业分别备案商品条码、运营天猫/京东旗舰店及持有商标专利，对比结果仅代表所选单体法人资产。",
        "分页采样与上新日期边界：" + page_scope,
        "零售和电商目录总量采用来源披露的行数。独立货号与跨目录重合情况有待核验。",
        "价格与品牌口径透明：电商标价仅基于已公开正数标价样本统计，未披露标价主体不以零值替代；品牌汇总同时标注专项品牌库与条码/店铺实采来源。",
        "雷达图相对归一化说明：五维综合对比雷达图按参与对标企业间的相对最大值映射至 100 分，仅反映组内相对强弱，不等同行业绝对评级。",
    ]
    attention_points.extend(note for label, info in pagination.items() if (note := goods_pagination_note(label, info)))
    caliber_formal = {
        "data_scope": data_scope,
        "reference_basis": reference_basis,
        "attention_points": attention_points,
        "attention_text": " ".join(f"{i}. {pt}" for i, pt in enumerate(attention_points, start=1)),
    }

    return {
        "subject_name": subject_name,
        "peer_names": [p["name"] for p in peers],
        "peers": peers,
        "kpis": kpis,
        "executive_highlights": exec_highlights,
        "shared_launch_years": shared_launch_years,
        "shared_patent_years": shared_patent_years,
        "channel_ledger": channel_ledger,
        "sku_ledger": sku_ledger,
        "caliber_formal": caliber_formal,
        "data_hygiene": hyg_dict,
        "dry_run": dry_run,
    }


def _assemble_compare_payload(
    *,
    model: Dict[str, Any],
    pagination: Dict[str, Any],
    dry_run: bool,
) -> Dict[str, Any]:
    gen_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    sname = model["subject_name"]
    cf = model["caliber_formal"]
    hl = model["executive_highlights"]
    peers = model["peers"]
    products_used = [
        {"name": "企业零售与电商商品明细", "product_id": "66c33eff3c0917a9a02feb9d"},
        {"name": "国内外电商店铺渠道分析", "product_id": "672b3125338beb3ec2f5dc43"},
        {"name": "商品品牌明细分析", "product_id": "66c702b725f04ab44cd24d5e"},
        {"name": "企业专利结构与年度趋势", "product_id": "66d5b7df537c3f61d646c230"},
        {"name": "企业商标注册概况", "product_id": "671357d127ab3417e1f3f21b"},
    ]
    pop = sum(1 for k in ("peers", "shared_launch_years", "channel_ledger", "sku_ledger", "shared_patent_years") if model.get(k))
    quality_report = {
        "total_sections": 5,
        "populated_sections": pop,
        "empty_sections": 5 - pop,
        "coverage_pct": round(pop / 5 * 100),
    }
    abstract = (
        f"本报告对「{sname}」（共 {len(peers)} 家企业）开展商品 SKU 矩阵、上架发布波次、国内外渠道开店资历、品牌组合及专利与商标对比。"
        + "；".join(
            f"{p['short_name']} 零售目录 {format_catalog_count(p['retail_total'])}/电商目录 {format_catalog_count(p['ecom_total'])}、渠道 {p['total_store_count']} 店、专利 {p['patent']['total']:,} 件、有效商标 {p['trademark']['valid']:,} 件"
            for p in peers
        )
        + "。"
    )
    return {
        "schema_version": "v2",
        "report_type": REPORT_TYPE,
        "title": f"{sname} · 多企业商品与知识产权对比报告",
        "banner": REPORT_BANNER,
        "subject": {
            "mode": "compare",
            "enterprise": sname,
            "peers": model["peer_names"],
            "matchKeyword": sname,
            "keywordType": "compare",
            "match_raw": ",".join(model["peer_names"]),
            "resolved": True,
            "resolve_reason": "多企业商品矩阵与品牌商标与专利横向对标",
        },
        "abstract": abstract,
        "summary": abstract,
        "executive_highlights": hl,
        "executive_summary": [f"【{c['tag']}】{c['title']}；{c['body']}" for c in hl],
        "metrics": list(model["kpis"]),
        "caliber": {
            "match_target": sname,
            "match_type": "多企业精准名称直查与商品/渠道/品牌/知产六维横向对标",
            "data_scope": cf["data_scope"],
            "reference_basis": cf["reference_basis"],
            "products": [p["name"] for p in products_used],
            "limit": cf["attention_text"],
        },
        "core_analysis": {
            "scenario_mode": "compare",
            "peer_compare": model,
        },
        "representative_records": model["sku_ledger"][:20],
        "insights": [
            {"feature": c["tag"], "evidence": c["title"], "interpretation": c["body"]}
            for c in hl
        ],
        "data_source": {
            "mcp_server": "goods-mcp-server",
            "scenario_mode": "compare",
            "products": products_used,
            "generated_at": gen_at,
            "dry_run": dry_run,
            "pagination": pagination,
            "data_hygiene": model["data_hygiene"],
            "quality_report": quality_report,
            "enabled_modules": {"mode": "compare", "deep_probe_enabled": True},
        },
    }


def product_page_limits(peers: Sequence[str], entries: Sequence[str]) -> Dict[Tuple[str, str], int]:
    limits: Dict[Tuple[str, str], int] = {}
    for entry in entries:
        match = re.fullmatch(r"(.+):(retail|ecommerce)=([1-9][0-9]{0,2})", entry.strip())
        if not match:
            raise ValueError("--compare-product-pages 格式为 企业:retail=页数 或 企业:ecommerce=页数")
        name, kind, value = match.groups()
        if peers[:5].count(name) != 1 or (name, kind) in limits or int(value) > 300:
            raise ValueError("--compare-product-pages 须指定唯一的对标企业和商品类别，页数为 1 至 300")
        limits[name, kind] = int(value)
    return limits


@paid_call_scope
def collect_compare_payload(
    enterprises: Sequence[str],
    *,
    keyword_type: str = "name",
    max_pages: int = 6,
    page_size: Optional[int] = None,
    product_pages: Sequence[str] = (),
    retail_tail: bool = False,
) -> Dict[str, Any]:
    """Collect real live single-MCP data for multi-peer goods & IP moat comparison."""
    peers = [e.strip() for e in enterprises if str(e or "").strip()]
    if len(peers) < 2:
        raise ValueError("--compare 至少需要 2 家企业（用英文或中文逗号分隔）")
    peers = peers[:5]
    mp = max(1, int(max_pages or 6))
    ecom_mp = min(mp, 4)
    ecom_size = clamp_enterprise_products_page_size(page_size, product_type="ecommerce")
    limits = product_page_limits(peers, product_pages)

    peer_inputs: List[Dict[str, Any]] = []
    hygiene_audits: List[Dict[str, Any]] = []
    pagination: Dict[str, Any] = {}

    for ent in peers:
        sn = short_enterprise_name(ent)

        # 1. Retail products (strictly clamped pageSize <= 10!)
        ret_raw = collect_pages_tolerant(
            _safe_call,
            T_ENTERPRISE_PRODUCTS,
            {"matchKeyword": ent, "productType": "retail", "keywordType": keyword_type, "pageSize": 10},
            max_pages=limits.get((ent, "retail"), mp),
            page_size=10,
            stratify=True,
            retail_tail=retail_tail,
        )
        if isinstance(ret_raw.get("_pagination"), dict):
            pagination[f"{sn}·零售商品"] = ret_raw["_pagination"]
        ret_clean, ret_aud = clean_goods_payload(
            ret_raw, dataset=f"{sn}零售商品", key_fields=("commodityCode", "commodityName"), listing_identity="retail",
        )
        hygiene_audits.append(ret_aud)

        # 2. Ecommerce products have a different page-size limit.
        ecom_raw = collect_pages_tolerant(
            _safe_call,
            T_ENTERPRISE_PRODUCTS,
            {"matchKeyword": ent, "productType": "ecommerce", "keywordType": keyword_type, "pageSize": ecom_size},
            max_pages=limits.get((ent, "ecommerce"), ecom_mp),
            page_size=ecom_size,
            stratify=True,
        )
        if isinstance(ecom_raw.get("_pagination"), dict):
            pagination[f"{sn}·电商商品"] = ecom_raw["_pagination"]
        ecom_clean, ecom_aud = clean_goods_payload(
            ecom_raw, dataset=f"{sn}电商商品", key_fields=("goodsName", "name"),
            price_fields=("goodsPrice", "price"), listing_identity="ecommerce",
        )
        hygiene_audits.append(ecom_aud)

        # 3. Channels: domestic_store + global_store
        dom_raw = collect_pages_tolerant(
            _safe_call,
            T_CHANNEL,
            {"matchKeyword": ent, "source": "domestic_store", "keywordType": keyword_type, "pageSize": 20},
            max_pages=2,
            page_size=20,
            allow_total_jitter=True,
        )
        dom_clean, dom_aud = clean_goods_payload(
            dom_raw, dataset=f"{sn}国内渠道", key_fields=("ecShopName", "ecSource")
        )
        if dom_aud.get("raw_count", 0) > 0:
            hygiene_audits.append(dom_aud)

        glo_raw = _safe_call(T_CHANNEL, {
            "matchKeyword": ent, "source": "global_store", "keywordType": keyword_type, "pageIndex": 1, "pageSize": 20,
        })
        glo_rows = _extract_rows(glo_raw)
        glo_overview = glo_raw.get("overview") if isinstance(glo_raw, Mapping) and isinstance(glo_raw.get("overview"), Mapping) else {}

        # 4. Brand detail
        brand_raw = _safe_call(T_BRAND, {"matchKeyword": ent, "view": "brand_detail", "keywordType": keyword_type})

        # 5. Patent stats & Trademark profile (native tools on goods-mcp-server!)
        patent_raw = _safe_call(T_PATENT_STATS, {"matchKeyword": ent, "keywordType": keyword_type})
        trademark_raw = _safe_call(T_TRADEMARK_PROFILE, {"matchKeyword": ent, "keywordType": keyword_type})

        peer_inputs.append({
            "name": ent,
            "retail_total": ret_raw["_pagination"]["upstream_total"],
            "ecom_total": ecom_raw["_pagination"]["upstream_total"],
            "retail_rows": _extract_rows(ret_clean),
            "ecom_rows": _extract_rows(ecom_clean),
            "domestic_channels": _extract_rows(dom_clean),
            "global_channels": glo_rows,
            "global_overview": glo_overview,
            "brand_raw": brand_raw if isinstance(brand_raw, Mapping) else {},
            "patent_raw": patent_raw if isinstance(patent_raw, Mapping) else {},
            "trademark_raw": trademark_raw if isinstance(trademark_raw, Mapping) else {},
        })

    model = build_compare_model(
        peer_inputs,
        data_hygiene=summarize_hygiene(hygiene_audits),
        pagination=pagination,
        dry_run=False,
    )
    return _assemble_compare_payload(model=model, pagination=pagination, dry_run=False)


def build_compare_dry_run_payload(enterprises: Sequence[str]) -> Dict[str, Any]:
    names = [e.strip() for e in enterprises if str(e or "").strip()]
    if len(names) < 2:
        names = ["示例智能电源科技有限公司", "示例消费电子科技有限公司"]
    p1, p2 = names[0], names[1]
    peer_inputs = [
        {
            "name": p1,
            "retail_total": 740,
            "ecom_total": 1920,
            "retail_rows": [
                {"commodityName": "示例 165W 双向快充移动电源", "commodityBrand": "BrandA", "commodityCode": "0690001001", "commodityListedDate": "2025-04-11", "commodityGPCPathList": [{"GPCThirdClassName": "电池和充电器", "GPCFourthClassName": "电池"}]},
                {"commodityName": "示例 45W 氮化镓双口快充头", "commodityBrand": "BrandA", "commodityCode": "0690001002", "commodityListedDate": "2025-03-21", "commodityGPCPathList": [{"GPCThirdClassName": "电池和充电器", "GPCFourthClassName": "充电器"}]},
                {"commodityName": "示例 磁吸无线降噪耳机 Pro", "commodityBrand": "BrandA-Audio", "commodityCode": "0690001003", "commodityListedDate": "2024-09-15", "commodityGPCPathList": [{"GPCThirdClassName": "音频设备", "GPCFourthClassName": "耳机"}]},
            ],
            "ecom_rows": [
                {"goodsName": "示例 35W 双口快充头", "goodsPrice": "109.0元", "goodsSource": "ecommerce_product"},
                {"goodsName": "示例 165W 25000mAh 充电宝", "goodsPrice": "299.0元", "goodsSource": "ecommerce_product"},
                {"goodsName": "示例 20W 联名数据线套装", "goodsPrice": "188.0元", "goodsSource": "ecommerce_product"},
            ],
            "domestic_channels": [
                {"ecShopName": f"{short_enterprise_name(p1)}天猫旗舰店", "ecSource": "天猫", "ecShopFoundTime": "2015-08-04", "ecShopProducts": ["移动电源", "充电器", "数据线"], "ecShopUrl": "https://tmall.example/a"},
                {"ecShopName": f"{short_enterprise_name(p1)}京东旗舰店", "ecSource": "京东", "ecShopFoundTime": "2020-04-01", "ecShopProducts": ["快充头", "扩展坞"], "ecShopUrl": "https://jd.example/a"},
            ],
            "global_channels": [
                {"eshopName": f"{short_enterprise_name(p1)} Official Store", "eshopPlatform": "速卖通", "eshopFoundTime": "2015-02-15", "productCount": 72, "eshopProducts": ["Power Banks", "Chargers"], "eshopUrl": "https://aliexpress.example/a"},
            ],
            "global_overview": {"domesticEshopCount": 6, "foreignEshopCount": 4, "domesticEshopBrandList": ["BrandA", "BrandA-Audio"]},
            "brand_raw": {"error": "查询数据为空"},
            "patent_raw": {
                "patentTypeStat": {"inventionAppPatentCount": 1020, "inventionLicPatentCount": 270, "utilityModelPatentCount": 1450, "appearanceDesignPatentCount": 750},
                "patentDivAppLegalStat": [{"patentDivAppLegal": "授权", "patentCount": 2250}],
                "patentTypeAppTimeStat": [
                    {"year": "2022", "inventionAppPatentCount": 180, "utilityModelPatentCount": 210, "appearanceDesignPatentCount": 110},
                    {"year": "2023", "inventionAppPatentCount": 210, "utilityModelPatentCount": 260, "appearanceDesignPatentCount": 120},
                    {"year": "2024", "inventionAppPatentCount": 206, "utilityModelPatentCount": 278, "appearanceDesignPatentCount": 92},
                    {"year": "2025", "inventionAppPatentCount": 160, "utilityModelPatentCount": 206, "appearanceDesignPatentCount": 129},
                ],
            },
            "trademark_raw": {"tmCount": 990, "tmValidNumber": 640, "tmInvalidNumber": 350, "tmNumberThisYear": 95, "tmTypeList": [f"{i}-类别" for i in range(1, 46)]},
        },
        {
            "name": p2,
            "retail_total": 1830,
            "ecom_total": 1170,
            "retail_rows": [
                {"commodityName": "示例 智能空气净化器 Pro", "commodityBrand": "BrandB", "commodityCode": "0690002001", "commodityListedDate": "2023-06-18", "commodityGPCPathList": [{"GPCThirdClassName": "家用电器", "GPCFourthClassName": "空气净化器"}]},
                {"commodityName": "示例 75英寸 4K 智能电视", "commodityBrand": "BrandB", "commodityCode": "0690002002", "commodityListedDate": "2022-11-10", "commodityGPCPathList": [{"GPCThirdClassName": "视听设备", "GPCFourthClassName": "电视机"}]},
                {"commodityName": "示例 生态链便携充电宝", "commodityBrand": "BrandB-Eco", "commodityCode": "0690002003", "commodityListedDate": "2024-03-08", "commodityGPCPathList": [{"GPCThirdClassName": "电池和充电器", "GPCFourthClassName": "电池"}]},
            ],
            "ecom_rows": [
                {"goodsName": "示例 空气净化器分销版", "goodsSource": "commodity"},
            ],
            "domestic_channels": [
                {"ecShopName": f"{short_enterprise_name(p2)}官方旗舰店", "ecSource": "天猫", "ecShopFoundTime": "2021-06-01", "ecShopProducts": ["智能家电", "移动终端"], "ecShopUrl": "https://tmall.example/b"},
            ],
            "global_channels": [],
            "global_overview": {"domesticEshopCount": 1, "foreignEshopCount": 0, "domesticEshopBrandList": ["BrandB"]},
            "brand_raw": {"brandsCount": 3, "brandsList": [{"name": "BrandB", "productCount": 18}, {"name": "BrandB-Eco", "productCount": 6}]},
            "patent_raw": {
                "patentTypeStat": {"inventionAppPatentCount": 5600, "inventionLicPatentCount": 3200, "utilityModelPatentCount": 360, "appearanceDesignPatentCount": 220},
                "patentDivAppLegalStat": [{"patentDivAppLegal": "授权", "patentCount": 5340}],
                "patentTypeAppTimeStat": [
                    {"year": "2022", "inventionAppPatentCount": 680, "utilityModelPatentCount": 40, "appearanceDesignPatentCount": 25},
                    {"year": "2023", "inventionAppPatentCount": 720, "utilityModelPatentCount": 45, "appearanceDesignPatentCount": 30},
                    {"year": "2024", "inventionAppPatentCount": 650, "utilityModelPatentCount": 38, "appearanceDesignPatentCount": 22},
                    {"year": "2025", "inventionAppPatentCount": 540, "utilityModelPatentCount": 32, "appearanceDesignPatentCount": 18},
                ],
            },
            "trademark_raw": {"tmCount": 19600, "tmValidNumber": 16300, "tmInvalidNumber": 3300, "tmNumberThisYear": 380, "tmTypeList": [f"{i}-类别" for i in range(1, 46)]},
        },
    ]
    pagination = {
        f"{short_enterprise_name(p1)}·零售商品": {"page_size": 10, "max_pages": 6, "upstream_total": 740, "pages_fetched": 1, "rows_scanned": 3, "source_exhausted": False, "stop_reason": "dry_run"},
        f"{short_enterprise_name(p2)}·零售商品": {"page_size": 10, "max_pages": 6, "upstream_total": 1830, "pages_fetched": 1, "rows_scanned": 3, "source_exhausted": False, "stop_reason": "dry_run"},
    }
    model = build_compare_model(
        peer_inputs,
        data_hygiene={"raw_records": 10, "clean_records": 10, "dedup_removed": 0, "anomaly_count": 0, "summary_text": "演练样例 10 条商品与渠道明细核查通过。"},
        pagination=pagination,
        dry_run=True,
    )
    return _assemble_compare_payload(model=model, pagination=pagination, dry_run=True)
