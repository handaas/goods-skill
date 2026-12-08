# 商品选品、价格带与品牌矩阵分析（`goods-skill`）

面向电商运营、产品定价与消费品研究人员，支持单企业在售商品 SKU/品牌/价格带盘点，以及按商品品类关键词开展跨企业市场价格带分位（P25/中位/P75）与热销单品选品调研，输出交互网页看板、A4 PDF 报告、Excel 选品台账、文字速报与 `data.json`。

## 一句话安装

```bash
pip install -r goods-skill/requirements.txt

# （可选）配置远端商品 MCP 服务地址与令牌；未配置时自动连接本地 handaas-mcp-server
export GOODS_MCP_URL="https://mcp.handaas.com/goods/goods_bigdata"
export GOODS_MCP_TOKEN="<你的专属令牌>"
```

> **令牌安全提示**：专属 `GOODS_MCP_TOKEN` 由你妥善保管，仅通过受控环境变量或客户端密钥设置注入，请勿写入 URL、代码仓库、日志或对话记录中，如发生泄露请立即轮换。

## 使用方法

### 1. 离线样例快速验证

```bash
python3 goods-skill/scripts/collect_data.py \
  --enterprise "示例智能硬件有限公司" --dry-run \
  --output-dir goods-skill/output/v2/dry_demo --build
```

### 2. 单企业商品与价格带分析

```bash
python3 goods-skill/scripts/collect_data.py \
  --enterprise "华为技术有限公司" \
  --output-dir goods-skill/output/v2/goods_case \
  --build --pdf
```

### 3. 品类关键词市场选品与价格带调研

```bash
python3 goods-skill/scripts/collect_data.py \
  --keyword "咖啡机" \
  --output-dir goods-skill/output/v2/goods_market_coffee \
  --build --pdf
```

### 4. 交付质量检查

```bash
python3 goods-skill/scripts/verify_gate.py --dir goods-skill/output/v2/goods_case
```
