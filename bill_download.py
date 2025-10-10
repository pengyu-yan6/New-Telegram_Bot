# -*- coding: utf-8 -*-
"""
账单下载模块
提供TXT格式的账单下载功能
"""

import os
import json
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_DOWN
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import ContextTypes

# 动态导入bot.py中的函数，避免循环导入
def get_bot_functions():
    """获取bot.py中的函数，避免循环导入"""
    from bot import (
        get_group_data, 
        get_display_mode, 
        get_exchange_rate_for_mode, 
        get_daily_initial_value,
        check_authorized_user_permission,  # 修改：使用支持授权用户的权限检查函数
        get_keyboard,
        tz
    )
    return {
        'get_group_data': get_group_data,
        'get_display_mode': get_display_mode,
        'get_exchange_rate_for_mode': get_exchange_rate_for_mode,
        'get_daily_initial_value': get_daily_initial_value,
        'check_permission': check_authorized_user_permission,  # 修改：使用支持授权用户的权限检查函数
        'get_keyboard': get_keyboard,
        'tz': tz
    }


def get_historical_data(chat_id, days=None):
    """
    获取历史账单数据，同时包含人民币模式和汇率模式的数据
    完全基于文件数据操作，确保数据一致性
    
    Args:
        chat_id: 群组或用户ID
        days: 获取天数，None表示获取所有历史数据
        
    Returns:
        dict: 包含两种模式历史数据的字典
    """
    from datetime import datetime, timedelta
    import json
    
    # 【修复】完全基于文件数据操作，移除对内存数据的依赖
    # 重新加载最新的文件数据，确保获取实时状态
    file_data = {}
    try:
        with open('finance_data.json', 'r', encoding='utf-8') as f:
            file_data = json.load(f)
    except Exception as e:
        print(f"警告：读取文件数据失败: {e}")
        # 如果文件读取失败，返回空的历史数据结构
        return {
            "current_date": datetime.now().strftime("%Y-%m-%d"),
            "current_display_mode": "rmb",
            "service_fee": 6,
            "rmb_data": {"exchange_rate": "0.00", "days_data": []},
            "rate_data": {"exchange_rate": "0.00", "days_data": []}
        }
    
    # 获取当前群组的最新文件数据
    chat_str = str(chat_id)
    file_group_data = file_data.get(chat_str, {})
    
    # 获取当前日期
    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    
    # 从文件数据中获取配置信息，避免依赖bot.py函数
    current_display_mode = file_group_data.get("current_display_mode", "rmb")
    service_fee = file_group_data.get("service_fee", 6)
    
    # 获取汇率信息
    rmb_exchange_rate = file_group_data.get("exchange_rate", "0.00")
    rate_exchange_rate = file_group_data.get("exchange_rate_rmb", "0.00")
    
    # 构建历史数据结构，包含两种模式的数据
    historical_data = {
        "current_date": today_str,
        "current_display_mode": current_display_mode,
        "service_fee": service_fee,
        "rmb_data": {
            "exchange_rate": str(rmb_exchange_rate),
            "days_data": []
        },
        "rate_data": {
            "exchange_rate": str(rate_exchange_rate),
            "days_data": []
        }
    }
    
    # 处理两种模式的数据，统一数据获取优先级
    for mode in ["rmb", "rate"]:
        # 【优先级1】使用文件中的群组数据（最新状态，最高优先级）
        mode_data = file_group_data.get(f"{mode}_data", {})
        
        # 【优先级2】如果文件中没有群组数据，尝试从根级别获取（兼容旧格式）
        if not mode_data.get("current_transactions") and not mode_data.get("history"):
            mode_data = file_data.get(f"{mode}_data", {})
        current_transactions = mode_data.get("current_transactions", [])
        daily_initial_raw = mode_data.get("daily_initial", "0.00")
        
        # 处理daily_initial的格式，确保它是字典格式
        if isinstance(daily_initial_raw, str):
            daily_initial = {"income": "0", "outcome": daily_initial_raw}
        else:
            daily_initial = daily_initial_raw if isinstance(daily_initial_raw, dict) else {"income": "0", "outcome": "0"}
        
        # 检查当前数据是否有内容
        # 使用Decimal进行数值比较，避免字符串比较导致的问题
        from decimal import Decimal
        has_current_data = (current_transactions or 
                           Decimal(daily_initial.get("income", "0")) != Decimal("0") or 
                           Decimal(daily_initial.get("outcome", "0")) != Decimal("0"))
        
        # 添加当前未结转的交易数据
        if has_current_data:
            historical_data[f"{mode}_data"]["days_data"].append({
                "date": today_str,
                "transactions": current_transactions,
                "daily_initial": daily_initial,
                "is_current": True
            })
        
        # 添加历史记录中的数据
        history = mode_data.get("history", [])
        
        if days is None:
            # 获取所有历史数据
            # 处理history可能是字典或列表的情况
            if isinstance(history, dict):
                # 如果是字典格式（旧版本兼容）
                for date_str in sorted(history.keys(), reverse=True):
                    day_data = history[date_str]
                    daily_initial_hist = day_data.get("daily_initial", "0.00")
                    
                    # 处理历史数据中的daily_initial格式
                    if isinstance(daily_initial_hist, str):
                        daily_initial_dict = {"income": "0", "outcome": daily_initial_hist}
                    else:
                        daily_initial_dict = daily_initial_hist if isinstance(daily_initial_hist, dict) else {"income": "0", "outcome": "0"}
                        
                    historical_data[f"{mode}_data"]["days_data"].append({
                        "date": date_str,
                        "transactions": day_data.get("transactions", []),
                        "daily_initial": daily_initial_dict,
                        "is_current": False
                    })
            elif isinstance(history, list):
                # 如果是列表格式（新版本）
                for day_data in sorted(history, key=lambda x: x.get("date", ""), reverse=True):
                    daily_initial_hist = day_data.get("daily_initial", {"income": "0", "outcome": "0"})
                    
                    # 处理历史数据中的daily_initial格式
                    if isinstance(daily_initial_hist, str):
                        daily_initial_dict = {"income": "0", "outcome": daily_initial_hist}
                    else:
                        daily_initial_dict = daily_initial_hist if isinstance(daily_initial_hist, dict) else {"income": "0", "outcome": "0"}
                        
                    historical_data[f"{mode}_data"]["days_data"].append({
                        "date": day_data.get("date", ""),
                        "transactions": day_data.get("transactions", []),
                        "daily_initial": daily_initial_dict,
                        "is_current": False
                    })
        else:
            # 获取指定天数的历史数据
            for i in range(1, days):
                past_date = (now - timedelta(days=i)).strftime("%Y-%m-%d")
                if past_date in history:
                    day_data = history[past_date]
                    daily_initial_hist = day_data.get("daily_initial", "0.00")
                    
                    # 处理历史数据中的daily_initial格式
                    if isinstance(daily_initial_hist, str):
                        daily_initial_dict = {"income": "0", "outcome": daily_initial_hist}
                    else:
                        daily_initial_dict = daily_initial_hist if isinstance(daily_initial_hist, dict) else {"income": "0", "outcome": "0"}
                        
                    historical_data[f"{mode}_data"]["days_data"].append({
                        "date": past_date,
                        "transactions": day_data.get("transactions", []),
                        "daily_initial": daily_initial_dict,
                        "is_current": False
                    })
    
    return historical_data


def check_has_data(historical_data):
    """
    基于historical_data统一检查数据存在性
    
    Args:
        historical_data: get_historical_data返回的历史数据字典
        
    Returns:
        bool: 如果存在任何交易数据返回True，否则返回False
    """
    # 检查两种模式的数据
    for mode in ["rmb", "rate"]:
        mode_data = historical_data.get(f"{mode}_data", {})
        days_data = mode_data.get("days_data", [])
        
        # 检查每天的数据是否包含实际交易
        for day_data in days_data:
            transactions = day_data.get("transactions", [])
            if transactions:  # 有实际交易记录
                return True
    
    return False


def get_transaction_amount(transaction):
    """
    获取交易金额，兼容收入和支出交易的不同字段结构
    
    Args:
        transaction: 交易记录字典
        
    Returns:
        str: 交易金额字符串
    """
    # 收入交易使用actual字段（实际到账金额）
    if transaction.get("type") == "入账":
        return transaction.get("actual", "0")
    # 支出交易使用amount字段
    elif transaction.get("type") == "出账":
        return transaction.get("amount", "0")
    else:
        # 兼容旧数据格式
        if transaction.get("type") == "income":
            return transaction.get("actual", "0")
        else:
            return transaction.get("amount", "0")


def generate_dual_mode_bill(chat_id):
    """
    生成包含人民币模式和汇率模式的双模式账单
    
    Args:
        chat_id: 群组或用户ID
        
    Returns:
        str: 包含两种模式数据的账单内容
    """
    try:
        # 获取bot.py中的函数
        bot_funcs = get_bot_functions()
        get_group_data = bot_funcs['get_group_data']
        get_exchange_rate_for_mode = bot_funcs['get_exchange_rate_for_mode']
        get_daily_initial_value = bot_funcs['get_daily_initial_value']
        
        # 获取历史数据（包含两种模式）
        historical_data = get_historical_data(chat_id, days=None)
        
        # 获取基础数据
        group = get_group_data(chat_id)
        if group is None:
            print(f"错误: 群组不存在，chat_id: {chat_id}")
            return None
        service_fee = Decimal(group.get("service_fee", "0.0"))
        
        # 获取两种模式的汇率
        rmb_exchange_rate = get_exchange_rate_for_mode(chat_id, "rmb")
        rate_exchange_rate = get_exchange_rate_for_mode(chat_id, "rate")
        
        # 检查是否有任何交易数据
        has_transactions = False
        for mode in ["rmb", "rate"]:
            mode_data = historical_data.get(f"{mode}_data", {})
            days_data = mode_data.get("days_data", [])
            for day_data in days_data:
                transactions = day_data.get("transactions", [])
                if transactions:
                    has_transactions = True
                    break
            if has_transactions:
                break
        
        # 如果没有任何交易数据，返回None
        if not has_transactions:
            print(f"群组 {chat_id} 没有交易数据，返回None")
            return None
        
        # 构建账单内容
        bill = ["<b>═══ 财务账单报告 ═══</b>"]
        bill.append(f"<b>生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</b>")
        bill.append("")
        
        # 处理两种模式的数据
        for mode in ["rmb", "rate"]:
            mode_data = historical_data.get(f"{mode}_data", {})
            days_data = mode_data.get("days_data", [])
            
            if mode == "rmb":
                bill.append("<b>═══════════════════【人民币模式数据】═══════════════════</b>")
                exchange_rate = rmb_exchange_rate
                currency_symbol = "元"
            else:
                bill.append("<b>═══════════════════【汇率模式数据】═══════════════════</b>")
                exchange_rate = rate_exchange_rate
                currency_symbol = "U"
            
            # 统计该模式下的所有交易
            all_income = []
            all_outcome = []
            total_initial_income = Decimal('0')
            total_initial_outcome = Decimal('0')
            
            for day_data in days_data:
                transactions = day_data.get("transactions", [])
                daily_initial = day_data.get("daily_initial", {})
                
                # 收集交易记录
                day_income = [t for t in transactions if t.get("type") == "入账"]
                day_outcome = [t for t in transactions if t.get("type") == "出账"]
                all_income.extend(day_income)
                all_outcome.extend(day_outcome)
                
                # 累计初始余额 - 使用get_daily_initial_value函数安全处理daily_initial
                daily_initial_value = get_daily_initial_value(daily_initial)
                total_initial_outcome += daily_initial_value
                
                # 如果daily_initial是字典格式，还需要累计income部分
                if isinstance(daily_initial, dict):
                    total_initial_income += Decimal(daily_initial.get("income", "0"))
            
            # 计算统计数据
            if mode == "rate":
                # 汇率模式：入账使用历史汇率转换，出账直接累计USDT
                total_income_amount = Decimal('0')
                for t in all_income:
                    transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                    if transaction_rate > 0:
                        total_income_amount += (Decimal(t.get("actual", "0")) / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                total_income_amount = total_income_amount.quantize(Decimal('0.00'))
                
                # 出账：直接累计USDT金额（出账在汇率模式下直接记录USDT金额）
                total_outcome_amount = sum((Decimal(t.get("amount", "0")) for t in all_outcome), Decimal('0'))
                total_outcome_amount = total_outcome_amount.quantize(Decimal('0.00'))
                
                # 初始余额转换为USDT - 使用截断取整
                initial_balance = (total_initial_outcome / exchange_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if exchange_rate > 0 else Decimal('0')
                # USDT余额 = 初始USDT + 入账USDT - 出账USDT，使用截断取整
                remaining_balance = (initial_balance + total_income_amount - total_outcome_amount).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
            else:
                # 人民币模式：直接累计金额
                total_income_amount = sum((Decimal(t.get("actual", "0")) for t in all_income), Decimal('0'))
                total_outcome_amount = sum((Decimal(t.get("amount", "0")) for t in all_outcome), Decimal('0'))
                initial_balance = total_initial_outcome
                remaining_balance = (initial_balance + total_income_amount - total_outcome_amount).quantize(Decimal('0.00'))
            
            # 显示交易明细
            if all_income:
                bill.append(f"\n<b>【入款明细】（{len(all_income)}笔）</b>")
                for t in all_income:
                    # 生成消息链接（与generate_detailed_bill保持一致）
                    try:
                        chat_id_str = str(chat_id)
                        if chat_id_str.startswith("-100"):
                            chat_id_part = chat_id_str[4:]  # 移除"-100"前缀
                            url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                        else:
                            url = f"https://t.me/{chat_id}/{t.get('original_msg_id', 0)}"
                    except Exception:
                        url = "#"  # 如果生成链接失败，使用占位符
                    
                    if mode == "rate":
                        # 汇率模式显示（包含消息链接）
                        actual_amount = Decimal(t.get('actual', '0'))
                        transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))
                        usdt_amount = (actual_amount / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN) if transaction_rate > 0 else Decimal('0')
                        bill.append(
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ CNY: <a href='{url}'>+{actual_amount:.2f}元</a>\n"
                            f"│ 实到: {actual_amount:.2f}/{transaction_rate:.2f}={usdt_amount:.2f}U\n"
                        )
                    else:
                        # 人民币模式显示（包含消息链接）
                        fee_amount = (Decimal(t.get("raw", "0")) - Decimal(t.get("actual", "0"))).quantize(Decimal('0.00'))
                        bill.append(
                            f"│ 时间: {t.get('time', '未知时间')}\n"
                            f"│ 金额: <a href='{url}'>+{Decimal(t.get('raw', '0')):.2f}元</a>\n"
                            f"│ 手续费({Decimal(t.get('fee', '0')):.2f}%): -{fee_amount:.2f}元\n"
                            f"│ 实际到账: <b>{Decimal(t.get('actual', '0')):.2f}元</b>\n"
                        )
            
            if all_outcome:
                bill.append(f"<b>【出款明细】（{len(all_outcome)}笔）</b>")
                for t in all_outcome:
                    # 生成消息链接（与generate_detailed_bill保持一致）
                    try:
                        chat_id_str = str(chat_id)
                        if chat_id_str.startswith("-100"):
                            chat_id_part = chat_id_str[4:]  # 移除"-100"前缀
                            url = f"https://t.me/c/{chat_id_part}/{t.get('original_msg_id', 0)}"
                        else:
                            url = f"https://t.me/{chat_id}/{t.get('original_msg_id', 0)}"
                    except Exception:
                        url = "#"  # 如果生成链接失败，使用占位符
                    
                    amount = Decimal(t.get('amount', '0'))
                    bill.append(
                        f"│ 时间: {t.get('time', '未知时间')}\n"
                        f"│ 出账: <a href='{url}'>-{amount:.2f}{currency_symbol}</a>\n"
                    )
            
            # 显示统计信息
            bill.append("\n<b>════ 财务统计 ════</b>")
            # 人民币模式强制显示全局汇率字段，即使值为0也显示"0.00"而非"未设置"
            rate_display = f"{exchange_rate:.2f}"
            bill.extend([
                f"▪ 当前汇率: {rate_display}",
                f"▪ 当日入款: {total_income_amount:.2f}{currency_symbol}",
                f"▪ 当日出款: {total_outcome_amount:.2f}{currency_symbol}",
                f"▪ 资金余额: {remaining_balance:.2f}{currency_symbol}"
            ])
            
            if mode == "rmb":
                bill.append(f"▪ 全局费率: {service_fee:.2f}%")
                # 人民币模式下USDT余额计算：使用历史汇率而非当前汇率
                if exchange_rate > 0:
                    # 人民币模式下USDT余额计算（替换原逐笔出账汇率转换逻辑）
                    # 总入账USDT（基于每笔入账历史汇率，保留原逻辑）
                    total_income_usdt = Decimal('0')
                    for t in all_income:
                        transaction_rate = Decimal(t.get("exchange_rate", str(exchange_rate)))  # 强制使用历史汇率
                        if transaction_rate > 0:
                            total_income_usdt += (Decimal(t.get("actual", "0")) / transaction_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                        else:
                            # 兼容性：对无exchange_rate字段的旧交易记录警告（不影响主流程）
                            print(f"警告：交易记录缺少exchange_rate字段，使用当前汇率: {t}")
                    total_income_usdt = total_income_usdt.quantize(Decimal('0.00'))
                    
                    # 总入账人民币金额
                    total_income_cny = sum((Decimal(t.get("actual", "0")) for t in all_income), Decimal('0'))
                    
                    # 按比例计算总出账USDT
                    total_outcome_cny = sum((Decimal(t.get("amount", "0")) for t in all_outcome), Decimal('0'))
                    if total_income_cny > Decimal('0') and total_outcome_cny > Decimal('0'):
                        outcome_ratio = total_outcome_cny / total_income_cny
                        total_outcome_usdt = (total_income_usdt * outcome_ratio).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                    else:
                        total_outcome_usdt = Decimal('0.00')
                    
                    # 计算USDT余额（保持初始USDT逻辑）
                    initial_usdt = (initial_balance / exchange_rate).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                    usdt_balance = (initial_usdt + total_income_usdt - total_outcome_usdt).quantize(Decimal('0.00'), rounding=ROUND_DOWN)
                    bill.append(f"▪ USDT余额: {usdt_balance:.2f}个")
            
            bill.append("<b>════════════════</b>")
            
            # 在人民币模式和汇率模式之间添加分割线
            if mode == "rmb":
                bill.append("")
                bill.append("════════════════════════════════════════════════════════════════════════════")
                bill.append("")
        
        bill.append("<b>═══════════════════</b>")
        return "\n".join(bill)
        
    except Exception as e:
        print(f"双模式账单生成失败: {str(e)}")
        return "⚠️ 双模式账单生成失败，请联系客服"


def format_amount_for_export(amount, exchange_rate, mode):
    """
    格式化金额用于导出
    
    Args:
        amount: 金额字符串
        exchange_rate: 汇率
        mode: 显示模式
        
    Returns:
        str: 格式化后的金额字符串
    """
    if mode == "rate":
        # 汇率模式：显示人民币金额 = USDT等值
        usdt_value = Decimal(amount) / Decimal(exchange_rate)
        return f"{amount}元 = {usdt_value.quantize(Decimal('0.00'))}U"
    else:
        # 人民币模式：只显示人民币金额
        return f"{amount}元"


# generate_bill_content函数已移除，现在所有文件生成函数都直接使用generate_detailed_bill作为内容源


def generate_txt_file(chat_id, user_info, filename):
    """
    生成TXT格式账单文件（双模式）
    
    Args:
        chat_id: 群组或用户ID
        user_info: 用户信息字典，包含用户名等
        filename: 文件名
        
    Returns:
        str: 生成的文件路径，如果失败返回None
    """
    try:
        # 使用新的双模式账单生成函数
        bill_content = generate_dual_mode_bill(chat_id)
        
        # 检查账单内容是否生成成功
        if not bill_content or bill_content.strip() == "":
            print(f"错误: 账单内容为空，chat_id: {chat_id}")
            return None
        
        # 移除HTML标签，转换为纯文本格式，但保留消息链接
        import re
        # 将HTML链接转换为纯文本格式：显示文本 (链接URL)
        # 修复：匹配单引号的href属性
        text_content = re.sub(r'<a href=\'([^\']*)\'>([^<]*)</a>', r'\2 (\1)', bill_content)
        # 移除其他HTML标签
        text_content = re.sub(r'<[^>]*>', '', text_content)
        
        # 构建顶部信息
        from datetime import datetime
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        # 安全地获取用户名
        username = "未知用户"
        try:
            if user_info:
                username = getattr(user_info, 'username', None) or getattr(user_info, 'first_name', '未知用户')
                if not username or username.strip() == "":
                    username = "未知用户"
        except Exception as e:
            print(f"警告: 获取用户名失败: {e}")
            username = "未知用户"
        
        top_info = [
            f"▪ 群组ID: {chat_id}",
            f"▪ 操作人: {username}",
            f"▪ 生成时间: {current_time}",
            "════════════════════════════"
        ]
        
        # 组合完整内容
        full_content = "\n".join(top_info) + "\n" + text_content
        
        # 确保文件内容不为空
        if not full_content or full_content.strip() == "":
            print(f"错误: 最终文件内容为空，chat_id: {chat_id}")
            return None
        
        # 写入TXT文件
        try:
            with open(filename, 'w', encoding='utf-8') as f:
                f.write(full_content)
            
            # 验证文件是否成功创建
            if not os.path.exists(filename):
                print(f"错误: 文件创建失败，filename: {filename}")
                return None
                
            # 验证文件大小
            file_size = os.path.getsize(filename)
            if file_size == 0:
                print(f"错误: 文件大小为0，filename: {filename}")
                return None
                
            return filename
            
        except IOError as e:
            print(f"错误: 文件写入失败: {e}")
            return None
            
    except Exception as e:
        print(f"错误: 生成TXT文件时发生异常: {e}")
        return None








async def handle_bill_download(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    处理账单下载请求
    
    Args:
        update: Telegram更新对象
        context: 上下文对象
    """
    # 获取bot.py中的函数
    bot_funcs = get_bot_functions()
    check_permission = bot_funcs['check_permission']
    get_keyboard = bot_funcs['get_keyboard']
    
    chat_id = update.effective_chat.id  # 获取聊天ID
    user_id = update.effective_user.id  # 获取用户ID
    processing_msg = None  # 初始化处理消息变量
    file_path = None  # 初始化文件路径变量
    
    # 权限检查 - 修复参数顺序：chat_id在前，user_id在后
    if not check_permission(chat_id, user_id):
        await update.message.reply_text(
            "❌ 您没有权限执行此操作",
            reply_markup=get_keyboard(chat_id)
        )
        return
    
    try:
        # 发送处理中消息
        processing_msg = await update.message.reply_text(
            "⏳ 正在生成TXT格式账单，请稍候...",
            reply_markup=get_keyboard(chat_id)
        )
        
        # 【修复】使用统一的数据获取和检查逻辑
        # 获取历史数据（完全基于文件数据）
        historical_data = get_historical_data(chat_id, days=3)
        
        # 使用统一的数据存在性检查函数
        has_data = check_has_data(historical_data)
        
        if not has_data:
            # 安全地编辑消息
            try:
                await processing_msg.edit_text(
                    "❌ 暂无账单数据可下载\n请先添加一些收支记录后再尝试下载账单",
                    reply_markup=get_keyboard(chat_id)
                )
            except Exception:
                # 如果编辑失败，发送新消息
                await update.message.reply_text(
                    "❌ 暂无账单数据可下载\n请先添加一些收支记录后再尝试下载账单",
                    reply_markup=get_keyboard(chat_id)
                )
            return
        
        # 生成文件名
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"bill_{chat_id}_{timestamp}.txt"
        
        # 获取用户信息
        user_info = update.effective_user
        
        # 生成TXT文件
        file_path = generate_txt_file(chat_id, user_info, filename)
        
        # 检查文件是否生成成功
        if file_path is None or not os.path.exists(file_path):
            # 安全地编辑消息
            try:
                await processing_msg.edit_text(
                    "❌ TXT文件生成失败\n文件生成过程中出现错误，请稍后重试",
                    reply_markup=get_keyboard(chat_id)
                )
            except Exception:
                # 如果编辑失败，发送新消息
                await update.message.reply_text(
                    "❌ TXT文件生成失败\n文件生成过程中出现错误，请稍后重试",
                    reply_markup=get_keyboard(chat_id)
                )
            return
        
        # 发送文件
        with open(file_path, 'rb') as file:
            await context.bot.send_document(
                chat_id=chat_id,
                document=file,
                filename=f"财务账单_{timestamp}.txt",
                caption=f"📊 财务账单报告 (TXT格式)\n"
                       f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                       f"数据范围: 全部历史数据",
                reply_markup=get_keyboard(chat_id)
            )
        
        # 安全地删除处理中消息
        try:
            if processing_msg:
                await processing_msg.delete()
        except Exception:
            # 删除失败不影响主要功能
            pass
        
        # 发送成功消息
        await update.message.reply_text(
            "✅ TXT格式账单已生成并发送",
            reply_markup=get_keyboard(chat_id)
        )
        
    except Exception as e:
        # 错误处理 - 安全地处理消息
        try:
            if processing_msg:
                await processing_msg.edit_text(
                    f"❌ 账单生成失败: {str(e)}",
                    reply_markup=get_keyboard(chat_id)
                )
            else:
                await update.message.reply_text(
                    f"❌ 账单生成失败: {str(e)}",
                    reply_markup=get_keyboard(chat_id)
                )
        except Exception:
            # 如果消息编辑失败，发送新消息
            await update.message.reply_text(
                f"❌ 账单生成失败: {str(e)}",
                reply_markup=get_keyboard(chat_id)
            )
    
    finally:
        # 清理临时文件
        try:
            if file_path and os.path.exists(file_path):
                os.remove(file_path)  # 删除临时文件，避免占用空间
        except Exception as e:
            # 文件删除失败不影响主要功能，只记录错误
            print(f"警告: 临时文件删除失败: {e}")