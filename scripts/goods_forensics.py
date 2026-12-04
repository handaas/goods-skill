#!/usr/bin/env python3
"""L3 domain-internal + L4 cross-MCP deep forensic analysis for goods-skill."""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping, Optional


def _price_tier_label(p: float) -> str:
    if p < 100:
        return "引流/配件(<¥100)"
    if p < 500:
        return "大众主流(¥100-499)"
    if p < 2000:
        return "中高端(¥500-1999)"
    return "高值整机/工业设备(≥¥2000)"


def analyze_goods_forensics(
    model: Mapping[str, Any],
    *,
    cross_probe: Optional[Mapping[str, Any]] = None,
    deep_probe_enabled: bool = False,
) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    skus = [s for s in (model.get("skus") or []) if isinstance(s, Mapping)]
    brands = [b for b in (model.get("brands") or []) if isinstance(b, Mapping)]
    channels = [c for c in (model.get("channels") or []) if isinstance(c, Mapping)]
    plat_dist = [p for p in (model.get("platform_dist") or []) if isinstance(p, Mapping)]
    brand_status = str(model.get("brand_evidence_status") or "empty")

    # L3-1: Price band tiering, dispersion & outlier SKU screening
    prices = sorted(float(s["price_num"]) for s in skus if isinstance(s.get("price_num"), (int, float)) and float(s["price_num"]) > 0)
    tier_counts = Counter(_price_tier_label(p) for p in prices)
    price_tiers = [
        {"tier": t, "count": cnt, "share_pct": f"{cnt / len(prices) * 100:.1f}%"}
        for t, cnt in tier_counts.most_common()
    ] if prices else []

    if len(prices) >= 3:
        n = len(prices)
        median = prices[n // 2] if n % 2 else (prices[n // 2 - 1] + prices[n // 2]) / 2.0
        avg = sum(prices) / n
        ratio = avg / median if median > 0 else 1.0
        top_tier = price_tiers[0] if price_tiers else {"tier": "-", "share_pct": "-"}
        if ratio >= 1.8 or prices[-1] / max(prices[0], 0.01) >= 20:
            findings.append({
                "layer": "L3-价格带分层",
                "title": f"价格带跨度大，主力档位落在「{top_tier['tier']}」（占比 {top_tier['share_pct']}）",
                "risk_level": "提示参考",
                "evidence": f"有效标价样本 {n} 条，区间 ¥{prices[0]:.0f}~¥{prices[-1]:.0f}，中位价 ¥{median:.0f}、均价 ¥{avg:.0f}（均价/中位价约 {ratio:.1f}x）。",
                "action": "做竞品对标与客单价建模时，按配件/耗材与主机/旗舰分层切片，避免均值被极端高价拉偏。",
            })
        else:
            findings.append({
                "layer": "L3-价格带定位",
                "title": f"价格带结构相对聚焦于「{top_tier['tier']}」（占比 {top_tier['share_pct']}）",
                "risk_level": "提示参考",
                "evidence": f"有效标价样本 {n} 条，中位价 ¥{median:.0f}（区间 ¥{prices[0]:.0f}~¥{prices[-1]:.0f}）。",
                "action": "结合同品类竞品主力价位段评估促销弹性与毛利空间。",
            })

    # L3-2: SKU source / catalog mix & B2B vs B2C signal
    src_counter = Counter(str(s.get("source") or s.get("platform") or "-").strip() for s in skus if str(s.get("source") or s.get("platform") or "-").strip() not in ("", "-"))
    if skus and src_counter:
        top_src, top_src_n = src_counter.most_common(1)[0]
        findings.append({
            "layer": "L3-商品样本结构",
            "title": f"当前页捕获商品样本 {len(skus)} 条（主来源 {top_src} 占 {top_src_n / len(skus) * 100:.0f}%）",
            "risk_level": "提示参考",
            "evidence": "来源分布：" + "、".join(f"{k}({v}条)" for k, v in src_counter.most_common(4)),
            "action": "若需分析全量 SKU 品类占比与长尾动销，建议扩大采集页数（--max-pages 5）。",
        })

    # L3-3: Brand subject-relation gate & brand concentration
    if brands:
        if brand_status != "verified_subject_relation":
            findings.append({
                "layer": "L3-品牌归属边界",
                "title": f"检索到 {len(brands)} 个关联品牌，主体归属待核验",
                "risk_level": "中关注",
                "evidence": f"上游品牌主体关系状态为 {brand_status}，须防误把经销/代销品牌当作自有品牌。",
                "action": "对照 L4 商标权属与品牌官网授权链路核实自有品牌边界。",
            })
        else:
            b_names = [str(b.get("name") or "-") for b in brands[:4] if b.get("name")]
            findings.append({
                "layer": "L3-品牌矩阵",
                "title": f"已核验关联品牌 {len(brands)} 个（主力：{'、'.join(b_names)}）",
                "risk_level": "提示参考",
                "evidence": f"品牌列表覆盖 {len(brands)} 项主体关系记录。",
                "action": "结合各品牌 SKU 数量与定价区间核验是否存在多品牌差异化占位。",
            })

    # L3-4: Channel platform concentration
    if len(plat_dist) >= 2:
        tot_c = sum(float(p.get("count") or 0) for p in plat_dist)
        if tot_c > 0:
            top_p = max(plat_dist, key=lambda x: float(x.get("count") or 0))
            share = float(top_p.get("count") or 0) / tot_c * 100.0
            if share >= 70.0:
                findings.append({
                    "layer": "L3-渠道集中度",
                    "title": f"零售渠道高度集中于「{top_p.get('platform', '-')}」（占比约 {share:.0f}%）",
                    "risk_level": "中关注" if share >= 85.0 else "提示参考",
                    "evidence": f"渠道店铺共 {len(channels)} 家，分布于 {len(plat_dist)} 个平台。",
                    "action": "关注主力平台佣金与流量政策波动，建议拓展多平台比价与渠道冗余。",
                })
    elif channels:
        findings.append({
            "layer": "L3-渠道触点",
            "title": f"识别关联渠道店铺 {len(channels)} 家",
            "risk_level": "提示参考",
            "evidence": f"覆盖平台数 {len(plat_dist) or 1} 个，代表店铺：{'、'.join(str(c.get('shop_name') or '-') for c in channels[:3])}",
            "action": "核验店铺经营类型（品牌自营 vs 贸易批发/经销），避免渠道混算。",
        })

    # L4: Cross-MCP IP moat backing (ONLY when deep_probe_enabled)
    cross_rows: List[Dict[str, Any]] = []
    if deep_probe_enabled and isinstance(cross_probe, Mapping) and cross_probe.get("probed"):
        tm_cnt = int(cross_probe.get("tm_count") or 0)
        tm_val = int(cross_probe.get("tm_valid") or 0)
        pat_tot = int(cross_probe.get("patent_total") or 0)
        cross_rows.append({
            "核验维度": "在售商品/品牌与商标护城河对照",
            "来源MCP": "trademark-mcp-server",
            "核查结果": f"主体商标总量 {tm_cnt} 件（当前有效 {tm_val} 件），当前页 SKU 样本 {len(skus)} 条、品牌 {len(brands)} 个",
            "关注级别": "中关注" if (skus and tm_val == 0) else "提示参考",
        })
        cross_rows.append({
            "核验维度": "商品技术壁垒与专利底座核验",
            "来源MCP": "patent-mcp-server",
            "核查结果": f"主体公开专利统计总量 {pat_tot} 件（结合商品矩阵研判研发自产 vs 贴牌贸易属性）",
            "关注级别": "提示参考",
        })
        if skus and tm_val == 0 and pat_tot == 0:
            findings.append({
                "layer": "L4-跨源护城河",
                "title": "线上在售商品未检出对应商标/专利自主底座",
                "risk_level": "中关注",
                "evidence": f"穿透 trademark 与 patent 均未检出有效自主 IP（有效商标 {tm_val}、专利 {pat_tot}），当前在售样本 {len(skus)} 条。",
                "action": "核查该企业是否属于渠道贸易商、代理经销或集团内销售子公司（IP 归母公司持有）。",
            })
        elif tm_val > 0 or pat_tot > 0:
            findings.append({
                "layer": "L4-跨源护城河",
                "title": f"具备自主 IP 底座支撑（有效商标 {tm_val} 件 / 专利 {pat_tot} 件）",
                "risk_level": "提示参考",
                "evidence": f"穿透 trademark-mcp 与 patent-mcp 确认自主商标与专利储备，支撑品牌与产品技术护城河。",
                "action": "对照主力在售 SKU 核验对应外观/实用新型/发明专利有效期，防范同质化价格战。",
            })

    if not findings:
        findings.append({
            "layer": "L3-基线核查",
            "title": "商品与渠道价格带基线复核",
            "risk_level": "提示参考",
            "evidence": f"当前页汇总商品样本 {len(skus)} 条、品牌 {len(brands)} 个、渠道店铺 {len(channels)} 家。",
            "action": "当前为单页现价快照，不外推全渠道总销量与历史折扣曲线。",
        })

    return {
        "deep_probe_enabled": bool(deep_probe_enabled),
        "price_tiers": price_tiers,
        "findings": findings,
        "cross_verifications": cross_rows,
        "summary_kpis": [
            {"label": "有效标价/SKU样本", "value": f"{len(prices)}/{len(skus)} 条", "hint": "清洗后具备有效正数标价的 SKU 占比"},
            {"label": "主力价格带", "value": price_tiers[0]["tier"] if price_tiers else "-", "hint": f"占比 {price_tiers[0]['share_pct']}" if price_tiers else "无有效标价样本"},
            {"label": "深度研判信号", "value": f"{len(findings)} 项", "hint": "L3价格分层/渠道集中" + (" + L4商标专利护城河" if deep_probe_enabled else "")},
        ],
    }
