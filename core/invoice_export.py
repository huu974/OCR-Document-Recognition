import os
import json
import re
import pandas as pd
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side


#标准化日期格式为 YYYY-MM-DD
def normalize_date(date_str):
    if not date_str:
        return ""

    # 处理 "2026年03月31日" 格式
    #(\d{4})年(\d{1,2})月(\d{1,2})日    捕获4位年份  1-2位的月份或日期    date_str：匹配中文格式
    match = re.match(r'(\d{4})年(\d{1,2})月(\d{1,2})日', date_str)
    if match:
        year, month, day = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"

    return date_str




# "解析金额为浮点数
def parse_amount(amount):
    if amount is None:
        return 0.0
    if isinstance(amount, (int, float)):
        return float(amount)
    try:
        #使用正则表达式，将所有非数字（\d）且非小数点（.）的字符全部替换为空
        return float(re.sub(r'[^\d.]', '', str(amount)))
    except (ValueError, TypeError):
        return 0.0




#统一转换不同数据格式到标准输出格式
def convert_invoice_data(invoice):

    result = {
        "打车时间": "",
        "起始地": "",
        "目的地": "",
        "事由": "",
        "金额（元）": 0.0,
        "发票类型": invoice.get("invoice_type", ""),
        "source_file": invoice.get("source_file", "")
    }

    # 1. LLM 分析后的格式（优先）
    if "打车时间" in invoice or "金额" in invoice:
        datetime_str = invoice.get("打车时间", "")
        if datetime_str:
            # 已经是标准化格式
            result["打车时间"] = str(datetime_str)
        else:
            # 需要从 date 和 time 组合
            date = normalize_date(invoice.get("date", ""))
            time = invoice.get("time", "")
            if time:
                result["打车时间"] = f"{date} {time}" if date else time
            elif date:
                result["打车时间"] = date

        result["起始地"] = invoice.get("起始地", "")
        result["目的地"] = invoice.get("目的地", "")
        result["事由"] = invoice.get("事由", "")
        result["金额（元）"] = parse_amount(invoice.get("金额") or invoice.get("amount", 0))

    # 2. 硅基流动格式
    elif "start_location" in invoice:
        date = invoice.get("date", "")
        time = invoice.get("time", "")
        if time:
            result["打车时间"] = f"{date} {time}" if date else time
        elif date:
            result["打车时间"] = date

        result["起始地"] = invoice.get("start_location", "")
        result["目的地"] = invoice.get("end_location", "")
        result["事由"] = invoice.get("reason", "")
        result["金额（元）"] = parse_amount(invoice.get("amount", 0))

    # 3. 腾讯云格式
    elif "raw_data" in invoice or invoice.get("type_code") is not None:
        date = invoice.get("date", "")
        if date:
            result["打车时间"] = normalize_date(date)

        time = invoice.get("time", "")
        if time and result["打车时间"]:
            result["打车时间"] = f"{result['打车时间']} {time}"
        elif time:
            result["打车时间"] = time

        result["起始地"] = invoice.get("start_location", "")
        result["目的地"] = invoice.get("end_location", "")

        # 金额
        amount = invoice.get("total_amount") or invoice.get("amount", 0)
        result["金额（元）"] = parse_amount(amount)

        # 事由
        reason = invoice.get("reason", "")
        if not reason:
            # 尝试从目的地推断
            reason = infer_reason(invoice.get("end_location", ""))
        result["事由"] = reason

    return result





#根据目的地推断事由
def infer_reason(destination):
    if not destination:
        return ""

    dest_lower = destination.lower()
    if any(kw in dest_lower for kw in ["机场", "航站楼", "t1", "t2", "t3", "航空"]):
        return "去机场"
    if any(kw in dest_lower for kw in ["高铁", "火车站", "铁路", "站前"]):
        return "高铁站"
    if any(kw in dest_lower for kw in ["酒店", "宾馆", "民宿", "亚朵", "如家", "汉庭", "维也纳", "全季"]):
        return "去酒店"

    return ""



# 将发票列表导出为Excel
def export_to_excel(invoice_list, output_path, append=False):
    """

    参数:
        invoice_list: 发票信息列表
        output_path: 输出Excel路径
        append: 是否追加模式（默认覆盖）
    """
    data = []
    for invoice in invoice_list:
        if not invoice.get("打车时间") and not invoice.get("金额（元）"):
            if invoice.get("error") and not invoice.get("source_file"):
                continue

        converted = convert_invoice_data(invoice)
        data.append(converted)

    if not data:
        print("警告: 没有有效的发票数据")
        return None

    # 如果是追加模式，读取已有数据
    if append and os.path.exists(output_path):
        existing = read_excel(output_path)
        data = existing + data

    # 计算总金额
    total_amount = sum(d.get('金额（元）', 0) for d in data)

    # 添加总计行
    data.append({
        "打车时间": "",
        "起始地": "",
        "目的地": "总计",
        "事由": "",
        "金额（元）": total_amount,
        "发票类型": "",
        "source_file": ""
    })

    # 创建DataFrame
    df = pd.DataFrame(data)

    # 排序（按时间），但保留最后一行总计
    if "打车时间" in df.columns and not df.empty:
        # 先分离总计行
        total_row = df.iloc[-1:]
        data_rows = df.iloc[:-1]
        # 排序非总计行
        if not data_rows.empty:
            # 对剩下的发票数据按照“打车时间”进行升序排列，让报表看起来更有条理。
            data_rows = data_rows.sort_values("打车时间")
        # 重新合并         ignore_index=True 会重置行索引，确保生成的 Excel 行号是连续的（1, 2, 3...）。
        df = pd.concat([data_rows, total_row], ignore_index=True)

    # 保存为Excel
    # index=False：不保存 pandas 自动生成的行索引（即左侧的 0, 1, 2... 序号）。这样导出的表格更干净，只包含业务数据
    # engine='openpyxl'：指定使用 openpyxl 库作为写入引擎。这是处理 .xlsx 格式文件的标准引擎，支持后续的样式美化（如设置颜色、字体、边框等）。

    df.to_excel(output_path, index=False, engine='openpyxl')

    # 应用格式
    apply_excel_format(output_path, has_total=True)

    return output_path





# 应用Excel格式
def apply_excel_format(excel_path, has_total=False):
    """
    参数:
        excel_path: Excel文件路径
        has_total: 是否有总计行
    """
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    #使用 openpyxl 库读取指定路径的 Excel 文件，并将其加载到内存中成为一个工作簿对象（wb）。
    wb = load_workbook(excel_path)
    #获取工作簿中当前处于激活状态的工作表（通常是第一个 Sheet），赋值给 ws。后续对单元格颜色、字体、边框的设置都是基于这个 ws 对象进行的。
    ws = wb.active

    # 标题行样式
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_alignment = Alignment(horizontal="center", vertical="center")
    """
    header_fill：定义背景填充样式。
    start_color="4472C4"：设置填充颜色为深蓝色（这是 Excel 中常用的专业主题色）。
    fill_type="solid"：设置为纯色填充。
    header_font：定义字体样式。
    bold=True：字体加粗。
    color="FFFFFF"：字体颜色设为白色，以便在深蓝色背景上清晰可见。
    size=11：字号设为 11。
    header_alignment：定义对齐方式。
    horizontal="center"：水平居中。
    vertical="center"：垂直居中
    """

    # 边框
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    """
    使用 Border 和 Side 类创建一个四周都是“细线”（style='thin'）的边框对象。
    这会让单元格看起来有清晰的网格线。
    """


    # 设置标题行
    for col in range(1, ws.max_column + 1):
        #获取第一行当前列的单元格对象
        cell = ws.cell(row=1, column=col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_alignment
        cell.border = thin_border


    # 设置数据行
    #如果存在总计行，则将其索引设为最后一行；否则为 None。
    total_row_idx = ws.max_row if has_total else None
    #第 2 行开始遍历（跳过第 1 行标题头）。
    for row in range(2, ws.max_row + 1):
        #遍历每一列
        for col in range(1, ws.max_column + 1):
            cell = ws.cell(row=row, column=col)
            cell.border = thin_border
            cell.alignment = Alignment(vertical="center")

            header = ws.cell(row=1, column=col).value

            # 总计行样式
            if has_total and row == total_row_idx:
                cell.fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
                #设置单元格字体样式，将字体加粗
                cell.font = Font(bold=True)
                if header == "金额（元）":
                    cell.alignment = Alignment(horizontal="right", vertical="center")
            elif header == "金额（元）":
                cell.alignment = Alignment(horizontal="right", vertical="center")

    # 设置列宽
    column_widths = {'A': 20, 'B': 25, 'C': 25, 'D': 15, 'E': 15, 'F': 15, 'G': 25}
    for col, width in column_widths.items():
        if col in ws.column_dimensions:
            ws.column_dimensions[col].width = width

    wb.save(excel_path)





"""读取已有的 Excel 数据"""
def read_excel(filepath):
    if not os.path.exists(filepath):
        return []

    df = pd.read_excel(filepath)
    #结构化数据，将每一行看作一个字典
    return df.to_dict('records')





"""追加数据到已有 Excel"""
def append_to_excel(new_data, output_path):
    # 读取已有数据
    existing = read_excel(output_path)

    # 去重检查
    from core.llm_analyzer import check_duplicate

    deduplicated = []
    for new in new_data:
        if not check_duplicate(existing + deduplicated, new):
            deduplicated.append(new)

    # 合并
    all_data = existing + deduplicated

    if not all_data:
        return None

    # 导出
    df = pd.DataFrame(all_data)
    df.to_excel(output_path, index=False, engine='openpyxl')
    apply_excel_format(output_path)

    return output_path




if __name__ == "__main__":
    test_data = [
        {
            "打车时间": "2026-03-31 06:15",
            "起始地": "招商·雍华府(南门)",
            "目的地": "T1航站楼",
            "事由": "去机场",
            "金额": 57.67
        }
    ]

    output = "/tmp/test_output.xlsx"
    export_to_excel(test_data, output)
    print(f"已导出到: {output}")

















