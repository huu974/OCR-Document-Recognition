#!/usr/bin/env python
# -*- coding: utf-8 -*-
from flask import Blueprint, render_template, request, jsonify, send_file
import os
import shutil
import uuid
import threading
import tempfile
from datetime import datetime
from werkzeug.utils import secure_filename

from core.invoice_export import export_to_excel

main_bp = Blueprint('main', __name__)

# 存储任务状态
tasks = {}

# 配置路径
UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'app', 'static', 'uploads')
OUTPUT_FOLDER = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'output')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)

# 调试模式
DEBUG_MODE = os.environ.get('DEBUG', 'true').lower() == 'true'

# 全局 Agent 实例（用于会话保持）
_agent_instance = None


def get_agent():
    """获取全局 Agent 实例"""
    global _agent_instance
    if _agent_instance is None:
        from core.agent import InvoiceAgent
        _agent_instance = InvoiceAgent()
    return _agent_instance


@main_bp.route('/')
def index():
    return render_template('index.html', debug=DEBUG_MODE)


@main_bp.route('/chat', methods=['POST'])
def chat():
    """与 Agent 对话"""
    data = request.json
    message = data.get('message', '')

    if not message:
        return jsonify({'error': '消息不能为空'}), 400

    try:
        agent = get_agent()
        response = agent.chat(message)

        # 获取对话历史（现在存储为 dict）
        messages = agent.state.get("messages", [])

        return jsonify({
            'response': response,
            'messages': messages,
            'invoices_count': len(agent.state.get("processed_invoices", []))
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@main_bp.route('/invoices', methods=['GET'])
def get_invoices():
    """获取已处理的发票列表"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])

        return jsonify({
            'invoices': invoices,
            'count': len(invoices)
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@main_bp.route('/invoices/summary', methods=['GET'])
def get_invoices_summary():
    """获取发票汇总信息"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])

        if not invoices:
            return jsonify({
                'total_count': 0,
                'total_amount': 0,
                'by_reason': {}
            })

        total_amount = sum(item.get("金额", 0) for item in invoices)

        # 按事由统计
        by_reason = {}
        for inv in invoices:
            reason = inv.get("事由", "未知") or "未知"
            if reason not in by_reason:
                by_reason[reason] = {"count": 0, "amount": 0}
            by_reason[reason]["count"] += 1
            by_reason[reason]["amount"] += inv.get("金额", 0)

        return jsonify({
            'total_count': len(invoices),
            'total_amount': total_amount,
            'by_reason': by_reason
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@main_bp.route('/invoices/export', methods=['POST'])
def export_invoices():
    """导出已处理的发票为 Excel"""
    try:
        agent = get_agent()
        invoices = agent.state.get("processed_invoices", [])

        if not invoices:
            return jsonify({'error': '没有可导出的发票数据'}), 400

        # 生成输出路径
        output_path = os.path.join(OUTPUT_FOLDER, f"发票明细_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx")

        export_to_excel(invoices, output_path)

        return jsonify({
            'success': True,
            'filename': os.path.basename(output_path),
            'count': len(invoices)
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@main_bp.route('/upload', methods=['POST'])
def upload_files():
    """处理文件上传（发票 OCR 处理）"""
    files = request.files.getlist('files')
    folder_path = request.form.get('folder_path', '')

    if not files and not folder_path:
        return jsonify({'error': '请上传文件或输入文件夹路径'}), 400

    # 创建任务
    task_id = str(uuid.uuid4())
    tasks[task_id] = {
        'status': 'processing',
        'progress': 0,
        'results': [],
        'logs': [],
        'debug_data': {}
    }

    def log(msg):
        """记录日志"""
        timestamp = datetime.now().strftime('%H:%M:%S')
        log_msg = f"[{timestamp}] {msg}"
        print(log_msg)
        if task_id in tasks:
            tasks[task_id]['logs'].append(log_msg)

    log(f"开始处理任务，DEBUG={DEBUG_MODE}")

    # 预先保存上传的文件
    saved_files = []
    if files:
        for f in files:
            filename = secure_filename(f.filename)
            with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(filename)[1]) as tmp:
                f.save(tmp.name)
                saved_files.append((filename, tmp.name))
        log(f"已保存 {len(saved_files)} 个上传文件")

    # 后台处理
    def process_task():
        try:
            from core.invoice_processor import InvoiceProcessor

            processor = InvoiceProcessor()
            log("InvoiceProcessor 初始化完成")

            file_list = []

            # 处理已上传的文件
            for filename, tmp_path in saved_files:
                dest_path = os.path.join(UPLOAD_FOLDER, f"{task_id}_{filename}")
                shutil.move(tmp_path, dest_path)
                file_list.append(dest_path)
                log(f"文件: {filename}")

            # 处理文件夹
            if folder_path:
                supported_extensions = {'.jpg', '.jpeg', '.png', '.pdf', '.bmp'}
                for root, dirs, files_in_dir in os.walk(folder_path):
                    for file in files_in_dir:
                        ext = os.path.splitext(file)[1].lower()
                        if ext in supported_extensions:
                            file_list.append(os.path.join(root, file))

            log(f"共 {len(file_list)} 个文件需要处理")

            # 识别发票
            results = []
            total = len(file_list)

            for i, file_path in enumerate(file_list):
                filename = os.path.basename(file_path)
                log(f"=== 处理 ({i+1}/{total}): {filename} ===")

                try:
                    # 调用 Agent 处理
                    agent = get_agent()
                    result = agent.process_files([file_path])

                    # 合并结果
                    for r in result.get("llm_results", []):
                        r["source_file"] = filename
                        results.append(r)

                    log(f"    完成: {r.get('打车时间')}, {r.get('起始地')} -> {r.get('目的地')}, {r.get('金额')}")

                except Exception as e:
                    log(f"错误: {e}")
                    import traceback
                    traceback.print_exc()
                    results.append({
                        'source_file': filename,
                        'error': str(e),
                        '打车时间': '',
                        '起始地': '',
                        '目的地': '',
                        '事由': '',
                        '金额': 0.0
                    })

                tasks[task_id]['progress'] = int((i + 1) / total * 100)
                tasks[task_id]['results'] = results

            # 更新 Agent 状态
            # agent = get_agent()
            # agent.state["processed_invoices"].extend(results)

            # 导出Excel
            if results:
                output_filename = f"发票明细_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
                output_full_path = os.path.join(OUTPUT_FOLDER, output_filename)
                export_to_excel(results, output_full_path)

                tasks[task_id]['output_file'] = output_filename

            tasks[task_id]['status'] = 'completed'
            log(f"完成! 共处理 {len(results)} 条记录")

        except Exception as e:
            log(f"任务错误: {e}")
            import traceback
            traceback.print_exc()
            tasks[task_id]['status'] = 'error'
            tasks[task_id]['error'] = str(e)
        finally:
            # 清理临时文件
            for _, tmp_path in saved_files:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except:
                    pass

    threading.Thread(target=process_task).start()

    return jsonify({'task_id': task_id, 'debug': DEBUG_MODE})


@main_bp.route('/task/<task_id>')
def get_task_status(task_id):
    """获取任务状态"""
    task = tasks.get(task_id)
    if not task:
        return jsonify({'error': '任务不存在'}), 404

    response = {
        'status': task.get('status'),
        'progress': task.get('progress'),
        'results': task.get('results', [])[:3],
        'output_file': task.get('output_file'),
        'error': task.get('error')
    }

    if request.args.get('debug') == '1':
        response['logs'] = task.get('logs', [])
        response['debug_data'] = task.get('debug_data', {})

    return jsonify(response)


@main_bp.route('/debug/<task_id>')
def get_debug_data(task_id):
    """获取完整调试数据"""
    task = tasks.get(task_id)
    if not task:
        return jsonify({'error': '任务不存在'}), 404

    return jsonify({
        'logs': task.get('logs', []),
        'debug_data': task.get('debug_data', {}),
        'results': task.get('results', [])
    })


@main_bp.route('/download/<path:filename>')
def download_file(filename):
    """下载导出的Excel文件"""
    file_path = os.path.join(OUTPUT_FOLDER, filename)
    if not os.path.exists(file_path):
        print(f"文件不存在: {file_path}")
        return jsonify({'error': '文件不存在'}), 404

    return send_file(file_path, as_attachment=True, download_name=filename)


@main_bp.route('/clear', methods=['POST'])
def clear_invoices():
    """清空当前会话的发票数据"""
    try:
        agent = get_agent()
        agent.state["processed_invoices"] = []
        agent.state["messages"] = []

        return jsonify({'success': True, 'message': '数据已清空'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500