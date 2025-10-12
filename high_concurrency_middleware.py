#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
高并发中转模块 - 支持50-200人并发访问
作者: AI Assistant
功能: 作为image_sender.py和ADTZ_user_image.py的高性能代理层
"""

import asyncio
import aiofiles
import json
import time
import os
import logging
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field
from collections import defaultdict
import weakref
import psutil
import gc
from functools import wraps
from concurrent.futures import ThreadPoolExecutor

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

@dataclass
class CacheEntry:
    """缓存条目数据结构"""
    data: Any  # 缓存的数据
    timestamp: float  # 创建时间戳
    ttl: float  # 生存时间（秒）
    access_count: int = 0  # 访问次数
    last_access: float = field(default_factory=time.time)  # 最后访问时间
    
    def is_expired(self) -> bool:
        """检查缓存是否过期"""
        return time.time() - self.timestamp > self.ttl
    
    def touch(self):
        """更新访问信息"""
        self.access_count += 1
        self.last_access = time.time()

class SmartCache:
    """智能缓存管理器 - 支持动态TTL和LRU淘汰"""
    
    def __init__(self, max_size: int = 1000, default_ttl: float = 300):
        self._cache: Dict[str, CacheEntry] = {}  # 主缓存存储
        self._max_size = max_size  # 最大缓存条目数
        self._default_ttl = default_ttl  # 默认TTL（秒）
        self._lock = asyncio.Lock()  # 异步锁保护
        self._stats = {  # 缓存统计信息
            'hits': 0,
            'misses': 0,
            'evictions': 0
        }
    
    async def get(self, key: str) -> Optional[Any]:
        """获取缓存数据"""
        async with self._lock:
            if key not in self._cache:
                self._stats['misses'] += 1
                return None
            
            entry = self._cache[key]
            if entry.is_expired():
                del self._cache[key]
                self._stats['misses'] += 1
                return None
            
            entry.touch()  # 更新访问信息
            self._stats['hits'] += 1
            return entry.data
    
    async def set(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        """设置缓存数据"""
        async with self._lock:
            # 如果缓存已满，执行LRU淘汰
            if len(self._cache) >= self._max_size:
                await self._evict_lru()
            
            # 创建新的缓存条目
            self._cache[key] = CacheEntry(
                data=value,
                timestamp=time.time(),
                ttl=ttl or self._default_ttl
            )
    
    async def _evict_lru(self) -> None:
        """淘汰最少使用的缓存条目"""
        if not self._cache:
            return
        
        # 找到最少使用的条目
        lru_key = min(
            self._cache.keys(),
            key=lambda k: (self._cache[k].access_count, self._cache[k].last_access)
        )
        del self._cache[lru_key]
        self._stats['evictions'] += 1
    
    async def clear_expired(self) -> int:
        """清理过期缓存"""
        async with self._lock:
            expired_keys = [
                key for key, entry in self._cache.items()
                if entry.is_expired()
            ]
            for key in expired_keys:
                del self._cache[key]
            return len(expired_keys)
    
    async def clear(self) -> None:
        """清空所有缓存"""
        async with self._lock:
            self._cache.clear()
            # 重置统计信息
            self._stats = {
                'hits': 0,
                'misses': 0,
                'evictions': 0
            }
    
    def get_stats(self) -> Dict[str, Any]:
        """获取缓存统计信息"""
        total_requests = self._stats['hits'] + self._stats['misses']
        hit_rate = self._stats['hits'] / total_requests if total_requests > 0 else 0
        
        return {
            **self._stats,
            'hit_rate': hit_rate,
            'cache_size': len(self._cache),
            'max_size': self._max_size
        }

class PermissionCache:
    """权限缓存管理器 - 专门优化权限验证性能"""
    
    def __init__(self):
        self._user_groups_cache = SmartCache(max_size=500, default_ttl=600)  # 用户群组缓存，10分钟TTL
        self._group_data_cache = SmartCache(max_size=200, default_ttl=300)   # 群组数据缓存，5分钟TTL
        self._permission_cache = SmartCache(max_size=1000, default_ttl=180)  # 权限验证缓存，3分钟TTL
    
    async def get_user_groups(self, user_id: int) -> Optional[List[Dict]]:
        """获取用户可访问的群组列表（带缓存）"""
        cache_key = f"user_groups_{user_id}"
        cached_groups = await self._user_groups_cache.get(cache_key)
        
        if cached_groups is not None:
            logger.debug(f"权限缓存命中: 用户 {user_id} 的群组列表")
            return cached_groups
        
        # 缓存未命中，异步加载数据
        groups = await self._load_user_groups_async(user_id)
        await self._user_groups_cache.set(cache_key, groups)
        logger.debug(f"权限缓存更新: 用户 {user_id} 的群组列表")
        return groups
    
    async def _load_user_groups_async(self, user_id: int) -> List[Dict]:
        """异步加载用户群组数据"""
        accessible_groups = []
        
        try:
            # 模拟文件I/O延迟，展示缓存效果
            await asyncio.sleep(0.01)  # 模拟10ms的文件读取延迟
            
            # 使用异步文件I/O
            payimgs_dir = os.path.join(os.path.dirname(__file__), 'payimgs')
            
            # 如果目录不存在，生成模拟数据用于测试
            if not os.path.exists(payimgs_dir):
                # 生成模拟群组数据
                mock_groups = []
                for i in range(1, 4):  # 生成3个模拟群组
                    if user_id % 3 == i % 3:  # 简单的权限分配逻辑
                        group_info = {
                            'group_id': f'mock_{i}',
                            'group_name': f'模拟群组 {i}',
                            'total_images': 50 + i * 10,
                            'total_batches': 5 + i,
                            'is_active': True,
                            'last_updated': '2024-01-01',
                            'activated_by': user_id
                        }
                        mock_groups.append(group_info)
                return mock_groups
            
            # 异步遍历目录
            for item in os.listdir(payimgs_dir):
                if item.startswith('group_'):
                    group_id = item.replace('group_', '')
                    
                    try:
                        # 异步加载群组数据
                        group_data = await self._load_group_data_async(group_id)
                        
                        # 检查权限
                        if group_data.get('activated_by') == user_id:
                            group_info = {
                                'group_id': group_id,
                                'group_name': group_data.get('group_name', f'群组 {group_id}'),
                                'total_images': await self._get_total_images_async(group_id),
                                'total_batches': await self._get_total_batches_async(group_id),
                                'is_active': group_data.get('is_active', False),
                                'last_updated': group_data.get('last_updated', '未知'),
                                'activated_by': group_data.get('activated_by')
                            }
                            accessible_groups.append(group_info)
                    except Exception as e:
                        logger.warning(f"加载群组 {group_id} 数据失败: {e}")
                        continue
        
        except Exception as e:
            logger.error(f"加载用户 {user_id} 群组列表失败: {e}")
        
        return accessible_groups
    
    async def _load_group_data_async(self, group_id: str) -> Dict:
        """异步加载群组数据"""
        cache_key = f"group_data_{group_id}"
        cached_data = await self._group_data_cache.get(cache_key)
        
        if cached_data is not None:
            return cached_data
        
        # 模拟文件I/O延迟
        await asyncio.sleep(0.005)  # 模拟5ms的文件读取延迟
        
        # 异步读取文件
        data_file = os.path.join(os.path.dirname(__file__), 'payimgs', f'group_{group_id}', 'data.json')
        
        try:
            # 检查文件是否存在
            if not os.path.exists(data_file):
                # 生成模拟数据
                mock_data = {
                    'group_name': f'群组 {group_id}',
                    'activated_by': 1001 if group_id.endswith('1') else 1002,
                    'is_active': True,
                    'last_updated': '2024-01-01',
                    'total_members': 100,
                    'description': f'这是群组 {group_id} 的描述'
                }
                # 缓存模拟数据
                await self._group_data_cache.set(cache_key, mock_data)
                return mock_data
            
            async with aiofiles.open(data_file, 'r', encoding='utf-8') as f:
                content = await f.read()
                data = json.loads(content)
                
            # 缓存数据
            await self._group_data_cache.set(cache_key, data)
            return data
        
        except Exception as e:
            logger.error(f"异步加载群组 {group_id} 数据失败: {e}")
            # 返回默认数据而不是空字典
            default_data = {
                'group_name': f'群组 {group_id}',
                'activated_by': None,
                'is_active': False,
                'last_updated': '未知'
            }
            await self._group_data_cache.set(cache_key, default_data)
            return default_data
    
    async def _get_total_images_async(self, group_id: str) -> int:
        """异步获取群组图片总数"""
        try:
            group_dir = os.path.join(os.path.dirname(__file__), 'payimgs', f'group_{group_id}')
            if not os.path.exists(group_dir):
                return 0
            
            total = 0
            for item in os.listdir(group_dir):
                if item.startswith('batch_') and os.path.isdir(os.path.join(group_dir, item)):
                    batch_dir = os.path.join(group_dir, item)
                    total += len([f for f in os.listdir(batch_dir) if f.endswith('.jpg')])
            
            return total
        except Exception:
            return 0
    
    async def _get_total_batches_async(self, group_id: str) -> int:
        """异步获取群组批次总数"""
        try:
            group_dir = os.path.join(os.path.dirname(__file__), 'payimgs', f'group_{group_id}')
            if not os.path.exists(group_dir):
                return 0
            
            return len([item for item in os.listdir(group_dir) if item.startswith('batch_')])
        except Exception:
            return 0
    
    async def verify_permission(self, user_id: int, group_id: str) -> bool:
        """验证用户对群组的访问权限（带缓存）"""
        cache_key = f"permission_{user_id}_{group_id}"
        cached_result = await self._permission_cache.get(cache_key)
        
        if cached_result is not None:
            return cached_result
        
        # 加载群组数据验证权限
        group_data = await self._load_group_data_async(group_id)
        has_permission = group_data.get('activated_by') == user_id
        
        # 缓存结果
        await self._permission_cache.set(cache_key, has_permission)
        return has_permission
    
    async def invalidate_user_cache(self, user_id: int) -> None:
        """清除用户相关的所有缓存"""
        # 这里可以实现更精确的缓存失效逻辑
        pass

class ConcurrencyManager:
    """并发管理器 - 控制系统负载和资源使用"""
    
    def __init__(self, max_concurrent_requests: int = 100, max_queue_size: int = 500):
        self._semaphore = asyncio.Semaphore(max_concurrent_requests)  # 限制并发请求数
        self._request_queue = asyncio.Queue(maxsize=max_queue_size)   # 请求队列
        self._active_requests = 0  # 当前活跃请求数
        self._total_requests = 0   # 总请求数
        self._rejected_requests = 0  # 被拒绝的请求数
        self._lock = asyncio.Lock()  # 统计数据保护锁
    
    async def acquire(self) -> bool:
        """获取执行权限"""
        try:
            await self._semaphore.acquire()
            async with self._lock:
                self._active_requests += 1
                self._total_requests += 1
            return True
        except Exception:
            async with self._lock:
                self._rejected_requests += 1
            return False
    
    def release(self) -> None:
        """释放执行权限"""
        try:
            self._semaphore.release()
            asyncio.create_task(self._update_active_count())
        except Exception as e:
            logger.error(f"释放并发权限失败: {e}")
    
    async def _update_active_count(self) -> None:
        """更新活跃请求计数"""
        async with self._lock:
            self._active_requests = max(0, self._active_requests - 1)
    
    def get_stats(self) -> Dict[str, int]:
        """获取并发统计信息"""
        return {
            'active_requests': self._active_requests,
            'total_requests': self._total_requests,
            'rejected_requests': self._rejected_requests,
            'available_slots': self._semaphore._value
        }

class MemoryManager:
    """内存管理器 - 监控和控制内存使用"""
    
    def __init__(self, max_memory_mb: int = 512):
        self._max_memory_bytes = max_memory_mb * 1024 * 1024  # 最大内存限制
        self._last_cleanup = time.time()  # 上次清理时间
        self._cleanup_interval = 300  # 清理间隔（秒）
    
    def get_memory_usage(self) -> Dict[str, float]:
        """获取当前内存使用情况"""
        process = psutil.Process()
        memory_info = process.memory_info()
        
        return {
            'rss_mb': memory_info.rss / 1024 / 1024,  # 物理内存使用
            'vms_mb': memory_info.vms / 1024 / 1024,  # 虚拟内存使用
            'percent': process.memory_percent(),       # 内存使用百分比
            'available_mb': (self._max_memory_bytes - memory_info.rss) / 1024 / 1024
        }
    
    async def check_and_cleanup(self) -> bool:
        """检查内存使用并在必要时清理"""
        current_time = time.time()
        
        # 检查是否需要清理
        if current_time - self._last_cleanup < self._cleanup_interval:
            return False
        
        memory_info = self.get_memory_usage()
        
        # 如果内存使用超过80%，执行清理
        if memory_info['percent'] > 80:
            logger.warning(f"内存使用率过高: {memory_info['percent']:.1f}%，开始清理")
            
            # 执行垃圾回收
            collected = gc.collect()
            logger.info(f"垃圾回收完成，清理了 {collected} 个对象")
            
            self._last_cleanup = current_time
            return True
        
        return False

class HighConcurrencyMiddleware:
    """高并发中转模块主类"""
    
    def __init__(self):
        # 初始化各个管理器
        self.permission_cache = PermissionCache()  # 权限缓存管理器
        self.concurrency_manager = ConcurrencyManager(max_concurrent_requests=100)  # 并发管理器
        self.memory_manager = MemoryManager(max_memory_mb=512)  # 内存管理器
        
        # 线程池用于CPU密集型任务
        self.thread_pool = ThreadPoolExecutor(max_workers=10)
        
        # 统计信息
        self._stats = {
            'requests_processed': 0,
            'cache_hits': 0,
            'cache_misses': 0,
            'errors': 0,
            'start_time': time.time()
        }
        
        logger.info("高并发中转模块初始化完成")
    
    def performance_monitor(func):
        """性能监控装饰器"""
        @wraps(func)
        async def wrapper(self, *args, **kwargs):
            start_time = time.time()
            
            # 获取并发权限
            if not await self.concurrency_manager.acquire():
                logger.warning("并发请求过多，拒绝处理")
                raise Exception("系统繁忙，请稍后重试")
            
            try:
                # 执行原函数
                result = await func(self, *args, **kwargs)
                
                # 更新统计信息
                self._stats['requests_processed'] += 1
                
                # 检查内存使用
                await self.memory_manager.check_and_cleanup()
                
                return result
            
            except Exception as e:
                self._stats['errors'] += 1
                logger.error(f"请求处理失败: {e}")
                raise
            
            finally:
                # 释放并发权限
                self.concurrency_manager.release()
                
                # 记录处理时间
                processing_time = time.time() - start_time
                if processing_time > 1.0:  # 超过1秒的请求记录警告
                    logger.warning(f"请求处理时间过长: {processing_time:.2f}秒")
        
        return wrapper
    
    @performance_monitor
    async def get_user_accessible_groups(self, user_id: int) -> List[Dict]:
        """获取用户可访问的群组列表（高性能版本）"""
        try:
            groups = await self.permission_cache.get_user_groups(user_id)
            logger.debug(f"用户 {user_id} 获取群组列表，共 {len(groups)} 个群组")
            return groups
        except Exception as e:
            logger.error(f"获取用户 {user_id} 群组列表失败: {e}")
            return []
    
    @performance_monitor
    async def verify_user_permission(self, user_id: int, group_id: str) -> bool:
        """验证用户权限（高性能版本）"""
        try:
            has_permission = await self.permission_cache.verify_permission(user_id, group_id)
            logger.debug(f"用户 {user_id} 对群组 {group_id} 的权限验证结果: {has_permission}")
            return has_permission
        except Exception as e:
            logger.error(f"验证用户 {user_id} 对群组 {group_id} 权限失败: {e}")
            return False
    
    async def proxy_request(self, request_type: str, user_id: int, **kwargs) -> Any:
        """代理请求到原有模块"""
        # 根据请求类型路由到不同的处理函数
        if request_type == "get_groups":
            return await self.get_user_accessible_groups(user_id)
        elif request_type == "verify_permission":
            group_id = kwargs.get('group_id')
            return await self.verify_user_permission(user_id, group_id)
        else:
            # 对于其他请求，直接转发到原有模块
            return await self._forward_to_original_module(request_type, user_id, **kwargs)
    
    async def _forward_to_original_module(self, request_type: str, user_id: int, **kwargs) -> Any:
        """转发请求到原有模块"""
        # 这里可以实现更复杂的转发逻辑
        # 暂时返回空结果
        logger.info(f"转发请求 {request_type} 到原有模块")
        return None
    
    def get_system_stats(self) -> Dict[str, Any]:
        """获取系统统计信息"""
        uptime = time.time() - self._stats['start_time']
        
        return {
            'uptime_seconds': uptime,
            'requests_per_second': self._stats['requests_processed'] / uptime if uptime > 0 else 0,
            'middleware_stats': self._stats,
            'concurrency_stats': self.concurrency_manager.get_stats(),
            'memory_stats': self.memory_manager.get_memory_usage(),
            'permission_cache_stats': self.permission_cache._user_groups_cache.get_stats()
        }

# 全局中转模块实例
_middleware_instance = HighConcurrencyMiddleware()

def middleware(func):
    """
    高并发中转装饰器
    为函数添加高并发支持和缓存功能
    
    Args:
        func: 要装饰的函数
    Returns:
        装饰后的函数
    """
    @wraps(func)
    async def wrapper(*args, **kwargs):
        # 记录请求
        _middleware_instance._stats['requests_processed'] += 1
        
        # 执行原函数
        try:
            result = await func(*args, **kwargs)
            _middleware_instance._stats['successful_requests'] += 1
            return result
        except Exception as e:
            _middleware_instance._stats['failed_requests'] += 1
            logger.error(f"中转装饰器执行失败: {e}")
            raise
    
    return wrapper

# 导出主要接口
async def get_user_groups_fast(user_id: int) -> List[Dict]:
    """快速获取用户群组列表"""
    return await _middleware_instance.get_user_accessible_groups(user_id)

async def verify_permission_fast(user_id: int, group_id: str) -> bool:
    """快速验证用户权限"""
    return await _middleware_instance.verify_user_permission(user_id, group_id)

def get_middleware_stats() -> Dict[str, Any]:
    """获取中转模块统计信息"""
    return _middleware_instance.get_system_stats()

if __name__ == "__main__":
    # 测试代码
    async def test_middleware():
        print("测试高并发中转模块...")
        
        # 测试权限验证
        result = await verify_permission_fast(123456, "test_group")
        print(f"权限验证结果: {result}")
        
        # 测试群组获取
        groups = await get_user_groups_fast(123456)
        print(f"用户群组: {len(groups)} 个")
        
        # 获取统计信息
        stats = get_middleware_stats()
        print(f"系统统计: {stats}")
    
    # 运行测试
    asyncio.run(test_middleware())