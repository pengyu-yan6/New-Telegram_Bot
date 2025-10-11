# -*- coding: utf-8 -*-
"""
图片发送模块 - 独立模块，不修改主程序代码
通过导入方式集成到现有机器人系统
保持财务系统功能完全不受影响
"""

import os
import json
import asyncio
import glob
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import ContextTypes, CommandHandler, MessageHandler, CallbackQueryHandler, filters
import logging
from dotenv import load_dotenv

# 加载环境变量
load_dotenv()

# ==== 配置区 ====
ADMIN_IDS = [int(os.getenv("authapp_idcqcny", "6925229367"))]  # 管理员用户ID列表
AUTHOR_ID = ADMIN_IDS[0] if ADMIN_IDS else 0  # 主管理员ID，用于身份检查
BASE_DIR = "payimgs"  # 图片存储根目录
GROUP_DATA_FILE = "{group_id}_imgs_data.json"  # 群组数据文件模板

# 全局状态管理
user_states = {}  # 用户导航状态存储
group_data_cache = {}  # 群组数据缓存，提高访问性能
current_batch = {}  # 存储每个群组当前批次的图片
batch_timers = {}   # 存储每个群组的定时器

# 性能优化缓存
accessible_groups_cache = {}  # 可访问群组列表缓存
cache_timestamps = {}  # 缓存时间戳
CACHE_EXPIRE_TIME = 60  # 缓存过期时间（秒）

# 初始化日志记录器
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ================== 系统初始化函数 ==================

def init_image_system():
    """机器人启动时自动创建目录结构和初始化系统"""
    # 创建根目录
    if not os.path.exists(BASE_DIR):
        os.makedirs(BASE_DIR)
        logger.info(f"创建根目录: {BASE_DIR}")
    
    # 清理临时状态，确保系统重启后状态一致
    user_states.clear()
    group_data_cache.clear()
    
    # 清理性能优化缓存
    accessible_groups_cache.clear()
    cache_timestamps.clear()
    
    logger.info("图片发送系统初始化完成")

# ================== 缓存管理函数 ==================

def is_cache_valid(cache_key):
    """检查缓存是否有效（未过期）"""
    if cache_key not in cache_timestamps:
        return False
    
    current_time = datetime.now().timestamp()
    cache_time = cache_timestamps[cache_key]
    return (current_time - cache_time) < CACHE_EXPIRE_TIME

def update_cache_timestamp(cache_key):
    """更新缓存时间戳"""
    cache_timestamps[cache_key] = datetime.now().timestamp()

def clear_expired_caches():
    """清理过期的缓存"""
    current_time = datetime.now().timestamp()
    expired_keys = []
    
    for cache_key, cache_time in cache_timestamps.items():
        if (current_time - cache_time) >= CACHE_EXPIRE_TIME:
            expired_keys.append(cache_key)
    
    for key in expired_keys:
        if key in accessible_groups_cache:
            del accessible_groups_cache[key]
        del cache_timestamps[key]

def invalidate_groups_cache():
    """使群组缓存失效（当群组数据发生变化时调用）"""
    accessible_groups_cache.clear()
    # 只清理群组相关的缓存时间戳
    keys_to_remove = [key for key in cache_timestamps.keys() if key.startswith('groups_')]
    for key in keys_to_remove:
        del cache_timestamps[key]

# ================== 目录管理函数 ==================

def ensure_group_directory(group_id):
    """确保群组目录存在，并初始化数据文件"""
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    if not os.path.exists(group_dir):
        os.makedirs(group_dir)
        logger.info(f"创建群组目录: {group_dir}")
    
    # 检查并创建数据文件
    data_file = os.path.join(group_dir, GROUP_DATA_FILE.format(group_id=group_id))
    if not os.path.exists(data_file):
        init_group_data_file(group_id, group_dir)
    
    return group_dir

def init_group_data_file(group_id, group_dir=None):
    """初始化群组数据文件，包含基础结构"""
    # 如果没有提供group_dir，则获取目录路径但不调用ensure_group_directory避免递归
    if group_dir is None:
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    
    data = {
        "group_id": group_id,
        "group_name": "",
        "is_active": False,  # 群组激活状态
        "batches": {},  # 批次数据存储
        "total_images": 0,  # 总图片数量
        "authorized_users": [],  # 授权用户列表
        "created_time": datetime.now().isoformat(),
        "last_updated": datetime.now().isoformat()
    }
    
    # 直接保存文件，不调用save_group_data避免递归
    data_file = os.path.join(group_dir, GROUP_DATA_FILE.format(group_id=group_id))
    with open(data_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    
    # 更新缓存
    group_data_cache[group_id] = data
    logger.info(f"初始化群组 {group_id} 数据文件")

# ================== 权限控制系统 ==================

def is_admin(user_id):
    """检查用户是否为管理员"""
    return user_id in ADMIN_IDS

def is_authorized_user(user_id, group_id=None):
    """检查用户是否为授权用户"""
    if group_id:
        group_data = load_group_data(group_id)
        return user_id in group_data.get("authorized_users", [])
    return False

def check_image_permission(chat_type, user_id, group_id=None):
    """综合权限检查，返回权限级别"""
    if chat_type == "private":
        if is_admin(user_id):
            return "admin"  # 管理员权限
        elif group_id and is_authorized_user(user_id, group_id):
            return "authorized"  # 授权用户权限
    return "denied"  # 拒绝访问

def get_accessible_groups(user_id):
    """获取用户可访问的群组列表（带缓存优化）"""
    cache_key = f"groups_{user_id}"
    
    # 清理过期缓存
    clear_expired_caches()
    
    # 检查缓存是否有效
    if is_cache_valid(cache_key) and cache_key in accessible_groups_cache:
        return accessible_groups_cache[cache_key]
    
    # 缓存无效或不存在，重新扫描
    accessible_groups = []
    
    # 扫描所有群组目录
    if os.path.exists(BASE_DIR):
        group_dirs = glob.glob(os.path.join(BASE_DIR, "group_*"))
        
        for group_dir in group_dirs:
            group_id = group_dir.split("_")[-1]
            group_data = load_group_data(group_id)
            
            # 检查用户权限
            if is_admin(user_id) or is_authorized_user(user_id, group_id):
                batches = group_data.get("batches", {})
                accessible_groups.append({
                    "group_id": group_id,
                    "group_name": group_data.get("group_name", f"群组 {group_id}"),
                    "is_active": group_data.get("is_active", False),
                    "total_images": group_data.get("total_images", 0),
                    "batch_count": len(batches)
                })
    
    # 更新缓存
    accessible_groups_cache[cache_key] = accessible_groups
    update_cache_timestamp(cache_key)
    
    return accessible_groups

# ================== 数据管理函数 ==================

def load_group_data(group_id):
    """加载群组数据，优先从缓存读取（带过期机制）"""
    cache_key = f"group_data_{group_id}"
    
    # 检查缓存是否有效且存在
    if is_cache_valid(cache_key) and group_id in group_data_cache:
        return group_data_cache[group_id]
    
    # 缓存无效或不存在，从文件读取
    data_file = os.path.join(BASE_DIR, f"group_{group_id}", 
                           GROUP_DATA_FILE.format(group_id=group_id))
    
    if os.path.exists(data_file):
        try:
            with open(data_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                # 更新缓存和时间戳
                group_data_cache[group_id] = data
                update_cache_timestamp(cache_key)
                return data
        except (json.JSONDecodeError, IOError) as e:
            logger.error(f"读取群组 {group_id} 数据失败: {e}")
            return {}
    else:
        return {}

def save_group_data(group_id, data):
    """保存群组数据到文件和缓存"""
    data["last_updated"] = datetime.now().isoformat()
    
    # 获取目录路径，不调用ensure_group_directory避免递归
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    data_file = os.path.join(group_dir, GROUP_DATA_FILE.format(group_id=group_id))
    
    try:
        # 确保目录存在（仅创建目录，不初始化数据文件）
        if not os.path.exists(group_dir):
            os.makedirs(group_dir)
            logger.info(f"创建群组目录: {group_dir}")
        
        with open(data_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        
        # 更新缓存和时间戳
        group_data_cache[group_id] = data
        update_cache_timestamp(f"group_data_{group_id}")
        
        # 使可访问群组缓存失效（因为群组数据可能影响权限或统计信息）
        invalidate_groups_cache()
        
        logger.info(f"保存群组 {group_id} 数据成功")
    except IOError as e:
        logger.error(f"保存群组 {group_id} 数据失败: {e}")

def update_batch_data(group_id, batch_num, image_files):
    """更新批次数据，记录图片信息"""
    group_data = load_group_data(group_id)
    
    if "batches" not in group_data:
        group_data["batches"] = {}
    
    # 创建批次数据
    group_data["batches"][f"batch_{batch_num:03d}"] = {
        "images": image_files,
        "count": len(image_files),
        "created_time": datetime.now().isoformat()
    }
    
    # 更新总图片数量
    group_data["total_images"] = sum(batch["count"] for batch in group_data["batches"].values())
    save_group_data(group_id, group_data)

def get_batch_data(group_id, batch_num):
    """获取指定批次的数据 - 直接扫描文件系统"""
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    batch_dir = os.path.join(group_dir, f"batch_{batch_num:03d}")
    
    # 检查批次目录是否存在
    if not os.path.exists(batch_dir) or not os.path.isdir(batch_dir):
        return {}
    
    # 扫描批次目录中的图片文件
    image_files = []
    for ext in ['*.jpg', '*.jpeg', '*.png']:
        image_files.extend(glob.glob(os.path.join(batch_dir, ext)))
    
    image_files.sort()  # 确保按顺序排列
    
    # 返回批次数据结构
    return {
        "images": image_files,
        "count": len(image_files),
        "batch_dir": batch_dir
    }

def get_all_images(group_id):
    """获取群组所有图片文件列表 - 直接扫描文件系统确保准确性"""
    all_images = []
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    
    # 检查群组目录是否存在
    if not os.path.exists(group_dir):
        return all_images
    
    # 扫描所有批次目录
    batch_dirs = glob.glob(os.path.join(group_dir, "batch_*"))
    batch_dirs.sort()  # 确保按顺序处理
    
    for batch_dir in batch_dirs:
        if os.path.isdir(batch_dir):
            # 扫描批次目录中的所有图片文件
            image_files = glob.glob(os.path.join(batch_dir, "*.jpg"))
            image_files.extend(glob.glob(os.path.join(batch_dir, "*.jpeg")))
            image_files.extend(glob.glob(os.path.join(batch_dir, "*.png")))
            image_files.sort()  # 确保按顺序排列
            all_images.extend(image_files)
    
    return all_images

def get_total_batches(group_id):
    """获取群组总批次数量 - 直接扫描文件系统"""
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    
    # 检查群组目录是否存在
    if not os.path.exists(group_dir):
        return 0
    
    # 扫描批次目录数量
    batch_dirs = glob.glob(os.path.join(group_dir, "batch_*"))
    return len([d for d in batch_dirs if os.path.isdir(d)])

def get_total_images(group_id):
    """获取群组总图片数量 - 直接扫描文件系统确保准确性"""
    all_images = get_all_images(group_id)
    return len(all_images)

def get_single_image_path(group_id, image_index):
    """根据索引获取单张图片路径"""
    all_images = get_all_images(group_id)
    if 0 <= image_index < len(all_images):
        return all_images[image_index]
    return None

# ================== 群组激活命令 /upde ==================

async def handle_upde_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理 /upde 命令 - 群组激活功能"""
    try:
        logger.info(f"收到 /upde 命令，用户ID: {update.effective_user.id}")
        
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id
        
        # 检查是否在群组中使用
        if update.effective_chat.type in ["group", "supergroup"]:
            group_id = str(chat_id)
            group_name = update.effective_chat.title or f"群组 {group_id}"
            
            logger.info(f"正在激活群组: {group_id}, 名称: {group_name}")
            
            # 确保目录结构存在
            ensure_group_directory(group_id)
            
            # 更新群组激活状态
            group_data = load_group_data(group_id)
            group_data.update({
                "group_id": group_id,
                "group_name": group_name,
                "is_active": True,
                "activated_by": user_id,
                "activation_time": datetime.now().isoformat()
            })
            save_group_data(group_id, group_data)
            
            await update.message.reply_text(
                f"✅ 群组激活成功！\n"
                f"群组ID: {group_id}\n"
                f"群组名称: {group_name}\n"
                f"使用 /pay 命令查看图片发送菜单。"
            )
            logger.info(f"群组 {group_id} 已被用户 {user_id} 激活")
        else:
            logger.warning(f"用户 {user_id} 在非群组环境中使用 /upde 命令")
            await update.message.reply_text("❌ 请在群组中使用 /upde 命令激活机器人。")
    except Exception as e:
        logger.error(f"处理 /upde 命令时发生错误: {e}", exc_info=True)
        try:
            await update.message.reply_text("❌ 处理命令时发生错误，请稍后重试。")
        except Exception as reply_error:
            logger.error(f"发送错误消息失败: {reply_error}")

# ================== 私聊界面功能 ==================

async def handle_ikun_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理/ikun命令 - 管理界面入口，仅限管理员访问"""
    try:
        user_id = update.effective_user.id
        chat_type = update.effective_chat.type
        
        # 检查是否为私聊
        if chat_type != "private":
            await update.message.reply_text("❌ /ikun 命令只能在私聊中使用。")
            return
        
        # 检查管理员权限
        if not is_admin(user_id):
            logger.warning(f"非管理员用户 {user_id} 尝试使用 /ikun 命令")
            await update.message.reply_text("❌ 权限不足，此命令仅限管理员使用。")
            return
        
        logger.info(f"管理员 {user_id} 使用 /ikun 命令进入管理界面")
        
        # 获取用户可访问的群组
        accessible_groups = get_accessible_groups(user_id)
        logger.info(f"管理员 {user_id} 可访问 {len(accessible_groups)} 个群组")
        
        # 创建管理员功能键盘
        keyboard = []
        
        # 管理员专用功能 - 始终可用
        keyboard.append([InlineKeyboardButton("📤 上传图片", callback_data="upload_images")])
        
        if accessible_groups:
            # 有可访问群组时显示的功能
            keyboard.append([InlineKeyboardButton("👁️ 查看所有群组图片", callback_data="view_all_groups")])
            keyboard.append([InlineKeyboardButton("🚀 直接发送到群组", callback_data="admin_direct_send")])
            keyboard.append([InlineKeyboardButton("🗑️ 清理群组图片", callback_data="cleanup_images")])
            
            # 显示可访问的群组列表
            keyboard.append([InlineKeyboardButton("📋 可访问群组列表", callback_data="show_groups")])
            
            for group in accessible_groups[:5]:  # 限制显示前5个群组
                status = "✅" if group["is_active"] else "❌"
                keyboard.append([
                    InlineKeyboardButton(
                        f"{status} {group['group_name']} ({group['total_images']}张)", 
                        callback_data=f"select_group_{group['group_id']}"
                    )
                ])
            
            welcome_message = (
                "🎯 管理员控制面板\n"
                "欢迎使用图片发送系统管理界面："
            )
        else:
            # 没有可访问群组时的提示和基础功能
            keyboard.append([InlineKeyboardButton("ℹ️ 如何激活群组", callback_data="show_activation_help")])
            
            welcome_message = (
                "🎯 管理员控制面板\n"
                "当前没有可访问的群组。\n\n"
                "💡 要开始使用，请：\n"
                "1. 将机器人添加到群组\n"
                "2. 在群组中使用 /upde 命令激活\n"
                "3. 返回此界面上传和管理图片\n\n"
                "您仍可以使用以下功能："
            )
        
        await update.message.reply_text(
            welcome_message,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        logger.info(f"成功为管理员 {user_id} 显示管理界面")
        
    except Exception as e:
        logger.error(f"处理 /ikun 命令时发生错误: {e}", exc_info=True)
        try:
            await update.message.reply_text("❌ 处理命令时发生错误，请稍后重试。")
        except Exception as reply_error:
            logger.error(f"发送错误消息失败: {reply_error}")

async def handle_private_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理私聊消息 - 显示功能菜单"""
    try:
        user_id = update.effective_user.id
        logger.info(f"收到私聊消息，用户ID: {user_id}")
        
        # 获取用户可访问的群组
        accessible_groups = get_accessible_groups(user_id)
        logger.info(f"用户 {user_id} 可访问 {len(accessible_groups)} 个群组")
        
        if not accessible_groups:
            logger.warning(f"用户 {user_id} 没有可访问的群组")
            await update.message.reply_text(
                "❌ 您还没有访问任何群组的权限。\n"
                "请先在群组中使用 /upde 命令激活机器人。"
            )
            return
        
        # 创建功能键盘
        keyboard = []
        
        # 管理员专用功能
        if is_admin(user_id):
            logger.info(f"用户 {user_id} 是管理员，显示管理员功能")
            keyboard.append([InlineKeyboardButton("📤 上传图片", callback_data="upload_images")])
            keyboard.append([InlineKeyboardButton("👁️ 查看所有群组图片", callback_data="view_all_groups")])
            keyboard.append([InlineKeyboardButton("🚀 直接发送到群组", callback_data="admin_direct_send")])
            keyboard.append([InlineKeyboardButton("🗑️ 清理群组图片", callback_data="cleanup_images")])
        else:
            # 授权用户功能
            logger.info(f"用户 {user_id} 是普通用户，显示基础功能")
            keyboard.append([InlineKeyboardButton("📤 上传图片", callback_data="upload_images")])
        
        # 显示可访问的群组列表
        keyboard.append([InlineKeyboardButton("📋 可访问群组列表", callback_data="show_groups")])
        
        for group in accessible_groups[:5]:  # 限制显示前5个群组
            status = "✅" if group["is_active"] else "❌"
            keyboard.append([
                InlineKeyboardButton(
                    f"{status} {group['group_name']} ({group['total_images']}张)", 
                    callback_data=f"select_group_{group['group_id']}"
                )
            ])
        
        await update.message.reply_text(
            "🎯 图片发送系统\n"
            "请选择功能或群组：",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        logger.info(f"成功为用户 {user_id} 显示私聊菜单")
    except Exception as e:
        logger.error(f"处理私聊消息时发生错误: {e}", exc_info=True)
        try:
            await update.message.reply_text("❌ 处理消息时发生错误，请稍后重试。")
        except Exception as reply_error:
            logger.error(f"发送错误消息失败: {reply_error}")

async def show_private_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理回调查询的私聊菜单显示 - 修复NoneType错误"""
    user_id = update.effective_user.id
    
    # 获取用户可访问的群组
    accessible_groups = get_accessible_groups(user_id)
    
    # 创建功能键盘
    keyboard = []
    
    # 管理员专用功能
    if is_admin(user_id):
        # 管理员专用功能 - 始终可用
        keyboard.append([InlineKeyboardButton("📤 上传图片", callback_data="upload_images")])
        
        if accessible_groups:
            # 有可访问群组时显示的功能
            keyboard.append([InlineKeyboardButton("👁️ 查看所有群组图片", callback_data="view_all_groups")])
            keyboard.append([InlineKeyboardButton("🚀 直接发送到群组", callback_data="admin_direct_send")])
            keyboard.append([InlineKeyboardButton("🗑️ 清理群组图片", callback_data="cleanup_images")])
            
            # 显示可访问的群组列表
            keyboard.append([InlineKeyboardButton("📋 可访问群组列表", callback_data="show_groups")])
            
            for group in accessible_groups[:5]:  # 限制显示前5个群组
                status = "✅" if group["is_active"] else "❌"
                keyboard.append([
                    InlineKeyboardButton(
                        f"{status} {group['group_name']} ({group['total_images']}张)", 
                        callback_data=f"select_group_{group['group_id']}"
                    )
                ])
            
            welcome_message = (
                "🎯 管理员控制面板\n"
                "欢迎使用图片发送系统管理界面："
            )
        else:
            # 没有可访问群组时的提示和基础功能
            keyboard.append([InlineKeyboardButton("ℹ️ 如何激活群组", callback_data="show_activation_help")])
            
            welcome_message = (
                "🎯 管理员控制面板\n"
                "当前没有可访问的群组。\n\n"
                "💡 要开始使用，请：\n"
                "1. 将机器人添加到群组\n"
                "2. 在群组中使用 /upde 命令激活\n"
                "3. 返回此界面上传和管理图片\n\n"
                "您仍可以使用以下功能："
            )
    else:
        # 授权用户功能
        if accessible_groups:
            keyboard.append([InlineKeyboardButton("📤 上传图片", callback_data="upload_images")])
            # 显示可访问的群组列表
            keyboard.append([InlineKeyboardButton("📋 可访问群组列表", callback_data="show_groups")])
            
            for group in accessible_groups[:5]:  # 限制显示前5个群组
                status = "✅" if group["is_active"] else "❌"
                keyboard.append([
                    InlineKeyboardButton(
                        f"{status} {group['group_name']} ({group['total_images']}张)", 
                        callback_data=f"select_group_{group['group_id']}"
                    )
                ])
            
            welcome_message = (
                "🎯 图片发送系统\n"
                "请选择功能或群组："
            )
        else:
            welcome_message = (
                "❌ 您还没有访问任何群组的权限。\n"
                "请先在群组中使用 /upde 命令激活机器人。"
            )
    
    try:
        await update.callback_query.edit_message_text(
            welcome_message,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        # 如果编辑失败，发送新消息
        await update.callback_query.message.reply_text(
            welcome_message,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

# ================== 上传图片功能 ==================

async def handle_upload_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理上传图片功能"""
    user_id = update.effective_user.id
    
    # 获取用户可访问的群组
    accessible_groups = get_accessible_groups(user_id)
    
    if not accessible_groups:
        await update.callback_query.edit_message_text(
            "❌ 您还没有访问任何群组的权限。",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
        )
        return
    
    # 创建群组选择键盘
    keyboard = []
    for group in accessible_groups:
        status = "✅" if group["is_active"] else "❌"
        keyboard.append([
            InlineKeyboardButton(
                f"{status} {group['group_name']}", 
                callback_data=f"upload_to_group_{group['group_id']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="back_to_private")])
    
    await update.callback_query.edit_message_text(
        "📤 上传图片\n"
        "请选择要上传图片的群组：",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_upload_to_group(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """处理上传图片到指定群组"""
    user_id = update.effective_user.id
    logger.info(f"🎯 用户 {user_id} 选择上传到群组 {group_id}")
    
    # 设置用户状态为上传模式
    user_states[user_id] = {
        'mode': 'uploading',
        'group_id': group_id,
        'uploaded_files': [],
        'timestamp': datetime.now().isoformat()
    }
    logger.info(f"✅ 已设置用户 {user_id} 为上传模式，目标群组: {group_id}")
    
    await update.callback_query.edit_message_text(
        f"📤 上传图片到群组 {group_id}\n\n"
        "请发送图片文件（支持批量上传）\n"
        "发送完成后，请发送 /done 完成上传\n"
        "或发送 /cancel 取消上传",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
    )

async def handle_photo_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理用户上传的图片"""
    user_id = update.effective_user.id
    logger.info(f"📸 收到用户 {user_id} 的图片上传请求")
    
    # 检查是否是授权用户的上传（避免与ADTZ_user_image.py冲突）
    user_state = user_states.get(user_id, {})
    logger.info(f"🔍 用户状态: {user_state}")
    
    if user_state.get('action') == 'user_uploading':
        # 这是授权用户的上传，由ADTZ_user_image.py处理
        logger.info(f"👤 用户 {user_id} 的上传由ADTZ_user_image.py处理")
        return
    
    # 检查用户权限：管理员或在上传模式的用户
    is_admin = user_id == AUTHOR_ID
    is_uploading = user_state.get('mode') == 'uploading'
    logger.info(f"🔐 权限检查 - 用户ID: {user_id}, AUTHOR_ID: {AUTHOR_ID}, 是管理员: {is_admin}, 上传模式: {is_uploading}")
    
    # 如果不是管理员且不在上传模式，则忽略
    if not is_admin and not is_uploading:
        logger.info(f"❌ 用户 {user_id} 无权限上传图片（非管理员且未在上传模式）")
        return
    
    # 如果是管理员但没有设置上传状态，提示选择群组
    if is_admin and not is_uploading:
        await update.message.reply_text(
            "📤 管理员上传图片\n\n"
            "请先使用 /ikun 命令选择要上传的群组",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🎯 进入管理界面", callback_data="admin_main")
            ]])
        )
        return
    
    group_id = user_state.get('group_id')
    if not group_id:
        return
    
    try:
        # 确保群组目录存在
        group_dir = ensure_group_directory(group_id)
        
        # 记录上传的文件（先记录，再计算批次）
        if 'uploaded_files' not in user_state:
            user_state['uploaded_files'] = []
        
        # 获取现有群组数据中的最大批次编号
        group_data = load_group_data(group_id)
        batches = group_data.get("batches", {})
        max_batch_num = 0
        for batch_key in batches.keys():
            if batch_key.startswith("batch_"):
                try:
                    batch_num = int(batch_key.split("_")[1])
                    max_batch_num = max(max_batch_num, batch_num)
                except (IndexError, ValueError):
                    continue
        
        # 计算当前图片应该放在哪个批次（基于现有最大批次编号）
        uploaded_count = len(user_state['uploaded_files'])
        current_batch_offset = uploaded_count // 5  # 当前上传会话中的批次偏移量
        current_batch_num = max_batch_num + current_batch_offset + 1  # 基于现有最大批次编号递增
        batch_key = f"batch_{current_batch_num:03d}"
        
        # 创建批次目录（如果不存在）
        batch_dir = os.path.join(group_dir, batch_key)
        os.makedirs(batch_dir, exist_ok=True)
        
        # 获取图片文件
        photo = update.message.photo[-1]  # 获取最高质量的图片
        file = await context.bot.get_file(photo.file_id)
        
        # 计算当前批次中的图片编号（1-5）
        image_num = (uploaded_count % 5) + 1
        filename = f"image_{image_num:03d}.jpg"
        file_path = os.path.join(batch_dir, filename)
        
        # 下载图片
        await file.download_to_drive(file_path)
        
        # 记录上传的文件
        user_state['uploaded_files'].append(file_path)
        user_states[user_id] = user_state
        
        await update.message.reply_text(
            f"✅ 图片上传成功！\n"
            f"已上传 {len(user_state['uploaded_files'])} 张图片\n"
            f"当前批次：{batch_key} (第{image_num}张)\n"
            f"继续发送图片或发送 /done 完成上传"
        )
        
    except Exception as e:
        logger.error(f"上传图片失败: {e}")
        await update.message.reply_text("❌ 图片上传失败，请重试。")

async def handle_upload_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理上传完成"""
    user_id = update.effective_user.id
    user_state = user_states.get(user_id, {})
    
    if user_state.get('mode') != 'uploading':
        await update.message.reply_text("您当前不在上传模式。")
        return
    
    uploaded_files = user_state.get('uploaded_files', [])
    group_id = user_state.get('group_id')
    
    if not uploaded_files:
        await update.message.reply_text("没有上传任何图片。")
        return
    
    try:
        # 更新群组数据
        group_data = load_group_data(group_id)
        batches = group_data.get("batches", {})
        
        # 按批次组织文件（每5张一组）
        # 获取当前最大批次编号
        max_batch_num = 0
        for batch_key in batches.keys():
            if batch_key.startswith("batch_"):
                try:
                    batch_num = int(batch_key.split("_")[1])
                    max_batch_num = max(max_batch_num, batch_num)
                except (IndexError, ValueError):
                    continue
        
        # 创建新批次
        for i in range(0, len(uploaded_files), 5):
            batch_files = uploaded_files[i:i+5]
            max_batch_num += 1  # 递增批次编号
            batch_key = f"batch_{max_batch_num:03d}"
            
            batches[batch_key] = {
                "images": batch_files,
                "count": len(batch_files),
                "created_time": datetime.now().isoformat(),
                "uploaded_by": user_id
            }
        
        group_data["batches"] = batches
        group_data["total_images"] = sum(batch["count"] for batch in batches.values())
        
        save_group_data(group_id, group_data)
        
        # 计算创建的批次数量和范围
        created_batches = (len(uploaded_files) + 4) // 5  # 向上取整
        start_batch = max_batch_num - created_batches + 1
        end_batch = max_batch_num
        
        # 清除用户状态
        if user_id in user_states:
            del user_states[user_id]
        
        # 显示批次信息
        if created_batches == 1:
            batch_info = f"批次编号: batch_{end_batch:03d}"
        else:
            batch_info = f"批次编号: batch_{start_batch:03d} - batch_{end_batch:03d} (共{created_batches}个批次)"
        
        # 创建返回按钮键盘
        keyboard = [
            [InlineKeyboardButton("📤 上传更多图片", callback_data=f"upload_to_group_{group_id}")],
            [InlineKeyboardButton("📋 查看群组详情", callback_data=f"view_group_{group_id}")],
            [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await update.message.reply_text(
            f"🎉 上传完成！\n"
            f"成功上传 {len(uploaded_files)} 张图片到群组 {group_id}\n"
            f"{batch_info}\n"
            f"总图片数: {group_data['total_images']}",
            reply_markup=reply_markup
        )
        
    except Exception as e:
        logger.error(f"完成上传失败: {e}")
        await update.message.reply_text("❌ 处理上传失败，请重试。")

async def handle_upload_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理取消上传"""
    user_id = update.effective_user.id
    user_state = user_states.get(user_id, {})
    
    if user_state.get('mode') != 'uploading':
        await update.message.reply_text("您当前不在上传模式。")
        return
    
    # 删除已上传的文件
    uploaded_files = user_state.get('uploaded_files', [])
    for file_path in uploaded_files:
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
        except Exception as e:
            logger.error(f"删除文件失败: {e}")
    
    # 清除用户状态
    if user_id in user_states:
        del user_states[user_id]
    
    await update.message.reply_text(
        f"❌ 上传已取消\n"
        f"已删除 {len(uploaded_files)} 个临时文件"
    )

# ================== 查看所有群组图片功能 ==================

async def handle_view_all_groups(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """查看所有群组图片"""
    user_id = update.effective_user.id
    
    # 获取用户可访问的群组
    accessible_groups = get_accessible_groups(user_id)
    
    if not accessible_groups:
        await update.callback_query.edit_message_text(
            "❌ 您还没有访问任何群组的权限。",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
        )
        return
    
    # 创建群组列表
    text = "👁️ 所有群组图片概览\n\n"
    keyboard = []
    
    for group in accessible_groups:
        status = "✅" if group["is_active"] else "❌"
        text += f"{status} {group['group_name']}\n"
        text += f"   📊 总图片: {group['total_images']} 张\n"
        text += f"   📁 批次数: {group['batch_count']} 个\n\n"
        
        keyboard.append([
            InlineKeyboardButton(
                f"查看 {group['group_name']}", 
                callback_data=f"view_group_detail_{group['group_id']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="back_to_private")])
    
    await update.callback_query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def handle_view_group_detail(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """查看群组详细信息"""
    group_data = load_group_data(group_id)
    
    if not group_data:
        await update.callback_query.edit_message_text(
            "❌ 群组数据不存在。",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="view_all_groups")]])
        )
        return
    
    batches = group_data.get("batches", {})
    text = f"📁 群组详情: {group_data.get('group_name', group_id)}\n\n"
    text += f"📊 总图片数: {group_data.get('total_images', 0)} 张\n"
    text += f"📁 批次数量: {len(batches)} 个\n"
    text += f"✅ 激活状态: {'已激活' if group_data.get('is_active', False) else '未激活'}\n"
    text += f"📅 创建时间: {group_data.get('created_time', 'N/A')}\n\n"
    
    if batches:
        text += "📋 批次列表:\n"
        for batch_key, batch_data in list(batches.items())[:10]:  # 只显示前10个批次
            batch_num = batch_key.split('_')[1]
            text += f"  • 批次 {batch_num}: {batch_data['count']} 张图片\n"
        
        if len(batches) > 10:
            text += f"  ... 还有 {len(batches) - 10} 个批次\n"
    
    keyboard = [
        [InlineKeyboardButton("🔙 返回列表", callback_data="view_all_groups")],
        [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
    ]
    
    await update.callback_query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ================== 清理群组图片功能 ==================

async def handle_cleanup_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """清理群组图片 - 显示清理选择界面"""
    try:
        user_id = update.effective_user.id
        
        # 只有管理员可以使用清理功能
        if not is_admin(user_id):
            try:
                await update.callback_query.edit_message_text(
                    "❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e:
                logger.error(f"编辑消息失败 (权限检查): {e}")
                # 如果编辑失败，尝试发送新消息
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            return
        
        # 获取所有群组
        accessible_groups = get_accessible_groups(user_id)
        
        if not accessible_groups:
            try:
                await update.callback_query.edit_message_text(
                    "❌ 没有可清理的群组。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e:
                logger.error(f"编辑消息失败 (无群组): {e}")
                # 如果编辑失败，尝试发送新消息
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="❌ 没有可清理的群组。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            return
        
        # 创建清理选择界面
        keyboard = [
            [InlineKeyboardButton("🗑️ 清理群组数据", callback_data="cleanup_data_select")],
            [InlineKeyboardButton("⚠️ 彻底删除群组", callback_data="cleanup_delete_select")],
            [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
        ]
        
        message_text = (
            "🗑️ 清理功能选择\n\n"
            "请选择清理类型：\n\n"
            "🗑️ **清理群组数据**\n"
            "• 清空JSON数据记录\n"
            "• 删除所有图片文件和批次目录\n"
            "• 保留群组空目录\n"
            "• 群组保持激活状态，无需重新激活\n"
            "• /pay后正常显示\n\n"
            "⚠️ **彻底删除群组**\n"
            "• 删除整个群组目录结构\n"
            "• 需要重新使用/upde激活群组\n"
            "• 操作不可逆，请谨慎选择"
        )
        
        try:
            await update.callback_query.edit_message_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"编辑消息失败 (主界面): {e}")
            # 如果编辑失败，尝试发送新消息
            try:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=message_text,
                    reply_markup=InlineKeyboardMarkup(keyboard),
                    parse_mode='Markdown'
                )
            except Exception as e2:
                logger.error(f"发送新消息也失败: {e2}")
                # 最后尝试发送简单文本消息
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="🗑️ 清理功能选择\n\n请选择清理类型：\n\n🗑️ 清理群组数据\n⚠️ 彻底删除群组",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
                
    except Exception as e:
        logger.error(f"清理功能处理失败: {e}")
        try:
            await update.callback_query.edit_message_text(
                "❌ 清理功能暂时不可用，请稍后重试。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except:
            # 如果所有编辑都失败，记录错误
            logger.error("无法编辑或发送任何消息")

async def handle_cleanup_data_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理清理群组数据选择"""
    try:
        user_id = update.effective_user.id
        
        # 只有管理员可以使用清理功能
        if not is_admin(user_id):
            try:
                await update.callback_query.edit_message_text(
                    "❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e:
                logger.error(f"编辑消息失败 (权限检查): {e}")
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            return
        
        # 获取所有群组
        accessible_groups = get_accessible_groups(user_id)
        
        if not accessible_groups:
            try:
                await update.callback_query.edit_message_text(
                    "❌ 没有可清理的群组。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e:
                logger.error(f"编辑消息失败 (无群组): {e}")
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="❌ 没有可清理的群组。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            return
        
        # 创建群组选择键盘
        keyboard = []
        for group in accessible_groups:
            if group['total_images'] > 0:
                keyboard.append([
                    InlineKeyboardButton(
                        f"🗑️ {group['group_name']} ({group['total_images']}张)", 
                        callback_data=f"cleanup_data_group_{group['group_id']}"
                    )
                ])
        
        keyboard.append([InlineKeyboardButton("🗑️ 清理所有群组数据", callback_data="cleanup_data_all_groups")])
        keyboard.append([InlineKeyboardButton("🔙 返回清理选择", callback_data="cleanup_images")])
        
        message_text = (
            "🗑️ 清理群组数据\n\n"
            "✅ 清空JSON数据记录\n"
            "✅ 删除所有图片文件和批次目录\n"
            "✅ 保留群组空目录\n"
            "✅ 群组保持激活状态，无需重新激活\n"
            "✅ /pay后正常显示\n\n"
            "请选择要清理数据的群组："
        )
        
        try:
            await update.callback_query.edit_message_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e:
            logger.error(f"编辑消息失败 (群组选择): {e}")
            try:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text=message_text,
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            except Exception as e2:
                logger.error(f"发送新消息也失败: {e2}")
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="🗑️ 清理群组数据\n\n请选择要清理数据的群组：",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
                
    except Exception as e:
        logger.error(f"清理数据选择处理失败: {e}")
        try:
            await update.callback_query.edit_message_text(
                "❌ 清理功能暂时不可用，请稍后重试。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except:
            logger.error("无法编辑或发送任何消息")

async def handle_cleanup_delete_select(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理彻底删除群组选择"""
    user_id = update.effective_user.id
    
    # 只有管理员可以使用清理功能
    if not is_admin(user_id):
        try:
            await update.callback_query.edit_message_text(
                "❌ 权限不足，只有管理员可以使用清理功能。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except Exception as e:
            logger.error(f"编辑消息失败: {e}")
            try:
                await update.callback_query.message.reply_text(
                    "❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e2:
                logger.error(f"发送新消息失败: {e2}")
        return
    
    # 获取所有群组
    accessible_groups = get_accessible_groups(user_id)
    
    if not accessible_groups:
        try:
            await update.callback_query.edit_message_text(
                "❌ 没有可删除的群组。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except Exception as e:
            logger.error(f"编辑消息失败: {e}")
            try:
                await update.callback_query.message.reply_text(
                    "❌ 没有可删除的群组。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e2:
                logger.error(f"发送新消息失败: {e2}")
        return
    
    # 创建群组选择键盘
    keyboard = []
    for group in accessible_groups:
        keyboard.append([
            InlineKeyboardButton(
                f"⚠️ {group['group_name']} ({group['total_images']}张)", 
                callback_data=f"cleanup_delete_group_{group['group_id']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("⚠️ 删除所有群组", callback_data="cleanup_delete_all_groups")])
    keyboard.append([InlineKeyboardButton("🔙 返回清理选择", callback_data="cleanup_images")])
    
    try:
        await update.callback_query.edit_message_text(
            "⚠️ 彻底删除群组\n\n"
            "❌ 删除整个群组目录结构\n"
            "❌ 需要重新使用/upde激活群组\n"
            "❌ 操作不可逆，请谨慎选择\n\n"
            "请选择要彻底删除的群组：",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        logger.error(f"编辑消息失败: {e}")
        try:
            await update.callback_query.message.reply_text(
                "⚠️ 彻底删除群组\n\n"
                "❌ 删除整个群组目录结构\n"
                "❌ 需要重新使用/upde激活群组\n"
                "❌ 操作不可逆，请谨慎选择\n\n"
                "请选择要彻底删除的群组：",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e2:
            logger.error(f"发送新消息失败: {e2}")

async def handle_cleanup_data_group_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """确认清理群组数据"""
    user_id = update.effective_user.id
    
    # 只有管理员可以使用清理功能
    if not is_admin(user_id):
        try:
            await update.callback_query.edit_message_text(
                "❌ 权限不足，只有管理员可以使用清理功能。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except Exception as e:
            logger.error(f"编辑消息失败: {e}")
            try:
                await update.callback_query.message.reply_text(
                    "❌ 权限不足，只有管理员可以使用清理功能。",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
                )
            except Exception as e2:
                logger.error(f"发送新消息失败: {e2}")
        return
    
    # 加载群组数据获取群组名称
    group_data = load_group_data(group_id)
    group_name = group_data.get('group_name', group_id)
    total_images = group_data.get('total_images', 0)
    
    # 创建确认键盘
    keyboard = [
        [InlineKeyboardButton("✅ 确认清理", callback_data=f"confirm_cleanup_data_{group_id}")],
        [InlineKeyboardButton("❌ 取消操作", callback_data="cleanup_data_select")]
    ]
    
    try:
        await update.callback_query.edit_message_text(
            f"🗑️ 确认清理群组数据\n\n"
            f"群组：{group_name}\n"
            f"图片数量：{total_images}张\n\n"
            f"将执行以下操作：\n"
            f"✅ 清空JSON数据记录\n"
            f"✅ 删除所有图片文件和批次目录\n"
            f"✅ 保留群组空目录\n"
            f"✅ 群组保持激活状态，无需重新激活\n"
            f"✅ /pay后正常显示\n\n"
            f"⚠️ 此操作将永久删除{total_images}张图片文件！",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        logger.error(f"编辑消息失败: {e}")
        try:
            await update.callback_query.message.reply_text(
                f"🗑️ 确认清理群组数据\n\n"
                f"群组：{group_name}\n"
                f"图片数量：{total_images}张\n\n"
                f"将执行以下操作：\n"
                f"✅ 清空JSON数据记录\n"
                f"✅ 删除所有图片文件和批次目录\n"
                f"✅ 保留群组空目录\n"
                f"✅ 群组保持激活状态，无需重新激活\n"
                f"✅ /pay后正常显示\n\n"
                f"⚠️ 此操作将永久删除{total_images}张图片文件！",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e2:
            logger.error(f"发送新消息失败: {e2}")

async def handle_cleanup_delete_group_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """确认彻底删除群组"""
    user_id = update.effective_user.id
    query = update.callback_query
    
    # 只有管理员可以使用清理功能
    if not is_admin(user_id):
        try:
            await query.edit_message_text(
                "❌ 权限不足，只有管理员可以使用清理功能。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        except Exception as e:
            logger.error(f"编辑消息失败: {e}")
            await query.message.reply_text(
                "❌ 权限不足，只有管理员可以使用清理功能。",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="back_to_private")]])
            )
        return
    
    # 加载群组数据获取群组名称
    group_data = load_group_data(group_id)
    group_name = group_data.get('group_name', group_id)
    total_images = group_data.get('total_images', 0)
    
    # 创建确认键盘
    keyboard = [
        [InlineKeyboardButton("⚠️ 确认删除", callback_data=f"confirm_cleanup_delete_{group_id}")],
        [InlineKeyboardButton("❌ 取消操作", callback_data="cleanup_delete_select")]
    ]
    
    try:
        await query.edit_message_text(
            f"⚠️ 确认彻底删除群组\n\n"
            f"群组：{group_name}\n"
            f"图片数量：{total_images}张\n\n"
            f"将执行以下操作：\n"
            f"❌ 删除整个群组目录结构\n"
            f"❌ 需要重新使用/upde激活群组\n"
            f"❌ 操作不可逆，请谨慎选择\n\n"
            f"⚠️ 此操作将永久删除整个群组目录！\n"
            f"⚠️ 删除后需要重新激活群组才能使用！",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        logger.error(f"编辑消息失败: {e}")
        await query.message.reply_text(
            f"⚠️ 确认彻底删除群组\n\n"
            f"群组：{group_name}\n"
            f"图片数量：{total_images}张\n\n"
            f"将执行以下操作：\n"
            f"❌ 删除整个群组目录结构\n"
            f"❌ 需要重新使用/upde激活群组\n"
            f"❌ 操作不可逆，请谨慎选择\n\n"
            f"⚠️ 此操作将永久删除整个群组目录！\n"
            f"⚠️ 删除后需要重新激活群组才能使用！",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

async def handle_cleanup_data_group(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """执行清理群组数据操作（保留目录结构）"""
    try:
        # 加载群组数据获取群组名称
        group_data = load_group_data(group_id)
        group_name = group_data.get('group_name', group_id)
        
        # 获取群组目录路径
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
        deleted_files = 0
        deleted_batches = 0
        
        # 清理操作：删除文件但保留目录结构
        if os.path.exists(group_dir):
            # 遍历群组目录，删除所有文件和批次目录
            for item in os.listdir(group_dir):
                item_path = os.path.join(group_dir, item)
                
                if os.path.isfile(item_path):
                    # 删除图片文件
                    if item.endswith(('.jpg', '.jpeg', '.png', '.gif')):
                        os.remove(item_path)
                        deleted_files += 1
                elif os.path.isdir(item_path):
                    # 删除批次目录及其内部文件
                    if item.startswith('batch_'):
                        # 删除批次目录内的所有文件
                        for batch_file in os.listdir(item_path):
                            batch_file_path = os.path.join(item_path, batch_file)
                            if os.path.isfile(batch_file_path):
                                os.remove(batch_file_path)
                                deleted_files += 1
                        # 删除空的批次目录
                        os.rmdir(item_path)
                        deleted_batches += 1
        
        # 重置JSON数据但保留基础信息
        reset_data = {
            'group_id': group_id,
            'group_name': group_name,
            'activated': True,  # 保持激活状态
            'total_images': 0,  # 重置图片计数
            'batches': {},      # 清空批次数据
            'last_updated': datetime.now().isoformat()  # 更新清理时间
        }
        
        # 保存重置后的数据
        save_group_data(group_id, reset_data)
        
        # 清除缓存
        if group_id in group_data_cache:
            del group_data_cache[group_id]
        invalidate_groups_cache()
        
        # 显示清理结果
        try:
            await update.callback_query.edit_message_text(
                f"✅ 群组数据清理完成\n\n"
                f"群组：{group_name}\n"
                f"删除文件：{deleted_files}个\n"
                f"删除批次：{deleted_batches}个\n\n"
                f"✅ 群组目录结构已保留\n"
                f"✅ 群组保持激活状态\n"
                f"✅ 可以继续使用/pay命令\n"
                f"✅ 可以继续上传新图片",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )
        except Exception as edit_error:
            logger.error(f"编辑消息失败: {edit_error}")
            await update.callback_query.message.reply_text(
                f"✅ 群组数据清理完成\n\n"
                f"群组：{group_name}\n"
                f"删除文件：{deleted_files}个\n"
                f"删除批次：{deleted_batches}个\n\n"
                f"✅ 群组目录结构已保留\n"
                f"✅ 群组保持激活状态\n"
                f"✅ 可以继续使用/pay命令\n"
                f"✅ 可以继续上传新图片",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )
        
    except Exception as e:
        logger.error(f"清理群组数据失败: {e}")
        try:
            await update.callback_query.edit_message_text(
                f"❌ 清理群组数据失败：{str(e)}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )
        except Exception as edit_error:
            logger.error(f"编辑错误消息失败: {edit_error}")
            await update.callback_query.message.reply_text(
                f"❌ 清理群组数据失败：{str(e)}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )

async def handle_cleanup_delete_group(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """执行彻底删除群组操作（删除整个目录）"""
    try:
        # 加载群组数据获取群组名称
        group_data = load_group_data(group_id)
        group_name = group_data.get('group_name', group_id)
        total_images = group_data.get('total_images', 0)
        
        # 获取群组目录路径
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
        
        # 彻底删除整个群组目录
        if os.path.exists(group_dir):
            import shutil
            shutil.rmtree(group_dir)
        
        # 清除缓存
        if group_id in group_data_cache:
            del group_data_cache[group_id]
        invalidate_groups_cache()
        
        # 显示删除结果
        await update.callback_query.edit_message_text(
            f"⚠️ 群组彻底删除完成\n\n"
            f"群组：{group_name}\n"
            f"删除图片：{total_images}张\n\n"
            f"❌ 整个群组目录已删除\n"
            f"❌ 群组已从系统中移除\n"
            f"❌ 需要重新使用/upde激活群组\n"
            f"❌ 操作不可逆",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
            ])
        )
        
    except Exception as e:
        logger.error(f"彻底删除群组失败: {e}")
        await update.callback_query.edit_message_text(
            f"❌ 彻底删除群组失败：{str(e)}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
            ])
        )

async def handle_cleanup_group(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """清理指定群组的图片 - 原子性操作，同时删除JSON数据和所有文件"""
    try:
        # 加载群组数据获取群组名称
        group_data = load_group_data(group_id)
        group_name = group_data.get('group_name', group_id)
        
        # 获取群组目录路径
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
        deleted_files = 0
        deleted_batches = 0
        
        # 原子性清理操作：先收集所有需要删除的文件和目录
        files_to_delete = []
        dirs_to_delete = []
        
        if os.path.exists(group_dir):
            # 遍历群组目录，收集所有文件和批次目录
            for item in os.listdir(group_dir):
                item_path = os.path.join(group_dir, item)
                
                if os.path.isfile(item_path):
                    # 收集图片文件
                    if item.endswith(('.jpg', '.jpeg', '.png', '.gif', '.webp','.mp4','.svg','.ico')):
                        files_to_delete.append(item_path)
                elif os.path.isdir(item_path):
                    # 收集批次目录及其内部文件
                    if item.startswith('batch_'):
                        # 先收集批次目录内的所有文件
                        for batch_file in os.listdir(item_path):
                            batch_file_path = os.path.join(item_path, batch_file)
                            if os.path.isfile(batch_file_path):
                                files_to_delete.append(batch_file_path)
                        # 然后收集批次目录本身
                        dirs_to_delete.append(item_path)
        
        # 执行原子性删除操作
        try:
            # 删除所有文件
            for file_path in files_to_delete:
                try:
                    os.remove(file_path)
                    deleted_files += 1
                except Exception as e:
                    logger.error(f"删除文件失败 {file_path}: {e}")
                    raise e  # 如果删除失败，抛出异常进行回滚
            
            # 删除所有批次目录
            for dir_path in dirs_to_delete:
                try:
                    os.rmdir(dir_path)  # 删除空目录
                    deleted_batches += 1
                except Exception as e:
                    logger.error(f"删除目录失败 {dir_path}: {e}")
                    raise e  # 如果删除失败，抛出异常进行回滚
            
            # 重置群组JSON数据为初始状态，但保留激活状态和授权信息
            initial_data = {
                "group_id": group_id,
                "group_name": group_name,
                "is_active": group_data.get('is_active', False),  # 保留激活状态
                "batches": {},
                "total_images": 0,
                "authorized_users": group_data.get('authorized_users', []),  # 保留授权用户列表
                "created_time": group_data.get('created_time', datetime.now().isoformat()),  # 保留创建时间
                "last_updated": datetime.now().isoformat(),
                "activated_by": group_data.get('activated_by'),  # 保留激活者信息
                "activation_time": group_data.get('activation_time')  # 保留激活时间
            }
            save_group_data(group_id, initial_data)
            
            # 清理内存缓存
            if group_id in group_data_cache:
                del group_data_cache[group_id]
            
            # 显示清理成功信息
            await update.callback_query.edit_message_text(
                f"✅ 清理完成\n"
                f"群组: {group_name}\n"
                f"删除图片: {deleted_files} 张\n"
                f"删除批次: {deleted_batches} 个\n"
                f"JSON数据已重置",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回清理菜单", callback_data="cleanup_images")],
                    [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
                ])
            )
            
        except Exception as delete_error:
            # 删除操作失败，记录错误但不进行回滚（因为部分删除可能已经成功）
            logger.error(f"清理操作部分失败: {delete_error}")
            await update.callback_query.edit_message_text(
                f"⚠️ 清理部分完成\n"
                f"群组: {group_name}\n"
                f"删除图片: {deleted_files} 张\n"
                f"删除批次: {deleted_batches} 个\n"
                f"部分操作失败，请检查日志",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回清理菜单", callback_data="cleanup_images")],
                    [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
                ])
            )
        
    except Exception as e:
        logger.error(f"清理群组失败: {e}")
        await update.callback_query.edit_message_text(
            f"❌ 清理失败: {str(e)}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="cleanup_images")]])
        )

async def handle_cleanup_delete_all_groups(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """彻底删除所有群组 - 删除整个群组目录结构"""
    try:
        accessible_groups = get_accessible_groups(update.effective_user.id)
        total_deleted_images = 0
        deleted_groups = 0
        failed_groups = 0
        
        for group in accessible_groups:
            group_id = group['group_id']
            group_name = group.get('group_name', group_id)
            total_images = group.get('total_images', 0)
            group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
            
            try:
                # 彻底删除整个群组目录
                if os.path.exists(group_dir):
                    import shutil
                    shutil.rmtree(group_dir)
                
                # 清除缓存
                if group_id in group_data_cache:
                    del group_data_cache[group_id]
                
                total_deleted_images += total_images
                deleted_groups += 1
                logger.info(f"群组 {group_name} 彻底删除完成: {total_images} 张图片")
                
            except Exception as group_error:
                failed_groups += 1
                logger.error(f"删除群组 {group_name} 失败: {group_error}")
                continue  # 继续处理下一个群组
        
        # 清除群组缓存
        invalidate_groups_cache()
        
        # 显示删除结果
        if failed_groups == 0:
            await update.callback_query.edit_message_text(
                f"⚠️ 全部群组彻底删除完成\n\n"
                f"删除群组: {deleted_groups} 个\n"
                f"删除图片: {total_deleted_images} 张\n\n"
                f"❌ 所有群组目录已删除\n"
                f"❌ 所有群组已从系统中移除\n"
                f"❌ 需要重新使用/upde激活群组\n"
                f"❌ 操作不可逆",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )
        else:
            await update.callback_query.edit_message_text(
                f"⚠️ 删除部分完成\n"
                f"成功删除: {deleted_groups} 个群组\n"
                f"失败群组: {failed_groups} 个\n"
                f"删除图片: {total_deleted_images} 张\n"
                f"请检查日志了解失败原因",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回管理界面", callback_data="back_to_private")]
                ])
            )
        
    except Exception as e:
        logger.error(f"删除所有群组失败: {e}")
        await update.callback_query.edit_message_text(
            f"❌ 删除失败: {str(e)}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="cleanup_images")]])
        )

async def handle_cleanup_all_groups(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """清理所有群组的图片 - 原子性操作，同时删除JSON数据和所有文件"""
    try:
        accessible_groups = get_accessible_groups(update.effective_user.id)
        total_deleted_files = 0
        total_deleted_batches = 0
        cleaned_groups = 0
        failed_groups = 0
        
        for group in accessible_groups:
            group_id = group['group_id']
            group_name = group.get('group_name', group_id)
            group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
            
            try:
                # 收集当前群组需要删除的文件和目录
                files_to_delete = []
                dirs_to_delete = []
                
                if os.path.exists(group_dir):
                    # 遍历群组目录，收集所有文件和批次目录
                    for item in os.listdir(group_dir):
                        item_path = os.path.join(group_dir, item)
                        
                        if os.path.isfile(item_path):
                            # 收集图片文件
                            if item.endswith(('.jpg', '.jpeg', '.png', '.gif')):
                                files_to_delete.append(item_path)
                        elif os.path.isdir(item_path):
                            # 收集批次目录及其内部文件
                            if item.startswith('batch_'):
                                # 先收集批次目录内的所有文件
                                for batch_file in os.listdir(item_path):
                                    batch_file_path = os.path.join(item_path, batch_file)
                                    if os.path.isfile(batch_file_path):
                                        files_to_delete.append(batch_file_path)
                                # 然后收集批次目录本身
                                dirs_to_delete.append(item_path)
                
                # 执行当前群组的删除操作
                group_deleted_files = 0
                group_deleted_batches = 0
                
                # 删除所有文件
                for file_path in files_to_delete:
                    try:
                        os.remove(file_path)
                        group_deleted_files += 1
                        total_deleted_files += 1
                    except Exception as e:
                        logger.error(f"删除文件失败 {file_path}: {e}")
                        raise e
                
                # 删除所有批次目录
                for dir_path in dirs_to_delete:
                    try:
                        os.rmdir(dir_path)  # 删除空目录
                        group_deleted_batches += 1
                        total_deleted_batches += 1
                    except Exception as e:
                        logger.error(f"删除目录失败 {dir_path}: {e}")
                        raise e
                
                # 重置群组JSON数据为初始状态，但保留激活状态和授权信息
                group_data = load_group_data(group_id)
                initial_data = {
                    "group_id": group_id,
                    "group_name": group_name,
                    "is_active": group_data.get('is_active', False),  # 保留激活状态
                    "batches": {},
                    "total_images": 0,
                    "authorized_users": group_data.get('authorized_users', []),  # 保留授权用户列表
                    "created_time": group_data.get('created_time', datetime.now().isoformat()),  # 保留创建时间
                    "last_updated": datetime.now().isoformat(),
                    "activated_by": group_data.get('activated_by'),  # 保留激活者信息
                    "activation_time": group_data.get('activation_time')  # 保留激活时间
                }
                save_group_data(group_id, initial_data)
                
                # 清理内存缓存
                if group_id in group_data_cache:
                    del group_data_cache[group_id]
                
                cleaned_groups += 1
                logger.info(f"群组 {group_name} 清理完成: {group_deleted_files} 文件, {group_deleted_batches} 批次")
                
            except Exception as group_error:
                failed_groups += 1
                logger.error(f"清理群组 {group_name} 失败: {group_error}")
                continue  # 继续处理下一个群组
        
        # 显示清理结果
        if failed_groups == 0:
            await update.callback_query.edit_message_text(
                f"✅ 全部清理完成\n"
                f"清理群组: {cleaned_groups} 个\n"
                f"删除图片: {total_deleted_files} 张\n"
                f"删除批次: {total_deleted_batches} 个\n"
                f"JSON数据已重置",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回清理菜单", callback_data="cleanup_images")],
                    [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
                ])
            )
        else:
            await update.callback_query.edit_message_text(
                f"⚠️ 清理部分完成\n"
                f"成功清理: {cleaned_groups} 个群组\n"
                f"失败群组: {failed_groups} 个\n"
                f"删除图片: {total_deleted_files} 张\n"
                f"删除批次: {total_deleted_batches} 个\n"
                f"请检查日志了解失败原因",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔙 返回清理菜单", callback_data="cleanup_images")],
                    [InlineKeyboardButton("🏠 返回主菜单", callback_data="back_to_private")]
                ])
            )
        
    except Exception as e:
        logger.error(f"清理所有群组失败: {e}")
        await update.callback_query.edit_message_text(
            f"❌ 清理失败: {str(e)}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回", callback_data="cleanup_images")]])
        )

# ================== 群组支付命令 /pay ==================

async def handle_pay_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理 /pay 命令 - 显示发送菜单"""
    try:
        logger.info(f"收到 /pay 命令，用户ID: {update.effective_user.id}")
        
        chat_id = update.effective_chat.id
        group_id = str(chat_id)
        
        # 检查是否在群组中使用
        if update.effective_chat.type not in ["group", "supergroup"]:
            logger.warning(f"用户 {update.effective_user.id} 在非群组环境中使用 /pay 命令")
            await update.message.reply_text("❌ 请在群组中使用 /pay 命令。")
            return
        
        logger.info(f"检查群组 {group_id} 的激活状态")
        
        # 检查群组目录是否存在，如果存在则认为群组已激活
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
        if not os.path.exists(group_dir):
            # 群组目录不存在，说明群组从未被激活
            logger.warning(f"群组 {group_id} 目录不存在，未激活")
            await update.message.reply_text(
                "❌ 群组未激活，请先使用 /upde 命令激活群组。"
            )
            return
        
        # 群组目录存在，加载群组数据
        group_data = load_group_data(group_id)
        
        # 处理数据迁移和激活状态设置
        data_updated = False
        
        # 情况1: 数据为空（数据文件不存在），但目录存在，则初始化为激活状态
        if not group_data:
            logger.info(f"群组 {group_id} 目录存在但数据文件缺失，初始化为激活状态")
            # 确保目录结构存在并初始化数据文件
            ensure_group_directory(group_id)
            # 重新加载数据
            group_data = load_group_data(group_id)
            # 设置为激活状态
            group_data["is_active"] = True
            group_data["group_name"] = update.effective_chat.title or f"群组 {group_id}"
            data_updated = True
            logger.info(f"群组 {group_id} 已自动设置为激活状态")
        
        # 情况2: 数据存在但缺少 is_active 字段（旧版本数据迁移）
        elif "is_active" not in group_data:
            logger.info(f"群组 {group_id} 数据文件缺少 is_active 字段，执行数据迁移")
            # 优先检查旧版本的 activated 字段
            if group_data.get("activated", False):
                group_data["is_active"] = True
                logger.info(f"群组 {group_id} 检测到旧版本激活标记，设置为激活状态")
            # 如果有批次数据或图片数据，说明群组曾经被激活过，设置为激活状态
            elif group_data.get("batches") or group_data.get("total_images", 0) > 0:
                group_data["is_active"] = True
                logger.info(f"群组 {group_id} 检测到历史数据，自动设置为激活状态")
            else:
                # 如果没有任何数据，设置为未激活状态
                group_data["is_active"] = False
                logger.info(f"群组 {group_id} 无历史数据，设置为未激活状态")
            
            # 确保其他必要字段存在
            if "group_name" not in group_data:
                group_data["group_name"] = update.effective_chat.title or f"群组 {group_id}"
            if "authorized_users" not in group_data:
                group_data["authorized_users"] = []
            
            data_updated = True
        
        # 保存更新的数据
        if data_updated:
            save_group_data(group_id, group_data)
            logger.info(f"群组 {group_id} 数据已更新并保存")
        
        # 检查激活状态
        if not group_data.get("is_active", False):
            logger.warning(f"群组 {group_id} 未激活")
            await update.message.reply_text(
                "❌ 群组未激活，请先使用 /upde 命令激活群组。"
            )
            return
        
        logger.info(f"群组 {group_id} 已激活，显示主导航菜单")
        
        # 显示主导航菜单
        await show_main_navigation_menu(update, context, group_id)
    except Exception as e:
        logger.error(f"处理 /pay 命令时发生错误: {e}", exc_info=True)
        try:
            await update.message.reply_text("❌ 处理命令时发生错误，请稍后重试。")
        except Exception as reply_error:
            logger.error(f"发送错误消息失败: {reply_error}")

# ================== 主导航菜单 ==================

async def show_main_navigation_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """显示主导航菜单，包含发送模式选择"""
    keyboard = [
        [InlineKeyboardButton("多张发送 📸", callback_data=f"batch_mode_{group_id}")],
        [InlineKeyboardButton("单张发送 🖼️", callback_data=f"single_mode_{group_id}")],
        [InlineKeyboardButton("🔙 返回", callback_data=f"view_group_detail_{group_id}")]
    ]
    
    # 获取图片统计信息 - 使用文件系统扫描确保准确性
    group_data = load_group_data(group_id)
    total_images = get_total_images(group_id)  # 直接扫描文件系统
    total_batches = get_total_batches(group_id)  # 直接扫描文件系统
    group_name = group_data.get("group_name", f"群组 {group_id}")
    
    # 同步更新group_data中的统计信息
    if group_data.get("total_images", 0) != total_images:
        group_data["total_images"] = total_images
        save_group_data(group_id, group_data)
        logger.info(f"群组 {group_id} 图片统计已同步: {total_images} 张图片")
    
    text = (f"📊 {group_name} 图片库统计\n"
           f"总图片数: {total_images}\n"
           f"批次数量: {total_batches}\n\n"
           f"请选择发送模式：")
    
    # 根据调用方式选择回复方法
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))

# ================== 多张发送界面（5张一组 + 完整导航）==================

async def show_batch_navigation(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id, batch_num=1):
    """显示多张发送导航界面，支持批次浏览"""
    # 使用文件系统扫描获取准确的批次数量
    total_batches = get_total_batches(group_id)
    batch_key = f"batch_{batch_num:03d}"
    
    # 检查批次是否存在（通过文件系统检查）
    group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
    batch_dir = os.path.join(group_dir, batch_key)
    
    if not os.path.exists(batch_dir) or batch_num > total_batches or batch_num < 1:
        await update.callback_query.edit_message_text(
            f"❌ 批次 {batch_num} 不存在。\n当前共有 {total_batches} 个批次。",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回主菜单", callback_data=f"back_main_{group_id}")]])
        )
        return
    
    # 获取批次中的图片文件
    image_files = glob.glob(os.path.join(batch_dir, "*.jpg"))
    image_files.sort()  # 确保图片按顺序排列
    images = [os.path.basename(f) for f in image_files]
    
    # 生成图片预览按钮（最多5张，每行3个）
    keyboard = []
    for i in range(0, min(5, len(images)), 3):
        row = []
        for j in range(i, min(i+3, min(5, len(images)))):  # 确保不超过5张
            row.append(InlineKeyboardButton(f"图片{j+1}", callback_data=f"preview_{batch_num}_{j}"))
        keyboard.append(row)
    
    # 导航按钮行
    nav_buttons = []
    if batch_num > 1:
        nav_buttons.append(InlineKeyboardButton("⬅️ 上一组", callback_data=f"prev_batch_{group_id}_{batch_num-1}"))
    if batch_num < total_batches:
        nav_buttons.append(InlineKeyboardButton("➡️ 下一组", callback_data=f"next_batch_{group_id}_{batch_num+1}"))
    
    if nav_buttons:
        keyboard.append(nav_buttons)
    
    # 功能按钮行
    keyboard.append([
        InlineKeyboardButton("📤 发送这组", callback_data=f"send_batch_{group_id}_{batch_num}"),
        InlineKeyboardButton("🔙 返回菜单", callback_data=f"back_main_{group_id}")
    ])
    
    # 获取批次目录的创建时间
    try:
        batch_create_time = datetime.fromtimestamp(os.path.getctime(batch_dir)).strftime("%Y-%m-%d %H:%M")
    except:
        batch_create_time = "未知"
    
    text = (f"📸 多张发送模式\n"
           f"批次 {batch_num}/{total_batches} - 共 {len(images)} 张图片\n"
           f"创建时间: {batch_create_time}")
    
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    
    # 更新用户状态
    set_user_state(update.effective_user.id, group_id, batch_num, None)

# ================== 单张发送界面（完整导航）==================

async def show_single_navigation(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id, image_index=0):
    """显示单张发送导航界面，支持逐张浏览"""
    # 获取所有图片列表
    all_images = get_all_images(group_id)
    
    if not all_images:
        await update.callback_query.edit_message_text(
            "❌ 没有可用的图片。",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回主菜单", callback_data=f"back_main_{group_id}")]])
        )
        return
    
    # 确保索引在有效范围内
    if image_index >= len(all_images):
        image_index = len(all_images) - 1
    elif image_index < 0:
        image_index = 0
    
    current_image = all_images[image_index]
    
    # 构建导航键盘
    keyboard = []
    nav_buttons = []
    
    # 导航按钮
    if image_index > 0:
        nav_buttons.append(InlineKeyboardButton("⬅️ 上一张", callback_data=f"prev_single_{group_id}_{image_index-1}"))
    
    if image_index < len(all_images) - 1:
        nav_buttons.append(InlineKeyboardButton("➡️ 下一张", callback_data=f"next_single_{group_id}_{image_index+1}"))
    
    if nav_buttons:
        keyboard.append(nav_buttons)
    
    # 功能按钮
    keyboard.append([
        InlineKeyboardButton("📤 发送这张", callback_data=f"send_single_{group_id}_{image_index}"),
        InlineKeyboardButton("🔙 返回菜单", callback_data=f"back_main_{group_id}")
    ])
    
    text = (f"🖼️ 单张发送模式\n"
           f"图片 {image_index+1}/{len(all_images)}")
    
    # 发送文本消息（不显示图片预览）
    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    else:
        await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard))
    
    # 更新用户状态
    set_user_state(update.effective_user.id, group_id, None, image_index)

# ================== 图片发送功能（完整版）==================

async def send_batch_images(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id, batch_num):
    """发送批次图片到群组"""
    batch_data = get_batch_data(group_id, batch_num)
    
    if not batch_data or not batch_data.get("images"):
        await update.callback_query.answer("❌ 该批次没有图片可发送。", show_alert=True)
        return
    
    # 创建媒体组（当前批次的图片，最多5张）
    media_group = []
    images = batch_data["images"][:5]  # 每个批次最多5张图片
    
    try:
        for i, image_path in enumerate(images):
            if os.path.exists(image_path):
                media_group.append(InputMediaPhoto(media=open(image_path, 'rb')))
            else:
                logger.warning(f"图片文件不存在: {image_path}")
        
        if not media_group:
            await update.callback_query.answer("❌ 没有有效的图片文件。", show_alert=True)
            return
        
        # 发送到群组
        sent_messages = await context.bot.send_media_group(
            chat_id=group_id,
            media=media_group
        )
        
        # 添加延迟避免Flood control错误
        await asyncio.sleep(0.5)
        
        # 发送菜单按钮消息
        total_batches = get_total_batches(group_id)
        next_batch = batch_num + 1
        
        keyboard = []
        # 添加导航按钮
        nav_buttons = []
        if batch_num > 1:
            nav_buttons.append(InlineKeyboardButton("⬅️ 上一组", callback_data=f"prev_batch_{group_id}_{batch_num}"))
        if next_batch <= total_batches:
            nav_buttons.append(InlineKeyboardButton("➡️ 下一组", callback_data=f"next_batch_{group_id}_{batch_num}"))
        if nav_buttons:
            keyboard.append(nav_buttons)
        
        # 添加功能按钮
        keyboard.append([
            InlineKeyboardButton("📤 发送下一组", callback_data=f"send_batch_{group_id}_{next_batch}" if next_batch <= total_batches else f"batch_mode_{group_id}"),
            InlineKeyboardButton("🔙 返回菜单", callback_data=f"back_to_menu_{group_id}")
        ])
        
        # 发送菜单消息
        menu_message = await context.bot.send_message(
            chat_id=group_id,
            text=f"📸 第 {batch_num}/{total_batches} 组图片已发送",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        # 记录发送信息 - 将tuple转换为list后拼接
        all_messages = list(sent_messages) + [menu_message]
        record_sent_images(group_id, batch_num, all_messages)
        
        # 启动自动删除计时器（10分钟后删除）
        asyncio.create_task(auto_delete_images(group_id, all_messages, images))
        
        await update.callback_query.answer("✅ 图片发送成功！", show_alert=True)
        
    except Exception as e:
        logger.error(f"发送批次图片失败: {e}")
        await update.callback_query.answer("❌ 发送失败，请重试。", show_alert=True)

async def send_single_image(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id, image_index):
    """发送单张图片到群组"""
    image_path = get_single_image_path(group_id, image_index)
    
    if not image_path or not os.path.exists(image_path):
        await update.callback_query.answer("❌ 图片不存在。", show_alert=True)
        return
    
    try:
        # 发送图片到群组
        sent_message = await context.bot.send_photo(
            chat_id=group_id,
            photo=open(image_path, 'rb')
        )
        
        # 添加延迟以避免Flood control错误
        await asyncio.sleep(0.5)  # 500毫秒延迟
        
        # 发送菜单按钮消息
        total_images = get_total_images(group_id)
        next_image = image_index + 1
        
        keyboard = []
        # 添加导航按钮
        nav_buttons = []
        if image_index > 0:
            nav_buttons.append(InlineKeyboardButton("⬅️ 上一张", callback_data=f"prev_single_{group_id}_{image_index}"))
        if next_image < total_images:
            nav_buttons.append(InlineKeyboardButton("➡️ 下一张", callback_data=f"next_single_{group_id}_{image_index}"))
        if nav_buttons:
            keyboard.append(nav_buttons)
        
        # 添加功能按钮
        keyboard.append([
            InlineKeyboardButton("📤 发送下一张", callback_data=f"send_single_{group_id}_{next_image}" if next_image < total_images else f"single_mode_{group_id}"),
            InlineKeyboardButton("🔙 返回菜单", callback_data=f"back_to_menu_{group_id}")
        ])
        
        # 发送菜单消息
        menu_message = await context.bot.send_message(
            chat_id=group_id,
            text=f"🖼️ 第 {image_index + 1}/{total_images} 张已发送",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        # 记录发送信息
        record_sent_single_image(group_id, image_index, [sent_message, menu_message])
        
        # 启动自动删除计时器（10分钟后删除）
        asyncio.create_task(auto_delete_single_image(group_id, [sent_message, menu_message], image_path))
        
        await update.callback_query.answer("✅ 发送成功！", show_alert=True)
        
    except Exception as e:
        logger.error(f"发送单张图片失败: {e}")
        await update.callback_query.answer("❌ 发送失败，请重试。", show_alert=True)

# ================== 发送成功后导航更新 ==================

async def handle_send_success(update: Update, context: ContextTypes.DEFAULT_TYPE, 
                            group_id, send_type, current_index):
    """处理发送成功后的导航更新"""
    user_id = update.effective_user.id
    
    if send_type == 'batch':
        # 检查是否有下一组
        total_batches = get_total_batches(group_id)
        next_batch = current_index + 1
        
        # 显示发送进度
        progress_msg = f"📊 已发送 {current_index}/{total_batches} 组"
        
        if next_batch <= total_batches:
            # 显示下一组
            await show_batch_navigation(update, context, group_id, next_batch)
            await update.callback_query.answer(f"✅ 发送成功！{progress_msg}", show_alert=True)
        else:
            # 所有批次发送完成，返回主菜单
            await show_main_navigation_menu(update, context, group_id)
            await update.callback_query.answer(f"🎉 所有图片组已发送完成！{progress_msg}", show_alert=True)
    
    elif send_type == 'single':
        # 检查是否有下一张
        total_images = get_total_images(group_id)
        next_image = current_index + 1
        
        # 显示发送进度
        progress_msg = f"📊 已发送 {current_index + 1}/{total_images} 张"
        
        if next_image < total_images:
            # 显示下一张
            await show_single_navigation(update, context, group_id, next_image)
            await update.callback_query.answer(f"✅ 发送成功！{progress_msg}", show_alert=True)
        else:
            # 所有图片发送完成，返回主菜单
            await show_main_navigation_menu(update, context, group_id)
            await update.callback_query.answer(f"🎉 所有图片已发送完成！{progress_msg}", show_alert=True)

# ================== 自动删除机制 ==================

async def auto_delete_images(group_id, sent_messages, image_paths, delay_minutes=10):
    """10分钟后自动删除已发送的图片消息"""
    await asyncio.sleep(delay_minutes * 60)
    
    try:
        # 删除Telegram消息
        for message in sent_messages:
            try:
                await message.delete()
            except Exception as e:
                logger.warning(f"删除消息失败: {e}")
        
        logger.info(f"群组 {group_id} 的批次图片已自动删除")
        
    except Exception as e:
        logger.error(f"自动删除批次图片失败: {e}")

async def auto_delete_single_image(group_id, sent_message, image_path, delay_minutes=10):
    """10分钟后自动删除已发送的单张图片消息"""
    await asyncio.sleep(delay_minutes * 60)
    
    try:
        # 删除Telegram消息
        await sent_message.delete()
        logger.info(f"群组 {group_id} 的单张图片已自动删除")
        
    except Exception as e:
        logger.error(f"自动删除单张图片失败: {e}")

# ================== 发送记录功能 ==================

def record_sent_images(group_id, batch_num, sent_messages):
    """记录批次图片发送信息"""
    group_data = load_group_data(group_id)
    
    # 检查sent_records字段是否存在且为正确类型（字典）
    if "sent_records" not in group_data:
        group_data["sent_records"] = {}
    elif isinstance(group_data["sent_records"], list):
        # 如果sent_records是列表类型，转换为字典类型
        group_data["sent_records"] = {}
        logger.info(f"群组 {group_id} 的sent_records字段已从列表转换为字典")
    
    # 记录发送信息
    group_data["sent_records"][f"batch_{batch_num:03d}"] = {
        "sent_time": datetime.now().isoformat(),
        "message_count": len(sent_messages),
        "message_ids": [msg.message_id for msg in sent_messages]
    }
    
    save_group_data(group_id, group_data)

def record_sent_single_image(group_id, image_index, sent_messages):
    """记录单张图片发送信息"""
    group_data = load_group_data(group_id)
    
    # 检查sent_records字段是否存在且为正确类型（字典）
    if "sent_records" not in group_data:
        group_data["sent_records"] = {}
    elif isinstance(group_data["sent_records"], list):
        # 如果sent_records是列表类型，转换为字典类型
        group_data["sent_records"] = {}
        logger.info(f"群组 {group_id} 的sent_records字段已从列表转换为字典")
    
    # 处理消息列表或单个消息对象
    if isinstance(sent_messages, list):
        # 如果是消息列表，记录第一个消息（图片消息）的ID
        message_id = sent_messages[0].message_id if sent_messages else None
    else:
        # 如果是单个消息对象，直接获取message_id
        message_id = sent_messages.message_id
    
    # 记录发送信息
    group_data["sent_records"][f"single_{image_index}"] = {
        "sent_time": datetime.now().isoformat(),
        "message_id": message_id
    }
    
    save_group_data(group_id, group_data)

# ================== 状态管理函数 ==================

def set_user_state(user_id, group_id, batch_num, image_index):
    """设置用户导航状态"""
    user_states[user_id] = {
        'group_id': group_id,
        'current_batch': batch_num,
        'current_image': image_index,
        'last_action': 'batch' if batch_num else 'single',
        'timestamp': datetime.now().isoformat()
    }

def get_user_state(user_id):
    """获取用户当前状态"""
    return user_states.get(user_id, {})

def clear_user_state(user_id):
    """清除用户状态"""
    if user_id in user_states:
        del user_states[user_id]

# ================== 管理员直接发送功能 ==================

async def handle_show_activation_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """显示群组激活帮助信息"""
    query = update.callback_query
    user_id = query.from_user.id
    
    # 验证管理员权限
    if not is_admin(user_id):
        try:
            await query.edit_message_text("❌ 您没有权限使用此功能。")
        except Exception as e:
            logger.error(f"编辑消息失败: {e}")
            await query.message.reply_text("❌ 您没有权限使用此功能。")
        return
    
    help_text = (
        "📖 **群组激活帮助指南**\n\n"
        "🔧 **如何激活新群组：**\n"
        "1️⃣ 将机器人添加到目标群组\n"
        "2️⃣ 确保机器人有发送消息权限\n"
        "3️⃣ 在群组中发送 `/upde` 命令\n"
        "4️⃣ 机器人会自动创建群组目录和配置\n\n"
        "💡 **激活成功后：**\n"
        "• 群组会出现在管理界面中\n"
        "• 可以上传和管理该群组的图片\n"
        "• 群组成员可以使用 `/pay` 命令浏览图片\n\n"
        "⚠️ **注意事项：**\n"
        "• 只有管理员可以激活群组\n"
        "• 每个群组需要单独激活\n"
        "• 激活后的群组数据会持久保存\n\n"
        "🔄 **重新激活已删除的群组：**\n"
        "如果误删了群组目录，只需重新执行激活步骤即可"
    )
    
    keyboard = [
        [InlineKeyboardButton("🔙 返回管理面板", callback_data="back_to_private")]
    ]
    
    try:
        await query.edit_message_text(
            help_text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
    except Exception as e:
        logger.error(f"编辑消息失败: {e}")
        try:
            await query.message.reply_text(
                help_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        except Exception as e2:
            logger.error(f"发送新消息也失败: {e2}")

async def handle_admin_direct_send(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """管理员直接发送图片到群组"""
    user_id = update.effective_user.id
    
    if not is_admin(user_id):
        await update.callback_query.answer("❌ 权限不足。", show_alert=True)
        return
    
    # 显示所有群组列表供选择
    accessible_groups = get_accessible_groups(user_id)
    
    keyboard = []
    for group in accessible_groups:
        keyboard.append([
            InlineKeyboardButton(
                f"📁 {group['group_name']} ({group['total_images']}张)", 
                callback_data=f"admin_select_group_{group['group_id']}"
            )
        ])
    
    keyboard.append([InlineKeyboardButton("🔙 返回", callback_data="back_to_private")])
    
    await update.callback_query.edit_message_text(
        "🚀 管理员直接发送\n请选择目标群组：",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ================== 完整的回调查询处理 ==================

async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理所有InlineKeyboard回调查询"""
    query = update.callback_query
    data = query.data
    user_id = query.from_user.id
    chat_type = query.message.chat.type  # 获取聊天类型
    
    # 定义只能在私聊中使用的功能
    private_only_callbacks = [
        "upload_images", "view_all_groups", "cleanup_images", "show_groups", 
        "back_to_private", "admin_direct_send", "cleanup_all_groups",
        "cleanup_data_select", "cleanup_delete_select", "back_to_cleanup"
    ]
    
    # 定义只能在私聊中使用的回调前缀
    private_only_prefixes = [
        "upload_to_group_", "view_group_detail_", "cleanup_group_", "admin_select_group_",
        "cleanup_data_group_confirm_", "cleanup_delete_group_confirm_", 
        "cleanup_data_group_", "cleanup_delete_group_"
    ]
    
    try:
        await query.answer()  # 消除等待状态
        
        # 验证聊天类型：私聊管理功能只能在私聊中使用
        if chat_type != "private":
            # 检查是否为私聊专用功能
            is_private_only = (data in private_only_callbacks or 
                             any(data.startswith(prefix) for prefix in private_only_prefixes))
            
            if is_private_only:
                await query.answer("❌ 此功能只能在私聊中使用", show_alert=True)
                return
        
        # 批次模式导航
        if data.startswith('batch_mode_'):
            group_id = data.split('_')[-1]
            await show_batch_navigation(update, context, group_id, 1)
            
        # 单张模式导航
        elif data.startswith('single_mode_'):
            group_id = data.split('_')[-1]
            await show_single_navigation(update, context, group_id, 0)
            
        # 上一批次
        elif data.startswith('prev_batch_'):
            parts = data.split('_')
            group_id, batch_num = parts[2], int(parts[3])
            await show_batch_navigation(update, context, group_id, batch_num)
            
        # 下一批次
        elif data.startswith('next_batch_'):
            parts = data.split('_')
            group_id, batch_num = parts[2], int(parts[3])
            await show_batch_navigation(update, context, group_id, batch_num)
            
        # 上一张图片
        elif data.startswith('prev_single_'):
            parts = data.split('_')
            group_id, image_index = parts[2], int(parts[3])
            await show_single_navigation(update, context, group_id, image_index)
            
        # 下一张图片
        elif data.startswith('next_single_'):
            parts = data.split('_')
            group_id, image_index = parts[2], int(parts[3])
            await show_single_navigation(update, context, group_id, image_index)
            
        # 发送批次
        elif data.startswith('send_batch_'):
            parts = data.split('_')
            group_id, batch_num = parts[2], int(parts[3])
            await send_batch_images(update, context, group_id, batch_num)
            
        # 发送单张
        elif data.startswith('send_single_'):
            parts = data.split('_')
            group_id, image_index = parts[2], int(parts[3])
            await send_single_image(update, context, group_id, image_index)
            
        # 返回主菜单
        elif data.startswith('back_main_'):
            group_id = data.split('_')[-1]
            await show_main_navigation_menu(update, context, group_id)
            
        # 选择群组
        elif data.startswith('select_group_'):
            group_id = data.split('_')[-1]
            await show_main_navigation_menu(update, context, group_id)
            
        # 管理员功能
        elif data == "admin_direct_send":
            await handle_admin_direct_send(update, context)
        elif data.startswith("admin_select_group_"):
            group_id = data.replace("admin_select_group_", "")
            await show_main_navigation_menu(update, context, group_id)
            
        # 群组中的导航按钮处理
        elif data.startswith('prev_single_'):
            parts = data.split('_')
            group_id, current_index = parts[2], int(parts[3])
            prev_index = current_index - 1
            if prev_index >= 0:
                await send_single_image(update, context, group_id, prev_index)
        elif data.startswith('next_single_'):
            parts = data.split('_')
            group_id, current_index = parts[2], int(parts[3])
            next_index = current_index + 1
            total_images = get_total_images(group_id)
            if next_index < total_images:
                await send_single_image(update, context, group_id, next_index)
        elif data.startswith('back_to_menu_'):
            group_id = data.replace("back_to_menu_", "")
            await show_main_navigation_menu(update, context, group_id)
            
        # 处理其他回调
        elif data == "upload_images":
            await handle_upload_images(update, context)
        elif data == "view_all_groups":
            await handle_view_all_groups(update, context)
        elif data == "cleanup_images":
            await handle_cleanup_images(update, context)
        elif data == "show_groups":
            await handle_view_all_groups(update, context)  # show_groups 和 view_all_groups 功能相同
        elif data == "back_to_private":
            await show_private_menu_callback(update, context)
        elif data.startswith("upload_to_group_"):
            group_id = data.replace("upload_to_group_", "")
            await handle_upload_to_group(update, context, group_id)
        elif data.startswith("view_group_detail_"):
            group_id = data.replace("view_group_detail_", "")
            await handle_view_group_detail(update, context, group_id)
        elif data.startswith("cleanup_group_"):
            group_id = data.replace("cleanup_group_", "")
            await handle_cleanup_group(update, context, group_id)
        elif data == "cleanup_all_groups":
            await handle_cleanup_all_groups(update, context)
        # 新增清理功能回调处理
        elif data == "cleanup_data_all_groups":
            await handle_cleanup_all_groups(update, context)
        elif data == "cleanup_delete_all_groups":
            await handle_cleanup_delete_all_groups(update, context)
        elif data == "cleanup_data_select":
            await handle_cleanup_data_select(update, context)
        elif data == "cleanup_delete_select":
            await handle_cleanup_delete_select(update, context)
        elif data.startswith("cleanup_data_group_confirm_"):
            group_id = data.replace("cleanup_data_group_confirm_", "")
            await handle_cleanup_data_group_confirm(update, context, group_id)
        elif data.startswith("cleanup_delete_group_confirm_"):
            group_id = data.replace("cleanup_delete_group_confirm_", "")
            await handle_cleanup_delete_group_confirm(update, context, group_id)
        elif data.startswith("cleanup_data_group_"):
            group_id = data.replace("cleanup_data_group_", "")
            await handle_cleanup_data_group(update, context, group_id)
        elif data.startswith("cleanup_delete_group_"):
            group_id = data.replace("cleanup_delete_group_", "")
            await handle_cleanup_delete_group(update, context, group_id)
        elif data == "back_to_cleanup":
            await handle_cleanup_images(update, context)
        elif data == "show_activation_help":
            await handle_show_activation_help(update, context)
            
    except Exception as e:
        logger.error(f"处理回调查询失败: {e}")
        await query.answer("❌ 操作失败，请重试。", show_alert=True)

# ================== 模块注册函数 ==================

def register_image_handlers(application):
    """注册图片发送模块的所有处理器到主应用"""
    
    try:
        # 初始化系统
        init_image_system()
        logger.info("图片发送系统初始化成功")
        
        # 注册命令处理器
        application.add_handler(CommandHandler("upde", handle_upde_command))
        logger.info("注册 /upde 命令处理器")
        
        application.add_handler(CommandHandler("pay", handle_pay_command))
        logger.info("注册 /pay 命令处理器")
        
        application.add_handler(CommandHandler("done", handle_upload_done))
        logger.info("注册 /done 命令处理器")
        
        application.add_handler(CommandHandler("cancel", handle_upload_cancel))
        logger.info("注册 /cancel 命令处理器")
        
        # 注册新的 /ikun 命令处理器（管理界面入口）
        application.add_handler(CommandHandler("ikun", handle_ikun_command))
        logger.info("注册 /ikun 命令处理器（管理界面入口）")
        
        # 注册智能回调路由器（替代原有的分散式回调处理器）
        from callback_router import register_smart_router
        register_smart_router(application)
        logger.info("注册智能回调路由器（统一处理所有回调）")
        
        # 图片处理器已移至智能路由器统一管理
        # handle_photo_upload 函数保留供路由器调用
        logger.info("图片处理器已移至智能路由器统一管理")
        
        # 移除原有的私聊消息自动响应处理器
        # 现在只有 /ikun 命令可以进入管理界面
        logger.info("已移除私聊消息自动响应处理器，现在只有 /ikun 命令可以进入管理界面")
        
        logger.info("图片发送模块所有处理器注册完成")
        
    except Exception as e:
        logger.error(f"图片发送模块处理器注册失败: {e}")
        raise

# ================== 模块导出 ==================

__all__ = [
    'register_image_handlers',
    'init_image_system',
    'handle_upde_command',
    'handle_pay_command',
    'handle_callback_query'
]