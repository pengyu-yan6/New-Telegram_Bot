"""
增强版智能回调路由模块 (callback_router_enhanced.py)
集成高并发中转模块，支持50-200人并发访问
实现中央路由入口和双重识别机制，解决管理员和授权用户处理器冲突问题
"""

import os
import logging
import asyncio
from telegram import Update
from telegram.ext import ContextTypes
from dotenv import load_dotenv
from typing import Optional, Dict, Any

# 导入高并发中转模块
from high_concurrency_middleware import (
    middleware,
    get_user_groups_fast,
    verify_permission_fast,
    get_middleware_stats
)

# 加载环境变量
load_dotenv()

# 配置日志
logger = logging.getLogger(__name__)

# 获取管理员ID
AUTHOR_ID = int(os.getenv('AUTHAPP_IDCQCNY', '0'))

# 全局路由器实例
_enhanced_router_instance = None

class EnhancedCallbackRouter:
    """
    增强版智能回调路由器
    集成高并发中转模块，支持50-200人并发访问
    实现双重识别机制：用户身份识别 + 回调数据前缀识别
    扩展功能：统一图片消息路由，解决处理器冲突问题
    """
    
    def __init__(self):
        """初始化增强版路由器"""
        self._admin_handler = None  # 管理员回调处理器
        self._user_handler = None   # 授权用户回调处理器
        self._admin_photo_handler = None  # 管理员图片处理器
        self._user_photo_handler = None   # 授权用户图片处理器
        self._admin_command_handlers = {}  # 管理员命令处理器字典
        self._user_command_handlers = {}   # 授权用户命令处理器字典
        self._handlers_loaded = False  # 处理器加载状态
        self._user_states = None  # 用户状态管理
        
        # 性能统计
        self._route_stats = {
            'total_requests': 0,
            'admin_routes': 0,
            'user_routes': 0,
            'cache_hits': 0,
            'errors': 0
        }
        
        logger.info("🚀 增强版智能路由器初始化中...")
        
    def _load_handlers(self):
        """
        动态加载处理器，避免循环依赖
        使用延迟加载机制确保模块加载顺序无关
        """
        if self._handlers_loaded:
            return
            
        try:
            # 动态导入管理员处理器（主程序）
            from image_sender import handle_callback_query as admin_callback_handler
            from image_sender import handle_photo_upload as admin_photo_handler
            from image_sender import handle_upload_done as admin_upload_done
            from image_sender import handle_upload_cancel as admin_upload_cancel
            from image_sender import user_states
            self._admin_handler = admin_callback_handler
            self._admin_photo_handler = admin_photo_handler
            self._admin_command_handlers = {
                'done': admin_upload_done,
                'cancel': admin_upload_cancel
            }
            self._user_states = user_states
            logger.info("✅ 管理员处理器加载成功")
            
            # 动态导入授权用户处理器
            from ADTZ_user_image import handle_user_callback_query as user_callback_handler
            from ADTZ_user_image import handle_user_photo_upload as user_photo_handler
            from ADTZ_user_image import handle_user_upload_done as user_upload_done
            from ADTZ_user_image import handle_user_upload_cancel as user_upload_cancel
            self._user_handler = user_callback_handler
            self._user_photo_handler = user_photo_handler
            self._user_command_handlers = {
                'done': user_upload_done,
                'cancel': user_upload_cancel
            }
            logger.info("✅ 授权用户处理器加载成功")
            
            self._handlers_loaded = True
            logger.info("🚀 增强版智能路由器初始化完成")
            
        except ImportError as e:
            logger.error(f"❌ 处理器加载失败: {e}")
            raise
    
    def _is_admin_user(self, user_id: int) -> bool:
        """
        检查用户是否为管理员
        Args:
            user_id: 用户ID
        Returns:
            bool: 是否为管理员
        """
        return user_id == AUTHOR_ID
    
    def _is_user_callback(self, callback_data: str) -> bool:
        """
        检查回调数据是否为授权用户专用
        Args:
            callback_data: 回调数据
        Returns:
            bool: 是否为用户回调
        """
        return callback_data.startswith('user_')
    
    async def _get_route_decision_async(self, user_id: int, callback_data: str) -> str:
        """
        异步智能路由决策算法（增强版）
        集成高并发中转模块进行权限验证
        优先级：管理员身份 > 回调数据前缀识别 > 权限缓存验证
        
        Args:
            user_id: 用户ID
            callback_data: 回调数据
        Returns:
            str: 路由决策结果 ('admin' 或 'user')
        """
        try:
            # 1. 管理员身份检查（最高优先级）
            if self._is_admin_user(user_id):
                logger.debug(f"管理员用户 {user_id} 路由到管理员处理器")
                self._route_stats['admin_routes'] += 1
                return 'admin'
            
            # 2. 回调数据前缀检查
            if self._is_user_callback(callback_data):
                logger.debug(f"用户回调 {callback_data} 路由到用户处理器")
                self._route_stats['user_routes'] += 1
                return 'user'
            
            # 3. 使用高并发中转模块进行权限验证
            # 检查用户是否有任何可访问的群组
            user_groups = await get_user_groups_fast(user_id)
            if user_groups:
                logger.debug(f"用户 {user_id} 有 {len(user_groups)} 个可访问群组，路由到用户处理器")
                self._route_stats['user_routes'] += 1
                self._route_stats['cache_hits'] += 1
                return 'user'
            
            # 4. 默认路由到管理员处理器（兼容性考虑）
            logger.debug(f"用户 {user_id} 无特殊权限，默认路由到管理员处理器")
            self._route_stats['admin_routes'] += 1
            return 'admin'
            
        except Exception as e:
            logger.error(f"路由决策失败: {e}")
            self._route_stats['errors'] += 1
            # 出错时默认路由到管理员处理器
            return 'admin'
    
    def _get_route_decision(self, user_id: int, callback_data: str) -> str:
        """
        同步版本的路由决策（向后兼容）
        Args:
            user_id: 用户ID
            callback_data: 回调数据
        Returns:
            str: 路由决策结果 ('admin' 或 'user')
        """
        # 简化版决策逻辑，用于同步调用
        if self._is_admin_user(user_id):
            return 'admin'
        elif self._is_user_callback(callback_data):
            return 'user'
        else:
            return 'admin'  # 默认路由
    
    async def route_callback_async(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        异步回调路由处理（增强版）
        集成高并发中转模块，支持高性能权限验证
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 更新统计信息
        self._route_stats['total_requests'] += 1
        
        # 确保处理器已加载
        self._load_handlers()
        
        # 获取回调查询
        query = update.callback_query
        if not query:
            logger.warning("收到空的回调查询")
            return
        
        # 获取用户信息
        user = query.from_user
        if not user:
            logger.warning("无法获取用户信息")
            await query.answer("❌ 无法识别用户身份")
            return
        
        user_id = user.id
        callback_data = query.data or ""
        
        logger.info(f"📨 收到回调查询 - 用户: {user_id}, 数据: {callback_data}")
        
        try:
            # 使用异步路由决策
            route_decision = await self._get_route_decision_async(user_id, callback_data)
            
            # 根据路由决策分发请求
            if route_decision == 'admin':
                if self._admin_handler:
                    logger.debug(f"🔀 路由到管理员处理器: 用户 {user_id}")
                    await self._admin_handler(update, context)
                else:
                    logger.error("❌ 管理员处理器未加载")
                    await query.answer("❌ 系统错误：管理员处理器未加载")
            
            elif route_decision == 'user':
                if self._user_handler:
                    logger.debug(f"🔀 路由到用户处理器: 用户 {user_id}")
                    await self._user_handler(update, context)
                else:
                    logger.error("❌ 用户处理器未加载")
                    await query.answer("❌ 系统错误：用户处理器未加载")
            
            else:
                logger.error(f"❌ 未知的路由决策: {route_decision}")
                await query.answer("❌ 系统错误：路由决策失败")
        
        except Exception as e:
            logger.error(f"❌ 回调路由处理失败: {e}")
            self._route_stats['errors'] += 1
            try:
                await query.answer("❌ 系统繁忙，请稍后重试")
            except Exception:
                pass  # 避免二次异常
    
    async def route_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        回调路由处理（兼容原有接口）
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 调用异步版本
        await self.route_callback_async(update, context)
    
    async def route_photo_async(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        异步图片路由处理（增强版）
        集成高并发中转模块，支持高性能权限验证
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 更新统计信息
        self._route_stats['total_requests'] += 1
        
        # 确保处理器已加载
        self._load_handlers()
        
        # 获取消息和用户信息
        message = update.message
        if not message or not message.from_user:
            logger.warning("无法获取消息或用户信息")
            return
        
        user_id = message.from_user.id
        logger.info(f"📷 收到图片消息 - 用户: {user_id}")
        
        try:
            # 检查用户状态以确定路由
            user_state = {}
            if self._user_states:
                user_state = self._user_states.get(user_id, {})
            
            # 根据用户状态和身份进行路由决策
            if self._is_admin_user(user_id):
                # 管理员用户
                if self._admin_photo_handler:
                    logger.debug(f"🔀 图片路由到管理员处理器: 用户 {user_id}")
                    await self._admin_photo_handler(update, context)
                    self._route_stats['admin_routes'] += 1
                else:
                    logger.error("❌ 管理员图片处理器未加载")
            
            elif user_state.get('action') == 'user_uploading':
                # 授权用户上传状态
                if self._user_photo_handler:
                    logger.debug(f"🔀 图片路由到用户处理器: 用户 {user_id}")
                    await self._user_photo_handler(update, context)
                    self._route_stats['user_routes'] += 1
                else:
                    logger.error("❌ 用户图片处理器未加载")
            
            else:
                # 使用高并发中转模块检查用户权限
                user_groups = await get_user_groups_fast(user_id)
                if user_groups:
                    # 有权限的用户，但不在上传状态
                    if self._user_photo_handler:
                        logger.debug(f"🔀 图片路由到用户处理器（权限验证）: 用户 {user_id}")
                        await self._user_photo_handler(update, context)
                        self._route_stats['user_routes'] += 1
                        self._route_stats['cache_hits'] += 1
                    else:
                        logger.error("❌ 用户图片处理器未加载")
                else:
                    # 默认路由到管理员处理器
                    if self._admin_photo_handler:
                        logger.debug(f"🔀 图片默认路由到管理员处理器: 用户 {user_id}")
                        await self._admin_photo_handler(update, context)
                        self._route_stats['admin_routes'] += 1
                    else:
                        logger.error("❌ 管理员图片处理器未加载")
        
        except Exception as e:
            logger.error(f"❌ 图片路由处理失败: {e}")
            self._route_stats['errors'] += 1
    
    async def route_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        图片路由处理（兼容原有接口）
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 调用异步版本
        await self.route_photo_async(update, context)
    
    async def route_command_async(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        异步命令路由处理（增强版）
        集成高并发中转模块，支持高性能权限验证
        专门处理/done和/cancel等命令的智能路由
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 更新统计信息
        self._route_stats['total_requests'] += 1
        
        # 确保处理器已加载
        self._load_handlers()
        
        # 获取消息和用户信息
        message = update.message
        if not message or not message.from_user:
            logger.warning("无法获取消息或用户信息")
            return
        
        user_id = message.from_user.id
        command_text = message.text or ""
        
        # 提取命令名称（去掉/前缀）
        command = command_text.lstrip('/').split()[0] if command_text.startswith('/') else ""
        
        logger.info(f"🎯 收到命令消息 - 用户: {user_id}, 命令: /{command}")
        
        try:
            # 检查是否为支持的命令
            if command not in ['done', 'cancel']:
                logger.debug(f"不支持的命令: /{command}")
                return
            
            # 检查用户状态以确定路由
            user_state = {}
            if self._user_states:
                user_state = self._user_states.get(user_id, {})
            
            # 根据用户状态和身份进行路由决策
            if self._is_admin_user(user_id):
                # 管理员用户
                if command in self._admin_command_handlers:
                    handler = self._admin_command_handlers[command]
                    logger.debug(f"🔀 命令路由到管理员处理器: 用户 {user_id}, 命令 /{command}")
                    await handler(update, context)
                    self._route_stats['admin_routes'] += 1
                else:
                    logger.error(f"❌ 管理员命令处理器未找到: /{command}")
            
            elif user_state.get('action') == 'user_uploading':
                # 授权用户上传状态
                if command in self._user_command_handlers:
                    handler = self._user_command_handlers[command]
                    logger.debug(f"🔀 命令路由到用户处理器: 用户 {user_id}, 命令 /{command}")
                    await handler(update, context)
                    self._route_stats['user_routes'] += 1
                else:
                    logger.error(f"❌ 用户命令处理器未找到: /{command}")
            
            else:
                # 使用高并发中转模块检查用户权限
                user_groups = await get_user_groups_fast(user_id)
                if user_groups:
                    # 有权限的用户
                    if command in self._user_command_handlers:
                        handler = self._user_command_handlers[command]
                        logger.debug(f"🔀 命令路由到用户处理器（权限验证）: 用户 {user_id}, 命令 /{command}")
                        await handler(update, context)
                        self._route_stats['user_routes'] += 1
                        self._route_stats['cache_hits'] += 1
                    else:
                        logger.error(f"❌ 用户命令处理器未找到: /{command}")
                else:
                    # 默认路由到管理员处理器
                    if command in self._admin_command_handlers:
                        handler = self._admin_command_handlers[command]
                        logger.debug(f"🔀 命令默认路由到管理员处理器: 用户 {user_id}, 命令 /{command}")
                        await handler(update, context)
                        self._route_stats['admin_routes'] += 1
                    else:
                        logger.error(f"❌ 管理员命令处理器未找到: /{command}")
        
        except Exception as e:
            logger.error(f"❌ 命令路由处理失败: {e}")
            self._route_stats['errors'] += 1
    
    async def route_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """
        命令路由处理（兼容原有接口）
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        # 调用异步版本
        await self.route_command_async(update, context)
    
    def get_router_stats(self) -> Dict[str, Any]:
        """
        获取路由器统计信息
        
        Returns:
            Dict[str, Any]: 统计信息
        """
        # 合并路由器统计和中转模块统计
        middleware_stats = get_middleware_stats()
        
        return {
            'router_stats': self._route_stats,
            'middleware_stats': middleware_stats,
            'handlers_loaded': self._handlers_loaded
        }
    
    def get_stats(self) -> Dict[str, Any]:
        """
        获取统计信息（get_router_stats的别名，用于兼容性）
        
        Returns:
            Dict[str, Any]: 统计信息
        """
        return self.get_router_stats()
    
    async def health_check(self) -> Dict[str, Any]:
        """
        系统健康检查
        
        Returns:
            Dict[str, Any]: 健康状态信息
        """
        try:
            # 检查处理器加载状态
            self._load_handlers()
            
            # 检查中转模块状态
            middleware_stats = get_middleware_stats()
            
            # 计算成功率
            total_requests = self._route_stats['total_requests']
            error_rate = self._route_stats['errors'] / total_requests if total_requests > 0 else 0
            
            health_status = {
                'status': 'healthy' if error_rate < 0.05 else 'degraded',  # 错误率低于5%为健康
                'handlers_loaded': self._handlers_loaded,
                'error_rate': error_rate,
                'total_requests': total_requests,
                'middleware_healthy': middleware_stats.get('memory_stats', {}).get('percent', 0) < 80
            }
            
            return health_status
        
        except Exception as e:
            logger.error(f"健康检查失败: {e}")
            return {
                'status': 'unhealthy',
                'error': str(e)
            }

# 创建全局增强版路由器实例
def get_enhanced_router() -> EnhancedCallbackRouter:
    """获取全局增强版路由器实例"""
    global _enhanced_router_instance
    if _enhanced_router_instance is None:
        _enhanced_router_instance = EnhancedCallbackRouter()
    return _enhanced_router_instance

# 导出主要接口函数
async def handle_smart_callback_query_enhanced(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    增强版智能回调查询处理入口
    集成高并发中转模块，支持50-200人并发访问
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
    """
    router = get_enhanced_router()
    await router.route_callback_async(update, context)

async def handle_smart_photo_upload_enhanced(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    增强版智能图片上传处理入口
    集成高并发中转模块，支持50-200人并发访问
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
    """
    router = get_enhanced_router()
    await router.route_photo_async(update, context)

async def handle_smart_command_enhanced(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    增强版智能命令处理入口
    集成高并发中转模块，支持50-200人并发访问
    专门处理/done和/cancel等命令的智能路由
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
    """
    router = get_enhanced_router()
    await router.route_command_async(update, context)

def register_enhanced_smart_router(application) -> None:
    """
    注册增强版智能路由器到Telegram应用
    
    Args:
        application: Telegram应用实例
    """
    from telegram.ext import CallbackQueryHandler, MessageHandler, CommandHandler, filters
    
    # 注册回调查询处理器
    application.add_handler(CallbackQueryHandler(handle_smart_callback_query_enhanced))
    logger.info("✅ 增强版智能回调路由器已注册")
    
    # 注册图片消息处理器
    application.add_handler(MessageHandler(filters.PHOTO, handle_smart_photo_upload_enhanced))
    logger.info("✅ 增强版智能图片路由器已注册")
    
    # 注册命令处理器（/done和/cancel）
    application.add_handler(CommandHandler("done", handle_smart_command_enhanced))
    application.add_handler(CommandHandler("cancel", handle_smart_command_enhanced))
    logger.info("✅ 增强版智能命令路由器已注册（/done, /cancel）")

def get_enhanced_router_stats() -> Dict[str, Any]:
    """
    获取增强版路由器统计信息
    
    Returns:
        Dict[str, Any]: 统计信息
    """
    router = get_enhanced_router()
    return router.get_router_stats()

async def enhanced_router_health_check() -> Dict[str, Any]:
    """
    增强版路由器健康检查
    
    Returns:
        Dict[str, Any]: 健康状态信息
    """
    router = get_enhanced_router()
    return await router.health_check()

def register_smart_router(application) -> None:
    """
    注册增强版智能路由器到Telegram应用
    
    Args:
        application: Telegram应用实例
    """
    logger.info("🔧 注册增强版智能回调路由器...")
    
    # 获取路由器实例
    router = get_enhanced_router()
    
    # 注册回调查询处理器
    from telegram.ext import CallbackQueryHandler, CommandHandler
    application.add_handler(CallbackQueryHandler(router.route_callback))
    logger.info("✅ 增强版回调查询处理器已注册")
    
    # 注册图片消息处理器
    from telegram.ext import MessageHandler, filters
    application.add_handler(MessageHandler(filters.PHOTO, router.route_photo))
    logger.info("✅ 增强版图片消息处理器已注册")
    
    # 注册命令处理器（/done和/cancel）
    application.add_handler(CommandHandler("done", router.route_command))
    application.add_handler(CommandHandler("cancel", router.route_command))
    logger.info("✅ 增强版命令处理器已注册（/done, /cancel）")
    
    logger.info("🚀 增强版智能路由器注册完成")

def register_smart_photo_router(application) -> None:
    """
    注册增强版智能图片路由器到Telegram应用
    （为了兼容性保留此函数，实际功能已整合到register_smart_router中）
    
    Args:
        application: Telegram应用实例
    """
    logger.info("📸 增强版智能图片路由器已整合到主路由器中")
    # 此函数保留为兼容性接口，实际功能在register_smart_router中已实现

if __name__ == "__main__":
    # 测试代码
    async def test_enhanced_router():
        print("测试增强版智能路由器...")
        
        # 获取路由器实例
        router = get_enhanced_router()
        
        # 获取统计信息
        stats = router.get_router_stats()
        print(f"路由器统计: {stats}")
        
        # 健康检查
        health = await router.health_check()
        print(f"健康状态: {health}")
    
    # 运行测试
    asyncio.run(test_enhanced_router())