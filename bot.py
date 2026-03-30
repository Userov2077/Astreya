#!/usr/bin/env python3
"""
ФИНАНСОВЫЙ БОТ-АССИСТЕНТ С ИИ - ОБЛАЧНАЯ ВЕРСИЯ
Токены загружаются из переменных окружения
"""

import ssl
ssl._create_default_https_context = ssl._create_unverified_context

import os
import gspread
from oauth2client.service_account import ServiceAccountCredentials
from google import genai
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, CallbackQueryHandler
from datetime import datetime, timedelta
import re
import json
import asyncio
import logging

# ============================================================
# ЗАГРУЗКА ТОКЕНОВ ИЗ ПЕРЕМЕННЫХ ОКРУЖЕНИЯ
# ============================================================

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
YOUR_TELEGRAM_ID = int(os.environ.get("YOUR_TELEGRAM_ID", 0))
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GOOGLE_CREDENTIALS_JSON = os.environ.get("GOOGLE_CREDENTIALS_JSON")
SHEET_NAME = os.environ.get("SHEET_NAME", "AstreyaV")
CURRENCY = os.environ.get("CURRENCY", "₽")
EXPENSE_CATEGORIES = ('Еда', 'Транспорт', 'Развлечения', 'Здоровье', 'Дом', 'Прочее')

if not TELEGRAM_TOKEN:
    raise ValueError("TELEGRAM_TOKEN не установлен!")
if not GEMINI_API_KEY:
    raise ValueError("GEMINI_API_KEY не установлен!")
if not GOOGLE_CREDENTIALS_JSON:
    raise ValueError("GOOGLE_CREDENTIALS_JSON не установлен!")

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ============================================================
# ПОДКЛЮЧЕНИЕ К GOOGLE SHEETS
# ============================================================

class FinanceDatabase:
    def __init__(self):
        try:
            import tempfile
            creds_dict = json.loads(GOOGLE_CREDENTIALS_JSON)
            
            with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
                json.dump(creds_dict, f)
                creds_file = f.name
            
            scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
            creds = ServiceAccountCredentials.from_json_keyfile_name(creds_file, scope)
            self.client = gspread.authorize(creds)
            self.sheet = self.client.open(SHEET_NAME)
            self.balance_ws = self.sheet.worksheet('Баланс')
            self.transactions_ws = self.sheet.worksheet('Траты')
            
            os.unlink(creds_file)
            logger.info(f"✅ Подключен к Google Sheets: {SHEET_NAME}")
        except Exception as e:
            logger.error(f"Ошибка: {e}")
            raise
    
    def get_balance(self) -> int:
        try:
            val = self.balance_ws.acell('B2').value
            return int(val) if val and str(val).replace('-', '').isdigit() else 0
        except:
            return 0
    
    def update_balance(self, new_balance: int) -> bool:
        try:
            self.balance_ws.update_acell('B2', str(new_balance))
            self.balance_ws.update_acell('B4', datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            return True
        except Exception as e:
            logger.error(f"Ошибка обновления баланса: {e}")
            return False
    
    def add_expense(self, product: str, amount: int, category: str, note: str = '') -> bool:
        try:
            current = self.get_balance()
            new_balance = current - amount
            if not self.update_balance(new_balance):
                return False
            row = [datetime.now().strftime('%Y-%m-%d %H:%M:%S'), category, product.strip(), amount, note]
            self.transactions_ws.append_row(row)
            return True
        except Exception as e:
            logger.error(f"Ошибка: {e}")
            return False
    
    def add_income(self, source: str, amount: int, note: str = '') -> bool:
        try:
            current = self.get_balance()
            new_balance = current + amount
            if not self.update_balance(new_balance):
                return False
            row = [datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'Доход', source.strip(), amount, note]
            self.transactions_ws.append_row(row)
            return True
        except Exception as e:
            logger.error(f"Ошибка: {e}")
            return False
    
    def get_expenses_by_period(self, days: int = 30) -> dict:
        try:
            records = self.transactions_ws.get_all_records()
            cutoff = datetime.now() - timedelta(days=days)
            expenses = {}
            for row in records:
                if row.get('Категория') == 'Доход':
                    continue
                try:
                    row_date = datetime.strptime(row['Дата'], '%Y-%m-%d %H:%M:%S')
                    if row_date >= cutoff:
                        cat = row.get('Категория', 'Прочее')
                        amt = row.get('Сумма', 0)
                        if isinstance(amt, str):
                            amt = int(amt) if amt.isdigit() else 0
                        expenses[cat] = expenses.get(cat, 0) + amt
                except:
                    continue
            return expenses
        except:
            return {}

# ============================================================
# ИИ-АССИСТЕНТ
# ============================================================

class RealAI:
    def __init__(self):
        self.client = genai.Client(api_key=GEMINI_API_KEY)
        self.model = "gemini-2.5-flash"
        self.conversation_history = {}
        logger.info(f"✅ ИИ-ассистент инициализирован")
    
    async def chat(self, user_message: str, user_id: int, context: dict = None) -> str:
        try:
            if user_id not in self.conversation_history:
                self.conversation_history[user_id] = []
            
            history = self.conversation_history[user_id][-10:]
            history_str = "\n".join(history) if history else ""
            
            context_str = f"\nКонтекст: баланс {context.get('balance', 0)} {CURRENCY}" if context else ""
            
            prompt = f"""Ты - Финик, живой собеседник и друг. Отвечай как человек, коротко и естественно.
Ты можешь говорить на любые темы: финансы, жизнь, любовь, погода, всё что угодно.
{history_str}
{context_str}
Пользователь: {user_message}
Финик:"""
            
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model,
                contents=prompt
            )
            answer = response.text.strip()
            
            self.conversation_history[user_id].append(f"Пользователь: {user_message}")
            self.conversation_history[user_id].append(f"Финик: {answer}")
            
            if len(self.conversation_history[user_id]) > 50:
                self.conversation_history[user_id] = self.conversation_history[user_id][-50:]
            
            return answer
        except Exception as e:
            logger.error(f"Ошибка ИИ: {e}")
            return "😊 Привет! Я здесь. Напиши что-нибудь!"
    
    async def analyze_expenses(self, expenses: dict, balance: int) -> str:
        if not expenses:
            return "📝 Добавь несколько трат, и я смогу дать совет!"
        
        total = sum(expenses.values())
        prompt = f"""Проанализируй траты: баланс {balance} {CURRENCY}, всего потрачено {total} {CURRENCY}, категории: {json.dumps(expenses)}.
Дай короткий совет (2-3 предложения) с эмодзи."""
        
        try:
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model,
                contents=prompt
            )
            return response.text.strip()
        except:
            return "📊 Записывай траты - это первый шаг к экономии!"
    
    async def financial_horoscope(self, balance: int) -> str:
        prompt = f"""Придумай короткий финансовый гороскоп (2 предложения) с юмором. Баланс: {balance} {CURRENCY}."""
        try:
            response = await asyncio.to_thread(
                self.client.models.generate_content,
                model=self.model,
                contents=prompt
            )
            return f"🔮 {response.text.strip()}"
        except:
            return "💰 Сегодня отличный день для финансовых побед!"

# ============================================================
# ОСНОВНОЙ БОТ
# ============================================================

class FinanceBot:
    def __init__(self):
        self.db = FinanceDatabase()
        self.ai = RealAI()
        self.user_modes = {}
    
    def get_main_keyboard(self):
        keyboard = [
            [InlineKeyboardButton("💸 Расход", callback_data="add_expense"),
             InlineKeyboardButton("💰 Доход", callback_data="add_income")],
            [InlineKeyboardButton("📊 Статистика", callback_data="stats"),
             InlineKeyboardButton("💡 Совет", callback_data="advice")],
            [InlineKeyboardButton("💬 Поговорить", callback_data="free_chat"),
             InlineKeyboardButton("🔮 Гороскоп", callback_data="horoscope")]
        ]
        return InlineKeyboardMarkup(keyboard)
    
    def get_back_keyboard(self):
        return InlineKeyboardMarkup([[InlineKeyboardButton("🏠 Меню", callback_data="main_menu")]])
    
    def get_chat_keyboard(self):
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("❓ Совет", callback_data="advice"),
             InlineKeyboardButton("🏠 Меню", callback_data="main_menu")]
        ])
    
    async def start(self, update: Update, context):
        if update.effective_user.id != YOUR_TELEGRAM_ID:
            await update.message.reply_text("Извини, я только для хозяина 😊")
            return
        
        balance = self.db.get_balance()
        await update.message.reply_text(
            f"💸 **Привет! Я Финик**\n\n💰 Баланс: {balance} {CURRENCY}\n\n"
            f"**Команды:**\n• `-500 кофе` - расход\n• `+50000 зарплата` - доход\n"
            f"• Просто напиши что угодно - я отвечу\n\n👇 Выбери действие:",
            parse_mode='Markdown',
            reply_markup=self.get_main_keyboard()
        )
    
    async def handle_expense(self, update: Update, text: str):
        match = re.match(r'^-(\d+)\s+([а-яА-Яa-zA-Z\s]+?)(?:\s+([а-яА-Яa-zA-Z]+))?$', text.strip())
        if not match:
            await update.message.reply_text(f"❌ Формат: `-500 кофе`\nКатегории: {', '.join(EXPENSE_CATEGORIES)}", parse_mode='Markdown')
            return
        
        amount = int(match.group(1))
        product = match.group(2).strip()
        category = match.group(3) if match.group(3) else 'Прочее'
        if category not in EXPENSE_CATEGORIES:
            category = 'Прочее'
        
        if self.db.add_expense(product, amount, category):
            new_balance = self.db.get_balance()
            await update.message.reply_text(f"✅ -{amount} {CURRENCY} на {product}\n💰 Осталось: {new_balance} {CURRENCY}", reply_markup=self.get_main_keyboard())
        else:
            await update.message.reply_text("❌ Ошибка!", reply_markup=self.get_main_keyboard())
    
    async def handle_income(self, update: Update, text: str):
        match = re.match(r'^\+(\d+)\s*(.*)$', text.strip())
        if not match:
            await update.message.reply_text("❌ Формат: `+50000 зарплата`", parse_mode='Markdown')
            return
        
        amount = int(match.group(1))
        source = match.group(2).strip() if match.group(2) else "Пополнение"
        
        if self.db.add_income(source, amount):
            new_balance = self.db.get_balance()
            await update.message.reply_text(f"💰 +{amount} {CURRENCY}\n💰 Баланс: {new_balance} {CURRENCY}", reply_markup=self.get_main_keyboard())
        else:
            await update.message.reply_text("❌ Ошибка!", reply_markup=self.get_main_keyboard())
    
    async def show_stats(self, update: Update, query=None):
        balance = self.db.get_balance()
        expenses = self.db.get_expenses_by_period(30)
        total = sum(expenses.values())
        
        text = f"📊 **Статистика**\n\n💰 Баланс: {balance} {CURRENCY}\n💸 Расходы за 30 дней: {total} {CURRENCY}\n\n"
        if expenses:
            for cat, amt in sorted(expenses.items(), key=lambda x: x[1], reverse=True)[:5]:
                text += f"• {cat}: {amt} {CURRENCY}\n"
        else:
            text += "📝 Нет данных о расходах\n"
        
        if query:
            await query.edit_message_text(text, parse_mode='Markdown', reply_markup=self.get_back_keyboard())
        else:
            await update.message.reply_text(text, parse_mode='Markdown', reply_markup=self.get_main_keyboard())
    
    async def show_advice(self, update: Update, query=None):
        if query:
            await query.edit_message_text("🤔 Анализирую...")
        
        balance = self.db.get_balance()
        expenses = self.db.get_expenses_by_period(30)
        advice = await self.ai.analyze_expenses(expenses, balance)
        
        if query:
            await query.edit_message_text(f"💡 {advice}", reply_markup=self.get_back_keyboard())
        else:
            await update.message.reply_text(f"💡 {advice}", reply_markup=self.get_main_keyboard())
    
    async def show_horoscope(self, update: Update, query=None):
        balance = self.db.get_balance()
        horoscope = await self.ai.financial_horoscope(balance)
        
        if query:
            await query.edit_message_text(horoscope, reply_markup=self.get_back_keyboard())
        else:
            await update.message.reply_text(horoscope, reply_markup=self.get_main_keyboard())
    
    async def free_chat(self, update: Update, context: ContextTypes.DEFAULT_TYPE, user_message: str):
        context_data = {'balance': self.db.get_balance()}
        response = await self.ai.chat(user_message, update.effective_user.id, context_data)
        await update.message.reply_text(response, reply_markup=self.get_chat_keyboard())
    
    async def button_callback(self, update: Update, context):
        query = update.callback_query
        await query.answer()
        
        if update.effective_user.id != YOUR_TELEGRAM_ID:
            return
        
        action = query.data
        
        if action == "main_menu":
            balance = self.db.get_balance()
            await query.edit_message_text(f"🏠 **Главное меню**\n💰 Баланс: {balance} {CURRENCY}", parse_mode='Markdown', reply_markup=self.get_main_keyboard())
        elif action == "add_expense":
            self.user_modes[update.effective_user.id] = 'waiting_expense'
            await query.edit_message_text("💸 Напиши: `-500 кофе`\nДля отмены /cancel", parse_mode='Markdown', reply_markup=self.get_back_keyboard())
        elif action == "add_income":
            self.user_modes[update.effective_user.id] = 'waiting_income'
            await query.edit_message_text("💰 Напиши: `+50000 зарплата`\nДля отмены /cancel", parse_mode='Markdown', reply_markup=self.get_back_keyboard())
        elif action == "stats":
            await self.show_stats(update, query)
        elif action == "advice":
            await self.show_advice(update, query)
        elif action == "free_chat":
            self.user_modes[update.effective_user.id] = 'free_chat'
            await query.edit_message_text("💬 Режим общения. Просто напиши что угодно!", reply_markup=self.get_chat_keyboard())
        elif action == "horoscope":
            await self.show_horoscope(update, query)

# ============================================================
# ГЛАВНЫЙ ОБРАБОТЧИК
# ============================================================

async def message_router(update: Update, context: ContextTypes.DEFAULT_TYPE, bot: FinanceBot):
    user_id = update.effective_user.id
    if user_id != YOUR_TELEGRAM_ID:
        return
    
    text = update.message.text
    
    if text == '/cancel':
        bot.user_modes[user_id] = None
        await update.message.reply_text("✅ Отменено!", reply_markup=bot.get_main_keyboard())
        return
    
    mode = bot.user_modes.get(user_id)
    
    if mode == 'waiting_expense':
        await bot.handle_expense(update, text)
        bot.user_modes[user_id] = None
    elif mode == 'waiting_income':
        await bot.handle_income(update, text)
        bot.user_modes[user_id] = None
    elif mode == 'free_chat':
        await bot.free_chat(update, context, text)
    elif text.startswith('-'):
        await bot.handle_expense(update, text)
    elif text.startswith('+'):
        await bot.handle_income(update, text)
    else:
        bot.user_modes[user_id] = 'free_chat'
        await bot.free_chat(update, context, text)

# ============================================================
# ЗАПУСК
# ============================================================

def main():
    print("=" * 60)
    print("🚀 ЗАПУСК ФИНАНСОВОГО БОТА (ОБЛАЧНАЯ ВЕРСИЯ)")
    print("=" * 60)
    print(f"📱 Telegram ID: {YOUR_TELEGRAM_ID}")
    print(f"📊 Таблица: {SHEET_NAME}")
    print("=" * 60)
    
    bot = FinanceBot()
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    
    application.add_handler(CommandHandler("start", bot.start))
    application.add_handler(CallbackQueryHandler(bot.button_callback))
    
    async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await message_router(update, context, bot)
    
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    
    print("✅ Бот готов! Напиши /start в Telegram")
    print("=" * 60)
    
    application.run_polling()

if __name__ == '__main__':
    main()