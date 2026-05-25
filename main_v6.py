#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞书文档分类 - 支持分功能执行
支持模式: 只扫描、只处理、全执行、查看统计、清空缓存
"""

import json
import time
import sys
import os
import argparse
import requests
from datetime import datetime
from typing import Optional, List, Dict, Tuple

# 导入原有模块
from CreateFeishuNode import FeishuNodeCreator
from Copydoc import FeishuWikiCopier
from ReadFeishuRaw import FeishuDocumentReader   # 使用改进版（支持多种类型）
from AddTagBlock import FeishuDocumentTagAdder
from QwenAI_new import QwenTreeClassifier
from FindNodeByName import FeishuWikiNodeFinder
from FeishuTitleCheck import FolderNameChecker
from SimpleWikiScanner import SimpleWikiScanner

# ============================================================
# 配置部分
# ============================================================

FEISHU_APP_ID = "cli_a93910bbc5f95cc2"
FEISHU_APP_SECRET = "srbaL4nDLMAoEa9jYFQMrhtipJv2ZfvD"

# 知识库配置
SPACE_ID = "7642257256762936500"

# ========== 指定要扫描的子目录 ==========
SCAN_ROOT_TOKEN = "F2NEwKAuGiKA7GkCEVncVIYanwh"  # SMART 的 token
SCAN_FOLDER_NAME = None

# ========== 目标根节点配置（文档复制到这里）==========
TARGET_PARENT_TOKEN = "FgkMwaZizi5xVukAz0pcVzrlnTg"
TARGET_ROOT_NAME = "Label scanner test"
FALLBACK_PARENT_TOKEN = None

# ========== 处理配置 ==========
USE_CACHE = False                   # 使用缓存
MAX_DOCUMENTS = None                # 限制处理文档数量
ENABLE_TAG_ADD = False              # 是否在原文档添加标签块
SAVE_PROGRESS = True                # 是否保存处理进度

# AI 配置
Qwen_AI_KEY = "sk-9neu2wGxtXiOb9EcBDlL6g"

# 文件配置
PROGRESS_FILE = "processing_progress.json"
SKIP_TOKENS_FILE = "skip_tokens.json"
SCAN_CACHE_FILE = "scan_cache.json"

# ============================================================
# 辅助函数
# ============================================================

def get_tenant_access_token() -> Optional[str]:
    """获取飞书 tenant_access_token"""
    url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    payload = {
        "app_id": FEISHU_APP_ID,
        "app_secret": FEISHU_APP_SECRET
    }
    headers = {"Content-Type": "application/json"}

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=30)
        response.raise_for_status()
        data = response.json()

        if data.get("code") == 0:
            return data.get("tenant_access_token")
        else:
            print(f"获取 tenant_access_token 失败: {data}")
            return None
    except Exception as e:
        print(f"获取 tenant_access_token 异常: {e}")
        return None

def find_node_by_name_direct(space_id: str, node_name: str) -> Optional[str]:
    """直接通过API查找节点"""
    print(f"\n🔍 正在查找节点: {node_name}")
    
    token = get_tenant_access_token()
    if not token:
        return None
    
    url = f"https://open.feishu.cn/open-apis/wiki/v2/spaces/{space_id}/nodes"
    headers = {"Authorization": f"Bearer {token}"}
    params = {"page_size": 50}
    
    page_token = None
    
    while True:
        if page_token:
            params["page_token"] = page_token
        
        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            result = response.json()
            
            if result.get("code") != 0:
                print(f"⚠️ 获取节点列表失败: {result.get('msg')}")
                break
            
            items = result.get("data", {}).get("items", [])
            
            for item in items:
                if item.get("title") == node_name:
                    node_token = item.get("node_token")
                    print(f"✅ 找到节点 '{node_name}'")
                    print(f"   Token: {node_token}")
                    print(f"   父节点: {item.get('parent_node_token')}")
                    return node_token
            
            if not result.get("data", {}).get("has_more"):
                break
            page_token = result.get("data", {}).get("page_token")
            
        except Exception as e:
            print(f"⚠️ 查找节点异常: {e}")
            break
    
    print(f"⚠️ 未找到节点 '{node_name}'")
    return None

def get_scan_root_token() -> Optional[str]:
    """获取要扫描的根目录token"""
    if SCAN_ROOT_TOKEN:
        print(f"📁 使用指定的扫描根节点token: {SCAN_ROOT_TOKEN}")
        return SCAN_ROOT_TOKEN
    
    if SCAN_FOLDER_NAME:
        token = find_node_by_name_direct(SPACE_ID, SCAN_FOLDER_NAME)
        if token:
            print(f"📁 将只扫描文件夹: {SCAN_FOLDER_NAME}")
            return token
    
    print(f"📁 未指定扫描范围，将扫描整个知识库")
    return None

def get_target_root_token() -> Optional[str]:
    """获取目标根节点token"""
    if TARGET_PARENT_TOKEN:
        print(f"📁 使用指定的目标根节点token: {TARGET_PARENT_TOKEN}")
        return TARGET_PARENT_TOKEN
    
    if TARGET_ROOT_NAME:
        token = find_node_by_name_direct(SPACE_ID, TARGET_ROOT_NAME)
        if token:
            print(f"📁 文档将复制到: {TARGET_ROOT_NAME}")
            return token
    
    if FALLBACK_PARENT_TOKEN:
        print(f"📁 使用备选根节点: {FALLBACK_PARENT_TOKEN}")
        if isinstance(FALLBACK_PARENT_TOKEN, str) and not FALLBACK_PARENT_TOKEN.startswith("VtQb"):
            token = find_node_by_name_direct(SPACE_ID, FALLBACK_PARENT_TOKEN)
            if token:
                return token
        return FALLBACK_PARENT_TOKEN
    
    print(f"📁 未找到目标节点，将使用知识库根目录")
    return None

def save_scan_result(documents: List[Dict], filename: str = SCAN_CACHE_FILE):
    """保存扫描结果"""
    scan_data = {
        "scan_time": datetime.now().isoformat(),
        "space_id": SPACE_ID,
        "scan_root": SCAN_ROOT_TOKEN,
        "total_documents": len(documents),
        "documents": documents
    }
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(scan_data, f, ensure_ascii=False, indent=2)
    print(f"💾 扫描结果已保存到: {filename}")

def load_scan_result(filename: str = SCAN_CACHE_FILE) -> Optional[List[Dict]]:
    """加载之前保存的扫描结果"""
    if not os.path.exists(filename):
        return None
    
    try:
        with open(filename, "r", encoding="utf-8") as f:
            data = json.load(f)
            print(f"📂 从缓存加载扫描结果: {filename}")
            print(f"   扫描时间: {data.get('scan_time')}")
            print(f"   文档数量: {data.get('total_documents')}")
            return data.get("documents", [])
    except Exception as e:
        print(f"⚠️ 加载缓存失败: {e}")
        return None

def save_processing_progress(processed_tokens: set, filename: str = PROGRESS_FILE):
    """保存处理进度"""
    if not SAVE_PROGRESS:
        return
    
    progress_data = {
        "processed_tokens": list(processed_tokens),
        "total_processed": len(processed_tokens),
        "last_update": datetime.now().isoformat(),
        "scan_root": SCAN_ROOT_TOKEN,
        "target_root": TARGET_ROOT_NAME
    }
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(progress_data, f, ensure_ascii=False, indent=2)

def load_processing_progress(filename: str = PROGRESS_FILE) -> set:
    """加载处理进度"""
    if not SAVE_PROGRESS:
        return set()
    
    try:
        with open(filename, "r", encoding="utf-8") as f:
            data = json.load(f)
            if data.get("scan_root") != SCAN_ROOT_TOKEN:
                print("⚠️ 扫描目录已更改，将重新处理所有文档")
                return set()
            return set(data.get("processed_tokens", []))
    except:
        return set()

def save_skip_tokens(skip_tokens: set, filename: str = SKIP_TOKENS_FILE):
    """保存跳过的文档token"""
    skip_data = {
        "skip_tokens": list(skip_tokens),
        "total": len(skip_tokens),
        "last_update": datetime.now().isoformat()
    }
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(skip_data, f, ensure_ascii=False, indent=2)

def load_skip_tokens(filename: str = SKIP_TOKENS_FILE) -> set:
    """加载跳过的文档token"""
    try:
        with open(filename, "r", encoding="utf-8") as f:
            data = json.load(f)
            return set(data.get("skip_tokens", []))
    except:
        return set()

def clear_cache():
    """清空所有缓存文件"""
    files_to_delete = [PROGRESS_FILE, SKIP_TOKENS_FILE, SCAN_CACHE_FILE, "wiki_scan_cache.db"]
    
    print("\n🗑️ 清空缓存文件:")
    for f in files_to_delete:
        if os.path.exists(f):
            os.remove(f)
            print(f"   ✅ 已删除: {f}")
        else:
            print(f"   ⏭️ 不存在: {f}")
    print("✅ 缓存已清空")

def print_statistics(documents: List[Dict], stats: Dict = None):
    """打印统计信息"""
    print("\n" + "="*60)
    print("📊 统计信息")
    print("="*60)
    
    if stats:
        print(f"\n📈 扫描统计:")
        print(f"   - API调用次数: {stats.get('api_calls', 0)}")
        print(f"   - 总节点数: {stats.get('total_nodes', 0)}")
        print(f"   - 文件夹数: {stats.get('folder_nodes', 0)}")
        print(f"   - 最大深度: {stats.get('max_depth', 0)}")
    
    print(f"\n📄 文档统计:")
    print(f"   - 叶子文档总数: {len(documents)}")
    
    if documents:
        # 按类型统计
        type_count = {}
        for doc in documents:
            obj_type = doc.get('obj_type', 'unknown')
            type_count[obj_type] = type_count.get(obj_type, 0) + 1
        
        print(f"\n📊 文档类型分布:")
        for t, cnt in sorted(type_count.items(), key=lambda x: -x[1]):
            print(f"   - {t}: {cnt} 个")
        
        # 深度分布
        depth_count = {}
        for doc in documents:
            depth = doc.get('depth', 0)
            depth_count[depth] = depth_count.get(depth, 0) + 1
        
        print(f"\n📊 深度分布:")
        for depth in sorted(depth_count.keys())[:20]:
            print(f"   - 深度 {depth}: {depth_count[depth]} 个文档")
    
    print("="*60)

# ============================================================
# 文档处理函数
# ============================================================

def process_single_document(
    doc: Dict,                         # 完整文档信息（包含 node_token, obj_token, obj_type, title）
    reader: FeishuDocumentReader,
    classifier: QwenTreeClassifier,
    creator: FeishuNodeCreator,
    name_checker: FolderNameChecker,
    node_finder: FeishuWikiNodeFinder,
    tag_adder: FeishuDocumentTagAdder,
    target_root_token: str,
    idx: int,
    total: int
) -> Tuple[bool, bool]:
    """处理单个文档"""
    doc_token = doc["node_token"]
    doc_title = doc["title"]
    obj_type = doc.get("obj_type", "docx")
    obj_token = doc.get("obj_token", doc_token)   # 如果 obj_token 不存在，回退到 node_token
    
    print(f"\n{'='*50}")
    print(f"[{idx}/{total}] 📄 {doc_title[:60]}")
    print(f"🔑 NodeToken: {doc_token}")
    print(f"📎 文档类型: {obj_type}")
    
    try:
        print("   📖 读取内容...")
        # 使用改进后的方法，根据类型获取内容（带降级）
        content = reader.get_content_with_fallback(obj_token, obj_type)
        if content is None:
            print("   ⚠️ 内容获取完全失败，跳过")
            return False, True
        
        # 显示内容摘要（用于调试）
        content_preview = content[:200].replace('\n', ' ')
        print(f"   ✅ 内容长度: {len(content)} 字符")
        print(f"   📝 内容预览: {content_preview}...")
        
        print("   🤖 AI分类...")
        tag = classifier.classify(content)
        print(f"   🏷️ 结果: {json.dumps(tag, ensure_ascii=False)}")
        
        tag_count = len(tag)
        
        if tag_count == 1:
            success = process_single_level_tag(
                doc_token, doc_title, tag, creator,
                name_checker, node_finder, SPACE_ID, target_root_token
            )
        elif tag_count == 2:
            success = process_two_level_tag(
                doc_token, doc_title, tag, creator,
                name_checker, node_finder, SPACE_ID, target_root_token
            )
        elif tag_count >= 3:
            success = process_three_level_tag(
                doc_token, doc_title, tag, creator,
                name_checker, node_finder, SPACE_ID, target_root_token
            )
        else:
            print(f"   ❌ 未知标签格式")
            return False, False
        
        if ENABLE_TAG_ADD and success:
            tag_message = format_tag_message(tag)
            tag_adder.add_tag_block(doc_token, tag_message)
            print("   🏷️ 已添加标签块")
        
        if success:
            print("   ✅ 处理成功")
        else:
            print("   ❌ 处理失败")
        
        return success, False
        
    except Exception as e:
        error_msg = str(e)
        print(f"   ❌ 异常: {error_msg[:100]}")
        
        # 如果是权限问题或文档不存在，标记为永久跳过
        if "400" in error_msg or "404" in error_msg or "403" in error_msg:
            return False, True
        
        import traceback
        traceback.print_exc()
        return False, False

def format_tag_message(tag: Dict) -> str:
    """格式化标签消息"""
    parts = []
    for i in range(1, len(tag) + 1):
        tag_key = f"tag{i}"
        if tag_key in tag:
            parts.append(f"Tag{i}: {tag[tag_key][0]}")
    return "\n | " + " | ".join(parts)

def process_single_level_tag(doc_token, doc_title, tag, creator, 
                            name_checker, node_finder, space_id, parent_token):
    """处理单级标签"""
    level1tag = tag["tag1"][0]
    
    is_duplicate = name_checker.check_duplicate(
        space_id, level1tag, parent_token
    )['is_duplicate']
    
    if is_duplicate:
        result = node_finder.get_parent_token_by_node_name(
            space_id, level1tag, parent_token
        )
        if result.get("found"):
            target_token = result["node_token"]
            print(f"   ✅ 找到已存在节点: {level1tag}")
        else:
            return False
    else:
        _, target_token, new_title = creator.create_lark_node(parent_token, level1tag)
        if not target_token:
            return False
        print(f"   ✅ 创建新节点: {new_title}")
    
    return copy_document(doc_token, doc_title, target_token)

def process_two_level_tag(doc_token, doc_title, tag, creator,
                         name_checker, node_finder, space_id, parent_token):
    """处理二级标签"""
    level1tag = tag["tag1"][0]
    level2tag = tag["tag2"][0]
    
    level1_exists = name_checker.check_duplicate(
        space_id, level1tag, parent_token
    )['is_duplicate']
    
    if level1_exists:
        result = node_finder.get_parent_token_by_node_name(
            space_id, level1tag, parent_token
        )
        if not result.get("found"):
            return False
        level1_token = result["node_token"]
        
        level2_exists = name_checker.check_duplicate(
            space_id, level2tag, level1_token
        )['is_duplicate']
        
        if level2_exists:
            result2 = node_finder.get_parent_token_by_node_name(
                space_id, level2tag, level1_token
            )
            if result2.get("found"):
                target_token = result2["node_token"]
                print(f"   ✅ 找到已存在节点: {level1tag}/{level2tag}")
            else:
                return False
        else:
            _, target_token, new_title = creator.create_lark_node(level1_token, level2tag)
            if not target_token:
                return False
            print(f"   ✅ 创建新节点: {level1tag}/{new_title}")
    else:
        _, level1_token, _ = creator.create_lark_node(parent_token, level1tag)
        if not level1_token:
            return False
        _, target_token, new_title = creator.create_lark_node(level1_token, level2tag)
        if not target_token:
            return False
        print(f"   ✅ 创建新节点: {level1tag}/{new_title}")
    
    return copy_document(doc_token, doc_title, target_token)

def process_three_level_tag(doc_token, doc_title, tag, creator,
                           name_checker, node_finder, space_id, parent_token):
    """处理三级标签"""
    level1tag = tag["tag1"][0]
    level2tag = tag["tag2"][0]
    level3tag = tag["tag3"][0]
    
    level1_exists = name_checker.check_duplicate(
        space_id, level1tag, parent_token
    )['is_duplicate']
    
    if level1_exists:
        result1 = node_finder.get_parent_token_by_node_name(space_id, level1tag, parent_token)
        if not result1.get("found"):
            return False
        level1_token = result1["node_token"]
        
        level2_exists = name_checker.check_duplicate(space_id, level2tag, level1_token)['is_duplicate']
        
        if level2_exists:
            result2 = node_finder.get_parent_token_by_node_name(space_id, level2tag, level1_token)
            if not result2.get("found"):
                return False
            level2_token = result2["node_token"]
            
            level3_exists = name_checker.check_duplicate(space_id, level3tag, level2_token)['is_duplicate']
            
            if level3_exists:
                result3 = node_finder.get_parent_token_by_node_name(space_id, level3tag, level2_token)
                if result3.get("found"):
                    target_token = result3["node_token"]
                else:
                    return False
            else:
                _, target_token, _ = creator.create_lark_node(level2_token, level3tag)
                if not target_token:
                    return False
        else:
            _, level2_token, _ = creator.create_lark_node(level1_token, level2tag)
            if not level2_token:
                return False
            _, target_token, _ = creator.create_lark_node(level2_token, level3tag)
            if not target_token:
                return False
    else:
        _, level1_token, _ = creator.create_lark_node(parent_token, level1tag)
        if not level1_token:
            return False
        _, level2_token, _ = creator.create_lark_node(level1_token, level2tag)
        if not level2_token:
            return False
        _, target_token, _ = creator.create_lark_node(level2_token, level3tag)
        if not target_token:
            return False
    
    return copy_document(doc_token, doc_title, target_token)

def copy_document(doc_token: str, doc_title: str, target_folder_token: str) -> bool:
    """复制文档到目标文件夹"""
    try:
        copier = FeishuWikiCopier(
            app_id=FEISHU_APP_ID,
            app_secret=FEISHU_APP_SECRET,
            node_token=doc_token,
            target_folder_token=target_folder_token,
            new_file_name=doc_title,
            source_space_id=SPACE_ID,
            target_space_id=SPACE_ID,
        )
        success = copier.copy_document_by_node_token()
        
        if success:
            print(f"   ✅ 复制成功")
        else:
            print(f"   ❌ 复制失败")
        
        return success
    except Exception as e:
        print(f"   ❌ 复制异常: {e}")
        return False

# ============================================================
# 功能模块
# ============================================================

def mode_scan_only():
    """模式1：只扫描，不处理"""
    print("\n" + "="*60)
    print("📂 模式: 只扫描 (Scan Only)")
    print("="*60)
    
    print("\n🔍 开始扫描...")
    scanner = SimpleWikiScanner(FEISHU_APP_ID, FEISHU_APP_SECRET)
    scan_root = get_scan_root_token()
    
    if not scan_root:
        print("❌ 未找到扫描目录")
        return
    
    start_time = time.time()
    leaf_documents = scanner.scan_space(SPACE_ID, scan_root, use_cache=USE_CACHE)
    elapsed = time.time() - start_time
    
    # 显示统计
    stats = scanner.get_statistics()
    print_statistics(leaf_documents, stats)
    
    print(f"\n⏱️ 扫描耗时: {elapsed:.2f} 秒")
    
    # 保存扫描结果
    save_scan_result(leaf_documents)
    
    # 显示文档列表
    print(f"\n📄 文档列表 (前20个):")
    for idx, doc in enumerate(leaf_documents[:20], 1):
        depth = doc.get('depth', 0)
        obj_type = doc.get('obj_type', '?')
        print(f"   {idx}. [{obj_type}][深度{depth}] {doc.get('title')[:50]}")
    if len(leaf_documents) > 20:
        print(f"   ... 还有 {len(leaf_documents)-20} 个文档")

def mode_process_only():
    """模式2：只处理（使用已有扫描结果）"""
    print("\n" + "="*60)
    print("⚙️ 模式: 只处理 (Process Only)")
    print("="*60)
    
    # 加载扫描结果
    leaf_documents = load_scan_result()
    if not leaf_documents:
        print("❌ 未找到扫描缓存，请先运行扫描模式 (python main_v6.py --mode scan)")
        return
    
    print(f"📄 加载到 {len(leaf_documents)} 个叶子文档")
    
    # 获取目标目录
    target_root = get_target_root_token()
    if not target_root:
        print("❌ 未找到目标目录")
        return
    
    # 初始化处理器
    print("\n🔧 初始化组件...")
    token = get_tenant_access_token()
    if not token:
        print("❌ 无法获取飞书token")
        return
    
    reader = FeishuDocumentReader(token)
    classifier = QwenTreeClassifier(Qwen_AI_KEY)
    creator = FeishuNodeCreator(token, SPACE_ID)
    name_checker = FolderNameChecker(FEISHU_APP_ID, FEISHU_APP_SECRET)
    node_finder = FeishuWikiNodeFinder(FEISHU_APP_ID, FEISHU_APP_SECRET)
    tag_adder = FeishuDocumentTagAdder(token)
    print("✅ 组件初始化完成")
    
    # 加载进度
    processed_tokens = load_processing_progress()
    skip_tokens = load_skip_tokens()
    print(f"📊 已处理: {len(processed_tokens)}, 已跳过: {len(skip_tokens)}")
    
    # 处理文档
    print(f"\n🔄 开始处理 {len(leaf_documents)} 个文档...")
    start_time = time.time()
    success_count = 0
    fail_count = 0
    skip_count = len(skip_tokens)
    
    for idx, doc in enumerate(leaf_documents, 1):
        doc_token = doc["node_token"]
        
        if doc_token in processed_tokens:
            continue
        if doc_token in skip_tokens:
            continue
        
        success, should_skip = process_single_document(
            doc, reader, classifier, creator,
            name_checker, node_finder, tag_adder,
            target_root, idx, len(leaf_documents)
        )
        
        if success:
            success_count += 1
            processed_tokens.add(doc_token)
        elif should_skip:
            skip_count += 1
            skip_tokens.add(doc_token)
        else:
            fail_count += 1
        
        if idx % 10 == 0:
            save_processing_progress(processed_tokens)
            save_skip_tokens(skip_tokens)
            
            elapsed = time.time() - start_time
            avg_time = elapsed / idx
            remaining = (len(leaf_documents) - idx) * avg_time
            print(f"\n📈 进度: {idx}/{len(leaf_documents)} | ✅成功: {success_count} | ❌失败: {fail_count} | ⏭️跳过: {skip_count}")
            print(f"⏱️ 预计剩余: {remaining/60:.1f} 分钟")
    
    # 最终统计
    elapsed = time.time() - start_time
    print("\n" + "="*60)
    print("🎉 处理完成！")
    print(f"✅ 成功: {success_count} | ❌ 失败: {fail_count} | ⏭️ 跳过: {skip_count}")
    print(f"⏱️ 耗时: {elapsed/60:.1f} 分钟")
    print("="*60)
    
    save_processing_progress(processed_tokens)
    save_skip_tokens(skip_tokens)

def mode_full():
    """模式3：全执行（扫描+处理）"""
    print("\n" + "="*60)
    print("🚀 模式: 全执行 (Full Execution)")
    print("="*60)
    
    # 1. 扫描
    print("\n📂 阶段1: 扫描文档")
    scanner = SimpleWikiScanner(FEISHU_APP_ID, FEISHU_APP_SECRET)
    scan_root = get_scan_root_token()
    
    if not scan_root:
        print("❌ 未找到扫描目录")
        return
    
    start_time = time.time()
    leaf_documents = scanner.scan_space(SPACE_ID, scan_root, use_cache=USE_CACHE)
    scan_elapsed = time.time() - start_time
    
    stats = scanner.get_statistics()
    print_statistics(leaf_documents, stats)
    print(f"⏱️ 扫描耗时: {scan_elapsed:.2f} 秒")
    
    if not leaf_documents:
        print("⚠️ 未找到任何文档，退出")
        return
    
    # 保存扫描结果
    save_scan_result(leaf_documents)
    
    # 2. 处理
    print("\n📂 阶段2: 处理文档")
    target_root = get_target_root_token()
    if not target_root:
        print("❌ 未找到目标目录")
        return
    
    # 初始化处理器
    token = get_tenant_access_token()
    if not token:
        print("❌ 无法获取飞书token")
        return
    
    reader = FeishuDocumentReader(token)
    classifier = QwenTreeClassifier(Qwen_AI_KEY)
    creator = FeishuNodeCreator(token, SPACE_ID)
    name_checker = FolderNameChecker(FEISHU_APP_ID, FEISHU_APP_SECRET)
    node_finder = FeishuWikiNodeFinder(FEISHU_APP_ID, FEISHU_APP_SECRET)
    tag_adder = FeishuDocumentTagAdder(token)
    
    # 加载进度
    processed_tokens = load_processing_progress()
    skip_tokens = load_skip_tokens()
    print(f"📊 已处理: {len(processed_tokens)}, 已跳过: {len(skip_tokens)}")
    
    # 处理文档
    print(f"\n🔄 开始处理 {len(leaf_documents)} 个文档...")
    process_start = time.time()
    success_count = 0
    fail_count = 0
    skip_count = len(skip_tokens)
    
    for idx, doc in enumerate(leaf_documents, 1):
        doc_token = doc["node_token"]
        
        if doc_token in processed_tokens:
            continue
        if doc_token in skip_tokens:
            continue
        
        success, should_skip = process_single_document(
            doc, reader, classifier, creator,
            name_checker, node_finder, tag_adder,
            target_root, idx, len(leaf_documents)
        )
        
        if success:
            success_count += 1
            processed_tokens.add(doc_token)
        elif should_skip:
            skip_count += 1
            skip_tokens.add(doc_token)
        else:
            fail_count += 1
        
        if idx % 10 == 0:
            save_processing_progress(processed_tokens)
            save_skip_tokens(skip_tokens)
            
            elapsed = time.time() - process_start
            avg_time = elapsed / idx
            remaining = (len(leaf_documents) - idx) * avg_time
            print(f"\n📈 进度: {idx}/{len(leaf_documents)} | ✅成功: {success_count} | ❌失败: {fail_count} | ⏭️跳过: {skip_count}")
            print(f"⏱️ 预计剩余: {remaining/60:.1f} 分钟")
    
    # 最终统计
    process_elapsed = time.time() - process_start
    total_elapsed = time.time() - start_time
    
    print("\n" + "="*60)
    print("🎉 全执行完成")
    print("="*60)
    print(f"📊 最终统计:")
    print(f"   - 扫描文档: {len(leaf_documents)}")
    print(f"   - 成功处理: {success_count}")
    print(f"   - 失败: {fail_count}")
    print(f"   - 跳过: {skip_count}")
    print(f"   - 扫描耗时: {scan_elapsed/60:.1f} 分钟")
    print(f"   - 处理耗时: {process_elapsed/60:.1f} 分钟")
    print(f"   - 总耗时: {total_elapsed/60:.1f} 分钟")
    print("="*60)
    
    save_processing_progress(processed_tokens)
    save_skip_tokens(skip_tokens)

def mode_stats():
    """模式4：查看统计"""
    print("\n" + "="*60)
    print("📊 模式: 查看统计 (Statistics)")
    print("="*60)
    
    # 尝试加载缓存
    leaf_documents = load_scan_result()
    
    if not leaf_documents:
        print("⚠️ 未找到扫描缓存，正在扫描...")
        scanner = SimpleWikiScanner(FEISHU_APP_ID, FEISHU_APP_SECRET)
        scan_root = get_scan_root_token()
        
        if not scan_root:
            print("❌ 未找到扫描目录")
            return
        
        leaf_documents = scanner.scan_space(SPACE_ID, scan_root, use_cache=USE_CACHE)
        stats = scanner.get_statistics()
        save_scan_result(leaf_documents)
    else:
        stats = None
    
    print_statistics(leaf_documents, stats)
    
    # 显示处理进度
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, "r") as f:
                progress = json.load(f)
            print(f"\n📈 处理进度:")
            print(f"   - 已处理: {progress.get('total_processed', 0)} 个")
            print(f"   - 最后更新: {progress.get('last_update', '未知')}")
        except:
            pass

def mode_interactive():
    """模式5：交互式菜单"""
    while True:
        print("\n" + "="*60)
        print("📋 飞书文档分类系统 - 交互式菜单")
        print("="*60)
        print("\n请选择功能:")
        print("  1. 只扫描 - 扫描文档并保存结果")
        print("  2. 只处理 - 使用缓存扫描结果进行处理")
        print("  3. 全执行 - 扫描并处理（完整流程）")
        print("  4. 查看统计 - 查看文档统计信息")
        print("  5. 清空缓存 - 清空所有缓存文件")
        print("  0. 退出")
        
        choice = input("\n请输入选择 (0-5): ").strip()
        
        if choice == "1":
            mode_scan_only()
        elif choice == "2":
            mode_process_only()
        elif choice == "3":
            mode_full()
        elif choice == "4":
            mode_stats()
        elif choice == "5":
            clear_cache()
        elif choice == "0":
            print("👋 再见!")
            break
        else:
            print("❌ 无效选择")

# ============================================================
# 主函数
# ============================================================

def main():
    """主函数 - 支持命令行参数"""
    parser = argparse.ArgumentParser(description='飞书文档分类系统')
    parser.add_argument('-m', '--mode', type=str, 
                        choices=['scan', 'process', 'full', 'stats', 'interactive'],
                        default='interactive', 
                        help='运行模式: scan(只扫描), process(只处理), full(全执行), stats(统计), interactive(交互式)')
    parser.add_argument('--no-cache', action='store_true', help='不使用缓存')
    parser.add_argument('--max-docs', type=int, default=None, help='最大处理文档数')
    
    args = parser.parse_args()
    
    global USE_CACHE, MAX_DOCUMENTS
    if args.no_cache:
        USE_CACHE = False
        print("⚠️ 已禁用缓存模式")
    
    if args.max_docs:
        MAX_DOCUMENTS = args.max_docs
        print(f"⚠️ 限制处理文档数: {MAX_DOCUMENTS}")
    
    # 根据参数选择模式
    mode_map = {
        'scan': mode_scan_only,
        'process': mode_process_only,
        'full': mode_full,
        'stats': mode_stats,
        'interactive': mode_interactive
    }
    
    mode_func = mode_map.get(args.mode, mode_interactive)
    mode_func()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⚠️ 用户中断")
        sys.exit(0)
    except Exception as e:
        print(f"\n❌ 程序异常: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)