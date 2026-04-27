"""
LLM 分析器 - 整合腾讯云 OCR 和普通 OCR 结果，输出标准化格式
"""
import os
import json
import re
from datetime import datetime
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()


"""使用 LLM 分析和标准化发票数据"""
class LLMAnalyzer:
    def __init__(self, api_key=None, base_url=None, model=None):
        self.api_key = api_key or os.getenv("API_KEY")
        self.base_url = base_url or os.getenv("BASE_URL", "https://api.siliconflow.cn/v1")
        self.model = model or os.getenv("LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct")

        if not self.api_key:
            raise ValueError("未设置 API_KEY，请检查 .env 文件")

        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url
        )



    """分析发票数据，输出标准化格式"""
    def analyze_invoice(self, tencent_result, siliconflow_result=None):
        """
        参数:
            tencent_result: 腾讯云 OCR 结果
            siliconflow_result: 硅基流动 OCR 结果（可选）

        返回:
            标准化后的发票信息字典
        """
        # 合并两种 OCR 结果
        combined_data = self._combine_results(tencent_result, siliconflow_result)

        # 构建提示词
        prompt = self._build_prompt(combined_data)

        # 调用 LLM
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": """你是一个专业的发票数据分析师。你的任务是将发票OCR识别结果标准化为打车明细表格格式。

输出格式要求（严格JSON）：
{
    "打车时间": "YYYY-MM-DD HH:MM 或 YYYY-MM-DD",
    "起始地": "出发地点",
    "目的地": "目的地点",
    "事由": "去机场 / 高铁站 / 去酒店 / 空",
    "金额": 数字，如 57.67
}

事由判断规则：
- 目的地包含"机场"相关词汇（如"机场"、"航站楼"、"T1"、"T2"、"T3"）→ "去机场"
- 目的地包含"高铁"、"火车站"、"铁路"相关词汇 → "高铁站"
- 目的地包含"酒店"、"宾馆"、"民宿"、"亚朵"、"如家"、"汉庭"等 → "去酒店"
- 其他情况 → 空字符串 ""

注意：
1. 打车时间必须包含年份、月份、日期
2. 金额必须是数字，不要包含"元"等单位
3. 如果无法确定时间或金额，返回 null
4. 起始地和目的地要简洁明确
5. 只返回JSON，不要有其他内容"""
                },
                {
                    "role": "user",
                    "content": f"请分析以下发票数据并标准化：\n\n{json.dumps(combined_data, ensure_ascii=False, indent=2)}"
                }
            ],
            max_tokens=512,
            temperature=0.1
        )

        # 解析返回
        content = response.choices[0].message.content.strip()
        return self._parse_response(content)




    """合并两种 OCR 结果"""
    def _combine_results(self, tencent_result, siliconflow_result):
        combined = {
            "tencent_ocr": tencent_result or {},
            "siliconflow_ocr": siliconflow_result or {}
        }

        # 提取关键字段
        fields = [
            "invoice_type", "date", "time", "start_location", "end_location",
            "amount", "total_amount", "reason", "carrier", "seller_name", "buyer_name"
        ]

        combined["extracted_data"] = {}
        for field in fields:
            # 优先使用腾讯云结果
            tencent_val = tencent_result.get(field) if tencent_result else None
            silicon_val = siliconflow_result.get(field) if siliconflow_result else None

            if tencent_val:
                combined["extracted_data"][field] = tencent_val
            elif silicon_val:
                combined["extracted_data"][field] = silicon_val

        return combined





    """构建提示词"""
    def _build_prompt(self, data):
        return json.dumps(data, ensure_ascii=False, indent=2)





    """解析 LLM 返回的 JSON"""
    def _parse_response(self, content):
        try:
            # 去除可能的 markdown 代码块
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]

            result = json.loads(content.strip())

            # 确保金额是数字
            if result.get("金额") is not None:
                try:
                    result["金额"] = float(result["金额"])
                except (ValueError, TypeError):
                    result["金额"] = 0.0

            return result

        except json.JSONDecodeError:
            # 尝试正则提取
            match = re.search(r'\{.*\}', content, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group(0))
                except json.JSONDecodeError:
                    pass

            return {
                "打车时间": None,
                "起始地": None,
                "目的地": None,
                "事由": None,
                "金额": 0.0,
                "error": "JSON解析失败",
                "raw_response": content
            }




"""判断是否需要使用 LLM 进行二次分析"""
def should_use_llm(tencent_result):
    """
    返回 True 的情况：
    - 缺少关键字段（打车时间或金额）
    - 识别结果明显异常
    """
    if not tencent_result:
        return True

    # 检查是否有错误
    if tencent_result.get("error"):
        return True

    # 检查关键字段
    amount = tencent_result.get("amount") or tencent_result.get("total_amount")
    date = tencent_result.get("date")

    # 金额为 0 或日期为空
    if not amount or amount == 0:
        return True

    if not date:
        return True

    return False





"""检查是否重复"""
def check_duplicate(existing_data, new_record, key_fields=["打车时间", "起始地", "目的地", "金额"]):
    """
    参数:
        existing_data: 已有数据列表
        new_record: 新记录
        key_fields: 用于比较的关键字段

    返回:
        True 表示重复，False 表示不重复
    """
    for existing in existing_data:
        is_duplicate = True
        for field in key_fields:
            existing_val = str(existing.get(field, "")).strip()
            new_val = str(new_record.get(field, "")).strip()

            # 金额比较（允许小误差）
            if field == "金额":
                try:
                    existing_amount = float(existing_val) if existing_val else 0
                    new_amount = float(new_val) if new_val else 0
                    if abs(existing_amount - new_amount) > 0.01:
                        is_duplicate = False
                        break
                except (ValueError, TypeError):
                    if existing_val != new_val:
                        is_duplicate = False
                        break
            else:
                if existing_val != new_val:
                    is_duplicate = False
                    break

        if is_duplicate:
            return True

    return False





if __name__ == "__main__":
    # 测试
    import sys

    # 模拟腾讯云结果
    test_tencent = {
        "invoice_type": "网约车行程单",
        "date": "2026-03-13",
        "time": "15:36",
        "start_location": "方大魔房",
        "end_location": "成都太古里总府王府井亚朵X酒店",
        "amount": 72.23,
        "total_amount": 104.95
    }

    analyzer = LLMAnalyzer()
    result = analyzer.analyze_invoice(test_tencent)
    print(json.dumps(result, ensure_ascii=False, indent=2))





