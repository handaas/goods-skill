#!/usr/bin/env python3
"""Generate Goods Selection, Market Price-Band & SKU Catalog Workbook (.xlsx) for goods-skill."""
from __future__ import annotations

import math
import pathlib
import unicodedata
from typing import Any, Mapping, Sequence

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from goods_catalog_model import build_goods_catalog_model


_NAVY_FILL = PatternFill("solid", fgColor="FF0B3768")
_WHITE_FILL = PatternFill("solid", fgColor="FFFFFFFF")
_ZEBRA_FILL = PatternFill("solid", fgColor="FFF8FBFF")
_AMBER_FILL = PatternFill("solid", fgColor="FFFEF3C7")

_HEADER_FONT = Font(name="PingFang SC", size=10, bold=True, color="FFFFFFFF")
_TITLE_FONT = Font(name="PingFang SC", size=13, bold=True, color="FF0B3768")
_SEC_FONT = Font(name="PingFang SC", size=11, bold=True, color="FF0B3768")
_BODY_FONT = Font(name="PingFang SC", size=10, color="FF1E293B")
_BOLD_FONT = Font(name="PingFang SC", size=10, bold=True, color="FF0F172A")
_MUTED_FONT = Font(name="PingFang SC", size=9, color="FF64748B")
_WARN_FONT = Font(name="PingFang SC", size=10, bold=True, color="FF92400E")

_THIN = Side(style="thin", color="FFCBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _vw(text: str) -> float:
    return sum(2.05 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0 for ch in text)


def _lines(text: str, width: float) -> int:
    if not text:
        return 1
    usable = max(8.0, width - 2.5)
    return max(1, sum(max(1, math.ceil((_vw(ln) * 1.08) / usable)) for ln in str(text).split("\n")))


def _banner(ws, max_col: int, title: str, subtitle: str) -> int:
    ws.views.sheetView[0].showGridLines = True
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_col)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max_col)
    ws.cell(1, 1, title).font = _TITLE_FONT
    ws.cell(2, 1, subtitle).font = _MUTED_FONT
    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 24
    return 4


def _table(ws, start_row: int, headers: Sequence[str], rows: Sequence[Sequence[Any]], widths: Sequence[float], *, wrap_cols: set[int] | None = None, center_cols: set[int] | None = None, empty_msg: str = "当前查询条件未返回明细记录。") -> int:
    wrap_cols = wrap_cols or set()
    center_cols = center_cols or set()
    ws.row_dimensions[start_row].height = 26
    for idx, (h, w) in enumerate(zip(headers, widths), start=1):
        ws.column_dimensions[get_column_letter(idx)].width = w
        c = ws.cell(start_row, idx, h)
        c.fill = _NAVY_FILL
        c.font = _HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = _BORDER
    if not rows:
        ws.merge_cells(start_row=start_row + 1, start_column=1, end_row=start_row + 1, end_column=len(headers))
        c = ws.cell(start_row + 1, 1, empty_msg)
        c.fill = _ZEBRA_FILL
        c.font = _MUTED_FONT
        for idx in range(1, len(headers) + 1):
            ws.cell(start_row + 1, idx).border = _BORDER
        ws.row_dimensions[start_row + 1].height = 24
        return start_row + 3
    cur = start_row + 1
    for r_i, row in enumerate(rows):
        zebra = r_i % 2 == 1
        max_ln = 1
        for c_i, val in enumerate(row, start=1):
            cell = ws.cell(cur, c_i, val if val not in (None, "") else "-")
            cell.fill = _ZEBRA_FILL if zebra else _WHITE_FILL
            cell.font = _BOLD_FONT if c_i == 1 else _BODY_FONT
            horiz = "center" if c_i in center_cols else ("right" if isinstance(val, (int, float)) else "left")
            cell.alignment = Alignment(horizontal=horiz, vertical="top" if c_i in wrap_cols else "center", wrap_text=(c_i in wrap_cols))
            cell.border = _BORDER
            if c_i in wrap_cols:
                max_ln = max(max_ln, _lines(str(cell.value), widths[c_i - 1]))
        ws.row_dimensions[cur].height = max(22, min(110, max_ln * 15 + 8))
        cur += 1
    return cur + 1


def build_goods_workbook(payload: Mapping[str, Any], output_path: str | pathlib.Path) -> pathlib.Path:
    """Write Goods Selection, Market Price-Band & SKU Catalog Workbook (.xlsx)."""
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    enabled = ds.get("enabled_modules") if isinstance(ds.get("enabled_modules"), Mapping) else {}
    deep_on = bool(enabled.get("deep_probe_enabled", False))
    hygiene = ds.get("data_hygiene") if isinstance(ds.get("data_hygiene"), Mapping) else {}
    forensics = core.get("goods_forensics") if isinstance(core.get("goods_forensics"), Mapping) else {}
    model = core.get("goods_catalog") or build_goods_catalog_model(
        payload, dry_run=bool(ds.get("dry_run"))
    )
    is_market = model.get("mode") == "market_category"
    pq = dict(model.get("price_quartiles") or {})
    wb = openpyxl.Workbook()

    # Sheet 1: 选品总览与KPI
    ws1 = wb.active
    ws1.title = "选品总览与KPI"
    hyg_txt = f" | 数据清洗：{hygiene.get('summary_text')}" if hygiene.get("summary_text") else ""
    r = _banner(
        ws1, 3,
        f"{model['subject_name']} · {'市场品类选品与价格带总览' if is_market else '选品与商品画像总览'}",
        f"生成时间：{model['generated_at']} | 数据口径：基于当前采样 SKU 与渠道样本统计{hyg_txt}",
    )
    ws1.cell(r, 1, "核心指标与价格概览").font = _SEC_FONT
    r = _table(
        ws1,
        r + 1,
        ["指标名称", "当前值", "口径说明"],
        [[k["label"], k["value"], k["hint"]] for k in model["kpis"]] + [
            [kv["label"], kv["value"], "品类市场概况" if is_market else "企业商品画像概况"] for kv in model["profile_kv"]
        ],
        [24, 24, 52],
        wrap_cols={3},
    )
    if pq:
        ws1.cell(r, 1, "市场价格四分位锚点（P25 / 中位价P50 / P75 / 均价）").font = _SEC_FONT
        pq_rows = [
            ["有效标价样本数", f"{pq['n']} 条", "剔除零价及异常占位价后的正数有效标价"],
            ["最低价 / 最高价", f"¥{pq['min']:,.2f} ~ ¥{pq['max']:,.2f}", "全样本标价极值范围"],
            ["P25 下四分位", f"¥{pq['p25']:,.2f}", "大众入门/走量价格带下沿"],
            ["中位价 (P50)", f"¥{pq['median']:,.2f}", "市场定价中枢参考（抗极端高价干扰）"],
            ["P75 上四分位", f"¥{pq['p75']:,.2f}", "中高端主力价位上沿（IQR 跨度 ¥{:,.2f}）".format(pq["iqr"])],
            ["样本均价 (Mean)", f"¥{pq['mean']:,.2f}", f"均价/中位价比值 {pq.get('mean_median_ratio', 1.0)}x"],
        ]
        r = _table(ws1, r + 1, ["分位指标", "价格数值", "业务口径说明"], pq_rows, [24, 24, 52], wrap_cols={3})
    if model["price_bands"]:
        ws1.cell(r, 1, "采样 SKU 价格带分布").font = _SEC_FONT
        r = _table(
            ws1,
            r + 1,
            ["价格区间", "样本 SKU 数", "样本占比"],
            [[b["band"], b["count"], b.get("share_pct", "-")] for b in model["price_bands"]],
            [24, 18, 52],
            center_cols={2, 3},
        )
    lc = model.get("launch_cadence") if isinstance(model.get("launch_cadence"), Mapping) else {}
    if lc and lc.get("series"):
        ws1.cell(r, 1, f"SKU 上架时间分布（有效上架日期 {lc.get('dated_count', 0)}/{lc.get('total_count', 0)} 条，跨度 {lc.get('earliest_date', '-')}~{lc.get('latest_date', '-')}）").font = _SEC_FONT
        r = _table(
            ws1,
            r + 1,
            ["上新周期", "上新 SKU 数量", "占有效日期样本比"],
            [
                [x["period"], x["count"], f"{x['count'] / max(1, int(lc.get('dated_count') or 1)) * 100:.1f}%"]
                for x in lc["series"]
            ],
            [24, 18, 52],
            center_cols={2, 3},
        )
    ws1.cell(r, 1, "统计范围与商品分布").font = _SEC_FONT
    disc_rows = [["边界披露", d, "严格保留样本覆盖与分页边界"] for d in model["disclosures"]]
    ins_rows = [[ins.get("feature", "-"), ins.get("evidence", "-"), ins.get("interpretation", "-")] for ins in model["insights"]]
    _table(ws1, r + 1, ["维度", "核心证据/边界说明", "业务解读"], disc_rows + ins_rows, [22, 42, 48], wrap_cols={2, 3})
    ws1.freeze_panes = "A6"

    # Sheet 2: 商品SKU与价格台账
    ws2 = wb.create_sheet("商品SKU与价格台账")
    if is_market:
        r2 = _banner(ws2, 9, f"{model['subject_name']} · 商品 SKU 与价格台账", f"本次落盘 {len(model['skus'])} 条品类样本明细（标价样本与零售目录合并去重）")
        _table(
            ws2,
            r2,
            ["序号", "商品名称", "品牌", "所属企业", "价格展示", "数值参考", "品类/GPC", "上架日期", "来源 / 平台"],
            [
                [
                    i + 1,
                    s["name"],
                    s.get("brand", "-"),
                    s.get("enterprise", "-"),
                    s["price_display"],
                    s["price_num"] if s["price_num"] is not None else "-",
                    s.get("gpc_category", "-"),
                    s.get("listed_date", "-"),
                    s["source"],
                ]
                for i, s in enumerate(model["skus"])
            ],
            [8, 40, 16, 26, 14, 12, 24, 14, 16],
            wrap_cols={2, 4, 7},
            center_cols={1, 5, 8, 9},
            empty_msg="当前品类检索未返回商品明细记录。",
        )
    else:
        r2 = _banner(ws2, 8, f"{model['subject_name']} · 商品 SKU 与上架节奏台账", f"本次落盘 {len(model['skus'])} 条多页样本明细（含品牌、GPC 品类、上架日期与标价快照）")
        _table(
            ws2,
            r2,
            ["序号", "商品名称", "品牌", "品类/GPC", "上架日期", "价格展示", "数值参考", "来源 / 平台"],
            [
                [
                    i + 1,
                    s["name"],
                    s.get("brand", "-"),
                    s.get("gpc_category", "-"),
                    s.get("listed_date", "-"),
                    s["price_display"],
                    s["price_num"] if s["price_num"] is not None else "-",
                    s["source"],
                ]
                for i, s in enumerate(model["skus"])
            ],
            [8, 44, 16, 24, 14, 14, 12, 18],
            wrap_cols={2, 4},
            center_cols={1, 5, 6, 8},
            empty_msg="当前企业未返回电商/零售商品明细记录。",
        )
    ws2.freeze_panes = "A5"

    # Sheet 3: 品牌矩阵分析
    ws3 = wb.create_sheet("品牌矩阵分析")
    if is_market:
        r3 = _banner(ws3, 5, f"{model['subject_name']} · 头部品牌份额与代表厂商", f"共汇总 {len(model['brands'])} 个市场活跃品牌")
        _table(
            ws3,
            r3,
            ["品牌名称", "样本SKU数", "样本占比", "关联生产/品牌企业", "主营类目覆盖"],
            [[b["brand"], b["count"], b.get("share_pct", "-"), b.get("enterprise", "-"), b["main_products"]] for b in model["brands"]],
            [22, 14, 14, 30, 40],
            wrap_cols={4, 5},
            center_cols={2, 3},
            empty_msg="当前品类未识别到品牌字段。",
        )
    else:
        r3 = _banner(ws3, 4, f"{model['subject_name']} · 品牌矩阵与主营品类", f"品牌归属核验状态：{model['brand_evidence_status']}")
        if model["brand_evidence_status"] != "verified_subject_relation":
            ws3.merge_cells(start_row=r3, start_column=1, end_row=r3, end_column=4)
            c = ws3.cell(r3, 1, f"注意：当前品牌主体关系状态为 {model['brand_evidence_status']}，下列品牌记录不能直接等同企业自有品牌。")
            c.fill = _AMBER_FILL
            c.font = _WARN_FONT
            ws3.row_dimensions[r3].height = 24
            r3 += 2
        _table(
            ws3,
            r3,
            ["品牌名称", "标称商品数", "数值参考", "主营产品/类目覆盖"],
            [[b["brand"], b["count_display"], b["count"], b["main_products"]] for b in model["brands"]],
            [24, 16, 14, 56],
            wrap_cols={4},
            center_cols={2},
            empty_msg="当前未返回可归属于查询主体的品牌明细。",
        )
    ws3.freeze_panes = "A5"

    # Sheet 4: 渠道店铺分布
    ws4 = wb.create_sheet("渠道店铺分布")
    r4 = _banner(ws4, 5, f"{model['subject_name']} · 电商店铺与平台渠道分布", f"共 {len(model['channels'])} 家店铺，涉及 {len(model['platform_dist'])} 个平台")
    if model.get("platform_dist"):
        ws4.cell(r4, 1, "一、平台覆盖占比汇总").font = _SEC_FONT
        r4 = _table(
            ws4, r4 + 1,
            ["电商平台", "店铺/网店样本数", "样本占比", "", ""],
            [[p["platform"], p["count"], p.get("share_pct", "-"), "", ""] for p in model["platform_dist"]],
            [24, 18, 16, 14, 14],
            center_cols={2, 3},
        )
    ws4.cell(r4, 1, "二、渠道与网店样本明细").font = _SEC_FONT
    _table(
        ws4,
        r4 + 1,
        ["店铺名称", "电商平台", "开店时间/站点", "在售商品/关键词数", "店铺链接/关联主体"],
        [[c["shop_name"], c["platform"], c["open_time"], c["keywords_count"], c["url"]] for c in model["channels"]],
        [34, 14, 16, 18, 44],
        wrap_cols={1, 5},
        center_cols={2, 3, 4},
        empty_msg="当前未返回电商渠道店铺记录。",
    )
    ws4.freeze_panes = "A5"

    # Sheet 5: 价格区间与商品分布
    findings = [f for f in (forensics.get("findings") or []) if isinstance(f, Mapping)]
    cross_rows = [c for c in (forensics.get("cross_verifications") or []) if isinstance(c, Mapping)] if deep_on else []
    if findings or cross_rows:
        ws5 = wb.create_sheet("价格区间与知识产权核查" if deep_on else "商品价格与类别")
        r5 = _banner(ws5, 5, f"{model['subject_name']} · 价格区间与品牌分布", "按有效标价样本计算价格四分位数，并统计品牌和销售渠道集中度" + ("，同时核对商标及专利权属" if deep_on else ""))
        ws5.cell(r5, 1, "商品类别与价格指标").font = _SEC_FONT
        r5 = _table(
            ws5, r5 + 1,
            ["维度", "核查事项", "关注级别", "客观事实依据", "选品与核查建议"],
            [[f.get("layer"), f.get("title"), f.get("risk_level"), f.get("evidence"), f.get("action")] for f in findings],
            [18, 28, 12, 46, 44],
            wrap_cols={2, 4, 5}, center_cols={1, 3},
        )
        if deep_on and cross_rows:
            ws5.cell(r5, 1, "商标与专利权属核验").font = _SEC_FONT
            _table(
                ws5, r5 + 1,
                ["核验维度", "数据来源", "核查结果", "关注级别"],
                [[c.get("核验维度"), c.get("来源") or c.get("来源MCP"), c.get("核查结果"), c.get("关注级别")] for c in cross_rows],
                [28, 28, 52, 14],
                wrap_cols={1, 3}, center_cols={4},
            )
        ws5.freeze_panes = "A5"

    out = pathlib.Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
