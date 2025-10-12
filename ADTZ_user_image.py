# -*- coding: utf-8 -*-
"""
授权用户专用图片管理模块 - ADTZ_user_image.py
基于现有 image_sender.py 架构，实现严格的权限隔离和功能限制
专为授权用户设计，确保只能访问和操作自己被授权的群组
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

# 权限验证函数将在需要时动态导入，避免循环导入问题

# 从image_sender导入必要的数据管理函数和配置
from image_sender import (
    BASE_DIR, GROUP_DATA_FILE, 
    load_group_data, save_group_data,
    ensure_group_directory, init_group_data_file,
    get_total_batches, get_total_images,
    user_states, current_batch, batch_timers,
    group_data_cache, invalidate_groups_cache
)

# 加载环境变量
load_dotenv()

# 初始化日志记录器
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ================== 授权用户专用权限验证系统 ==================

def check_user_authorization(user_id):
    """
    检查用户是否为授权用户（非管理员）
    
    Args:
        user_id: 用户ID
        
    Returns:
        bool: 是否为授权用户
    """
    # 动态导入避免循环导入
    import bot
    
    # 机器人所有者拥有完整管理权限，不使用此模块
    if user_id == bot.AUTHOR_ID:
        return False
    
    # 获取用户有权限的群组列表
    authorized_groups = bot.get_authorized_groups_for_user(user_id)
    
    # 如果有授权群组，则为授权用户
    return len(authorized_groups) > 0

def get_user_accessible_groups(user_id):
    """
    获取授权用户可访问的群组列表（带详细信息）
    只返回用户自己激活的群组，排除管理员激活的群组
    
    Args:
        user_id: 用户ID
        
    Returns:
        list: 用户可访问的群组信息列表（仅包含用户自己激活的群组）
    """
    # 动态导入避免循环导入
    import bot
    
    # 关键修复：直接检查所有群组，找出用户自己激活的群组
    # 这样可以避免依赖authorized_users字段的不一致问题
    accessible_groups = []
    
    # 获取所有群组数据，检查activated_by字段
    try:
        # 遍历所有可能的群组目录
        import os
        payimgs_dir = os.path.join(os.path.dirname(__file__), 'payimgs')
        
        if os.path.exists(payimgs_dir):
            for item in os.listdir(payimgs_dir):
                if item.startswith('group_'):
                    # 提取群组ID
                    group_id = item.replace('group_', '')
                    
                    try:
                        group_data = load_group_data(group_id)
                        
                        # 检查是否为用户自己激活的群组
                        activated_by = group_data.get('activated_by')
                        if activated_by == user_id:
                            # 这是用户自己激活的群组，添加到可访问列表
                            group_info = {
                                'group_id': group_id,
                                'group_name': group_data.get('group_name', f'群组 {group_id}'),
                                'total_images': get_total_images(group_id),
                                'total_batches': get_total_batches(group_id),
                                'is_active': group_data.get('is_active', False),
                                'last_updated': group_data.get('last_updated', '未知'),
                                'activated_by': activated_by
                            }
                            accessible_groups.append(group_info)
                    except Exception as e:
                        # 跳过无法加载的群组数据
                        continue
    except Exception as e:
        # 如果无法访问目录，回退到原有逻辑
        pass
    
    return accessible_groups

def verify_group_access(user_id, group_id):
    """
    验证用户对特定群组的访问权限
    授权用户只能访问自己激活的群组
    
    Args:
        user_id: 用户ID
        group_id: 群组ID
        
    Returns:
        bool: 是否有访问权限（只检查是否为用户自己激活的群组）
    """
    try:
        # 关键修复：直接检查activated_by字段，简化权限验证逻辑
        # 这样可以避免依赖authorized_users字段的不一致问题
        group_data = load_group_data(group_id)
        activated_by = group_data.get('activated_by')
        
        # 只允许访问用户自己激活的群组
        return activated_by == user_id
    except Exception:
        # 如果无法加载群组数据，拒绝访问
        return False

# ================== 授权用户专用命令处理器 ==================

async def handle_ikun_user_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理 /ikun_user 命令 - 授权用户专用入口
    """
    user_id = update.effective_user.id
    chat_type = update.effective_chat.type
    
    # 只在私聊中响应
    if chat_type != "private":
        return
    
    # 检查是否为授权用户
    if not check_user_authorization(user_id):
        await update.message.reply_text(
            "❌ 您没有授权用户权限\n"
            "请联系管理员获取授权后再使用此功能"
        )
        return
    
    # 显示授权用户控制面板
    await show_user_control_panel(update, context)

async def show_user_control_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    显示授权用户控制面板
    """
    user_id = update.effective_user.id
    
    # 获取用户可访问的群组
    accessible_groups = get_user_accessible_groups(user_id)
    
    # 构建控制面板菜单
    keyboard = [
        [InlineKeyboardButton("📤 上传图片", callback_data="user_upload_images")],
        [InlineKeyboardButton("🗑️ 清理群组图片", callback_data="user_cleanup_images")]
    ]
    
    # 显示群组统计信息
    total_groups = len(accessible_groups)
    total_images = sum(group['total_images'] for group in accessible_groups)
    
    message_text = (
        "🔐 **授权用户模式** - 图片管理控制面板\n\n"
        f" **权限统计**\n"
        f"• 可访问群组：{total_groups} 个\n"
        f"• 总图片数量：{total_images} 张\n\n"
        f"请选择要执行的操作："
    )
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    if update.callback_query:
        await update.callback_query.edit_message_text(
            message_text, 
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
    else:
        await update.message.reply_text(
            message_text, 
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )

# ================== 授权用户专用上传功能 ==================

async def handle_user_upload_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户的图片上传请求
    """
    user_id = update.effective_user.id
    
    # 验证权限
    if not check_user_authorization(user_id):
        await update.callback_query.answer("❌ 权限不足", show_alert=True)
        return
    
    # 获取用户可访问的群组
    accessible_groups = get_user_accessible_groups(user_id)
    
    if not accessible_groups:
        await update.callback_query.edit_message_text(
            "❌ 您没有可访问的群组\n请联系管理员获取群组授权",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")
            ]])
        )
        return
    
    # 显示可选择的群组列表
    keyboard = []
    for group in accessible_groups:
        # 只显示已激活的群组
        if group['is_active']:
            keyboard.append([
                InlineKeyboardButton(
                    f"📁 {group['group_name']} ({group['total_images']}张)",
                    callback_data=f"user_upload_to_{group['group_id']}"
                )
            ])
    
    if not keyboard:
        await update.callback_query.edit_message_text(
            "❌ 没有可用的激活群组\n请联系管理员激活群组后再试",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")
            ]])
        )
        return
    
    keyboard.append([InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")])
    
    await update.callback_query.edit_message_text(
        "📤 **授权用户上传模式**\n\n"
        "请选择要上传图片的群组：\n"
        "⚠️ 只显示您有权限且已激活的群组",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_user_upload_to_group(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """
    处理授权用户上传图片到指定群组
    采用与image_sender.py一致的上传方式
    """
    user_id = update.effective_user.id
    logger.info(f"🎯 授权用户 {user_id} 选择上传到群组 {group_id}")
    
    # 验证用户对该群组的权限
    if not verify_group_access(user_id, group_id):
        await update.callback_query.answer("❌ 您没有访问该群组的权限", show_alert=True)
        return
    
    # 确保群组目录存在
    ensure_group_directory(group_id)
    
    # 设置用户状态为上传模式（与image_sender.py保持一致）
    user_states[user_id] = {
        'action': 'user_uploading',
        'mode': 'uploading',  # 添加mode字段以保持兼容性
        'group_id': group_id,
        'uploaded_files': [],
        'timestamp': datetime.now().isoformat()
    }
    logger.info(f"✅ 已设置授权用户 {user_id} 为上传模式，目标群组: {group_id}")
    
    group_data = load_group_data(group_id)
    group_name = group_data.get('group_name', f'群组 {group_id}')
    
    await update.callback_query.edit_message_text(
        f"📤 **授权用户上传模式**\n\n"
        f"📁 目标群组：{group_name}\n"
        f"📊 当前图片数：{get_total_images(group_id)} 张\n\n"
        f"请发送图片文件（支持批量上传）\n"
        f"发送完成后，请发送 /done 完成上传\n"
        f"或发送 /cancel 取消上传",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 返回群组选择", callback_data="user_upload_images")]]),
        parse_mode='Markdown'
    )

# ================== 授权用户专用清理功能 ==================

async def handle_user_cleanup_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户的图片清理请求
    """
    user_id = update.effective_user.id
    
    # 验证权限
    if not check_user_authorization(user_id):
        await update.callback_query.answer("❌ 权限不足", show_alert=True)
        return
    
    # 获取用户可访问的群组
    accessible_groups = get_user_accessible_groups(user_id)
    
    if not accessible_groups:
        await update.callback_query.edit_message_text(
            "❌ 您没有可访问的群组\n请联系管理员获取群组授权",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")
            ]])
        )
        return
    
    # 显示可清理的群组列表
    keyboard = []
    for group in accessible_groups:
        # 只显示有图片的群组
        if group['total_images'] > 0:
            keyboard.append([
                InlineKeyboardButton(
                    f"🗑️ {group['group_name']} ({group['total_images']}张)",
                    callback_data=f"user_cleanup_group_{group['group_id']}"
                )
            ])
    
    if not keyboard:
        await update.callback_query.edit_message_text(
            "ℹ️ 没有需要清理的群组\n所有可访问的群组都没有图片数据",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")
            ]])
        )
        return
    
    keyboard.append([InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")])
    
    await update.callback_query.edit_message_text(
        "🗑️ **授权用户清理模式**\n\n"
        "请选择要清理图片的群组：\n"
        "⚠️ 只显示您有权限且有图片数据的群组\n"
        "⚠️ 清理后群组保持激活状态，无需重新激活",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_user_cleanup_group_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """
    确认清理指定群组的图片数据
    """
    user_id = update.effective_user.id
    
    # 验证用户对该群组的权限
    if not verify_group_access(user_id, group_id):
        await update.callback_query.answer("❌ 您没有访问该群组的权限", show_alert=True)
        return
    
    group_data = load_group_data(group_id)
    group_name = group_data.get('group_name', f'群组 {group_id}')
    total_images = get_total_images(group_id)
    total_batches = get_total_batches(group_id)
    
    keyboard = [
        [InlineKeyboardButton("✅ 确认清理", callback_data=f"user_cleanup_execute_{group_id}")],
        [InlineKeyboardButton("❌ 取消", callback_data="user_cleanup_images")],
        [InlineKeyboardButton("🔙 返回控制面板", callback_data="user_back_to_panel")]
    ]
    
    await update.callback_query.edit_message_text(
        f"⚠️ **确认清理操作**\n\n"
        f"📁 群组：{group_name}\n"
        f"📊 将清理：{total_images} 张图片，{total_batches} 个批次\n\n"
        f"🔄 **清理内容：**\n"
        f"• 删除所有图片文件\n"
        f"✅ **保持状态：**\n"
        f"• 群组保持激活状态\n"
        f"• 无需重新激活\n"
        f"• /pay后正常显示\n\n"
        f"❗ **此操作不可撤销，请确认！**",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode='Markdown'
    )

async def handle_user_cleanup_execute(update: Update, context: ContextTypes.DEFAULT_TYPE, group_id):
    """
    执行授权用户的群组清理操作
    """
    user_id = update.effective_user.id
    
    # 验证用户对该群组的权限
    if not verify_group_access(user_id, group_id):
        await update.callback_query.answer("❌ 您没有访问该群组的权限", show_alert=True)
        return
    
    try:
        # 加载群组数据
        group_data = load_group_data(group_id)
        group_name = group_data.get('group_name', f'群组 {group_id}')
        
        # 删除所有图片文件和批次目录
        group_dir = os.path.join(BASE_DIR, f"group_{group_id}")
        if os.path.exists(group_dir):
            # 删除所有批次目录
            batch_dirs = glob.glob(os.path.join(group_dir, "batch_*"))
            deleted_batches = 0
            deleted_images = 0
            
            for batch_dir in batch_dirs:
                if os.path.isdir(batch_dir):
                    # 统计图片数量
                    image_files = glob.glob(os.path.join(batch_dir, "*.jpg"))
                    deleted_images += len(image_files)
                    
                    # 删除批次目录及其内容
                    import shutil
                    shutil.rmtree(batch_dir)
                    deleted_batches += 1
        
        # 重置群组JSON数据，保留激活状态和授权信息
        initial_data = {
            "group_id": group_id,
            "group_name": group_name,
            "batches": {},
            "total_images": 0,
            "created_at": group_data.get("created_at", datetime.now().isoformat()),
            "last_updated": datetime.now().isoformat()
        }
        
        # 保留激活状态和授权信息
        if "is_active" in group_data:
            initial_data["is_active"] = group_data["is_active"]
        if "authorized_users" in group_data:
            initial_data["authorized_users"] = group_data["authorized_users"]
        if "created_time" in group_data:
            initial_data["created_time"] = group_data["created_time"]
        if "activated_by" in group_data:
            initial_data["activated_by"] = group_data["activated_by"]
        if "activation_time" in group_data:
            initial_data["activation_time"] = group_data["activation_time"]
        
        # 保存重置后的数据
        save_group_data(group_id, initial_data)
        
        # 清理缓存
        invalidate_groups_cache()
        if group_id in group_data_cache:
            del group_data_cache[group_id]
        
        # 清理用户状态
        if user_id in user_states:
            del user_states[user_id]
        if user_id in current_batch:
            del current_batch[user_id]
        if user_id in batch_timers:
            batch_timers[user_id].cancel()
            del batch_timers[user_id]
        
        logger.info(f"授权用户 {user_id} 清理群组 {group_id} 成功：删除 {deleted_images} 张图片，{deleted_batches} 个批次")
        
        keyboard = [
            [InlineKeyboardButton("🔙 返回清理选择", callback_data="user_cleanup_images")],
            [InlineKeyboardButton("🏠 返回控制面板", callback_data="user_back_to_panel")]
        ]
        
        await update.callback_query.edit_message_text(
            f"✅ **清理完成**\n\n"
            f"📁 群组：{group_name}\n"
            f"🗑️ 已删除：{deleted_images} 张图片\n"
            f"📦 已删除：{deleted_batches} 个批次\n\n"
            f"✅ **状态保持：**\n"
            f"• 群组保持激活状态\n"
            f"• 授权信息已保留\n"
            f"• 可以立即重新上传图片\n"
            f"• /pay命令正常显示",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )
        
    except Exception as e:
        logger.error(f"授权用户 {user_id} 清理群组 {group_id} 失败: {str(e)}", exc_info=True)
        
        keyboard = [
            [InlineKeyboardButton("🔄 重试", callback_data=f"user_cleanup_execute_{group_id}")],
            [InlineKeyboardButton("🔙 返回", callback_data="user_cleanup_images")]
        ]
        
        await update.callback_query.edit_message_text(
            f"❌ **清理失败**\n\n"
            f"错误信息：{str(e)}\n\n"
            f"请重试或联系管理员处理",
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode='Markdown'
        )

# ================== 授权用户专用图片上传处理 ==================

async def handle_user_photo_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户的图片上传
    采用与image_sender.py一致的处理方式
    """
    user_id = update.effective_user.id
    logger.info(f"📸 收到授权用户 {user_id} 的图片上传请求")
    
    # 检查用户状态（与image_sender.py保持一致的检查逻辑）
    user_state = user_states.get(user_id, {})
    logger.info(f"🔍 用户状态: {user_state}")
    
    # 检查是否是授权用户的上传模式
    if user_state.get('action') != 'user_uploading' or user_state.get('mode') != 'uploading':
        logger.info(f"❌ 用户 {user_id} 不在授权用户上传模式")
        return
    
    group_id = user_state.get('group_id')
    if not group_id:
        return
    
    # 验证用户对该群组的权限
    if not verify_group_access(user_id, group_id):
        await update.message.reply_text("❌ 您没有访问该群组的权限")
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
            f"/cancel 取消上传"
        )
        
        logger.info(f"授权用户 {user_id} 上传图片到群组 {group_id}，批次 {batch_key}，编号 {image_num}")
        
    except Exception as e:
        logger.error(f"授权用户 {user_id} 图片上传失败: {str(e)}", exc_info=True)
        await update.message.reply_text("❌ 图片上传失败，请重试。")

async def handle_user_upload_done(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户完成上传
    采用与image_sender.py一致的处理方式
    """
    user_id = update.effective_user.id
    logger.info(f"✅ 授权用户 {user_id} 请求完成上传")
    
    # 检查用户状态
    user_state = user_states.get(user_id, {})
    if user_state.get('action') != 'user_uploading' or user_state.get('mode') != 'uploading':
        if update.callback_query:
            await update.callback_query.answer("❌ 没有进行中的上传任务", show_alert=True)
        else:
            await update.message.reply_text("❌ 您当前没有进行图片上传")
        return
    
    group_id = user_state.get('group_id')
    uploaded_files = user_state.get('uploaded_files', [])
    
    # 验证用户对该群组的权限
    if not verify_group_access(user_id, group_id):
        if update.callback_query:
            await update.callback_query.answer("❌ 您没有访问该群组的权限", show_alert=True)
        else:
            await update.message.reply_text("❌ 您没有访问该群组的权限")
        return
    
    if not uploaded_files:
        if update.callback_query:
            await update.callback_query.answer("❌ 没有上传任何图片", show_alert=True)
        else:
            await update.message.reply_text("❌ 您还没有上传任何图片")
        return
    
    try:
        # 加载群组数据
        group_data = load_group_data(group_id)
        
        # 按批次组织文件（与image_sender.py保持一致的逻辑）
        batches_to_add = {}
        
        # 获取现有最大批次编号
        existing_batches = group_data.get("batches", {})
        max_batch_num = 0
        for batch_key in existing_batches.keys():
            if batch_key.startswith("batch_"):
                try:
                    batch_num = int(batch_key.split("_")[1])
                    max_batch_num = max(max_batch_num, batch_num)
                except (IndexError, ValueError):
                    continue
        
        # 处理上传的文件，按批次分组（每批次5张）
        for i, file_path in enumerate(uploaded_files):
            batch_offset = i // 5
            current_batch_num = max_batch_num + batch_offset + 1
            batch_key = f"batch_{current_batch_num:03d}"
            
            if batch_key not in batches_to_add:
                batches_to_add[batch_key] = []
            
            # 获取文件名（从路径中提取）
            filename = os.path.basename(file_path)
            
            batches_to_add[batch_key].append({
                'filename': filename,
                'path': file_path
            })
        
        # 更新群组数据
        if "batches" not in group_data:
            group_data["batches"] = {}
        
        # 添加新批次到群组数据（与image_sender.py保持一致的数据结构）
        for batch_key, files in batches_to_add.items():
            group_data["batches"][batch_key] = {
                'files': files,
                'count': len(files),
                'total': len(files),  # 添加total字段以保持兼容性
                'created_at': datetime.now().isoformat()
            }
        
        # 重新计算总图片数量（与image_sender.py保持一致）
        total_images = sum(batch.get('total', batch.get('count', 0)) for batch in group_data["batches"].values())
        group_data["total"] = total_images  # 使用total字段与image_sender.py保持一致
        group_data["last_updated"] = datetime.now().isoformat()
        
        # 保存群组数据
        save_group_data(group_id, group_data)
        
        # 清理用户状态
        del user_states[user_id]
        if user_id in current_batch:
            del current_batch[user_id]
        
        # 清理缓存
        invalidate_groups_cache()
        if group_id in group_data_cache:
            del group_data_cache[group_id]
        
        group_name = group_data.get('group_name', f'群组 {group_id}')
        uploaded_count = len(uploaded_files)
        batch_count = len(batches_to_add)
        
        # 生成批次范围信息
        batch_numbers = sorted([int(k.split('_')[1]) for k in batches_to_add.keys()])
        if len(batch_numbers) == 1:
            batch_range = f"批次 {batch_numbers[0]:03d}"
        else:
            batch_range = f"批次 {batch_numbers[0]:03d}-{batch_numbers[-1]:03d}"
        
        logger.info(f"授权用户 {user_id} 完成上传到群组 {group_id}：{uploaded_count} 张图片，{batch_count} 个批次")
        
        keyboard = [
            [InlineKeyboardButton("📤 继续上传", callback_data=f"user_upload_to_{group_id}")],
            [InlineKeyboardButton("🔙 返回群组选择", callback_data="user_upload_images")],
            [InlineKeyboardButton("🏠 返回控制面板", callback_data="user_back_to_panel")]
        ]
        
        message_text = (
            f"✅ **上传完成**\n\n"
            f"📁 群组：{group_name}\n"
            f"📊 本次上传：{uploaded_count} 张图片\n"
            f"📦 {batch_range}\n"
            f"📈 群组总计：{total_images} 张图片\n\n"
            f"🎉 所有图片已成功保存并整理！"
        )
        
        if update.callback_query:
            await update.callback_query.edit_message_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        else:
            await update.message.reply_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        
    except Exception as e:
        logger.error(f"授权用户 {user_id} 完成上传失败: {str(e)}", exc_info=True)
        
        keyboard = [
            [InlineKeyboardButton("🔄 重试", callback_data="user_upload_done")],
            [InlineKeyboardButton("❌ 取消", callback_data="user_upload_cancel")]
        ]
        
        error_text = (
            f"❌ **上传处理失败**\n\n"
            f"错误信息：{str(e)}\n\n"
            f"请重试或联系管理员处理"
        )
        
        if update.callback_query:
            await update.callback_query.edit_message_text(
                error_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        else:
            await update.message.reply_text(
                error_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )

async def handle_user_upload_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户取消上传
    采用与image_sender.py一致的处理方式
    """
    user_id = update.effective_user.id
    logger.info(f"❌ 授权用户 {user_id} 请求取消上传")
    
    # 检查用户状态
    user_state = user_states.get(user_id, {})
    if user_state.get('action') != 'user_uploading' or user_state.get('mode') != 'uploading':
        if update.callback_query:
            await update.callback_query.answer("❌ 没有进行中的上传任务", show_alert=True)
        else:
            await update.message.reply_text("❌ 您当前没有进行图片上传")
        return
    
    group_id = user_state.get('group_id')
    uploaded_files = user_state.get('uploaded_files', [])
    
    try:
        # 删除已上传的文件（与image_sender.py保持一致的清理逻辑）
        deleted_count = 0
        deleted_batches = set()
        
        for file_path in uploaded_files:
            if os.path.exists(file_path):
                try:
                    os.remove(file_path)
                    deleted_count += 1
                    
                    # 记录批次目录以便后续清理
                    batch_dir = os.path.dirname(file_path)
                    deleted_batches.add(batch_dir)
                    
                except Exception as e:
                    logger.warning(f"删除文件失败 {file_path}: {e}")
        
        # 清理空的批次目录
        for batch_dir in deleted_batches:
            try:
                if os.path.exists(batch_dir) and not os.listdir(batch_dir):
                    os.rmdir(batch_dir)
                    logger.info(f"清理空批次目录: {batch_dir}")
            except Exception as e:
                logger.warning(f"清理批次目录失败 {batch_dir}: {e}")
        
        # 清除用户状态
        del user_states[user_id]
        
        logger.info(f"授权用户 {user_id} 取消上传，删除了 {deleted_count} 个文件")
        
        keyboard = [
            [InlineKeyboardButton("📤 重新上传", callback_data=f"user_upload_to_{group_id}")],
            [InlineKeyboardButton("🔙 返回群组选择", callback_data="user_upload_images")],
            [InlineKeyboardButton("🏠 返回控制面板", callback_data="user_back_to_panel")]
        ]
        
        message_text = (
            f"❌ **上传已取消**\n\n"
            f"🗑️ 已删除：{deleted_count} 个临时文件\n\n"
            f"💡 您可以重新开始上传或返回选择其他群组"
        )
        
        if update.callback_query:
            await update.callback_query.edit_message_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        else:
            await update.message.reply_text(
                message_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        
    except Exception as e:
        logger.error(f"授权用户 {user_id} 取消上传失败: {str(e)}", exc_info=True)
        
        keyboard = [
            [InlineKeyboardButton("🔙 返回群组选择", callback_data="user_upload_images")],
            [InlineKeyboardButton("🏠 返回控制面板", callback_data="user_back_to_panel")]
        ]
        
        error_text = (
            f"❌ **取消上传失败**\n\n"
            f"错误信息：{str(e)}\n\n"
            f"请手动清理或联系管理员处理"
        )
        
        if update.callback_query:
            await update.callback_query.edit_message_text(
                error_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )
        else:
            await update.message.reply_text(
                error_text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown'
            )

# ================== 授权用户专用回调处理器 ==================

async def handle_user_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理授权用户专用的回调查询
    """
    query = update.callback_query
    data = query.data
    user_id = update.effective_user.id
    
    # 验证是否为授权用户
    if not check_user_authorization(user_id):
        await query.answer("❌ 权限不足", show_alert=True)
        return
    
    try:
        await query.answer()
        
        # 控制面板相关
        if data == "user_back_to_panel":
            await show_user_control_panel(update, context)
        
        # 上传功能相关
        elif data == "user_upload_images":
            await handle_user_upload_images(update, context)
        elif data.startswith("user_upload_to_"):
            group_id = data.replace("user_upload_to_", "")
            await handle_user_upload_to_group(update, context, group_id)
        elif data == "user_upload_done":
            await handle_user_upload_done(update, context)
        elif data == "user_upload_cancel":
            await handle_user_upload_cancel(update, context)
        
        # 清理功能相关
        elif data == "user_cleanup_images":
            await handle_user_cleanup_images(update, context)
        elif data.startswith("user_cleanup_group_"):
            group_id = data.replace("user_cleanup_group_", "")
            await handle_user_cleanup_group_confirm(update, context, group_id)
        elif data.startswith("user_cleanup_execute_"):
            group_id = data.replace("user_cleanup_execute_", "")
            await handle_user_cleanup_execute(update, context, group_id)
        
        # 处理无效的回调数据
        else:
            logger.warning(f"授权用户 {user_id} 发送了无效的回调数据: {data}")
            await query.answer("❌ 无效的操作", show_alert=True)
        
    except Exception as e:
        logger.error(f"授权用户回调处理失败: {str(e)}", exc_info=True)
        await query.answer("❌ 处理失败，请重试", show_alert=True)

# ================== 模块注册函数 ==================

def register_user_handlers(application):
    """
    注册授权用户专用的命令处理器
    
    Args:
        application: Telegram应用实例
    """
    # 注册命令处理器
    application.add_handler(CommandHandler("ikun_user", handle_ikun_user_command))
    
    # /done 和 /cancel 命令已由智能路由器统一管理，无需重复注册
    logger.info("/done 和 /cancel 命令已由智能路由器统一管理")
    
    # 图片处理器已移至智能路由器统一管理
    # handle_user_photo_upload 函数保留供路由器调用
    
    # 回调处理器已由智能路由器统一管理，无需单独注册
    logger.info("授权用户专用处理器注册完成（包含/done和/cancel命令，由智能路由器管理）")

# ================== 模块导出 ==================

__all__ = [
    'register_user_handlers',
    'check_user_authorization',
    'get_user_accessible_groups',
    'verify_group_access',
    'handle_ikun_user_command'
]