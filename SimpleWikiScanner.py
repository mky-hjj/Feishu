import requests
import sqlite3
import json
import time
from typing import List, Dict, Optional, Set
from datetime import datetime
from collections import deque
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class SimpleWikiScanner:
    """飞书知识库扫描器 - 返回所有 docx 类型的文档"""
    
    def __init__(self, app_id: str, app_secret: str, db_path: str = "wiki_scan_cache.db"):
        self.app_id = app_id
        self.app_secret = app_secret
        self.db_path = db_path
        self._access_token = None
        self.token_expire_time = 0
        
        # 统计信息
        self.stats = {
            "api_calls": 0,
            "nodes_scanned": 0,
            "total_nodes": 0,
            "documents_found": 0,
            "max_depth": 0
        }
        
        self._init_database()
    
    def _init_database(self):
        """初始化数据库"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS node_cache (
                node_token TEXT PRIMARY KEY,
                parent_token TEXT,
                title TEXT,
                obj_type TEXT,
                has_child INTEGER,
                node_type TEXT,
                depth INTEGER,
                scan_time TIMESTAMP
            )
        """)
        
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scan_progress (
                id INTEGER PRIMARY KEY,
                space_id TEXT,
                scan_root TEXT,
                last_scan_time TIMESTAMP,
                scanned_nodes TEXT,
                pending_nodes TEXT
            )
        """)
        
        conn.commit()
        conn.close()
        logger.info("数据库初始化完成")
    
    def _get_tenant_access_token(self) -> str:
        """获取token"""
        if self._access_token and time.time() < self.token_expire_time:
            return self._access_token
        
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        payload = {"app_id": self.app_id, "app_secret": self.app_secret}
        
        try:
            response = requests.post(url, json=payload, timeout=30)
            result = response.json()
            
            if result.get("code") != 0:
                raise Exception(f"获取token失败: {result.get('msg')}")
            
            self._access_token = result.get("tenant_access_token")
            self.token_expire_time = time.time() + 7000
            logger.info("获取token成功")
            return self._access_token
        except Exception as e:
            logger.error(f"获取token异常: {e}")
            raise
    
    def scan_space(self, space_id: str, root_token: Optional[str] = None, use_cache: bool = True) -> List[Dict]:
        """
        扫描知识空间 - 返回所有 docx 类型的文档
        
        :param space_id: 空间ID
        :param root_token: 起始节点token
        :param use_cache: 是否使用缓存
        :return: 文档列表（obj_type == "docx"）
        """
        logger.info(f"开始扫描知识空间 {space_id}")
        
        # 重置统计
        self.stats = {
            "api_calls": 0,
            "nodes_scanned": 0,
            "total_nodes": 0,
            "documents_found": 0,
            "max_depth": 0
        }
        
        # 验证空间访问
        if not self._verify_space_access(space_id):
            logger.error(f"无法访问空间 {space_id}")
            return []
        
        # 执行扫描
        if not root_token:
            all_nodes = self._scan_from_root(space_id, use_cache)
        else:
            all_nodes = self._scan_from_node(space_id, root_token, use_cache)
        
        # 筛选 docx 类型的文档
        documents = [node for node in all_nodes if node.get("obj_type") == "docx"]
        self.stats["documents_found"] = len(documents)
        
        logger.info(f"扫描完成！总节点: {len(all_nodes)}, 文档: {len(documents)}, 最大深度: {self.stats['max_depth']}")
        
        return documents
    
    def _scan_from_root(self, space_id: str, use_cache: bool) -> List[Dict]:
        """从根节点扫描整个知识库"""
        all_nodes = []
        scanned_nodes = set()
        pending_nodes = deque()
        depth_map = {}
        
        if use_cache:
            cached_nodes, scanned_nodes, pending_nodes = self._load_progress(space_id, "ROOT")
            all_nodes.extend(cached_nodes)
            logger.info(f"从缓存恢复: 已扫描 {len(scanned_nodes)} 个节点，已找到 {len(all_nodes)} 个节点")
        
        if not pending_nodes:
            pending_nodes.append(None)
            depth_map[None] = 0
        
        processed_count = 0
        
        while pending_nodes:
            current_parent = pending_nodes.popleft()
            parent_key = current_parent if current_parent else "ROOT"
            current_depth = depth_map.get(current_parent, 0)
            
            if parent_key in scanned_nodes:
                continue
            
            if current_depth > self.stats["max_depth"]:
                self.stats["max_depth"] = current_depth
            
            logger.info(f"扫描节点: {parent_key} (深度: {current_depth})")
            
            page_token = None
            has_more = True
            
            while has_more:
                nodes, next_page_token, has_more = self._fetch_nodes(space_id, current_parent, page_token)
                
                if nodes is None:
                    logger.error(f"获取节点失败: {current_parent}")
                    break
                
                for node in nodes:
                    node_token = node.get("node_token")
                    if not node_token:
                        continue
                    
                    node["parent_node_token"] = current_parent
                    node["depth"] = current_depth + 1
                    
                    all_nodes.append(node)
                    self.stats["total_nodes"] += 1
                    self._cache_node(node)
                    
                    # 只有明确有子节点的才继续扫描
                    if node.get("has_child") or node.get("node_type") == "origin":
                        depth_map[node_token] = current_depth + 1
                        pending_nodes.append(node_token)
                    
                    # 记录日志
                    obj_type = node.get("obj_type", "")
                    if obj_type == "docx":
                        logger.info(f"   📄 文档: {node.get('title')} (深度:{current_depth+1})")
                    else:
                        logger.debug(f"   📁 节点: {node.get('title')} (类型:{obj_type}, 深度:{current_depth+1})")
                
                scanned_nodes.add(parent_key)
                processed_count += 1
                page_token = next_page_token
                time.sleep(0.1)
            
            if processed_count % 50 == 0:
                self._save_progress(space_id, "ROOT", scanned_nodes, pending_nodes, all_nodes)
                logger.info(f"进度: 已扫描 {processed_count} 个节点，最大深度 {self.stats['max_depth']}，总节点 {len(all_nodes)}")
        
        self.stats["nodes_scanned"] = processed_count
        self._save_progress(space_id, "ROOT", scanned_nodes, pending_nodes, all_nodes)
        
        return all_nodes
    
    def _scan_from_node(self, space_id: str, node_token: str, use_cache: bool) -> List[Dict]:
        """从指定节点开始扫描"""
        all_nodes = []
        scanned_nodes = set()
        pending_nodes = deque()
        depth_map = {}
        
        cache_key = f"NODE_{node_token}"
        if use_cache:
            cached_nodes, scanned_nodes, pending_nodes = self._load_progress(space_id, cache_key)
            all_nodes.extend(cached_nodes)
            logger.info(f"从缓存恢复: 已扫描 {len(scanned_nodes)} 个节点，已找到 {len(all_nodes)} 个节点")
        
        if not pending_nodes:
            pending_nodes.append(node_token)
            depth_map[node_token] = 0
        
        processed_count = 0
        
        while pending_nodes:
            current_parent = pending_nodes.popleft()
            current_depth = depth_map.get(current_parent, 0)
            
            if current_parent in scanned_nodes:
                continue
            
            if current_depth > self.stats["max_depth"]:
                self.stats["max_depth"] = current_depth
            
            logger.info(f"扫描节点: {current_parent} (深度: {current_depth})")
            
            page_token = None
            has_more = True
            
            while has_more:
                nodes, next_page_token, has_more = self._fetch_nodes(space_id, current_parent, page_token)
                
                if nodes is None:
                    logger.error(f"获取节点失败: {current_parent}")
                    break
                
                for node in nodes:
                    node_token_child = node.get("node_token")
                    if not node_token_child:
                        continue
                    
                    node["parent_node_token"] = current_parent
                    node["depth"] = current_depth + 1
                    
                    all_nodes.append(node)
                    self.stats["total_nodes"] += 1
                    self._cache_node(node)
                    
                    if node.get("has_child") or node.get("node_type") == "origin":
                        depth_map[node_token_child] = current_depth + 1
                        pending_nodes.append(node_token_child)
                    
                    obj_type = node.get("obj_type", "")
                    if obj_type == "docx":
                        logger.info(f"   📄 文档: {node.get('title')} (深度:{current_depth+1})")
                    else:
                        logger.debug(f"   📁 节点: {node.get('title')} (类型:{obj_type}, 深度:{current_depth+1})")
                
                scanned_nodes.add(current_parent)
                processed_count += 1
                page_token = next_page_token
                time.sleep(0.1)
            
            if processed_count % 50 == 0:
                self._save_progress(space_id, cache_key, scanned_nodes, pending_nodes, all_nodes)
                logger.info(f"进度: 已扫描 {processed_count} 个节点，最大深度 {self.stats['max_depth']}，总节点 {len(all_nodes)}")
        
        self.stats["nodes_scanned"] = processed_count
        self._save_progress(space_id, cache_key, scanned_nodes, pending_nodes, all_nodes)
        
        return all_nodes
    
    def _verify_space_access(self, space_id: str) -> bool:
        """验证是否能访问空间"""
        try:
            token = self._get_tenant_access_token()
            url = f"https://open.feishu.cn/open-apis/wiki/v2/spaces/{space_id}"
            headers = {"Authorization": f"Bearer {token}"}
            
            response = requests.get(url, headers=headers, timeout=30)
            result = response.json()
            
            if result.get("code") == 0:
                space_info = result.get("data", {})
                logger.info(f"成功访问空间: {space_info.get('name', space_id)}")
                return True
            else:
                logger.error(f"无法访问空间: {result.get('msg')}")
                return False
        except Exception as e:
            logger.error(f"验证空间访问失败: {e}")
            return False
    
    def _fetch_nodes(self, space_id: str, parent_token: Optional[str], page_token: Optional[str] = None):
        """获取节点列表"""
        token = self._get_tenant_access_token()
        url = f"https://open.feishu.cn/open-apis/wiki/v2/spaces/{space_id}/nodes"
        
        params = {"page_size": 50}
        if parent_token:
            params["parent_node_token"] = parent_token
        
        if page_token:
            params["page_token"] = page_token
        
        headers = {"Authorization": f"Bearer {token}"}
        
        for retry in range(3):
            try:
                response = requests.get(url, headers=headers, params=params, timeout=30)
                self.stats["api_calls"] += 1
                result = response.json()
                
                if result.get("code") == 0:
                    items = result.get("data", {}).get("items", [])
                    next_page_token = result.get("data", {}).get("page_token")
                    has_more = result.get("data", {}).get("has_more", False)
                    
                    formatted_items = []
                    for item in items:
                        formatted_items.append({
                            "node_token": item.get("node_token"),
                            "title": item.get("title"),
                            "obj_type": item.get("obj_type"),
                            "obj_token": item.get("obj_token"),
                            "has_child": item.get("has_child", False),
                            "node_type": item.get("node_type"),
                            "url": item.get("url")
                        })
                    
                    return formatted_items, next_page_token, has_more
                elif result.get("code") == 99991663:
                    wait_time = (retry + 1) * 2
                    logger.warning(f"遇到限流，等待 {wait_time} 秒后重试...")
                    time.sleep(wait_time)
                else:
                    logger.error(f"API错误: code={result.get('code')}, msg={result.get('msg')}")
                    if retry == 2:
                        return None, None, False
                    time.sleep(1)
            except Exception as e:
                logger.error(f"请求失败: {e}")
                if retry == 2:
                    return None, None, False
                time.sleep(1)
        
        return [], None, False
    
    def _cache_node(self, node: Dict):
        """缓存节点"""
        if not node.get("node_token"):
            return
            
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO node_cache 
            (node_token, parent_token, title, obj_type, has_child, node_type, depth, scan_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            node.get("node_token"),
            node.get("parent_node_token"),
            node.get("title", ""),
            node.get("obj_type", ""),
            1 if node.get("has_child") else 0,
            node.get("node_type", ""),
            node.get("depth", 0),
            datetime.now()
        ))
        
        conn.commit()
        conn.close()
    
    def _save_progress(self, space_id: str, scan_root: str, scanned_nodes: Set, pending_nodes: deque, nodes: List):
        """保存进度"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT OR REPLACE INTO scan_progress 
            (id, space_id, scan_root, last_scan_time, scanned_nodes, pending_nodes)
            VALUES (1, ?, ?, ?, ?, ?)
        """, (
            space_id,
            scan_root,
            datetime.now(),
            json.dumps(list(scanned_nodes)),
            json.dumps([None if x is None else x for x in pending_nodes])
        ))
        
        conn.commit()
        conn.close()
        
        with open(f"scanned_nodes_{scan_root}.json", "w", encoding="utf-8") as f:
            json.dump(nodes, f, ensure_ascii=False, indent=2)
    
    def _load_progress(self, space_id: str, scan_root: str) -> tuple:
        """加载进度"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT scanned_nodes, pending_nodes FROM scan_progress 
            WHERE space_id = ? AND scan_root = ? 
            ORDER BY last_scan_time DESC LIMIT 1
        """, (space_id, scan_root))
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            scanned_nodes = set(json.loads(row[0]))
            pending_list = json.loads(row[1])
            pending_nodes = deque([None if x is None else x for x in pending_list])
            
            try:
                with open(f"scanned_nodes_{scan_root}.json", "r", encoding="utf-8") as f:
                    nodes = json.load(f)
                return nodes, scanned_nodes, pending_nodes
            except:
                return [], scanned_nodes, pending_nodes
        
        return [], set(), deque()
    
    def get_statistics(self) -> Dict:
        """获取统计信息"""
        return self.stats