#!/usr/bin/env python3
"""Price-band quartile, brand concentration, channel structure & IP moat analysis for goods-skill."""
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
    return "高值整机/商用设备(≥¥2000)"


def analyze_goods_forensics(
    model: Mapping[str, Any],
    *,
    cross_probe: Optional[Mapping[str, Any]] = None,
    deep_probe_enabled: bool = False,
) -> Dict[str, Any]:
    findings: List[Dict[str, Any]] = []
    mode = str(model.get("mode") or "enterprise")
    is_market = mode == "market_category"
    skus = [s for s in (model.get("skus") or []) if isinstance(s, Mapping)]
    brands = [b for b in (model.get("brands") or []) if isinstance(b, Mapping)]
    channels = [c for c in (model.get("channels") or []) if isinstance(c, Mapping)]
    plat_dist = [p for p in (model.get("platform_dist") or []) if isinstance(p, Mapping)]
    cat_dist = [c for c in (model.get("category_dist") or []) if isinstance(c, Mapping)]
    pq = dict(model.get("price_quartiles") or {})
    brand_status = str(model.get("brand_evidence_status") or "empty")

    prices = sorted(float(s["price_num"]) for s in skus if isinstance(s.get("price_num"), (int, float)) and float(s["price_num"]) > 0)
    tier_counts = Counter(_price_tier_label(p) for p in prices)
    price_tiers = [
        {"tier": t, "count": cnt, "share_pct": f"{cnt / len(prices) * 100:.1f}%"}
        for t, cnt in tier_counts.most_common()
    ] if prices else []

    # 1. Price band quartiles & tiering
    if len(prices) >= 3:
        n = int(pq.get("n") or len(prices))
        p25 = float(pq.get("p25") if pq.get("p25") is not None else prices[max(0, (len(prices) - 1) // 4)])
        median = float(pq.get("median") if pq.get("median") is not None else prices[len(prices) // 2])
        p75 = float(pq.get("p75") if pq.get("p75") is not None else prices[min(len(prices) - 1, (len(prices) * 3) // 4)])
        avg = float(pq.get("mean") if pq.get("mean") is not None else (sum(prices) / len(prices)))
        ratio = float(pq.get("mean_median_ratio") if pq.get("mean_median_ratio") is not None else (avg / median if median > 0 else 1.0))
        top_tier = price_tiers[0] if price_tiers else {"tier": "-", "share_pct": "-"}
        if ratio >= 1.6 or prices[-1] / max(prices[0], 0.01) >= 15:
            findings.append({
                "layer": "市场价格带四分位" if is_market else "价格带分层",
                "title": f"价格带跨度显著，主流四分位落在 ¥{p25:,.0f}–¥{p75:,.0f}（中位价 ¥{median:,.0f}）",
                "risk_level": "核心发现",
                "evidence": f"有效标价样本 {n} 条，P25=¥{p25:,.0f}、中位价 P50=¥{median:,.0f}、P75=¥{p75:,.0f}、均价 ¥{avg:,.0f}（均价/中位价约 {ratio:.1f}x），主力档位「{top_tier['tier']}」占 {top_tier['share_pct']}。",
                "action": "选品定价优先锚定 P25–P75 核心走量区间，并将配件耗材与商用高值整机分层对标，避免均值被极端高价拉偏。",
            })
        else:
            findings.append({
                "layer": "市场价格带四分位" if is_market else "价格带定位",
                "title": f"价格带集中于 ¥{p25:,.0f}–¥{p75:,.0f}，主力档位「{top_tier['tier']}」（占 {top_tier['share_pct']}）",
                "risk_level": "核心发现",
                "evidence": f"有效标价样本 {n} 条，中位价 ¥{median:,.0f}、均价 ¥{avg:,.0f}，全区间 ¥{prices[0]:,.0f}~¥{prices[-1]:,.0f}。",
                "action": "结合主力价位带评估差异化卖点与成本毛利空间，避开同质化低价内卷。",
            })

    # 2. Brand concentration (market top-brand share OR enterprise brand relation)
    if brands:
        tot_b = sum(int(b.get("count") or 0) for b in brands)
        if is_market and tot_b > 0:
            top1 = brands[0]
            top1_share = int(top1.get("count") or 0) / tot_b * 100.0
            cr3_share = sum(int(b.get("count") or 0) for b in brands[:3]) / tot_b * 100.0
            top3_names = "、".join(str(b.get("brand") or "-") for b in brands[:3])
            findings.append({
                "layer": "品类品牌集中度",
                "title": f"识别 {len(brands)} 个活跃品牌，头部 CR3 约 {cr3_share:.1f}%（Top1「{top1.get('brand')}」占 {top1_share:.1f}%）",
                "risk_level": "中关注" if cr3_share >= 60 else "核心发现",
                "evidence": f"前三品牌：{top3_names}，合计占零售品牌样本 {sum(int(b.get('count') or 0) for b in brands[:3])}/{tot_b} 条。",
                "action": "按规格与销售平台核对前三品牌的商品分布，再确定样品和试销渠道。",
            })
        elif brand_status != "verified_subject_relation":
            findings.append({
                "layer": "品牌归属边界",
                "title": f"检索到 {len(brands)} 个关联品牌，主体归属待核验",
                "risk_level": "中关注",
                "evidence": f"品牌主体关系状态为 {brand_status}，须防误把经销/代销品牌当作自有品牌。",
                "action": "对照商标权属与品牌官网授权链路核实自有品牌边界。",
            })
        else:
            b_names = [str(b.get("brand") or b.get("name") or "-") for b in brands[:4]]
            findings.append({
                "layer": "品牌矩阵",
                "title": f"已核验关联品牌 {len(brands)} 个（主力：{'、'.join(b_names)}）",
                "risk_level": "提示参考",
                "evidence": f"品牌列表覆盖 {len(brands)} 项主体关系记录。",
                "action": "结合各品牌 SKU 数量与定价区间核验是否存在多品牌差异化占位。",
            })

    # 3. Platform & channel concentration
    if plat_dist:
        tot_c = sum(float(p.get("count") or 0) for p in plat_dist)
        if tot_c > 0:
            top_p = max(plat_dist, key=lambda x: float(x.get("count") or 0))
            share = float(top_p.get("count") or 0) / tot_c * 100.0
            plat_summary = "、".join(f"{p['platform']}({p['count']}家/{p.get('share_pct', '-')})" for p in plat_dist[:4])
            findings.append({
                "layer": "平台与渠道分布",
                "title": f"覆盖 {len(plat_dist)} 个电商平台，「{top_p.get('platform', '-')}」占比约 {share:.1f}%",
                "risk_level": "中关注" if share >= 75.0 and len(plat_dist) >= 2 else "核心发现",
                "evidence": f"汇总渠道店铺/网店 {len(channels)} 家，平台结构：{plat_summary}。",
                "action": "结合主力平台佣金、流量成本与客群特征布局多平台组合，防范单一渠道政策波动。",
            })

    # 4. SKU launch cadence (commodityListedDate release waves)
    lc = model.get("launch_cadence") if isinstance(model.get("launch_cadence"), Mapping) else {}
    if int(lc.get("dated_count") or 0) >= 3:
        dated_n = int(lc["dated_count"])
        tot_n = int(lc.get("total_count") or len(skus) or dated_n)
        peak_p = str(lc.get("peak_period") or "-")
        peak_c = int(lc.get("peak_count") or 0)
        earliest = str(lc.get("earliest_date") or "-")
        latest = str(lc.get("latest_date") or "-")
        findings.append({
            "layer": "SKU上新节奏",
            "title": f"样本识别 {dated_n}/{tot_n} 条有效上架日期，上新峰值落在「{peak_p}」（{peak_c} 款）",
            "risk_level": "核心发现",
            "evidence": f"上架时间跨度 {earliest} 至 {latest}，有效日期覆盖率约 {lc.get('coverage_pct', 0)}%；波峰期「{peak_p}」集中上新 {peak_c} 款。",
            "action": "对照各月上架数量和主要商品类别，并核实新品何时在不同平台销售。",
        })

    # 5. GPC sub-category or SKU source structure
    if cat_dist:
        top_cat = cat_dist[0]
        findings.append({
            "layer": "细分品类结构",
            "title": f"识别 {len(cat_dist)} 个细分商品类目，主力归属「{top_cat['category']}」（{top_cat['count']} 条）",
            "risk_level": "提示参考",
            "evidence": "细分分布：" + "、".join(f"{c['category']}({c['count']}条)" for c in cat_dist[:4]),
            "action": "按细分类目拆分选品与竞争对标方案，核对各细分品类的标准认证与生命周期特征。",
        })
    else:
        src_counter = Counter(str(s.get("source") or "-").strip() for s in skus if str(s.get("source") or "-").strip() not in ("", "-"))
        if skus and src_counter:
            top_src, top_src_n = src_counter.most_common(1)[0]
            findings.append({
                "layer": "商品样本结构",
                "title": f"当前捕获商品样本 {len(skus)} 条（主来源「{top_src}」占 {top_src_n / len(skus) * 100:.0f}%）",
                "risk_level": "提示参考",
                "evidence": "来源分布：" + "、".join(f"{k}({v}条)" for k, v in src_counter.most_common(4)),
                "action": "若需分析更全量 SKU 结构与长尾覆盖，可扩大分页采样范围复核。",
            })

    # 5. IP moat backing (enterprise mode only when deep_probe_enabled)
    cross_rows: List[Dict[str, Any]] = []
    if not is_market and deep_probe_enabled and isinstance(cross_probe, Mapping) and cross_probe.get("probed"):
        tm_cnt = int(cross_probe.get("tm_count") or 0)
        tm_val = int(cross_probe.get("tm_valid") or 0)
        pat_tot = int(cross_probe.get("patent_total") or 0)
        cross_rows.append({
            "核验维度": "在售商品、品牌及商标对照",
            "来源": "商标与专利专项数据",
            "核查结果": f"主体商标总量 {tm_cnt} 件（当前有效 {tm_val} 件），当前页 SKU 样本 {len(skus)} 条、品牌 {len(brands)} 个",
            "关注级别": "中关注" if (skus and tm_val == 0) else "提示参考",
        })
        cross_rows.append({
            "核验维度": "商品与专利权属核查",
            "来源": "商标与专利专项数据",
            "核查结果": f"主体公开专利统计总量 {pat_tot} 件",
            "关注级别": "提示参考",
        })
        if skus and tm_val == 0 and pat_tot == 0:
            findings.append({
                "layer": "知识产权情况",
                "title": "线上在售商品未检出对应商标/专利自主底座",
                "risk_level": "中关注",
                "evidence": f"核查公开商标与专利记录均未检出有效自主产权（有效商标 {tm_val}、专利 {pat_tot}），当前在售样本 {len(skus)} 条。",
                "action": "核查该企业是否属于渠道贸易商、代理经销或集团内销售子公司（知识产权归母公司持有）。",
            })
        elif tm_val > 0 or pat_tot > 0:
            findings.append({
                "layer": "知识产权情况",
                "title": f"具备自主知识产权底座支撑（有效商标 {tm_val} 件 / 专利 {pat_tot} 件）",
                "risk_level": "提示参考",
                "evidence": "结合公开商标与专利储备核查，确认具备自主品牌与技术保护支撑。",
                "action": "对照主力在售 SKU 核验对应外观/实用新型/发明专利有效期，防范同质化价格战。",
            })

    if not findings:
        findings.append({
            "layer": "基线核查",
            "title": "商品与渠道价格带基线复核",
            "risk_level": "提示参考",
            "evidence": f"当前汇总商品样本 {len(skus)} 条、品牌 {len(brands)} 个、渠道店铺 {len(channels)} 家。",
            "action": "当前为采样现价快照，不外推全渠道总销量与历史折扣曲线。",
        })

    return {
        "mode": mode,
        "deep_probe_enabled": bool(deep_probe_enabled and not is_market),
        "price_quartiles": pq,
        "price_tiers": price_tiers,
        "findings": findings,
        "cross_verifications": cross_rows,
        "summary_kpis": [
            {"label": "有效标价/SKU样本", "value": f"{len(prices)}/{len(skus)} 条", "hint": "清洗后具备有效正数标价的 SKU 占比"},
            {"label": "主力价格带", "value": price_tiers[0]["tier"] if price_tiers else "-", "hint": f"占比 {price_tiers[0]['share_pct']}" if price_tiers else "无有效标价样本"},
            {"label": "价格、品牌和渠道发现", "value": f"{len(findings)} 项", "hint": "覆盖价格四分位、品牌格局与渠道分布"},
        ],
    }
