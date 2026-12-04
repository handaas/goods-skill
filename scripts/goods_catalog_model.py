#!/usr/bin/env python3
"""Domain data model for goods-skill deliverables (4-Sheet SKU Workbook & Selection Board HTML)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping


def _num(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _text(val: Any, default: str = "-") -> str:
    if val is None:
        return default
    t = " ".join(str(val).split())
    return t if t else default


def build_goods_catalog_model(payload: Mapping[str, Any], *, dry_run: bool = False) -> Dict[str, Any]:
    """Build normalized SKU catalog, brand matrix, price band, and channel model."""
    subject = dict(payload.get("subject") or {})
    core = dict(payload.get("core_analysis") or {})
    ds = dict(payload.get("data_source") or {})

    subject_name = _text(subject.get("enterprise") or subject.get("match_raw"), "目标企业")
    profile = dict(core.get("product_profile") or {}) if isinstance(core.get("product_profile"), Mapping) else {}
    brands = [dict(r) for r in (core.get("brand_analysis") or []) if isinstance(r, Mapping)]
    channels = [dict(r) for r in (core.get("channel_analysis") or []) if isinstance(r, Mapping)]
    skus = [dict(r) for r in (core.get("search_records") or []) if isinstance(r, Mapping)]
    metrics = [dict(r) for r in (payload.get("metrics") or []) if isinstance(r, Mapping)]
    insights = [dict(r) for r in (payload.get("insights") or []) if isinstance(r, Mapping)]
    brand_status = _text(core.get("brand_evidence_status"), "unknown")

    # Compute sample price histogram strictly from returned SKU rows
    bands = [
        ("<20元", 0, 20),
        ("20~50元", 20, 50),
        ("50~100元", 50, 100),
        ("100~300元", 100, 300),
        ("300元及以上", 300, float("inf")),
    ]
    band_counts = {label: 0 for label, _, _ in bands}
    parsed_prices: List[float] = []
    sku_rows: List[Dict[str, Any]] = []
    source_counts: Dict[str, int] = {}

    for r in skus:
        p_raw = _text(r.get("价格"))
        p_num = _num(p_raw)
        if p_num is not None and p_num >= 0:
            parsed_prices.append(p_num)
            for label, lo, hi in bands:
                if lo <= p_num < hi:
                    band_counts[label] += 1
                    break
        src = _text(r.get("来源") or r.get("平台/来源"), "未标注来源")
        source_counts[src] = source_counts.get(src, 0) + 1
        sku_rows.append({
            "name": _text(r.get("商品名称")),
            "price_display": p_raw,
            "price_num": p_num,
            "source": src,
            "spec_or_shop": _text(r.get("店铺名称") or r.get("品牌") or r.get("规格")),
        })

    price_bands = [{"band": label, "count": band_counts[label]} for label, _, _ in bands if band_counts[label] > 0]

    # Platform distribution across channel rows
    plat_counts: Dict[str, int] = {}
    channel_rows: List[Dict[str, Any]] = []
    for c in channels:
        plat = _text(c.get("平台"), "其他平台")
        plat_counts[plat] = plat_counts.get(plat, 0) + 1
        kw_cnt = _num(c.get("在售关键词数"))
        channel_rows.append({
            "shop_name": _text(c.get("店铺名称")),
            "platform": plat,
            "open_time": _text(c.get("开店时间")),
            "url": _text(c.get("店铺链接")),
            "keywords_count": int(kw_cnt) if kw_cnt is not None else c.get("在售关键词数") or "-",
        })
    platform_dist = sorted(
        [{"platform": k, "count": v} for k, v in plat_counts.items()],
        key=lambda x: x["count"],
        reverse=True,
    )

    brand_rows: List[Dict[str, Any]] = []
    for b in brands:
        cnt = _num(b.get("商品数") or b.get("count"))
        brand_rows.append({
            "brand": _text(b.get("品牌名称")),
            "count": int(cnt) if cnt is not None else 0,
            "count_display": _text(b.get("商品数") or b.get("count")),
            "main_products": _text(b.get("主营产品") or b.get("产品概况")),
        })

    total_sku_display = (
        _text(profile.get("电商商品总数") or profile.get("商品总数"))
        if (profile.get("电商商品总数") or profile.get("商品总数")) not in (None, "", "-")
        else _text(next((m.get("value") for m in metrics if m.get("label") in ("电商商品数", "商品检索结果")), str(len(sku_rows))))
    )
    sample_avg_display = (
        _text(profile.get("样本均价"))
        if profile.get("样本均价") not in (None, "", "-")
        else (f"¥{sum(parsed_prices)/len(parsed_prices):.1f}" if parsed_prices else "-")
    )
    sample_range_display = (
        _text(profile.get("样本价格区间"))
        if profile.get("样本价格区间") not in (None, "", "-")
        else (f"¥{min(parsed_prices):.2f}~{max(parsed_prices):.2f}" if parsed_prices else "-")
    )

    disclosures: List[str] = []
    if brand_status != "verified_subject_relation":
        disclosures.append(f"品牌主体归属状态：{brand_status}（未逐条确认归属前不作为自有品牌结论）。")
    for ud in ds.get("unsupported_dimensions") or []:
        disclosures.append(str(ud))
    pag = ds.get("pagination") or {}
    if isinstance(pag, Mapping):
        for name_k, pinfo in pag.items():
            if isinstance(pinfo, Mapping) and pinfo.get("truncated"):
                disclosures.append(
                    f"分页边界【{name_k}】：总计 {pinfo.get('total', '-')} 条，本次采集 {pinfo.get('fetched', '-')} 条（未全量拉取）。"
                )
    if dry_run or ds.get("dry_run"):
        disclosures.append("当前基于样例骨架数据生成，用于校验台账与选品看板结构；真实数据需运行非 dry-run 查询。")

    kpis = [
        {"label": "标称电商商品数", "value": total_sku_display, "hint": "当前响应商品画像/分页样本标称总数"},
        {"label": "本页SKU样本数", "value": str(len(sku_rows)), "hint": "已落盘商品明细条数"},
        {"label": "品牌识别数", "value": str(len(brand_rows)), "hint": f"归属核验状态：{brand_status}"},
        {"label": "覆盖店铺渠道数", "value": str(len(channel_rows)), "hint": f"涉及平台 {len(platform_dist)} 个"},
        {"label": "样本均价", "value": sample_avg_display, "hint": f"区间：{sample_range_display}（仅限返回样本）"},
    ]

    return {
        "subject_name": subject_name,
        "generated_at": _text(ds.get("generated_at")),
        "dry_run": bool(dry_run or ds.get("dry_run")),
        "brand_evidence_status": brand_status,
        "kpis": kpis,
        "profile_kv": [{"label": k, "value": _text(v)} for k, v in profile.items()],
        "brands": brand_rows,
        "channels": channel_rows,
        "skus": sku_rows,
        "price_bands": price_bands,
        "platform_dist": platform_dist,
        "source_dist": [{"source": k, "count": v} for k, v in sorted(source_counts.items(), key=lambda kv: kv[1], reverse=True)],
        "metrics": metrics,
        "insights": insights,
        "disclosures": disclosures,
    }
