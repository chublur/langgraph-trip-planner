# LangGraph 智能旅行规划助手

基于 **LangGraph 状态图工作流** 的智能旅行规划系统，集成百度地图 MCP 服务，通过 LLM 生成结构化多日行程，并提供 Vue3 可视化界面。

[![GitHub](https://img.shields.io/badge/GitHub-langgraph--trip--planner-blue)](https://github.com/chublur/langgraph-trip-planner)

---

## 项目亮点

| 亮点 | 说明 |
|------|------|
| **LangGraph 有向工作流** | 将旅行规划拆分为 `fetch_context → plan_trip → validate → retry/fallback` 四个节点，支持条件路由与自动重试 |
| **MCP 协议接入地图** | 通过 `hello-agents` 的 `MCPTool` 调用百度地图 MCP，并行拉取景点、天气、酒店等真实 POI 数据 |
| **结构化输出校验** | LLM 输出经 Pydantic 严格校验；失败时自动重试，超限后降级为 MCP 真实数据构建行程，避免"幻觉景点" |
| **双 LLM 部署模式** | 支持阿里云百炼云端 API，也支持本地 Ollama（Docker + GPU），一套代码切换 `.env` 即可 |
| **异步不阻塞** | LangGraph / MCP / LLM 同步调用放入线程池，避免卡死 FastAPI 事件循环 |
| **Docker 一键部署** | 提供生产级 `docker-compose.prod.yml`，Nginx 反代 + 600s 超时，适配长耗时 LLM 请求 |

---

## 核心架构

```mermaid
flowchart TB
    subgraph Web["web/ — Vue3 界面"]
        UI[Home / Result 页面]
        Map[百度地图 JS API]
    end

    subgraph Server["server/ — FastAPI + LangGraph"]
        API["/api/trip/plan"]
        LG[LangGraph 工作流]
        N1[fetch_context]
        N2[plan_trip]
        N3[validate]
        N4[fallback]
        Norm[trip_plan_normalizer]
        LLM[LangChain ChatOpenAI]
    end

    subgraph MCP["百度地图 MCP"]
        POI[景点搜索]
        Weather[天气查询]
        Hotel[酒店搜索]
    end

    UI -->|POST /api/trip/plan| API
    API --> LG
    LG --> N1 --> MCP
    N1 --> N2 --> LLM
    N2 --> N3 --> Norm
    N3 -->|校验失败| N2
    N3 -->|超过重试| N4
    N3 -->|成功| UI
    N4 --> UI
    Map -.->|浏览器端 AK| UI
```

### LangGraph 工作流详解

```
START → fetch_context → plan_trip → validate ──→ END（成功）
                              ↑          │
                              └─ retry ──┘（校验失败，最多 2 次）
                                         └─→ fallback → END（MCP 降级方案）
```

1. **fetch_context**：并行调用百度地图 MCP，按行程天数动态裁剪 POI 数量，控制 Prompt Token 体积
2. **plan_trip**：将真实 MCP 数据注入 Prompt，约束 LLM 只使用已有 POI，输出纯 JSON
3. **validate**：`trip_plan_normalizer` 提取 JSON、修复 LLM 常见格式偏差（meals 数组、经纬度字段等），Pydantic 校验
4. **fallback**：重试耗尽后，直接从 MCP 真实数据组装可用行程，保证用户始终获得有效结果

---

## 技术难点与解决方案

### 1. LLM 输出格式不稳定

**问题**：模型常输出 Markdown 代码块、中文字段名、非标准 meals 结构。

**方案**：`trip_plan_normalizer.py` 多层容错——正则提取 JSON、字段映射（`lng/lat` → `longitude/latitude`）、meals 数组规范化，再配合 Pydantic 校验触发 LangGraph 条件重试。

### 2. MCP 长耗时阻塞 API

**问题**：MCP 工具调用 + LLM 推理均为同步阻塞，直接在 async 路由中调用会卡死事件循环。

**方案**：
- FastAPI 路由使用 `asyncio.to_thread()` 将工作流放入线程池
- 启动时后台预加载 LangGraph 实例，避免首个请求长时间无响应
- Docker Nginx 配置 `proxy_read_timeout 600s`

### 3. Token 膨胀与本地 LLM 性能

**问题**：景点/酒店原始 MCP 响应体积大，本地 Ollama 容易超时。

**方案**：`_poi_limits_for_trip()` 按天数动态限制 POI 条数；MCP 结果压缩为规划所需的最小字段集。

### 4. 本地 Ollama 代理冲突

**问题**：系统 HTTP 代理导致无法连接 `localhost:11434`。

**方案**：`llm_service.py` 检测本地 LLM 地址时创建 `trust_env=False` 的 httpx 客户端，绕过系统代理。

---

## 技术栈

| 层级 | 技术 |
|------|------|
| 工作流引擎 | LangGraph + LangChain |
| API 服务 | FastAPI + Uvicorn |
| 地图数据 | 百度地图 MCP（`mcp-server-baidu-maps`） |
| LLM | 百炼 Qwen / OpenAI 兼容 API / Ollama |
| Web 界面 | Vue 3 + TypeScript + Vite + Ant Design Vue |
| 地图展示 | 百度地图 JavaScript API |
| 容器化 | Docker + Nginx + docker-compose |

---

## 项目结构

```
langgraph-trip-planner/
├── server/                         # API 服务（LangGraph + FastAPI）
│   ├── app/
│   │   ├── agents/
│   │   │   └── trip_planner_agent.py   # LangGraph 工作流定义
│   │   ├── api/
│   │   │   ├── main.py                 # FastAPI 入口
│   │   │   └── routes/                 # trip / poi / map 路由
│   │   ├── services/
│   │   │   ├── baidu_map_service.py    # 百度地图 MCP 封装
│   │   │   ├── llm_service.py          # LangChain LLM 单例
│   │   │   ├── trip_plan_normalizer.py # JSON 规范化与降级
│   │   │   └── unsplash_service.py     # 景点配图（可选）
│   │   ├── models/schemas.py           # Pydantic 数据模型
│   │   └── config.py
│   ├── requirements.txt
│   ├── .env.example                  # 环境变量模板（不含真实密钥）
│   ├── docker-compose.yml            # Ollama 本地 LLM 编排
│   └── Dockerfile
├── web/                            # Web 界面（Vue3）
│   ├── src/
│   │   ├── views/Home.vue              # 行程表单
│   │   ├── views/Result.vue            # 结果展示 + 地图
│   │   ├── services/api.ts
│   │   └── types/index.ts
│   ├── .env.example
│   ├── nginx.conf                      # 生产环境 API 反代
│   └── Dockerfile
├── docker-compose.prod.yml         # 生产一键部署
└── README.md
```

---

## 快速开始

### 环境要求

- Python 3.10+
- Node.js 18+
- [百度地图开放平台](https://lbsyun.baidu.com/) AK（服务端 + 浏览器端各一个）
- LLM API Key（百炼 / OpenAI 兼容）或本地 Ollama

### 1. 克隆项目

```bash
git clone https://github.com/chublur/langgraph-trip-planner.git
cd langgraph-trip-planner
```

### 2. 启动 API 服务

```bash
cd server

python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt

cp .env.example .env
# 编辑 .env，填入 LLM 与百度地图服务端 AK（见下方配置说明）

python run.py
# 或: uvicorn app.api.main:app --reload --host 0.0.0.0 --port 8000
```

### 3. 启动 Web 界面

```bash
cd web

npm install

cp .env.example .env
# 编辑 .env，填入 VITE_BAIDU_MAP_AK（浏览器端 AK）

npm run dev
```

浏览器访问 **http://localhost:5173**

### 4. Docker 一键部署（可选）

```bash
cp server/.env.example server/.env
# 填写 server/.env

# 云端 LLM（推荐）
docker compose -f docker-compose.prod.yml up -d --build

# 本地 Ollama（需 NVIDIA GPU）
docker compose -f docker-compose.prod.yml --profile ollama up -d --build
```

访问：**http://localhost**（Web） / **http://localhost:8000/docs**（API 文档）

---

## 环境变量配置

> **安全提示**：`.env` 文件已在 `.gitignore` 中排除，**切勿将真实 API Key 提交到 Git**。

### server/.env

| 变量 | 说明 |
|------|------|
| `LLM_MODEL_ID` | 模型名称，如 `qwen3.6-flash` 或 `qwen3:8b` |
| `LLM_API_KEY` | LLM API 密钥 |
| `LLM_BASE_URL` | API 地址，如百炼 `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `LLM_TIMEOUT` | 请求超时（秒），本地 Ollama 建议 600 |
| `BAIDU_MAP_API_KEY` | 百度地图**服务端** AK（需开通 MCP 服务） |
| `UNSPLASH_ACCESS_KEY` | Unsplash 配图（可选） |

### web/.env

| 变量 | 说明 |
|------|------|
| `VITE_API_BASE_URL` | API 地址，开发默认 `http://localhost:8000` |
| `VITE_BAIDU_MAP_AK` | 百度地图**浏览器端** AK（JavaScript API） |

---

## API 接口

启动服务后访问 **http://localhost:8000/docs** 查看 Swagger 文档。

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/api/trip/plan` | 生成旅行计划（核心接口） |
| `GET` | `/api/poi/search` | 搜索 POI |
| `GET` | `/api/map/weather` | 查询天气 |
| `GET` | `/health` | 健康检查 |

---

## 使用流程

1. 在首页填写目的地、日期、天数、交通/住宿偏好、旅行风格标签
2. 点击「生成旅行计划」
3. 后端 LangGraph 工作流自动：拉取 MCP 数据 → LLM 规划 → 校验/重试 → 返回结构化行程
4. 结果页展示每日景点、餐饮、酒店、天气、地图标记与路线

---

## 致谢

- [Hello-Agents](https://github.com/datawhalechina/Hello-Agents) — 智能体教程与 `hello-agents` 框架
- [LangGraph](https://github.com/langchain-ai/langgraph) — 状态图工作流引擎
- [百度地图开放平台](https://lbsyun.baidu.com/) — 地图与 MCP 服务
- [mcp-server-baidu-maps](https://github.com/baidu-maps/mcp-server-baidu-maps) — 百度地图 MCP Server

---

## 开源协议

CC BY-NC-SA 4.0

---

**LangGraph 智能旅行规划助手** — 让 AI 帮你规划每一次完美出行
