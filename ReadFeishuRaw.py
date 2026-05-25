import requests
import time
from typing import Optional, Dict, Any


class FeishuDocumentReader:
    """飞书文档内容读取器（支持 docx、pdf、link 等类型）"""

    def __init__(self, access_token: str):
        self.access_token = access_token
        self.base_url = "https://open.feishu.cn/open-apis/docx/v1/documents"
        self.wiki_base = "https://open.feishu.cn/open-apis/wiki/v2"

    def _request_with_retry(self, method: str, url: str, headers: Dict, params: Dict = None,
                            json: Dict = None, retries: int = 3) -> Optional[Dict]:
        """通用请求方法，带重试和限流处理"""
        for i in range(retries):
            try:
                response = requests.request(method, url, headers=headers, params=params,
                                            json=json, timeout=30)
                if response.status_code == 429:
                    wait = 2 ** i
                    print(f"请求限流，等待 {wait} 秒重试...")
                    time.sleep(wait)
                    continue
                response.raise_for_status()
                data = response.json()
                # 飞书限流错误码
                if data.get("code") == 99991663:
                    wait = 2 ** i
                    print(f"飞书限流，等待 {wait} 秒重试...")
                    time.sleep(wait)
                    continue
                return data
            except Exception as e:
                if i == retries - 1:
                    print(f"请求最终失败: {e}")
                    return None
                time.sleep(2 ** i)
        return None

    def _get_document_metadata(self, document_id: str) -> Optional[Dict]:
        """获取文档元数据（包含类型、标题等）"""
        url = f"{self.base_url}/{document_id}"
        headers = {"Authorization": f"Bearer {self.access_token}"}
        data = self._request_with_retry("GET", url, headers)
        if data and data.get("code") == 0:
            return data.get("data", {}).get("document", {})
        return None

    def _get_node_info(self, node_token: str) -> Optional[Dict]:
        """通过节点token获取节点信息（用于link类型）"""
        url = f"{self.wiki_base}/spaces/get_node?token={node_token}"
        headers = {"Authorization": f"Bearer {self.access_token}"}
        data = self._request_with_retry("GET", url, headers)
        if data and data.get("code") == 0:
            return data.get("data", {}).get("node", {})
        return None

    def get_raw_content(self, document_id: str, obj_type: str = "docx") -> Optional[str]:
        """
        根据文档类型获取内容
        :param document_id: 文档ID（即 node_token 或 obj_token）
        :param obj_type: 飞书对象类型，常见: docx, pdf, link, doc, sheet, slide
        :return: 文本内容，失败或无内容返回 None
        """
        # 1. 先获取文档元数据，确认标题
        metadata = self._get_document_metadata(document_id)
        title = metadata.get("title", "") if metadata else ""

        # 2. 根据类型获取内容
        if obj_type == "docx":
            # 新版文档：调用 raw_content 接口
            url = f"{self.base_url}/{document_id}/raw_content"
            headers = {"Authorization": f"Bearer {self.access_token}"}
            data = self._request_with_retry("GET", url, headers)
            if data and data.get("code") == 0:
                content = data.get("data", {}).get("content", "")
                if content:
                    return content
                else:
                    # 空文档返回标题（避免完全无信息）
                    print(f"文档内容为空 (docx): {title}")
                    return f"[空文档] {title}" if title else None
            else:
                print(f"获取 docx 内容失败: {document_id}")
                return None

        elif obj_type == "pdf":
            # PDF 无法直接提取文本，返回文档标题和提示，让 AI 基于标题分类
            if title:
                return f"[PDF文档] {title}"
            else:
                return None

        elif obj_type == "link":
            # 链接节点：获取目标 URL
            node_info = self._get_node_info(document_id)
            if node_info:
                url = node_info.get("url", "")
                obj_token = node_info.get("obj_token", "")
                if url:
                    return f"[链接] {title}\nURL: {url}"
                elif obj_token:
                    # 可能是指向其他文档的链接，递归处理（需注意循环）
                    # 简单处理：返回 obj_token 相关信息
                    return f"[链接文档] {title} (指向文档 {obj_token})"
            return f"[链接] {title}" if title else None

        elif obj_type == "doc":
            # 旧版文档（doc）：飞书可能没有直接文本 API，返回标题
            return f"[旧版文档] {title}" if title else None

        elif obj_type in ("sheet", "slide"):
            # 表格或幻灯片，返回标题（可考虑使用导出 API，但复杂）
            return f"[{obj_type.upper()}] {title}" if title else None

        else:
            # 未知类型，返回标题
            print(f"未知文档类型 {obj_type}: {document_id}")
            return f"[未知类型] {title}" if title else None

    def get_title(self, document_id: str) -> Optional[str]:
        """单独获取文档标题"""
        metadata = self._get_document_metadata(document_id)
        return metadata.get("title") if metadata else None

    def get_content_with_fallback(self, document_id: str, obj_type: str = "docx") -> Optional[str]:
        """
        带降级的内容获取：先尝试 raw_content，失败则返回标题/类型标识
        主程序可直接调用此方法，保证总有内容（至少是标题）用于 AI 分类
        """
        content = self.get_raw_content(document_id, obj_type)
        if content is None:
            # 降级：至少返回一个标识
            return f"[无法提取内容] 文档类型: {obj_type}"
        if content.strip() == "":
            # 空内容但可能文档存在，返回标题（如果有）
            title = self.get_title(document_id)
            return f"[空文档] {title}" if title else "[空文档]"
        return content