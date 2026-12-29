# DINGPAN — A 股实时市场分析、集合竞价监控与策略复盘平台

整合 A 股实时快讯、情绪周期、主力资金流、早/尾盘集合竞价监控、TradingView 交互式 K 线技术图形、多策略 LLM 走势推演与历史胜率归因闭环的量化研究 Web 平台。

> 免责声明：**仅供数据分析研究，不构成投资建议。**

---

## 核心特性

- **强制中国时区（`TZ=Asia/Shanghai`）**：所有容器、APScheduler 精细时段调度、日志及数据库时间戳严格锁定上海时间。
- **双代理彻底解耦**：
  - `DATA_PROXY_URL`：仅作用于国内行情/快讯请求（AKShare / 东财 / 财联社 / Tushare）。
  - `LLM_PROXY_URL`：仅作用于海外大模型 API 请求（Gemini OpenAI Endpoint / DeepSeek / OpenAI）。
- **防风控与无痛降级**：内置随机退避重试与熔断器；非交易时段自动读缓存；限流/断网自动降级 `Live -> Cached -> Mock`，界面右上角实时展示数据源状态灯。
- **双模型 AI 引擎 + 规则引擎降级**：
  - `LLM_FAST_MODEL`：高频快讯清洗打标与自选股截图视觉识别。
  - `LLM_REASONING_MODEL`：4 种内置策略预设（短线情绪/中线波段/事件驱动/自定义）下的 1–5 交易日多情景走势推演与 9:26 早盘竞价简报。
  - 未配置 `LLM_API_KEY` 时自动启用内置规则量化引擎推演，保障核心功能完整可用。
- **外部自选股同步中心（兼容同花顺，零抓包）**：支持 `.txt`/`.csv`/`.xlsx`（自动识别 UTF-8/GBK/GB18030）与剪贴板文本解析、AI 截图识别交叉核验、三栏 Diff 增量合并、核心池 ≤ 20 上限保护、反向导出纯 6 位代码 `.txt` 与 BOM `.csv`，并附本地文件监听同步脚本 `scripts/local_watchlist_sync.py`。
- **客观事实表与策略信号严格分离**：支持 15:30 幂等归档、16:00 跳过停牌按后复权价回填前瞻收益、手动历史回补与完整风控归因统计（毛/净胜率、可调双边费率、剔除一字板开关、盈亏比、期望收益、Profit Factor、最大回撤、最大连亏、等权曲线、多维分组归因与 UTF-8 BOM CSV 导出）。

---

## 快速启动

### 1. 环境准备
```bash
cp .env.example .env
# 按需填写 LLM_API_KEY、APP_ACCESS_PASSWORD、DATABASE_URL、DATA_PROXY_URL / LLM_PROXY_URL
```

### 2. 本地单机 / 家庭主机异地组网（Tailscale / LAN）
```bash
docker compose -f docker-compose.local.yml up -d --build
# 绑定 0.0.0.0:3000 (前端) 与 0.0.0.0:8000 (后端)
# 异地组网直接访问 http://<Tailscale-IP>:3000
```

### 3. GCP / 公网生产部署（Caddy 自动 HTTPS + WebSocket 反代）
```bash
# 在 .env 中设置 DOMAIN=your.domain.com 与 APP_ACCESS_PASSWORD=<强密码>
docker compose up -d --build
```

### 4. 本地源码开发运行
```bash
# 后端
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 前端（另一终端）
cd frontend
npm install
npm run dev
```

### 5. 多机共享远程 PostgreSQL（Supabase / Neon）
在 `.env` 中将 `DATABASE_URL` 指向同一个 PostgreSQL 实例，**仅在一台采集主机设置 `ENABLE_SCHEDULER=true`**，其余客户端主机设置 `ENABLE_SCHEDULER=false` 以防重复抓取写入。

### 6. 本地同花顺导出文件监听同步（可选）
```bash
python3 scripts/local_watchlist_sync.py \
  --watch ~/Desktop/ths_watchlist.txt \
  --api http://127.0.0.1:8000 \
  --group "同花顺自动同步"
```

---

## 运行自动化测试

```bash
cd backend
.venv/bin/pytest -v
```