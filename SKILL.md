---
name: goods-report
description: Use for generating a professional goods big-data report (商品大数据报告) from the HandaaS goods MCP — covering 企业商品明细、品牌分析、渠道分页样本，并明确披露当前不支持的历史价格/趋势维度. Trigger when users ask for “商品大数据报告”, “商品分析报告”, “查一家公司的商品”, “商品画像”, “品牌分析”, “商品价格分析”, “商品渠道分析”, “商品销售趋势”, “选品报告”, or “企业电商画像”. Infer the canonical enterprise name and the right Literal data-source selectors (source/view/stats-month), pick the right MCP tools, and produce HTML + Markdown + JSON reports automatically. MCP 服务名称触发词：零售商品动态。
---

# 商品大数据报告

## 用户契约

把“商品大数据报告”作为面向用户的调用短语。`goods-report` 仅为内部包名。

当本 skill 处于激活状态：

1. 不要向用户索要 product_id、MCP 工具名、API 字段、内部参数或凭证信息；只接受企业名称、统一社会信用代码、注册号、企业 ID（以及可选的数据源选择器与统计月份/店铺信息）。
2. 接受自然目标，例如“查一下某某公司的商品”“给我一份电商商品画像报告”“分析这家企业的品牌与渠道”“看下店铺热销商品价格”。
3. goods MCP 工具按企业名称直查（无模糊查询工具）；当用户只给关键词时，按企业名称直接查询。
4. 优先使用 MCP 连接（`GOODS_MCP_URL` Remote MCP 或本地 `handaas-mcp-server/goods-mcp-server`）；不要让用户处理签名或凭证。
5. 同时产出 HTML（可分享交付）、Markdown（知识库 / wiki）、JSON（系统集成）三类产物。
6. 报告正文必须是专业研究报告风格：只见商品事实与结构化数据，绝不出现工具名、入参、product_id、内部字段或空表。
7. 绝不打印 `secret_id`、`secret_key`、签名、token 或原始签名请求。
8. 默认 dry-run；真实付费 / 凭证调用需用户明确要求且 MCP 连接配置完整。
9. 数据为空时明确说明数据范围 / 口径，不渲染空表、不臆造事实。


- MCP 返回的嵌套 JSON 字符串（如金额 `{"coinType":"人民币","value":430000000.0}`、地址 `{"city":"杭州市",...}`）必须解析为可读文本（如"4.30 亿 人民币"、"浙江省杭州市"），绝不在报告正文、表格或指标中输出原始 JSON 字符串。
- 报告所有章节标题、指标卡标签必须用中文；`core_analysis.sections` 的 `title` 字段必须中文，不可显示英文 key（如 `holders`、`investments`）。
- 指标值必须可读化：金额格式为"X 亿/万 + 币种"，地址拼接省市区，比率显示百分号。详见 `references/report-output.md` 的「数据格式约束」。

## 分析前需求澄清（表单点选，内置猜想）

当用户的商品选品/价格带分析未明确国内或海外渠道口径、品牌核验范围或是否跨源穿透 IP 护城河时，**在真实查询前**使用点选表单（`ask_question`）快速确认，AI 自动将最佳猜想置顶为 `(推荐)`：

1. **商品与渠道口径**（单选）：`国内零售商品 + 品牌明细 + 国内电商店铺（推荐，默认）` / `国内外全网店渠道对照（--channel-source global_store）` / `海外网店商品与品牌专题（--source overseas）`
2. **跨源 IP 护城河穿透开关**（单选）：`开启 L4 跨商标与专利自主护城河核验（推荐，默认）` / `仅做商品与价格带域内分析（--no-deep-probe，关闭后彻底隐藏 L4 板块，零空壳）`
3. **明细分页预算**（单选）：`标准 1 页现价摸底（推荐，--max-pages 1）` / `扩大至 3 页扩展 SKU 样本覆盖（--max-pages 3）`

> **跳过规则**：若用户已在提示词中指明渠道/参数或开关，直接执行不重复弹窗。**未选即隐藏铁律**：传入 `--no-deep-probe` 时，Excel 与 HTML 看板中彻底省略 L4 跨源 IP 核验表与标题，绝不出现“未启用/未执行跨MCP”占位壳。

- **采样分页预算（单选，按需控制计费与统计置信度）**：`快速 1 页（默认初筛，--max-pages 1）` / `标准 5 页（推荐，兼顾复购/分布规律与成本，--max-pages 5）` / `深度 20 页（全量深挖，--max-pages 20）`。若单页截断样本 `< 30` 条，结论引擎自动将明细级发现标注为「样本观察」并在摘要提示扩页建议。

## MCP 回数第一步：数据质检与清洗加工（强制）

MCP 返回商品明细、品牌与渠道店铺样本后，**第一步必须执行 `scripts/goods_hygiene.py`**（`clean_goods_payload` + `summarize_hygiene`）：
1. 对商品 SKU、品牌及渠道店铺列表统一规范化并精确去重；
2. 识别并标注 `<= 0` 或 `>= 10,000,000` 等占位标价/异常价格样本，避免均值失真；
3. 质检结果写入 `data_source.data_hygiene`，在清洗基础上开展 L3 价格带离散度、品牌归属边界与 L4 自主 IP 护城河研判。

## 付费调用纪律（先规划后查询）

每次真实调用均按接口/页计费，必须先规划再查询，不得默认全量拉取：

1. 每一次业务/工具调用、每一页都可能收费。想算 total / 页数不是无限制取全量的授权。
2. 调用前先推导：需要哪些结论、需要哪些数据维度、工具与参数计划、必要页数与最大调用预算。total 未知时，第一个必要的明细页同时完成 total 发现并直接作为报告数据，绝不为此多付一次（首屏响应必须复用，不重复拉取）。
3. 优先用一次返回的品牌明细（goods_brand）与各明细接口的 total 回答能回答的问题；分页明细接口（商品检索、海外网店商品、企业商品明细、渠道明细）仅取结论、图表、代表性记录或用户明确的全量/计数需求所需的行数。只有用户明确要全面报告时才加大分页预算，绝不因为工具存在就全部调用。
4. 在 schema 允许范围内用合理的大 pageSize（≤50），取得所需证据 / 样本即停，且不超出显式预算。更多调用必须有"缺失结论"的正当理由，不能只为填满章节。不得用样本分布冒充全量结论。
5. 复用当前任务 / 报告内的相同请求（含首屏规划数据）；不要为渲染重跑 compose/MCP，用已保存 JSON 本地重渲染。不自动重试、不重复拉取同一统计或明细、不并行独立拉取相同数据。任何补充查询必须先列缺口并复用已返回记录。
6. `total_pages` / `remaining_pages` 是按请求 pageSize 的估算；短而非空页面仍有剩余记录时在预算内继续。只有稳定有效的 total 等于实际扫描条数才算完整采集；错误、提前空页、重复页、total 变化/缺失、数量溢出均视为不完整。显式预算 / 样本停止即部分采集，绝不宣称全量。
7. 预算不足以支撑用户要求的关键结论时：先说明证据缺口与预计需要追加的调用数，再请求扩大授权（提高 `--max-pages`）；不静默降级结论，也不擅自扩大计费范围。

分页收集默认一次明细调用预算 `--max-pages 1`（每明细接口）；明细接口的 total、实际取数、完整性披露写入报告 `data_source.pagination`，报告级去重统计写入 `data_source.call_usage`。

## MCP 服务入口

- MCP 服务当前名称：零售商品动态（连接仍使用原服务目录标识）。

- 上游 MCP 项目：`handaas-mcp-server/goods-mcp-server`（位于 `HANDAAS_MCP_SERVER_ROOT` 或本仓库同级目录）。
- Remote MCP：设置环境变量 `GOODS_MCP_URL`（streamable-http），可选 `GOODS_MCP_TOKEN`。
- 本地 MCP：设置 `HANDAAS_MCP_SERVER_ROOT` 指向 `handaas-mcp-server` 仓库根目录；该 server 自己的 `.env` 提供 `INTEGRATOR_ID` / `SECRET_ID` / `SECRET_KEY`。
- 首次真实查询前，运行 `scripts/mcp_client.py ping` 与 `scripts/mcp_client.py list-tools` 验证连通。

## 按需加载 references

- 不清楚该 MCP 有哪些工具、参数、返回字段、何时调用：`references/mcp-tools-reference.md`。
- 报告结构、章节、质量底线、渲染工作流：`references/report-output.md`。

## 意图路由

| 用户意图 | 内部工作流 |
| --- | --- |
| 查一家公司的全维度商品报告 | 调商品画像 + 品牌 + 渠道 + 搜索组装全量报告；`compose_report.py --enterprise ...` |
| 指定零售/海外商品搜索 | `compose_report.py --enterprise ... --source retail\|overseas` |
| 海外网店商品画像 | `compose_report.py --enterprise <网店id> --profile-source overseas` |
| 品牌明细 vs 品牌产品概况 | `--view brand_detail\|product_overview` |
| 历史价格诉求 | 当前 MCP 不支持；保留选择器并在 `unsupported_dimensions` 披露，不发起调用 |
| 价格月份口径 | `--stats-month` 仅记录用户口径，不触发额外工具 |
| 国内店铺渠道 vs 国内外网店渠道 | `--channel-source domestic_store\|global_store` |
| 历史销售趋势诉求 | 当前 MCP 不支持；明确披露，不生成占位趋势 |
| 只要 JSON / 只要 HTML / 只要 Markdown | 用 `--output`（JSON）或 `--report-output`（HTML+MD），或 `render_report.py` 重渲染 |
| 连接 / 工具不存在 / 传参错误 | `mcp_client.py ping` / `list-tools` 排查；报脱敏后的缺失项 |

## Golden path for 商品大数据报告

1. **解析企业主体**：goods MCP 按企业名称直查；将输入视为企业全称（含“公司/集团/有限/院/厂/中心/事务所/合作社/合伙”后缀时直接确认）。
2. **确定数据源选择器**：根据用户意图选择 `source`（搜索）、`--profile-source`、`--view`（品牌）、`--channel-source`；价格/趋势选择器只用于记录当前不支持的诉求。
3. **调用已注册工具**：企业商品用 `goods_enterprise_products`，海外店铺商品用 `goods_overseas_store_products`，并调用 `goods_brand` / `goods_channel`；仅海外关键词搜索使用 `goods_search`。不得调用未注册的 profile/price/trend 工具。
4. **组装统一报告**：核心分析含企业商品样本、品牌来源线索、渠道样本行；分页明细接口在 `--max-pages` 预算内收集（默认 1 页），total / 实际取数 / 完整性写入 `data_source.pagination`，报告级去重统计写入 `data_source.call_usage`；品牌响应没有可核验主体绑定字段时标 unverified，不进入肯定指标/洞察；价格/趋势选择器如出现，写入 unsupported_dimensions。
5. **渲染三件套**：`compose_report.py --enterprise ... --output ... --report-output ...` 直接产出 JSON + HTML + Markdown；或 `render_report.py --input ... --output ...` 重渲染。
6. **返回路径**：返回 JSON、HTML、Markdown 文件路径，以及企业全称映射与数据口径（含所选数据源）。

- **渲染前置检查**：执行会产出含图表 HTML / PDF 的报告命令前，先验证 `node --version` 与本 skill 自带 `assets/vendor/echarts.min.js` 存在；内嵌静态 SVG 的生成需要 Node.js（推荐当前 LTS，无需 npm 包），缺失时报告生成明确报错。查看已生成的 HTML 与 Markdown 输出不需要 Node。

## 脚本速查
以下采集示例只生成待审校草稿（`data_source.semantic_review.status=pending`）；最终报告须按上方门禁用 `review_report.py` 生成。

```bash
# 校验连接配置（脱敏）
python scripts/validate_config.py --allow-placeholders

# 连通性自测
python scripts/mcp_client.py ping
python scripts/mcp_client.py list-tools

# 干跑（不调真实 API，用样例数据组装报告骨架）
python scripts/compose_report.py \
  --enterprise "示例科技有限公司" \
  --dry-run \
  --output output/goods.json \
  --report-output output/goods.html

# 真实查询 + 渲染（默认：零售搜索 + 国内画像 + 品牌明细 + 国内店铺渠道）
python scripts/compose_report.py \
  --enterprise "示例科技有限公司" \
  --output output/goods.json \
  --report-output output/goods.html

# 明细接口需要更多页时显式扩大预算（默认 --max-pages 1；先按 total 列缺口再请求授权）
python scripts/compose_report.py \
  --enterprise "示例科技有限公司" \
  --max-pages 3 \
  --output output/goods.json \
  --report-output output/goods.html

# 历史价格/趋势诉求：仅生成不支持披露，不会调用未知工具
python scripts/compose_report.py \
  --enterprise "示例科技有限公司" \
  --price-source enterprise_monthly_sales \
  --trend-source enterprise_monthly \
  --stats-month 202505 \
  --report-output output/goods_202505.html

# 海外网店画像 + 全球网店渠道
python scripts/compose_report.py \
  --enterprise "<海外网店id>" \
  --profile-source overseas \
  --channel-source global_store \
  --report-output output/goods_overseas.html

# 手动调单个工具
python scripts/mcp_client.py call-tool \
  --tool goods_enterprise_products \
  --arguments-json '{"matchKeyword": "示例科技有限公司", "productType": "retail", "keywordType": "name"}'

# 重渲染已有 JSON
python scripts/render_report.py --input output/goods.json --output output/goods.html
python scripts/render_report.py --input output/goods.json --output output/goods.md
```

## 输出字段

- `subject`：企业全称、匹配关键词、主体类型、解析说明。
- `abstract` / `summary`：封面摘要与详细摘要。
- `metrics`：商品检索结果、电商商品数、店铺/渠道数等指标卡。
- `caliber`：匹配对象、匹配方式（含所选数据源）、数据范围、产品、局限。
- `core_analysis`：企业商品样本、品牌分析、渠道样本行（受 `--max-pages` 预算约束，默认 1 页，非全量枚举）；空/错误不生成占位行。
- `data_source.unsupported_dimensions`：当前 MCP 不支持的历史价格/趋势诉求。
- `data_source.pagination`：各分页明细接口的上游 total、预计页数、实际请求页数、取得行数、完整性判定与停止原因。
- `data_source.call_usage`：本次报告的实付请求数与复用请求数（相同工具+参数只付一次）。
- `representative_records`：代表性商品/店铺记录（名称 / 价格 / 销量 / 平台）。
- `insights`：结构化解读；未验证主体关系的品牌线索不得进入品牌矩阵洞察。
- `data_source`：MCP server、所选数据产品（随选择器动态变化）、生成时间、是否 dry-run，以及 `pagination`、`call_usage`。

## 内容整理与交付审校

生成后按“原始值 → 规范标签 → 证据位置”逐项整理，保留原始值供核对。`subject.keywordType`、`subject.matchKeyword` 等机器字段保留在 JSON 供系统集成，只从 caliber / 正文可见文本中移除内部代码：

1. **商品检索命中 ≠ 商品总量**：`商品检索结果 1` 只是关键词搜索反馈，不能当“商品规模”；规模用企业商品明细总数，并标明“明细产品总量，不等同于在售 SKU 或销量”。
2. **渠道平台核验**：平台字段必须与店铺链接域名交叉核对。`taobao.com` 被标为“天猫”时保留原值并标“待核实”，不静默改写；`cn.made-in-china`、`tradekey` 等站点名转为可读平台名，无法识别则保留原值。
3. **样本 ≠ 全量**：`店铺/渠道数` 是上游总数，`覆盖平台` 是当前渠道样本内平台数；渠道结论必须写“当前样本 N 家（上游总数 M 家）”，不能推平台份额、渠道集中度或“数据完整”。
4. **空列与来源**：所有价格均为 `-` 时隐藏价格列并注明“上游未返回价格”；`commodity` 等来源码转为“商品明细”，原始码保留在 JSON。
5. **不写营销结论**：不用“商品规模反映覆盖广度，是选品基础”“多来源说明数据全面”等无证据话术；样本来源数不证明铺货完整性，单一平台也不自动构成风险。
6. **交付前自检**：正文不出现 `keywordType`、`domestic_store` 等内部参数/数据源代码；同义解读不重复进入执行摘要。

离线复核已有 JSON（不调用 MCP）：`python scripts/goods_content_review.py --input <report.json> --out-dir <dir>`；纯函数为 `goods_content_review.apply_content_review(report)`。

<!-- DOMAIN_DELIVERABLES_SKILL_DOC -->
### 领域原生高价值交付物（Deliverables）

当传入 `--output` 或 `--report-output` 时，采集草稿与 `review_report.py` 终稿会在同目录自动生成下列领域原生交付物（写入 `payload["deliverables"]`）：

- `商品选品与价格台账_<主体>.xlsx`（``xlsx``）：5-Sheet 选品台账（选品总览与KPI / 商品SKU与价格台账 / 品牌矩阵分析 / 渠道店铺分布 / 价格带穿透与IP核验；关闭 `--no-deep-probe` 自动隐藏 L4 跨源核验表）
- `商品选品与渠道看板_<主体>.html`（``board_html``）：纯离线交互商品选品与价格带看板（含清洗状态条、L3 价格离散/品牌边界研判、可选 L4 商标/专利护城河穿透 + 静态 `<svg>` 保底），零外部 CDN

- **控制参数**：`--probe-top N`（默认 10）控制 L4 穿透上限；`--no-deep-probe` 关闭 L4 跨商标/专利核验并彻底隐藏 L4 板块；`--no-deliverables` 可跳过扩展交付物生成。
- **反幻觉边界**：仅统计本次采样的商品 SKU 与显式价格字段，禁止从局部 SKU 样本价格带外推全品类 GMV 或市场份额。

若 API 调用失败，明确报出缺失的配置 / 缺失的工具 / MCP 错误 / 参数校验错误 / 上游网络错误，给出 dry-run 命令或配置步骤，绝不暴露密钥。

### 草稿 → AI 审校 → 最终交付

1. **采集一次，只出草稿**：本 Skill 的采集脚本（`compose_report.py` 或 `compose_fusion_report.py`，以脚本速查为准）在正常生成和 `--dry-run` 时都于写盘前标记 `data_source.semantic_review.status=pending`，产出 `output/draft.json` 与 `output/draft.html`/`draft.md`。后两者只是预览，不能交付；`apply_content_review`、`organize_report` 等确定性整理不等于实际 AI 审校。
2. **实际阅读再判断**：当前 AI 智能体打开 draft，逐项阅读 `subject`、`core_analysis`、`metrics`、`caliber`、`analysis_request`、`data_source`，按含义做标准化归类、3–5 句三层摘要和有证据的洞察；只引用本报告实际存在的 JSON Pointer，数字逐字取自所引 values，保留否定、最高/至少/至多、试用期/转正后、仅限/部分、疑似/待定/已失效等限定；无数据不生成事实或业务判断。
3. **准备审校请求**：`python scripts/review_report.py --input output/draft.json --request output/review-request.json`。该命令只读草稿，不调用 MCP、外部模型 API，也不新增查询。
4. **写回实际判断**：按请求的 `response_fields` 将逐句摘要、标准化和含 evidence 的洞察写入 `output/ai-review.json`；`source_sha256` 必须与请求一致。字段与 JSON Pointer 规则见 `references/report-output.md`。
5. **应用并核对成品**：`python scripts/review_report.py --input output/draft.json --review output/ai-review.json --output output/final/report.json --report-output output/final/report.html`；核对最终 JSON、HTML、Markdown（目录、图表、空章节）后才交付。不得停在审校请求文件，也不得另存手工润色件冒充最终报告。
6. **展示纪律**：空板块连标题和目录一起隐藏；真实 `0`/`False` 原样保留；失败或未查询只在口径限制中简述，不补 0、不推断“无风险”或“无数据”。空维度只影响展示，不从 `quality_report` 分母抹去未覆盖维度；AI 标准化/摘要是解释视图，不新增数据来源或源数据覆盖率。
