#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
FastAPI 应用主入口
"""
import os
import uuid
import shutil
import tempfile
from datetime import datetime
from typing import List, Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.agent import InvoiceAgent
from core.invoice_export import export_to_excel

# 创建 FastAPI 应用
app = FastAPI(title="发票管理助手", version="2.0.0")

# 配置路径
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, "app", "static", "uploads")
OUTPUT_FOLDER = os.path.join(BASE_DIR, "data", "output")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

# 挂载静态文件
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "app", "static")), name="static")

# 全局 Agent 实例
_agent_instance = None

# 任务存储
tasks = {}


def get_agent():
    """获取全局 Agent 实例"""
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = InvoiceAgent()
    return _agent_instance


# Pydantic Models   于定义 API 接口的输入/输出数据结构。

#定义对话接口的请求参数（用户发送的消息）
class ChatRequest(BaseModel):
    message: str


#定义对话接口的返回结构（AI 回复、历史记录、发票统计等）。
class ChatResponse(BaseModel):
    response: str
    messages: List[dict]
    invoices_count: int
    invoice_results: Optional[List[dict]] = None
    stats: Optional[dict] = None


#定义导出接口返回的文件信息（文件名、数量、成功状态）。
class ExportResponse(BaseModel):
    success: bool
    filename: str
    count: int

#定义发票汇总统计的数据格式（总金额、按事由分类的统计）。
class InvoiceSummary(BaseModel):
    total_count: int
    total_amount: float
    by_reason: dict



#页面路由
#定义路由装饰器。指定访问根路径 / 时触发该函数，并声明返回内容为 HTML 格式。
@app.get("/", response_class=HTMLResponse)
#定义异步处理函数 index，用于非阻塞地响应首页请求
async def index():
    """首页 - 直接返回 HTML 文件"""
    html_path = os.path.join(BASE_DIR, "app", "templates", "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


#API 路由
#定义 POST 请求路由。当客户端向 /chat 地址发送数据时，触发下方的 chat 函数。
@app.post("/chat")
#定义异步处理函数。使用 async 确保在处理耗时的 AI 识别或对话任务时，服务器不会卡死，能同时响应其他用户。
async def chat(
    message: str = Form(""),
    files: List[UploadFile] = File(None)
):
    """与 Agent 对话，支持同时上传文件"""
    try:
        agent = get_agent()
        saved_files = []

        # 处理上传的文件
        if files:
            for f in files:
                #异步读取上传文件内容
                #await：因为文件传输可能耗时，使用异步等待可以避免阻塞服务器，让程序在读取文件的同时还能处理其他请求。
                contents = await f.read()
                #创建一个带文件名的临时文件
                #默认情况下临时文件关闭后会自动删除，设为 False 是为了让文件保留在硬盘上，以便后续的 OCR 程序能读取它。
                #指定临时文件的后缀名（如 .pdf 或 .jpg）。这能确保 OCR 识别库根据后缀正确判断文件类型。
                with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(f.filename)[1]) as tmp:
                    tmp.write(contents)
                    saved_files.append(tmp.name)

            # 如果有文件上传，自动调用 Agent 处理
            if saved_files:
                result = agent.process_files(saved_files)
                invoice_results = result.get("llm_results", [])

                # 添加到已处理发票
                # agent.state["processed_invoices"].extend(invoice_results)

                # 生成响应
                if invoice_results:
                    total_amount = sum(item.get("金额", 0) or 0 for item in invoice_results)
                    response_text = f"已成功识别 {len(invoice_results)} 张发票！\n\n"
                    response_text += f"总金额: ¥{total_amount:.2f}\n\n"
                    response_text += "详细结果已显示在下方。"
                else:
                    response_text = "已上传文件，但未能识别出发票信息。请检查文件是否清晰。"
        else:
            # 纯对话模式
            invoice_results = None
            if message:
                response_text = agent.chat(message)
            else:
                response_text = "请输入问题或上传发票文件"

        # 获取统计信息
        invoices = agent.state.get("processed_invoices", [])
        invoices_count = len(invoices)

        total_amount = sum(item.get("金额", 0) or 0 for item in invoices)
        by_reason = {}
        for inv in invoices:
            reason = inv.get("事由", "未知") or "未知"
            if reason not in by_reason:
                by_reason[reason] = {"count": 0, "amount": 0}
            by_reason[reason]["count"] += 1
            by_reason[reason]["amount"] += inv.get("金额", 0) or 0

        stats = {
            "total_count": invoices_count,
            "total_amount": total_amount,
            "by_reason": by_reason
        }

        return {
            "response": response_text,
            "messages": agent.state.get("messages", []),
            "invoices_count": invoices_count,
            "invoice_results": invoice_results,
            "stats": stats
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))




@app.get("/invoices")
async def get_invoices():
    """获取已处理的发票列表"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])
        return {"invoices": invoices, "count": len(invoices)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/invoices/summary", response_model=InvoiceSummary)
async def get_invoices_summary():
    """获取发票汇总信息"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])

        if not invoices:
            return InvoiceSummary(
                total_count=0,
                total_amount=0,
                by_reason={}
            )

        total_amount = sum(item.get("金额", 0) or 0 for item in invoices)

        # 按事由统计
        by_reason = {}
        for inv in invoices:
            reason = inv.get("事由", "未知") or "未知"
            if reason not in by_reason:
                by_reason[reason] = {"count": 0, "amount": 0}
            by_reason[reason]["count"] += 1
            by_reason[reason]["amount"] += inv.get("金额", 0) or 0

        return InvoiceSummary(
            total_count=len(invoices),
            total_amount=total_amount,
            by_reason=by_reason
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/invoices/export", response_model=ExportResponse)
async def export_invoices():
    """导出已处理的发票为 Excel"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])

        if not invoices:
            raise HTTPException(status_code=400, detail="没有可导出的发票数据")

        output_filename = f"发票明细_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        output_path = os.path.join(OUTPUT_FOLDER, output_filename)

        export_to_excel(invoices, output_path)

        return ExportResponse(
            success=True,
            filename=output_filename,
            count=len(invoices)
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/clear")
async def clear_invoices():
    """清空当前会话的发票数据"""
    try:
        agent = get_agent()
        agent.state["processed_invoices"] = []
        agent.state["messages"] = []
        return {"success": True, "message": "数据已清空"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))




#文件上传处理
@app.post("/upload")
async def upload_files(
    files: List[UploadFile] = File(None),
    folder_path: str = Form("")
):
    """处理文件上传"""
    if not files and not folder_path:
        raise HTTPException(status_code=400, detail="请上传文件或输入文件夹路径")

    #随机生成一个 128 位的通用唯一识别码（UUID），并将其转为字符串
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        "status": "processing",
        "progress": 0,
        "results": [],
        "logs": []
    }

    # 预先保存上传的文件
    saved_files = []
    if files:
        for f in files:
            contents = await f.read()
            with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(f.filename)[1]) as tmp:
                tmp.write(contents)
                saved_files.append((f.filename, tmp.name))

    # 后台处理（简化版本，不使用线程）
    try:
        from core.invoice_processor import InvoiceProcessor
        processor = InvoiceProcessor()

        file_list = []

        # 处理已上传的文件
        for filename, tmp_path in saved_files:
            dest_path = os.path.join(UPLOAD_FOLDER, f"{task_id}_{filename}")
            shutil.move(tmp_path, dest_path)
            file_list.append(dest_path)

        # 处理文件夹
        if folder_path:
            supported_extensions = {'.jpg', '.jpeg', '.png', '.pdf', '.bmp'}
            for root, dirs, files_in_dir in os.walk(folder_path):
                for file in files_in_dir:
                    ext = os.path.splitext(file)[1].lower()
                    if ext in supported_extensions:
                        file_list.append(os.path.join(root, file))

        results = []
        total = len(file_list)

        for i, file_path in enumerate(file_list):
            filename = os.path.basename(file_path)
            try:
                # 调用 Agent 处理
                agent = get_agent()
                result = agent.process_files([file_path])

                for r in result.get("llm_results", []):
                    r["source_file"] = filename
                    results.append(r)

            except Exception as e:
                results.append({
                    "source_file": filename,
                    "error": str(e),
                    "打车时间": "",
                    "起始地": "",
                    "目的地": "",
                    "事由": "",
                    "金额": 0.0
                })

            tasks[task_id]["progress"] = int((i + 1) / total * 100)
            tasks[task_id]["results"] = results

        # 更新 Agent 状态
        agent = get_agent()
        agent.state["processed_invoices"].extend(results)

        # 导出Excel
        if results:
            output_filename = f"发票明细_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
            output_full_path = os.path.join(OUTPUT_FOLDER, output_filename)
            export_to_excel(results, output_full_path)
            tasks[task_id]["output_file"] = output_filename

        tasks[task_id]["status"] = "completed"

        return {"task_id": task_id, "status": "completed"}

    except Exception as e:
        tasks[task_id]["status"] = "error"
        tasks[task_id]["error"] = str(e)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/task/{task_id}")
async def get_task_status(task_id: str, debug: int = 0):
    """获取任务状态"""
    task = tasks.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    response = {
        "status": task.get("status"),
        "progress": task.get("progress"),
        "results": task.get("results", [])[:3],
        "output_file": task.get("output_file"),
        "error": task.get("error")
    }

    if debug:
        response["logs"] = task.get("logs", [])

    return response


@app.get("/download/{filename}")
async def download_file(filename: str):
    """下载导出的Excel文件"""
    file_path = os.path.join(OUTPUT_FOLDER, filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="文件不存在")

    return FileResponse(
        file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename
    )


# ==================== 启动入口 ====================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=5001)