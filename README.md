# 发票管理助手 - AI Agent

基于 LangGraph 的智能发票管理助手，支持 OCR 识别、AI 对话和数据分析。

## 目录

- [项目架构](#项目架构)
- [技术栈](#技术栈)
- [LangGraph Agent 架构](#langgraph-agent-架构)
  - [状态机定义](#状态机定义)
  - [节点详解](#节点详解)
  - [边和路由](#边和路由)
  - [流程图](#流程图)
- [处理流程算法](#处理流程算法)
- [启动方式](#启动方式)
- [API 接口文档](#api-接口文档)
- [前端使用说明](#前端使用说明)
- [配置说明](#配置说明)
- [支持发票类型](#支持发票类型)
- [输出格式](#输出格式)

---

## 项目架构

```
/srv/bill_agent/invoice_ocr/
├── app/
│   ├── __init__.py           # Flask 应用工厂（已弃用）
│   ├── routes.py             # 路由和 API 接口（已弃用）
│   └── templates/
│       └── index.html        # 前端页面（统一对话界面）
├── core/
│   ├── agent.py              # LangGraph Agent 核心 ⭐
│   ├── ocr_client.py         # OCR 客户端（腾讯云 + 硅基流动）
│   ├── llm_analyzer.py       # LLM 字段标准化分析器
│   ├── invoice_export.py     # Excel 导出
│   └── invoice_processor.py  # 发票处理器
├── data/output/              # 导出的 Excel 文件
├── test_files/               # 测试用发票样例
├── main.py                   # FastAPI 主入口 ⭐
├── .env                      # 配置文件
└── run.py                    # 旧版 Flask 启动脚本（已弃用）
```

---

## 技术栈

| 层次 | 技术选型 | 说明 |
|------|----------|------|
| Web 框架 | **FastAPI** | 高性能异步框架 |
| Agent 框架 | **LangGraph** | 构建状态机 Agent |
| 对话模型 | LangChain + 硅基流动 API | GLM-4.7 |
| OCR 服务 | 腾讯云 OCR + 硅基流动 DeepSeek-OCR | 双通道识别 |
| 数据导出 | pandas + openpyxl | Excel 导出 |

---

## LangGraph Agent 架构

### 状态机定义

`core/agent.py` 中定义了 `InvoiceAgentState`：

```python
class InvoiceAgentState(TypedDict):
    # 对话历史 (使用普通 dict 列表)
    messages: List[dict]

    # 用户输入/任务描述
    user_input: str

    # 上传的文件列表
    uploaded_files: List[str]

    # 已处理的发票列表
    processed_invoices: List[dict]

    # 当前任务类型
    task_type: Optional[str]

    # OCR 识别结果
    ocr_results: List[dict]

    # LLM 分析结果
    llm_analysis_results: List[dict]

    # 导出的 Excel 数据
    excel_data: Optional[dict]

    # 错误信息
    error: Optional[str]

    # 调试信息
    debug_info: dict
```

---

### 节点详解

| 节点名称 | 函数名 | 功能说明 |
|----------|--------|----------|
| **router** | `intent_router()` | 意图路由器，根据用户输入判断任务类型 |
| **ocr** | `ocr_recognition()` | 调用 OCR 服务识别发票文件 |
| **llm_analysis** | `llm_analysis()` | LLM 标准化字段、推断事由 |
| **export** | `export_excel()` | 导出 Excel 报表 |
| **chat** | `chat_with_llm()` | 与用户进行自然语言对话 |
| **query** | `query_invoices()` | 智能查询和分析已处理发票 |

#### 1. router - 意图路由器

```python
def intent_router(state: InvoiceAgentState) -> dict:
    """
    判断用户意图，返回下一个节点
    """
    # 优先处理上传的文件
    if uploaded_files:
        return {"next": "process_invoice"}

    # 发票处理关键词
    if any(kw in user_input for kw in ["处理发票", "识别发票", "ocr", "导出", "分析发票"]):
        return {"next": "process_invoice"}

    # 导出关键词
    if any(kw in user_input for kw in ["导出", "下载", "excel", "csv"]):
        return {"next": "export"}

    # 查询关键词
    if any(kw in user_input for kw in ["查询", "搜索", "统计", "汇总", "多少钱", "总计"]):
        return {"next": "query"}

    # 默认对话
    return {"next": "chat"}
```

#### 2. ocr - OCR 识别节点

```python
def ocr_recognition(state: InvoiceAgentState) -> InvoiceAgentState:
    """
    调用 OCR 服务识别发票
    1. 遍历上传的文件列表
    2. 使用 InvoiceProcessor 处理每个文件
    3. 返回 OCR 识别结果
    """
    for file_path in uploaded_files:
        result = processor.process_file(file_path, use_llm=True)
        ocr_results.append(result)
    return {..., "ocr_results": ocr_results}
```

#### 3. llm_analysis - LLM 分析节点

```python
def llm_analysis(state: InvoiceAgentState) -> InvoiceAgentState:
    """
    LLM 标准化分析
    1. 检查 OCR 结果是否需要 LLM 深度分析
    2. 调用 LLM 标准化字段（时间、金额、起终点、事由）
    3. 去除重复记录
    """
    for ocr_result in ocr_results:
        if processor._needs_llm_analysis(ocr_result):
            # 调用 LLM 分析
            llm_result = llm_analyzer.analyze_invoice(...)
        else:
            # 直接提取基本字段
            basic_fields = processor._extract_basic_fields(...)
    # 去重
    deduplicated = check_duplicate(...)
    return {..., "processed_invoices": deduplicated}
```

#### 4. export - 导出节点

```python
def export_excel(state: InvoiceAgentState) -> InvoiceAgentState:
    """
    导出 Excel 报表
    1. 获取 LLM 分析结果
    2. 调用 export_to_excel 导出
    3. 返回文件信息
    """
    export_to_excel(llm_results, output_path)
    return {..., "excel_data": {...}}
```

#### 5. chat - 对话节点

```python
def chat_with_llm(state: InvoiceAgentState) -> InvoiceAgentState:
    """
    与用户对话
    1. 构建系统提示（包含已处理发票数据）
    2. 添加对话历史
    3. 调用 LLM 生成回复
    """
    system_prompt = f"""你是一个发票管理助手...
    已处理的发票数据：{invoice_data}"""

    chat_messages = [SystemMessage(content=system_prompt)]
    chat_messages.extend(messages)  # 历史消息
    chat_messages.append(HumanMessage(content=user_input))

    response = llm.invoke(chat_messages)
    return {..., "messages": updated_messages}
```

#### 6. query - 查询节点

```python
def query_invoices(state: InvoiceAgentState) -> InvoiceAgentState:
    """
    智能查询节点
    1. 将已处理发票数据发送给 LLM
    2. LLM 根据问题提取答案
    """
    query_prompt = f"""已处理的发票数据：{invoices}
    用户问题：{user_input}"""
    response = llm.invoke([...])
    return {..., "messages": updated_messages}
```

---

### 边和路由

使用 `add_conditional_edges` 实现动态路由：

```python
# 添加条件边
workflow.add_conditional_edges(
    "router",                          # 源节点
    lambda x: x.get("next", "chat"),   # 路由函数：从返回值获取 next 字段
    {                                   # 映射表
        "process_invoice": "ocr",      # 处理发票 → OCR
        "chat": "chat",                 # 对话 → chat
        "query": "query",               # 查询 → query
        "export": "export"              # 导出 → export
    }
)

# 添加固定边
workflow.add_edge("ocr", "llm_analysis")     # OCR → LLM分析
workflow.add_edge("llm_analysis", "export")  # LLM分析 → 导出
workflow.add_edge("export", END)             # 导出 → 结束
workflow.add_edge("chat", END)               # 对话 → 结束
workflow.add_edge("query", END)              # 查询 → 结束
```

---

### 流程图

```
                              ┌─────────────────┐
                              │     START       │
                              └────────┬────────┘
                                       ▼
                              ┌─────────────────┐
                              │     Router      │
                              │  (意图识别)     │
                              └────────┬────────┘
                                       │
         ┌─────────────┬───────────────┼───────────────┬─────────────┐
         │             │               │               │             │
         ▼             ▼               ▼               ▼             ▼
┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────┐
│process_invoice│ │    Chat    │ │    Query    │ │   Export    │ │   (其他)    │
│  (发票处理)  │ │  (AI对话)   │ │  (数据查询)  │ │  (导出Excel)│ │  (对话)     │
└──────┬──────┘ └──────┬──────┘ └──────┬──────┘ └─────────────┘ └─────────────┘
       │               │               │
       ▼               └───────────────┘
┌─────────────┐                           (所有分支最终汇入 END)
│     OCR     │
│ (发票识别)  │
└──────┬──────┘
       │
       ▼
┌─────────────┐
│  LLM分析    │
│ (字段标准化)│
└──────┬──────┘
       │
       ▼
┌─────────────┐
│   Export    │
│ (导出Excel) │
└──────┬──────┘
       │
       ▼
   ┌───────┐
   │  END  │
   └───────┘
```

---

## 处理流程算法

### 主流程算法

```python
class InvoiceAgent:
    def run(self, user_input: str = "", files: List[str] = None):
        """
        1. 初始化状态
           state = {
               messages: [],
               user_input: user_input,
               uploaded_files: files or [],
               processed_invoices: [...]
           }

        2. 执行 LangGraph 图
           result = graph.invoke(state)

        3. 持久化发票数据
           self.state["processed_invoices"] = result["processed_invoices"]

        4. 返回结果
           return result
        """
```

### 意图识别算法

```
function intent_router(user_input, uploaded_files):
    if uploaded_files is not empty:
        return "process_invoice"

    if any(keyword in user_input for keyword in ["处理发票", "识别", "ocr", "分析"]):
        return "process_invoice"

    if any(keyword in user_input for keyword in ["导出", "下载", "excel"]):
        return "export"

    if any(keyword in user_input for keyword in ["查询", "统计", "多少钱", "总计"]):
        return "query"

    return "chat"
```

### OCR 处理算法

```
function ocr_recognition(files):
    results = []
    for each file in files:
        result = InvoiceProcessor.process_file(file)
        results.append(result)
    return results
```

### LLM 分析算法

```
function llm_analysis(ocr_results):
    analyzed = []

    for each ocr_result in ocr_results:
        if needs_llm_analysis(ocr_result):
            # 调用 LLM 深度分析
            llm_result = LLMAnalyzer.analyze_invoice(
                ocr_result.get("tencent_result"),
                ocr_result.get("siliconflow_result")
            )
            analyzed.append(llm_result)
        else:
            # 直接提取基本字段
            basic = processor._extract_basic_fields(ocr_result)
            analyzed.append(basic)

    # 去重
    deduplicated = check_duplicate(existing_invoices, analyzed)
    return deduplicated
```

### 事由推断规则

```
function infer_reason(destination):
    if "机场" in destination or "航站楼" in destination or "T1" in destination:
        return "去机场"

    if "高铁" in destination or "火车站" in destination:
        return "高铁站"

    if "酒店" in destination or "宾馆" in destination or "亚朵" in destination:
        return "去酒店"

    return ""
```

---

## 启动方式

### 1. 安装依赖

```bash
cd /srv/bill_agent/invoice_ocr
source .venv/bin/activate  # 激活虚拟环境

# 安装所需依赖
uv pip install fastapi uvicorn python-multipart \
    langgraph langchain langchain-core langchain-community langchain-openai \
    python-dotenv openpyxl pandas
```

### 2. 启动服务

```bash
python main.py
```

### 3. 访问

- **网页界面**: http://localhost:5001
- **API 文档**: http://localhost:5001/docs
- **Swagger UI**: http://localhost:5001/docs
- **ReDoc**: http://localhost:5001/redoc

---

## API 接口文档

### 1. 对话接口（支持文件上传）

**POST** `/chat`

支持同时上传文件和发送消息。

| 参数 | 类型 | 说明 |
|------|------|------|
| `message` | Form (string) | 消息内容 |
| `files` | Form (file) | 发票文件（可选，支持多个） |

**请求示例（cURL）：**

```bash
# 纯对话
curl -X POST http://localhost:5001/chat \
  -F "message=这个月花了多少打车费"

# 上传文件+消息
curl -X POST http://localhost:5001/chat \
  -F "message=请识别这些发票" \
  -F "files=@发票1.pdf" \
  -F "files=@发票2.jpg"
```

**响应示例：**

```json
{
  "response": "已成功识别 2 张发票！总金额: ¥128.50",
  "messages": [...],
  "invoices_count": 2,
  "invoice_results": [
    {
      "打车时间": "2026-04-13 15:30",
      "起始地": "公司",
      "目的地": "机场",
      "事由": "去机场",
      "金额": 68.5
    }
  ],
  "stats": {
    "total_count": 2,
    "total_amount": 128.5,
    "by_reason": {
      "去机场": {"count": 1, "amount": 68.5}
    }
  }
}
```

---

### 2. 获取发票列表

**GET** `/invoices`

```bash
curl http://localhost:5001/invoices
```

**响应：**

```json
{
  "invoices": [
    {
      "打车时间": "2026-04-13 15:30",
      "起始地": "公司",
      "目的地": "机场",
      "事由": "去机场",
      "金额": 68.5,
      "source_file": "发票1.pdf"
    }
  ],
  "count": 1
}
```

---

### 3. 获取统计信息

**GET** `/invoices/summary`

```bash
curl http://localhost:5001/invoices/summary
```

**响应：**

```json
{
  "total_count": 10,
  "total_amount": 856.8,
  "by_reason": {
    "去机场": {"count": 5, "amount": 420.0},
    "去酒店": {"count": 3, "amount": 280.0},
    "高铁站": {"count": 2, "amount": 156.8}
  }
}
```

---

### 4. 导出 Excel

**POST** `/invoices/export`

```bash
curl -X POST http://localhost:5001/invoices/export
```

**响应：**

```json
{
  "success": true,
  "filename": "发票明细_20260413_153000.xlsx",
  "count": 10
}
```

**下载：**

```bash
curl -O http://localhost:5001/download/发票明细_20260413_153000.xlsx
```

---

### 5. 清空数据

**POST** `/clear`

```bash
curl -X POST http://localhost:5001/clear
```

---

## 前端使用说明

访问 http://localhost:5001 即可看到统一对话界面。

### 界面布局

```
┌─────────────────────────────────────────────────────────────┐
│  🤖 发票管理助手                              AI Agent     │
├──────────────┬──────────────────────────────────────────────┤
│   附件区域    │                                              │
│  ┌────────┐  │  ┌────────────────────────────────────────┐  │
│  │        │  │  │  🤖 你好！我是发票管理助手...           │  │
│  │  拖拽  │  │  │                                        │  │
│  │  上传  │  │  │  👤 请识别这些发票                     │  │
│  │        │  │  │                                        │  │
│  └────────┘  │  │  🤖 已成功识别2张发票！总金额: ¥128.50 │  │
│              │  │  ┌──────────────────────────────────┐   │  │
│  发票统计    │  │  │ 时间    起始地  目的地  金额     │   │  │
│  - 总数: 2   │  │  │ 15:30   公司    机场   ¥68.5    │   │
│  - 金额: ¥128│  │  └──────────────────────────────────┘   │  │
│              │  └────────────────────────────────────────┘  │
│  [导出Excel] │  ┌────────────────────────────────────────┐  │
│  [清空数据]  │  │ 输入问题...              [发送]       │  │
│              │  └────────────────────────────────────────┘  │
└──────────────┴──────────────────────────────────────────────┘
```

### 使用方式

1. **上传发票**：拖拽文件到左侧区域，或点击选择
2. **发送消息**：在输入框输入 "请识别这些发票"
3. **查看结果**：AI 会回复识别结果，并显示表格
4. **查询统计**：输入 "这个月花了多少" 等问题
5. **导出**：点击左侧 "导出 Excel" 按钮

---

## 配置说明 (.env)

```bash
# ==================== 硅基流动 API ====================
# API 密钥（必须）
API_KEY=
BASE_URL=https://api.siliconflow.cn/v1

# ==================== OCR 配置 ====================
# OCR 方式: tencent 或 siliconflow
OCR_METHOD=tencent

# OCR 视觉模型（发票识别）
OCR_MODEL=deepseek-ai/DeepSeek-OCR

# LLM 文本模型（对话和分析）
LLM_MODEL=Pro/zai-org/GLM-4.7

# ==================== 腾讯云 OCR ====================
# 在 https://console.cloud.tencent.com/cam/capi 获取
TENCENT_SECRET_ID=
TENCENT_SECRET_KEY=
```

---

## 支持发票类型

通过腾讯云 OCR 通用票据识别接口支持：

| Type Code | 发票类型 |
|-----------|----------|
| 0 | 出租车发票 |
| 1 | 定额发票 |
| 2 | 火车票 |
| 3 | 增值税发票 |
| 5 | 机票行程单 |
| 8 | 通用机打发票 |
| 9 | 汽车票 |
| 10 | 轮船票 |
| 11 | 增值税发票(卷票) |
| 12 | 购车发票 |
| 13 | 过路过桥费发票 |
| 15 | 非税发票 |
| 16 | 全电发票 |
| 17 | 医疗发票 |
| 21 | 网约车行程单 |

---

## 输出格式

Excel 表格包含以下列：

| 列名 | 说明 | 示例 |
|------|------|------|
| 打车时间 | YYYY-MM-DD 或 YYYY-MM-DD HH:MM | 2026-04-13 15:30 |
| 起始地 | 上车地点 | 公司 |
| 目的地 | 下车地点 | 机场 |
| 事由 | 去机场 / 高铁站 / 去酒店 / 空 | 去机场 |
| 金额（元） | 金额数字 | 68.50 |
| 发票类型 | 原始发票类型 | 网约车行程单 |
| source_file | 原始文件名 | 发票_001.pdf |

最后一行自动添加「总计」行。

---

## 依赖列表

```
fastapi>=0.135.0
uvicorn>=0.44.0
python-multipart>=0.0.26
langgraph>=1.1.0
langchain>=1.2.0
langchain-core>=1.2.0
langchain-community>=0.4.0
langchain-openai>=1.1.0
python-dotenv>=1.0.0
openpyxl>=3.1.0
pandas>=2.0.0
tencentcloud-sdk-python>=3.0.0
```

---

## 常见问题

### 1. 端口被占用

```bash
# 查看端口占用
lsof -i :5001

# 杀掉进程
kill -9 <PID>
```

### 2. 依赖缺失

```bash
uv pip install fastapi uvicorn python-multipart langgraph langchain langchain-openai --system
```

### 3. API 密钥错误

检查 `.env` 文件中的 `API_KEY`、`TENCENT_SECRET_ID`、`TENCENT_SECRET_KEY` 是否正确配置。

---

## 版本历史

- **v2.0.0** (2026-04-13): 基于 LangGraph 的 Agent 架构，FastAPI + 统一对话界面
- **v1.0.0** (更早): Flask + 工作流架构