"""
智能回调路由模块 (callback_router.py)
实现中央路由入口和双重识别机制，解决管理员和授权用户处理器冲突问题
"""

import os
import logging
from telegram import Update
from telegram.ext import ContextTypes
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

# 配置日志
logger = logging.getLogger(__name__)

# 获取管理员ID
AUTHOR_ID = int(os.getenv('authapp_idcqcny', '0'))

# 全局路由器实例
_router_instance = None

class CallbackRouter:
    """
    智能回调路由器
    实现双重识别机制：用户身份识别 + 回调数据前缀识别
    扩展功能：统一图片消息路由，解决处理器冲突问题
    """
    
    def __init__(self):
        """初始化路由器"""
        self._admin_handler = None  # 管理员回调处理器
        self._user_handler = None   # 授权用户回调处理器
        self._admin_photo_handler = None  # 管理员图片处理器
        self._user_photo_handler = None   # 授权用户图片处理器
        self._handlers_loaded = False  # 处理器加载状态
        self._user_states = None  # 用户状态管理
        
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
            from image_sender import user_states
            self._admin_handler = admin_callback_handler
            self._admin_photo_handler = admin_photo_handler
            self._user_states = user_states
            logger.info("✅ 管理员处理器加载成功")
            
            # 动态导入授权用户处理器
            from ADTZ_user_image import handle_user_callback_query as user_callback_handler
            from ADTZ_user_image import handle_user_photo_upload as user_photo_handler
            self._user_handler = user_callback_handler
            self._user_photo_handler = user_photo_handler
            logger.info("✅ 授权用户处理器加载成功")
            
            self._handlers_loaded = True
            logger.info("🚀 智能路由器初始化完成")
            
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
    
    def _get_route_decision(self, user_id: int, callback_data: str) -> str:
        """
        智能路由决策算法
        优先级：管理员身份 > 回调数据前缀识别
        
        Args:
            user_id: 用户ID
            callback_data: 回调数据
        Returns:
            str: 路由决策 ('admin' 或 'user')
        """
        # 第一优先级：管理员身份检查
        if self._is_admin_user(user_id):
            logger.debug(f"🔑 管理员身份识别: {user_id} -> 路由到管理员处理器")
            return 'admin'
        
        # 第二优先级：回调数据前缀识别
        if self._is_user_callback(callback_data):
            logger.debug(f"👤 用户回调识别: {callback_data} -> 路由到授权用户处理器")
            return 'user'
        
        # 默认路由到管理员处理器
        logger.debug(f"🔄 默认路由: {callback_data} -> 路由到管理员处理器")
        return 'admin'
    
    def _get_photo_route_decision(self, user_id: int) -> str:
        """
        智能图片路由决策算法
        优先级：管理员身份 > 授权用户上传状态 > 忽略
        
        Args:
            user_id: 用户ID
        Returns:
            str: 路由决策 ('admin', 'user', 'ignore')
        """
        # 第一优先级：管理员身份检查
        if self._is_admin_user(user_id):
            logger.debug(f"🔑 管理员身份识别: {user_id} -> 路由到管理员图片处理器")
            return 'admin'
        
        # 第二优先级：授权用户上传状态检查
        if self._user_states:
            user_state = self._user_states.get(user_id, {})
            if user_state.get('action') == 'user_uploading':
                logger.debug(f"👤 授权用户上传状态: {user_id} -> 路由到授权用户图片处理器")
                return 'user'
        
        # 默认忽略（非授权用户或非上传状态）
        logger.debug(f"🚫 忽略图片消息: {user_id} -> 无权限或非上传状态")
        return 'ignore'
    
    async def route_photo(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        智能图片路由入口点
        所有图片消息先进入此方法进行智能分发
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        try:
            # 空值检查：确保update和message不为None
            if not update or not update.message or not update.effective_user:
                logger.error("❌ 无效的更新对象：update、message或effective_user为None")
                return
            
            # 确保处理器已加载
            self._load_handlers()
            
            # 获取用户信息
            user_id = update.effective_user.id
            
            logger.info(f"📸 收到图片消息: 用户={user_id}")
            
            # 智能路由决策
            route_decision = self._get_photo_route_decision(user_id)
            
            # 根据决策分发到对应处理器
            if route_decision == 'admin':
                logger.info(f"🔀 路由到管理员图片处理器: 用户={user_id}")
                await self._admin_photo_handler(update, context)
            elif route_decision == 'user':
                logger.info(f"🔀 路由到授权用户图片处理器: 用户={user_id}")
                await self._user_photo_handler(update, context)
            else:  # route_decision == 'ignore'
                logger.debug(f"🚫 忽略图片消息: 用户={user_id}")
                # 不做任何处理，直接忽略
                
        except Exception as e:
            logger.error(f"❌ 图片路由处理失败: {e}", exc_info=True)
            
            # 错误处理：尝试回复用户
            try:
                if update and update.message:
                    await update.message.reply_text("❌ 图片处理异常，请稍后重试")
            except Exception as reply_error:
                logger.error(f"❌ 错误回复失败: {reply_error}")

    async def route_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """
        中央回调路由入口点
        所有回调请求先进入此方法进行智能分发
        
        Args:
            update: Telegram更新对象
            context: 上下文对象
        """
        try:
            # 空值检查：确保update和callback_query不为None
            if not update or not update.callback_query or not update.effective_user:
                logger.error("❌ 无效的更新对象：update、callback_query或effective_user为None")
                return
            
            # 确保处理器已加载
            self._load_handlers()
            
            # 获取用户信息和回调数据
            user_id = update.effective_user.id
            callback_data = update.callback_query.data
            
            # 空值检查：确保callback_data不为None
            if not callback_data:
                logger.error("❌ 回调数据为空")
                await update.callback_query.answer("❌ 无效的回调数据", show_alert=True)
                return
            
            logger.info(f"📨 收到回调请求: 用户={user_id}, 数据={callback_data}")
            
            # 智能路由决策
            route_decision = self._get_route_decision(user_id, callback_data)
            
            # 根据决策分发到对应处理器
            if route_decision == 'admin':
                logger.info(f"🔀 路由到管理员处理器: {callback_data}")
                await self._admin_handler(update, context)
            else:  # route_decision == 'user'
                logger.info(f"🔀 路由到授权用户处理器: {callback_data}")
                await self._user_handler(update, context)
                
        except Exception as e:
            logger.error(f"❌ 路由处理失败: {e}", exc_info=True)
            
            # 错误处理：尝试回复用户
            try:
                if update and update.callback_query:
                    await update.callback_query.answer(
                        "❌ 系统处理异常，请稍后重试", 
                        show_alert=True
                    )
            except Exception as reply_error:
                logger.error(f"❌ 错误回复失败: {reply_error}")

# 创建全局路由器实例
router = CallbackRouter()

async def handle_smart_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    智能回调查询处理器
    这是注册到应用程序的统一入口点
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
    """
    await router.route_callback(update, context)

def register_smart_router(application):
    """
    注册智能路由器到应用程序
    替换原有的分散式回调处理器注册
    
    Args:
        application: Telegram应用程序实例
    """
    from telegram.ext import CallbackQueryHandler
    
    # 注册统一的智能回调处理器
    # 匹配所有回调查询，由路由器内部进行智能分发
    application.add_handler(
        CallbackQueryHandler(handle_smart_callback_query),
        group=0  # 设置为最高优先级组
    )
    
    logger.info("🎯 智能回调路由器注册成功")

def register_smart_photo_router(application):
    """
    注册智能图片路由器到应用程序
    
    Args:
        application: Telegram应用程序实例
    """
    global _router_instance
    
    if _router_instance is None:
        _router_instance = CallbackRouter()
    
    from telegram.ext import MessageHandler, filters
    
    # 注册图片消息处理器（私聊）
    application.add_handler(MessageHandler(
        filters.ChatType.PRIVATE & filters.PHOTO, 
        _router_instance.route_photo
    ))
    
    logger.info("📸 智能图片路由器注册成功")

# 导出接口
__all__ = [
    'CallbackRouter',
    'router',
    'handle_smart_callback_query',
    'register_smart_router',
    'register_smart_photo_router'
]