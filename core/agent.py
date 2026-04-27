import os
import json
from typing import TypedDict, List, Annotated, Optional, Literal, Sequence
from datetime import datetime
from dotenv import load_dotenv

from langgraph.graph import StateGraph, END
from langchain_core.messages import BaseMessage, HumanMessage, AIMessage, SystemMessage, convert_to_messages
from langgraph.checkpoint.memory import MemorySaver
from langchain_openai import ChatOpenAI
from core.invoice_processor import InvoiceProcessor

#加载.env里面的环境变量
load_dotenv()



#Agent state
class InvoiceAgentState(TypedDict):
    """
    状态字典，用于存储agent运行过程中产生的所有数据
    """

    #对话历史
    messages:List[dict]
    #用户输入
    user_input:str
    #上传的文件列表
    uploaded_files:List[str]
    #以处理的发票列表
    processed_invoices:List[dict]
    #当前任务类型
    task_type:Optional[str]
    #OCR 识别结果
    ocr_results:List[dict]
    #LLM 分析结果
    llm_analysis_results:List[dict]
    #导出的Excel数据
    excel_data:Optional[dict]
    #错误信息
    error:Optional[str]
    #调试信息
    debug_info:dict




#LLM初始化
def get_llm(temperature:float = 0.7):
    return ChatOpenAI(
        model=os.getenv("LLM_MODEL","Pro/zai-org/GLM-4.7"),
        api_key=os.getenv("API_KEY"),
        base_url=os.getenv("BASE_URL", "https://api.siliconflow.cn/v1"),
        #控制输出的随机性，值越高，输出越多样，值越低，输出越稳定
        temperature=temperature,
        #限制模型生成回复的最大token数量，防止输出过长
        max_tokens=4096
    )




#Intent Router   意图路由器，根据用户输入判断任务类型并决定下一步执行哪个节点。
def intent_router(state: InvoiceAgentState) -> dict:
    #1.获取状态中的数据
    user_input = state.get("user_input","")
    uploaded_files = state.get("uploaded_files",[])

    #2.条件判断

    #场景1：如果用户上传了图片，优先处理发票
    if uploaded_files:
        #next的值决定了条件边要跳转到哪个节点
        return {"next":"process_invoice"}


    #转小写方便匹配
    user_input_lower = user_input.lower()


    #场景2：发票处理相关关键词
    invoice_keywords = ["处理发票","识别发票","ocr","导出","分析发票","批量处理"]
    for kw in invoice_keywords:
        if kw in user_input_lower:
            return {"next": "process_invoice"}

    #场景3：导出相关
    export_keywords = ["导出","下载","excel","csv"]
    for kw in export_keywords:
        if kw in user_input_lower:
            return {"next":"export"}

    #场景4：查询相关
    query_keywords = ["查询","搜索","统计","汇总","多少钱","总计"]
    for kw in query_keywords:
        if kw in user_input_lower:
            return {"next":"query"}

    #场景5：默认进入对话模式
    return {"next":"chat"}




# OCR Recognition
def ocr_recognition(state: InvoiceAgentState) -> InvoiceAgentState:
    from core.invoice_processor import InvoiceProcessor

    # 【从状态中读取数据】
    # 状态在整个图中是共享的，可以被任何节点读取
    uploaded_files = state.get("uploaded_files", [])
    ocr_results = []

    # 创建处理器（这里只是演示，实际可以复用）
    processor = InvoiceProcessor()

    # 遍历处理每个文件
    for file_path in uploaded_files:
        filename = os.path.basename(file_path)
        try:
            # 使用 InvoiceProcessor 处理文件
            result = processor.process_file(file_path, use_llm=True)
            result["source_file"] = filename
            ocr_results.append(result)
            print(f"✓ 已识别: {filename}")
        except Exception as e:
            print(f"✗ 识别失败: {filename} - {e}")
            ocr_results.append({
                "source_file": filename,
                "error": str(e)
            })

    # 【返回更新的状态】
    # 这里使用 dict 形式，LangGraph 会自动合并到状态中
    # 结果：state["ocr_results"] = ocr_results
    return {
        **state,  # 展开现有状态（可选，保留所有现有字段）
        "ocr_results": ocr_results,  # 添加/更新 ocr_results 字段
        "debug_info": {"step": "ocr_completed", "files_count": len(uploaded_files)}
    }




#LLM Analysis
def llm_analysis(state: InvoiceAgentState) -> InvoiceAgentState:
    from core.llm_analyzer import LLMAnalyzer, check_duplicate
    from core.invoice_processor import InvoiceProcessor


    #1.读取前一个节点（OCR）的结果
    ocr_results = state.get("ocr_results",[])

    llm_analyzer = LLMAnalyzer()
    processor = InvoiceProcessor()


    analysis_results = []
    #2.读取以处理的发票列表
    existing_invoices = state.get("processed_invoices",[])

    #3.遍历每个 OCR 结果进行分析
    for ocr_result in ocr_results:
        #4.检查是否需要 LLM 分析（如果 OCR 结果不完整）
        if processor._needs_llm_analysis(ocr_result):
            #5.完善OCR分析结果
            try:
                tencent_result = ocr_result.get("tencent_result")
                siliconflow_result = ocr_result.get("siliconflow_result")
                llm_result = llm_analyzer.analyze_invoice(tencent_result, siliconflow_result)

                # 添加来源信息
                llm_result["source_file"] = ocr_result.get("source_file", "")
                llm_result["invoice_type"] = ocr_result.get("invoice_type", "")

                analysis_results.append(llm_result)
                print(f"✓ LLM 分析: {ocr_result.get('source_file')}")
            except Exception as e:
                print(f"✗ LLM 分析失败: {e}")
                # 降级使用基本字段提取
                basic_fields = processor._extract_basic_fields(ocr_result)
                basic_fields["source_file"] = ocr_result.get("source_file", "")
                basic_fields["invoice_type"] = ocr_result.get("invoice_type", "")
                analysis_results.append(basic_fields)
        else:
            # 直接提取基本字段（不需要 LLM 分析）
            basic_fields = processor._extract_basic_fields(ocr_result)
            basic_fields["source_file"] = ocr_result.get("source_file", "")
            basic_fields["invoice_type"] = ocr_result.get("invoice_type", "")
            analysis_results.append(basic_fields)

    # 去重检查
    # 可以看到我们同时使用了：
    # - existing_invoices: 之前已处理的（来自更早的状态）
    # - analysis_results: 当前批次新分析的
    deduplicated = []
    for new in analysis_results:
        if not check_duplicate(existing_invoices + deduplicated, new):
            deduplicated.append(new)

    return {
        **state,
        "llm_analysis_results": deduplicated,
        # 【状态累积】将新结果追加到已处理的发票列表
        # 注意：这里使用 + 操作符，不是覆盖！
        "processed_invoices": state.get("processed_invoices", []) + deduplicated,
        "debug_info": {"step": "llm_analysis_completed", "results_count": len(deduplicated)}
    }





#Export Excel
def export_excel(state: InvoiceAgentState) -> InvoiceAgentState:
    from core.invoice_export import export_to_excel

    # 读取 LLM 分析结果
    llm_results = state.get("llm_analysis_results", [])

    if not llm_results:
        return {**state, "error": "没有可导出的数据"}

    # 生成输出路径
    output_dir = os.path.join(os.path.dirname(__file__), "data", "output")
    os.makedirs(output_dir, exist_ok=True)

    output_path = os.path.join(output_dir, f"发票明细_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")

    try:
        export_to_excel(llm_results, output_path)
        excel_data = {
            "path": output_path,
            "filename": os.path.basename(output_path),
            "count": len(llm_results),
            "total_amount": sum(item.get("金额", 0) for item in llm_results)
        }
        print(f"✓ 已导出: {output_path}")
        return {
            **state,
            "excel_data": excel_data,
            "debug_info": {"step": "export_completed"}
        }
    except Exception as e:
        return {**state, "error": f"导出失败: {e}"}





#Chat with LLM
def chat_with_llm(state: InvoiceAgentState) -> InvoiceAgentState:
    user_input = state.get("user_input", "")
    messages = state.get("messages", [])  # 对话历史
    processed_invoices = state.get("processed_invoices", [])  # 已处理的发票

    #构建系统提示
    # 这里展示了如何将外部数据注入到 LLM 上下文
    system_prompt = """你是一个专业的发票管理助手。

你可以帮助用户：
1. 处理和识别发票（上传图片或 PDF 文件）
2. 分析发票内容，提取关键信息（时间、金额、起终点等）
3. 导出 Excel 报表
4. 查询和统计已处理的发票
5. 回答关于发票的任何问题

已处理的发票数据：
{invoice_data}

请根据用户的问题，提供专业、准确的回答。"""

    # 将发票数据格式化为 JSON 字符串，注入到提示词中
    if processed_invoices:
        invoice_summary = json.dumps(processed_invoices, ensure_ascii=False, indent=2)
    else:
        invoice_summary = "暂无发票数据"

    #将内存中已处理的发票数据（invoice_summary）注入到系统提示词模板（system_prompt）的占位符 {invoice_data} 中。
    system_prompt = system_prompt.format(invoice_data=invoice_summary)

    # 【构建消息列表】
    # LangChain 的消息类型：SystemMessage, HumanMessage, AIMessage
    chat_messages = [SystemMessage(content=system_prompt)]
    for msg in messages:
        if msg.get("role") == "user":
            chat_messages.append(HumanMessage(content=msg.get("content", "")))
        elif msg.get("role") == "assistant":
            chat_messages.append(AIMessage(content=msg.get("content", "")))
    # 添加当前用户输入
    chat_messages.append(HumanMessage(content=user_input))

    try:
        llm = get_llm(temperature=0.7)
        response = llm.invoke(chat_messages)

        #更新消息历史
        updated_messages = messages + [
            {"role": "user", "content": user_input},
            {"role": "assistant", "content": response.content}
        ]

        return {
            **state,
            "messages": updated_messages,
            "debug_info": {"step": "chat_completed"}
        }
    except Exception as e:
        return {
            **state,
            "error": f"对话失败: {e}",
            "messages": messages + [{"role": "user", "content": user_input}]
        }






# Query Invoices
def query_invoices(state: InvoiceAgentState) -> InvoiceAgentState:
    """
     查询节点
    """
    user_input = state.get("user_input", "")
    processed_invoices = state.get("processed_invoices", [])

    # 使用 LLM 进行智能查询
    query_prompt = f"""根据用户的查询问题，从已处理的发票数据中提取答案。

已处理的发票数据：
{json.dumps(processed_invoices, ensure_ascii=False, indent=2)}

用户问题：{user_input}

请直接回答用户的问题，不需要额外解释。如果需要计算，请给出具体数值。"""

    try:
        llm = get_llm(temperature=0.3)
        response = llm.invoke([
            SystemMessage(content="你是一个发票查询助手，直接回答用户问题。"),
            HumanMessage(content=query_prompt)
        ])

        # 更新消息历史
        messages = state.get("messages", [])
        updated_messages = messages + [
            {"role": "user", "content": user_input},
            {"role": "assistant", "content": response.content}
        ]

        return {
            **state,
            "messages": updated_messages,
            "debug_info": {"step": "query_completed", "invoices_count": len(processed_invoices)}
        }
    except Exception as e:
        return {**state, "error": f"查询失败: {e}"}






#Build Agent Graph
def build_agent_graph():
    # 作用：定义状态的结构，让 LangGraph 知道如何管理数据
    workflow = StateGraph(InvoiceAgentState)


    # add_node(name, function) 将一个函数注册为节点
    workflow.add_node("router", intent_router)      # 意图路由节点
    workflow.add_node("ocr", ocr_recognition)       # OCR 识别节点
    workflow.add_node("llm_analysis", llm_analysis) # LLM 分析节点
    workflow.add_node("export", export_excel)       # 导出节点
    workflow.add_node("chat", chat_with_llm)        # 对话节点
    workflow.add_node("query", query_invoices)      # 查询节点



    #  设置入口点
    workflow.set_entry_point("router")


    # 添加条件边 (Conditional Edges) - 重点！
    workflow.add_conditional_edges(
        "router",
        # 路由函数：从 router 返回的状态中获取 "next" 字段
        lambda x: x.get("next", "chat"),
        # 映射字典：返回值 -> 目标节点
        {
            "process_invoice": "ocr",  # 处理发票 -> 去 OCR
            "chat": "chat",             # 对话 -> 去对话
            "query": "query",           # 查询 -> 去查询
            "export": "export"          # 导出 -> 去导出
        }
    )


    # 添加普通边 (Normal Edges)
    # 【OCR 处理流程】
    # router -> ocr (条件边，已经设置)
    # ocr 执行完后 -> llm_analysis
    workflow.add_edge("ocr", "llm_analysis")
    # llm_analysis 执行完后 -> export
    workflow.add_edge("llm_analysis", "export")
    # export 执行完后 -> 结束
    workflow.add_edge("export", END)

    # 【对话流程】
    # router -> chat (条件边)
    # chat 执行完后 -> 结束
    workflow.add_edge("chat", END)

    # 【查询流程】
    # router -> query (条件边)
    # query 执行完后 -> 结束
    workflow.add_edge("query", END)



    #  编译图
    # compile() 返回一个可执行的图对象
    # 返回的 graph 对象有 invoke() 方法，可以传入初始状态
    return workflow.compile()




# Agent Executor
class InvoiceAgent:
    def __init__(self):
        # 【构建并编译图】
        # 只需要构建一次，之后可以重复使用
        self.graph = build_agent_graph()

        # 【初始化状态】
        # 这个状态会在多次调用之间保持
        self.state = {
            "messages": [],              # 对话历史
            "user_input": "",            # 用户输入
            "uploaded_files": [],        # 上传的文件
            "processed_invoices": [],    # 已处理的发票（累积）
            "task_type": None,
            "ocr_results": [],
            "llm_analysis_results": [],
            "excel_data": None,
            "error": None,
            "debug_info": {}
        }

    def run(self, user_input: str = "", files: List[str] = None) -> dict:
        # 【准备初始状态】
        # 注意：这里使用 self.state.get(...) 来保留之前的状态
        initial_state = {
            # 保留对话历史
            "messages": self.state.get("messages", []),
            # 新的用户输入
            "user_input": user_input,
            # 新的文件列表
            "uploaded_files": files or [],
            # 保留已处理的发票（重要！）
            "processed_invoices": self.state.get("processed_invoices", []),
            "task_type": None,
            # 清空中间结果
            "ocr_results": [],
            "llm_analysis_results": [],
            "excel_data": None,
            "error": None,
            "debug_info": {}
        }

        # 【执行图】
        result = self.graph.invoke(initial_state)

        # 【持久化处理过的发票】
        # 这样下次调用时，之前的发票数据不会丢失
        if result.get("processed_invoices"):
            self.state["processed_invoices"] = result["processed_invoices"]

        return result

    def chat(self, message: str) -> str:
        # 调用 run 方法
        result = self.run(user_input=message)

        if result.get("error"):
            return f"处理出错: {result['error']}"

        # 获取最后一条 AI 消息
        messages = result.get("messages", [])
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                return msg.get("content", "处理完成")

        return "处理完成"

    def process_files(self, files: List[str]) -> dict:
        # 调用 run 方法，传入文件列表
        result = self.run(files=files)

        # 提取需要返回的结果
        return {
            "task_type": result.get("task_type"),
            "ocr_results": result.get("ocr_results", []),
            "llm_results": result.get("llm_analysis_results", []),
            "excel_data": result.get("excel_data"),
            "error": result.get("error"),
            "debug_info": result.get("debug_info", {})
        }




#Main
if __name__ == "__main__":
    # 测试 Agent
    agent = InvoiceAgent()

    print("=" * 50)
    print("发票管理 Agent 已启动")
    print("=" * 50)

    # 测试对话
    response = agent.chat("你好，请介绍一下你的功能")
    print(f"\nAI: {response}")



















