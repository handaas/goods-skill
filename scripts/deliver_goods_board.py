#!/usr/bin/env python3
"""Offline interactive Goods Selection, Market Category Price-Band & Brand-Channel Board HTML generator."""
from __future__ import annotations

import html
import json
import pathlib
from typing import Any, Dict, List, Mapping

from goods_catalog_model import build_goods_catalog_model
from static_charts import embed_static_charts


def _esc(val: Any) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def _classify_sku_series(skus: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Derive a meaningful multi-bucket product series / sub-line distribution from SKU titles & GPC categories."""
    rules = [
        ("AirEngine 无线接入点", ("airengine",)),
        ("Eudemon 安全防火墙", ("eudemon",)),
        ("HiSec 网络安全服务器", ("hisec", "hsep-")),
        ("SecoManager 安全管理", ("secomanager", "scm-")),
        ("安全审计与威胁检测", ("logauditor", "das1580", "uma1520", "firehunter", "fh6000")),
        ("USG 企业防火墙", ("usg",)),
        ("擎云商用笔记本/PC", ("擎云", "matebook", "笔记本")),
        ("光接入与企业网关", ("optixstar", "hg8010", "ekitengine", "网关", "光猫")),
        ("Mate 系列", ("mate ", "mate60", "mate70", "mate50", "matex", "matepad")),
        ("Pura / P 系列", ("pura", "p60", "p70", "p50")),
        ("nova 系列", ("nova",)),
        ("畅享系列", ("畅享",)),
        ("Watch·手环穿戴", ("watch", "手环", "手表", "band")),
        ("FreeBuds·音频声学", ("freebuds", "freelace", "耳机", "音箱", "sound")),
        ("平板与笔记本", ("pad", "平板", "电脑")),
        ("路由与全屋智能", ("路由", "router", "全屋", "鸿蒙智家", "门锁", "智慧屏")),
    ]
    counts: Dict[str, int] = {}
    for s in skus:
        nm = str(s.get("name") or s.get("商品名称") or "").strip()
        nm_low = nm.lower()
        gpc = str(s.get("gpc_category") or s.get("品类/GPC") or "").strip()
        bucket = ""
        for label, keys in rules:
            if any(k in nm_low for k in keys):
                bucket = label
                break
        if not bucket:
            if gpc and gpc != "-":
                leaf = gpc.split("/")[-1].strip()
                bucket = leaf[:14] if leaf else "其他细分品类"
            else:
                bucket = "其他配件与衍生品"
        counts[bucket] = counts.get(bucket, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) > 10:
        head = ranked[:9]
        other_sum = sum(v for _, v in ranked[9:])
        head.append(("其他细分系列", other_sum))
        ranked = head
    return [{"series": k, "count": v} for k, v in ranked if v > 0]


def _chart_block(title: str, chart_type: str, spec: Dict[str, Any]) -> str:
    spec_json = html.escape(json.dumps(spec, ensure_ascii=False), quote=True)
    return (
        '<div class="chart-card">'
        f'<div class="panel-title">{_esc(title)}</div>'
        f'<div class="chart-canvas" data-chart="{_esc(chart_type)}" data-spec="{spec_json}"></div>'
        '</div>'
    )


def render_goods_board_html(payload: Mapping[str, Any]) -> str:
    """Render standalone offline HTML Goods Selection & Market Price-Band Board."""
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
    vendor_path = pathlib.Path(__file__).resolve().parents[1] / "assets" / "vendor" / "echarts.min.js"
    vendor_js = vendor_path.read_text(encoding="utf-8") if vendor_path.exists() else ""

    charts: List[str] = []
    if model.get("price_bands"):
        charts.append(
            _chart_block(
                "市场品类价格带分布（有效标价 SKU 样本）" if is_market else "采样 SKU 价格带分布（仅限当前样本）",
                "bar",
                {
                    "type": "bar",
                    "orient": "v",
                    "names": [b["band"] for b in model["price_bands"]],
                    "values": [b["count"] for b in model["price_bands"]],
                },
            )
        )
    if pq and pq.get("n", 0) >= 2:
        charts.append(
            _chart_block(
                "价格四分位锚点对比（P25 / 中位价P50 / P75 / 均价，元）",
                "bar",
                {
                    "type": "bar",
                    "orient": "v",
                    "names": ["P25 下四分位", "中位价 (P50)", "P75 上四分位", "样本均价"],
                    "values": [float(pq["p25"]), float(pq["median"]), float(pq["p75"]), float(pq["mean"])],
                },
            )
        )
    lc = model.get("launch_cadence") if isinstance(model.get("launch_cadence"), Mapping) else {}
    lc_series = list(lc.get("series") or [])
    if lc_series and int(lc.get("dated_count") or 0) >= 2:
        gran_lbl = "月度" if lc.get("granularity") == "month" else "年度"
        charts.append(
            _chart_block(
                f"SKU 上架时间与发布波次（{gran_lbl}，有效上架日期 {lc.get('dated_count', 0)} 条）",
                "bar",
                {
                    "type": "bar",
                    "orient": "v",
                    "names": [str(x["period"]) for x in lc_series],
                    "values": [int(x["count"]) for x in lc_series],
                    "unit": "款",
                },
            )
        )
    if model.get("category_dist"):
        top_cat = list(model["category_dist"])[:8][::-1]
        charts.append(
            _chart_block(
                "细分商品类目（GPC）分布 TOP8",
                "bar",
                {
                    "type": "bar",
                    "orient": "h",
                    "names": [str(c["category"])[:22] for c in top_cat],
                    "values": [int(c["count"]) for c in top_cat],
                    "unit": "条",
                },
            )
        )
    brands_list = list(model.get("brands") or [])
    skus_list = list(model.get("skus") or [])
    if len(brands_list) > 1:
        top_b = brands_list[:10][::-1]
        charts.append(
            _chart_block(
                "头部品牌 SKU 份额分布 TOP10" if is_market else "识别品牌商品数分布",
                "bar",
                {
                    "type": "bar",
                    "orient": "h",
                    "names": [str(b["brand"])[:18] for b in top_b],
                    "values": [int(b["count"]) for b in top_b],
                    "unit": "款",
                },
            )
        )
    elif len(skus_list) >= 5:
        series_dist = _classify_sku_series(skus_list)
        if len(series_dist) >= 3:
            top_ser = series_dist[:10][::-1]
            charts.append(
                _chart_block(
                    "主营商品系列/细分品类分布",
                    "bar",
                    {
                        "type": "bar",
                        "orient": "h",
                        "names": [str(x["series"])[:18] for x in top_ser],
                        "values": [int(x["count"]) for x in top_ser],
                        "unit": "款",
                    },
                )
            )
    elif brands_list and not charts:
        top_b = brands_list[:10][::-1]
        charts.append(
            _chart_block(
                "识别品牌商品数分布",
                "bar",
                {
                    "type": "bar",
                    "orient": "h",
                    "names": [str(b["brand"])[:18] for b in top_b],
                    "values": [int(b["count"]) for b in top_b],
                },
            )
        )
    if model.get("platform_dist"):
        charts.append(
            _chart_block(
                "电商平台与渠道分布占比",
                "pie",
                {
                    "type": "pie",
                    "donut": True,
                    "data": [{"name": p["platform"], "value": int(p["count"])} for p in model["platform_dist"][:10]],
                },
            )
        )
    if not charts:
        qr = (payload.get("data_source") or {}).get("quality_report") or {}
        cov = int(qr.get("coverage_pct") or 0)
        pop, tot = qr.get("populated_sections", 0), qr.get("total_sections", 0)
        charts.append(
            _chart_block(
                "商品选品维度证据覆盖度（不外推全渠道总销量）",
                "gauge",
                {"type": "gauge", "value": cov, "max": 100, "level": f"覆盖 {cov}%（{pop}/{tot} 节）"},
            )
        )
    charts_html = f'<div class="chart-grid">{"".join(charts)}</div>'

    kpi_html = "".join(
        f'<div class="kpi"><div class="kl">{_esc(k["label"])}</div>'
        f'<div class="kv">{_esc(k["value"])}</div>'
        f'<div class="kh">{_esc(k["hint"])}</div></div>'
        for k in model.get("kpis") or []
    )
    disc_html = (
        '<div class="notice">'
        + "".join(f'<div>• {_esc(d)}</div>' for d in model.get("disclosures") or [])
        + "</div>"
        if model.get("disclosures")
        else ""
    )

    quartile_card_html = ""
    if pq:
        quartile_card_html = (
            '<div class="card"><div class="panel-title">市场价格四分位统计摘要（元）</div>'
            '<table><thead><tr><th>有效标价样本数</th><th>最低价</th><th>P25 下四分位</th><th>中位价 (P50)</th><th>样本均价</th><th>P75 上四分位</th><th>最高价</th><th>四分位距 (IQR)</th></tr></thead>'
            f'<tbody><tr><td><strong>{pq["n"]} 条</strong></td><td>¥{pq["min"]:,.2f}</td><td>¥{pq["p25"]:,.2f}</td>'
            f'<td><strong>¥{pq["median"]:,.2f}</strong></td><td>¥{pq["mean"]:,.2f}</td><td>¥{pq["p75"]:,.2f}</td>'
            f'<td>¥{pq["max"]:,.2f}</td><td>¥{pq["iqr"]:,.2f}</td></tr></tbody></table></div>'
        )

    brand_card_html = ""
    if is_market and model.get("brands"):
        b_tr = "".join(
            f'<tr><td><strong>{_esc(b["brand"])}</strong></td><td>{b["count"]}</td><td>{_esc(b.get("share_pct", "-"))}</td>'
            f'<td>{_esc(b.get("enterprise", "-"))}</td><td>{_esc(b.get("main_products", "-"))}</td></tr>'
            for b in model.get("brands") or []
        )
        brand_card_html = (
            '<div class="card"><div class="panel-title">头部品牌与代表厂商份额排行</div>'
            '<table><thead><tr><th>品牌名称</th><th>样本SKU数</th><th>样本占比</th><th>关联生产/品牌企业</th><th>主营细分品类</th></tr></thead>'
            f'<tbody>{b_tr}</tbody></table></div>'
        )

    if is_market:
        sku_head = "<tr><th>商品名称</th><th>品牌</th><th>所属企业</th><th>价格</th><th>品类/GPC</th><th>上架日期</th><th>来源</th></tr>"
        sku_rows_html = "".join(
            f'<tr data-src="{_esc(s["source"])}">'
            f'<td><strong>{_esc(s["name"])}</strong></td>'
            f'<td>{_esc(s.get("brand", "-"))}</td>'
            f'<td>{_esc(s.get("enterprise", "-"))}</td>'
            f'<td><code>{_esc(s["price_display"])}</code></td>'
            f'<td>{_esc(s.get("gpc_category", "-"))}</td>'
            f'<td>{_esc(s.get("listed_date", "-"))}</td>'
            f'<td><span class="badge">{_esc(s["source"])}</span></td></tr>'
            for s in model.get("skus") or []
        ) or '<tr><td colspan="7" style="color:#64748b;">当前未返回 SKU 商品样本明细。</td></tr>'
    else:
        has_ent_rich = any(
            s.get("brand") not in (None, "", "-")
            or s.get("gpc_category") not in (None, "", "-")
            or s.get("listed_date") not in (None, "", "-")
            for s in (model.get("skus") or [])
        )
        if has_ent_rich:
            sku_head = "<tr><th>商品名称</th><th>品牌</th><th>品类/GPC</th><th>价格</th><th>上架日期</th><th>来源</th></tr>"
            sku_rows_html = "".join(
                f'<tr data-src="{_esc(s["source"])}">'
                f'<td><strong>{_esc(s["name"])}</strong></td>'
                f'<td>{_esc(s.get("brand", "-"))}</td>'
                f'<td>{_esc(s.get("gpc_category", "-"))}</td>'
                f'<td><code>{_esc(s["price_display"])}</code></td>'
                f'<td>{_esc(s.get("listed_date", "-"))}</td>'
                f'<td><span class="badge">{_esc(s["source"])}</span></td></tr>'
                for s in model.get("skus") or []
            ) or '<tr><td colspan="6" style="color:#64748b;">当前未返回 SKU 商品样本明细。</td></tr>'
        else:
            sku_head = "<tr><th>商品名称</th><th>价格</th><th>来源</th></tr>"
            sku_rows_html = "".join(
                f'<tr data-src="{_esc(s["source"])}">'
                f'<td><strong>{_esc(s["name"])}</strong></td>'
                f'<td><code>{_esc(s["price_display"])}</code></td>'
                f'<td><span class="badge">{_esc(s["source"])}</span></td></tr>'
                for s in model.get("skus") or []
            ) or '<tr><td colspan="3" style="color:#64748b;">当前未返回 SKU 商品样本明细。</td></tr>'

    chan_rows_html = "".join(
        f'<tr><td><strong>{_esc(c["shop_name"])}</strong></td>'
        f'<td><span class="badge">{_esc(c["platform"])}</span></td>'
        f'<td>{_esc(c["open_time"])}</td>'
        f'<td>{_esc(c["keywords_count"])}</td>'
        f'<td style="word-break:break-all;font-size:12px;">{_esc(c["url"])}</td></tr>'
        for c in model.get("channels") or []
    ) or '<tr><td colspan="5" style="color:#64748b;">当前未返回电商渠道店铺记录。</td></tr>'

    srcs = sorted({str(s.get("source") or "") for s in (model.get("skus") or []) if s.get("source")})
    opts_html = '<option value="">全部来源</option>' + "".join(f'<option value="{_esc(s)}">{_esc(s)}</option>' for s in srcs)
    hygiene_html = (
        f'<div class="notice" style="border-left-color:#0284c7;background:var(--badge);color:var(--badge-fg);">'
        f'<strong>数据问题发现以及处理方式：</strong>{_esc(hygiene.get("summary_text"))}</div>'
        if hygiene.get("summary_text") else ""
    )
    findings = [f for f in (forensics.get("findings") or []) if isinstance(f, Mapping)]
    cross_rows = [c for c in (forensics.get("cross_verifications") or []) if isinstance(c, Mapping)] if deep_on else []
    forensics_html = ""
    if findings or cross_rows:
        f_tbl = ""
        if findings:
            f_tr = "".join(
                f'<tr><td><span class="badge">{_esc(f.get("layer"))}</span></td><td><strong>{_esc(f.get("title"))}</strong></td>'
                f'<td>{_esc(f.get("risk_level"))}</td><td>{_esc(f.get("evidence"))}</td><td>{_esc(f.get("action"))}</td></tr>'
                for f in findings
            )
            f_tbl = f'<table><thead><tr><th>维度</th><th>核查事项</th><th>关注级别</th><th>客观事实依据</th><th>选品建议</th></tr></thead><tbody>{f_tr}</tbody></table>'
        c_tbl = ""
        if deep_on and cross_rows:
            c_tr = "".join(
                f'<tr><td><strong>{_esc(c.get("核验维度"))}</strong></td><td><code>{_esc(c.get("来源") or c.get("来源MCP"))}</code></td><td>{_esc(c.get("核查结果"))}</td><td><span class="badge">{_esc(c.get("关注级别"))}</span></td></tr>'
                for c in cross_rows
            )
            c_tbl = f'<div class="panel-title" style="margin-top:14px;">商标与专利权属核验</div><table><thead><tr><th>核验维度</th><th>数据来源</th><th>核查结果</th><th>关注级别</th></tr></thead><tbody>{c_tr}</tbody></table>'
        forensics_html = (
            '<div class="card"><div class="panel-title">商品价格、上架时间与品牌分布</div>'
            f'{f_tbl}{c_tbl}</div>'
        )

    title_suffix = "市场品类价格带与选品分析看板" if is_market else "商品选品与渠道价格带看板"
    sub_line = (
        f"生成时间：{_esc(model.get('generated_at'))} ｜ 纳入 SKU：{len(model.get('skus') or [])} 条 ｜ 识别品牌：{len(model.get('brands') or [])} 个 ｜ 离线自包含"
        if is_market
        else f"生成时间：{_esc(model.get('generated_at'))} | 品牌归属状态：{_esc(model.get('brand_evidence_status'))} | 离线自包含"
    )
    sku_json = json.dumps({"subject": model.get("subject_name"), "rows": model.get("skus") or []}, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(model.get('subject_name'))} · {title_suffix}</title>
<style>
:root{{--bg:#f4f7fb;--card:#fff;--ink:#0f172a;--muted:#475569;--navy:#0b3768;--accent:#0284c7;--border:#dbe3ef;--amber-bg:#fef3c7;--amber-fg:#92400e;--badge:#e8f1fa;--badge-fg:#0b3768;}}
body.theme-dark{{--bg:#0b1220;--card:#111a2e;--ink:#e2e8f0;--muted:#94a3b8;--navy:#1e3a5f;--accent:#38bdf8;--border:#24324d;--amber-bg:#3b2d12;--amber-fg:#fcd34d;--badge:#1b2c48;--badge-fg:#93c5fd;}}
*{{box-sizing:border-box;}}body{{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;line-height:1.55;}}
.topbar{{background:var(--navy);color:#fff;padding:18px 28px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;}}
.topbar h1{{margin:0;font-size:20px;}}.topbar .sub{{font-size:12px;opacity:.85;margin-top:4px;}}
.actions{{display:flex;gap:8px;flex-wrap:wrap;}}.btn{{border:1px solid rgba(255,255,255,.3);background:rgba(255,255,255,.12);color:#fff;padding:6px 12px;border-radius:6px;cursor:pointer;font-size:12px;}}
.wrap{{max-width:1280px;margin:0 auto;padding:20px;display:flex;flex-direction:column;gap:16px;}}
.notice{{background:var(--amber-bg);color:var(--amber-fg);border-left:4px solid #d97706;padding:10px 14px;border-radius:8px;font-size:12.5px;}}
.kpi-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;}}
.kpi{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:14px;}}
.kl{{font-size:12px;color:var(--muted);}}.kv{{font-size:22px;font-weight:700;color:var(--navy);margin:4px 0;}}body.theme-dark .kv{{color:var(--accent);}}.kh{{font-size:11.5px;color:var(--muted);}}
.chart-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:16px;}}
.chart-card,.card{{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:15px;}}
.panel-title{{font-weight:700;color:var(--navy);font-size:14px;margin-bottom:10px;border-bottom:2px solid var(--border);padding-bottom:6px;}}
body.theme-dark .panel-title{{color:var(--accent);}}
.chart-canvas{{width:100%;height:280px;}}
.filter-bar{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px;align-items:center;}}
.filter-bar input,.filter-bar select{{padding:6px 10px;border:1px solid var(--border);border-radius:6px;background:var(--card);color:var(--ink);font-size:13px;}}
table{{width:100%;border-collapse:collapse;font-size:13px;}}th{{background:var(--navy);color:#fff;text-align:left;padding:8px 10px;}}td{{padding:8px 10px;border-bottom:1px solid var(--border);vertical-align:top;}}
.badge{{display:inline-block;padding:2px 8px;border-radius:999px;background:var(--badge);color:var(--badge-fg);font-size:11.5px;}}
@media print{{.actions,.filter-bar{{display:none !important;}}}}
</style>
</head>
<body>
<div class="topbar">
  <div>
    <h1>{_esc(model.get('subject_name'))} · {title_suffix}</h1>
    <div class="sub">{sub_line}</div>
  </div>
  <div class="actions">
    <button class="btn" onclick="document.body.classList.toggle('theme-dark')">深浅切换</button>
    <button class="btn" id="btnSkuCsv" type="button">导出 SKU CSV</button>
    <button class="btn" onclick="window.print()">打印/导出 PDF</button>
  </div>
</div>
<div class="wrap">
  <div class="kpi-grid">{kpi_html}</div>
  {quartile_card_html}
  {charts_html}
  {forensics_html}
  {brand_card_html}
  <div class="card">
    <div class="panel-title">商品 SKU 与价格样本台账（共 <span id="skuCnt">{len(model.get('skus') or [])}</span> 条）</div>
    <div class="filter-bar">
      <input id="qInput" type="search" placeholder="搜索商品名称 / 品牌 / 企业..." oninput="filterSku()">
      <select id="srcSelect" onchange="filterSku()">{opts_html}</select>
    </div>
    <div style="overflow-x:auto;">
      <table><thead>{sku_head}</thead><tbody id="skuBody">{sku_rows_html}</tbody></table>
    </div>
  </div>
  <div class="card">
    <div class="panel-title">渠道与店铺覆盖明细</div>
    <div style="overflow-x:auto;">
      <table><thead><tr><th>店铺名称</th><th>平台</th><th>开店时间/站点</th><th>在售商品/关键词数</th><th>店铺链接/关联主体</th></tr></thead><tbody>{chan_rows_html}</tbody></table>
    </div>
  </div>
</div>
<script>{vendor_js}</script>
<script>
const SKU_DATA = {sku_json};
function filterSku(){{
  var q=(document.getElementById('qInput').value||'').trim().toLowerCase();
  var src=document.getElementById('srcSelect').value||'';
  var vis=0;
  document.querySelectorAll('#skuBody tr[data-src]').forEach(function(tr){{
    var txt=tr.textContent.toLowerCase();
    var ok=(!q||txt.indexOf(q)>=0)&&(!src||tr.getAttribute('data-src')===src);
    tr.style.display=ok?'':'none';
    if(ok)vis++;
  }});
  var el=document.getElementById('skuCnt');if(el)el.textContent=vis;
}}
document.getElementById('btnSkuCsv').onclick=function(){{
  var head=['商品名称','品牌','所属企业','价格','品类/GPC','来源','上架日期'];
  var lines=[head.join(',')].concat((SKU_DATA.rows||[]).map(function(s){{
    return [s.name,s.brand,s.enterprise,s.price_display,s.gpc_category,s.source,s.listed_date]
      .map(function(v){{return '"'+String(v==null?'':v).replace(/"/g,'""')+'"';}}).join(',');
  }}));
  var blob=new Blob(['\\uFEFF'+lines.join('\\n')],{{type:'text/csv;charset=utf-8;'}});
  var a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=(SKU_DATA.subject||'商品')+'_SKU价格台账.csv';a.click();
}};
(function(){{
  if(typeof echarts==='undefined'||typeof handaasChartOption!=='function')return;
  document.querySelectorAll('.chart-frame').forEach(function(frame){{
    var c=frame.querySelector('.chart-canvas');
    if(!c)return;
    try{{
      var spec=JSON.parse(c.getAttribute('data-spec')||'null');
      var opt=handaasChartOption(spec);
      if(!opt)return;
      c.style.display='block';
      var chart=echarts.init(c);
      chart.setOption(opt);
      frame.setAttribute('data-chart-state','interactive');
      var st=frame.querySelector('.chart-static');if(st)st.style.display='none';
    }}catch(e){{}}
  }});
}})();
</script>
</body>
</html>"""
    if 'class="chart-canvas"' in html_doc:
        return embed_static_charts(html_doc, vendor_path)
    return html_doc


def write_goods_board_html(payload: Mapping[str, Any], output_path: str | pathlib.Path) -> pathlib.Path:
    out = pathlib.Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_goods_board_html(payload), encoding="utf-8")
    return out
