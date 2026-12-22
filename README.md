# 商品选品、跨境分层与多企业商品与知识产权对比（`goods-skill`）

面向电商运营、跨境出海选品、品牌产品规划与采购寻源人员，提供四大单服务闭环分析场景：

1. **单企业商品矩阵与上新节奏（`--enterprise`）**：多页采集零售条码与电商目录 SKU、提取上架日期波次与 GPC 细分品类，核验品牌、渠道及商标与专利权属。
2. **国内品类市场价格带与选品（`--keyword`）**：按品类关键词检索全网零售目录与头部厂商真实电商标价，测算 P25 / 中位价 / P75 价格分位、头部品牌 CR3 与渠道分布。
3. **跨境海外选品与销量口碑分层（`--mode overseas_market`）**：多页采集海外跨境网店池（亚马逊、速卖通、虾皮、中国制造网国际站等），完成销量等级、星级/好评率、站点集中度与标杆选品池建模，并叠加同品类出口厂商标价校准参考价格带。
4. **多企业商品矩阵与商标与专利横向对标（`--compare`）**：横向对比 2–5 家企业的零售/电商 SKU 体量、上新节奏波次、国内外渠道开店资历、品牌矩阵及专利四类结构/商标防线。

全场景统一交付 **可编辑 Word 专报（`.docx`，含独立 A4 报告封面、中文字体使用微软雅黑，语言设为 `zh-CN`、顶部「数据洞察」、2x Retina 高清内嵌图表、结构化分析表及文末两个附录）+ 结构化数据包（`data.json`）**，并通过 `verify_gate.py` 内置交付质量校验。

## 一句话安装

### 给智能体的一句话安装指引（旷湖 SKILL 平台）

将下方整段复制给你的 AI 智能体，仅替换最后一行的 Token 即可完成安装、配置并按需正式执行真实查询：

```text
请帮我安装并配置 goods-skill：
1. 阅读并遵循本 Skill 的 SKILL.md 与 README.md，仓库地址按网络环境二选一：
   国外环境：https://github.com/handaas/goods-skill
   国内环境：https://gitee.com/handaas/goods-skill
   按当前环境规范安装到实际包含 SKILL.md 的目录；保留已有配置，不默认全局注册。
2. 使用旷湖 SKILL 平台在线 MCP：配置 GOODS_MCP_URL（默认地址 https://mcp.handaas.com/goods/goods_bigdata，平台返回地址优先）；不部署本地 MCP，不索要 INTEGRATOR_ID / SECRET_ID / SECRET_KEY。
3. 将下方提供的完整 GOODS_MCP_TOKEN 仅作为本 Skill 专属环境变量 GOODS_MCP_TOKEN 注入运行 Python 的进程，不要配置或复用其他共享或跨 Skill 令牌变量；环境变量必须真正到达该进程，原样保留逗号等字符，不拆分、不解码、不放进 URL、不手动加 Bearer，不写入仓库、README、SKILL.md、示例配置、报告或终端历史，也不回显 Token 或原始鉴权错误。
4. 按本指引正式执行真实查询：使用 collect_data.py --build 按业务场景生成 Word 专报（.docx）、结构化 data.json，并通过 verify_gate.py 完成交付质量验收。安装依赖后在 Skill 目录运行 scripts/install_charts.py 校验离线 ECharts（隔离网络可用 --from-dir 指定本地资源目录），生成离线图表需要 Node.js，Word 高清图谱嵌入需本机可用 Chromium / Chrome / Edge。
5. 仅返回脱敏结果：安装目录、服务连接与工具元数据状态、真实查询数据范围与交付文件路径；缺少地址或 Token 时明确指出缺失项。

GOODS_MCP_TOKEN：<在此粘贴本人在旷湖 SKILL 平台获取的 goods-skill 专属完整 Token>
```

### 命令行手动安装与环境变量配置

```bash
python3 -m pip install -r goods-skill/requirements.txt
python3 -m playwright install chromium
python3 goods-skill/scripts/install_charts.py

# （可选）配置远程在线 MCP 服务地址与专属令牌；未配置时自动连接本地 handaas-mcp-server
export GOODS_MCP_URL="https://mcp.handaas.com/goods/goods_bigdata"
export GOODS_MCP_TOKEN="<你的专属令牌>"
```

独立检出时从 Skill 根目录运行同一组命令，路径去掉前面的 `goods-skill/` 前缀即可。隔离网络可用 `python3 scripts/install_charts.py --from-dir <本地图表资源目录>` 校验并安装 ECharts 及许可证；图表生成和成品查看均支持离线。

生成 Word 需要 Node.js 和可启动的浏览器。离线环境请预先准备好 Chromium，或使用已安装的 Chrome、Edge。截图失败时，脚本会重新启动浏览器并重绘一次；若仍失败，按 `goods_chart_*` 提示检查依赖、浏览器启动或截图阶段，修复后可直接使用已有的 `data.json` 重编，无须重新查询。

> **令牌安全提示**：专属 `GOODS_MCP_TOKEN` 由你妥善保管，仅通过受控环境变量或客户端密钥设置注入，**切勿提交到 Git 代码仓库、写入 URL、日志或对话记录中**；如发生泄露请立即轮换。

## 运行环境与接入说明

- **运行依赖**：Python 3.10+（核心依赖见 [requirements.txt](requirements.txt)）；Node.js（推荐当前 LTS，用于本地 ECharts 静态 SVG 预渲染及 HTML 内联脚本校验；查看已生成成品无需 Node.js）；Word 专报依赖 `python-docx` 与 `Pillow`（本地生成 A4 场景封面插图），2x 高清图表通过 Playwright Chromium 或本机 Chrome / Edge 确定性软件渲染；若尚未安装浏览器，可执行 `python3 -m playwright install chromium`。
- **远程在线接入（推荐）**：在运行 Python 的进程中注入 `GOODS_MCP_URL` 与 `GOODS_MCP_TOKEN`；客户端直接读取进程环境变量，不从 Skill 目录配置文件读取密钥。接入后可运行 `python3 scripts/validate_config.py --allow-placeholders` 与 `python3 scripts/mcp_client.py ping` 核验连通与工具元数据。
- **本地 STDIO 联调（可选）**：未配置远程 URL 时，通过 `scripts/mcp_server_wrapper.py` 自动拉起相邻仓库 `handaas-mcp-server` 下的专属服务；网关凭据保留在服务端 `.env` 中（可用 `HANDAAS_MCP_SERVER_ROOT` 与 `HANDAAS_UNIFIED_ENV` 指定路径），本 Skill 不读取、不复制、不打印密钥。
- **查询边界与质量口径**：传入 `--dry-run` 仅使用离线样例验证链路、不消耗接口额度；省略 `--dry-run` 且连接配置就绪时将发起真实业务查询。所有示例命令中的 `output/` 路径均为本机输出目录，不包含在远端 Git 仓库中；`data.json` 在 `data_source.quality_report` 中分列章节覆盖率（`section_coverage_pct`）、各范围明细覆盖（`detail_coverage`）与字段完整率（`field_completeness`），并在 `data_source.call_usage` 记录调用统计与 `BILLING_UNKNOWN` 保护状态；分页与断点环境变量支持 `HANDAAS_TAIL_PAGES`（0–10，调整满足条件时的尾页补采上限）、`HANDAAS_STRATIFIED_PAGES=1`（超百页大样本场景按位置分段抽样）、`HANDAAS_CHECKPOINT_BATCH`（同自然日同条件复用已校验分页断点，存放在本机 `output/.page-checkpoints/`）。
- **Word 跨平台版式与零截断门禁**：Word 专报采用场景化 A4 全出血封面、跨平台无衬线字体回退链（`微软雅黑` → `PingFang SC` / `Noto Sans CJK SC`，避免 macOS/Linux 字体变形）与分句完整性保护；每次构建由 `scripts/verify_gate.py` 自动核验文件组合、图文一致、括号闭合、无截断残尾与零内部工程术语泄露。

## 使用方法

### 1. 离线样例快速验证

```bash
python3 goods-skill/scripts/collect_data.py \
  --enterprise "示例智能硬件有限公司" --dry-run \
  --output-dir goods-skill/output/dry_demo --build
```

### 2. 单企业商品矩阵与上新节奏分析

```bash
python3 goods-skill/scripts/collect_data.py \
  --enterprise "华为技术有限公司" --max-pages 6 \
  --output-dir goods-skill/output/goods_huawei \
  --build
```

### 3. 国内品类市场价格带与选品调研

```bash
python3 goods-skill/scripts/collect_data.py \
  --keyword "咖啡机" --max-pages 6 \
  --output-dir goods-skill/output/goods_market_coffee \
  --build
```

### 4. 跨境海外选品与销量星级分层

```bash
python3 goods-skill/scripts/collect_data.py \
  --mode overseas_market --keyword "power bank" \
  --output-dir goods-skill/output/goods_overseas_powerbank \
  --build
```

跨境选品常规最多采集 6 页海外店铺和 1 页同品类零售商品。总量稳定且少量补页可取全时，默认每个范围最多追加 2 页。填写 `--max-pages` 可限定页数并关闭补页。可通过环境变量 `HANDAAS_TAIL_PAGES` 将补页上限设为 0 至 10 页。

### 5. 多企业商品矩阵与商标与专利横向对标

```bash
python3 goods-skill/scripts/collect_data.py \
  --compare "安克创新科技股份有限公司,小米科技有限责任公司" --max-pages 6 \
  --output-dir goods-skill/output/goods_compare_anker_xiaomi \
  --build
```

对标时零售商品沿用基础页数，电商商品默认最多 4 页。默认每页 10 条。显式加 `--page-size 50` 时，电商可用 50 条一页，零售仍按 10 条一页。可加 `--compare-product-pages '安克创新科技股份有限公司:ecommerce=39'` 或 `--compare-product-pages '小米科技有限责任公司:retail=184'`，只调整指定企业和类别的页数上限（1 至 300）。同一范围只能指定一次。

总量变化、页面截断或宽页实际返回条数异常时，停止相应查询并保留此前已验证的记录。报告列出电商目录披露量、读取行数和按完整记录去重后的条数。同名商品如价格、来源或其他返回字段有差异，会分别保留。独立货号数量有待核验。

### 6. 基于已有 `data.json` 重编译与交付检查

```bash
python3 goods-skill/scripts/build_deliverables.py \
  --input goods-skill/output/goods_huawei/data.json \
  --output-dir goods-skill/output/goods_huawei

python3 goods-skill/scripts/verify_gate.py goods-skill/output/goods_huawei
```

企业零售与电商商品明细可用 `HANDAAS_STRATIFIED_PAGES=1` 启用分层取页。至少有 100 个结果页、本次预算至少 3 页且每个分段至少覆盖 3 页时，按来源返回顺序分段取页，页数预算保持不变。企业或对标模式可加 `--retail-sample-tail`，让零售末层取最后一个整页。报告列明采样页、条码归并后的记录数及上架日期和品类的样本口径。跨境选品总量变化时停止。

```bash
HANDAAS_STRATIFIED_PAGES=1 python3 goods-skill/scripts/collect_data.py \
  --enterprise 华为技术有限公司 --source retail --max-pages 48 --retail-sample-tail \
  --no-deep-probe --output-dir goods-skill/output/goods_huawei_coverage --build
```

## 交付物清单

全场景严格交付以下 2 项文件（零 `.html` / `.xlsx` / `.md` / `.pdf` 冗余文件）：

| 交付物类型 | 适用场景 | 核心内容 |
| :--- | :--- | :--- |
| 可编辑 Word 专报（`*.docx`） | 全场景（企业 / 品类 / 跨境 / 对标） | 独立 A4 报告封面（首页隐藏页眉页脚，采用场景插图）、中文字体使用微软雅黑，语言设为 `zh-CN`、核心 KPI、顶部「数据洞察」、多张 2x Retina 高清内嵌 ECharts 图表、价格带/品牌/SKU/渠道/知产对照表，以及文末两个附录（`附录一：口径与边界` + `附录二：指标口径与专业术语注释`） |
| 结构化数据包（`data.json`） | 全场景 | 完整清洗后的结构化业务数据、`data_insights`、分页覆盖与 `quality_report` |

### 快速查看示例交付物

全部业务场景示例成品已整理在 [examples/README.md](examples/README.md)，点击下方链接可直接快速查看：

| 示例场景 | 模式 | 快速查看 |
| --- | --- | --- |
| 安克 vs 小米 · 多企商品矩阵与护城河横向对标报告 | `compare` | [Word](examples/goods_compare_anker_xiaomi/竞争企业商品与知识产权比较报告_安克_vs_小米.docx) · [JSON](examples/goods_compare_anker_xiaomi/data.json) · [说明](examples/goods_compare_anker_xiaomi/README.md) |
| 华为技术有限公司 商品大数据报告 | `enterprise` | [Word](examples/goods_huawei/企业商品矩阵分析专报_华为技术有限公司.docx) · [JSON](examples/goods_huawei/data.json) · [说明](examples/goods_huawei/README.md) |
| 咖啡机 · 市场品类价格带与选品分析报告 | `market_category` | [Word](examples/goods_market_coffee/品类价格带与选品专报_咖啡机.docx) · [JSON](examples/goods_market_coffee/data.json) · [说明](examples/goods_market_coffee/README.md) |
| power bank · 跨境海外选品与渠道格局分析报告 | `overseas_market` | [Word](examples/goods_overseas_powerbank/跨境海外选品与渠道格局专报_power_bank.docx) · [JSON](examples/goods_overseas_powerbank/data.json) · [说明](examples/goods_overseas_powerbank/README.md) |

## 目录结构与延伸阅读

```text
goods-skill/
├── README.md                      # 安装、配置与使用指南
├── PRODUCT_README.md              # 面向业务用户的产品介绍与场景说明
├── SKILL.md                       # 智能体使用契约、场景路由与写作规范
├── requirements.txt               # 本 Skill 独立运行依赖
├── agents/openai.yaml             # 智能体元数据定义
├── assets/config.example.json     # 脱敏示例配置
├── examples/                      # 业务场景示例交付物与说明（见 examples/README.md）
├── references/
│   ├── deliverable-spec.md        # 交付物规格说明
│   └── mcp-tools-reference.md     # Goods MCP 实际工具参考
└── scripts/
    ├── collect_data.py            # 数据采集、清洗、建模与 data.json 生成
    ├── build_deliverables.py      # 按场景清单离线编译交付物
    ├── verify_gate.py             # 交付物结构、图文、零截断与防泄露门禁
    ├── install_charts.py          # 离线 ECharts 校验与安装
    ├── mcp_client.py              # 专属单域 MCP 客户端
    ├── validate_config.py         # 环境与配置自检
    └── mcp_server_wrapper.py      # 本地 STDIO 服务安全启动器
```

- [使用流程、意图路由与执行契约（SKILL.md）](SKILL.md)
- [产品介绍与业务场景说明（PRODUCT_README.md）](PRODUCT_README.md)
- [业务场景示例交付物总览（examples/README.md）](examples/README.md)
- [交付物规格说明（`goods-skill`）](references/deliverable-spec.md)
- [Goods MCP 实际工具参考](references/mcp-tools-reference.md)
