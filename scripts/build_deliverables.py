#!/usr/bin/env python3
"""V3 Step 2 — Compile data.json (+ optional ai_insights.json) into final deliverables.

Final V3 deliverables for ALL `goods-skill` scenarios (`enterprise`, `market_category`,
`overseas_market`, `compare`):
  1. Institutional Editable Word Report (`.docx`) with cover banner, colored one-sentence
     「数据洞察」, embedded 2x Retina ECharts PNG charts, structured tables, and clean
     「口径与边界」+「指标口径与专业术语注释」appendices.
  2. Clean structured `data.json`.

Retired formats (`.html`, `.xlsx`, `.md`, `.pdf`, `.pptx`) are never emitted and any
stale copies in `output_dir` are purged after rendering.
Automatically executes `verify_gate.py` at completion.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import pathlib
import re
import sys
from tempfile import TemporaryDirectory
from typing import Any, Dict, List, Mapping, Optional

from common import json_dumps, print_json
from deliver_goods_board import render_goods_board_html
from deliver_goods_scenarios import (
    GoodsChartError,
    build_goods_scenario_docx,
    render_compare_html,
    render_overseas_market_html,
)
from goods_catalog_model import build_goods_catalog_model
from goods_scenarios import get_scenario_meta, resolve_scenario_mode
from v2_visual_kit import sanitize_scope_copy
from verify_gate import verify_directory

RETIRED_EXT_GLOBS = ("*.html", "*.md", "*.xlsx", "*.pdf", "*.pptx")


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "").strip()).strip("_")
    return (cleaned or "企业分析")[:40]


def _merge_ai_insights(payload: Dict[str, Any], insights: Mapping[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(payload)
    if isinstance(insights, Mapping) and isinstance(insights.get("data_insights"), list) and insights.get("data_insights"):
        out["data_insights"] = list(insights["data_insights"])
        out["data_insights_source"] = "ai_override"
    ds = out.setdefault("data_source", {})
    exec_hl = insights.get("executive_highlights")
    if isinstance(exec_hl, list) and exec_hl:
        out["executive_highlights"] = [dict(c) for c in exec_hl if isinstance(c, Mapping) and c.get("body")][:4]
    if isinstance(insights.get("executive_summary"), list) and insights["executive_summary"]:
        out["executive_summary"] = [str(x) for x in insights["executive_summary"] if str(x).strip()]
    if isinstance(insights.get("insights"), list) and insights["insights"]:
        out["insights"] = [dict(x) for x in insights["insights"] if isinstance(x, Mapping)]
    if insights.get("summary"):
        out["summary"] = str(insights["summary"])
    ds["ai_insights_applied"] = True
    ds["ai_insights_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    return out


_REPORT_COPY_FIELDS = ("title", "banner", "abstract", "summary", "executive_summary", "executive_highlights", "insights", "synthesized_conclusions", "data_insights", "decision_evidence", "verdict", "metrics", "caliber",)
_REPORT_COPY_MODELS = ("goods_catalog", "goods_forensics", "peer_compare", "overseas_market",)
_REPORT_MODEL_COPY_FIELDS = ("title", "headline", "heading", "layer", "summary_line", "brief", "hint", "subject", "label", "tag", "interpretation", "body", "subtitle", "banner_note", "dimension", "feature", "evidence", "action", "scope_note", "limit", "methodology", "basis", "summary", "description", "data_scope", "核验维度", "核查结果",)
_PREVIOUS_REPORT_WORDING = {
    "上架时间分布差异既反映产品迭代周期，也提示条码备案主体归属差异（大型生态企业新品常由关联生态链/子公司备案），研判时需结合集团主体架构复核。": "比较上架日期前，应确认商品条码由母公司、子公司还是其他企业备案。",
    "研判时需结合集团主体架构复核": "应核对条码备案企业与集团的关系",
    "跨境检索命中的海外网店与商品池估算总量，用于衡量出海赛道的整体供给与竞争基数；多页采样反映靠前活跃卖家的结构特征。": "列示按商品关键词检索匹配的境外店铺总数，以及纳入分析的店铺样本。",
    "建议高集中度赛道建议避开头部主力规格切入细分场景，分散赛道可围绕品牌心智与渠道铺货建立先发优势。": "建议按规格与销售平台核对前三品牌的商品分布，再确定样品和试销渠道。",
    "高集中度赛道建议避开头部主力规格切入细分场景，分散赛道可围绕品牌心智与渠道铺货建立先发优势。": "按规格与销售平台核对前三品牌的商品分布，再确定样品和试销渠道。",
    "跟踪新品密集发布窗口及主力 GPC 品类迭代方向，提前研判竞品换代与渠道铺货节奏。": "对照各月上架数量和主要商品类别，并核实新品何时在不同平台销售。",
    "建议对照主力 SKU 核验对应外观与发明专利保护边界，识别自主研发与贴牌经销属性。": "建议核对主要商品的相关专利权人和专利状态，并确认商品生产方。",
    "识别赛道头部品牌集中度（CR3）、关联制造企业与主力 GPC 细分品类": "列出前三品牌合计占比（CR3）、相关制造企业和主要商品类别",
    "基于多页实采商品目录、上架时间分布、渠道分布与商标与专利综合研判": "列示商品目录、上架日期、销售平台、商标和专利记录",
    "（结合商品矩阵研判研发自产 vs 贴牌贸易属性）": "",
    "在售商品/品牌与商标护城河对照": "在售商品、品牌及商标对照",
    "开展海外选品与销量口碑分层研究": "整理境外店铺、销量与评价记录",
    "在售商品/品牌与商标情况对照": "在售商品、品牌及商标对照",
    "商品技术壁垒与专利底座核验": "商品与专利权属核查",
    "可穿透关联国内实体企业": "可核对其境内经营主体",
    "中国卖家与国内主体穿透": "中国卖家及境内经营主体",
    "本报告针对跨境赛道": "本报告按商品关键词",
    "分析对象为跨境出海赛道": "境外商品检索关键词为",
    "跨境出海赛道": "跨境商品关键词",
    "识别出海赛道": "比较境外销售渠道",
    "研判主题": "核查事项",
    "五维商品产品力与商标与专利雷达": "商品与知识产权五项指标对比",
    "多企商品矩阵与护城河横向对标": "多企业商品与知识产权对比",
    "竞品商品矩阵与护城河对标看板": "竞争企业商品与知识产权对比",
    "竞品商品矩阵与护城河对标专报": "竞争企业商品与知识产权比较报告",
    "剖析硬科技与消费品护城河差异": "比较各企业的专利类别分布",
    "多企全景实力矩阵与可视化对比": "各企业商品与渠道指标对比",
    "核心决策研判与竞争结构分析": "商品及价格分布",
    "专利商标护城河全景横向对标": "专利与商标对比",
    "竞品商品与护城河对标速报": "竞争企业商品与知识产权摘要",
    "商标/专利护城河核验": "商标与专利权属核验",
    "研发专利与品牌护城河": "专利与品牌商标",
    "专利与商标护城河": "专利与商标",
    "研发/商标护城河": "专利与商标",
    "SKU 上新节奏": "SKU 上架时间",
    "知识产权护城河": "知识产权情况",
    "品牌知产护城河": "品牌商标与专利",
    "专利商标护城河": "专利与商标",
    "自主护城河核验": "权属核验",
    "有效商标护城河": "有效商标",
    "自主壁垒核验": "权属核验",
    "尼斯全类防线": "尼斯类别覆盖",
    "多企全景实力": "各企业指标对比",
    "四维综合决策": "四项指标对比",
    "知产护城河": "商标与专利",
    "商标护城河": "商标情况",
    "专利护城河": "专利情况",
    "上新波次": "上架时间分布",
    "品牌知产": "品牌商标与专利",
}


def _scrub_user_copy(obj: Any, *, key: str = "", editorial: bool = False, model_copy: bool = False) -> Any:
    if key in (
        "mcp_server", "mcp_servers", "server", "server_name", "server_dir",
        "tool", "tools", "analysis_mode", "keywordType", "schema_version",
        "report_type", "domain", "kind", "path", "url",
    ):
        return obj
    if key == "products" and isinstance(obj, list):
        return [_scrub_user_copy(x, key=key, editorial=editorial, model_copy=model_copy) for x in obj]
    if isinstance(obj, str):
        if editorial or (model_copy and key in _REPORT_MODEL_COPY_FIELDS):
            for previous, current in _PREVIOUS_REPORT_WORDING.items():
                obj = obj.replace(previous, current)
        return sanitize_scope_copy(obj)
    if isinstance(obj, list):
        return [_scrub_user_copy(x, key=key, editorial=editorial, model_copy=model_copy) for x in obj]
    if isinstance(obj, dict):
        return {
            k: _scrub_user_copy(
                v,
                key=str(k),
                editorial=editorial or (not key and k in _REPORT_COPY_FIELDS),
                model_copy=model_copy or (key == "core_analysis" and k in (*_REPORT_COPY_MODELS, "sections")),
            )
            for k, v in obj.items()
        }
    return obj


def _clean_v2_bundle(payload: Mapping[str, Any]) -> Dict[str, Any]:
    out = _scrub_user_copy(copy.deepcopy(dict(payload)))
    out["schema_version"] = "v2"
    ds = out.setdefault("data_source", {})
    ds.pop("semantic_review", None)
    for k in ("abstract", "summary"):
        if out.get(k):
            out[k] = sanitize_scope_copy(out[k])
    if isinstance(out.get("executive_summary"), list):
        out["executive_summary"] = [sanitize_scope_copy(x) for x in out["executive_summary"]]
    if isinstance(out.get("caliber"), dict) and out["caliber"].get("limit"):
        out["caliber"]["limit"] = sanitize_scope_copy(out["caliber"]["limit"])
    return out


def _purge_retired_files(out_dir: pathlib.Path) -> None:
    for legacy_name in ("report.html", "report.md"):
        leg = out_dir / legacy_name
        if leg.is_file():
            leg.unlink()
    for ext in RETIRED_EXT_GLOBS:
        for old_f in out_dir.glob(ext):
            if old_f.is_file():
                old_f.unlink()


def compile_deliverables(
    payload: Mapping[str, Any],
    output_dir: pathlib.Path,
    *,
    ai_insights: Optional[Mapping[str, Any]] = None,
    emit_pdf: bool = False,
) -> Dict[str, Any]:
    _ = emit_pdf  # Retained as harmless no-op CLI/API parameter under V3 pure Word + data.json spec.
    _ndg_dir = str(pathlib.Path(__file__).resolve().parent)
    if _ndg_dir not in sys.path:
        sys.path.insert(0, _ndg_dir)
    from no_data_guard import abort_if_no_data as _abort_if_no_data
    _abort_if_no_data(payload, domain_slug="goods-skill", domain_label="商品矩阵与零售品类")
    out_dir = pathlib.Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    bundle = _clean_v2_bundle(payload)
    if isinstance(ai_insights, Mapping) and ai_insights:
        bundle = _merge_ai_insights(bundle, _scrub_user_copy(ai_insights))

    from report_evidence import enrich_report
    enrich_report(bundle, "goods")

    scen_mode = resolve_scenario_mode(bundle)
    meta = get_scenario_meta(scen_mode)
    subj = bundle.get("subject") or {}
    core = bundle.setdefault("core_analysis", {})
    if scen_mode in ("enterprise", "market_category") and "goods_catalog" not in core:
        core["goods_catalog"] = build_goods_catalog_model(
            bundle, dry_run=bool((bundle.get("data_source") or {}).get("dry_run"))
        )

    safe_name = _safe_filename(
        str(subj.get("enterprise") or subj.get("keywords") or subj.get("matchKeyword") or subj.get("match_raw") or "企业分析")
    )
    docx_path = out_dir / f"{meta['docx_prefix']}_{safe_name}.docx"

    # Render ECharts SVGs strictly in-memory (ZERO .html files written to disk)
    if scen_mode == "overseas_market":
        in_memory_html = render_overseas_market_html(bundle)
    elif scen_mode == "compare":
        in_memory_html = render_compare_html(bundle)
    else:
        in_memory_html = render_goods_board_html(bundle)

    data_path = out_dir / "data.json"
    deliverables: List[Dict[str, Any]] = [
        {"kind": "docx", "title": f"{meta['docx_prefix']}（Word）", "path": str(docx_path)},
        {"kind": "data_json", "title": "结构化分析数据包", "path": str(data_path)},
    ]
    bundle["deliverables"] = deliverables

    # Keep both files in place until rendering and formatting have finished.
    with TemporaryDirectory(prefix=".goods-build-", dir=out_dir) as staging:
        staged_docx = pathlib.Path(staging) / docx_path.name
        staged_data = pathlib.Path(staging) / data_path.name
        build_goods_scenario_docx(bundle, staged_docx, cockpit_html=in_memory_html)
        from data_insights_engine import build_data_insights as _build_di
        bundle["data_insights"] = _scrub_user_copy(_build_di(bundle), editorial=True)
        staged_data.write_text(json_dumps(bundle, pretty=True), encoding="utf-8")
        from report_layout_flow import apply_institutional_docx_flow as _apply_docx_flow
        _apply_docx_flow(staged_docx, bundle)
        staged_docx.replace(docx_path)
        staged_data.replace(data_path)

    # Name spelling can differ on filesystems that ignore case or normalization.
    for old_dx in out_dir.iterdir():
        if old_dx.suffix.lower() != ".docx":
            continue
        if old_dx.is_symlink():
            old_dx.unlink()
        elif old_dx.is_file() and old_dx != docx_path:
            if old_dx.samefile(docx_path):
                old_dx.rename(docx_path)
            else:
                old_dx.unlink()
    _purge_retired_files(out_dir)

    gate = verify_directory(out_dir)
    return {
        "ok": gate["ok"],
        "output_dir": str(out_dir),
        "ai_insights_applied": bool((bundle.get("data_source") or {}).get("ai_insights_applied")),
        "deliverables": deliverables,
        "verify_gate": gate,
    }


def compile_for_cli(
    payload: Mapping[str, Any],
    output_dir: pathlib.Path,
    *,
    ai_insights: Optional[Mapping[str, Any]] = None,
    emit_pdf: bool = False,
) -> Dict[str, Any]:
    try:
        return compile_deliverables(payload, output_dir, ai_insights=ai_insights, emit_pdf=emit_pdf)
    except GoodsChartError as exc:
        print_json({"ok": False, "error_code": str(exc)})
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="V3 Step 2: Compile data.json (+ optional ai_insights.json) into final Word (.docx) + data.json deliverables."
    )
    parser.add_argument("--input", required=True, help="Input data.json path")
    parser.add_argument("--insights", help="Optional ai_insights.json from host AI agent")
    parser.add_argument("--output-dir", required=True, help="Output directory")
    parser.add_argument("--pdf", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    payload = json.loads(pathlib.Path(args.input).expanduser().resolve().read_text(encoding="utf-8"))
    ai_ins = json.loads(pathlib.Path(args.insights).expanduser().resolve().read_text(encoding="utf-8")) if args.insights else None
    res = compile_for_cli(payload, pathlib.Path(args.output_dir), ai_insights=ai_ins, emit_pdf=args.pdf)
    print_json(res)
    if not res["ok"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
