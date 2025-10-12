# -*- coding: utf-8 -*-
import logging
import json
import os
import re
import platform
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN, getcontext
from datetime import datetime, timedelta
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz
# 导入账单下载模块
from bill_download import handle_bill_download
# 导入图片发送模块
from image_sender import register_image_handlers
# 导入授权用户专用模块
from ADTZ_user_image import register_user_handlers
# 导入增强版智能回调路由器（支持高并发）
from callback_router_enhanced import register_smart_router
from dotenv import load_dotenv
load_dotenv()
# ==== 配置区 ====
AUTHOR_ID = int(os.getenv("AUTHAPP_IDCQCNY"))  # 👇替换为你的数字ID，确保转换为整数类型进行正确比较
BOT_TOKEN = os.getenv("TOKEN_Telegram_bot")  # 👇替换为机器人Token
YOUR_CONTACT = "https://t.me/CGSSSC"  # 👇替换为你的联系方式
# ================

# ==== 系统配置 ====
TIMEZONE = "Asia/Shanghai"
DATA_FILE = "finance_data.json"
getcontext().rounding = ROUND_HALF_UP

# 跨平台时区设置
tz = pytz.timezone(TIMEZONE)
if platform.system() != 'Windows':
    import time

    os.environ['TZ'] = TIMEZONE
    time.tzset()
# ================

# ==== 日志配置 ====
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)


# ================

# ==== 模式管理 ====

def get_display_mode(chat_id):
    """获取当前显示模式：rmb(人民币模式) 或 rate(汇率模式)"""
    group = get_group_data(chat_id)
    return group.get("display_mode", "rmb")  # 默认为人民币模式

def set_display_mode(chat_id, mode):
    """设置显示模式"""
    group = get_group_data(chat_id)
    group["display_mode"] = mode
    save_data(group_data)

def get_exchange_rate_for_mode(chat_id, mode):
    """根据模式获取对应的汇率"""
    group = get_group_data(chat_id)
    if mode == "rate":
        # 汇率模式：使用汇率模式专用汇率
        return Decimal(group.get("exchange_rate", "8"))
    else:
        # 人民币模式：使用人民币模式专用汇率
        return Decimal(group.get("exchange_rate_rmb", "7.38"))

def format_amount_with_mode(amount, exchange_rate, mode):
    """根据模式格式化金额显示"""
    if mode == "rate":
        # 汇率模式：显示人民币金额 = USDT等值，使用截断取整
        usdt_value = Decimal(amount) / Decimal(exchange_rate)
        return f"{amount} = {usdt_value.quantize(Decimal('0.00'), rounding=ROUND_DOWN)}U"
    else:
        # 人民币模式：只显示人民币金额
        return f"{amount}元"
# ================

# ==== 键盘布局 ====
def get_keyboard(chat_id=None):
    """获取键盘布局，根据聊天类型显示不同按钮"""
    # 基础按钮，所有用户都能看到
    keyboard = [
        [KeyboardButton("🆘 联系客服"), KeyboardButton("📊 实时账单")],
        [KeyboardButton("📥 下载账单"), KeyboardButton("⚠️ 删除账单")]
    ]
    
    # 在群聊中显示"👤 操作人"按钮，在私聊中不显示
    if chat_id and chat_id < 0:  # 群聊的chat_id为负数
        keyboard.append([KeyboardButton("👤 操作人"), KeyboardButton("🔄 切换模式")])
    else:  # 私聊
        keyboard.append([KeyboardButton("🔄 切换模式")])
    
    keyboard.append([KeyboardButton("/start")])
    
    return ReplyKeyboardMarkup(
        keyboard=keyboard,
        resize_keyboard=True
    )

# ================

# ==== 正则表达式 ====
INCOME_PATTERN = r'^\+\d+\.?\d*(?:-\d+\.?\d*%?)?$'  # 匹配 +100 或 +100-5%
OUTCOME_PATTERN = r'^-\d+\.?\d*$'  # 匹配 -50
RATE_PATTERN = r'^汇率\s*(\d+\.?\d*)$'  # 匹配 汇率7.38
RATE_INCREASE_PATTERN = r'^汇率\+(\d+\.?\d*)$'  # 匹配 汇率+0.2
RATE_DECREASE_PATTERN = r'^汇率-(\d+\.?\d*)$'  # 匹配 汇率-0.2
FEE_PATTERN = r'^费率\s*(\d+\.?\d*)$'  # 匹配 费率6
DURATION_PATTERN = r'^(\d+)([dh]?)$'  # 匹配时长格式 3d/12h/72
ADD_OPERATOR_PATTERN = r'^添加\s*(@\w+|\d+)$'  # 匹配 添加 @username
REMOVE_OPERATOR_PATTERN = r'^移除\s*(@\w+|\d+)$'  # 匹配 移除操作员 @username

# ================

# ==== 数据管理 ====
def load_data():
    """加载数据文件"""
    try:
        if not os.path.exists(DATA_FILE):
            return {}

        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"数据加载失败: {str(e)}")
        return {}


def save_data(data):
    """保存数据到文件"""
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"数据保存失败: {str(e)}")


group_data = load_data()


def get_group_data(chat_id):
    """获取群组数据，如果不存在则初始化"""
    chat_str = str(chat_id)
    if chat_str not in group_data:
        group_data[chat_str] = {
            "exchange_rate": "7.38",      # 汇率模式专用汇率
            "exchange_rate_rmb": "7.38",  # 人民币模式专用汇率
            "service_fee": "6.00",        # 手续费率（仅人民币模式使用）
            "current_transactions": [],   # 当前交易记录（兼容旧数据）
            "daily_initial": "0.00",      # 每日初始金额（兼容旧数据）
            "history": {},                # 历史记录（兼容旧数据）
            "operators": [str(AUTHOR_ID)], # 操作员列表
            "temporary_grants": {},       # 临时授权
            "display_mode": "rmb",        # 显示模式：rmb(人民币模式) 或 rate(汇率模式)
            # 新增：模式独立数据
            "rmb_data": {
                "current_transactions": [],  # 人民币模式交易记录
                "daily_initial": "0.00",     # 人民币模式每日初始金额
                "history": {}                # 人民币模式历史记录
            },
            "rate_data": {
                "current_transactions": [],  # 汇率模式交易记录
                "daily_initial": "0.00",     # 汇率模式每日初始金额
                "history": {}                # 汇率模式历史记录
            }
        }
        save_data(group_data)
    
    # 数据迁移：为现有数据添加新字段
    group = group_data[chat_str]
    migration_needed = False
    
    # 迁移1：添加人民币模式汇率字段
    if "exchange_rate_rmb" not in group:
        group["exchange_rate_rmb"] = group.get("exchange_rate", "7.38")
        migration_needed = True
    
    # 迁移2：添加模式独立数据结构
    if "rmb_data" not in group:
        # 将现有数据迁移到人民币模式
        group["rmb_data"] = {
            "current_transactions": group.get("current_transactions", []).copy(),
            "daily_initial": group.get("daily_initial", "0.00"),
            "history": group.get("history", {}).copy()
        }
        migration_needed = True
    
    if "rate_data" not in group:
        # 初始化汇率模式数据（空数据）
        group["rate_data"] = {
            "current_transactions": [],
            "daily_initial": "0.00",
            "history": {}
        }
        migration_needed = True
    
    if migration_needed:
        save_data(group_data)
    
    return group_data[chat_str]

# ================

# ==== 权限检查 ====
def check_permission(chat_id, user_id):
    user_id_str = str(user_id)
    group = get_group_data(chat_id)

    # 检查是否是所有者
    if user_id == AUTHOR_ID:
        return True

    # 检查是否是永久操作员
    if user_id_str in group["operators"]:
        return True

    # 检查是否有有效的临时授权
    grants = group.get("temporary_grants", {})
    user_grant = grants.get(user_id_str)
    if user_grant:
        try:
            expires_at = datetime.fromisoformat(user_grant["expires_at"].replace('Z', '+00:00'))
            return datetime.now(tz) < expires_at
        except:
            return False

    # 检查是否是来自所有者的临时授权
    owner_grants = group_data.get(str(AUTHOR_ID), {}).get("temporary_grants", {})
    owner_grant = owner_grants.get(user_id_str)
    if owner_grant:
        try:
            expires_at = datetime.fromisoformat(owner_grant["expires_at"].replace('Z', '+00:00'))
            if datetime.now(tz) < expires_at:
                # 自动继承所有者的临时授权
                group["temporary_grants"][user_id_str] = owner_grant
                save_data(group_data)
                return True
        except:
            pass

    return False


def check_authorized_user_permission(chat_id, user_id):
    """
    检查授权用户权限 - 专门为授权用户设计的权限检查函数
    授权用户只能访问自己被授权的群组和功能
    
    Args:
        chat_id: 群组ID
        user_id: 用户ID
        
    Returns:
        bool: 是否有权限访问该群组
    """
    user_id_str = str(user_id)
    group = get_group_data(chat_id)
    
    # 检查是否是所有者 - 所有者拥有所有权限
    if user_id == AUTHOR_ID:
        return True
    
    # 检查是否是永久操作员 - 永久操作员拥有所有权限
    if user_id_str in group["operators"]:
        return True
    
    # 检查是否是该群组的授权用户
    authorized_users = group.get("authorized_users", [])
    if user_id_str in authorized_users:
        return True
    
    # 检查是否有有效的临时授权
    grants = group.get("temporary_grants", {})
    user_grant = grants.get(user_id_str)
    if user_grant:
        try:
            expires_at = datetime.fromisoformat(user_grant["expires_at"].replace('Z', '+00:00'))
            return datetime.now(tz) < expires_at
        except:
            return False
    
    # 检查是否是来自所有者的临时授权
    owner_grants = group_data.get(str(AUTHOR_ID), {}).get("temporary_grants", {})
    owner_grant = owner_grants.get(user_id_str)
    if owner_grant:
        try:
            expires_at = datetime.fromisoformat(owner_grant["expires_at"].replace('Z', '+00:00'))
            if datetime.now(tz) < expires_at:
                # 自动继承所有者的临时授权
                group["temporary_grants"][user_id_str] = owner_grant
                save_data(group_data)
                return True
        except:
            pass
    
    return False


def get_authorized_groups_for_user(user_id):
    """
    获取用户有权限访问的所有群组列表
    
    Args:
        user_id: 用户ID
        
    Returns:
        list: 用户有权限访问的群组ID列表
    """
    user_id_str = str(user_id)
    authorized_groups = []
    
    # 如果是所有者，返回所有群组
    if user_id == AUTHOR_ID:
        return list(group_data.keys())
    
    # 遍历所有群组，检查用户权限
    for chat_id, group in group_data.items():
        # 跳过非群组数据
        if not isinstance(group, dict) or "operators" not in group:
            continue
            
        # 检查是否是永久操作员
        if user_id_str in group.get("operators", []):
            authorized_groups.append(chat_id)
            continue
            
        # 检查是否是授权用户
        if user_id_str in group.get("authorized_users", []):
            authorized_groups.append(chat_id)
            continue
            
        # 检查是否有有效的临时授权
        grants = group.get("temporary_grants", {})
        user_grant = grants.get(user_id_str)
        if user_grant:
            try:
                expires_at = datetime.fromisoformat(user_grant["expires_at"].replace('Z', '+00:00'))
                if datetime.now(tz) < expires_at:
                    authorized_groups.append(chat_id)
                    continue
            except:
                pass
    
    return authorized_groups


# ==== 模式数据辅助函数 ====
def get_current_mode_data(chat_id):
    """获取当前模式的数据"""
    group = get_group_data(chat_id)
    display_mode = group.get("display_mode", "rmb")
    
    if display_mode == "rmb":
        return group["rmb_data"]
    else:  # rate模式
        return group["rate_data"]

def set_current_mode_data(chat_id, key, value):
    """设置当前模式的数据"""
    group = get_group_data(chat_id)
    display_mode = group.get("display_mode", "rmb")
    
    if display_mode == "rmb":
        group["rmb_data"][key] = value
    else:  # rate模式
        group["rate_data"][key] = value
    
    save_data(group_data)


# ================

# ==== 金额计算 ====
def safe_calculate(expr):
    allowed_chars = set("0123456789.+-*/% ")
    if not all(c in allowed_chars for c in expr):
        raise ValueError("非法字符")
    expr = expr.replace('%', '/100').replace(' ', '')
    try:
        return Decimal(expr).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
    except:
        raise ValueError("无效计算")

# 修复：处理daily_initial字段的转换，支持字典和字符串格式
def get_daily_initial_value(daily_initial):
    """
    从daily_initial中提取数值，支持字典格式（包含income/outcome）或直接数值格式
    """
    if daily_initial is None:
        # 处理None值，返回0
        return Decimal('0')
    elif isinstance(daily_initial, dict):
        # 如果是字典，使用outcome字段作为初始余额（净余额）
        outcome_value = daily_initial.get('outcome', '0')
        return Decimal(str(outcome_value))
    else:
        # 如果是字符串或直接数值，直接转换
        return Decimal(str(daily_initial))


# ================

# ==== 定时任务 ====
async def carry_over_task():
    now = datetime.now(tz)
    yesterday = now - timedelta(days=1)
    for chat_id in list(group_data.keys()):
        group = group_data[chat_id]
        
        # 对每个模式分别进行结转
        for mode in ["rmb", "rate"]:
            mode_data_key = f"{mode}_data"
            if mode_data_key in group:
                mode_data = group[mode_data_key]
                
                # 计算当前模式的收支，确保sum()返回Decimal类型
                income = sum((Decimal(t.get("actual", "0")) for t in mode_data["current_transactions"] if t.get("type") == "入账"), Decimal('0'))
                outcome = sum((Decimal(t.get("amount", "0")) for t in mode_data["current_transactions"] if t.get("type") == "出账"), Decimal('0'))
                # 修复：使用get_daily_initial_value处理daily_initial字段，支持字典格式
                carry_over = get_daily_initial_value(mode_data["daily_initial"]) + income - outcome

                # 保存历史记录
                mode_data["history"][yesterday.strftime("%Y-%m-%d")] = {
                    "transactions": mode_data["current_transactions"].copy(),
                    "carry_over": str(carry_over),
                    "initial": mode_data["daily_initial"]
                }

                # 清理3天前的历史记录
                three_days_ago = (now - timedelta(days=3)).strftime("%Y-%m-%d")
                mode_data["history"] = {k: v for k, v in mode_data["history"].items() if k >= three_days_ago}
                
                # 重置当日数据
                mode_data["current_transactions"] = []
                mode_data["daily_initial"] = str(carry_over)

        # 清理过期的临时授权
        grants = group.get("temporary_grants", {})
        expired_grants = [
            user_id for user_id, grant in grants.items()
            if datetime.fromisoformat(grant["expires_at"].replace('Z', '+00:00')) < now
        ]
        for user_id in expired_grants:
            del grants[user_id]

    save_data(group_data)
    logger.info("每日结转完成")


# ================

# ==== 群组管理 ====
async def on_new_chat_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理机器人被加入新群组的事件"""
    for member in update.message.new_chat_members:
        if member.id == context.bot.id:  # 如果是机器人自己被加入
            chat_id = update.effective_chat.id
            user_id = update.effective_user.id

            # 初始化群组数据
            group = get_group_data(chat_id)

            # 检查添加者是否有权限
            if not check_permission(chat_id, user_id):
                logger.warning(f"未授权用户 {user_id} 尝试将机器人添加到群组 {chat_id}")
                try:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text=f"⚠️ 您没有权限使用此机器人\n\n请联系管理员授权: {YOUR_CONTACT}",
                        reply_markup=get_keyboard(chat_id)
                    )
                    await context.bot.leave_chat(chat_id)
                    logger.info(f"已离开未授权群组 {chat_id}")
                except Exception as e:
                    logger.error(f"离开群组失败: {str(e)}")
                return

            # 如果是授权用户添加，确保临时授权被继承
            owner_grants = group_data.get(str(AUTHOR_ID), {}).get("temporary_grants", {})
            if str(user_id) in owner_grants:
                group["temporary_grants"][str(user_id)] = owner_grants[str(user_id)]
                save_data(group_data)

            await context.bot.send_message(
                chat_id=chat_id,
                text="✅ 财务机器人已激活！请使用 /start 查看使用说明",
                reply_markup=get_keyboard(chat_id))
            logger.info(f"已加入授权群组 {chat_id}，由用户 {user_id} 添加")


# ================

# ==== 授权管理 ====
async def add_temporary_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """添加临时授权"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以授权临时访问",
                                            reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) < 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/adda @用户名 <时长>\n"
                "示例：\n"
                "• /adda @user1 3d  # 3天\n"
                "• /adda @user2 12h # 12小时\n"
                "• /adda @user3 48   # 48小时(默认单位)",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        duration = "24h" if len(args) < 2 else args[1].lower()

        match = re.match(DURATION_PATTERN, duration)
        if not match:
            await update.message.reply_text(
                "❌ 时长格式错误\n"
                "正确格式：数字+单位（d=天，h=小时）\n"
                "示例：3d、12h、72（默认为小时）",
                reply_markup=get_keyboard(chat_id))
            return

        value = int(match.group(1))
        unit = match.group(2) or "h"

        if unit == "d":
            total_hours = value * 24
            if value > 99999:
                await update.message.reply_text("❌ 最大支持99999天授权",
                                                reply_markup=get_keyboard(chat_id))
                return
        else:
            total_hours = value
            if total_hours > 2399976:
                await update.message.reply_text("❌ 最大支持2399976小时授权",
                                                reply_markup=get_keyboard(chat_id))
                return

        # 用户解析部分
        target_id = None
        target_name = None
        
        try:
            if target.startswith('@'):
                user = await context.bot.get_chat(target)
                target_id = user.id
                target_name = f"@{user.username}" if user.username else user.full_name
            elif target.isdigit():
                target_id = int(target)
                try:
                    user = await context.bot.get_chat(target_id)
                    target_name = f"@{user.username}" if user.username else user.full_name
                except:
                    target_name = str(target_id)
            else:
                await update.message.reply_text("❌ 格式错误\n请输入用户ID或@用户名",
                                                reply_markup=get_keyboard(chat_id))
                return
        except Exception as e:
            logger.error(f"用户解析失败: {str(e)}", exc_info=True)
            await update.message.reply_text(f"❌ 找不到用户: {target}",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 授权处理部分
        try:
            expires_at = (datetime.now(tz) + timedelta(hours=total_hours)).isoformat()

            # 添加到所有者数据
            owner_data = get_group_data(AUTHOR_ID)
            owner_data["temporary_grants"][str(target_id)] = {
                "granted_by": user_id,
                "granted_at": datetime.now(tz).isoformat(),
                "expires_at": expires_at,
                "duration": f"{value}{unit}",
                "total_hours": total_hours
            }

            # 添加到当前群组（如果是私聊）
            if chat_id > 0:
                group_data[str(chat_id)]["temporary_grants"][str(target_id)] = owner_data["temporary_grants"][
                    str(target_id)]

            save_data(group_data)

            time_desc = f"{value}{unit}"
            if unit == "d" or (unit == "h" and total_hours >= 24):
                days = total_hours // 24
                hours = total_hours % 24
                time_desc = f"{days}天{hours}小时" if hours else f"{days}天"

            await update.message.reply_text(
                f"✅ 已授权 {target_name} 临时使用权限 ({time_desc})\n"
                f"到期时间: {datetime.fromisoformat(expires_at.replace('Z', '+00:00')).strftime('%Y-%m-%d %H:%M')}\n\n"
                f"该用户现在可以将机器人添加到群组中使用",
                reply_markup=get_keyboard(chat_id))
        except Exception as e:
            logger.error(f"授权数据处理失败: {str(e)}", exc_info=True)
            await update.message.reply_text(f"❌ 授权处理时出错: {str(e)}",
                                            reply_markup=get_keyboard(chat_id))

    except Exception as e:
        logger.error(f"授权处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 处理授权时出错: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


async def remove_temporary_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """撤销临时授权"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以撤销临时授权",
                                            reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) < 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/subb @用户名 或 /subb 用户ID",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()

        try:
            if target.startswith('@'):
                user = await context.bot.get_chat(target)
                target_id = user.id
                target_name = f"@{user.username}" if user.username else user.full_name
            elif target.isdigit():
                target_id = int(target)
                try:
                    user = await context.bot.get_chat(target_id)
                    target_name = f"@{user.username}" if user.username else user.full_name
                except:
                    target_name = str(target_id)
            else:
                await update.message.reply_text("❌ 格式错误\n请输入用户ID或@用户名",
                                                reply_markup=get_keyboard(chat_id))
                return

            # 从所有群组中移除该用户的临时授权
            removed = False
            for chat_str, group in group_data.items():
                if str(target_id) in group.get("temporary_grants", {}):
                    del group["temporary_grants"][str(target_id)]
                    removed = True

            if removed:
                save_data(group_data)
                await update.message.reply_text(
                    f"✅ 已撤销 {target_name} 的所有临时使用权限",
                    reply_markup=get_keyboard(chat_id))
            else:
                await update.message.reply_text(
                    f"⚠️ {target_name} 没有临时使用权限",
                    reply_markup=get_keyboard(chat_id))
        except Exception as e:
            logger.error(f"撤销授权失败: {str(e)}", exc_info=True)
            await update.message.reply_text(f"❌ 撤销授权失败: {str(e)}",
                                            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"撤销授权处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 处理撤销授权时出错: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


async def list_grants(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """查看授权列表"""
    try:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⚠️ 此命令仅在私聊中可用",
                                            reply_markup=get_keyboard(update.effective_chat.id))
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if user_id != AUTHOR_ID:
            await update.message.reply_text("❌ 只有机器人所有者可以查看授权列表",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 获取所有临时授权用户（从所有者数据）
        owner_data = get_group_data(AUTHOR_ID)
        grants = owner_data.get("temporary_grants", {})

        if not grants:
            await update.message.reply_text("ℹ️ 当前没有临时授权用户",
                                            reply_markup=get_keyboard(chat_id))
            return

        now = datetime.now(tz)
        grant_list = []

        for user_id_str, grant in grants.items():
            try:
                user = await context.bot.get_chat(int(user_id_str))
                display_name = f"@{user.username}" if user.username else user.full_name
                user_name = f"{display_name}"
            except:
                user_name = f"未知用户 (ID: {user_id_str})"

            expires_at = datetime.fromisoformat(grant["expires_at"].replace('Z', '+00:00'))
            remaining = expires_at - now
            hours = max(0, round(remaining.total_seconds() / 3600, 1))

            grant_list.append(
                f"🔹 {user_name} (ID: {user_id_str})\n"
                f"   - 授权时长: {grant['duration']}\n"
                f"   - 剩余时间: {hours}小时\n"
                f"   - 到期时间: {expires_at.strftime('%Y-%m-%d %H:%M')}\n"
                f'═════════════════════\n'
            )

        await update.message.reply_text(
            "📋 临时授权用户列表:\n\n" + "\n".join(grant_list),
            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"列出授权失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 列出授权失败: {str(e)}",
                                        reply_markup=get_keyboard(chat_id))


# ================

# ==== 命令处理 ====
async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user  # 获取发送消息的用户信息
    chat_id = update.effective_chat.id  # 获取聊天ID
    user_id = update.effective_user.id  # 获取用户ID

    # 检查用户是否有权限，如果没有权限则不返回任何响应
    if not check_permission(chat_id, user_id):
        return  # 直接返回，不发送任何消息

    # 根据聊天类型（私聊或群聊）生成不同的欢迎消息
    if update.effective_chat.type == "private":
        welcome_msg = (
            f"👋 欢迎使用财务管理系统，{user.first_name}！\n\n"
            "【基本操作】\n"
            "+1000        入账 (示例)\n"
            "-500         出账 (示例)\n"
            "汇率7.38   设置汇率\n"
            "费率6        设置手续费\n\n"
            "【管理命令】\n"
            "添加 @用户名\n"
            "移除 @用户名\n"
            "/add @用户名  添加操作员\n"
            "/sub @用户名  移除操作员\n"
            "/adda @用户名 时长  临时授权\n"
            "(例: /adda @user1 3d 或 /adda @user2 72h)\n"
            "/subb @用户名 撤销授权\n"
            "/ls 查看所有授权\n\n"
            "【快捷按钮】\n"
            "📊 实时账单 - 查看详细账单\n"
            "👤 操作人 - 查看管理员\n"
            "⚠️ 删除账单 - 清除所有数据\n"
            "📥下载账单 - 可选择三种格式账单\n"
            "🔄切换模式- 切换回U模式\n\n"
            "【高级功能】\n"
            "发送带指令的图片（如描述写'+100'）\n"
            "/ikun 启动发送图片管理菜单\n\n"
            "【客服支持】\n"
            f"遇到问题请联系: {YOUR_CONTACT}"
        )
    else:
        welcome_msg = (
            f"👋你好{user.first_name} ,财务管理系统已就绪！\n\n"
            "【基本命令】\n"
            "+1000   入账\n"
            "-500    出账\n"
            "汇率7.38 设置汇率\n"
            "费率6    设置手续费\n"
            "汇率+0.2 上调汇率\n"
            "汇率-0.2 下调汇率\n"
            "添加 @用户名\n"
            "移除 @用户名\n\n"
            "/upde    激活发图功能"
            "/pay     图片发送菜单\n"
            "📊 实时账单 - 查看详细账单\n"
            "👤 操作人   - 查看管理员\n"
            "⚠️ 删除账单 - 清除所有数据\n"
            "📥 下载账单 - 下载所有账单数据\n"
            " 🔄切换模式 - USDT记账模式\n\n"
            f"【客服支持】{YOUR_CONTACT}"
        )

    # 发送欢迎消息和键盘给有权限的用户
    await update.message.reply_text(welcome_msg, reply_markup=get_keyboard(chat_id))


async def add_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限添加操作员", reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) != 1:
            await update.message.reply_text("❌ 格式错误\n用法：/add 用户ID 或 /add @用户名",
                                            reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        group = get_group_data(chat_id)

        if target.startswith('@'):
            try:
                # 获取群组管理员列表进行权限验证
                members = await context.bot.get_chat_administrators(chat_id)
                
                target_username = target[1:].lower()
                matched_member = None

                # 在群组管理员中查找目标用户
                for member in members:
                    user = member.user
                    if user.username and user.username.lower() == target_username:
                        matched_member = user
                        break

                if not matched_member:
                    # 提供群组管理员列表作为建议
                    usernames = [f"@{m.user.username}" for m in members if m.user.username]
                    suggestion_msg = (
                        f"❌ 找不到用户 {target}\n\n"
                        f"当前群组管理员列表:\n"
                        f"{chr(10).join(usernames) if usernames else '无可用用户名'}\n\n"
                        "注意：只有群组管理员才能被添加为操作员"
                    )
                    await update.message.reply_text(suggestion_msg, reply_markup=get_keyboard(chat_id))
                    return

                target_id = matched_member.id
                target_name = f"@{matched_member.username}"
                
            except Exception as e:
                logger.error(f"获取群组管理员失败: {str(e)}")
                await update.message.reply_text(
                    f"❌ 无法验证用户权限\n"
                    "请确保机器人有获取管理员列表的权限",
                    reply_markup=get_keyboard(chat_id)
                )
                return
        elif target.isdigit():
            target_id = int(target)
            try:
                # 验证用户是否为群组管理员
                members = await context.bot.get_chat_administrators(chat_id)
                is_admin = any(member.user.id == target_id for member in members)
                
                if not is_admin:
                    await update.message.reply_text(
                        f"❌ 用户 {target_id} 不是群组管理员\n"
                        "只有群组管理员才能被添加为操作员",
                        reply_markup=get_keyboard(chat_id)
                    )
                    return
                
                user = await context.bot.get_chat(target_id)
                target_name = f"@{user.username}" if user.username else user.full_name
            except Exception as e:
                logger.error(f"验证用户权限失败: {str(e)}")
                await update.message.reply_text(
                    f"❌ 无法验证用户权限\n"
                    "请确保用户ID正确且机器人有相应权限",
                    reply_markup=get_keyboard(chat_id)
                )
                return
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 添加操作员
        if str(target_id) not in group["operators"]:
            group["operators"].append(str(target_id))
            save_data(group_data)
            await update.message.reply_text(f"✅ 已添加操作员 {target_name}", reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(f"⚠️ {target_name} 已是操作员", reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"添加操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 添加失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def remove_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_authorized_user_permission(chat_id, user_id):  # 修改：使用支持授权用户的权限检查函数
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        args = context.args
        if len(args) != 1:
            await update.message.reply_text(
                "❌ 格式错误\n用法：/sub 用户ID 或 /sub @用户名\n"
                "注意：此命令仅移除当前群组的操作员权限，不影响其他权限",
                reply_markup=get_keyboard(chat_id))
            return

        target = args[0].strip()
        group = get_group_data(chat_id)
        operators = group["operators"]

        # 处理通过用户名移除的情况
        if target.startswith('@'):
            target_username = target[1:].lower()
            target_id = None

            # 检查当前群组的操作员列表
            for op_id in operators:
                try:
                    user = await context.bot.get_chat(int(op_id))
                    if user.username and user.username.lower() == target_username:
                        target_id = op_id
                        target_name = f"@{user.username}"
                        break
                except:
                    continue

            if not target_id:
                await update.message.reply_text(
                    f"❌ 在当前群组中找不到操作员 {target}\n"
                    f"提示：使用 /ls 查看所有授权用户",
                    reply_markup=get_keyboard(chat_id))
                return

        # 处理通过用户ID移除的情况
        elif target.isdigit():
            target_id = target
            try:
                user = await context.bot.get_chat(int(target_id))
                target_name = f"@{user.username}" if user.username else user.full_name
            except:
                target_name = str(target_id)
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                            reply_markup=get_keyboard(chat_id))
            return

        # 验证目标用户是否在当前群组的操作员列表中
        if target_id in operators:
            if target_id == str(AUTHOR_ID):
                await update.message.reply_text("⚠️ 不能移除机器人所有者", reply_markup=get_keyboard(chat_id))
                return

            # 仅从当前群组的操作员列表中移除（不影响授权权限）
            group["operators"].remove(target_id)
            save_data(group_data)

            # 获取用户当前权限状态
            permission_status = []
            if check_permission(chat_id, int(target_id)):
                permission_status.append("仍有其他权限（如临时授权）")

            response = (
                f"✅ 已从当前群组移除操作员 {target_name}\n"
                f"{'⚠️ ' + ', '.join(permission_status) if permission_status else ''}"
            )
            await update.message.reply_text(response, reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(
                f"⚠️ {target_name if 'target_name' in locals() else target_id} 不是当前群组的操作员\n"
                f"提示：使用 /ls 查看所有授权用户",
                reply_markup=get_keyboard(chat_id))
    except Exception as e:
        logger.error(f"移除操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 移除失败: {str(e)}", reply_markup=get_keyboard(chat_id))


# ==== 中文指令处理 ====
async def handle_chinese_add_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理中文添加操作员指令"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id
        
        # 检查当前用户是否有权限
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限添加操作员", reply_markup=get_keyboard(chat_id))
            return
        
        text = update.message.text
        match = re.match(ADD_OPERATOR_PATTERN, text)
        if not match:
            await update.message.reply_text("❌ 格式错误\n用法：添加 @用户名 或 添加 用户ID",
                                          reply_markup=get_keyboard(chat_id))
            return
        
        target = match.group(1).strip()
        group = get_group_data(chat_id)
        target_id = None
        target_name = None
        
        # 处理@用户名格式
        if target.startswith('@'):
            try:
                # 获取群组管理员列表
                chat_admins = await context.bot.get_chat_administrators(chat_id)
                admin_usernames = {admin.user.username.lower() for admin in chat_admins if admin.user.username}
                
                # 检查目标用户名是否在管理员列表中
                target_username = target[1:].lower()  # 移除@符号并转为小写
                if target_username not in admin_usernames:
                    await update.message.reply_text(
                        f"❌ 用户 {target} 不是群组管理员\n"
                        "只有群组管理员才能被添加为操作员",
                        reply_markup=get_keyboard(chat_id)
                    )
                    return
                
                # 从管理员列表中找到对应的用户
                for admin in chat_admins:
                    if admin.user.username and admin.user.username.lower() == target_username:
                        target_id = admin.user.id
                        target_name = f"@{admin.user.username}"
                        break
                
                if target_id is None:
                    await update.message.reply_text(
                        f"❌ 找不到用户 {target}\n"
                        "请确保用户名正确且用户存在",
                        reply_markup=get_keyboard(chat_id)
                    )
                    return
                    
            except Exception as e:
                logger.error(f"获取群组管理员信息失败: {str(e)}")
                await update.message.reply_text(
                    f"❌ 无法验证用户权限\n"
                    "请稍后重试或联系管理员",
                    reply_markup=get_keyboard(chat_id)
                )
                return
                
        # 处理数字ID格式
        elif target.isdigit():
            target_id = int(target)
            try:
                # 获取群组管理员列表
                chat_admins = await context.bot.get_chat_administrators(chat_id)
                admin_ids = {admin.user.id for admin in chat_admins}
                
                # 检查目标用户ID是否在管理员列表中
                if target_id not in admin_ids:
                    await update.message.reply_text(
                        f"❌ 用户ID {target_id} 不是群组管理员\n"
                        "只有群组管理员才能被添加为操作员",
                        reply_markup=get_keyboard(chat_id)
                    )
                    return
                
                # 获取用户信息
                user = await context.bot.get_chat(target_id)
                target_name = f"@{user.username}" if user.username else user.full_name
                
            except Exception as e:
                logger.error(f"获取用户信息失败: {str(e)}")
                await update.message.reply_text(
                    f"❌ 找不到用户ID {target_id}\n"
                    "请确保用户ID正确且用户存在",
                    reply_markup=get_keyboard(chat_id)
                )
                return
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                          reply_markup=get_keyboard(chat_id))
            return
        
        # 添加操作员
        if str(target_id) not in group["operators"]:
            group["operators"].append(str(target_id))
            save_data(group_data)
            await update.message.reply_text(f"✅ 已添加操作员 {target_name}", reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(f"⚠️ {target_name} 已是操作员", reply_markup=get_keyboard(chat_id))
            
    except Exception as e:
        logger.error(f"中文添加操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 添加失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_chinese_remove_operator(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理中文移除操作员指令"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id
        
        if not check_authorized_user_permission(chat_id, user_id):  # 修改：使用支持授权用户的权限检查函数
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return
        
        text = update.message.text
        match = re.match(REMOVE_OPERATOR_PATTERN, text)
        if not match:
            await update.message.reply_text("❌ 格式错误\n用法：移除操作员 @用户名 或 移除操作员 用户ID", 
                                          reply_markup=get_keyboard(chat_id))
            return
        
        target = match.group(1).strip()
        group = get_group_data(chat_id)
        operators = group["operators"]
        
        # 处理@用户名格式
        if target.startswith('@'):
            target_username = target[1:].lower()
            target_id = None
            
            # 在操作员列表中查找匹配的用户名
            for op_id in operators:
                try:
                    user = await context.bot.get_chat(int(op_id))
                    if user.username and user.username.lower() == target_username:
                        target_id = op_id
                        target_name = f"@{user.username}"
                        break
                except:
                    continue
            
            if not target_id:
                await update.message.reply_text(
                    f"❌ 在当前群组中找不到操作员 {target}",
                    reply_markup=get_keyboard(chat_id))
                return
        # 处理数字ID格式
        elif target.isdigit():
            target_id = target
            try:
                user = await context.bot.get_chat(int(target_id))
                target_name = f"@{user.username}" if user.username else user.full_name
            except:
                target_name = str(target_id)
        else:
            await update.message.reply_text("❌ 格式错误\n请输入用户ID（如12345）或用户名（如@abc）",
                                          reply_markup=get_keyboard(chat_id))
            return
        
        # 移除操作员
        if target_id in operators:
            if target_id == str(AUTHOR_ID):
                await update.message.reply_text("⚠️ 不能移除机器人所有者", reply_markup=get_keyboard(chat_id))
                return
            
            group["operators"].remove(target_id)
            save_data(group_data)
            await update.message.reply_text(f"✅ 已移除操作员 {target_name}", reply_markup=get_keyboard(chat_id))
        else:
            await update.message.reply_text(f"⚠️ {target_name} 不是当前群组的操作员", 
                                          reply_markup=get_keyboard(chat_id))
            
    except Exception as e:
        logger.error(f"中文移除操作员失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 移除失败: {str(e)}", reply_markup=get_keyboard(chat_id))


# ==== 切换模式功能 ====
async def handle_switch_mode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理切换模式按钮"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id
        
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return
        
        current_mode = get_display_mode(chat_id)
        
        # 切换模式
        if current_mode == "rmb":
            new_mode = "rate"
            mode_name = "汇率模式"
            mode_desc = "计算CNY/汇率=USDT数量"
        else:
            new_mode = "rmb"
            mode_name = "人民币模式"
            mode_desc = "现在只显示人民币金额"
        
        set_display_mode(chat_id, new_mode)
        
        response = (
            f"✅ 已切换到 {mode_name}\n"
            f"{mode_desc}\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
        
    except Exception as e:
        logger.error(f"切换模式失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 切换模式失败: {str(e)}", reply_markup=get_keyboard(chat_id))


# ==== 添加操作人功能 ====
async def handle_add_operator_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理添加操作人按钮"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id
        
        # 检查当前用户是否有权限
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return
        
        # 提示用户使用即时指令格式
        await update.message.reply_text(
            "📝 请使用以下格式添加操作员：\n\n"
            "• 添加 @用户名\n"
            "• 添加 用户ID\n\n"
            "示例：\n"
            "添加 @zhangsan\n"
            "添加 123456789\n\n"
            "注意：只有群组管理员才能被添加为操作员",
            reply_markup=get_keyboard(chat_id)
        )
        
    except Exception as e:
        logger.error(f"添加操作人按钮处理失败: {str(e)}", exc_info=True)
        await update.message.reply_text(f"❌ 操作失败: {str(e)}", reply_markup=get_keyboard(chat_id))






async def handle_income(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        display_mode = get_display_mode(chat_id)
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        parts = text[1:].split('-')
        raw_amount = safe_calculate(parts[0])
        
        if display_mode == "rate":
            # 汇率模式：不使用费率，实际金额等于原始金额
            fee_percent = Decimal('0')
            fee_amount = Decimal('0')
            actual_amount = raw_amount.quantize(Decimal('0.00'))
        else:
            # 人民币模式：使用费率计算
            fee_percent = Decimal(group["service_fee"])

            if len(parts) > 1:
                fee_str = parts[1].replace('%', '').strip()
                fee_percent = safe_calculate(fee_str).quantize(Decimal('0.00'))

            fee_amount = (raw_amount * fee_percent / 100).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            actual_amount = (raw_amount - fee_amount).quantize(Decimal('0.00'))

        # 获取当前汇率并永久保存到交易记录中
        current_exchange_rate = get_exchange_rate_for_mode(chat_id, display_mode)
        
        transaction_data = {
            "time": time_str,
            "type": "入账",
            "raw": str(raw_amount),
            "actual": str(actual_amount),
            "fee": str(fee_percent),
            "exchange_rate": str(current_exchange_rate),  # 永久保存发生时的汇率
            "display_mode": display_mode,  # 保存发生时的显示模式
            "original_msg_id": update.message.message_id
        }
        
        # 使用当前模式的数据
        mode_data = get_current_mode_data(chat_id)
        mode_data["current_transactions"].append(transaction_data)
        save_data(group_data)

        response = (
            f"✅入账成功\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 入账失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_outcome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group_data = get_group_data(chat_id)
        amount = safe_calculate(text[1:])

        # 获取当前模式的数据
        mode_data = get_current_mode_data(chat_id)
        display_mode = get_display_mode(chat_id)

        # 根据显示模式计算当前余额，使用历史汇率
        if display_mode == "rate":
            # 汇率模式：计算USDT余额，使用每笔交易的历史汇率
            current_exchange_rate = get_exchange_rate_for_mode(chat_id, display_mode)
            
            # 入账：使用每笔交易发生时的汇率转换为USDT
            total_income_usdt = Decimal('0')
            for t in mode_data["current_transactions"]:
                if t.get("type") == "入账":
                    # 使用交易记录中保存的历史汇率，如果没有则使用当前汇率（兼容旧数据）
                    transaction_rate = Decimal(t.get("exchange_rate", str(current_exchange_rate)))
                    if transaction_rate > 0:
                        total_income_usdt += Decimal(t.get("actual", "0")) / transaction_rate
            
            # 出账：使用每笔交易发生时的汇率
            total_outcome_usdt = Decimal('0')
            for t in mode_data["current_transactions"]:
                if t.get("type") == "出账":
                    # 对于出账，如果有历史汇率记录，使用历史汇率；否则直接使用金额（兼容旧数据）
                    if "exchange_rate" in t:
                        total_outcome_usdt += Decimal(t.get("amount", "0"))
                    else:
                        # 旧数据兼容：假设是人民币金额，需要转换为USDT
                        total_outcome_usdt += Decimal(t.get("amount", "0")) / current_exchange_rate if current_exchange_rate > 0 else Decimal('0')
            
            # 当前USDT余额 = 初始余额 + 入账USDT - 出账USDT
            # 修复：使用get_daily_initial_value处理daily_initial字段，支持字典格式
            initial_usdt = get_daily_initial_value(mode_data["daily_initial"]) / current_exchange_rate if current_exchange_rate > 0 else Decimal('0')
            current_balance = initial_usdt + total_income_usdt - total_outcome_usdt
            balance_unit = "U"
        else:
            # 人民币模式：保持原有逻辑，直接使用人民币金额
            # 修复：使用get_daily_initial_value处理daily_initial字段，支持字典格式
            current_balance = get_daily_initial_value(mode_data["daily_initial"]) + sum(
                (Decimal(t.get("actual", "0")) for t in mode_data["current_transactions"] if t.get("type") == "入账"), Decimal('0')
            ) - sum((Decimal(t.get("amount", "0")) for t in mode_data["current_transactions"] if t.get("type") == "出账"), Decimal('0'))
            balance_unit = "元"

        if amount > current_balance:
            await update.message.reply_text(
                f"❌ 出账失败：余额不足（可用：{current_balance:.2f}{balance_unit}）",
                reply_markup=get_keyboard(chat_id)
            )
            return

        # 获取当前汇率并永久保存到交易记录中
        current_exchange_rate = get_exchange_rate_for_mode(chat_id, display_mode)
        
        mode_data["current_transactions"].append({
            "time": datetime.now(tz).strftime("%Y/%m/%d %H:%M"),
            "type": "出账",
            "amount": str(amount),
            "exchange_rate": str(current_exchange_rate),  # 永久保存发生时的汇率
            "display_mode": display_mode,  # 保存发生时的显示模式
            "original_msg_id": update.message.message_id
        })
        save_data(group_data)

        response = (
            f"✅ 出账成功\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 出账失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_rate_setting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        display_mode = get_display_mode(chat_id)
        match = re.match(RATE_PATTERN, text)
        new_rate = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        # 根据当前模式设置对应的汇率字段
        if display_mode == "rate":
            # 汇率模式：设置汇率模式专用汇率
            group["exchange_rate"] = str(new_rate if new_rate > 0 else Decimal('0'))
            mode_name = "汇率模式"
        else:
            # 人民币模式：设置人民币模式专用汇率
            group["exchange_rate_rmb"] = str(new_rate if new_rate > 0 else Decimal('0'))
            mode_name = "人民币模式"
        
        save_data(group_data)

        response = (
            f"✅ {mode_name}汇率已设置为 {new_rate:.2f}\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 汇率设置失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_rate_increase(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理汇率上调指令（汇率+X）"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        # 检查权限
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        display_mode = get_display_mode(chat_id)
        
        # 解析调整数值
        match = re.match(RATE_INCREASE_PATTERN, text)
        adjustment = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        # 获取当前汇率并计算新汇率
        current_rate = get_exchange_rate_for_mode(chat_id, display_mode)
        new_rate = (current_rate + adjustment).quantize(Decimal('0.00'))

        # 根据当前模式设置对应的汇率字段
        if display_mode == "rate":
            group["exchange_rate"] = str(new_rate if new_rate > 0 else Decimal('0'))
            mode_name = "汇率模式"
        else:
            group["exchange_rate_rmb"] = str(new_rate if new_rate > 0 else Decimal('0'))
            mode_name = "人民币模式"
        
        save_data(group_data)

        response = (
            f"✅ {mode_name}汇率已上调 +{adjustment:.2f}\n"
            f"原汇率: {current_rate:.2f} → 新汇率: {new_rate:.2f}\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 汇率上调失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_rate_decrease(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """处理汇率下调指令（汇率-X）"""
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        # 检查权限
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        display_mode = get_display_mode(chat_id)
        
        # 解析调整数值
        match = re.match(RATE_DECREASE_PATTERN, text)
        adjustment = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        # 获取当前汇率并计算新汇率
        current_rate = get_exchange_rate_for_mode(chat_id, display_mode)
        new_rate = (current_rate - adjustment).quantize(Decimal('0.00'))

        # 确保汇率不为负数
        if new_rate < 0:
            await update.message.reply_text(f"❌ 汇率不能为负数，当前汇率: {current_rate:.2f}，调整值: -{adjustment:.2f}", reply_markup=get_keyboard(chat_id))
            return

        # 根据当前模式设置对应的汇率字段
        if display_mode == "rate":
            group["exchange_rate"] = str(new_rate)
            mode_name = "汇率模式"
        else:
            group["exchange_rate_rmb"] = str(new_rate)
            mode_name = "人民币模式"
        
        save_data(group_data)

        response = (
            f"✅ {mode_name}汇率已下调 -{adjustment:.2f}\n"
            f"原汇率: {current_rate:.2f} → 新汇率: {new_rate:.2f}\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 汇率下调失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_fee_setting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        # 检查当前模式，费率设置只在人民币模式下生效
        display_mode = get_display_mode(chat_id)
        if display_mode != "rmb":
            await update.message.reply_text("❌ 费率设置仅在人民币模式下可用，请先切换到人民币模式", reply_markup=get_keyboard(chat_id))
            return

        text = update.message.text
        group = get_group_data(chat_id)
        match = re.match(FEE_PATTERN, text)
        new_fee = safe_calculate(match.group(1)).quantize(Decimal('0.00'))

        group["service_fee"] = str(new_fee)
        save_data(group_data)

        response = (
            f"✅ 人民币模式手续费已设置为 {new_fee:.2f}%\n\n"
            f"{generate_detailed_bill(chat_id)}"
        )
        await update.message.reply_text(response, parse_mode='HTML', reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 手续费设置失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def delete_all(update: Update, context: ContextTypes.DEFAULT_TYPE, target_mode=None):
    """
    删除账单数据
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
        target_mode: 目标模式 ("rmb", "rate", None)
                    None表示清除当前模式数据（保持向后兼容）
                    "rmb"表示仅清除人民币模式数据
                    "rate"表示仅清除汇率模式数据
    """
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        # 获取群组数据
        group = get_group_data(chat_id)
        current_display_mode = get_display_mode(chat_id)
        
        # 确定要清除的模式
        if target_mode is None:
            # 默认行为：清除当前模式数据（向后兼容）
            target_mode = current_display_mode
        
        # 根据目标模式清除对应数据
        if target_mode == "rmb":
            # 仅清除人民币模式数据
            group["rmb_data"]["current_transactions"] = []
            group["rmb_data"]["daily_initial"] = "0.00"
            mode_name = "人民币模式"
        elif target_mode == "rate":
            # 仅清除汇率模式数据
            group["rate_data"]["current_transactions"] = []
            group["rate_data"]["daily_initial"] = "0.00"
            mode_name = "汇率模式"
        else:
            # 无效模式参数，默认清除当前模式
            if current_display_mode == "rmb":
                group["rmb_data"]["current_transactions"] = []
                group["rmb_data"]["daily_initial"] = "0.00"
            else:
                group["rate_data"]["current_transactions"] = []
                group["rate_data"]["daily_initial"] = "0.00"
            mode_name = "当前模式"
        
        # 保存数据到全局数据文件
        save_data(group_data)

        await update.message.reply_text(
            f"✅ {mode_name}数据已清除\n\n" + generate_detailed_bill(chat_id),
            reply_markup=get_keyboard(chat_id),
            parse_mode='HTML'
        )
    except Exception as e:
        await update.message.reply_text(f"❌ 删除失败：{str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_show_bill(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        bill_text = generate_detailed_bill(chat_id)
        await update.message.reply_text(
            bill_text,
            parse_mode='HTML',
            reply_markup=get_keyboard(chat_id))
    except Exception as e:
        await update.message.reply_text(f"❌ 获取账单失败: {str(e)}", reply_markup=get_keyboard(chat_id))


async def handle_show_operators(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        # 私聊中忽略"👤 操作人"指令，不做任何响应
        if update.effective_chat.type == 'private':
            return
            
        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        # 使用标准权限检查函数
        if not check_permission(chat_id, user_id):
            await update.message.reply_text("❌ 您没有权限执行此操作", reply_markup=get_keyboard(chat_id))
            return

        group = get_group_data(chat_id)
        user_id_str = str(user_id)
        
        # 检查用户身份：区分管理员和授权用户
        # 管理员身份判断：AUTHOR_ID 或者在operators列表中的用户
        is_author = (user_id == AUTHOR_ID)
        is_operator = user_id_str in group["operators"]
        is_permanent_authorized_user = user_id_str in group.get("authorized_users", [])
        
        # 检查是否是临时授权用户（有临时授权但不是AUTHOR_ID且不在operators中）
        has_temp_grant = False
        grants = group.get("temporary_grants", {})
        user_grant = grants.get(user_id_str)
        if user_grant:
            try:
                expires_at = datetime.fromisoformat(user_grant["expires_at"].replace('Z', '+00:00'))
                has_temp_grant = datetime.now(tz) < expires_at
            except:
                has_temp_grant = False
        
        # 管理员：AUTHOR_ID 或者在operators列表中的用户
        is_admin = is_author or is_operator
        
        # 授权用户：永久授权用户或临时授权用户（但不是管理员）
        is_authorized_user = (is_permanent_authorized_user or has_temp_grant) and not is_admin
        
        operators = []
        # 显示永久操作员
        for uid in group["operators"]:
            # 如果是授权用户（非管理员），则不显示AUTHOR_ID（管理员），只显示通过"添加 @username"功能添加的操作员
            if is_authorized_user and not is_author and int(uid) == AUTHOR_ID:
                continue  # 授权用户跳过AUTHOR_ID（管理员）
            
            try:
                user = await context.bot.get_chat(int(uid))
                operators.append(f"🔹 {user.full_name} (ID: {uid})")
            except:
                operators.append(f"🔹 未知用户 (ID: {uid})")

        # 只有管理员才能看到临时授权用户信息，授权用户不能看到
        if is_admin:
            # 添加临时授权用户（仅管理员可见）
            grants = group.get("temporary_grants", {})
            for uid_str, grant in grants.items():
                try:
                    user = await context.bot.get_chat(int(uid_str))
                    expires_at = datetime.fromisoformat(grant["expires_at"])
                    remaining = expires_at - datetime.now(tz)
                    hours = max(0, round(remaining.total_seconds() / 3600, 1))
                    operators.append(
                        f"🔸 {user.full_name}(ID: {uid_str})\n"
                    )
                except:
                    operators.append(f"🔸 未知用户 (ID: {uid_str}) [临时授权]")

        await update.message.reply_text(
            "<b>👥 当前操作员：</b>\n\n" + "\n".join(operators),
            reply_markup=get_keyboard(chat_id),
            parse_mode='HTML'
        )
    except Exception as e:
        logger.error(f"获取操作员信息失败: {str(e)}")
        await update.message.reply_text("❌ 获取信息失败", reply_markup=get_keyboard(chat_id))


def generate_detailed_bill(chat_id):
    try:
        group = get_group_data(chat_id)
        service_fee = Decimal(group["service_fee"])
        
        # 获取当前模式的数据
        current_mode_data = get_current_mode_data(chat_id)
        transactions = current_mode_data["current_transactions"]
        daily_initial = current_mode_data["daily_initial"]

        # 获取显示模式
        display_mode = get_display_mode(chat_id)
        
        # 根据模式获取对应的汇率
        exchange_rate = get_exchange_rate_for_mode(chat_id, display_mode)

        income = [t for t in transactions if t.get("type") == "入账"]
        outcome = [t for t in transactions if t.get("type") == "出账"]

        # 确保sum()返回Decimal类型，避免空列表时返回int(0)导致quantize错误
        total_income = sum((Decimal(t.get("actual", "0")) for t in income), Decimal('0'))
        total_outcome = sum((Decimal(t.get("amount", "0")) for t in outcome), Decimal('0'))
        
        # 人民币模式强制显示全局汇率字段，即使值为0也显示"0.00"而非"未设置"
        rate_display = f"{exchange_rate:.2f}"
        
        if display_mode == "rate":
            # 汇率模式：使用历史汇率计算USDT余额
            # 入账：使用每笔交易发生时的汇率转换为USDT
            total_income_usdt = Decimal('0')
            for t in income:
                # 使用交易记录中保存的历史汇率，如果没有则使用当前汇率（兼容旧数据），使用截断取整
                transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                if transaction_rate > 0:
                    total_income_usdt += (Decimal(t.get("actual", "0")) / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            total_income_usdt = total_income_usdt.quantize(Decimal('0.00'))
            
            # 出账：直接累计USDT金额（出账在汇率模式下直接记录USDT金额）
            total_outcome_usdt = sum((Decimal(t.get("amount", "0")) for t in outcome), Decimal('0'))
            total_outcome_usdt = total_outcome_usdt.quantize(Decimal('0.00'))
            
            # 初始余额转换为USDT - 使用get_daily_initial_value安全处理daily_initial，使用截断取整
            daily_initial_value = get_daily_initial_value(daily_initial)
            initial_usdt = (daily_initial_value / Decimal(str(exchange_rate))).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if exchange_rate > 0 else Decimal('0')
            # USDT余额 = 初始USDT + 入账USDT - 出账USDT
            remaining_usdt = (initial_usdt + total_income_usdt - total_outcome_usdt).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            # 人民币余额仍然按原逻辑计算（用于人民币模式显示）- 使用已获取的daily_initial_value
            remaining_cny = (daily_initial_value + total_income - total_outcome).quantize(Decimal('0.00'))
        else:
            # 人民币模式：修改USDT出账计算逻辑（保留历史汇率）
            daily_initial_value = get_daily_initial_value(daily_initial)
            remaining_cny = (daily_initial_value + total_income - total_outcome).quantize(Decimal('0.00'))
            
            # 步骤1：计算总入账人民币金额（用于比例分摊）
            total_income_cny = total_income  # 总入账人民币=所有入账实际到账金额之和
            
            # 步骤2：计算总入账USDT（基于每笔入账的历史汇率，保留原逻辑）
            total_income_usdt = Decimal('0')
            for t in income:
                transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))  # 强制使用交易时的历史汇率
                if transaction_rate > 0:
                    total_income_usdt += (Decimal(t.get("actual", "0")) / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                else:
                    # 兼容性：对无exchange_rate字段的旧交易记录警告（不影响主流程）
                    print(f"警告：交易记录缺少exchange_rate字段，使用当前汇率: {t}")
            total_income_usdt = total_income_usdt.quantize(Decimal('0.00'))
            
            # 步骤3：按比例计算出账USDT（替换原逐笔按出账汇率计算的逻辑）
            if total_income_cny > Decimal('0') and total_outcome > Decimal('0'):
                outcome_ratio = total_outcome / total_income_cny  # 出账比例=出账金额/总入账人民币
                total_outcome_usdt = (total_income_usdt * outcome_ratio).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            else:
                total_outcome_usdt = Decimal('0.00')
            
            # 步骤4：USDT余额计算（保持初始USDT逻辑，仅替换总出账USDT）
            initial_usdt = (daily_initial_value / Decimal(str(exchange_rate))).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if exchange_rate > 0 else Decimal('0')
            remaining_usdt = (initial_usdt + total_income_usdt - total_outcome_usdt).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
        
        # 检查是否有交易数据
        has_transactions = bool(income or outcome)
        # 使用已获取的daily_initial_value检查初始余额
        has_initial_balance = daily_initial_value != Decimal('0')
        
        # 根据模式设置账单标题
        if display_mode == "rate":
            bill = ["<b>═══ 实时详细账单 (USDT) ═══</b>"]
        else:
            bill = ["<b>═══ 实时详细账单 ═══</b>"]

        # 如果没有任何交易记录和初始余额，显示提示信息
        if not has_transactions and not has_initial_balance:
            bill.append("\n<b>📋 暂无交易记录</b>")
            bill.append("当前账户尚未有任何交易记录，请先进行入账或出账操作。")
            bill.append("\n<b>════ 财务统计 ════</b>")
            bill.append(f"▪ 当前汇率: <b>{rate_display}</b>")
            
            # 人民币模式下添加全局费率显示
            if display_mode != "rate":
                if service_fee == Decimal('0'):
                    bill.append("▪ 全局费率: <b>未设置</b>")
                else:
                    bill.append(f"▪ 全局费率: <b>{service_fee:.2f}%</b>")
            
            # 统一空状态字段显示格式
            bill.append("▪ 当日入款: <b>0元</b>" if display_mode != "rate" else "▪ 当日入款: <b>0.00U</b>")
            bill.append("▪ 当日出款: <b>0元</b>" if display_mode != "rate" else "▪ 当日出款: <b>0.00U</b>")
            bill.append("<b>════ 资金余额 ════</b>")
            if display_mode == "rate":
                bill.append("▪ 余额: <b>0.00 U</b>")
            else:
                # 人民币模式固定余额字段格式
                bill.append("▪ 人民币余额: <b>0.00元</b>")
                bill.append("▪ USDT余额: <b>0.00个</b>")
            bill.append("<b>═══════════</b>")
            return "\n".join(bill)

        if income:
            bill.append(f"\n<b>【入款明细】（{len(income)}笔）</b>")
            for t in income:
                try:
                    chat_id_str = str(chat_id)
                    if chat_id_str.startswith("-100"):
                        chat_id_part = chat_id_str[4:]
                        url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                    else:
                        url = f"https://t.me/c/{chat_id_str}/{t.get('original_msg_id', 0)}"

                    if display_mode == "rate":
                        # 汇率模式：显示历史汇率的USDT格式
                        actual_amount = Decimal(t.get('actual', '0'))
                        # 使用交易记录中保存的历史汇率，如果没有则使用当前汇率（兼容旧数据）
                        transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                        usdt_amount = (actual_amount / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if transaction_rate > 0 else Decimal('0')
                        bill.append(
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ CNY: <a href='{url}'>+{actual_amount:.2f}元</a>\n"
                            f"│ 实到: {actual_amount:.2f}/{transaction_rate:.2f}={usdt_amount:.2f}U\n"
                        )
                    else:
                        # 人民币模式：显示完整的手续费信息
                        fee_amount = (Decimal(t.get("raw", "0")) - Decimal(t.get("actual", "0"))).quantize(Decimal('0.00'))
                        actual_amount = Decimal(t.get('actual', '0'))
                        
                        # 构建基础显示内容
                        bill_content = (
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ 金额: <a href='{url}'>+{Decimal(t.get('raw', '0')):.2f}元</a>\n"
                            f"│ 手续费({Decimal(t.get('fee', '0')):.2f}%): -{fee_amount:.2f}元\n"
                            f"│ 实际到账: <b>{actual_amount:.2f}元</b>\n"
                        )
                        
                        # 在人民币模式且同时设置了汇率和费率的情况下，增加USD计算显示
                        if (display_mode == "rmb" and 
                            exchange_rate > 0 and 
                            service_fee > 0):
                            # 使用交易记录中保存的历史汇率，如果没有则使用当前汇率（兼容旧数据）
                            transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                            usd_amount = (actual_amount / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                            bill_content += f"│ USD: {actual_amount:.2f}/{transaction_rate:.2f}={usd_amount:.2f}\n"
                        
                        bill.append(bill_content)
                except Exception as e:
                    logger.error(f"入账记录异常: {str(e)}")
                    continue

        if outcome:
            bill.append(f"<b>【出款明细】（{len(outcome)}笔）</b>")
            for t in outcome:
                try:
                    chat_id_str = str(chat_id)
                    if chat_id_str.startswith("-100"):
                        chat_id_part = chat_id_str[4:]
                        url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                    else:
                        url = f"https://t.me/c/{chat_id_str}/{t.get('original_msg_id', 0)}"

                    amount = Decimal(t['amount'])
                    if display_mode == "rate":
                        # 汇率模式：直接显示USDT金额，无需换算
                        bill.append(
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ 出账: <a href='{url}'>-{amount:.2f}U</a>\n"
                        )
                    else:
                        # 人民币模式：保持原格式
                        bill.append(
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ 出账金额: <a href='{url}'>-{amount:.2f}元</a>\n"
                        )
                except Exception as e:
                    logger.error(f"出账记录异常: {str(e)}")
                    continue

        bill.append("<b>════ 财务统计 ════</b>")
        
        if display_mode == "rate":
            # 汇率模式：显示USDT格式的统计信息（使用之前计算好的变量）
            bill.extend([
                f"▪ 当前汇率: <b>{exchange_rate:.2f}</b>",
                f"▪ 当日入款: <b>{total_income_usdt:.2f}U</b>",
                f"▪ 当日出款: <b>{total_outcome_usdt:.2f}U</b>",
                "<b>════ 资金余额 ════</b>",
                f"▪ 余额: <b>{remaining_usdt:.2f} U</b>"
            ])
        else:
            # 人民币模式：显示费率信息
            bill.extend([
                f"▪ 当前汇率: <b>{rate_display}</b>",
                f"▪ 全局费率: <b>{service_fee:.2f}%</b>",
                f"▪ 当日入款: <b>{format_amount_with_mode(total_income, exchange_rate, display_mode)}</b>",
                f"▪ 当日出款: <b>{format_amount_with_mode(total_outcome, exchange_rate, display_mode)}</b>",
                "<b>════ 资金余额 ════</b>",
                f"▪ 人民币余额: <b>{format_amount_with_mode(remaining_cny, exchange_rate, display_mode)}</b>"
            ])

            if exchange_rate > 0:
                bill.append(f"▪ USDT余额: <b>{remaining_usdt:.2f}个</b>")

        bill.append("<b>═══════════</b>")
        return "\n".join(bill)
    except Exception as e:
        logger.error(f"账单生成失败: {str(e)}")
        return "⚠️ 账单生成失败，请联系客服"



# ==== 图片指令处理 ====
async def handle_image_with_caption(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        # 基本检查
        if not update.message or not update.message.photo:
            return

        chat_id = update.effective_chat.id
        user_id = update.effective_user.id

        # 权限检查
        if not check_permission(chat_id, user_id):
            return  # 无权限直接静默

        # 只处理有描述且符合格式的消息
        caption = update.message.caption
        if not caption:
            return  # 无描述直接忽略

        # 检查指令格式
        if re.match(INCOME_PATTERN, caption):
            # 创建临时上下文
            temp_context = {
                "chat_id": chat_id,
                "user_id": user_id,
                "message_id": update.message.message_id,
                "text": caption
            }
            await process_income(temp_context, update, context)
        elif re.match(OUTCOME_PATTERN, caption):
            temp_context = {
                "chat_id": chat_id,
                "user_id": user_id,
                "message_id": update.message.message_id,
                "text": caption
            }
            await process_outcome(temp_context, update, context)

    except Exception as e:
        logger.error(f"图片指令处理失败: {str(e)}", exc_info=True)
        # 错误也保持静默


async def process_income(context_data: dict, original_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """独立处理收入逻辑"""
    try:
        group = get_group_data(context_data["chat_id"])
        display_mode = get_display_mode(context_data["chat_id"])
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        parts = context_data["text"][1:].split('-')
        raw_amount = safe_calculate(parts[0])
        
        if display_mode == "rate":
            # 汇率模式：不使用费率，实际金额等于原始金额
            fee_percent = Decimal('0')
            fee_amount = Decimal('0')
            actual_amount = raw_amount.quantize(Decimal('0.00'))
        else:
            # 人民币模式：使用费率计算
            fee_percent = Decimal(group["service_fee"])

            if len(parts) > 1:
                fee_str = parts[1].replace('%', '').strip()
                fee_percent = safe_calculate(fee_str).quantize(Decimal('0.00'))

            fee_amount = (raw_amount * fee_percent / 100).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            actual_amount = (raw_amount - fee_amount).quantize(Decimal('0.00'))

        # 获取当前汇率并永久保存到交易记录中
        current_exchange_rate = get_exchange_rate_for_mode(context_data["chat_id"], display_mode)

        transaction_data = {
            "time": time_str,
            "type": "入账",
            "raw": str(raw_amount),
            "actual": str(actual_amount),
            "fee": str(fee_percent),
            "exchange_rate": str(current_exchange_rate),  # 永久保存发生时的汇率
            "display_mode": display_mode,  # 保存发生时的显示模式
            "original_msg_id": context_data["message_id"]
        }
        
        # 获取群组数据和当前模式数据，确保数据同步准确性
        group = get_group_data(context_data["chat_id"])
        current_display_mode = get_display_mode(context_data["chat_id"])
        
        # 验证模式数据对应关系，确保写入正确的模式数据
        if current_display_mode == "rate":
            # 汇率模式：确保数据写入rate_data
            group["rate_data"]["current_transactions"].append(transaction_data)
        else:
            # 人民币模式：确保数据写入rmb_data
            group["rmb_data"]["current_transactions"].append(transaction_data)
        
        # 保存群组数据
        save_data(group_data)

        response = (
            f"✅ 入账成功\n"
            f"{generate_detailed_bill(context_data['chat_id'])}"
        )
        await original_update.message.reply_text(response, parse_mode='HTML',
                                                 reply_markup=get_keyboard(context_data['chat_id']))
    except Exception as e:
        await original_update.message.reply_text(f"❌ 入账失败：{str(e)}",
                                                 reply_markup=get_keyboard(context_data['chat_id']))


async def process_outcome(context_data: dict, original_update: Update, context: ContextTypes.DEFAULT_TYPE):
    """独立处理出账逻辑"""
    try:
        group_data = get_group_data(context_data["chat_id"])
        time_str = datetime.now(tz).strftime("%Y/%m/%d %H:%M")

        amount = safe_calculate(context_data["text"][1:])

        # 获取当前模式的数据
        mode_data = get_current_mode_data(context_data["chat_id"])
        display_mode = get_display_mode(context_data["chat_id"])

        # 根据显示模式计算当前余额
        if display_mode == "rate":
            # 汇率模式：计算USDT余额
            exchange_rate = get_exchange_rate_for_mode(context_data["chat_id"], display_mode)
            
            # 入账：使用每笔交易发生时的汇率转换为USDT
            total_income_usdt = Decimal('0')
            for t in mode_data["current_transactions"]:
                if t.get("type") == "入账":
                    # 使用交易记录中保存的历史汇率，如果没有则使用当前汇率（兼容旧数据），使用截断取整
                    transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                    if transaction_rate > 0:
                        total_income_usdt += (Decimal(t.get("actual", "0")) / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            
            # 出账：直接累计USDT金额
            total_outcome_usdt = sum(
                (Decimal(t.get("amount", "0")) for t in mode_data["current_transactions"] if t.get("type") == "出账"), 
                Decimal('0')
            )
            # 当前USDT余额 = 初始余额 + 入账USDT - 出账USDT
            # 修复：使用get_daily_initial_value处理daily_initial字段，支持字典格式，使用截断取整
            initial_usdt = (get_daily_initial_value(mode_data["daily_initial"]) / Decimal(str(exchange_rate))).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if exchange_rate > 0 else Decimal('0')
            current_balance = initial_usdt + total_income_usdt - total_outcome_usdt
            balance_unit = "U"
        else:
            # 人民币模式：保持原有逻辑
            # 修复：使用get_daily_initial_value处理daily_initial字段，支持字典格式
            current_balance = get_daily_initial_value(mode_data["daily_initial"]) + sum(
                (Decimal(t.get("actual", "0")) for t in mode_data["current_transactions"] if t.get("type") == "入账"), Decimal('0')
            ) - sum((Decimal(t.get("amount", "0")) for t in mode_data["current_transactions"] if t.get("type") == "出账"), Decimal('0'))
            balance_unit = "元"

        if amount > current_balance:
            await original_update.message.reply_text(
                f"❌ 出账失败：余额不足（可用：{current_balance:.2f}{balance_unit}）",
                reply_markup=get_keyboard(context_data['chat_id'])
            )
            return

        # 获取当前汇率并永久保存到交易记录中
        current_exchange_rate = get_exchange_rate_for_mode(context_data["chat_id"], display_mode)

        transaction_data = {
            "time": time_str,
            "type": "出账",
            "amount": str(amount),
            "exchange_rate": str(current_exchange_rate),  # 永久保存发生时的汇率
            "display_mode": display_mode,  # 保存发生时的显示模式
            "original_msg_id": context_data["message_id"]
        }
        mode_data["current_transactions"].append(transaction_data)
        save_data(group_data)
        await original_update.message.reply_text(
            f"✅ 出账成功\n{generate_detailed_bill(context_data['chat_id'])}",
            parse_mode='HTML',
            reply_markup=get_keyboard(context_data['chat_id'])
        )
    except Exception as e:
        await original_update.message.reply_text(f"❌ 出账失败：{str(e)}",
                                                  reply_markup=get_keyboard(context_data['chat_id']))


# ================

# ==== 主程序 ====
if __name__ == "__main__":
    scheduler = AsyncIOScheduler(timezone=TIMEZONE)
    scheduler.add_job(carry_over_task, CronTrigger(hour=0, minute=0))

    application = Application.builder().token(BOT_TOKEN).build()

    handlers = [
        CommandHandler("start", handle_start),
        CommandHandler("add", add_operator),
        CommandHandler("sub", remove_operator),
        CommandHandler("adda", add_temporary_access),
        CommandHandler("subb", remove_temporary_access),
        CommandHandler("ls", list_grants),
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, on_new_chat_members),
        MessageHandler(filters.Regex(ADD_OPERATOR_PATTERN), handle_chinese_add_operator),
        MessageHandler(filters.Regex(REMOVE_OPERATOR_PATTERN), handle_chinese_remove_operator),
        MessageHandler(filters.Regex(INCOME_PATTERN), handle_income),
        MessageHandler(filters.Regex(OUTCOME_PATTERN), handle_outcome),
        MessageHandler(filters.Regex(RATE_PATTERN), handle_rate_setting),
        MessageHandler(filters.Regex(RATE_INCREASE_PATTERN), handle_rate_increase),
        MessageHandler(filters.Regex(RATE_DECREASE_PATTERN), handle_rate_decrease),
        MessageHandler(filters.Regex(FEE_PATTERN), handle_fee_setting),
        MessageHandler(filters.PHOTO & filters.CAPTION, handle_image_with_caption),
        MessageHandler(filters.Regex(r'^🆘 联系客服$'),
                       lambda u, c: u.message.reply_text(f"📞 客服联系：{YOUR_CONTACT}",
                                                         reply_markup=get_keyboard(u.effective_chat.id))),
        MessageHandler(filters.Regex(r"^📊 实时账单$"), handle_show_bill),
        MessageHandler(filters.Regex(r"^⚠️ 删除账单$"), delete_all),
        MessageHandler(filters.Regex(r"^📥 下载账单$"), handle_bill_download),  # 账单下载按钮处理器
        MessageHandler(filters.Regex(r"^👤 操作人$"), handle_show_operators),
        MessageHandler(filters.Regex(r"^🔄 切换模式$"), handle_switch_mode),
        MessageHandler(filters.Regex(r"^添加$"), handle_add_operator_button),
    ]

    # 添加全局错误处理器函数
    async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        """全局错误处理函数"""
        logger.error(f"处理更新时发生异常: {context.error}")
        
        # 如果有更新对象，尝试发送错误消息给用户
        if update and update.effective_chat:
            try:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id,
                    text="⚠️ 系统处理请求时发生错误，请稍后重试或联系管理员",
                    reply_markup=get_keyboard(update.effective_chat.id)
                )
            except Exception as e:
                logger.error(f"发送错误消息失败: {e}")

    # 注册财务系统处理器
    for handler in handlers:
        application.add_handler(handler)

    # 注册智能回调路由器（必须在其他处理器之前注册）
    register_smart_router(application)
    
    # 注册增强版智能图片路由器（统一处理所有图片消息，支持高并发）
    from callback_router_enhanced import register_smart_photo_router
    register_smart_photo_router(application)
    
    # 注册图片发送模块处理器（管理员功能优先）
    register_image_handlers(application)
    
    # 注册授权用户专用模块处理器（在管理员处理器之后注册）
    register_user_handlers(application)

    # 注册全局错误处理器
    application.add_error_handler(error_handler)

    scheduler.start()
    application.run_polling()
