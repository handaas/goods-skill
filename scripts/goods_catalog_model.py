#!/usr/bin/env python3
"""Domain data model for goods-skill deliverables (SKU Workbook & Selection Board HTML)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional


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


def _percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def _compute_price_quartiles(prices: List[float]) -> Dict[str, Any]:
    clean = sorted(float(p) for p in prices if isinstance(p, (int, float)) and float(p) > 0)
    if not clean:
        return {}
    n = len(clean)
    p25 = _percentile(clean, 0.25)
    median = _percentile(clean, 0.50)
    p75 = _percentile(clean, 0.75)
    mean = sum(clean) / n
    return {
        "n": n,
        "min": round(clean[0], 2),
        "p25": round(p25, 2),
        "median": round(median, 2),
        "p75": round(p75, 2),
        "mean": round(mean, 2),
        "max": round(clean[-1], 2),
        "iqr": round(p75 - p25, 2),
        "mean_median_ratio": round(mean / median, 2) if median > 0 else 1.0,
    }


def _adaptive_price_bands(prices: List[float]) -> List[Dict[str, Any]]:
    if not prices:
        return []
    hi_max = max(prices)
    med = _percentile(sorted(prices), 0.50)
    if hi_max >= 1500 or med >= 300:
        bands = [
            ("<100元", 0.0, 100.0),
            ("100~300元", 100.0, 300.0),
            ("300~1000元", 300.0, 1000.0),
            ("1000~3000元", 1000.0, 3000.0),
            ("3000元及以上", 3000.0, float("inf")),
        ]
    else:
        bands = [
            ("<20元", 0.0, 20.0),
            ("20~50元", 20.0, 50.0),
            ("50~100元", 50.0, 100.0),
            ("100~300元", 100.0, 300.0),
            ("300元及以上", 300.0, float("inf")),
        ]
    counts = {label: 0 for label, _, _ in bands}
    for p in prices:
        for label, lo, hi in bands:
            if lo <= p < hi:
                counts[label] += 1
                break
    return [
        {"band": label, "count": counts[label], "share_pct": f"{counts[label] / len(prices) * 100:.1f}%"}
        for label, _, _ in bands
        if counts[label] > 0
    ]


def _clean_date(val: Any) -> str:
    s = _text(val, "")
    if not s or s in ("-", "--", "暂无", "未知", "null", "None"):
        return "-"
    m = re.search(r"((?:19|20)\d{2})[-/.年](\d{1,2})(?:[-/.月](\d{1,2}))?", s)
    if not m:
        m_yr = re.search(r"\b((?:19|20)\d{2})\b", s)
        return m_yr.group(1) if m_yr else "-"
    yr, mo, dy = int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None
    if not (1 <= mo <= 12):
        return "-"
    if dy is not None and 1 <= dy <= 31:
        return f"{yr:04d}-{mo:02d}-{dy:02d}"
    return f"{yr:04d}-{mo:02d}"


def extract_launch_cadence(rows: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """Build SKU launch cadence metrics from listed_date / commodityListedDate."""
    monthly: Dict[str, int] = {}
    yearly: Dict[str, int] = {}
    dates: List[str] = []
    for r in rows:
        d = _clean_date(r.get("listed_date") or r.get("上架日期") or r.get("commodityListedDate"))
        if d == "-":
            continue
        dates.append(d)
        yr = d[:4]
        yearly[yr] = yearly.get(yr, 0) + 1
        if len(d) >= 7:
            ym = d[:7]
            monthly[ym] = monthly.get(ym, 0) + 1
    if not dates:
        return {
            "dated_count": 0,
            "total_count": len(rows),
            "coverage_pct": 0.0,
            "earliest_date": "-",
            "latest_date": "-",
            "peak_period": "-",
            "peak_count": 0,
            "granularity": "none",
            "series": [],
            "monthly_series": [],
            "yearly_series": [],
        }
    dates.sort()
    monthly_series = [{"period": k, "count": v} for k, v in sorted(monthly.items())]
    yearly_series = [{"period": k, "count": v} for k, v in sorted(yearly.items())]
    # Choose monthly if <= 14 distinct months and >= 2 months, else yearly if >= 2 years, else monthly
    if 2 <= len(monthly_series) <= 14:
        use_gran = "month"
        use_series = monthly_series
    elif len(yearly_series) >= 2:
        use_gran = "year"
        use_series = yearly_series
    else:
        use_gran = "month" if monthly_series else "year"
        use_series = monthly_series if monthly_series else yearly_series
    peak = max(use_series, key=lambda x: (x["count"], x["period"]))
    return {
        "dated_count": len(dates),
        "total_count": len(rows),
        "coverage_pct": round(len(dates) / max(1, len(rows)) * 100.0, 1),
        "earliest_date": dates[0],
        "latest_date": dates[-1],
        "peak_period": peak["period"],
        "peak_count": peak["count"],
        "granularity": use_gran,
        "series": use_series[-12:],
        "monthly_series": monthly_series[-18:],
        "yearly_series": yearly_series,
    }


def build_goods_catalog_model(payload: Mapping[str, Any], *, dry_run: bool = False) -> Dict[str, Any]:
    """Build normalized SKU catalog, price-band quartiles, brand share, and platform channel model."""
    subject = dict(payload.get("subject") or {})
    core = dict(payload.get("core_analysis") or {})
    ds = dict(payload.get("data_source") or {})
    mode = str(subject.get("mode") or "enterprise")
    is_market = mode == "market_category"

    subject_name = _text(subject.get("enterprise") or subject.get("keywords") or subject.get("match_raw"), "市场品类选品" if is_market else "目标企业")
    profile = dict(core.get("product_profile") or {}) if isinstance(core.get("product_profile"), Mapping) else {}
    brands = [dict(r) for r in (core.get("brand_analysis") or []) if isinstance(r, Mapping)]
    channels = [dict(r) for r in (core.get("channel_analysis") or []) if isinstance(r, Mapping)]
    skus = [dict(r) for r in (core.get("search_records") or []) if isinstance(r, Mapping)]
    metrics = [dict(r) for r in (payload.get("metrics") or []) if isinstance(r, Mapping)]
    insights = [dict(r) for r in (payload.get("insights") or []) if isinstance(r, Mapping)]
    brand_status = _text(core.get("brand_evidence_status"), "market_catalog" if is_market else "unknown")

    parsed_prices: List[float] = []
    sku_rows: List[Dict[str, Any]] = []
    source_counts: Dict[str, int] = {}
    gpc_counts: Dict[str, int] = {}

    for r in skus:
        p_raw = _text(r.get("价格"))
        p_num = _num(p_raw)
        if p_num is not None and p_num > 0:
            parsed_prices.append(p_num)
        src = _text(r.get("来源") or r.get("平台/来源"), "未标注来源")
        source_counts[src] = source_counts.get(src, 0) + 1
        gpc = _text(r.get("品类/GPC") or r.get("规格"))
        if gpc != "-":
            gpc_counts[gpc] = gpc_counts.get(gpc, 0) + 1
        sku_rows.append({
            "name": _text(r.get("商品名称")),
            "brand": _text(r.get("品牌")),
            "enterprise": _text(r.get("所属企业") or r.get("生产/关联企业")),
            "price_display": p_raw,
            "price_num": p_num if (p_num is not None and p_num > 0) else None,
            "source": src,
            "gpc_category": gpc,
            "listed_date": _clean_date(r.get("上架日期") or r.get("条码/上架") or r.get("commodityListedDate")),
            "barcode": _text(r.get("商品条码")),
            "spec_or_shop": _text(r.get("店铺名称") or r.get("品牌") or r.get("品类/GPC") or r.get("规格")),
        })

    price_quartiles = _compute_price_quartiles(parsed_prices)
    price_bands = _adaptive_price_bands(parsed_prices)
    launch_cadence = extract_launch_cadence(sku_rows)

    # Platform distribution across channel rows
    plat_counts: Dict[str, int] = {}
    channel_rows: List[Dict[str, Any]] = []
    for c in channels:
        plat = _text(c.get("平台"), "其他平台")
        plat_counts[plat] = plat_counts.get(plat, 0) + 1
        kw_cnt = _num(c.get("在售关键词数") or c.get("商品数"))
        channel_rows.append({
            "shop_name": _text(c.get("店铺名称")),
            "platform": plat,
            "open_time": _text(c.get("开店时间") or c.get("站点")),
            "url": _text(c.get("店铺链接") or c.get("关联主体")),
            "keywords_count": int(kw_cnt) if kw_cnt is not None else _text(c.get("在售关键词数") or c.get("商品数")),
        })
    tot_ch = sum(plat_counts.values())
    platform_dist = sorted(
        [
            {
                "platform": k,
                "count": v,
                "share_pct": f"{v / tot_ch * 100:.1f}%" if tot_ch else "-",
            }
            for k, v in plat_counts.items()
        ],
        key=lambda x: x["count"],
        reverse=True,
    )

    brand_rows: List[Dict[str, Any]] = []
    tot_brand_sku = sum(int(_num(b.get("商品数") or b.get("count")) or 0) for b in brands)
    for b in brands:
        cnt = int(_num(b.get("商品数") or b.get("count")) or 0)
        share_txt = _text(b.get("样本占比"))
        if share_txt == "-" and tot_brand_sku > 0:
            share_txt = f"{cnt / tot_brand_sku * 100:.1f}%"
        brand_rows.append({
            "brand": _text(b.get("品牌名称")),
            "count": cnt,
            "count_display": _text(b.get("商品数") or b.get("count")),
            "share_pct": share_txt,
            "enterprise": _text(b.get("关联企业")),
            "main_products": _text(b.get("主营产品") or b.get("产品概况") or b.get("主营类目")),
        })

    category_dist = [
        {"category": k, "count": v}
        for k, v in sorted(gpc_counts.items(), key=lambda kv: -kv[1])[:10]
    ]

    total_sku_display = (
        _text(profile.get("电商商品总数") or profile.get("品类零售商品总量") or profile.get("商品总数"))
        if (profile.get("电商商品总数") or profile.get("品类零售商品总量") or profile.get("商品总数")) not in (None, "", "-")
        else _text(next((m.get("value") for m in metrics if m.get("label") in ("品类零售商品总量", "企业零售商品数", "电商商品数", "商品检索结果")), str(len(sku_rows))))
    )
    sample_avg_display = (
        f"¥{price_quartiles['mean']:,.1f}"
        if price_quartiles
        else _text(profile.get("样本均价"))
    )
    sample_med_display = f"¥{price_quartiles['median']:,.1f}" if price_quartiles else "-"
    sample_iqr_display = (
        f"¥{price_quartiles['p25']:,.0f}~¥{price_quartiles['p75']:,.0f}"
        if price_quartiles
        else "-"
    )
    sample_range_display = (
        f"¥{price_quartiles['min']:,.0f}~¥{price_quartiles['max']:,.0f}"
        if price_quartiles
        else _text(profile.get("样本价格区间"))
    )

    disclosures: List[str] = []
    if is_market:
        disclosures.append(
            f"市场品类选品模式基于「{_text(subject.get('keyword') or subject_name)}」零售商品目录检索、头部厂商电商商品标价抽样及渠道店铺覆盖综合汇总；价格四分位仅基于有效标价 SKU 样本计算，不代表全网 GMV 或实时促销折后价。"
        )
        if subject.get("platform") or subject.get("category") or subject.get("sales_level"):
            f_bits = [
                f"平台={subject['platform']}" if subject.get("platform") else "",
                f"类目={subject['category']}" if subject.get("category") else "",
                f"销量等级={subject['sales_level']}" if subject.get("sales_level") else "",
            ]
            disclosures.append("已应用扩展筛选条件：" + "、".join(b for b in f_bits if b) + "。")
    elif brand_status != "verified_subject_relation":
        disclosures.append(f"品牌主体归属状态：{brand_status}（未逐条确认归属前不作为自有品牌结论）。")
    for ud in ds.get("unsupported_dimensions") or []:
        disclosures.append(str(ud))
    pag = ds.get("pagination") or {}
    if isinstance(pag, Mapping):
        for name_k, pinfo in pag.items():
            if isinstance(pinfo, Mapping) and pinfo.get("truncated"):
                disclosures.append(
                    f"分页边界【{name_k}】：总计 {pinfo.get('total', '-')} 条，本次采集 {pinfo.get('fetched', '-')} 条（按分页样本统计）。"
                )
    if dry_run or ds.get("dry_run"):
        disclosures.append("当前基于演练样例骨架生成，用于校验台账与选品看板结构；真实市场数据请执行实时采集。")

    if is_market:
        cr3_pct = (
            f"{sum(b['count'] for b in brand_rows[:3]) / tot_brand_sku * 100:.1f}%"
            if brand_rows and tot_brand_sku > 0
            else "-"
        )
        kpis = [
            {"label": "品类零售商品总量", "value": total_sku_display, "hint": "公开零售商品库匹配总数"},
            {"label": "纳入分析SKU样本", "value": f"{len(sku_rows)} 条", "hint": f"含有效标价样本 {len(parsed_prices)} 条"},
            {"label": "市场中位价(P50)", "value": sample_med_display, "hint": f"样本均价 {sample_avg_display}｜全区间 {sample_range_display}"},
            {"label": "主流价格带(P25–P75)", "value": sample_iqr_display, "hint": "四分位核心成交标价区间"},
            {"label": "头部品牌CR3", "value": cr3_pct, "hint": f"共识别 {len(brand_rows)} 个品牌，Top1：{brand_rows[0]['brand']}" if brand_rows else "暂无品牌汇总"},
            {"label": "覆盖电商平台", "value": f"{len(platform_dist)} 个", "hint": f"汇总渠道/网店样本 {len(channel_rows)} 家"},
        ]
    else:
        kpis = [
            {"label": "标称商品总量", "value": total_sku_display, "hint": "当前响应商品目录标称总数"},
            {"label": "纳入分析SKU样本", "value": f"{len(sku_rows)} 条", "hint": f"含有效上架日期 {launch_cadence['dated_count']} 条｜有效标价 {len(parsed_prices)} 条"},
            {"label": "品牌识别数", "value": f"{len(brand_rows)} 个", "hint": "已核验商品品牌归属" if brand_status == "verified_subject_relation" else f"归属核验状态：{brand_status}"},
            {"label": "覆盖店铺渠道数", "value": f"{len(channel_rows)} 家", "hint": f"涉及平台 {len(platform_dist)} 个"},
        ]
        if price_quartiles:
            kpis.append({"label": "样本中位价(P50)", "value": sample_med_display, "hint": f"均价 {sample_avg_display}｜区间 {sample_range_display}"})
        elif launch_cadence["dated_count"] > 0:
            kpis.append({"label": "上新峰值波次", "value": f"{launch_cadence['peak_period']} ({launch_cadence['peak_count']}款)", "hint": f"样本上架跨度 {launch_cadence['earliest_date']} ~ {launch_cadence['latest_date']}"})
        else:
            kpis.append({"label": "样本均价", "value": sample_avg_display, "hint": f"区间：{sample_range_display}（仅限当前样本）"})

    return {
        "mode": mode,
        "subject_name": subject_name,
        "generated_at": _text(ds.get("generated_at")),
        "dry_run": bool(dry_run or ds.get("dry_run")),
        "brand_evidence_status": brand_status,
        "kpis": kpis,
        "profile_kv": [{"label": k, "value": _text(v)} for k, v in profile.items()],
        "brands": brand_rows,
        "channels": channel_rows,
        "skus": sku_rows,
        "price_quartiles": price_quartiles,
        "price_bands": price_bands,
        "launch_cadence": launch_cadence,
        "platform_dist": platform_dist,
        "category_dist": category_dist,
        "source_dist": [{"source": k, "count": v} for k, v in sorted(source_counts.items(), key=lambda kv: kv[1], reverse=True)],
        "metrics": metrics,
        "insights": insights,
        "disclosures": disclosures,
    }
