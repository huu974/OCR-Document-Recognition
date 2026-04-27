#!/usr/bin/env python
# -*- coding: utf-8 -*-
import os
import json
import base64
import re
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

# OCR 方式配置
OCR_METHOD = os.getenv("OCR_METHOD", "siliconflow")  # siliconflow 或 tencent


class SiliconFlowOCRClient:
    """硅基流动 API OCR 客户端 - 使用视觉大模型识别发票"""

    def __init__(self, api_key=None, base_url=None, model=None):
        self.api_key = api_key or os.getenv("API_KEY")
        self.base_url = base_url or os.getenv("BASE_URL", "https://api.siliconflow.cn/v1")
        self.model = model or os.getenv("OCR_MODEL", "Qwen/Qwen2-VL-72B-Instruct")

        if not self.api_key:
            raise ValueError("未设置 API_KEY，请检查 .env 文件")

        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url
        )

    def recognize_invoice(self, image_path):
        """识别发票图片"""
        # 读取图片并转为base64
        with open(image_path, "rb") as f:
            image_base64 = base64.b64encode(f.read()).decode("utf-8")

        # 调用视觉大模型识别
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": """你是一个专业的发票识别助手。请仔细识别发票图片中的信息，并按以下JSON格式返回：

必须返回的字段（如果图片中无法识别某字段，请返回null）：
{
    "invoice_type": "发票类型，如"出租车发票"、"增值税发票"、"过路费发票"等",
    "date": "开票日期，格式如2026-03-31",
    "time": "开票时间，格式如06:15:00（可选）",
    "start_location": "起始地点（出租车发票专用）",
    "end_location": "目的地点（出租车发票专用）",
    "amount": "金额，数字格式，如57.67",
    "reason": "事由或项目名称",
    "carrier": "承运人/出租车牌号（可选）",
    "other_info": "其他有用信息（可选）"
}

请只返回JSON，不要有其他内容。"""
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image_base64}"
                            }
                        }
                    ]
                }
            ],
            max_tokens=1024
        )

        # 解析返回的JSON
        content = response.choices[0].message.content.strip()
        try:
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            invoice_data = json.loads(content.strip())
            return invoice_data
        except json.JSONDecodeError:
            return {"raw_response": content, "error": "JSON解析失败"}


class TencentOCRClient:
    """腾讯云 OCR API 客户端 - 通用票据识别"""

    # 票种类型映射
    TYPE_MAPPING = {
        0: "出租车发票",
        1: "定额发票",
        2: "火车票",
        3: "增值税发票",
        5: "机票行程单",
        8: "通用机打发票",
        9: "汽车票",
        10: "轮船票",
        11: "增值税发票(卷票)",
        12: "购车发票",
        13: "过路过桥费发票",
        15: "非税发票",
        16: "全电发票",
        17: "医疗发票",
        18: "完税凭证",
        19: "海关缴款书",
        20: "银行回单",
        21: "网约车行程单",
        22: "海关进/出口货物报关单",
        23: "海外发票",
        24: "购物小票",
        25: "销货清单",
        -1: "其他发票"
    }

    def __init__(self, secret_id=None, secret_key=None):
        self.secret_id = secret_id or os.getenv("TENCENT_SECRET_ID")
        self.secret_key = secret_key or os.getenv("TENCENT_SECRET_KEY")

        if not self.secret_id or not self.secret_key:
            raise ValueError("未设置腾讯云 API 密钥，请检查 .env 文件")

        # 动态导入腾讯云 SDK
        try:
            from tencentcloud.common import credential
            from tencentcloud.common.profile.client_profile import ClientProfile
            from tencentcloud.common.profile.http_profile import HttpProfile
            from tencentcloud.ocr.v20181119 import ocr_client, models
        except ImportError:
            raise ImportError("请安装腾讯云 SDK: pip install tencentcloud-sdk-python")

        self.cred = credential.Credential(self.secret_id, self.secret_key)
        self.httpProfile = HttpProfile()
        self.httpProfile.endpoint = "ocr.tencentcloudapi.com"
        self.clientProfile = ClientProfile()
        self.clientProfile.httpProfile = self.httpProfile
        self.client = ocr_client.OcrClient(self.cred, "ap-guangzhou", self.clientProfile)
        self.models = models

    def recognize_invoice(self, image_path):
        """识别通用票据"""
        # 读取图片并转为 base64
        with open(image_path, "rb") as f:
            image_content = f.read()
        image_base64 = base64.b64encode(image_content).decode('utf-8')

        # 判断是否为 PDF
        is_pdf = image_path.lower().endswith('.pdf')

        # 创建请求 - 使用通用票据识别接口
        request = self.models.RecognizeGeneralInvoiceRequest()
        request.ImageBase64 = image_base64
        request.EnableOther = True
        request.EnablePdf = True

        if is_pdf:
            # PDF 多页识别
            request.EnableMultiplePage = True
        else:
            # 图片单页识别
            request.EnableMultiplePage = False

        # 调用 API
        response = self.client.RecognizeGeneralInvoice(request)

        # 解析结果
        result = json.loads(response.to_json_string())
        items = result.get("MixedInvoiceItems", [])

        if not items:
            return {"error": "未识别到发票信息", "raw_data": result}

        # 取第一个识别结果
        item = items[0]
        type_code = item.get("Type", -1)
        sub_type = item.get("SubType", "")

        # 基础信息
        invoice_data = {
            "invoice_type": self.TYPE_MAPPING.get(type_code, sub_type),
            "sub_type": item.get("SubTypeDescription", ""),
            "type_code": type_code,
            "raw_data": result
        }

        # 提取具体票种信息
        single_invoice = item.get("SingleInvoiceInfos", {})

        # 出租车发票 (Type=0)
        taxi = single_invoice.get("TaxiTicket")
        if taxi:
            invoice_data.update({
                "date": taxi.get("Date", ""),
                "time": taxi.get("Time", ""),
                "start_location": taxi.get("StartLocation", ""),
                "end_location": taxi.get("Destination", ""),
                "amount": self._parse_amount(taxi.get("Amount", "0")),
                "carrier": taxi.get("LicensePlate", ""),
            })

        # 过路过桥费 (Type=13)
        toll = single_invoice.get("TollInvoice")
        if toll:
            invoice_data.update({
                "date": toll.get("Date", ""),
                "amount": self._parse_amount(toll.get("Amount", "0")),
                "start_location": toll.get("StartLocation", ""),
                "end_location": toll.get("EndLocation", ""),
            })

        # 火车票 (Type=2)
        train = single_invoice.get("TrainTicket")
        if train:
            invoice_data.update({
                "date": train.get("Date", ""),
                "time": train.get("StartTime", ""),
                "start_location": train.get("StartStation", ""),
                "end_location": train.get("EndStation", ""),
                "amount": self._parse_amount(train.get("Price", "0")),
                "carrier": train.get("TrainNumber", ""),
            })

        # 机票行程单 (Type=5)
        flight = single_invoice.get("AirTransport")
        if flight:
            invoice_data.update({
                "date": flight.get("Date", ""),
                "start_location": flight.get("StartStation", ""),
                "end_location": flight.get("EndStation", ""),
                "amount": self._parse_amount(flight.get("Price", "0")),
                "carrier": flight.get("FlightNumber", ""),
            })

        # 网约车行程单 (Type=21) - 需要特殊处理，可能有多条行程
        online_taxi = single_invoice.get("OnlineTaxiItinerary")
        if online_taxi:
            content = online_taxi.get("Content", [])
            if content:
                # 提取合计金额和行程信息
                total_amount = 0
                trips = []

                for item in content:
                    name = item.get("Name", "")
                    value = item.get("Value", "")

                    if name == "合计金额":
                        total_amount = self._parse_amount(value)
                    elif name == "行程开始日期":
                        invoice_data["date"] = value[:10] if value else ""
                    elif name in ["起点", "终点", "上车时间", "金额"]:
                        # 收集行程信息，后续处理
                        pass

                # 尝试提取每条行程
                trip_data = {}
                for item in content:
                    name = item.get("Name", "")
                    value = item.get("Value", "")
                    row = item.get("Row", -1)

                    if row >= 0:
                        if row not in trip_data:
                            trip_data[row] = {}
                        trip_data[row][name] = value

                # 如果有行程数据，提取第一条
                if trip_data:
                    first_trip = trip_data.get(0, {})
                    invoice_data.update({
                        "date": first_trip.get("上车时间", "")[:10] if first_trip.get("上车时间") else invoice_data.get("date", ""),
                        "time": first_trip.get("上车时间", "")[11:] if first_trip.get("上车时间") and len(first_trip.get("上车时间", "")) > 10 else "",
                        "start_location": first_trip.get("起点", ""),
                        "end_location": first_trip.get("终点", ""),
                        "amount": self._parse_amount(first_trip.get("金额", "0")),
                    })

                    # 保存所有行程用于导出
                    invoice_data["all_trips"] = trip_data
                    invoice_data["total_amount"] = total_amount
                else:
                    invoice_data["amount"] = total_amount

        # 非税发票 (Type=15)
        non_tax = single_invoice.get("NonTaxIncomeGeneralBill") or single_invoice.get("NonTaxIncomeElectronicBill")
        if non_tax:
            # 提取起始地和目的地
            other_info = non_tax.get("OtherInfo", "")
            start_loc = ""
            end_loc = ""
            if other_info:
                # 从 OtherInfo 解析入口站和出口站
                import re
                match = re.search(r'入口站:([^:]*?)出口站:([^:]*?)', other_info)
                if match:
                    start_loc = match.group(1)
                    end_loc = match.group(2)

            invoice_data.update({
                "date": non_tax.get("Date", ""),
                "amount": self._parse_amount(non_tax.get("Total", "0")),
                "start_location": start_loc,
                "end_location": end_loc,
                "reason": non_tax.get("Title", "非税发票"),
            })

        # 增值税发票 (Type=3)
        vat = (single_invoice.get("VatSpecialInvoice") or
               single_invoice.get("VatCommonInvoice") or
               single_invoice.get("VatElectronicCommonInvoice") or
               single_invoice.get("VatElectronicSpecialInvoice"))
        if vat:
            invoice_data.update({
                "date": vat.get("Date", ""),
                "amount": self._parse_amount(vat.get("Total", "0")),
                "tax_amount": self._parse_amount(vat.get("Tax", "0")),
                "seller_name": vat.get("Seller", ""),
                "buyer_name": vat.get("Buyer", ""),
            })

        # 全电发票 (Type=16)
        full = single_invoice.get("VatElectronicInvoiceFull")
        if full:
            items_list = full.get("VatElectronicItems", [])
            reason = ""
            if items_list and isinstance(items_list, list):
                names = [i.get("Name", "") for i in items_list if i.get("Name")]
                reason = "; ".join(names)[:50]

            invoice_data.update({
                "date": full.get("Date", ""),
                "total_amount": self._parse_amount(full.get("Total", "0")),
                "pretax_amount": self._parse_amount(full.get("PretaxAmount", "0")),
                "tax_amount": self._parse_amount(full.get("Tax", "0")),
                "seller_name": full.get("Seller", ""),
                "buyer_name": full.get("Buyer", ""),
                "reason": reason,
            })

        return invoice_data

    def _parse_amount(self, amount_str):
        """解析金额字符串为浮点数"""
        if not amount_str:
            return 0.0
        try:
            # 移除可能的空格和特殊字符
            return float(re.sub(r'[^\d.]', '', str(amount_str)))
        except (ValueError, TypeError):
            return 0.0


def get_ocr_client():
    """根据配置获取 OCR 客户端"""
    method = os.getenv("OCR_METHOD", "siliconflow").lower()

    if method == "tencent":
        return TencentOCRClient()
    else:
        return SiliconFlowOCRClient()


def parse_invoice_folder(folder_path):
    """解析文件夹中的所有发票文件"""
    ocr_client = get_ocr_client()

    supported_extensions = {'.jpg', '.jpeg', '.png', '.pdf', '.bmp'}
    invoice_list = []

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in supported_extensions:
                file_path = os.path.join(root, file)
                print(f"正在识别: {file}")

                try:
                    result = ocr_client.recognize_invoice(file_path)
                    result['source_file'] = file
                    invoice_list.append(result)
                except Exception as e:
                    print(f"识别失败 {file}: {e}")
                    invoice_list.append({
                        "source_file": file,
                        "error": str(e)
                    })

    return invoice_list


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python ocr_client.py <发票文件或文件夹路径>")
        sys.exit(1)

    path = sys.argv[1]

    if os.path.isdir(path):
        results = parse_invoice_folder(path)
        print(f"\n共识别 {len(results)} 个文件")
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        client = get_ocr_client()
        result = client.recognize_invoice(path)
        print(json.dumps(result, ensure_ascii=False, indent=2))