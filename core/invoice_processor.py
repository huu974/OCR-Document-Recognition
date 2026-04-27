"""
发票识别主流程 - 整合腾讯云 OCR、硅基流动 OCR 和 LLM 分析
"""
import os
import json
import glob
import re
import base64
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI


load_dotenv()

#OCR方式配置
OCR_METHOD = os.getenv("OCR_METHOD","siliconflow")



class SiliconFlowOCRClient:
    """硅基流动 API OCR 客户端 - 使用视觉大模型识别发票"""
    #初始化一些参数
    def __init__(self,api_key=None,base_url=None,model=None):
        self.api_key = api_key or os.getenv("API_KEY")
        self.base_url = base_url or os.getenv("BASE_URL", "https://api.siliconflow.cn/v1")
        self.model = model or os.getenv("OCR_MODEL", "Qwen/Qwen2-VL-72B-Instruct")

        if not self.api_key:
            raise ValueError("未配置API_KEY，请检查.env文件")

        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url
        )

    #识别发票图片
    def recognize_invoice(self,image_path):
        #1.将图片转换为base64字符串再转换为utf-8字节转，使其可以嵌入json中通过API运输
        with open(image_path,"rb") as f:    #rb 以二进制只读方式打开
            #f.read() 将读取的内容转换成字节流
            #base64.b64encode()将字节流编码为Base64格式的字节串
            #.decode("utf-8")将Base64字节串转换为utf-8字符串，便于JSON传输
            image_base64 = base64.b64encode(f.read()).decode("utf-8")

            #2.获取模型输出
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "system",
                        "content": """你是一个专业的发票识别助手。请仔细识别发票图片中的信息，并按以下JSON格式返回：

            必须返回的字段：
            {
                "invoice_type": "发票类型",
                "date": "开票日期，格式如2026-03-31",
                "time": "开票时间，格式如06:15:00（可选）",
                "start_location": "起始地点",
                "end_location": "目的地点",
                "amount": "金额，数字格式",
                "reason": "事由或项目名称（可选）",
                "carrier": "车牌号或承运人（可选）"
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

        #3.输出获取内容
        content = response.choices[0].message.content.strip()

        try:
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            return json.loads(content.strip())

        except json.JSONDecodeError:
            return {"error":"JSON解析失败","raw_response":content}


#腾讯云 OCR API 客户端 - 通用票据识别、
class TencentOCRClient:

    """
    不连续原因：这些数字是腾讯云 OCR API 返回的票种类型码（Type Code），由腾讯定义，中间缺失的数字代表该项目不支持或未使用的票种类型。
    代码作用：将腾讯云 OCR 返回的数字类型码映射为中文名称，便于后续处理和展示。
    """
    TYPE_MAPPING = {
        0: "出租车发票", 1: "定额发票", 2: "火车票", 3: "增值税发票",
        5: "机票行程单", 8: "通用机打发票", 9: "汽车票", 10: "轮船票",
        11: "增值税发票(卷票)", 12: "购车发票", 13: "过路过桥费发票",
        15: "非税发票", 16: "全电发票", 17: "医疗发票", 18: "完税凭证",
        19: "海关缴款书", 20: "银行回单", 21: "网约车行程单",
        22: "海关进/出口货物报关单", 23: "海外发票", 24: "购物小票",
        25: "销货清单", -1: "其他发票"
    }

    def __init__(self,secret_id=None,secret_key=None):

        self.secret_id = secret_id or os.getenv("TENCENT_SECRET_ID")
        self.secret_key = secret_key or os.getenv("TENCENT_SECRET_KEY")

        if not self.secret_id or not self.secret_key:
            raise ValueError("未设置腾讯云 API 密钥")

        try:
            from tencentcloud.common import credential
            from tencentcloud.common.profile.client_profile import ClientProfile
            from tencentcloud.common.profile.http_profile import HttpProfile
            from tencentcloud.ocr.v20181119 import ocr_client, models
        except ImportError:
            raise ImportError("请安装腾讯云 SDK: pip install tencentcloud-sdk-python")

        # redential.Credential(): 创建腾讯云身份认证对象，传入 secret_id 和 secret_key 用于 API 请求签名验证
        self.cred = credential.Credential(self.secret_id,self.secret_key)

        #HttpProfile(): 创建 HTTP 配置对象，用于设置请求超时、代理、endpoint 等网络参数
        self.httpProfile = HttpProfile()

        #tencentcloudapi.com，指定请求发送到腾讯云的 OCR 服务入口。
        self.httpProfile.endpoint = "ocr.tencentcloudapi.com"

        #创建客户端配置对象 ClientProfile，并将之前配置好的 httpProfile 赋值给它，用于统一管理网络层面的参数。
        self.clientProfile = ClientProfile()
        self.clientProfile.httpProfile = self.httpProfile

        #实例化 OCR 客户端 OcrClient。
        #参1：身份认证凭证对象
        #参2：服务地域标识，指定API请求发送腾讯云广州节点
        #参3：客户端配置对象
        self.client = ocr_client.OcrClient(self.cred, "ap-guangzhou", self.clientProfile)
        self.models = models


    #识别通用票据
    def recognize_incoice(self,image_path):
        #检查文件是否存在且不为空
        if not os.path.exists(image_path):
            return {"error":f'文件不存在:{image_path}'}


        file_size = os.path.getsize(image_path)
        if file_size == 0:
            return {"error": f"文件为空: {image_path}"}


        #1.读取文件
        with open(image_path,"rb") as f:
            image_content = f.read()
        #2.转换为便于JSON传输的utf-8字符串
        image_base64 = base64.b64encode(image_content).decode("utf-8")

        #3.判断文件后缀是否为 .pdf，用于后续决定开启多页识别功能。
        is_pdf = image_path.lower().endswith('.pdf')

        #4.获取模型处理后的发票信息

        #4.1实例化腾讯云 OCR 的“通用票据识别”请求对象  RecognizeGeneralInvoiceRequest
        request = self.models.RecognizeGeneralInvoiceRequest()

        #4.2将得到的utf-8字符串赋值给request.ImageBase64
        request.ImageBase64 = image_base64

        #4.3设置 EnableOther = True，开启对其他非标准票据类型的识别支持，提高兼容性。
        request.EnableOther = True

        #4.4设置 EnablePdf = True，明确告知 API 传入的数据可能包含 PDF 格式，允许服务端进行相应处理。
        request.EnablePdf = True

        #4.5如果是真，告诉腾讯云API需要处理文档中的所有页面，为假则只识别单张图片
        request.EnableMultiplePage = True if is_pdf else False

        #4.6调用客户端的 RecognizeGeneralInvoice 方法，将配置好的请求发送给腾讯云 API 并获取响应对象。
        response = self.client.RecognizeGeneralInvoice(request)

        #4.7将响应对象转换为 JSON 字符串，再解析为 Python 字典，方便后续提取数据。
        result = json.loads(response.to_json_string())

        #4.8从解析后的结果中提取 MixedInvoiceItems 列表，该列表包含了识别到的所有票据项信息。
        items = result.get("MixedInvoiceItems", [])

        if not items:
            return {"error": "未识别到发票信息", "raw_data": result}

        return self._parse_result(items[0])


    #解析识别结果
    def _parse_result(self,item):
        #1.获取票据的类型代码(整数)
        type_code = item.get("Type",-1)
        #2.获取包含具体票据信息的字典，包括（金额，日期，起始地）
        single_invoice = item.get("SingleInvoiceInfos", {})

        invoice_data = {
            #票据的中文名称，如果找不到，则使用API返回的SubType字段作为备选
            "invoice_type":self.TYPE_MAPPING.get(type_code,item.get("SubType","")),
            # 票据的类型代码
            "type_code":type_code,
            #API返回的原始数据项，方便在调试或需要提取更深层信息时回溯使用。
            "raw_data":item
        }

        #网约车行程单（Type=21）
        #获取行程单的整体对象包含了（发票代码，号码，效验码）
        online_taxi = single_invoice.get("OnlineTaxiItinerary")
        if online_taxi:
            #获取行程明细
            content = online_taxi.get("Content",[])
            trip_data = {}
            total_amount = 0

            for item_data in content:
                #name：字段名称，例如“起点”、“终点”、“上车时间”或“金额”。
                name = item_data.get("Name","")

                #value：对应字段的实际内容，例如“北京首都机场”、“50.00”
                value = item_data.get("Value","")

                #row：行号索引，用于区分同一次行程中的不同字段，或者区分多段不同的行程（例如第一段行程的起点和第二段行程的起点）。
                row = item_data.get("Row",-1)

                if name == "合计金额":
                    total_amount = self._parse_amount(value)
                elif row >= 0:
                    #如果改行号还没有出现过，就先创建一个空字典传进去
                    if row not in trip_data:
                        trip_data[row] = {}
                    #先通过 row 拿到里面的那个小字典，再通过 name（如“起点”）把具体的值存进去。
                    trip_data[row][name] = value
                """
                最终结构{0: {"起点": "A", "终点": "B"}, 1: {"起点": "C", ...}}。
                """


            if trip_data:
                first_trip = trip_data.get(0, {})
                invoice_data.update({
                    "date": first_trip.get("上车时间", "")[:10] if first_trip.get("上车时间") else "",
                    "time": first_trip.get("上车时间", "")[11:] if first_trip.get("上车时间") and len(
                        first_trip.get("上车时间", "")) > 10 else "",
                    "start_location": first_trip.get("起点", ""),
                    "end_location": first_trip.get("终点", ""),
                    "amount": self._parse_amount(first_trip.get("金额", "0")),
                    "total_amount": total_amount,
                })

        # 全电发票 (Type=16)
        full = single_invoice.get("VatElectronicInvoiceFull")
        if full:
            items_list = full.get("VatElectronicItems", [])
            reason = "; ".join([i.get("Name", "") for i in items_list if i.get("Name")])[
                :50] if items_list else ""
            invoice_data.update({
                "date": full.get("Date", ""),
                "total_amount": self._parse_amount(full.get("Total", "0")),
                "tax_amount": self._parse_amount(full.get("Tax", "0")),
                "reason": reason,
                "seller_name": full.get("Seller", ""),
                "buyer_name": full.get("Buyer", ""),
            })

        # 非税发票 (Type=15) - 过路费
        non_tax = single_invoice.get("NonTaxIncomeGeneralBill") or single_invoice.get(
            "NonTaxIncomeElectronicBill")
        if non_tax:
            other_info = non_tax.get("OtherInfo", "")
            start_loc, end_loc = "", ""
            if other_info:
                match = re.search(r'入口站:([^:]*?)出口站:([^:]*?)(?:出口时间:|$)', other_info)
                if match:
                    start_loc, end_loc = match.group(1), match.group(2)

            invoice_data.update({
                "date": non_tax.get("Date", ""),
                "amount": self._parse_amount(non_tax.get("Total", "0")),
                "start_location": start_loc,
                "end_location": end_loc,
                "reason": non_tax.get("Title", "非税发票"),
            })

        # 增值税发票
        vat = (single_invoice.get("VatSpecialInvoice") or
               single_invoice.get("VatCommonInvoice") or
               single_invoice.get("VatElectronicCommonInvoice"))
        if vat:
            invoice_data.update({
                "date": vat.get("Date", ""),
                "amount": self._parse_amount(vat.get("Total", "0")),
            })

        return invoice_data


    #将各种格式的金额字符串转换为统一的浮点数数字
    def _parse_amount(self, amount_str):
        if not amount_str:
            return 0.0
        try:
            return float(re.sub(r'[^\d.]', '', str(amount_str)))
            """
            str(amount_str)：确保输入是字符串格式。
            re.sub(r'[^\d.]', '', ...)：使用正则表达式，将所有非数字且非小数点的字符（如 "¥"、","、空格等）全部替换为空字符串。
            float(...)：将清理后的纯数字字符串转换为浮点数，方便后续计算。
            """
        except (ValueError, TypeError):
            return 0.0


# 发票处理器 - 整合多种 OCR 和 LLM
class InvoiceProcessor:
   def __init__(self):
       #腾讯云 OCR 客户端实例，负责调用腾讯云的 API 进行票据识别。
       self.tencent_client = None
       #硅基流动 OCR 客户端实例，负责调用视觉大模型（如 Qwen-VL）进行备用或深度识别。
       self.siliconflow_client = None
       #LLM 分析器实例，负责对 OCR 提取的原始数据进行标准化、字段补全和事由推断。
       self.llm_analyzer = None


       #初始化腾讯云客户端
       method = os.getenv("OCR_METHOD", "siliconflow").lower()

       if method == "tencent":
           try:
               self.tencent_client = TencentOCRClient()

           except Exception as e:
               print(f'腾讯云OCR初始化失败:{e}')

       #初始化硅基流动客户端（用于备用OCR）
       try:
           self.siliconflow_client = SiliconFlowOCRClient()

       except Exception as e:
           print(f'硅基流动OCR初始化失败:{e}')

   #处理单个发票文件
   def process_file(self,file_path,use_llm=True):
     """
        参1：文件路径
        参2：是否使用llm分析
        返回：
            标准化后的发票信息
     """
     filename = os.path.basename(file_path)
     result = {"source_file":filename}

     #1.优先使用腾讯云OCR
     tencent_data = None
     if self.tencent_client:
         try:
             tencent_data = self.tencent_client.recognize_incoice(file_path)
             result["tencent_result"] = tencent_data
         except Exception as e:
             result["tencent_error"] = str(e)

     #2.如果需要llm并且腾讯云结果不完整，使用硅基流动OCR
     siliconflow_data = None
     needs_llm = use_llm and self._needs_llm_analysis(tencent_data)

     if needs_llm and self.siliconflow_client:
         try:
             siliconflow_data = self.siliconflow_client.recognize_invoice(file_path)
             result["siliconflow_result"] = siliconflow_data
         except Exception as e:
             result["siliconflow_error"] = str(e)


     #3.llm分析
     if needs_llm and self.llm_analyzer is None:
         try:
             from core.llm_analyzer import LLMAnalyzer
             self.llm_analyzer = LLMAnalyzer()
         except Exception as e:
             result["llm_error"] = f"LLM 初始化失败: {e}"


     if needs_llm and self.llm_analyzer:
         try:
             llm_result = self.llm_analyzer.analyze_invoice(tencent_data,siliconflow_data)
             result.update(llm_result)
             result["processed_by_llm"] = True
         except Exception as e:
             result["llm_error"] = str(e)
             #LLM失败时使用原始数据
             result.update(self._extract_basic_fields(tencent_data or siliconflow_data))

     else:
         #不使用llm，直接提取字段
         result.update(self._extract_basic_fields(tencent_data))

     return result


   #判断是否需要LLM分析
   def _needs_llm_analysis(self,tencent_data):
       if not tencent_data:
           return True
       if tencent_data.get("error"):
           return True

       amount = tencent_data.get("amount") or tencent_data.get("total_amount")
       date = tencent_data.get("date")

       if not amount or amount == 0:
           return True

       if not date:
           return True

       return False


   #提取基本字段
   def _extract_basic_fields(self, data):

        if not data:
            return {"打车时间": "", "起始地": "", "目的地": "", "事由": "", "金额": 0.0}

        date = data.get("date", "")
        time = data.get("time", "")
        datetime_str = f"{date} {time}" if time else date

        # 事由判断
        reason = self._infer_reason(data.get("end_location", ""))

        return {
            "打车时间": datetime_str,
            "起始地": data.get("start_location", ""),
            "目的地": data.get("end_location", ""),
            "事由": reason,
            "金额": data.get("amount") or data.get("total_amount") or 0.0
            }


   #根据目的地推断事由
   def _infer_reason(self, destination):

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

   # 处理文件夹中的所有发票
   def process_folder(self, folder_path, output_excel=None, existing_data=None):
       """
       参数:
           folder_path: 文件夹路径
           output_excel: 输出 Excel 路径
           existing_data: 已有数据（用于去重）

       返回:
           处理结果列表
       """
       supported_extensions = {'.jpg', '.jpeg', '.png', '.pdf', '.bmp'}
       results = []
       existing_data = existing_data or []

       files = []
       for ext in supported_extensions:
           # glob.glob(...)：使用通配符查找文件。例如 *.jpg 会匹配所有以 .jpg 结尾的文件。
           files.extend(glob.glob(os.path.join(folder_path, f"*{ext}")))
           files.extend(glob.glob(os.path.join(folder_path, f"*{ext.upper()}")))
           """
           f"*{ext}" 和 f"*{ext.upper()}"：分别查找小写后缀（如 .jpg）和大写后缀（如 .JPG）的文件。
           files.extend(...)：将找到的文件路径列表追加到总的 files 列表中。
           """

       print(f"找到 {len(files)} 个文件")

       for i, file_path in enumerate(files):
           print(f"处理 ({i + 1}/{len(files)}): {os.path.basename(file_path)}")

           try:
               result = self.process_file(file_path)
               results.append(result)
           except Exception as e:
               print(f"处理失败: {e}")
               results.append({
                   "source_file": os.path.basename(file_path),
                   "error": str(e)
               })

       # 去重
       deduplicated = self._deduplicate_results(results, existing_data)

       # 导出 Excel
       if output_excel:
           from core.invoice_export import export_to_excel
           export_to_excel(deduplicated, output_excel)
           print(f"已导出到: {output_excel}")

       return deduplicated

   # 去重
   def _deduplicate_results(self, new_results, existing_data):

        from core.llm_analyzer import check_duplicate

        deduplicated = []
        for new in new_results:
            if "error" in new and not new.get("打车时间"):
                continue

            if not check_duplicate(existing_data + deduplicated, new):
                deduplicated.append(new)

        return deduplicated


# 便捷函数：处理发票并导出
def process_invoices(folder_path, output_excel=None):
    processor = InvoiceProcessor()
    return processor.process_folder(folder_path, output_excel)


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("用法: python invoice_processor.py <发票文件夹路径> [输出Excel路径]")
        sys.exit(1)

    folder = sys.argv[1]
    output = sys.argv[2] if len(sys.argv) > 2 else None

    results = process_invoices(folder, output)
    print(f"\n处理完成，共 {len(results)} 条记录")






