#!/usr/bin/env python3
"""Bespoke V2 multi-format deliverables for `overseas_market` and `compare` goods scenarios.

Produces four synchronized, self-contained outputs using institutional visual tokens,
offline ECharts SVG pre-rendering (Node.js), and 2x Retina DOCX figures (Playwright):
  1. Flagship Dual-Mode HTML (Interactive Board + native @media print A4/PDF)
  2. Multi-sheet Excel Workbook (.xlsx, 5 sheets including 分页覆盖与数据口径)
  3. Editable Word Report (.docx, institutional cover + embedded 2x Retina figures)
  4. Executive IM Decision Brief (.md)
"""
from __future__ import annotations

import html
import io
import json
import math
import pathlib
import re
import unicodedata
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import docx
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from goods_catalog_model import build_goods_catalog_model
from goods_scenarios import format_catalog_count, get_scenario_meta, resolve_scenario_mode
from static_charts import embed_static_charts
from v2_visual_kit import (
    DOMAIN_GLOSSARY,
    V2_ENHANCE_CSS,
    _extract_caliber,
    highlight_conclusion_html,
    highlight_conclusion_markdown,
    sanitize_scope_copy,
)

# --------------------------------------------------------------------------- #
# Scenario glossaries
# --------------------------------------------------------------------------- #

SCENARIO_GLOSSARY: Dict[str, List[Tuple[str, str]]] = {
    "overseas_market": [
        ("海外市场池总量", "列示按商品关键词检索匹配的境外店铺总数，以及纳入分析的店铺样本。"),
        ("销量分层（高/中/低销量）", "依据平台公开销量等级标签划分的跨境卖家梯队；结合经营状态筛选在营高销量店铺，用于查看各销量等级的在营店铺。"),
        ("口碑四维互补评定", "按平台披露字段并列星级、好评率、评价数和排名分位，比较时注明指标来源。"),
        ("平台集中度（CR3）", "采样跨境店铺中排名前 3 个电商平台合计占比的推算值，用于衡量出海渠道是否高度集中于少数平台。"),
        ("同品类参考价格带校准", "因海外单店实时商品明细存在接口参数边界，叠加同品类零售目录与主力出口制造企业的有效电商标价计算 P25 / 中位价 / P75 作为样本价格参考。"),
        ("中国卖家及境内经营主体", "识别跨境店铺注册或归属为中国卖家的比例，并关联其背后的国内实体企业，辅助供应链寻源与同行对标。"),
    ],
    "compare": [
        ("零售条码与电商商品双口径", "零售条码目录侧重标准备案 SKU、品牌、上架日期与 GPC 分类；电商商品目录侧重线上在售条目与公开标价，两者并行对比更完整。"),
        ("SKU 上架时间（上架日期波次）", "基于商品条码上架日期聚合的年度/月度新品发布分布，用于洞察竞品产品迭代节奏与集中推新窗口。"),
        ("渠道覆盖与开店资历", "汇总企业在天猫、京东、1688、速卖通等国内外平台的店铺矩阵及最早开店时间，比较已披露的开店时间和平台覆盖。"),
        ("品牌组合交叉补全", "优先采信专项品牌库明细，同时融合零售条码实采品牌与国内外店铺品牌列表，列示查到的品牌并标明来源。"),
        ("专利结构与发明占比", "将专利拆解为发明申请、发明授权、实用新型与外观设计四类；各类别的数量和占比分别列示。"),
        ("五维产品力相对得分", "以参与对标企业各维度最大值为 100 分进行相对归一化计算的雷达得分，仅反映对标组内相对强弱而非全行业绝对排名。"),
    ],
}

# --------------------------------------------------------------------------- #
# Shared HTML & Interactive JS Helpers
# --------------------------------------------------------------------------- #

_INTERACTIVE_JS = r"""
function filterTableRows(inputId, bodyId, sel1Id, sel1Col, sel2Id, sel2Col){
  var q = (document.getElementById(inputId) ? document.getElementById(inputId).value : '').trim().toLowerCase();
  var s1 = (sel1Id && document.getElementById(sel1Id)) ? document.getElementById(sel1Id).value : '';
  var s2 = (sel2Id && document.getElementById(sel2Id)) ? document.getElementById(sel2Id).value : '';
  var tbody = document.getElementById(bodyId);
  if(!tbody) return;
  var filtering = !!(q || s1 || s2);
  var shown = 0;
  tbody.querySelectorAll('tr').forEach(function(tr){
    if(tr.classList.contains('empty-row')) return;
    var okQ = !q || tr.textContent.toLowerCase().indexOf(q) >= 0;
    var ok1 = true;
    if(s1 && typeof sel1Col === 'number'){
      var td1 = tr.children[sel1Col];
      ok1 = td1 ? td1.textContent.trim().indexOf(s1) >= 0 : false;
    }
    var ok2 = true;
    if(s2 && typeof sel2Col === 'number'){
      var td2 = tr.children[sel2Col];
      ok2 = td2 ? td2.textContent.trim().indexOf(s2) >= 0 : false;
    }
    var okFold = filtering || tr.getAttribute('data-expanded') === '1' || !tr.classList.contains('row-extra');
    var vis = okQ && ok1 && ok2 && okFold;
    tr.style.display = vis ? 'table-row' : 'none';
    if(vis) shown++;
  });
  var pill = document.getElementById(bodyId + '_cnt');
  if(pill) pill.textContent = '当前显示 ' + shown + ' 条';
}

function toggleFoldRows(bodyId, btn){
  var tbody = document.getElementById(bodyId);
  if(!tbody) return;
  var nextOpen = btn.getAttribute('data-open') !== '1';
  btn.setAttribute('data-open', nextOpen ? '1' : '0');
  tbody.querySelectorAll('tr.row-extra').forEach(function(tr){
    tr.setAttribute('data-expanded', nextOpen ? '1' : '0');
    tr.style.display = nextOpen ? 'table-row' : 'none';
  });
  var tot = btn.getAttribute('data-total') || '';
  var lim = btn.getAttribute('data-limit') || '20';
  btn.textContent = nextOpen ? ('收起至前 ' + lim + ' 条') : ('展开全部 ' + tot + ' 条');
  var vis = 0;
  tbody.querySelectorAll('tr').forEach(function(tr){
    if(!tr.classList.contains('empty-row') && window.getComputedStyle(tr).display !== 'none') vis++;
  });
  var pill = document.getElementById(bodyId + '_cnt');
  if(pill) pill.textContent = '当前显示 ' + vis + ' 条';
}

function exportTableCsv(tableId, filename){
  var tbl = document.getElementById(tableId);
  if(!tbl) return;
  var rows = [];
  tbl.querySelectorAll('tr').forEach(function(tr){
    if(tr.classList.contains('empty-row')) return;
    if(tr.style.display === 'none' && !tr.classList.contains('row-extra')) return;
    var cols = [];
    tr.querySelectorAll('th,td').forEach(function(cell){
      var t = (cell.textContent || '').replace(/\s+/g, ' ').trim().replace(/"/g, '""');
      cols.push('"' + t + '"');
    });
    if(cols.length) rows.push(cols.join(','));
  });
  var blob = new Blob(['\uFEFF' + rows.join('\n')], {type: 'text/csv;charset=utf-8;'});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  setTimeout(function(){ URL.revokeObjectURL(a.href); a.remove(); }, 300);
}

(function(){
  if(typeof echarts === 'undefined' || typeof handaasChartOption !== 'function') return;
  var charts = [];
  document.querySelectorAll('.chart-frame').forEach(function(frame){
    var c = frame.querySelector('.chart-canvas');
    if(!c) return;
    try{
      var spec = JSON.parse(c.getAttribute('data-spec') || 'null');
      var opt = handaasChartOption(spec);
      if(!opt) return;
      var inst = echarts.init(c);
      inst.setOption(opt);
      frame.setAttribute('data-chart-state', 'ready');
      charts.push(inst);
    }catch(e){}
  });
  if(charts.length){
    window.addEventListener('resize', function(){
      charts.forEach(function(ch){ try{ ch.resize(); }catch(e){} });
    });
  }
})();
"""


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else "-"), quote=True)


def _chart_card(title: str, subtitle: str, spec: Mapping[str, Any]) -> str:
    spec_json = html.escape(json.dumps(spec, ensure_ascii=False), quote=True)
    sub = f'<div class="chart-sub">{_esc(subtitle)}</div>' if subtitle else ""
    return (
        '<div class="chart-card">'
        f'<div class="panel-title"><span>{_esc(title)}</span><span class="badge">图表</span></div>'
        f'{sub}'
        f'<div class="chart-canvas" data-chart="{_esc(spec.get("type", "bar"))}" data-spec="{spec_json}"></div>'
        '</div>'
    )


def _sec_head(num: str, title: str, subtitle: str, badge: str) -> str:
    sub_html = f'<p class="bv-sec-sub">{_esc(subtitle)}</p>' if subtitle else ""
    return (
        '<div class="bv-sec-head"><div>'
        f'<div class="bv-sec-title-row"><span class="bv-sec-num">{_esc(num)}</span><h2 class="bv-sec-h2">{_esc(title)}</h2></div>'
        f'{sub_html}'
        f'</div><span class="v2-badge">{_esc(badge)}</span></div>'
    )


def _exec_strip_html(cards: Sequence[Mapping[str, Any]], gen_date: str, pill: str) -> str:
    parts = []
    for c in cards[:4]:
        tone = str(c.get("tone") or "navy")
        cls = f"exec-card tone-{tone}" if tone in ("accent", "warn", "ok", "risk") else "exec-card"
        parts.append(
            f'<article class="{cls}">'
            f'<div class="exec-head"><span class="exec-tag">{_esc(c.get("tag", "核心结论"))}</span>'
            f'<strong class="exec-title">{_esc(c.get("title", ""))}</strong></div>'
            f'<div class="exec-body">{highlight_conclusion_html(c.get("body", ""))}</div>'
            '</article>'
        )
    return (
        '<section class="exec-strip" id="v2-exec">'
        '<div class="exec-strip-head">'
        f'<span class="exec-strip-pill">{_esc(pill)}</span>'
        f'<span class="exec-strip-meta">数据生成日期：{_esc(gen_date)} ｜ 多维结构化核验</span>'
        '</div>'
        f'<div class="exec-grid">{"".join(parts)}</div>'
        '</section>'
    )


def _caliber_section_html(cf: Mapping[str, Any]) -> str:
    pts = [str(p).strip() for p in (cf.get("attention_points") or []) if str(p).strip()]
    if not pts:
        pts = ["本报告基于公开可查电商与商品登记数据形成，仅反映当前采样时点客观分布，重大选品与定价决策请结合实时前台数据复核。"]
    attn_cards = "".join(
        f'<div class="bv-attn-item"><span class="bv-attn-num">{i:02d}</span><span>{highlight_conclusion_html(pt)}</span></div>'
        for i, pt in enumerate(pts, start=1)
    )
    return (
        '<section class="v2-sec" id="v2-caliber">'
        + _sec_head("01", "口径与边界", "明确本次分析的数据范围、公开参考依据以及阅读与使用边界。", "数据范围 · 参考依据 · 注意事项")
        + '<div class="bv-bento-caliber">'
        + '<div class="bv-cal-top">'
        + f'<div class="bv-cal-box"><div class="bv-cal-k">数据范围</div><div class="bv-cal-v">{highlight_conclusion_html(cf.get("data_scope") or "-")}</div></div>'
        + f'<div class="bv-cal-box ref"><div class="bv-cal-k">参考依据</div><div class="bv-cal-v">{highlight_conclusion_html(cf.get("reference_basis") or "-")}</div></div>'
        + '</div>'
        + f'<div class="bv-cal-attn"><div class="bv-cal-k">需要注意的点</div><div class="bv-attn-grid">{attn_cards}</div></div>'
        + '</div></section>'
    )


def _hygiene_section_html(hyg: Mapping[str, Any]) -> str:
    raw_c = int(hyg.get("raw_records") or hyg.get("raw_count") or 0)
    cln_c = int(hyg.get("clean_records") or hyg.get("clean_count") or 0)
    ded_c = int(hyg.get("dedup_removed") or 0)
    ano_c = int(hyg.get("anomaly_count") or 0)
    funnel = (
        '<div class="bv-funnel">'
        f'<div class="bv-fcard"><div class="bv-flbl">原始采集记录</div><div class="bv-fval">{raw_c} 条</div></div>'
        f'<div class="bv-fcard ok"><div class="bv-flbl">清洗有效可用</div><div class="bv-fval">{cln_c} 条</div></div>'
        f'<div class="bv-fcard info"><div class="bv-flbl">去重归并拦截</div><div class="bv-fval">{ded_c} 条</div></div>'
        f'<div class="bv-fcard warn"><div class="bv-flbl">校准/标记异常</div><div class="bv-fval">{ano_c} 处</div></div>'
        '</div>'
    )
    fa = [x for x in (hyg.get("findings_and_actions") or []) if isinstance(x, Mapping)]
    if not fa:
        fa = [{"问题类型": "核查总览", "发现情况": sanitize_scope_copy(hyg.get("summary_text") or "核查通过"), "处理方式": "全部有效记录已按统一口径清洗入账。"}]
    cards = "".join(
        '<article class="bv-issue-card">'
        f'<div class="bv-issue-head"><span class="bv-issue-title">{_esc(it.get("问题类型") or "数据核查")}</span><span class="bv-issue-badge">已核查处理</span></div>'
        f'<div class="bv-issue-find"><strong>发现情况：</strong>{highlight_conclusion_html(it.get("发现情况") or "-")}</div>'
        f'<div class="bv-issue-fix"><strong>处理方式：</strong>{highlight_conclusion_html(it.get("处理方式") or "-")}</div>'
        '</article>'
        for it in fa
    )
    return (
        '<section class="v2-sec" id="v2-issues">'
        + _sec_head("02", "数据问题发现以及处理方式", sanitize_scope_copy(hyg.get("summary_text") or "已完成多页去重与异常标价核查。"), "透明披露 · 自动净化")
        + funnel
        + f'<div class="bv-issue-grid">{cards}</div>'
        + '</section>'
    )


def _glossary_section_html(glossary: Sequence[Tuple[str, str]], target: str, subtitle_tag: str, gen_date: str) -> str:
    items = "".join(
        f'<div class="bv-gloss-item"><div class="bv-gloss-term">{_esc(t)}</div><div class="bv-gloss-def">{_esc(d)}</div></div>'
        for t, d in glossary
    )
    return (
        '<section class="v2-sec" id="v2-glossary">'
        + _sec_head("注释", "指标口径与专业术语注释", "对本报告涉及的专业统计口径、分层规则与符号约定做统一解释，便于业务与管理层准确解读。", "阅读说明与术语表")
        + f'<div class="bv-gloss-grid">{items}</div>'
        + '</section>'
        + f'<footer class="v2-print-footer">{_esc(target)} · {_esc(subtitle_tag)}（A4 打印视图） · 生成日期 {_esc(gen_date)}</footer>'
    )


def _html_shell(
    *,
    doc_title: str,
    hero_title: str,
    hero_pill: str,
    hero_sub: str,
    nav_links: Sequence[Tuple[str, str]],
    body_html: str,
) -> str:
    vendor_path = pathlib.Path(__file__).resolve().parents[1] / "assets" / "vendor" / "echarts.min.js"
    vendor_js = vendor_path.read_text(encoding="utf-8") if vendor_path.exists() else ""
    nav_html = (
        '<nav class="v2-quicknav" aria-label="板块直达"><div class="v2-quicknav-in">'
        '<span style="font-size:11.5px;font-weight:700;color:var(--muted);">板块直达：</span>'
        + "".join(f'<a class="v2-qlink" href="{h}">{_esc(l)}</a>' for h, l in nav_links)
        + '</div></nav>'
    )
    doc = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(doc_title)}</title>
<style>
:root {{
  --bg:#f4f7fb; --card:#ffffff; --ink:#0f172a; --muted:#64748b;
  --navy:#0f3a6e; --accent:#0284c7; --border:#dbe5f0; --badge:#e8f2fc; --badge-fg:#0b4f94;
}}
body.theme-dark {{
  --bg:#09111f; --card:#101c30; --ink:#e2e8f0; --muted:#94a3b8;
  --navy:#1d4ed8; --accent:#38bdf8; --border:#1e304d; --badge:#172b4d; --badge-fg:#93c5fd;
}}
*{{box-sizing:border-box;}}
html{{scroll-behavior:smooth;}}
body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;background:var(--bg);color:var(--ink);line-height:1.55;}}
.topbar{{background:linear-gradient(120deg,#082040,#0f4c81 62%,#0284c7);color:#fff;padding:20px 26px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:14px;}}
.topbar-title-row{{display:flex;align-items:center;gap:10px;flex-wrap:wrap;}}
.topbar h1{{margin:0;font-size:21px;letter-spacing:.2px;}}
.hero-pill{{background:rgba(255,255,255,.16);border:1px solid rgba(255,255,255,.32);color:#fff;padding:2px 10px;border-radius:999px;font-size:11px;font-weight:700;}}
.sub{{font-size:12px;opacity:.9;margin-top:5px;}}
.actions{{display:flex;gap:8px;flex-wrap:wrap;}}
.btn{{border:1px solid rgba(255,255,255,.35);background:rgba(255,255,255,.12);color:#fff;padding:7px 12px;border-radius:6px;cursor:pointer;font-size:12px;font-weight:600;}}
.btn:hover{{background:rgba(255,255,255,.24);}}
.btn-primary{{background:#ffffff;color:#0b2952;border-color:#ffffff;font-weight:700;}}
.btn-mini{{border:1px solid var(--border);background:var(--bg);color:var(--ink);padding:4px 10px;border-radius:6px;cursor:pointer;font-size:12px;font-weight:600;}}
.btn-mini:hover{{background:var(--navy);color:#fff;border-color:var(--navy);}}
.wrap{{max-width:1380px;margin:0 auto;padding:18px 20px 44px;display:flex;flex-direction:column;gap:16px;}}
.kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(205px,1fr));gap:12px;}}
.kpi{{background:var(--card);border:1px solid var(--border);border-top:3px solid var(--navy);border-radius:10px;padding:13px 15px;}}
.kpi .label{{font-size:12px;color:var(--muted);font-weight:600;}}
.kpi .val{{font-size:20px;font-weight:800;color:var(--navy);margin:4px 0;font-variant-numeric:tabular-nums;}}
body.theme-dark .kpi .val{{color:var(--accent);}}
.kpi .hint{{font-size:11.5px;color:var(--muted);line-height:1.45;}}
.chart-grid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;}}
@media (max-width:920px){{.chart-grid{{grid-template-columns:1fr;}}}}
.chart-card,.card{{background:var(--card);border:1px solid var(--border);border-radius:11px;padding:15px 18px;scroll-margin-top:56px;}}
.panel-title{{font-weight:700;color:var(--navy);font-size:14px;margin-bottom:8px;border-bottom:2px solid var(--border);padding-bottom:6px;display:flex;justify-content:space-between;align-items:center;gap:8px;}}
body.theme-dark .panel-title{{color:var(--accent);}}
.chart-sub{{font-size:11.5px;color:var(--muted);margin:-2px 0 8px;}}
.chart-canvas{{width:100%;height:300px;}}
.filter-bar{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px;}}
.filter-bar input[type="search"],.filter-bar select{{padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--card);color:var(--ink);font-size:12.5px;}}
.filter-bar input[type="search"]{{min-width:220px;}}
.cnt-pill{{font-size:11.5px;color:var(--muted);margin-left:auto;}}
table{{width:100%;border-collapse:collapse;font-size:12.5px;}}
th{{background:var(--navy);color:#fff;text-align:left;padding:8px 10px;font-weight:600;white-space:nowrap;}}
td{{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top;}}
tbody tr:nth-child(even){{background:rgba(148,163,184,.05);}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;background:var(--badge);color:var(--badge-fg);font-size:11px;font-weight:600;white-space:nowrap;}}
.pill-ok{{display:inline-block;padding:2px 8px;border-radius:999px;background:#dcfce7;color:#166534;font-size:11px;font-weight:700;white-space:nowrap;}}
.pill-warn{{display:inline-block;padding:2px 8px;border-radius:999px;background:#fef3c7;color:#92400e;font-size:11px;font-weight:700;white-space:nowrap;}}
.pill-risk{{display:inline-block;padding:2px 8px;border-radius:999px;background:#fee2e2;color:#b91c1c;font-size:11px;font-weight:700;white-space:nowrap;}}
.kw-wrap{{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px;}}
.kw-chip{{background:var(--badge);color:var(--badge-fg);padding:4px 10px;border-radius:999px;font-size:12px;font-weight:600;border:1px solid var(--border);}}
.row-extra{{display:none;}}tr.row-extra[data-expanded="1"],tr.row-extra[data-open="1"]{{display:table-row;}}
.num-col{{text-align:right;font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap;}}
{V2_ENHANCE_CSS}
@media print{{
  .btn-mini{{display:none !important;}}
  .chart-grid{{grid-template-columns:repeat(2,minmax(0,1fr)) !important;gap:10px !important;}}
  .chart-frame{{height:240px !important;}}
  .row-extra{{display:table-row !important;}}
}}
</style>
</head>
<body>
<header class="topbar">
  <div>
    <div class="topbar-title-row">
      <h1>{_esc(hero_title)}</h1>
      <span class="hero-pill">{_esc(hero_pill)}</span>
    </div>
    <div class="sub">{_esc(hero_sub)}</div>
  </div>
  <div class="actions">
    <button class="btn" onclick="document.body.classList.toggle('theme-dark')">深浅切换</button>
    <button class="btn btn-primary" onclick="window.print()">打印 / 导出 PDF</button>
  </div>
</header>
{nav_html}
<main class="wrap">
{body_html}
</main>
<script>{vendor_js}</script>
<script>{_INTERACTIVE_JS}</script>
</body>
</html>"""
    return embed_static_charts(doc, vendor_path)


# --------------------------------------------------------------------------- #
# 1A. Flagship HTML — Overseas Cross-Border Market (`overseas_market`)
# --------------------------------------------------------------------------- #

def render_overseas_market_html(payload: Mapping[str, Any]) -> str:
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    m = core.get("overseas_market") or {}
    kw = str(m.get("keyword") or "跨境选品")
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    kpis_html = "".join(
        f'<div class="kpi"><div class="label">{_esc(k["label"])}</div>'
        f'<div class="val">{_esc(k["value"])}</div>'
        f'<div class="hint">{_esc(k["hint"])}</div></div>'
        for k in (m.get("kpis") or [])
    )

    charts: List[str] = []
    sdist = list(m.get("sales_level_dist") or [])
    if sdist:
        charts.append(_chart_card(
            "跨境店铺销量等级分层（高/中/低销量）",
            f"有效样本 {m.get('sample_count', 0)} 家跨境网店的销量梯队分布",
            {"type": "pie", "donut": True, "data": [{"name": x["level"], "value": int(x["count"])} for x in sdist]},
        ))
    pdist = list(m.get("platform_dist") or [])
    if pdist:
        rev_p = pdist[:8][::-1]
        charts.append(_chart_card(
            "跨境电商平台集中度分布 TOP8",
            f"覆盖 {len(pdist)} 个平台，CR3 约 {m.get('platform_cr3_pct', 0):.1f}%",
            {"type": "bar", "orient": "h", "names": [x["platform"] for x in rev_p], "values": [int(x["count"]) for x in rev_p], "unit": "家"},
        ))
    fdist = list(m.get("favorable_rate_dist") or [])
    if fdist:
        charts.append(_chart_card(
            "跨境口碑好评率分层分布",
            f"平均好评率 {m.get('avg_favorable_pct')}%（已披露星级均 {m.get('avg_star') or '-'}★）" if m.get("avg_favorable_pct") else "按跨境平台公开好评率分层统计",
            {"type": "bar", "orient": "v", "names": [x["bucket"] for x in fdist], "values": [int(x["count"]) for x in fdist], "unit": "家"},
        ))
    sites = list(m.get("site_dist") or [])
    if sites:
        rev_s = sites[:8][::-1]
        charts.append(_chart_card(
            "重点海外国家站点分布 TOP8",
            "按已披露国家/地区站点统计，识别主力目标出海市场",
            {"type": "bar", "orient": "h", "names": [x["site"] for x in rev_s], "values": [int(x["count"]) for x in rev_s], "unit": "家"},
        ))
    pbands = list(m.get("price_bands") or [])
    pq = dict(m.get("price_quartiles") or {})
    if pbands:
        charts.append(_chart_card(
            "同品类参考价格带分布（出口制造厂商电商标价）",
            f"有效标价 {pq.get('n', 0)} 条｜中位价 ¥{pq.get('median', 0):,.1f}｜P25–P75 ¥{pq.get('p25', 0):,.0f}–¥{pq.get('p75', 0):,.0f}",
            {"type": "bar", "orient": "v", "names": [b["band"] for b in pbands], "values": [int(b["count"]) for b in pbands], "unit": "条"},
        ))

    # Price quartile summary card
    pq_html = ""
    if pq and pq.get("n", 0) >= 2:
        pq_html = (
            '<div class="card"><div class="panel-title"><span>同品类参考价格四分位锚点（元）</span><span class="badge">出口厂商标价校准</span></div>'
            '<table><thead><tr><th>有效标价样本</th><th>最低价</th><th>P25 下四分位</th><th>中位价 (P50)</th><th>样本均价</th><th>P75 上四分位</th><th>最高价</th><th>四分位距 (IQR)</th></tr></thead>'
            f'<tbody><tr><td><strong>{pq["n"]} 条</strong></td><td>¥{pq["min"]:,.1f}</td><td>¥{pq["p25"]:,.1f}</td>'
            f'<td><strong>¥{pq["median"]:,.1f}</strong></td><td>¥{pq["mean"]:,.1f}</td><td>¥{pq["p75"]:,.1f}</td>'
            f'<td>¥{pq["max"]:,.1f}</td><td>¥{pq["iqr"]:,.1f}</td></tr></tbody></table></div>'
        )

    # Star & Rating stratification + Hot Keywords card
    star_rows_html = "".join(
        f'<tr><td><strong>{_esc(x["bucket"])}</strong></td><td class="num-col">{x["count"]} 家</td><td class="num-col">{_esc(x["share_pct"])}</td></tr>'
        for x in (m.get("star_level_dist") or [])
    ) or '<tr class="empty-row"><td colspan="3">当前平台样本暂未披露独立星级分布。</td></tr>'
    kw_chips = "".join(
        f'<span class="kw-chip">{_esc(x["keyword"])} ({x["count"]})</span>'
        for x in (m.get("hot_keywords") or [])[:12]
    ) or '<span class="kw-chip">暂无高频热词提取</span>'

    strat_card = (
        '<div class="chart-grid">'
        '<div class="card"><div class="panel-title"><span>星级评分布局（Star Level）</span><span class="badge">精准星级</span></div>'
        f'<table><thead><tr><th>星级档位</th><th>店铺数</th><th>样本占比</th></tr></thead><tbody>{star_rows_html}</tbody></table></div>'
        '<div class="card"><div class="panel-title"><span>出海热销词与切入卖点词频</span><span class="badge">选品线索</span></div>'
        f'<div class="chart-sub">提取自跨境在营店铺主营商品标签，高频词反映海外消费者高频搜索细分规格</div><div class="kw-wrap">{kw_chips}</div></div>'
        '</div>'
    )

    # Benchmark stores table
    bm_list = list(m.get("benchmark_stores") or [])
    bm_rows = []
    for idx, s in enumerate(bm_list, start=1):
        sl_cls = "pill-ok" if s["sales_level"] == "高销量" else ("pill-warn" if s["sales_level"] == "中等销量" else "badge")
        bm_rows.append(
            f'<tr><td class="num-col">{idx}</td>'
            f'<td><strong>{_esc(s["store_name"])}</strong></td>'
            f'<td><span class="badge">{_esc(s["platform"])}</span></td>'
            f'<td>{_esc(s["site"])}</td>'
            f'<td><span class="{sl_cls}">{_esc(s["sales_level"])}</span></td>'
            f'<td>{_esc(s["star_display"])} / {_esc(s["fav_display"])}</td>'
            f'<td class="num-col">{s["eval_count"]:,}</td>'
            f'<td>{_esc(s["rank_percent"])}</td>'
            f'<td>{_esc(s["hot_products"])}</td>'
            f'<td>{_esc(s["enterprise_name"])}</td></tr>'
        )
    bm_tbody = "".join(bm_rows) or '<tr class="empty-row"><td colspan="10">当前检索条件未匹配到标杆店铺记录。</td></tr>'

    # Reference SKU table
    rskus = list(m.get("reference_skus") or [])
    rsku_rows = "".join(
        f'<tr><td class="num-col">{i}</td><td><strong>{_esc(r["name"])}</strong></td><td>{_esc(r["brand"])}</td>'
        f'<td>{_esc(r["enterprise"])}</td><td class="num-col"><code>{_esc(r["price_display"])}</code></td>'
        f'<td><span class="badge">{_esc(r["tier"])}</span></td></tr>'
        for i, r in enumerate(rskus[:30], start=1)
    ) or '<tr class="empty-row"><td colspan="6">当前未采集到同品类公开参考标价样本。</td></tr>'

    # All overseas stores interactive ledger
    all_stores = list(m.get("all_stores") or [])
    plat_opts = "".join(f'<option value="{_esc(p["platform"])}">{_esc(p["platform"])} ({p["count"]})</option>' for p in pdist)
    sales_opts = "".join(f'<option value="{_esc(s["level"])}">{_esc(s["level"])} ({s["count"]})</option>' for s in sdist)
    all_rows_html = []
    fold_lim = 20
    for idx, s in enumerate(all_stores, start=1):
        extra = ' class="row-extra"' if idx > fold_lim else ""
        op_cls = "pill-ok" if s["op_status_code"] == 1 else ("pill-risk" if s["op_status_code"] == 0 else "badge")
        all_rows_html.append(
            f'<tr{extra}><td class="num-col">{idx}</td>'
            f'<td><strong>{_esc(s["store_name"])}</strong></td>'
            f'<td><span class="badge">{_esc(s["platform"])}</span></td>'
            f'<td>{_esc(s["site"])}</td>'
            f'<td>{_esc(s["sales_level"])}</td>'
            f'<td>{_esc(s["star_display"])} / {_esc(s["fav_display"])}</td>'
            f'<td><span class="{op_cls}">{_esc(s["op_status"])}</span></td>'
            f'<td>{_esc(s["seller_region"])}</td>'
            f'<td>{_esc(s["enterprise_name"])}</td></tr>'
        )
    all_tbody = "".join(all_rows_html) or '<tr class="empty-row"><td colspan="9">当前检索未返回海外跨境网店明细。</td></tr>'
    fold_btn = (
        f'<button class="btn-mini" type="button" data-open="0" data-total="{len(all_stores)}" data-limit="{fold_lim}" '
        f'onclick="toggleFoldRows(\'ovAllBody\', this)">展开全部 {len(all_stores)} 条</button>'
        if len(all_stores) > fold_lim else ""
    )

    body_html = "\n".join([
        _exec_strip_html(m.get("executive_highlights") or [], gen_date, "境外店铺与商品概况"),
        _caliber_section_html(m.get("caliber_formal") or {}),
        _hygiene_section_html(m.get("data_hygiene") or {}),
        '<section class="v2-sec" id="v2-overview">'
        + _sec_head("03", "跨境市场分层与平台渠道全景", f"海外市场池约 {m.get('overseas_total', 0):,} 家，多页实采去重 {m.get('sample_count', 0)} 家跨境网店与同品类参考标价校准。", "销量分级 · 口碑星级 · 平台站点")
        + f'<div class="kpi-grid">{kpis_html}</div>'
        + f'<div class="chart-grid" style="margin-top:14px;">{"".join(charts)}</div>'
        + f'<div style="margin-top:14px;">{pq_html}</div>'
        + f'<div style="margin-top:14px;">{strat_card}</div>'
        + '</section>',
        '<section class="v2-sec" id="v2-benchmark">'
        + _sec_head("04", "高销量·高口碑标杆选品池", "自动剔除停业店铺，按销量等级、好评/星级、评价规模与头部排名综合排序，直供跨境运营与供应链对标。", f"锁定 {len(bm_list)} 家标杆")
        + '<div class="filter-bar">'
        + '<input id="bmSearch" type="search" placeholder="搜索标杆店铺 / 平台 / 热销词 / 国内主体..." oninput="filterTableRows(\'bmSearch\',\'bmBody\')">'
        + f'<button class="btn-mini" type="button" onclick="exportTableCsv(\'bmTable\',\'{_esc(kw)}_标杆跨境选品池.csv\')">导出标杆 CSV</button>'
        + f'<span class="cnt-pill" id="bmBody_cnt">当前显示 {len(bm_list)} 条</span></div>'
        + '<div style="overflow-x:auto;"><table id="bmTable"><thead><tr><th>#</th><th>跨境店铺名称</th><th>平台</th><th>站点</th><th>销量等级</th><th>星级 / 好评率</th><th>评价数</th><th>排名分位</th><th>主营热销词</th><th>关联国内企业</th></tr></thead>'
        + f'<tbody id="bmBody">{bm_tbody}</tbody></table></div></section>',
        '<section class="v2-sec" id="v2-ledger">'
        + _sec_head("05", "同品类参考标价 SKU 与全量跨境样本台账", "分别呈现出口制造企业有效标价样本及多页采样的全量跨境网店明细，支持按平台与销量等级实时筛选。", f"参考标价 {len(rskus)} 条 · 跨境样本 {len(all_stores)} 家")
        + '<div class="panel-title"><span>一、同品类出口制造企业参考标价 SKU（按价位升序）</span><span class="badge">价格带锚点</span></div>'
        + '<div style="overflow-x:auto;margin-bottom:16px;"><table><thead><tr><th>#</th><th>商品名称</th><th>品牌</th><th>制造/品牌企业</th><th>参考标价</th><th>价位档位</th></tr></thead>'
        + f'<tbody>{rsku_rows}</tbody></table></div>'
        + '<div class="panel-title"><span>二、全量跨境店铺采样明细台账</span><span class="badge">可筛选 / 导出</span></div>'
        + '<div class="filter-bar">'
        + '<input id="ovAllSearch" type="search" placeholder="搜索店铺 / 站点 / 国内企业..." oninput="filterTableRows(\'ovAllSearch\',\'ovAllBody\',\'ovPlatSel\',2,\'ovSalesSel\',4)">'
        + f'<select id="ovPlatSel" onchange="filterTableRows(\'ovAllSearch\',\'ovAllBody\',\'ovPlatSel\',2,\'ovSalesSel\',4)"><option value="">全部跨境平台</option>{plat_opts}</select>'
        + f'<select id="ovSalesSel" onchange="filterTableRows(\'ovAllSearch\',\'ovAllBody\',\'ovPlatSel\',2,\'ovSalesSel\',4)"><option value="">全部销量等级</option>{sales_opts}</select>'
        + fold_btn
        + f'<button class="btn-mini" type="button" onclick="exportTableCsv(\'ovAllTable\',\'{_esc(kw)}_全量跨境店铺台账.csv\')">导出全量 CSV</button>'
        + f'<span class="cnt-pill" id="ovAllBody_cnt">当前显示 {min(len(all_stores), fold_lim)} 条</span></div>'
        + '<div style="overflow-x:auto;"><table id="ovAllTable"><thead><tr><th>#</th><th>店铺名称</th><th>跨境平台</th><th>目标站点</th><th>销量等级</th><th>星级 / 好评率</th><th>经营状态</th><th>卖家地区</th><th>关联国内企业</th></tr></thead>'
        + f'<tbody id="ovAllBody">{all_tbody}</tbody></table></div></section>',
        _glossary_section_html(SCENARIO_GLOSSARY["overseas_market"], kw, "跨境海外选品与渠道格局分析", gen_date),
    ])

    return _html_shell(
        doc_title=f"{kw} · 跨境海外选品与渠道格局看板",
        hero_title=f"{kw} · 跨境海外选品与销量口碑分层看板",
        hero_pill="跨境海外选品 · 多页分层分析",
        hero_sub=f"海外市场池约 {m.get('overseas_total', 0):,} 家 ｜ 实采去重 {m.get('sample_count', 0)} 家跨境店铺 ｜ 覆盖 {len(pdist)} 个平台 ｜ 生成日期 {gen_date}",
        nav_links=[
            ("#v2-exec", "主要发现"),
            ("#v2-caliber", "口径与边界"),
            ("#v2-issues", "数据问题与处理"),
            ("#v2-overview", "分层图表"),
            ("#v2-benchmark", "标杆选品池"),
            ("#v2-ledger", "SKU与全量台账"),
            ("#v2-glossary", "术语注释"),
        ],
        body_html=body_html,
    )


# --------------------------------------------------------------------------- #
# 1B. Flagship HTML — Multi-Peer Comparison (`compare`)
# --------------------------------------------------------------------------- #

def render_compare_html(payload: Mapping[str, Any]) -> str:
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    m = core.get("peer_compare") or {}
    sname = str(m.get("subject_name") or "多企业商品对标")
    peers = list(m.get("peers") or [])
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    kpis_html = "".join(
        f'<div class="kpi"><div class="label">{_esc(k["label"])}</div>'
        f'<div class="val">{_esc(k["value"])}</div>'
        f'<div class="hint">{_esc(k["hint"])}</div></div>'
        for k in (m.get("kpis") or [])
    )

    charts: List[str] = []
    if peers:
        # 1. SKU Scale Comparison (retail vs ecommerce)
        charts.append(_chart_card(
            "多企商品目录披露量（零售条码与电商目录）",
            "分别呈现各主体在零售和电商目录的披露记录数",
            {
                "type": "bar",
                "orient": "v",
                "names": [p["short_name"] for p in peers],
                "series": [
                    {"name": "零售条码商品总量", "data": [p["retail_total"] for p in peers]},
                    {"name": "电商商品目录总量", "data": [p["ecom_total"] for p in peers]},
                ],
                "unit": "条",
            },
        ))

        # 2. SKU Launch Cadence by Year (commodityListedDate)
        launch_yrs = list(m.get("shared_launch_years") or [])
        if launch_yrs:
            charts.append(_chart_card(
                "SKU 上架时间年度波次对比（基于上架日期样本）",
                "对比各主体多页零售条码样本的有效上架年份分布，识别新品密集发布窗口",
                {
                    "type": "line",
                    "x": launch_yrs,
                    "area": True,
                    "series": [
                        {"name": p["short_name"], "data": [int(p["launch_year_map"].get(y, 0)) for y in launch_yrs]}
                        for p in peers
                    ],
                    "unit": "款",
                },
            ))

        # 3. Patent Structure Comparison (4 patent types)
        charts.append(_chart_card(
            "研发专利四类结构对比（技术壁垒 vs 工业设计）",
            "对比发明申请、发明授权、实用新型与外观设计专利储备，比较各企业的专利类别分布",
            {
                "type": "bar",
                "orient": "v",
                "names": ["发明申请", "发明授权", "实用新型", "外观设计"],
                "series": [
                    {
                        "name": p["short_name"],
                        "data": [
                            int(p["patent"]["invention_app"]),
                            int(p["patent"]["invention_lic"]),
                            int(p["patent"]["utility_model"]),
                            int(p["patent"]["appearance_design"]),
                        ],
                    }
                    for p in peers
                ],
                "unit": "件",
            },
        ))

        # 4. Patent Annual Application Trend OR Trademark Moat Comparison
        pat_yrs = list(m.get("shared_patent_years") or [])
        if len(pat_yrs) >= 2:
            charts.append(_chart_card(
                "近年公开专利年度申请趋势对比",
                "追踪 2020 年以来各方研发投入持续性与专利产出节奏",
                {
                    "type": "line",
                    "x": pat_yrs,
                    "series": [
                        {"name": p["short_name"], "data": [int(p["patent"]["yearly_app"].get(y, 0)) for y in pat_yrs]}
                        for p in peers
                    ],
                    "unit": "件",
                },
            ))

        # 5. Trademark & Channel Comparison + 5-Dim Radar
        charts.append(_chart_card(
            "品牌商标资产对比（商标总量 vs 有效商标 vs 近一年新增）",
            "衡量品牌防线厚度与近期新品牌/新品类商标注册活跃度",
            {
                "type": "bar",
                "orient": "v",
                "names": ["商标总量", "有效商标", "近一年新增"],
                "series": [
                    {
                        "name": p["short_name"],
                        "data": [int(p["trademark"]["total"]), int(p["trademark"]["valid"]), int(p["trademark"]["this_year"])],
                    }
                    for p in peers
                ],
                "unit": "件",
            },
        ))
        charts.append(_chart_card(
            "五维商品产品力与商标与专利雷达（相对得分）",
            "组内各维度最大值映射为 100 分，直观对比 SKU 体量、渠道、品牌、专利与上新活力",
            {
                "type": "radar",
                "indicators": [
                    {"name": "商品SKU体量", "max": 100},
                    {"name": "渠道布局广度", "max": 100},
                    {"name": "品牌商标矩阵", "max": 100},
                    {"name": "专利研发壁垒", "max": 100},
                    {"name": "近期上新活力", "max": 100},
                ],
                "series": [{"name": p["short_name"], "value": list(p["radar_scores"])} for p in peers],
            },
        ))

    # Full Peer Matrix Table
    peer_rows_html = "".join(
        f'<tr><td><strong>{_esc(p["name"])}</strong></td>'
        f'<td class="num-col">{format_catalog_count(p["retail_total"])} / {format_catalog_count(p["ecom_total"])}</td>'
        f'<td>{_esc(p["price_median_display"])}<br><span style="color:var(--muted);font-size:11px;">{_esc(p["price_range_display"])}</span></td>'
        f'<td>峰值 {_esc(p["launch_cadence"]["peak_period"])} ({p["launch_cadence"]["peak_count"]}款)<br><span style="color:var(--muted);font-size:11px;">跨度 {_esc(p["launch_cadence"]["earliest_date"])}~{_esc(p["launch_cadence"]["latest_date"])}</span></td>'
        f'<td><strong>{p["total_store_count"]} 店</strong>（国内{p["domestic_store_count"]}/海外{p["foreign_store_count"]}）<br><span style="color:var(--muted);font-size:11px;">最早 {_esc(p["earliest_store_date"])}｜{_esc(p["longest_tenure_display"])}</span></td>'
        f'<td>{_esc(p["brands_display"])}<br><span style="color:var(--muted);font-size:11px;">{_esc(p["top_gpc_display"])}</span></td>'
        f'<td>专利 <strong>{p["patent"]["total"]:,}</strong>（发明{p["patent"]["invention_pct"]:.1f}%）<br>有效商标 <strong>{p["trademark"]["valid"]:,}</strong>/{p["trademark"]["total"]:,}</td></tr>'
        for p in peers
    ) or '<tr class="empty-row"><td colspan="7">暂无对标企业记录。</td></tr>'

    # Brand & IP Moat Detail Table
    ip_rows_html = "".join(
        f'<tr><td><strong>{_esc(p["short_name"])}</strong></td>'
        f'<td>{_esc(p["brands_display"])}<br><span style="color:var(--muted);font-size:11px;">{_esc(p["brand_source_note"])}</span></td>'
        f'<td class="num-col">{p["patent"]["total"]:,}</td>'
        f'<td class="num-col">{p["patent"]["invention_app"]:,} / {p["patent"]["invention_lic"]:,}</td>'
        f'<td class="num-col">{p["patent"]["utility_model"]:,}</td>'
        f'<td class="num-col">{p["patent"]["appearance_design"]:,}</td>'
        f'<td class="num-col">{p["trademark"]["valid"]:,} / {p["trademark"]["total"]:,}</td>'
        f'<td class="num-col">{p["trademark"]["this_year"]:,}</td>'
        f'<td class="num-col">{p["trademark"]["nice_classes"]} 类</td></tr>'
        for p in peers
    ) or '<tr class="empty-row"><td colspan="9">暂无品牌与知识产权记录。</td></tr>'

    # Channel Tenure Ledger
    ch_ledger = list(m.get("channel_ledger") or [])
    peer_opts = "".join(f'<option value="{_esc(p["short_name"])}">{_esc(p["short_name"])}</option>' for p in peers)
    ch_rows_html = "".join(
        f'<tr><td><strong>{_esc(c["short_name"])}</strong></td>'
        f'<td>{_esc(c["shop_name"])}</td>'
        f'<td><span class="badge">{_esc(c["platform"])}</span></td>'
        f'<td><span class="{"pill-ok" if c["region_type"] == "海外跨境店" else "badge"}">{_esc(c["region_type"])}</span></td>'
        f'<td>{_esc(c["found_time"])}</td>'
        f'<td class="num-col">{_esc(c["tenure_display"])}</td>'
        f'<td>{_esc(c["hot_products"])}</td></tr>'
        for c in ch_ledger
    ) or '<tr class="empty-row"><td colspan="7">当前对标主体未返回公开电商店铺明细。</td></tr>'

    # SKU Ledger
    sku_ledger = list(m.get("sku_ledger") or [])
    fold_lim = 20
    sku_rows_html = []
    for idx, s in enumerate(sku_ledger, start=1):
        extra = ' class="row-extra"' if idx > fold_lim else ""
        sku_rows_html.append(
            f'<tr{extra}><td class="num-col">{idx}</td>'
            f'<td><strong>{_esc(s["short_name"])}</strong></td>'
            f'<td>{_esc(s["name"])}</td>'
            f'<td>{_esc(s["brand"])}</td>'
            f'<td>{_esc(s["gpc"])}</td>'
            f'<td class="num-col"><code>{_esc(s["price_display"])}</code></td>'
            f'<td>{_esc(s["listed_date"])}</td>'
            f'<td><span class="badge">{_esc(s["source"])}</span></td></tr>'
        )
    sku_tbody = "".join(sku_rows_html) or '<tr class="empty-row"><td colspan="8">当前未采集到商品 SKU 样本明细。</td></tr>'
    sku_fold_btn = (
        f'<button class="btn-mini" type="button" data-open="0" data-total="{len(sku_ledger)}" data-limit="{fold_lim}" '
        f'onclick="toggleFoldRows(\'cmpSkuBody\', this)">展开全部 {len(sku_ledger)} 条</button>'
        if len(sku_ledger) > fold_lim else ""
    )

    body_html = "\n".join([
        _exec_strip_html(m.get("executive_highlights") or [], gen_date, "企业商品、商标与专利对比"),
        _caliber_section_html(m.get("caliber_formal") or {}),
        _hygiene_section_html(m.get("data_hygiene") or {}),
        '<section class="v2-sec" id="v2-matrix">'
        + _sec_head("03", "各企业商品与渠道指标对比", f"全面对照 {sname} 的商品体量、上架时间分布、国内外渠道、品牌组合及专利与商标。", "六维横向对标")
        + f'<div class="kpi-grid">{kpis_html}</div>'
        + '<div style="overflow-x:auto;margin-top:14px;"><table><thead><tr><th>对标企业</th><th>零售 / 电商目录披露量</th><th>电商标价中枢</th><th>SKU 上架时间</th><th>国内外渠道与资历</th><th>品牌与核心 GPC 类目</th><th>专利与商标</th></tr></thead>'
        + f'<tbody>{peer_rows_html}</tbody></table></div>'
        + f'<div class="chart-grid" style="margin-top:16px;">{"".join(charts)}</div>'
        + '</section>',
        '<section class="v2-sec" id="v2-channel">'
        + _sec_head("04", "国内外电商渠道布局与开店资历（Channel Tenure）", "合并国内直营旗舰店与海外跨境店铺，还原多平台触达深度与老店运营年限。", f"汇总 {len(ch_ledger)} 家店铺")
        + '<div class="filter-bar">'
        + '<input id="chSearch" type="search" placeholder="搜索店铺名 / 平台 / 主营词..." oninput="filterTableRows(\'chSearch\',\'chBody\',\'chPeerSel\',0)">'
        + f'<select id="chPeerSel" onchange="filterTableRows(\'chSearch\',\'chBody\',\'chPeerSel\',0)"><option value="">全部对标企业</option>{peer_opts}</select>'
        + f'<button class="btn-mini" type="button" onclick="exportTableCsv(\'chTable\',\'{_esc(sname)}_渠道资历对比.csv\')">导出渠道 CSV</button>'
        + f'<span class="cnt-pill" id="chBody_cnt">当前显示 {len(ch_ledger)} 条</span></div>'
        + '<div style="overflow-x:auto;"><table id="chTable"><thead><tr><th>企业</th><th>店铺名称</th><th>电商平台</th><th>渠道区域</th><th>开店时间</th><th>运营资历</th><th>主营品类/关键词</th></tr></thead>'
        + f'<tbody id="chBody">{ch_rows_html}</tbody></table></div></section>',
        '<section class="v2-sec" id="v2-moat">'
        + _sec_head("05", "品牌商标与专利明细与代表 SKU 对照台账", "拆解专利四类结构、商标有效量/尼斯类别覆盖，并提供代表性商品 SKU 与上架日期检索台账。", f"代表 SKU {len(sku_ledger)} 条")
        + '<div class="panel-title"><span>一、品牌矩阵与专利与商标对照表</span><span class="badge">权属核验</span></div>'
        + '<div style="overflow-x:auto;margin-bottom:16px;"><table><thead><tr><th>企业</th><th>识别品牌组合及来源</th><th>专利总量</th><th>发明(申请/授权)</th><th>实用新型</th><th>外观设计</th><th>商标(有效/总量)</th><th>近一年新增商标</th><th>覆盖尼斯类</th></tr></thead>'
        + f'<tbody>{ip_rows_html}</tbody></table></div>'
        + '<div class="panel-title"><span>二、代表性商品 SKU、标价与上架日期样本台账</span><span class="badge">可筛选 / 导出</span></div>'
        + '<div class="filter-bar">'
        + '<input id="cmpSkuSearch" type="search" placeholder="搜索商品名称 / 品牌 / GPC 类目..." oninput="filterTableRows(\'cmpSkuSearch\',\'cmpSkuBody\',\'cmpSkuPeerSel\',1)">'
        + f'<select id="cmpSkuPeerSel" onchange="filterTableRows(\'cmpSkuSearch\',\'cmpSkuBody\',\'cmpSkuPeerSel\',1)"><option value="">全部对标企业</option>{peer_opts}</select>'
        + sku_fold_btn
        + f'<button class="btn-mini" type="button" onclick="exportTableCsv(\'cmpSkuTable\',\'{_esc(sname)}_代表SKU台账.csv\')">导出 SKU CSV</button>'
        + f'<span class="cnt-pill" id="cmpSkuBody_cnt">当前显示 {min(len(sku_ledger), fold_lim)} 条</span></div>'
        + '<div style="overflow-x:auto;"><table id="cmpSkuTable"><thead><tr><th>#</th><th>企业</th><th>商品名称</th><th>品牌</th><th>品类/GPC</th><th>标价</th><th>上架日期</th><th>来源口径</th></tr></thead>'
        + f'<tbody id="cmpSkuBody">{sku_tbody}</tbody></table></div></section>',
        _glossary_section_html(SCENARIO_GLOSSARY["compare"], sname, "多企业商品与知识产权对比", gen_date),
    ])

    return _html_shell(
        doc_title=f"{sname} · 竞争企业商品与知识产权对比",
        hero_title=f"{sname} · 多企商品矩阵与品牌商标与专利对标",
        hero_pill="多企横向对标 · SKU / 渠道 / 知产",
        hero_sub=f"对标企业 {len(peers)} 家 ｜ 汇总渠道店铺 {len(ch_ledger)} 家 ｜ 代表 SKU {len(sku_ledger)} 条 ｜ 生成日期 {gen_date}",
        nav_links=[
            ("#v2-exec", "主要发现"),
            ("#v2-caliber", "口径与边界"),
            ("#v2-issues", "数据问题与处理"),
            ("#v2-matrix", "全景矩阵与图表"),
            ("#v2-channel", "渠道与资历"),
            ("#v2-moat", "商标与专利与SKU"),
            ("#v2-glossary", "术语注释"),
        ],
        body_html=body_html,
    )


# --------------------------------------------------------------------------- #
# 2. Multi-Sheet Excel Workbooks (.xlsx, 5 sheets each)
# --------------------------------------------------------------------------- #

_NAVY_FILL = PatternFill("solid", fgColor="FF0B3768")
_SUB_FILL = PatternFill("solid", fgColor="FF1E4E8C")
_WHITE_FILL = PatternFill("solid", fgColor="FFFFFFFF")
_ZEBRA_FILL = PatternFill("solid", fgColor="FFF8FBFF")

_HEADER_FONT = Font(name="PingFang SC", size=10, bold=True, color="FFFFFFFF")
_TITLE_FONT = Font(name="PingFang SC", size=13, bold=True, color="FF0B3768")
_SEC_FONT = Font(name="PingFang SC", size=11, bold=True, color="FF0B3768")
_BODY_FONT = Font(name="PingFang SC", size=10, color="FF1E293B")
_BOLD_FONT = Font(name="PingFang SC", size=10, bold=True, color="FF0F172A")
_MUTED_FONT = Font(name="PingFang SC", size=9, color="FF64748B")
_THIN = Side(style="thin", color="FFCBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _vw(text: str) -> float:
    return sum(2.05 if unicodedata.east_asian_width(ch) in ("W", "F") else 1.0 for ch in text)


def _lines(text: str, width: float) -> int:
    if not text:
        return 1
    usable = max(8.0, width - 2.5)
    return max(1, sum(max(1, math.ceil((_vw(ln) * 1.08) / usable)) for ln in str(text).split("\n")))


def _xl_banner(ws, max_col: int, title: str, subtitle: str) -> int:
    ws.views.sheetView[0].showGridLines = True
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_col)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max_col)
    ws.cell(1, 1, title).font = _TITLE_FONT
    ws.cell(2, 1, subtitle).font = _MUTED_FONT
    ws.row_dimensions[1].height = 28
    ws.row_dimensions[2].height = 22
    return 4


def _xl_table(
    ws,
    start_row: int,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
    widths: Sequence[float],
    *,
    fill: PatternFill = _NAVY_FILL,
    wrap_cols: set[int] | None = None,
    center_cols: set[int] | None = None,
    empty_msg: str = "当前未返回对应记录。",
) -> int:
    wrap_cols = wrap_cols or set()
    center_cols = center_cols or set()
    ws.row_dimensions[start_row].height = 26
    for idx, (h, w) in enumerate(zip(headers, widths), start=1):
        ws.column_dimensions[get_column_letter(idx)].width = max(ws.column_dimensions[get_column_letter(idx)].width or 0, w)
        c = ws.cell(start_row, idx, h)
        c.fill = fill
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
            v = sanitize_scope_copy(val) if isinstance(val, str) else val
            cell = ws.cell(cur, c_i, v if v not in (None, "") else "-")
            cell.fill = _ZEBRA_FILL if zebra else _WHITE_FILL
            cell.font = _BOLD_FONT if c_i == 1 else _BODY_FONT
            horiz = "center" if c_i in center_cols else ("right" if isinstance(val, (int, float)) else "left")
            cell.alignment = Alignment(horizontal=horiz, vertical="top" if c_i in wrap_cols else "center", wrap_text=(c_i in wrap_cols))
            cell.border = _BORDER
            if c_i in wrap_cols:
                max_ln = max(max_ln, _lines(str(cell.value), widths[c_i - 1]))
        ws.row_dimensions[cur].height = max(22, min(115, max_ln * 15 + 8))
        cur += 1
    return cur + 1


def _append_caliber_sheet(
    wb: openpyxl.Workbook,
    *,
    subject_name: str,
    cf: Mapping[str, Any],
    hyg: Mapping[str, Any],
    glossary: Sequence[Tuple[str, str]],
) -> None:
    ws = wb.create_sheet("分页覆盖与数据口径")
    r = _xl_banner(ws, 3, f"{subject_name} · 数据口径、清洗处理与专业术语注释", "统一汇总本次分析的数据范围、参考依据、注意事项及清洗处置记录")
    ws.cell(r, 1, "一、口径与边界").font = _SEC_FONT
    r = _xl_table(
        ws, r + 1,
        ["口径项目", "详细说明", "执行标准"],
        [
            ["数据范围", cf.get("data_scope") or "-", "严格基于实采样本与分页总量披露"],
            ["参考依据", cf.get("reference_basis") or "-", "公开权威电商与商品/知产数据"],
            ["需要注意的点", cf.get("attention_text") or "-", "阅读与决策边界说明"],
        ],
        [20, 62, 28],
        wrap_cols={2, 3},
    )
    ws.cell(r, 1, "二、数据问题发现以及处理方式").font = _SEC_FONT
    fa_rows = [
        [x.get("问题类型", "-"), x.get("发现情况", "-"), x.get("处理方式", "-")]
        for x in (hyg.get("findings_and_actions") or [])
    ] or [["核查总览", hyg.get("summary_text") or "核查通过", "全部有效记录已清洗入账"]]
    r = _xl_table(ws, r + 1, ["问题类型", "发现情况", "处理方式"], fa_rows, [22, 48, 46], fill=_SUB_FILL, wrap_cols={2, 3})
    ws.cell(r, 1, "三、指标口径与专业术语注释").font = _SEC_FONT
    _xl_table(ws, r + 1, ["专业术语 / 指标", "口径定义与解读提示", "适用场景"], [[t, d, "全局指标解读"] for t, d in glossary], [24, 62, 18], wrap_cols={2})
    ws.freeze_panes = "A5"


def build_overseas_market_workbook(payload: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    m = (payload.get("core_analysis") or {}).get("overseas_market") or {}
    kw = str(m.get("keyword") or "跨境选品")
    wb = openpyxl.Workbook()

    # Sheet 1: 跨境选品总览与结论
    ws1 = wb.active
    ws1.title = "跨境选品总览与结论"
    r = _xl_banner(ws1, 3, f"{kw} · 跨境海外选品与销量口碑分层总览", f"海外市场池约 {m.get('overseas_total', 0):,} 家 ｜ 多页实采去重 {m.get('sample_count', 0)} 家")
    ws1.cell(r, 1, "一、核心量化指标").font = _SEC_FONT
    r = _xl_table(ws1, r + 1, ["指标名称", "当前值", "口径说明"], [[k["label"], k["value"], k["hint"]] for k in (m.get("kpis") or [])], [24, 24, 58], wrap_cols={3})
    ws1.cell(r, 1, "二、商品与渠道分析").font = _SEC_FONT
    r = _xl_table(ws1, r + 1, ["核查事项", "结论摘要", "详细依据与选品建议"], [[c["tag"], c["title"], c["body"]] for c in (m.get("executive_highlights") or [])], [22, 34, 58], fill=_SUB_FILL, wrap_cols={2, 3})
    ws1.cell(r, 1, "三、销量等级与口碑分层").font = _SEC_FONT
    r = _xl_table(ws1, r + 1, ["销量等级", "样本店铺数", "占比"], [[x["level"], x["count"], x["share_pct"]] for x in (m.get("sales_level_dist") or [])], [24, 18, 22], center_cols={2, 3})
    _xl_table(ws1, r, ["好评率分层", "样本店铺数", "占比"], [[x["bucket"], x["count"], x["share_pct"]] for x in (m.get("favorable_rate_dist") or [])], [24, 18, 22], fill=_SUB_FILL, center_cols={2, 3})
    ws1.freeze_panes = "A5"

    # Sheet 2: 平台站点与价格参考
    ws2 = wb.create_sheet("平台站点与价格参考")
    r2 = _xl_banner(ws2, 4, f"{kw} · 跨境平台集中度、国家站点与价格带参考", "汇总多平台渠道结构、目标国家站点、热销词频及同品类出口厂商价格带校准")
    ws2.cell(r2, 1, "一、跨境平台分布").font = _SEC_FONT
    r2 = _xl_table(ws2, r2 + 1, ["跨境电商平台", "样本店铺数", "占比", "备注"], [[p["platform"], p["count"], p["share_pct"], "跨境多页采样"] for p in (m.get("platform_dist") or [])], [24, 16, 14, 34], center_cols={2, 3})
    ws2.cell(r2, 1, "二、重点国家站点分布").font = _SEC_FONT
    r2 = _xl_table(ws2, r2 + 1, ["目标国家/站点", "样本店铺数", "占已标注站点比", "备注"], [[s["site"], s["count"], s["share_pct"], "目标出海区域"] for s in (m.get("site_dist") or [])], [24, 16, 18, 34], fill=_SUB_FILL, center_cols={2, 3})
    pq = dict(m.get("price_quartiles") or {})
    if pq:
        ws2.cell(r2, 1, "三、同品类出口厂商参考价格带分布").font = _SEC_FONT
        r2 = _xl_table(
            ws2, r2 + 1,
            ["价格区间", "参考SKU数", "占比", "四分位锚点"],
            [[b["band"], b["count"], b["share_pct"], f"P25=¥{pq['p25']:,.1f} / P50=¥{pq['median']:,.1f} / P75=¥{pq['p75']:,.1f}"] for b in (m.get("price_bands") or [])],
            [24, 16, 14, 44],
            center_cols={2, 3},
        )
    ws2.cell(r2, 1, "四、出海热销产品高频词").font = _SEC_FONT
    _xl_table(ws2, r2 + 1, ["热销词/卖点", "出现频次", "来源", "用途"], [[k["keyword"], k["count"], "跨境在营店铺标签", "标题与规格选品参考"] for k in (m.get("hot_keywords") or [])], [28, 14, 24, 28], fill=_SUB_FILL, center_cols={2})
    ws2.freeze_panes = "A5"

    # Sheet 3: 高销量高口碑标杆池
    ws3 = wb.create_sheet("高销量高口碑标杆池")
    r3 = _xl_banner(ws3, 10, f"{kw} · 高销量·高口碑标杆跨境店铺选品池", f"自动剔除停业店铺，综合销量等级、好评率/星级与头部排名精选 {len(m.get('benchmark_stores') or [])} 家标杆")
    _xl_table(
        ws3, r3,
        ["序号", "店铺名称", "平台", "站点", "销量等级", "星级", "好评率", "评价数", "主营热销词", "关联国内企业"],
        [
            [i, s["store_name"], s["platform"], s["site"], s["sales_level"], s["star_display"], s["fav_display"], s["eval_count"], s["hot_products"], s["enterprise_name"]]
            for i, s in enumerate(m.get("benchmark_stores") or [], start=1)
        ],
        [8, 28, 16, 16, 12, 10, 12, 12, 34, 28],
        wrap_cols={2, 9, 10},
        center_cols={1, 3, 5, 6, 7},
    )
    ws3.freeze_panes = "A5"

    # Sheet 4: 跨境店铺与参考SKU台账
    ws4 = wb.create_sheet("跨境店铺与参考SKU台账")
    r4 = _xl_banner(ws4, 9, f"{kw} · 全量跨境样本店铺与同品类参考标价 SKU", f"跨境样本 {len(m.get('all_stores') or [])} 家 + 同品类有效标价 SKU {len(m.get('reference_skus') or [])} 条")
    ws4.cell(r4, 1, "一、全量跨境采样店铺明细").font = _SEC_FONT
    r4 = _xl_table(
        ws4, r4 + 1,
        ["序号", "店铺名称", "平台", "站点", "销量等级", "星级/好评", "经营状态", "卖家地区", "关联国内企业"],
        [
            [i, s["store_name"], s["platform"], s["site"], s["sales_level"], f"{s['star_display']} / {s['fav_display']}", s["op_status"], s["seller_region"], s["enterprise_name"]]
            for i, s in enumerate(m.get("all_stores") or [], start=1)
        ],
        [8, 28, 16, 16, 12, 16, 12, 14, 28],
        wrap_cols={2, 9},
        center_cols={1, 3, 5, 7},
    )
    ws4.cell(r4, 1, "二、同品类出口制造企业参考标价 SKU 明细").font = _SEC_FONT
    _xl_table(
        ws4, r4 + 1,
        ["序号", "商品名称", "品牌", "制造/品牌企业", "参考标价", "数值", "价位档位", "来源", "备注"],
        [
            [i, r["name"], r["brand"], r["enterprise"], r["price_display"], r["price_num"], r["tier"], r["source"], "价格带校准样本"]
            for i, r in enumerate(m.get("reference_skus") or [], start=1)
        ],
        [8, 38, 14, 26, 12, 12, 18, 20, 16],
        fill=_SUB_FILL,
        wrap_cols={2, 4},
        center_cols={1, 5, 7},
    )
    ws4.freeze_panes = "A5"

    # Sheet 5: 分页覆盖与数据口径
    _append_caliber_sheet(wb, subject_name=kw, cf=m.get("caliber_formal") or {}, hyg=m.get("data_hygiene") or {}, glossary=SCENARIO_GLOSSARY["overseas_market"])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return output_path


def build_compare_workbook(payload: Mapping[str, Any], output_path: pathlib.Path) -> pathlib.Path:
    m = (payload.get("core_analysis") or {}).get("peer_compare") or {}
    sname = str(m.get("subject_name") or "多企商品对标")
    peers = list(m.get("peers") or [])
    wb = openpyxl.Workbook()

    # Sheet 1: 多企横向对标总览
    ws1 = wb.active
    ws1.title = "多企横向对标总览"
    r = _xl_banner(ws1, 8, f"{sname} · 多企业商品矩阵与商标与专利横向对标总览", f"涵盖 {len(peers)} 家企业零售/电商 SKU、上新节奏、渠道资历与专利商标对比")
    ws1.cell(r, 1, "一、全维核心指标横向对照").font = _SEC_FONT
    r = _xl_table(
        ws1, r + 1,
        ["对标企业", "零售目录披露量", "电商目录披露量", "电商中位价", "店铺总数(国内/海外)", "最早开店/资历", "专利总量(发明%)", "有效商标/总量"],
        [
            [
                p["name"], p["retail_total"], p["ecom_total"], p["price_median_display"],
                f"{p['total_store_count']} ({p['domestic_store_count']}/{p['foreign_store_count']})",
                f"{p['earliest_store_date']} ({p['longest_tenure_display']})",
                f"{p['patent']['total']:,} ({p['patent']['invention_pct']:.1f}%)",
                f"{p['trademark']['valid']:,} / {p['trademark']['total']:,}",
            ]
            for p in peers
        ],
        [30, 14, 14, 14, 18, 22, 20, 20],
        center_cols={4, 5, 6},
    )
    ws1.cell(r, 1, "二、商品与知识产权五项相对指标（满分100）").font = _SEC_FONT
    r = _xl_table(
        ws1, r + 1,
        ["企业", "商品SKU体量", "渠道布局广度", "品牌商标矩阵", "专利研发壁垒", "近期上新活力", "核心品牌", "主力GPC类目"],
        [[p["short_name"], *p["radar_scores"], p["brands_display"], p["top_gpc_display"]] for p in peers],
        [18, 14, 14, 14, 14, 14, 24, 34],
        fill=_SUB_FILL,
        wrap_cols={7, 8},
    )
    ws1.cell(r, 1, "三、企业对比").font = _SEC_FONT
    _xl_table(
        ws1, r + 1,
        ["核查事项", "结论标题", "详细证据与业务建议"],
        [[c["tag"], c["title"], c["body"]] for c in (m.get("executive_highlights") or [])],
        [22, 34, 62],
        wrap_cols={2, 3},
    )
    ws1.freeze_panes = "A5"

    # Sheet 2: 上新节奏与品类结构
    ws2 = wb.create_sheet("上新节奏与品类结构")
    r2 = _xl_banner(ws2, max(4, len(peers) + 1), f"{sname} · SKU 上架时间分布与 GPC 品类结构对照", "基于零售商品上架日期与国际商品分类（GPC）统计")
    ws2.cell(r2, 1, "一、多企年度上架时间分布对照（有效上架日期样本）").font = _SEC_FONT
    yrs = list(m.get("shared_launch_years") or [])
    r2 = _xl_table(
        ws2, r2 + 1,
        ["上新年份"] + [f"{p['short_name']}上新款数" for p in peers],
        [[y] + [int(p["launch_year_map"].get(y, 0)) for p in peers] for y in yrs],
        [16] + [18 for _ in peers],
        center_cols={1},
    )
    ws2.cell(r2, 1, "二、各企业上新节奏与主力品牌/GPC 汇总").font = _SEC_FONT
    _xl_table(
        ws2, r2 + 1,
        ["企业", "有效日期样本", "时间跨度", "峰值波次", "近两年上新占比", "品牌组合", "主力GPC类目"],
        [
            [
                p["short_name"],
                f"{p['launch_cadence']['dated_count']}/{p['launch_cadence']['total_count']}",
                f"{p['launch_cadence']['earliest_date']} ~ {p['launch_cadence']['latest_date']}",
                f"{p['launch_cadence']['peak_period']} ({p['launch_cadence']['peak_count']}款)",
                f"{p['recent_2y_pct']:.1f}%",
                p["brands_display"],
                p["top_gpc_display"],
            ]
            for p in peers
        ],
        [16, 14, 24, 20, 16, 26, 36],
        fill=_SUB_FILL,
        wrap_cols={6, 7},
        center_cols={2, 5},
    )
    ws2.freeze_panes = "A5"

    # Sheet 3: 渠道覆盖与开店资历
    ws3 = wb.create_sheet("渠道覆盖与开店资历")
    r3 = _xl_banner(ws3, 7, f"{sname} · 国内外电商店铺与开店资历明细", f"共汇总 {len(m.get('channel_ledger') or [])} 家公开渠道店铺")
    _xl_table(
        ws3, r3,
        ["企业", "店铺名称", "电商平台", "渠道区域", "开店时间", "运营资历", "主营品类/关键词"],
        [
            [c["short_name"], c["shop_name"], c["platform"], c["region_type"], c["found_time"], c["tenure_display"], c["hot_products"]]
            for c in (m.get("channel_ledger") or [])
        ],
        [16, 30, 14, 14, 14, 12, 42],
        wrap_cols={2, 7},
        center_cols={3, 4, 5, 6},
    )
    ws3.freeze_panes = "A5"

    # Sheet 4: 商标与专利与SKU台账
    ws4 = wb.create_sheet("商标与专利与SKU台账")
    r4 = _xl_banner(ws4, 8, f"{sname} · 研发专利/商标情况与代表 SKU 台账", "拆解四类专利、有效商标及代表性商品 SKU 与标价快照")
    ws4.cell(r4, 1, "一、专利四类结构与商标情况对照").font = _SEC_FONT
    r4 = _xl_table(
        ws4, r4 + 1,
        ["企业", "专利总量", "发明申请", "发明授权", "实用新型", "外观设计", "有效商标/总量", "近一年新增商标/尼斯类"],
        [
            [
                p["short_name"], p["patent"]["total"], p["patent"]["invention_app"], p["patent"]["invention_lic"],
                p["patent"]["utility_model"], p["patent"]["appearance_design"],
                f"{p['trademark']['valid']:,} / {p['trademark']['total']:,}",
                f"{p['trademark']['this_year']:,} 件 / {p['trademark']['nice_classes']} 类",
            ]
            for p in peers
        ],
        [16, 12, 12, 12, 12, 12, 20, 22],
    )
    ws4.cell(r4, 1, "二、代表性商品 SKU、标价与上架日期台账").font = _SEC_FONT
    _xl_table(
        ws4, r4 + 1,
        ["序号", "企业", "商品名称", "品牌", "品类/GPC", "标价", "上架日期", "来源口径"],
        [
            [i, s["short_name"], s["name"], s["brand"], s["gpc"], s["price_display"], s["listed_date"], s["source"]]
            for i, s in enumerate(m.get("sku_ledger") or [], start=1)
        ],
        [8, 14, 42, 14, 24, 12, 14, 16],
        fill=_SUB_FILL,
        wrap_cols={3, 5},
        center_cols={1, 6, 7, 8},
    )
    ws4.freeze_panes = "A5"

    # Sheet 5: 分页覆盖与数据口径
    _append_caliber_sheet(wb, subject_name=sname, cf=m.get("caliber_formal") or {}, hyg=m.get("data_hygiene") or {}, glossary=SCENARIO_GLOSSARY["compare"])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return output_path


# --------------------------------------------------------------------------- #
# 3. Editable Word Report (.docx) with Institutional Cover & 2x Retina Charts
# --------------------------------------------------------------------------- #

_DOC_NAVY = "0B3768"
_DOC_ACCENT = "0369A1"
_DOC_INK = "0F172A"
_DOC_MUTED = "64748B"
_DOC_WARN = "B45309"
_DOC_RISK = "B91C1C"
_DOC_UP = "047857"

_DOC_TONE: Dict[str, Tuple[str, str]] = {
    "navy": (_DOC_NAVY, "E8F1FA"),
    "accent": (_DOC_ACCENT, "E8F1FA"),
    "warn": (_DOC_WARN, "FEF3C7"),
    "risk": (_DOC_RISK, "FEE2E2"),
    "ok": (_DOC_UP, "ECFDF5"),
}


def _d_clean(val: Any, default: str = "-") -> str:
    if val in (None, "", [], {}):
        return default
    t = sanitize_scope_copy(val)
    t = re.sub(r"\s+", " ", t).strip()
    return t or default


def _d_shading(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(old)
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fill_hex}"/>')
    tc_pr.append(shd)


def _d_margins(cell, *, top: int = 75, bottom: int = 75, left: int = 105, right: int = 105) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:tcMar")):
        tc_pr.remove(old)
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _d_borders(table, inner_color: str = "CBD5E1") -> None:
    tbl_pr = table._tbl.tblPr
    for old in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(old)
    b = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{_DOC_NAVY}"/>'
        '<w:left w:val="none"/>'
        f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="{_DOC_NAVY}"/>'
        '<w:right w:val="none"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{inner_color}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{inner_color}"/>'
        '</w:tblBorders>'
    )
    tbl_pr.append(b)


def _d_run(run, *, size: float = 9.0, bold: bool = False, color: str = _DOC_INK) -> None:
    run.font.name = "PingFang SC"
    r_pr = run._r.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attr in ("ascii", "hAnsi", "eastAsia"):
        r_fonts.set(qn(f"w:{attr}"), "PingFang SC")
    run.font.size = Pt(size)
    run.bold = bold
    run.font.color.rgb = RGBColor.from_string(color)


def _d_sec_head(doc: docx.Document, title: str, subtitle: str = "") -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    _d_run(p.add_run(title), size=12.5, bold=True, color=_DOC_NAVY)
    if subtitle:
        p2 = doc.add_paragraph()
        p2.paragraph_format.space_before = Pt(0)
        p2.paragraph_format.space_after = Pt(5)
        p2.paragraph_format.keep_with_next = True
        _d_run(p2.add_run(subtitle), size=8.5, color=_DOC_MUTED)


def _d_callout(doc: docx.Document, title: str, body: str, *, border_hex: str, bg_hex: str) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    cell = tbl.cell(0, 0)
    cell.width = Cm(17.0)
    _d_shading(cell, bg_hex)
    _d_margins(cell, top=90, bottom=90, left=140, right=120)
    tc_pr = cell._tc.get_or_add_tcPr()
    bdr = parse_xml(
        f'<w:tcBorders {nsdecls("w")}>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        f'<w:left w:val="single" w:sz="24" w:space="0" w:color="{border_hex}"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '</w:tcBorders>'
    )
    tc_pr.append(bdr)
    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(2)
    _d_run(p.add_run(_d_clean(title)), size=9.5, bold=True, color=border_hex)
    p2 = cell.add_paragraph()
    p2.paragraph_format.space_before = Pt(0)
    p2.paragraph_format.space_after = Pt(0)
    _d_run(p2.add_run(_d_clean(body)), size=8.8, color=_DOC_INK)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def _d_sub_head(doc: docx.Document, title: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(7)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    _d_run(p.add_run(title), size=10.0, bold=True, color=_DOC_ACCENT)


def _d_table(doc: docx.Document, headers: Sequence[str], rows: Sequence[Sequence[Any]], widths_cm: Sequence[float]) -> None:
    deduped: List[List[str]] = []
    seen_rows: set[Tuple[str, ...]] = set()
    for rdata in rows:
        cleaned = [_d_clean(v) for v in rdata]
        key = tuple(cleaned)
        if key not in seen_rows:
            seen_rows.add(key)
            deduped.append(cleaned)
    eff_rows = deduped if deduped else [["-" for _ in headers]]
    tbl = doc.add_table(rows=1 + len(eff_rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _d_borders(tbl)
    hdr_trPr = tbl.rows[0]._tr.get_or_add_trPr()
    hdr_trPr.append(OxmlElement("w:tblHeader"))
    hdr_trPr.append(OxmlElement("w:cantSplit"))
    for c_i, (h, w) in enumerate(zip(headers, widths_cm)):
        cell = tbl.cell(0, c_i)
        cell.width = Cm(w)
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _d_shading(cell, _DOC_NAVY)
        _d_margins(cell, top=70, bottom=70, left=80, right=80)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        _d_run(p.add_run(str(h)), size=8.5, bold=True, color="FFFFFF")
    for r_i, rdata in enumerate(eff_rows):
        row_trPr = tbl.rows[r_i + 1]._tr.get_or_add_trPr()
        row_trPr.append(OxmlElement("w:cantSplit"))
        bg = "F8FBFF" if r_i % 2 == 1 else "FFFFFF"
        for c_i, (val, w) in enumerate(zip(rdata, widths_cm)):
            cell = tbl.cell(r_i + 1, c_i)
            cell.width = Cm(w)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            _d_shading(cell, bg)
            _d_margins(cell, top=60, bottom=60, left=80, right=80)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            _d_run(p.add_run(val), size=8.3, bold=(c_i == 0), color=_DOC_INK)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(5)


def _build_cover_banner_svg(title: str, subtitle: str, tag: str, gen_date: str) -> str:
    sub_clean = " ".join(str(subtitle or "").split())
    # Wrap long subtitles cleanly onto 2 lines at ' · ' boundaries so text NEVER clips off the right edge!
    sub_l1, sub_l2 = sub_clean, ""
    if len(sub_clean) > 46:
        parts = [p.strip() for p in sub_clean.split("·") if p.strip()]
        if len(parts) >= 2:
            buf1: List[str] = []
            buf2: List[str] = []
            for p in parts:
                cand = " · ".join(buf1 + [p])
                if not buf2 and len(cand) <= 44:
                    buf1.append(p)
                else:
                    buf2.append(p)
            sub_l1 = " · ".join(buf1) if buf1 else sub_clean[:44]
            sub_l2 = " · ".join(buf2)[:54]
        else:
            sub_l1 = sub_clean[:44]
            sub_l2 = sub_clean[44:88]
    sub_svg = (
        f'<text x="52" y="198" font-family="PingFang SC, Microsoft YaHei, sans-serif" font-size="16" fill="#CBD5E1">{html.escape(sub_l1)}</text>'
        + (f'<text x="52" y="226" font-family="PingFang SC, Microsoft YaHei, sans-serif" font-size="16" fill="#CBD5E1">{html.escape(sub_l2)}</text>' if sub_l2 else "")
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="360" viewBox="0 0 1200 360">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0%" stop-color="#071A33"/><stop offset="55%" stop-color="#0B3768"/><stop offset="100%" stop-color="#0284C7"/>'
        '</linearGradient></defs>'
        '<rect width="1200" height="360" rx="16" fill="url(#g)"/>'
        '<circle cx="1080" cy="60" r="170" fill="#38BDF8" fill-opacity="0.10"/>'
        '<circle cx="1140" cy="290" r="120" fill="#D4AF6A" fill-opacity="0.12"/>'
        '<rect x="52" y="42" width="380" height="32" rx="16" fill="#FFFFFF" fill-opacity="0.16"/>'
        f'<text x="70" y="63" font-family="PingFang SC, Microsoft YaHei, sans-serif" font-size="14" font-weight="700" fill="#E2C17A">{html.escape(tag)}</text>'
        f'<text x="52" y="146" font-family="PingFang SC, Microsoft YaHei, sans-serif" font-size="34" font-weight="800" fill="#FFFFFF">{html.escape(title[:30])}</text>'
        + sub_svg +
        '<line x1="52" y1="268" x2="1148" y2="268" stroke="#FFFFFF" stroke-opacity="0.22" stroke-width="1"/>'
        f'<text x="52" y="310" font-family="PingFang SC, Microsoft YaHei, sans-serif" font-size="15" fill="#E2E8F0">专项决策报告 · 数据生成日期：{html.escape(gen_date)}</text>'
        '</svg>'
    )


def _extract_echarts_svgs(cockpit_html: str) -> List[Tuple[str, str, str]]:
    """Return list of (chart_id, panel_title, svg_markup) extracted from in-memory HTML."""
    out: List[Tuple[str, str, str]] = []
    if not cockpit_html:
        return out
    pat = re.compile(
        r'<div class="chart-card">.*?<div class="panel-title">(.*?)</div>.*?<div class="chart-static">\s*(<svg\b.*?</svg>)\s*</div>',
        flags=re.S,
    )
    for idx, m in enumerate(pat.finditer(cockpit_html), start=1):
        raw_t = re.sub(r'<span class="[^"]*(?:sub|badge)[^"]*">.*?</span>', "", m.group(1), flags=re.S)
        title = html.unescape(re.sub(r"<[^>]+>", "", raw_t)).strip()
        svg = m.group(2)
        out.append((f"fig_{idx}", title or f"图表 {idx}", svg))
    return out


from chart_evidence import bind_chart_sources, launch_chart_browser


class GoodsChartError(RuntimeError):
    """Only the fixed stage code may cross the offline renderer boundary."""


@bind_chart_sources
def _rasterize_svgs(items: Sequence[Tuple[str, str, int]]) -> Dict[str, bytes]:
    """Batch-rasterize (id, svg_str, width_px) into crisp 2x Retina PNG bytes via Playwright (zero disk HTML)."""
    if not items:
        return {}
    blocks = []
    for cid, svg_str, w_px in items:
        blocks.append(
            f'<div class="box" id="{html.escape(cid)}" style="width:{w_px}px;background:#ffffff;padding:8px;">{svg_str}</div>'
        )
    page_html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<style>body{margin:0;padding:12px;background:#fff;}svg{display:block;width:100%;height:auto;}</style>"
        f"</head><body>{''.join(blocks)}</body></html>"
    )
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise GoodsChartError("goods_chart_dependency") from None

    # The first image is a cover. Returning a partial batch can leave the body
    # without charts. Retry once with a clean browser and keep one complete batch.
    for _attempt in range(2):
        pngs: Dict[str, bytes] = {}
        stage = "launch"
        try:
            with sync_playwright() as p:
                browser = launch_chart_browser(p)
                try:
                    stage = "page"
                    page = browser.new_page(viewport={"width": 1320, "height": 900}, device_scale_factor=2)
                    stage = "content"
                    page.set_content(page_html, wait_until="load")
                    page.evaluate("document.fonts.ready")
                    for cid, _, _ in items:
                        stage = "locator"
                        loc = page.locator(f"#{cid}")
                        if loc.count() != 1:
                            raise GoodsChartError("goods_chart_locator")
                        stage = "screenshot"
                        pngs[cid] = loc.first.screenshot(type="png", animations="disabled")
                        if not pngs[cid]:
                            raise GoodsChartError("goods_chart_screenshot")
                    stage = "close"
                finally:
                    browser.close()
            return pngs
        except (Error, OSError, GoodsChartError):
            continue
    raise GoodsChartError(f"goods_chart_{stage}")


def _tone_from_severity(sev: str) -> Tuple[str, str]:
    s = str(sev or "")
    if any(k in s for k in ("高风险", "阻断", "红旗")):
        return _DOC_TONE["risk"]
    if any(k in s for k in ("高关注", "预警", "警惕")):
        return _DOC_TONE["warn"]
    if any(k in s for k in ("核心发现", "优势", "领先")):
        return _DOC_TONE["accent"]
    return _DOC_TONE["navy"]


def _init_goods_doc(header_text: str) -> docx.Document:
    doc = docx.Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(1.7)
    sec.bottom_margin = Cm(1.7)
    sec.left_margin = Cm(1.9)
    sec.right_margin = Cm(1.9)
    sec.different_first_page_header_footer = True
    p_hd = sec.header.paragraphs[0]
    _d_run(p_hd.add_run(_d_clean(header_text)), size=8.0, color=_DOC_MUTED)
    return doc


def _append_goods_appendix(doc: docx.Document, payload: Mapping[str, Any], glossary: Sequence[Tuple[str, str]]) -> None:
    """Append clean Caliber & Glossary appendices (ZERO 数据问题发现以及处理方式)."""
    cf = _extract_caliber(payload)
    _d_sec_head(doc, "口径与边界", "明确本次分析的数据范围、参考依据与使用边界")
    _d_table(
        doc,
        ["口径项", "详细说明"],
        [
            ["数据范围", cf.get("data_scope") or "-"],
            ["参考依据", cf.get("reference_basis") or "-"],
            ["需要注意的点", cf.get("attention_text") or "-"],
        ],
        [3.2, 13.8],
    )
    _d_sec_head(doc, "指标口径与专业术语注释", "统一核心指标统计口径与商业解读说明")
    _d_table(doc, ["专业术语 / 指标", "口径定义与解读提示"], [[t, d] for t, d in glossary], [4.2, 12.8])


def build_goods_enterprise_docx(
    payload: Mapping[str, Any],
    output_path: pathlib.Path,
    *,
    cockpit_html: str = "",
) -> pathlib.Path:
    """Institutional Word report builder for `enterprise` mode (e.g. goods_huawei)."""
    meta = get_scenario_meta("enterprise")
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"
    model = core.get("goods_catalog") or build_goods_catalog_model(payload, dry_run=bool(ds.get("dry_run")))
    forensics = core.get("goods_forensics")
    if not isinstance(forensics, Mapping):
        forensics = {}
    enabled = ds.get("enabled_modules")
    if not isinstance(enabled, Mapping):
        enabled = {}
    deep_on = bool(enabled.get("deep_probe_enabled", True))

    sname = str(model.get("subject_name") or (payload.get("subject") or {}).get("enterprise") or "目标企业")
    if not cockpit_html:
        from deliver_goods_board import render_goods_board_html
        cockpit_html = render_goods_board_html(payload)
    figs = _extract_echarts_svgs(cockpit_html)

    kpis = list(model.get("kpis") or [])
    sku_total = str(kpis[0]["value"]) if kpis else "-"
    lc = model.get("launch_cadence") if isinstance(model.get("launch_cadence"), Mapping) else {}
    peak_txt = f" · 上新峰值 {lc.get('peak_period')}（{lc.get('peak_count')}款）" if lc.get("peak_period") else ""
    cover_sub = f"标称商品总量 {sku_total} · 样本 SKU {len(model.get('skus') or [])} 条 · 品牌 {len(model.get('brands') or [])} 个 · 渠道 {len(model.get('channels') or [])} 家{peak_txt}"
    cover_svg = _build_cover_banner_svg(f"{sname} · 商品矩阵专报", cover_sub, meta["cover_tag"], gen_date)

    batch: List[Tuple[str, str, int]] = [("cover_banner", cover_svg, 1180)]
    for cid, _t, svg_s in figs:
        batch.append((cid, svg_s, 960))
    png_map = _rasterize_svgs(batch)

    doc = _init_goods_doc(f"{sname} · {meta['docx_prefix']}（专项决策报告）")

    # Cover Banner + Executive KPIs
    if png_map.get("cover_banner"):
        p_img = doc.add_paragraph()
        p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_img.paragraph_format.space_before = Pt(0)
        p_img.paragraph_format.space_after = Pt(10)
        p_img.add_run().add_picture(io.BytesIO(png_map["cover_banner"]), width=Cm(17.1))
    else:
        p_t = doc.add_paragraph()
        _d_run(p_t.add_run(f"{sname} · {meta['docx_prefix']}（专项决策报告）"), size=18.0, bold=True, color=_DOC_NAVY)

    if kpis:
        _d_table(
            doc,
            ["核心指标", "当前值", "业务口径说明"],
            [[k.get("label", "-"), k.get("value", "-"), k.get("hint", "-")] for k in kpis],
            [4.0, 4.2, 8.8],
        )

    # Chapter 1: Executive Decision Findings & Competitive Structure
    _d_sec_head(doc, "一、商品及价格分布", "列示商品目录、上架日期、销售平台、商标和专利记录")
    conclusions = [c for c in (forensics.get("synthesized_conclusions") or []) if isinstance(c, Mapping)]
    findings = [f for f in (forensics.get("findings") or []) if isinstance(f, Mapping)]
    if conclusions:
        for c in conclusions[:4]:
            bd, bg = _tone_from_severity(str(c.get("severity") or ""))
            body = f"{c.get('evidence', '')}。{c.get('action', '')}".strip("。") + "。"
            _d_callout(doc, f"【{c.get('layer', '核查')}｜{c.get('severity', '核心发现')}】{c.get('headline', '')}", body, border_hex=bd, bg_hex=bg)
    elif findings:
        for f in findings[:4]:
            bd, bg = _tone_from_severity(str(f.get("risk_level") or ""))
            body = f"{f.get('evidence', '')} 建议：{f.get('action', '')}"
            _d_callout(doc, f"【{f.get('layer', '核查')}】{f.get('title', '')}", body, border_hex=bd, bg_hex=bg)

    # Chapter 2: Embedded High-DPI Visual Charts
    if figs and any(png_map.get(cid) for cid, _, _ in figs):
        _d_sec_head(doc, "二、核心可视化洞察图表", "基于多页实采结构化数据生成的高清可视化图表")
        for idx, (cid, ctitle, _svg) in enumerate(figs, start=1):
            if png_map.get(cid):
                p_cap = doc.add_paragraph()
                p_cap.paragraph_format.space_before = Pt(6)
                p_cap.paragraph_format.space_after = Pt(2)
                p_cap.paragraph_format.keep_with_next = True
                _d_run(p_cap.add_run(f"图 {idx}：{ctitle}"), size=9.2, bold=True, color=_DOC_NAVY)
                p_fig = doc.add_paragraph()
                p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_fig.paragraph_format.space_before = Pt(0)
                p_fig.paragraph_format.space_after = Pt(8)
                p_fig.add_run().add_picture(io.BytesIO(png_map[cid]), width=Cm(15.8))

    # Chapter 3: Brand Matrix, GPC Categories, Price Bands & Launch Cadence
    _d_sec_head(doc, "三、品牌矩阵、GPC细分品类与上架时间分布", "拆解企业主品牌覆盖、主力细分类目集中度与新品发布节奏")
    pq = dict(model.get("price_quartiles") or {})
    if pq and int(pq.get("n") or 0) > 0:
        _d_table(
            doc,
            ["有效标价样本", "最低价", "P25 下四分位", "中位价 (P50)", "样本均价", "P75 上四分位", "最高价", "四分位距 (IQR)"],
            [[
                f"{pq['n']} 条", f"¥{pq['min']:,.2f}", f"¥{pq['p25']:,.2f}", f"¥{pq['median']:,.2f}",
                f"¥{pq['mean']:,.2f}", f"¥{pq['p75']:,.2f}", f"¥{pq['max']:,.2f}", f"¥{pq['iqr']:,.2f}",
            ]],
            [2.3, 2.0, 2.2, 2.2, 2.1, 2.2, 2.0, 2.0],
        )
    brands = list(model.get("brands") or [])
    if brands:
        _d_table(
            doc,
            ["品牌名称", "样本SKU数", "样本占比", "主营细分品类（GPC）"],
            [[b.get("brand"), b.get("count_display") or b.get("count"), b.get("share_pct", "-"), b.get("main_products", "-")] for b in brands[:12]],
            [3.2, 2.2, 2.2, 9.4],
        )
    cats = list(model.get("category_dist") or [])
    sku_n = max(1, len(model.get("skus") or []))
    if cats:
        _d_table(
            doc,
            ["#", "细分商品类目（GPC）", "样本SKU数", "占采样样本比"],
            [[str(i), c.get("category"), str(c.get("count", 0)), f"约 {int(c.get('count') or 0) * 100.0 / sku_n:.1f}%"] for i, c in enumerate(cats[:10], start=1)],
            [1.0, 10.6, 2.6, 2.8],
        )
    lc_series = list(lc.get("series") or [])
    if lc_series:
        dated_n = max(1, int(lc.get("dated_count") or 1))
        _d_table(
            doc,
            ["发布波次周期", "上新SKU款数", "占有效日期样本比"],
            [[str(x.get("period")), f"{int(x.get('count') or 0)} 款", f"约 {int(x.get('count') or 0) * 100.0 / dated_n:.1f}%"] for x in lc_series[-12:]],
            [5.8, 5.4, 5.8],
        )

    # Chapter 4: Core SKU & Barcode Sample Ledger (deduped cleanly before numbering)
    skus = list(model.get("skus") or [])
    if skus:
        seen_sku_k: set[Tuple[str, ...]] = set()
        uniq_skus: List[Mapping[str, Any]] = []
        for s in skus:
            sk = (_d_clean(s.get("name")), _d_clean(s.get("brand")), _d_clean(s.get("gpc_category")), _d_clean(s.get("price_display")), _d_clean(s.get("barcode")), _d_clean(s.get("listed_date")))
            if sk not in seen_sku_k:
                seen_sku_k.add(sk)
                uniq_skus.append(s)
            if len(uniq_skus) >= 25:
                break
        _d_sec_head(doc, f"四、核心商品 SKU 与条码抽样明细（前 {len(uniq_skus)} / 共 {len(skus)} 条）", f"共纳入 {len(skus)} 条实采商品样本，完整结构化记录详见同目录 data.json")
        has_barcode = any(str(s.get("barcode") or "").strip() not in ("", "-") for s in uniq_skus)
        if has_barcode:
            _d_table(
                doc,
                ["#", "商品名称", "品牌", "品类/GPC", "标价", "商品条码", "上架日期"],
                [[str(i), s.get("name"), s.get("brand"), s.get("gpc_category"), s.get("price_display"), s.get("barcode"), s.get("listed_date")] for i, s in enumerate(uniq_skus, start=1)],
                [0.8, 5.0, 2.0, 3.3, 1.5, 2.4, 2.0],
            )
        else:
            _d_table(
                doc,
                ["#", "商品名称", "品牌", "品类/GPC", "标价", "上架日期", "来源"],
                [[str(i), s.get("name"), s.get("brand"), s.get("gpc_category"), s.get("price_display"), s.get("listed_date"), s.get("source")] for i, s in enumerate(uniq_skus, start=1)],
                [0.8, 5.2, 2.0, 3.4, 1.6, 2.0, 2.0],
            )

    # Chapter 5: Channels & IP Moat Verification
    channels = list(model.get("channels") or [])
    cross_rows = [c for c in (forensics.get("cross_verifications") or []) if isinstance(c, Mapping)] if deep_on else []
    if channels or cross_rows:
        _d_sec_head(doc, "五、电商渠道店铺与知识产权情况核验", "盘点企业可识别线上店铺分布及自主商标、专利情况支撑情况")
        if channels:
            _d_table(
                doc,
                ["#", "店铺/渠道名称", "所属平台", "开店时间/站点", "渠道链接/备注"],
                [[str(i), c.get("shop_name"), c.get("platform"), c.get("open_time"), c.get("url")] for i, c in enumerate(channels[:15], start=1)],
                [0.8, 4.2, 3.0, 2.4, 6.6],
            )
        if cross_rows:
            _d_table(
                doc,
                ["核验维度", "数据来源", "客观核查结果", "关注级别"],
                [[c.get("核验维度"), c.get("来源") or c.get("来源MCP") or "公开专项数据", c.get("核查结果"), c.get("关注级别")] for c in cross_rows],
                [3.6, 2.8, 8.6, 2.0],
            )

    ent_glossary = list(DOMAIN_GLOSSARY) + [
        ("GPC 细分商品类目", "全球产品分类标准（Global Product Classification），用于标准化识别企业条码商品的细分品类结构。"),
        ("SKU 上架时间分布", "基于零售条码有效上架日期聚合的月度/年度推新分布，用于识别新品密集发布窗口与产品迭代节奏。"),
    ]
    _append_goods_appendix(doc, payload, ent_glossary)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


def build_goods_market_docx(
    payload: Mapping[str, Any],
    output_path: pathlib.Path,
    *,
    cockpit_html: str = "",
) -> pathlib.Path:
    """Institutional Word report builder for `market_category` mode (e.g. goods_market_coffee)."""
    meta = get_scenario_meta("market_category")
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"
    model = core.get("goods_catalog") or build_goods_catalog_model(payload, dry_run=bool(ds.get("dry_run")))
    forensics = core.get("goods_forensics")
    if not isinstance(forensics, Mapping):
        forensics = {}

    sname = str(model.get("subject_name") or (payload.get("subject") or {}).get("keywords") or "目标品类")
    if not cockpit_html:
        from deliver_goods_board import render_goods_board_html
        cockpit_html = render_goods_board_html(payload)
    figs = _extract_echarts_svgs(cockpit_html)

    kpis = list(model.get("kpis") or [])
    pq = dict(model.get("price_quartiles") or {})
    price_txt = f" · 中位价 ¥{pq['median']:,.0f}（主流 ¥{pq['p25']:,.0f}~¥{pq['p75']:,.0f}）" if pq and pq.get("n", 0) > 0 else ""
    cover_sub = f"纳入 SKU {len(model.get('skus') or [])} 条 · 活跃品牌 {len(model.get('brands') or [])} 个 · 渠道 {len(model.get('channels') or [])} 家{price_txt}"
    cover_svg = _build_cover_banner_svg(f"{sname} · 品类价格带与选品专报", cover_sub, meta["cover_tag"], gen_date)

    batch: List[Tuple[str, str, int]] = [("cover_banner", cover_svg, 1180)]
    for cid, _t, svg_s in figs:
        batch.append((cid, svg_s, 960))
    png_map = _rasterize_svgs(batch)

    doc = _init_goods_doc(f"{sname} · {meta['docx_prefix']}（专项决策报告）")

    # Cover Banner + KPIs
    if png_map.get("cover_banner"):
        p_img = doc.add_paragraph()
        p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_img.paragraph_format.space_before = Pt(0)
        p_img.paragraph_format.space_after = Pt(10)
        p_img.add_run().add_picture(io.BytesIO(png_map["cover_banner"]), width=Cm(17.1))
    else:
        p_t = doc.add_paragraph()
        _d_run(p_t.add_run(f"{sname} · {meta['docx_prefix']}（专项决策报告）"), size=18.0, bold=True, color=_DOC_NAVY)

    if kpis:
        _d_table(
            doc,
            ["核心指标", "当前值", "业务口径说明"],
            [[k.get("label", "-"), k.get("value", "-"), k.get("hint", "-")] for k in kpis],
            [4.0, 4.2, 8.8],
        )

    # Chapter 1: Category Selection & Competitive Landscape Findings
    _d_sec_head(doc, "一、商品类别、价格及品牌分布", "基于零售商品库多页采样、头部厂商真实电商标价与品牌渠道格局输出的核心判断")
    conclusions = [c for c in (forensics.get("synthesized_conclusions") or []) if isinstance(c, Mapping)]
    findings = [f for f in (forensics.get("findings") or []) if isinstance(f, Mapping)]
    if conclusions:
        for c in conclusions[:4]:
            bd, bg = _tone_from_severity(str(c.get("severity") or ""))
            body = f"{c.get('evidence', '')}。{c.get('action', '')}".strip("。") + "。"
            _d_callout(doc, f"【{c.get('layer', '核查')}｜{c.get('severity', '核心发现')}】{c.get('headline', '')}", body, border_hex=bd, bg_hex=bg)
    elif findings:
        for f in findings[:4]:
            bd, bg = _tone_from_severity(str(f.get("risk_level") or ""))
            _d_callout(doc, f"【{f.get('layer', '核查')}】{f.get('title', '')}", f"{f.get('evidence', '')} 建议：{f.get('action', '')}", border_hex=bd, bg_hex=bg)

    # Chapter 2: High-DPI Visual Charts
    if figs and any(png_map.get(cid) for cid, _, _ in figs):
        _d_sec_head(doc, "二、品类价格带与竞争格局可视化图表", "涵盖价格带分档、四分位锚点、上架时间分布、GPC品类、头部品牌与平台渠道六维视图")
        for idx, (cid, ctitle, _svg) in enumerate(figs, start=1):
            if png_map.get(cid):
                p_cap = doc.add_paragraph()
                p_cap.paragraph_format.space_before = Pt(6)
                p_cap.paragraph_format.space_after = Pt(2)
                p_cap.paragraph_format.keep_with_next = True
                _d_run(p_cap.add_run(f"图 {idx}：{ctitle}"), size=9.2, bold=True, color=_DOC_NAVY)
                p_fig = doc.add_paragraph()
                p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_fig.paragraph_format.space_before = Pt(0)
                p_fig.paragraph_format.space_after = Pt(8)
                p_fig.add_run().add_picture(io.BytesIO(png_map[cid]), width=Cm(15.8))

    # Chapter 3: Price Quartiles & Price-Band Distribution
    price_bands = list(model.get("price_bands") or [])
    price_tiers = list(forensics.get("price_tiers") or [])
    if pq or price_bands or price_tiers:
        _d_sec_head(doc, "三、市场价格四分位锚点与价格带分档", "精准锁定 P25–P75 核心走量区间，识别配件引流款与高端溢价款断层")
        if pq and int(pq.get("n") or 0) > 0:
            _d_table(
                doc,
                ["有效标价样本", "最低价", "P25 下四分位", "中位价 (P50)", "样本均价", "P75 上四分位", "最高价", "四分位距 (IQR)"],
                [[
                    f"{pq['n']} 条", f"¥{pq['min']:,.2f}", f"¥{pq['p25']:,.2f}", f"¥{pq['median']:,.2f}",
                    f"¥{pq['mean']:,.2f}", f"¥{pq['p75']:,.2f}", f"¥{pq['max']:,.2f}", f"¥{pq['iqr']:,.2f}",
                ]],
                [2.3, 2.0, 2.2, 2.2, 2.1, 2.2, 2.0, 2.0],
            )
        if price_bands:
            _d_table(
                doc,
                ["价格带区间", "有效标价SKU数", "占有效标价样本比"],
                [[b.get("band"), f"{b.get('count', 0)} 条", b.get("share_pct", "-")] for b in price_bands],
                [6.4, 5.0, 5.6],
            )
        if price_tiers:
            _d_table(
                doc,
                ["市场价位分档", "SKU 数量", "分档占比"],
                [[t.get("tier"), f"{t.get('count', 0)} 条", t.get("share_pct", "-")] for t in price_tiers],
                [6.4, 5.0, 5.6],
            )

    # Chapter 4: Top Brands & Sub-Category Structure
    brands = list(model.get("brands") or [])
    cats = list(model.get("category_dist") or [])
    if brands or cats:
        _d_sec_head(doc, "四、头部品牌份额排行与细分品类结构", "列出前三品牌合计占比（CR3）、相关制造企业和主要商品类别")
        if brands:
            _d_table(
                doc,
                ["#", "品牌名称", "样本SKU数", "样本占比", "关联生产/品牌企业", "主营细分品类"],
                [[str(i), b.get("brand"), str(b.get("count", 0)), b.get("share_pct", "-"), b.get("enterprise", "-"), b.get("main_products", "-")] for i, b in enumerate(brands[:15], start=1)],
                [0.8, 2.4, 1.8, 1.8, 4.6, 5.6],
            )
        if cats:
            sku_n = max(1, len(model.get("skus") or []))
            _d_table(
                doc,
                ["#", "细分商品类目（GPC）", "样本SKU数", "占采样样本比"],
                [[str(i), c.get("category"), str(c.get("count", 0)), f"约 {int(c.get('count') or 0) * 100.0 / sku_n:.1f}%"] for i, c in enumerate(cats[:10], start=1)],
                [1.0, 10.6, 2.6, 2.8],
            )

    # Chapter 5: Representative Priced SKUs & Channel Coverage
    skus = list(model.get("skus") or [])
    channels = list(model.get("channels") or [])
    if skus or channels:
        _d_sec_head(doc, "五、代表性选品标价样本与平台渠道覆盖", "优先展示带有效公开标价的代表 SKU 锚点及国内外活跃平台店铺")
        if skus:
            priced_first = sorted(skus, key=lambda s: (0 if s.get("price_num") is not None else 1))
            _d_table(
                doc,
                ["#", "商品名称", "品牌", "所属企业", "标价", "品类/GPC", "来源"],
                [[str(i), s.get("name"), s.get("brand"), s.get("enterprise"), s.get("price_display"), s.get("gpc_category"), s.get("source")] for i, s in enumerate(priced_first[:20], start=1)],
                [0.8, 4.8, 1.8, 3.2, 1.7, 2.9, 1.8],
            )
        if channels:
            _d_table(
                doc,
                ["#", "店铺名称", "所属平台", "开店时间/站点", "店铺链接/备注"],
                [[str(i), c.get("shop_name"), c.get("platform"), c.get("open_time"), c.get("url")] for i, c in enumerate(channels[:15], start=1)],
                [0.8, 4.2, 2.6, 2.4, 7.0],
            )

    mkt_glossary = list(DOMAIN_GLOSSARY) + [
        ("价格四分位（P25 / P50 / P75）", "将有效标价 SKU 由低到高排序后位于 25%、50%（中位价）、75% 位置的标价锚点；P25–P75 代表主流核心成交价格带，抗极端高价干扰。"),
        ("头部品牌集中度（CR3）", "采样样本中排名前 3 个品牌合计占总样本频次的推算比例，用于衡量品类头部垄断程度与新品牌切入难度。"),
    ]
    _append_goods_appendix(doc, payload, mkt_glossary)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


def build_goods_scenario_docx(
    payload: Mapping[str, Any],
    output_path: pathlib.Path,
    *,
    cockpit_html: str = "",
) -> pathlib.Path:
    mode = resolve_scenario_mode(payload)
    if mode == "enterprise":
        return build_goods_enterprise_docx(payload, output_path, cockpit_html=cockpit_html)
    if mode == "market_category":
        return build_goods_market_docx(payload, output_path, cockpit_html=cockpit_html)

    meta = get_scenario_meta(mode)
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    if not cockpit_html:
        cockpit_html = render_overseas_market_html(payload) if mode == "overseas_market" else render_compare_html(payload)
    figs = _extract_echarts_svgs(cockpit_html)

    if mode == "overseas_market":
        m = core.get("overseas_market") or {}
        sname = str(m.get("keyword") or "跨境选品")
        cover_sub = f"海外市场池约 {m.get('overseas_total', 0):,} 家 · 多页实采 {m.get('sample_count', 0)} 家 · {len(m.get('platform_dist') or [])} 大跨境平台"
        cover_svg = _build_cover_banner_svg(f"{sname} · 跨境海外选品分析", cover_sub, meta["cover_tag"], gen_date)
    else:
        m = core.get("peer_compare") or {}
        sname = str(m.get("subject_name") or "多企商品对标")
        cover_sub = f"对标企业 {len(m.get('peers') or [])} 家 · SKU矩阵 / 上新节奏 / 渠道资历 / 专利与商标"
        cover_svg = _build_cover_banner_svg(f"{sname} · 横向对标专报", cover_sub, meta["cover_tag"], gen_date)

    batch: List[Tuple[str, str, int]] = [("cover_banner", cover_svg, 1180)]
    for cid, _t, svg_s in figs:
        batch.append((cid, svg_s, 960))
    png_map = _rasterize_svgs(batch)

    doc = _init_goods_doc(f"{sname} · {meta['docx_prefix']}（专项决策报告）")

    # Page 1 Cover Banner + KPIs + Executive Highlights
    if png_map.get("cover_banner"):
        p_img = doc.add_paragraph()
        p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_img.paragraph_format.space_before = Pt(0)
        p_img.paragraph_format.space_after = Pt(10)
        p_img.add_run().add_picture(io.BytesIO(png_map["cover_banner"]), width=Cm(17.1))
    else:
        p_t = doc.add_paragraph()
        _d_run(p_t.add_run(f"{sname} · {meta['docx_prefix']}（专项决策报告）"), size=18.0, bold=True, color=_DOC_NAVY)

    kpis = list(m.get("kpis") or [])
    if kpis:
        _d_table(
            doc,
            ["核心指标", "当前值", "业务口径说明"],
            [[k["label"], k["value"], k["hint"]] for k in kpis],
            [4.0, 4.2, 8.8],
        )

    def _embed_scenario_figs() -> None:
        for idx, (cid, ctitle, _svg) in enumerate(figs, start=1):
            if png_map.get(cid):
                p_cap = doc.add_paragraph()
                p_cap.paragraph_format.space_before = Pt(6)
                p_cap.paragraph_format.space_after = Pt(2)
                p_cap.paragraph_format.keep_with_next = True
                _d_run(p_cap.add_run(f"图 {idx}：{ctitle}"), size=9.2, bold=True, color=_DOC_NAVY)
                p_fig = doc.add_paragraph()
                p_fig.alignment = WD_ALIGN_PARAGRAPH.CENTER
                p_fig.paragraph_format.space_before = Pt(0)
                p_fig.paragraph_format.space_after = Pt(8)
                p_fig.add_run().add_picture(io.BytesIO(png_map[cid]), width=Cm(15.8))

    if mode == "overseas_market":
        plat_dist = list(m.get("platform_dist") or [])
        site_dist = list(m.get("site_dist") or [])
        sales_dist = list(m.get("sales_level_dist") or [])
        star_dist = list(m.get("star_level_dist") or [])
        fav_dist = list(m.get("favorable_rate_dist") or [])
        pq = dict(m.get("price_quartiles") or {})
        pbands = list(m.get("price_bands") or [])
        hot_kws = list(m.get("hot_keywords") or [])
        top_cats = list(m.get("top_categories") or [])

        _d_sec_head(
            doc,
            "一、海外平台集中度、国家站点与销量口碑结构",
            f"基于多页实采 {m.get('sample_count', 0)} 家跨境店铺，系统拆解平台分布、站点集中度与销量/星级/好评率分层",
        )
        sub1 = 1
        if plat_dist:
            _d_sub_head(doc, f"1.{sub1} 跨境电商平台分布统计（共 {len(plat_dist)} 大平台）")
            sub1 += 1
            _d_table(
                doc,
                ["#", "跨境电商平台", "样本店铺数", "样本占比"],
                [[str(i), p.get("platform"), f"{int(p.get('count') or 0)} 家", p.get("share_pct", "-")] for i, p in enumerate(plat_dist, start=1)],
                [1.2, 7.8, 4.0, 4.0],
            )
        if site_dist:
            _d_sub_head(doc, f"1.{sub1} 重点海外国家/站点分布（Top {min(len(site_dist), 10)}）")
            sub1 += 1
            _d_table(
                doc,
                ["#", "目标国家/站点", "样本店铺数", "占已标注站点比"],
                [[str(i), s.get("site"), f"{int(s.get('count') or 0)} 家", s.get("share_pct", "-")] for i, s in enumerate(site_dist[:10], start=1)],
                [1.2, 7.8, 4.0, 4.0],
            )
        if sales_dist or star_dist or fav_dist:
            _d_sub_head(doc, f"1.{sub1} 销量等级、星级与好评率分层结构")
            sub1 += 1
            if sales_dist:
                _d_table(
                    doc,
                    ["销量等级分层", "样本店铺数", "占比"],
                    [[x.get("level"), f"{int(x.get('count') or 0)} 家", x.get("share_pct", "-")] for x in sales_dist],
                    [7.4, 4.8, 4.8],
                )
            if star_dist:
                _d_table(
                    doc,
                    ["店铺星级口碑分层", "样本店铺数", "占比"],
                    [[x.get("bucket"), f"{int(x.get('count') or 0)} 家", x.get("share_pct", "-")] for x in star_dist],
                    [7.4, 4.8, 4.8],
                )
            if fav_dist:
                _d_table(
                    doc,
                    ["店铺好评率分层", "样本店铺数", "占比"],
                    [[x.get("bucket"), f"{int(x.get('count') or 0)} 家", x.get("share_pct", "-")] for x in fav_dist],
                    [7.4, 4.8, 4.8],
                )
        if figs and any(png_map.get(cid) for cid, _, _ in figs):
            _d_sub_head(doc, f"1.{sub1} 跨境海外选品五维可视化图谱（共 {len(figs)} 图）")
            _embed_scenario_figs()

        bm_all = list(m.get("benchmark_stores") or [])
        seen_bm: set[Tuple[str, str]] = set()
        bm_uniq: List[Mapping[str, Any]] = []
        for s in bm_all:
            bk = (_d_clean(s.get("store_name")), _d_clean(s.get("platform")))
            if bk not in seen_bm:
                seen_bm.add(bk)
                bm_uniq.append(s)
            if len(bm_uniq) >= 25:
                break
        _d_sec_head(
            doc,
            f"二、高销量·高口碑标杆跨境店铺选品池（共 {len(bm_uniq)} 家）",
            "自动剔除停业店铺，综合销量等级、好评率、星级与排名筛选代表性标杆卖家",
        )
        _d_table(
            doc,
            ["#", "店铺名称", "平台/站点", "销量", "星级/好评", "评价数", "关联国内主体"],
            [[str(i), s.get("store_name"), f"{s.get('platform')}·{s.get('site')}", s.get("sales_level"), f"{s.get('star_display')}/{s.get('fav_display')}", str(s.get("eval_count", 0)), s.get("enterprise_name")] for i, s in enumerate(bm_uniq, start=1)],
            [0.8, 3.6, 2.7, 1.5, 2.3, 1.4, 4.7],
        )

        rskus_all = list(m.get("reference_skus") or [])
        seen_rs: set[Tuple[str, str, str]] = set()
        rskus_uniq: List[Mapping[str, Any]] = []
        for r in rskus_all:
            rk = (_d_clean(r.get("name")), _d_clean(r.get("brand")), _d_clean(r.get("price_display")))
            if rk not in seen_rs:
                seen_rs.add(rk)
                rskus_uniq.append(r)
            if len(rskus_uniq) >= 30:
                break
        _d_sec_head(
            doc,
            f"三、出口厂商参考价格带锚点与海外 SKU 基准台账（前 {len(rskus_uniq)} / 共 {len(rskus_all)} 条）",
            "结合同品类出口制造企业真实标价锚定价格带四分位与代表性 SKU 基准",
        )
        if pq and int(pq.get("n") or 0) > 0:
            _d_sub_head(doc, "3.1 同品类出口厂商参考标价四分位与价格带分档")
            _d_table(
                doc,
                ["有效标价样本", "最低价", "P25 下四分位", "中位价 (P50)", "样本均价", "P75 上四分位", "最高价", "四分位距"],
                [[
                    f"{pq['n']} 条", f"¥{pq['min']:,.1f}", f"¥{pq['p25']:,.1f}", f"¥{pq['median']:,.1f}",
                    f"¥{pq['mean']:,.1f}", f"¥{pq['p75']:,.1f}", f"¥{pq['max']:,.1f}", f"¥{pq['iqr']:,.1f}",
                ]],
                [2.3, 2.0, 2.2, 2.2, 2.1, 2.2, 2.0, 2.0],
            )
        if pbands:
            _d_table(
                doc,
                ["参考价格带区间", "参考 SKU 数", "占有效标价样本比"],
                [[b.get("band"), f"{int(b.get('count') or 0)} 条", b.get("share_pct", "-")] for b in pbands],
                [6.6, 5.2, 5.2],
            )
        if rskus_uniq:
            _d_sub_head(doc, f"3.2 代表性海外/出口品类参考 SKU 基准台账（前 {len(rskus_uniq)} 条）")
            _d_table(
                doc,
                ["#", "参考商品名称", "品牌", "制造/品牌企业", "参考标价", "价位档位"],
                [[str(i), r.get("name"), r.get("brand"), r.get("enterprise"), r.get("price_display"), r.get("tier")] for i, r in enumerate(rskus_uniq, start=1)],
                [0.8, 5.4, 2.0, 4.0, 1.8, 3.0],
            )

        if hot_kws or top_cats:
            _d_sec_head(doc, "四、出海热销产品高频卖点词与跨类目延伸机会", "挖掘海外在营店铺商品标题高频词及跨类目搭配矩阵")
            if hot_kws:
                _d_sub_head(doc, f"4.1 海外热销产品高频词分布（Top {min(len(hot_kws), 12)}）")
                _d_table(
                    doc,
                    ["#", "热销高频词/核心卖点", "出现频次", "选品应用建议"],
                    [[str(i), k.get("keyword"), f"{int(k.get('count') or 0)} 次", "标题关键词与核心卖点配置参考"] for i, k in enumerate(hot_kws[:12], start=1)],
                    [1.2, 5.8, 3.0, 7.0],
                )
            if top_cats:
                _d_sub_head(doc, f"4.2 跨境店铺高频搭配类目（Top {min(len(top_cats), 8)}）")
                _d_table(
                    doc,
                    ["#", "关联主营类目", "涉及店铺数"],
                    [[str(i), c.get("category"), f"{int(c.get('count') or 0)} 家"] for i, c in enumerate(top_cats[:8], start=1)],
                    [1.5, 10.5, 5.0],
                )

        gloss = SCENARIO_GLOSSARY["overseas_market"]
    else:
        peers = list(m.get("peers") or [])
        launch_yrs = list(m.get("shared_launch_years") or [])
        patent_yrs = list(m.get("shared_patent_years") or [])
        chs = list(m.get("channel_ledger") or [])
        sku_ledger = list(m.get("sku_ledger") or [])

        _d_sec_head(
            doc,
            "一、多企商品矩阵、价格带与多维可视化对标",
            "横向比较零售与电商目录披露量、标价四分位、价格带、渠道与五维竞争力得分",
        )
        _d_sub_head(doc, "1.1 多企核心商品与商标与专利指标对照表")
        _d_table(
            doc,
            ["企业", "零售/电商目录披露量", "电商中位价", "上新峰值波次", "渠道(国内/海外)", "专利(发明%)", "有效商标"],
            [
                [
                    p["short_name"], f"{format_catalog_count(p['retail_total'])}/{format_catalog_count(p['ecom_total'])}", p["price_median_display"],
                    f"{p['launch_cadence']['peak_period']}({p['launch_cadence']['peak_count']})",
                    f"{p['total_store_count']}({p['domestic_store_count']}/{p['foreign_store_count']})",
                    f"{p['patent']['total']:,}({p['patent']['invention_pct']:.0f}%)",
                    f"{p['trademark']['valid']:,}",
                ]
                for p in peers
            ],
            [2.4, 2.5, 2.0, 2.5, 2.4, 2.9, 2.3],
        )

        # Price-band & Quartile comparison table
        _d_sub_head(doc, "1.2 有效标价四分位与价格带结构对照")
        price_rows: List[List[str]] = []
        for p in peers:
            pq_p = dict(p.get("price_quartiles") or {})
            if pq_p and int(pq_p.get("n") or 0) > 0:
                p_skus = [s for s in sku_ledger if s.get("short_name") == p["short_name"] and s.get("price_num") is not None]
                b_low = sum(1 for s in p_skus if float(s["price_num"]) < 100)
                b_mid = sum(1 for s in p_skus if 100 <= float(s["price_num"]) < 300)
                b_hi = sum(1 for s in p_skus if float(s["price_num"]) >= 300)
                band_str = f"<100元 {b_low}款 / 100–300元 {b_mid}款 / ≥300元 {b_hi}款"
                price_rows.append([
                    p["short_name"],
                    f"{pq_p['n']} 条",
                    f"¥{pq_p['min']:,.1f} ~ ¥{pq_p['max']:,.1f}",
                    f"¥{pq_p['p25']:,.1f} / ¥{pq_p['median']:,.1f} / ¥{pq_p['p75']:,.1f}",
                    f"¥{pq_p['mean']:,.1f}",
                    band_str,
                ])
            else:
                price_rows.append([
                    p["short_name"],
                    "0 条（条码库未标价）",
                    "-",
                    "-",
                    "-",
                    "当前采样为零售条码库样本，未附带公开电商标价",
                ])
        _d_table(
            doc,
            ["企业", "有效标价样本", "价格区间", "P25 / 中位价 / P75", "样本均价", "价格带结构 / 口径说明"],
            price_rows,
            [1.8, 2.4, 2.6, 3.6, 1.8, 4.8],
        )

        if figs and any(png_map.get(cid) for cid, _, _ in figs):
            _d_sub_head(doc, f"1.3 六维产品力与商标与专利可视化图谱（共 {len(figs)} 图）")
            _embed_scenario_figs()

        _d_sec_head(
            doc,
            "二、SKU 上架时间分布与研发专利年度趋势对照",
            "对比双方年度推新节奏、近年公开专利申请趋势及四类专利/商标防御结构",
        )
        p_w = round(13.0 / max(1, len(peers)), 2)
        if launch_yrs:
            _d_sub_head(doc, f"2.1 多企 SKU 年度上架时间分布对照（覆盖 {len(launch_yrs)} 个年份）")
            _d_table(
                doc,
                ["上新年份"] + [f"{p['short_name']}上新款数" for p in peers],
                [[str(y)] + [f"{int((p.get('launch_year_map') or {}).get(str(y), 0))} 款" for p in peers] for y in launch_yrs],
                [4.0] + [p_w] * len(peers),
            )
        if patent_yrs:
            _d_sub_head(doc, f"2.2 近年公开专利年度申请趋势对照（{patent_yrs[0]}–{patent_yrs[-1]}）")
            _d_table(
                doc,
                ["申请年份"] + [f"{p['short_name']}专利申请数" for p in peers],
                [[str(y)] + [f"{int(((p.get('patent') or {}).get('yearly_app') or {}).get(str(y), 0)):,} 件" for p in peers] for y in patent_yrs],
                [4.0] + [p_w] * len(peers),
            )
        _d_sub_head(doc, "2.3 研发专利四类结构与品牌商标矩阵对照")
        _d_table(
            doc,
            ["企业", "专利总量", "发明申请", "发明授权", "实用新型", "外观设计", "有效/总商标", "近一年新增/尼斯类"],
            [
                [
                    p["short_name"],
                    f"{p['patent']['total']:,}",
                    f"{p['patent']['invention_app']:,}",
                    f"{p['patent']['invention_lic']:,}",
                    f"{p['patent']['utility_model']:,}",
                    f"{p['patent']['appearance_design']:,}",
                    f"{p['trademark']['valid']:,}/{p['trademark']['total']:,}",
                    f"{p['trademark']['this_year']:,}件 / {p['trademark']['nice_classes']}类",
                ]
                for p in peers
            ],
            [1.6, 1.9, 1.9, 1.9, 1.9, 1.9, 3.0, 2.9],
        )

        if chs:
            _d_sec_head(
                doc,
                f"三、国内外电商店铺渠道与开店资历对照（共 {len(chs)} 家）",
                "完整梳理对标企业公开线上店铺矩阵、海内外区域布局与运营年限",
            )
            _d_table(
                doc,
                ["企业", "店铺名称", "平台", "区域", "开店时间", "运营资历", "主营品类/关键词"],
                [[c["short_name"], c["shop_name"], c["platform"], c["region_type"], c["found_time"], c["tenure_display"], c.get("hot_products", "-")] for c in chs[:25]],
                [1.6, 3.8, 1.8, 1.8, 2.0, 1.7, 4.3],
            )

        # Balanced Top 30 Representative SKU Comparison Ledger (up to 15 unique per peer)
        if sku_ledger:
            per_peer_cap = max(10, 30 // max(1, len(peers)))
            selected_skus: List[Mapping[str, Any]] = []
            seen_s: set[Tuple[str, str, str]] = set()
            for p in peers:
                cnt_p = 0
                for s in sku_ledger:
                    if s.get("short_name") != p["short_name"]:
                        continue
                    sk = (_d_clean(s.get("short_name")), _d_clean(s.get("name")), _d_clean(s.get("price_display")))
                    if sk not in seen_s:
                        seen_s.add(sk)
                        selected_skus.append(s)
                        cnt_p += 1
                    if cnt_p >= per_peer_cap:
                        break
            if len(selected_skus) < 30:
                for s in sku_ledger:
                    sk = (_d_clean(s.get("short_name")), _d_clean(s.get("name")), _d_clean(s.get("price_display")))
                    if sk not in seen_s:
                        seen_s.add(sk)
                        selected_skus.append(s)
                    if len(selected_skus) >= 30:
                        break
            _d_sec_head(
                doc,
                f"四、代表性商品 SKU 矩阵与标价快照对照台账（精选前 {len(selected_skus)} / 共 {len(sku_ledger)} 条）",
                "均衡抽取各对标企业代表性电商标价款与零售条码 SKU，直观比较品类结构与定价锚点",
            )
            _d_table(
                doc,
                ["#", "企业", "商品名称", "品牌", "品类/GPC", "标价", "上架日期", "来源口径"],
                [
                    [str(i), s.get("short_name"), s.get("name"), s.get("brand"), s.get("gpc"), s.get("price_display"), s.get("listed_date"), s.get("source")]
                    for i, s in enumerate(selected_skus, start=1)
                ],
                [0.8, 1.4, 5.2, 1.8, 2.6, 1.6, 1.8, 1.8],
            )

        gloss = SCENARIO_GLOSSARY["compare"]

    cf = m.get("caliber_formal") or {}
    _d_sec_head(doc, "口径与边界", "明确本次分析的数据范围、参考依据与使用边界")
    _d_table(
        doc,
        ["口径项", "详细说明"],
        [
            ["数据范围", cf.get("data_scope") or "-"],
            ["参考依据", cf.get("reference_basis") or "-"],
            ["需要注意的点", cf.get("attention_text") or "-"],
        ],
        [3.2, 13.8],
    )
    _d_sec_head(doc, "指标口径与专业术语注释", "统一核心指标统计口径与商业解读说明")
    _d_table(doc, ["专业术语 / 指标", "口径定义与解读提示"], [[t, d] for t, d in gloss], [4.2, 12.8])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


# --------------------------------------------------------------------------- #
# 4. Executive IM Decision Brief Markdown (.md)
# --------------------------------------------------------------------------- #

def render_goods_scenario_brief_md(payload: Mapping[str, Any]) -> str:
    mode = resolve_scenario_mode(payload)
    meta = get_scenario_meta(mode)
    core = payload.get("core_analysis") or {}
    ds = payload.get("data_source") or {}
    gen_date = str(ds.get("generated_at") or "")[:10] or "-"

    if mode == "overseas_market":
        m = core.get("overseas_market") or {}
        target = str(m.get("keyword") or "跨境选品")
        gloss = SCENARIO_GLOSSARY["overseas_market"]
    else:
        m = core.get("peer_compare") or {}
        target = str(m.get("subject_name") or "多企商品对标")
        gloss = SCENARIO_GLOSSARY["compare"]

    cf = m.get("caliber_formal") or {}
    hyg = m.get("data_hygiene") or {}
    kpis = list(m.get("kpis") or [])

    lines: List[str] = [
        f"# {meta['brief_prefix']} · {target}",
        "",
        "## 一、商品与渠道分析",
        "",
    ]
    for c in (m.get("executive_highlights") or [])[:4]:
        lines.append(f"- **【{c.get('tag', '-')}】{c.get('title', '-')}**：{highlight_conclusion_markdown(c.get('body', '-'))}")
    lines.extend([
        "",
        "## 二、口径与边界",
        "",
        f"- **数据范围**：{highlight_conclusion_markdown(cf.get('data_scope') or '-')}",
        f"- **参考依据**：{sanitize_scope_copy(cf.get('reference_basis') or '-')}",
        f"- **需要注意的点**：{sanitize_scope_copy(cf.get('attention_text') or '-')}",
        "",
        "## 三、核心量化指标一览",
        "",
        "| 指标 | 数值 | 口径说明 |",
        "| --- | --- | --- |",
    ])
    for k in kpis:
        lbl = str(k.get("label") or "-").replace("|", "\\|")
        val = str(k.get("value") or "-").replace("|", "\\|")
        hint = sanitize_scope_copy(k.get("hint") or "-").replace("|", "\\|")
        lines.append(f"| **{lbl}** | `{val}` | {hint} |")

    if mode == "overseas_market":
        lines.extend(["", "## 四、平台分布与高销量·高口碑标杆精选", ""])
        for p in (m.get("platform_dist") or [])[:6]:
            lines.append(f"- **跨境平台**：`{p['platform']}` — {p['count']} 家（{p['share_pct']}）")
        lines.append("")
        for s in (m.get("benchmark_stores") or [])[:8]:
            lines.append(
                f"- **标杆店铺**：`{s['store_name']}`（{s['platform']} · {s['site']}）｜{s['sales_level']}｜"
                f"星级/好评 `{s['star_display']} / {s['fav_display']}`｜评价 {s['eval_count']:,} 条｜关联：{s['enterprise_name']}"
            )
    else:
        lines.extend(["", "## 四、多企核心维度横向对照", "", "| 对标企业 | 零售/电商目录披露量 | 电商中位价 | 上新峰值波次 | 渠道(国内/海外) | 专利总量(发明%) | 有效商标 |", "| --- | --- | --- | --- | --- | --- | ---: |"])
        for p in (m.get("peers") or []):
            lines.append(
                f"| **{p['short_name']}** | `{format_catalog_count(p['retail_total'])} / {format_catalog_count(p['ecom_total'])}` | `{p['price_median_display']}` | "
                f"`{p['launch_cadence']['peak_period']} ({p['launch_cadence']['peak_count']}款)` | "
                f"`{p['total_store_count']}店 ({p['domestic_store_count']}/{p['foreign_store_count']})` | "
                f"`{p['patent']['total']:,} ({p['patent']['invention_pct']:.1f}%)` | `{p['trademark']['valid']:,}` |"
            )

    lines.extend([
        "",
        "## 五、数据问题发现以及处理方式",
        "",
        f"- **核查总览**：{highlight_conclusion_markdown(hyg.get('summary_text') or '-')}",
    ])
    for fa in (hyg.get("findings_and_actions") or []):
        lines.append(f"- **{fa.get('问题类型', '-')}**：{highlight_conclusion_markdown(fa.get('发现情况', '-'))} → 处理方式：{highlight_conclusion_markdown(fa.get('处理方式', '-'))}")

    lines.extend(["", "## 六、指标口径与专业术语注释", ""])
    for t, d in gloss:
        lines.append(f"- **{t}**：{d}")
    lines.extend([
        "",
        "---",
        f"注：完整交互式筛选看板、矢量图表与可编辑 Office 台账请查看同目录 `.html`、`.pdf`、`.xlsx` 与 `.docx` 文件（生成日期：{gen_date}）。",
    ])
    return "\n".join(lines).rstrip() + "\n"
