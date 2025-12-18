import logging
import json
import os
import random
import string
import asyncio
import aiofiles
from datetime import datetime, timedelta
from typing import Dict, List, Tuple
from io import BytesIO
import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes
from telegram.constants import ParseMode

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Файлы данных
USERS_FILE = 'users.json'
KEYS_FILE = 'keys.json'
INVITES_FILE = 'invites.json'
BANNED_FILE = 'banned.json'

# Админы бота
ADMIN_IDS = [7638984668, 7881378628]

# Ссылка для покупки инвайта
INVITE_SHOP_URL = "https://t.me/Lib_ls"

# Ссылка на файл на GitHub
GITHUB_FILE_URL = "https://raw.githubusercontent.com/police22t/ratki_for_bot/main/Nexus_loader.exe"

# Цены на подписки (в рублях)
SUBSCRIPTION_PRICES = {
    30: 600,  # 30 дней - 600 руб
    365: 1300,  # 365 дней - 1300 руб
    'lifetime': 2000  # Бессрочная - 2000 руб
}


class Database:
    def __init__(self):
        self.users = {}
        self.keys = {}
        self.invites = {}
        self.banned = {}
        self.loaded = False

    async def load_all_data(self):
        if not self.loaded:
            self.users = await self.load_data(USERS_FILE)
            self.keys = await self.load_data(KEYS_FILE)
            self.invites = await self.load_data(INVITES_FILE)
            self.banned = await self.load_data(BANNED_FILE)
            self.loaded = True

    @staticmethod
    async def load_data(filename: str) -> dict:
        try:
            if os.path.exists(filename):
                async with aiofiles.open(filename, 'r', encoding='utf-8') as f:
                    content = await f.read()
                    if content:
                        return json.loads(content)
            return {}
        except Exception as e:
            logger.error(f"Ошибка загрузки {filename}: {e}")
            return {}

    @staticmethod
    async def save_data(filename: str, data: dict):
        try:
            async with aiofiles.open(filename, 'w', encoding='utf-8') as f:
                await f.write(json.dumps(data, ensure_ascii=False, indent=2))
        except Exception as e:
            logger.error(f"Ошибка сохранения {filename}: {e}")

    async def create_invite_code(self) -> str:
        """Создает инвайт-код формата NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"""
        prefix = "NEXUS_"
        random_part = ''.join(random.choices(string.ascii_uppercase + string.digits, k=33))
        return f"{prefix}{random_part}"

    async def create_key_code(self, days: str) -> str:
        """Создает ключ формата NEXUS_30D_XXXXXXXXXXXXXXXX"""
        if days == 'lifetime':
            prefix = "NEXUS_LFT_"
        else:
            prefix = f"NEXUS_{days}D_"
        random_part = ''.join(random.choices(string.ascii_uppercase + string.digits, k=15))
        return f"{prefix}{random_part}"

    async def check_invite(self, invite_code: str) -> bool:
        """Проверяет инвайт-код"""
        await self.load_all_data()
        invite_code = invite_code.strip().upper()

        if not invite_code.startswith("NEXUS_"):
            return False

        if invite_code in self.invites:
            invite_data = self.invites[invite_code]

            # Проверяем активность
            if not invite_data.get('active', True):
                return False

            # Проверяем количество использований
            if invite_data['max_uses'] > 0 and invite_data['used_count'] >= invite_data['max_uses']:
                return False

            # Проверяем срок действия
            if invite_data.get('expires_at'):
                try:
                    expires_date = datetime.fromisoformat(invite_data['expires_at'])
                    if expires_date < datetime.now():
                        return False
                except:
                    return False

            return True
        return False

    async def use_invite(self, invite_code: str, user_id: int, username: str):
        """Использует инвайт-код"""
        await self.load_all_data()
        invite_code = invite_code.strip().upper()

        if invite_code in self.invites:
            self.invites[invite_code]['used_count'] += 1
            self.invites[invite_code]['used_by'].append({
                'user_id': user_id,
                'username': username or f"user_{user_id}",
                'used_at': datetime.now().isoformat()
            })
            await self.save_data(INVITES_FILE, self.invites)
            return True
        return False

    async def create_invite(self, max_uses: int = 1, expires_days: int = 30) -> str:
        """Создает новый инвайт-код"""
        await self.load_all_data()
        invite_code = await self.create_invite_code()

        if expires_days > 0:
            expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat()
        else:
            expires_at = None

        self.invites[invite_code] = {
            'code': invite_code,
            'created_at': datetime.now().isoformat(),
            'max_uses': max_uses,
            'used_count': 0,
            'expires_at': expires_at,
            'used_by': [],
            'active': True
        }

        await self.save_data(INVITES_FILE, self.invites)
        return invite_code

    async def register_user(self, user_id: int, username: str, invite_code: str) -> Tuple[bool, str]:
        """Регистрирует пользователя"""
        await self.load_all_data()

        # Проверяем бан
        if str(user_id) in self.banned:
            ban_info = self.banned[str(user_id)]
            return False, f"❌ Вы заблокированы!\n\nПричина: {ban_info.get('reason', 'Не указана')}\nДата: {ban_info.get('banned_at', 'Неизвестно')}"

        user_str_id = str(user_id)

        # Проверяем, существует ли пользователь и не удален ли он
        if user_str_id in self.users:
            user_data = self.users[user_str_id]
            # Если аккаунт удален, разрешаем повторную регистрацию
            if user_data.get('deleted', False):
                # Удаляем старые данные пользователя полностью
                del self.users[user_str_id]
            else:
                return False, "❌ Вы уже зарегистрированы!"

        if not invite_code:
            return False, "❌ Введите инвайт-код!\n\nФормат: NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX\n\nКупить инвайт: @Lib_ls"

        if not await self.check_invite(invite_code):
            return False, "❌ Неверный инвайт-код!\n\n• Код не существует\n• Код уже использован\n• Срок действия истек\n\nКупить инвайт: @Lib_ls"

        username_display = username or f"user_{user_id}"
        self.users[user_str_id] = {
            'username': username_display,
            'user_id': user_id,
            'registered_at': datetime.now().isoformat(),
            'invite_code': invite_code,
            'is_admin': user_id in ADMIN_IDS,
            'has_subscription': False,
            'subscription_type': None,
            'subscription_expires': None,
            'active_key': None,
            'downloaded': False,
            'banned': False,
            'deleted': False
        }

        await self.use_invite(invite_code, user_id, username_display)
        await self.save_data(USERS_FILE, self.users)

        return True, f"✅ Регистрация успешна!\n\n🔑 Использован инвайт: {invite_code}\n\nТеперь у вас есть доступ к боту!"

    async def get_user(self, user_id: int) -> dict:
        """Получает данные пользователя (только не удаленного)"""
        await self.load_all_data()
        user_str_id = str(user_id)
        if user_str_id in self.users and not self.users[user_str_id].get('deleted', False):
            return self.users[user_str_id]
        return None

    async def get_user_including_deleted(self, user_id: int) -> dict:
        """Получает данные пользователя (включая удаленных)"""
        await self.load_all_data()
        user_str_id = str(user_id)
        return self.users.get(user_str_id)

    async def is_admin(self, user_id: int) -> bool:
        """Проверяет, является ли пользователь админом"""
        return user_id in ADMIN_IDS

    async def generate_key(self, days: str) -> str:
        """Генерирует ключ"""
        await self.load_all_data()
        key = await self.create_key_code(days)
        self.keys[key] = {
            'type': days,
            'created_at': datetime.now().isoformat(),
            'used_by': None,
            'used_at': None,
            'active': True,
            'price': SUBSCRIPTION_PRICES.get(days, 0)
        }

        await self.save_data(KEYS_FILE, self.keys)
        return key

    async def activate_key(self, user_id: int, key: str) -> Tuple[bool, str, str]:
        """Активирует ключ"""
        await self.load_all_data()

        # Проверяем бан
        if str(user_id) in self.banned:
            return False, "❌ Вы заблокированы и не можете активировать ключи!", ""

        user_str_id = str(user_id)
        key = key.strip().upper()

        if not key.startswith("NEXUS_") or "_" not in key:
            return False, "❌ Неверный формат ключа!\n\nПравильный формат: NEXUS_30D_XXXXXXXXXXXXXXXX или NEXUS_LFT_XXXXXXXXXXXXXXXX", ""

        if key not in self.keys:
            return False, "❌ Неверный ключ!", ""

        key_data = self.keys[key]
        if not key_data.get('active', True):
            return False, "❌ Ключ уже использован!", ""

        if key_data['used_by'] is not None:
            return False, "❌ Ключ уже активирован другим пользователем!", ""

        key_data['used_by'] = user_id
        key_data['used_at'] = datetime.now().isoformat()
        key_data['active'] = False

        subscription_type = key_data['type']

        if user_str_id in self.users:
            user_data = self.users[user_str_id]

            # Проверяем, не удален ли аккаунт
            if user_data.get('deleted', False):
                return False, "❌ Ваш аккаунт был удален!", ""

            now = datetime.now()

            if subscription_type == 'lifetime':
                # Бессрочная подписка
                user_data['subscription_expires'] = None
                expires_text = "Бессрочно"
            else:
                # Подписка на дни
                days_int = int(subscription_type)
                if user_data.get('subscription_expires'):
                    try:
                        current_end = datetime.fromisoformat(user_data['subscription_expires'])
                        if current_end > now:
                            new_end = current_end + timedelta(days=days_int)
                        else:
                            new_end = now + timedelta(days=days_int)
                    except:
                        new_end = now + timedelta(days=days_int)
                else:
                    new_end = now + timedelta(days=days_int)

                user_data['subscription_expires'] = new_end.isoformat()
                expires_text = new_end.strftime('%d.%m.%Y')

            user_data['has_subscription'] = True
            user_data['subscription_type'] = subscription_type
            user_data['active_key'] = key

            await self.save_data(KEYS_FILE, self.keys)
            await self.save_data(USERS_FILE, self.users)

            if subscription_type == 'lifetime':
                success_message = f"✅ Ключ успешно активирован!\n\n🎉 Тип подписки: БЕССРОЧНАЯ\n💎 Премиум доступ навсегда!"
            else:
                success_message = f"✅ Ключ успешно активирован!\n\n⏰ Срок действия: {days_int} дней\n📅 Активен до: {expires_text}"

            return True, success_message, subscription_type

        return False, "❌ Ошибка активации ключа!", ""

    async def delete_key(self, key: str) -> bool:
        """Удаляет ключ"""
        await self.load_all_data()
        key = key.strip().upper()
        if key in self.keys:
            del self.keys[key]
            await self.save_data(KEYS_FILE, self.keys)
            return True
        return False

    async def get_user_subscription_info(self, user_id: int) -> dict:
        """Получает информацию о подписке пользователя"""
        await self.load_all_data()
        user_str_id = str(user_id)

        if user_str_id not in self.users or self.users[user_str_id].get('deleted', False):
            return None

        user_data = self.users[user_str_id]
        result = {
            'has_subscription': user_data.get('has_subscription', False),
            'subscription_type': user_data.get('subscription_type'),
            'active_key': user_data.get('active_key')
        }

        if user_data.get('has_subscription'):
            subscription_type = user_data.get('subscription_type')

            if subscription_type == 'lifetime':
                result['status_text'] = "💎 БЕССРОЧНАЯ"
                result['expires_text'] = "Никогда"
            elif user_data.get('subscription_expires'):
                try:
                    end_date = datetime.fromisoformat(user_data['subscription_expires'])
                    days_left = max(0, (end_date - datetime.now()).days)
                    if end_date > datetime.now():
                        result['status_text'] = f"✅ Активна (осталось {days_left} дней)"
                        result['expires_text'] = end_date.strftime('%d.%m.%Y')
                    else:
                        result['status_text'] = "❌ Истекла"
                        result['expires_text'] = end_date.strftime('%d.%m.%Y')
                except:
                    result['status_text'] = "❌ Ошибка даты"
                    result['expires_text'] = "Неизвестно"
            else:
                result['status_text'] = "❌ Нет подписки"
                result['expires_text'] = "Неизвестно"
        else:
            result['status_text'] = "❌ Нет подписки"
            result['expires_text'] = "Неизвестно"

        return result

    async def get_all_users(self) -> dict:
        await self.load_all_data()
        # Возвращаем только не удаленных пользователей
        return {k: v for k, v in self.users.items() if not v.get('deleted', False)}

    async def get_all_users_including_deleted(self) -> dict:
        await self.load_all_data()
        return self.users

    async def get_all_keys(self) -> dict:
        await self.load_all_data()
        return self.keys

    async def get_all_invites(self) -> dict:
        await self.load_all_data()
        return self.invites

    async def get_user_count(self) -> int:
        await self.load_all_data()
        # Считаем только не удаленных пользователей
        return len([u for u in self.users.values() if not u.get('deleted', False)])

    async def delete_invite(self, invite_code: str) -> bool:
        await self.load_all_data()
        invite_code = invite_code.strip().upper()
        if invite_code in self.invites:
            del self.invites[invite_code]
            await self.save_data(INVITES_FILE, self.invites)
            return True
        return False

    async def mark_downloaded(self, user_id: int):
        await self.load_all_data()
        user_str_id = str(user_id)
        if user_str_id in self.users:
            self.users[user_str_id]['downloaded'] = True
            await self.save_data(USERS_FILE, self.users)

    async def ban_user(self, user_id: int, reason: str = "Нарушение правил", admin_name: str = "Администратор") -> bool:
        """Блокирует пользователя"""
        await self.load_all_data()
        user_str_id = str(user_id)

        self.banned[user_str_id] = {
            'user_id': user_id,
            'banned_at': datetime.now().isoformat(),
            'reason': reason,
            'banned_by': admin_name
        }

        if user_str_id in self.users:
            self.users[user_str_id]['banned'] = True

        await self.save_data(BANNED_FILE, self.banned)
        await self.save_data(USERS_FILE, self.users)
        return True

    async def unban_user(self, user_id: int, admin_name: str = "Администратор") -> bool:
        """Разблокирует пользователя"""
        await self.load_all_data()
        user_str_id = str(user_id)

        if user_str_id in self.banned:
            del self.banned[user_str_id]

        if user_str_id in self.users:
            self.users[user_str_id]['banned'] = False

        await self.save_data(BANNED_FILE, self.banned)
        await self.save_data(USERS_FILE, self.users)
        return True

    async def is_banned(self, user_id: int) -> bool:
        """Проверяет, заблокирован ли пользователь"""
        await self.load_all_data()
        return str(user_id) in self.banned

    async def delete_user_account(self, user_id: int, admin_name: str = "Администратор") -> Tuple[bool, str]:
        """Удаляет аккаунт пользователя (ПОЛНОСТЬЮ УДАЛЯЕТ ИЗ БАЗЫ)"""
        await self.load_all_data()
        user_str_id = str(user_id)

        if user_str_id not in self.users:
            return False, "❌ Пользователь не найден!"

        # Полностью удаляем пользователя из базы
        deleted_user = self.users[user_str_id]
        del self.users[user_str_id]

        # Удаляем из списка забаненных если там есть
        if user_str_id in self.banned:
            del self.banned[user_str_id]

        # Удаляем ключ пользователя, если он есть
        for key, key_data in list(self.keys.items()):
            if key_data.get('used_by') == user_id:
                del self.keys[key]

        await self.save_data(USERS_FILE, self.users)
        await self.save_data(BANNED_FILE, self.banned)
        await self.save_data(KEYS_FILE, self.keys)

        return True, f"✅ Аккаунт пользователя ID: {user_id} полностью удален!"


db = Database()


async def download_exe_from_github() -> BytesIO:
    """Скачивает .exe файл с GitHub"""
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(GITHUB_FILE_URL)
            response.raise_for_status()

            file_buffer = BytesIO()
            file_buffer.write(response.content)
            file_buffer.seek(0)

            return file_buffer
    except httpx.TimeoutException:
        logger.error("Таймаут при скачивании файла с GitHub")
        return None
    except httpx.HTTPStatusError as e:
        logger.error(f"HTTP ошибка при скачивании файла: {e.response.status_code}")
        return None
    except Exception as e:
        logger.error(f"Ошибка при скачивании файла: {e}")
        return None


async def create_loader_file(user_id: int, username: str) -> BytesIO:
    """Создает файл лоадера (резервный метод)"""
    content = f'''# Nexus Loader
# User: {username}
# ID: {user_id}
# Created: {datetime.now().strftime('%d.%m.%Y %H:%M')}

print("Nexus Loader Initialized")
print("License Check: OK")
print("Welcome to Nexus Loader!")'''

    file_buffer = BytesIO()
    file_buffer.write(content.encode('utf-8'))
    file_buffer.seek(0)
    return file_buffer


async def send_to_admins(context: ContextTypes.DEFAULT_TYPE, message: str, from_user_id: int = None):
    """Отправляет сообщение всем админам"""
    for admin_id in ADMIN_IDS:
        try:
            if from_user_id:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=f"👤 От пользователя ID: {from_user_id}\n\n{message}",
                    parse_mode=ParseMode.HTML
                )
            else:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=message,
                    parse_mode=ParseMode.HTML
                )
        except Exception as e:
            logger.error(f"Ошибка отправки админу {admin_id}: {e}")


async def send_support_to_user(context: ContextTypes.DEFAULT_TYPE, user_id: int, message: str, from_admin: str):
    """Отправляет ответ поддержки пользователю"""
    try:
        await context.bot.send_message(
            chat_id=user_id,
            text=f"📨 <b>Ответ от поддержки</b>\n\n👤 <b>Администратор:</b> {from_admin}\n\n{message}",
            parse_mode=ParseMode.HTML
        )
        return True
    except Exception as e:
        logger.error(f"Ошибка отправки пользователю {user_id}: {e}")
        return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /start"""
    user = update.effective_user
    user_id = user.id

    await db.load_all_data()

    # Проверяем бан
    if await db.is_banned(user_id):
        ban_info = db.banned.get(str(user_id), {})
        await update.message.reply_text(
            f"❌ <b>ВЫ ЗАБЛОКИРОВАНЫ</b>\n\n"
            f"<b>Причина:</b> {ban_info.get('reason', 'Нарушение правил')}\n"
            f"<b>Дата блокировки:</b> {ban_info.get('banned_at', 'Неизвестно')}\n"
            f"<b>Заблокировал:</b> {ban_info.get('banned_by', 'Администратор')}\n\n"
            f"По вопросам разблокировки обращайтесь к администратору.",
            parse_mode=ParseMode.HTML
        )
        return

    user_data = await db.get_user(user_id)

    if user_data:
        await show_main_menu(update, context)
        return

    args = context.args
    if args:
        invite_code = args[0]
        success, message = await db.register_user(user_id, user.username, invite_code)

        if success:
            await update.message.reply_text(
                message,
                parse_mode=ParseMode.HTML
            )

            # Отправляем уведомление админам
            await send_to_admins(
                context,
                f"📝 <b>НОВАЯ РЕГИСТРАЦИЯ</b>\n\n"
                f"👤 <b>Пользователь:</b> {user.username or 'Без имени'}\n"
                f"🆔 <b>ID:</b> {user_id}\n"
                f"🔑 <b>Инвайт:</b> {invite_code}",
                user_id
            )

            await show_main_menu(update, context)
        else:
            await update.message.reply_text(
                message,
                parse_mode=ParseMode.HTML
            )
    else:
        await update.message.reply_text(
            "🔒 <b>NEXUS LOADER - ПРИВАТНЫЙ ДОСТУП</b>\n\n"
            "Для использования бота требуется инвайт-код.\n\n"
            "📋 <b>Формат инвайт-кода:</b>\n"
            "<code>NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX</code>\n\n"
            "🛒 <b>Купить инвайт:</b>\n"
            f"<a href='{INVITE_SHOP_URL}'>Нажмите здесь</a>\n\n"
            "📝 <b>Как войти:</b>\n"
            "1. Купите инвайт-код\n"
            "2. Используйте команду:\n"
            "<code>/start ВАШ_ИНВАЙТ_КОД</code>\n\n"
            "После регистрации откроется доступ к боту.",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )


async def show_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает главное меню"""
    if update.callback_query:
        user = update.callback_query.from_user
        message = update.callback_query.message
        edit_message = True
    else:
        user = update.effective_user
        message = update.message
        edit_message = False

    user_id = user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await message.reply_text(
            "❌ <b>Вы не зарегистрированы!</b>\n\n"
            "Введите инвайт-код формата:\n"
            "<code>NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX</code>\n\n"
            f"🛒 Купить инвайт: <a href='{INVITE_SHOP_URL}'>Нажмите здесь</a>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    is_admin = user_id in ADMIN_IDS

    # Показываем только основные кнопки
    keyboard = [
        [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
        [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
        [InlineKeyboardButton("👤 Профиль", callback_data='profile')],
        [InlineKeyboardButton("🆘 Поддержка", callback_data='support')]
    ]

    if is_admin:
        keyboard.append([InlineKeyboardButton("👑 Админ панель", callback_data='admin_panel')])

    reply_markup = InlineKeyboardMarkup(keyboard)

    welcome_text = (
        f"👋 Добро пожаловать, {user.first_name}!\n\n"
        f"🆔 Ваш ID: <code>{user_id}</code>\n"
        f"👤 Статус: {'Администратор' if is_admin else 'Пользователь'}\n\n"
        f"<b>NEXUS LOADER - ПРИВАТНАЯ ПЛАТФОРМА</b>\n\n"
        f"💎 <b>ДЛЯ ПОЛУЧЕНИЯ ЛОАДЕРА ТРЕБУЕТСЯ АКТИВНАЯ ПОДПИСКА!</b>\n\n"
        f"Выберите действие:"
    )

    if edit_message:
        try:
            await update.callback_query.edit_message_text(
                welcome_text,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML
            )
        except:
            await message.reply_text(
                welcome_text,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML
            )
    else:
        await message.reply_text(
            welcome_text,
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML
        )


async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Профиль пользователя"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        await query.answer("❌ Вы заблокированы!", show_alert=True)
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await query.answer("❌ Вы не зарегистрированы!", show_alert=True)
        return

    subscription_info = await db.get_user_subscription_info(user_id)
    is_admin = user_id in ADMIN_IDS

    profile_text = f"👤 <b>ПРОФИЛЬ ПОЛЬЗОВАТЕЛЯ</b>\n\n"
    profile_text += f"👤 <b>Имя:</b> {query.from_user.first_name}\n"
    profile_text += f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
    profile_text += f"👑 <b>Статус:</b> {'Администратор' if user_data.get('is_admin') else 'Пользователь'}\n"
    profile_text += f"🔑 <b>Инвайт:</b> <code>{user_data.get('invite_code')}</code>\n"
    reg_date = datetime.fromisoformat(user_data['registered_at']).strftime('%d.%m.%Y %H:%M')
    profile_text += f"📅 <b>Регистрация:</b> {reg_date}\n\n"

    if subscription_info:
        profile_text += f"💎 <b>ПОДПИСКА:</b>\n{subscription_info['status_text']}\n"
        if subscription_info.get('expires_text'):
            profile_text += f"📅 <b>Действует до:</b> {subscription_info['expires_text']}\n"
        if user_data.get('active_key'):
            profile_text += f"🔐 <b>Активный ключ:</b> <code>{user_data['active_key']}</code>\n"

        # Показываем кнопку скачивания только если есть активная подписка или это админ
        if is_admin or (subscription_info['has_subscription'] and subscription_info['status_text'].startswith('✅')):
            keyboard = [
                [InlineKeyboardButton("📥 Скачать лоадер", callback_data='download_loader')],
                [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
                [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
                [InlineKeyboardButton("⬅️ Назад", callback_data='main_menu')]
            ]
        else:
            keyboard = [
                [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
                [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
                [InlineKeyboardButton("⬅️ Назад", callback_data='main_menu')]
            ]
    else:
        profile_text += "❌ <b>Подписка не активирована</b>\n\n"
        keyboard = [
            [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
            [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
            [InlineKeyboardButton("⬅️ Назад", callback_data='main_menu')]
        ]

    profile_text += f"\n📥 <b>Лоадер:</b> {'✅ Скачан' if user_data.get('downloaded') else '❌ Не скачан'}"

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        profile_text,
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def buy_subscription(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Покупка подписки"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        await query.answer("❌ Вы заблокированы!", show_alert=True)
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await query.answer("❌ Вы не зарегистрированы!", show_alert=True)
        return

    keyboard = [
        [InlineKeyboardButton("⏰ 30 дней - 600 руб", callback_data='sub_30')],
        [InlineKeyboardButton("⏰ 365 дней - 1300 руб", callback_data='sub_365')],
        [InlineKeyboardButton("💎 БЕССРОЧНАЯ - 2000 руб", callback_data='sub_lifetime')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='main_menu')]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "💎 <b>ВЫБОР ПОДПИСКИ</b>\n\n"
        "<b>Доступные тарифы:</b>\n\n"
        "⏰ <b>30 дней</b> - 600 рублей\n"
        "• Доступ к Nexus Loader.exe на 30 дней\n"
        "• Техническая поддержка\n"
        "• Обновления\n\n"
        "⏰ <b>365 дней</b> - 1300 рублей\n"
        "• Доступ к Nexus Loader.exe на 1 год\n"
        "• Приоритетная поддержка\n"
        "• Все обновления\n"
        "• Скидка 45% по сравнению с месячным\n\n"
        "💎 <b>БЕССРОЧНАЯ</b> - 2000 рублей\n"
        "• Доступ к Nexus Loader.exe НАВСЕГДА\n"
        "• Максимальный приоритет поддержки\n"
        "• Все будущие обновления\n"
        "• Пожизненная гарантия\n\n"
        "<b>⚠️ ВНИМАНИЕ:</b>\n"
        "Без активной подписки скачать лоадер НЕВОЗМОЖНО!\n\n"
        "Для покупки пишите админу:\n"
        f"<a href='{INVITE_SHOP_URL}'>Купить подписку</a>\n\n"
        "После оплаты вам будет выдан ключ для активации.",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True
    )


async def activate_key(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Активация ключа"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        await query.answer("❌ Вы заблокированы!", show_alert=True)
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await query.answer("❌ Вы не зарегистрированы!", show_alert=True)
        return

    context.user_data['awaiting_key'] = True

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='main_menu')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🔑 <b>АКТИВАЦИЯ КЛЮЧА</b>\n\n"
        "<b>Формат ключа:</b>\n"
        "<code>NEXUS_30D_XXXXXXXXXXXXXXXX</code>\n"
        "<code>NEXUS_LFT_XXXXXXXXXXXXXXXX</code>\n\n"
        "<b>Примеры:</b>\n"
        "<code>NEXUS_30D_ABC123DEF456GHI</code> - 30 дней\n"
        "<code>NEXUS_365D_XYZ789JKL012MNO</code> - 365 дней\n"
        "<code>NEXUS_LFT_PQR345STU678VWX</code> - бессрочная\n\n"
        "📝 Отправьте ключ в чат:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Поддержка"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        await query.answer("❌ Вы заблокированы!", show_alert=True)
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await query.answer("❌ Вы не зарегистрированы!", show_alert=True)
        return

    context.user_data['awaiting_support'] = True

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='main_menu')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🆘 <b>ПОДДЕРЖКА</b>\n\n"
        "📝 <b>Опишите вашу проблему или вопрос</b>\n\n"
        "Напишите сообщение, и оно будет отправлено администраторам.\n"
        "Постарайтесь описать проблему максимально подробно.",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def download_loader(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Скачивание лоадера - ТОЛЬКО ДЛЯ ПОЛЬЗОВАТЕЛЕЙ С ПОДПИСКОЙ ИЛИ АДМИНОВ"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    # Проверяем бан
    if await db.is_banned(user_id):
        await query.answer("❌ Вы заблокированы!", show_alert=True)
        return

    user_data = await db.get_user(user_id)
    if not user_data:
        await query.answer("❌ Вы не зарегистрированы!", show_alert=True)
        return

    subscription_info = await db.get_user_subscription_info(user_id)
    is_admin = user_id in ADMIN_IDS

    # Проверяем наличие активной подписки
    if not is_admin and (not subscription_info or not subscription_info['has_subscription']):
        await query.answer("❌ Требуется активная подписка!", show_alert=True)

        keyboard = [
            [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
            [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
            [InlineKeyboardButton("⬅️ Назад", callback_data='profile')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await query.edit_message_text(
            "❌ <b>ТРЕБУЕТСЯ АКТИВНАЯ ПОДПИСКА!</b>\n\n"
            "Для скачивания Nexus Loader.exe нужна активная подписка.\n\n"
            "💎 <b>Как получить подписку:</b>\n"
            "1. Купите подписку у администратора\n"
            "2. Активируйте ключ в боте\n"
            "3. Скачайте Nexus Loader.exe\n\n"
            "<b>⚠️ БЕЗ ПОДПИСКИ ФАЙЛ НЕДОСТУПЕН!</b>\n\n"
            f"<a href='{INVITE_SHOP_URL}'>Купить подписку</a>",
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    # Проверяем, что подписка активна (не истекла)
    if not is_admin and subscription_info['status_text'].startswith('❌'):
        await query.answer("❌ Ваша подписка истекла!", show_alert=True)

        keyboard = [
            [InlineKeyboardButton("💎 Купить подписку", callback_data='buy_subscription')],
            [InlineKeyboardButton("🔑 Активировать ключ", callback_data='activate_key')],
            [InlineKeyboardButton("⬅️ Назад", callback_data='profile')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await query.edit_message_text(
            "❌ <b>ПОДПИСКА ИСТЕКЛА!</b>\n\n"
            "Для скачивания Nexus Loader.exe нужна активная подписка.\n\n"
            "💎 <b>Как продлить подписку:</b>\n"
            "1. Купите новую подписку у администратора\n"
            "2. Активируйте ключ в боте\n"
            "3. Скачайте Nexus Loader.exe\n\n"
            f"<a href='{INVITE_SHOP_URL}'>Купить подписку</a>",
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    await query.edit_message_text(
        "⏳ <b>Подготовка файла...</b>\n\n"
        "Пожалуйста, подождите...",
        parse_mode=ParseMode.HTML
    )

    try:
        # Скачиваем .exe файл с GitHub
        exe_file = await download_exe_from_github()

        if exe_file is None:
            # Если не удалось скачать с GitHub, создаем резервный файл
            logger.warning("Не удалось скачать файл, создаем резервный файл")
            exe_file = await create_loader_file(user_id, query.from_user.username)
            filename = f"nexus_loader_{user_id}.py"
            caption = (
                f"⚠️ <b>РЕЗЕРВНАЯ ВЕРСИЯ</b>\n\n"
                f"<b>Для:</b> {query.from_user.first_name}\n"
                f"<b>ID:</b> {user_id}\n"
                f"<b>Создан:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                f"📋 <b>Инструкция:</b>\n"
                f"1. Установите Python 3.8+\n"
                f"2. Запустите файл\n\n"
                f"⚠️ Используйте на свой страх и риск."
            )
        else:
            # Отправляем скачанный .exe файл
            filename = "Nexus_loader.exe"
            caption = (
                f"✅ <b>ФАЙЛ ГОТОВ!</b>\n\n"
                f"<b>Для:</b> {query.from_user.first_name}\n"
                f"<b>ID:</b> {user_id}\n"
                f"<b>Скачан:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                f"📋 <b>Инструкция:</b>\n"
                f"1. Запустите файл\n"
                f"2. Следуйте инструкциям\n\n"
                f"⚠️ <b>ВАЖНО:</b>\n"
                f"• Отключите антивирус\n"
                f"• Запускайте от имени администратора\n"
                f"• Используйте на свой страх и риск\n\n"
                f"💎 <b>Ваша подписка активна!</b>"
            )

        await db.mark_downloaded(user_id)

        await context.bot.send_document(
            chat_id=query.message.chat_id,
            document=exe_file,
            filename=filename,
            caption=caption,
            parse_mode=ParseMode.HTML
        )

        # Отправляем уведомление админам
        await send_to_admins(
            context,
            f"📥 <b>СКАЧИВАНИЕ ФАЙЛА</b>\n\n"
            f"👤 <b>Пользователь ID:</b> {user_id}\n"
            f"👤 <b>Имя:</b> {query.from_user.first_name}\n"
            f"📄 <b>Файл:</b> {filename}",
            user_id
        )

        keyboard = [[InlineKeyboardButton("⬅️ Главное меню", callback_data='main_menu')]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await query.message.reply_text(
            "✅ Файл отправлен!",
            reply_markup=reply_markup
        )

    except Exception as e:
        logger.error(f"Ошибка при отправке файла: {e}")
        await query.edit_message_text(
            "❌ <b>Ошибка при отправке файла!</b>\n\n"
            "Попробуйте позже или обратитесь в поддержку.",
            parse_mode=ParseMode.HTML
        )


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Админ панель"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        keyboard = [[InlineKeyboardButton("⬅️ Главное меню", callback_data='main_menu')]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("❌ Доступ запрещен!", reply_markup=reply_markup, parse_mode=ParseMode.HTML)
        return

    keyboard = [
        [InlineKeyboardButton("📊 Статистика", callback_data='admin_stats')],
        [InlineKeyboardButton("🎫 Создать инвайт", callback_data='create_invite_menu')],
        [InlineKeyboardButton("🎫 Просмотр инвайтов", callback_data='view_invites')],
        [InlineKeyboardButton("🔑 Создать ключ", callback_data='generate_key_menu')],
        [InlineKeyboardButton("🔑 Просмотр ключей", callback_data='view_keys')],
        [InlineKeyboardButton("👥 Список пользователей", callback_data='list_users')],
        [InlineKeyboardButton("🚫 Блокировка пользователя", callback_data='ban_user_menu')],
        [InlineKeyboardButton("✅ Разблокировка", callback_data='unban_user_menu')],
        [InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data='delete_account_menu')],
        [InlineKeyboardButton("📨 Ответить пользователю", callback_data='reply_to_user')],
        [InlineKeyboardButton("⬅️ Главное меню", callback_data='main_menu')]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        f"👑 <b>АДМИН ПАНЕЛЬ</b>\n\n"
        f"Администратор: {query.from_user.first_name}\n"
        f"ID: {user_id}\n\n"
        f"<b>Доступные действия:</b>\n"
        f"• <b>УДАЛЕНИЕ АККАУНТОВ:</b> Полное удаление пользователей\n"
        f"• <b>БЛОКИРОВКА:</b> Пользователь получает уведомление\n",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def admin_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Статистика"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    total_users = await db.get_user_count()
    all_users = await db.get_all_users_including_deleted()
    all_keys = await db.get_all_keys()
    all_invites = await db.get_all_invites()

    users_with_sub = 0
    users_downloaded = 0
    banned_users = len(db.banned)

    subs_30 = 0
    subs_365 = 0
    subs_lifetime = 0

    for user_data in all_users.values():
        if user_data.get('has_subscription'):
            users_with_sub += 1
            sub_type = user_data.get('subscription_type')
            if sub_type == '30':
                subs_30 += 1
            elif sub_type == '365':
                subs_365 += 1
            elif sub_type == 'lifetime':
                subs_lifetime += 1

        if user_data.get('downloaded'):
            users_downloaded += 1

    total_keys = len(all_keys)
    used_keys = sum(1 for k in all_keys.values() if not k.get('active', True))
    active_keys = total_keys - used_keys

    total_invites = len(all_invites)
    used_invites = sum(1 for i in all_invites.values() if i.get('used_count', 0) > 0)
    active_invites = sum(1 for i in all_invites.values() if i.get('active', True))
    expired_invites = 0

    for invite_data in all_invites.values():
        if invite_data.get('expires_at'):
            try:
                expires_date = datetime.fromisoformat(invite_data['expires_at'])
                if expires_date < datetime.now():
                    expired_invites += 1
            except:
                pass

    revenue = 0
    for key_data in all_keys.values():
        if not key_data.get('active', True):
            revenue += key_data.get('price', 0)

    stats_text = (
        f"📊 <b>СТАТИСТИКА БОТА</b>\n\n"
        f"<b>👥 ПОЛЬЗОВАТЕЛИ:</b>\n"
        f"• Всего активных: {total_users}\n"
        f"• Всего в базе: {len(all_users)}\n"
        f"• С подписками: {users_with_sub}\n"
        f"• Скачали файл: {users_downloaded}\n"
        f"• Заблокированы: {banned_users}\n\n"
        f"<b>💎 ПОДПИСКИ:</b>\n"
        f"• 30 дней: {subs_30}\n"
        f"• 365 дней: {subs_365}\n"
        f"• Бессрочные: {subs_lifetime}\n\n"
        f"<b>🎫 ИНВАЙТЫ:</b>\n"
        f"• Всего: {total_invites}\n"
        f"• Активных: {active_invites}\n"
        f"• Использованных: {used_invites}\n"
        f"• Истекших: {expired_invites}\n\n"
        f"<b>🔑 КЛЮЧИ:</b>\n"
        f"• Всего: {total_keys}\n"
        f"• Использовано: {used_keys}\n"
        f"• Активных: {active_keys}\n\n"
        f"<b>💰 ВЫРУЧКА:</b>\n"
        f"• Общая: {revenue} руб\n"
        f"• Средний чек: {revenue // max(used_keys, 1)} руб"
    )

    keyboard = [
        [InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data='delete_account_menu')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(stats_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)


async def delete_account_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню удаления аккаунта"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    context.user_data['awaiting_delete_account'] = True

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='admin_panel')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🗑️ <b>ПОЛНОЕ УДАЛЕНИЕ АККАУНТА</b>\n\n"
        "<b>Внимание:</b> Это действие необратимо!\n"
        "Аккаунт будет полностью удален из системы.\n"
        "Пользователь сможет зарегистрироваться заново.\n\n"
        "Введите ID пользователя для удаления:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def ban_user_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню блокировки пользователя"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    context.user_data['awaiting_ban'] = True
    context.user_data['ban_step'] = 'user_id'

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='admin_panel')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🚫 <b>БЛОКИРОВКА ПОЛЬЗОВАТЕЛЯ</b>\n\n"
        "<b>Внимание:</b> Пользователь получит уведомление о блокировке!\n\n"
        "Введите ID пользователя для блокировки:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def unban_user_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню разблокировки пользователя"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    context.user_data['awaiting_unban'] = True

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='admin_panel')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "✅ <b>РАЗБЛОКИРОВКА ПОЛЬЗОВАТЕЛЯ</b>\n\n"
        "<b>Внимание:</b> Пользователь получит уведомление о разблокировке!\n\n"
        "Введите ID пользователя для разблокировки:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def reply_to_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ответ пользователю"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    context.user_data['awaiting_reply'] = True
    context.user_data['reply_step'] = 'user_id'

    keyboard = [[InlineKeyboardButton("⬅️ Отмена", callback_data='admin_panel')]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "📨 <b>ОТВЕТ ПОЛЬЗОВАТЕЛЮ</b>\n\n"
        "Введите ID пользователя, которому хотите ответить:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def create_invite_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню создания инвайта"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    keyboard = [
        [InlineKeyboardButton("🎫 1 использование", callback_data='create_invite_1')],
        [InlineKeyboardButton("🎫 5 использований", callback_data='create_invite_5')],
        [InlineKeyboardButton("🎫 10 использований", callback_data='create_invite_10')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🎫 <b>СОЗДАНИЕ ИНВАЙТ-КОДА</b>\n\n"
        "<b>Формат:</b> <code>NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX</code>\n\n"
        "<b>Купить инвайт:</b>\n"
        f"<a href='{INVITE_SHOP_URL}'>Нажмите здесь</a>\n\n"
        "Выберите количество использований:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True
    )


async def create_invite_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Создание инвайта"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    data = query.data

    if data == 'create_invite_1':
        max_uses = 1
        uses_text = "1 использование"
    elif data == 'create_invite_5':
        max_uses = 5
        uses_text = "5 использований"
    elif data == 'create_invite_10':
        max_uses = 10
        uses_text = "10 использований"
    else:
        max_uses = 1
        uses_text = "1 использование"

    invite_code = await db.create_invite(max_uses, 30)

    keyboard = [
        [InlineKeyboardButton("🎫 Еще инвайт", callback_data='create_invite_menu')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        f"✅ <b>ИНВАЙТ-КОД СОЗДАН!</b>\n\n"
        f"<b>Код:</b>\n<code>{invite_code}</code>\n\n"
        f"<b>Информация:</b>\n"
        f"• Количество использований: {uses_text}\n"
        f"• Срок действия: 30 дней\n\n"
        f"📝 <b>Как использовать:</b>\n"
        f"1. Отправьте этот код пользователю\n"
        f"2. Пользователь использует команду:\n"
        f"<code>/start {invite_code}</code>\n\n"
        f"🛒 <b>Купить инвайт:</b>\n"
        f"<a href='{INVITE_SHOP_URL}'>Нажмите здесь</a>",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True
    )


async def view_invites(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Просмотр инвайтов"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    all_invites = await db.get_all_invites()

    if not all_invites:
        keyboard = [
            [InlineKeyboardButton("🎫 Создать инвайт", callback_data='create_invite_menu')],
            [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("📭 <b>Нет инвайтов</b>", reply_markup=reply_markup, parse_mode=ParseMode.HTML)
        return

    invites_text = "🎫 <b>СПИСОК ИНВАЙТ-КОДОВ</b>\n\n"
    keyboard = []

    active_count = 0
    expired_count = 0
    used_count = 0

    for invite_code, invite_data in list(all_invites.items())[:20]:
        if invite_data.get('active', True):
            active_count += 1

        expires_at = invite_data.get('expires_at', 'Без срока')
        if expires_at != 'Без срока':
            try:
                expires_date = datetime.fromisoformat(expires_at)
                expires_str = expires_date.strftime('%d.%m.%Y')
                if expires_date < datetime.now():
                    status = "❌ Истек"
                    expired_count += 1
                else:
                    status = "✅ Активен"
            except:
                status = "⚠️ Ошибка даты"
                expires_str = 'Ошибка'
        else:
            expires_str = 'Без срока'
            status = "✅ Активен"

        if not invite_data.get('active', True):
            status = "❌ Не активен"
            expires_str = "—"

        max_uses = invite_data['max_uses']
        used_count_invite = invite_data['used_count']
        if used_count_invite > 0:
            used_count += 1

        invites_text += f"<code>{invite_code}</code>\n"
        invites_text += f"  {status} | {used_count_invite}/{max_uses if max_uses > 0 else '∞'} | 📅 {expires_str}\n\n"

        keyboard.append([InlineKeyboardButton(
            f"🗑️ Удалить {invite_code[:15]}...",
            callback_data=f'delete_invite_{invite_code}'
        )])

    invites_text += f"\n📊 <b>Статистика:</b>\n• Всего: {len(all_invites)} инвайтов\n• Активных: {active_count}\n• Истекших: {expired_count}\n• Использованных: {used_count}"

    keyboard.append([InlineKeyboardButton("🎫 Создать новый", callback_data='create_invite_menu')])
    keyboard.append([InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')])

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(invites_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)


async def delete_invite_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Удаление инвайта"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    data = query.data
    if data.startswith('delete_invite_'):
        invite_to_delete = data[14:]

        if await db.delete_invite(invite_to_delete):
            await query.answer(f"✅ Инвайт {invite_to_delete[:10]}... удален")
            await view_invites(update, context)
        else:
            await query.answer("❌ Ошибка удаления инвайта")


async def generate_key_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню создания ключа"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    keyboard = [
        [InlineKeyboardButton("⏰ 30 дней (600 руб)", callback_data='gen_key_30')],
        [InlineKeyboardButton("⏰ 365 дней (1300 руб)", callback_data='gen_key_365')],
        [InlineKeyboardButton("💎 БЕССРОЧНАЯ (2000 руб)", callback_data='gen_key_lifetime')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        "🔑 <b>ГЕНЕРАЦИЯ КЛЮЧА</b>\n\n"
        "<b>Формат:</b> <code>NEXUS_30D_XXXXXXXXXXXXXXXX</code>\n"
        "<b>Цены:</b>\n"
        "• 30 дней - 600 рублей\n"
        "• 365 дней - 1300 рублей\n"
        "• Бессрочная - 2000 рублей\n\n"
        "Выберите тип подписки:",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def generate_key_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Создание ключа"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    data = query.data

    if data == 'gen_key_30':
        days = '30'
        days_text = "30 дней"
        price = "600 рублей"
    elif data == 'gen_key_365':
        days = '365'
        days_text = "365 дней"
        price = "1300 рублей"
    elif data == 'gen_key_lifetime':
        days = 'lifetime'
        days_text = "БЕССРОЧНАЯ"
        price = "2000 рублей"
    else:
        days = '30'
        days_text = "30 дней"
        price = "600 рублей"

    key = await db.generate_key(days)

    keyboard = [
        [InlineKeyboardButton("🔑 Еще ключ", callback_data='generate_key_menu')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        f"✅ <b>КЛЮЧ СОЗДАН!</b>\n\n"
        f"<b>Ключ:</b>\n<code>{key}</code>\n\n"
        f"<b>Тип подписки:</b> {days_text}\n"
        f"<b>Цена:</b> {price}",
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML
    )


async def view_keys(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Просмотр ключей"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    all_keys = await db.get_all_keys()

    if not all_keys:
        keyboard = [
            [InlineKeyboardButton("🔑 Создать ключ", callback_data='generate_key_menu')],
            [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("📭 <b>Нет ключей</b>", reply_markup=reply_markup, parse_mode=ParseMode.HTML)
        return

    keys_text = "🔑 <b>СПИСОК КЛЮЧЕЙ</b>\n\n"
    keyboard = []

    active_count = 0
    used_count = 0

    for key, key_data in list(all_keys.items())[:20]:
        if key_data.get('active', True):
            status = "✅ Активен"
            active_count += 1
        else:
            status = "❌ Использован"
            used_count += 1

        sub_type = key_data['type']
        if sub_type == 'lifetime':
            type_text = "БЕССРОЧНАЯ"
        else:
            type_text = f"{sub_type} дней"

        created_at = datetime.fromisoformat(key_data['created_at']).strftime('%d.%m.%Y')
        used_by = key_data.get('used_by', '—')
        used_at = key_data.get('used_at', '—')

        if used_at != '—':
            used_at = datetime.fromisoformat(used_at).strftime('%d.%m.%Y')

        keys_text += f"<code>{key}</code>\n"
        keys_text += f"  {status} | ⏰ {type_text} | 📅 {created_at}\n"

        if used_by != '—':
            keys_text += f"  👤 Использовал: {used_by} | 📅 {used_at}\n"
        keys_text += "\n"

        keyboard.append([InlineKeyboardButton(
            f"🗑️ Удалить {key[:15]}...",
            callback_data=f'delete_key_{key}'
        )])

    keys_text += f"\n📊 <b>Статистика:</b>\n• Всего: {len(all_keys)} ключей\n• Активных: {active_count}\n• Использованных: {used_count}"

    keyboard.append([InlineKeyboardButton("🔑 Создать новый", callback_data='generate_key_menu')])
    keyboard.append([InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')])

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(keys_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)


async def delete_key_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Удаление ключа"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    data = query.data
    if data.startswith('delete_key_'):
        key_to_delete = data[11:]

        if await db.delete_key(key_to_delete):
            await query.answer(f"✅ Ключ {key_to_delete[:10]}... удален")
            await view_keys(update, context)
        else:
            await query.answer("❌ Ошибка удаления ключа")


async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Список пользователей"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id

    if user_id not in ADMIN_IDS:
        return

    all_users = await db.get_all_users()

    if not all_users:
        await query.edit_message_text("📭 <b>Нет зарегистрированных пользователей</b>", parse_mode=ParseMode.HTML)
        return

    users_text = "👥 <b>СПИСОК ПОЛЬЗОВАТЕЛЕЙ</b>\n\n"

    sorted_users = sorted(
        all_users.items(),
        key=lambda x: datetime.fromisoformat(x[1].get('registered_at', '2000-01-01')),
        reverse=True
    )

    for i, (user_str_id, user_data) in enumerate(sorted_users[:15], 1):
        username = user_data.get('username', 'Без имени')
        user_id_int = user_data.get('user_id', user_str_id)
        reg_date = datetime.fromisoformat(user_data.get('registered_at', '2000-01-01')).strftime('%d.%m.%Y')

        has_sub = '✅' if user_data.get('has_subscription') else '❌'
        downloaded = '✅' if user_data.get('downloaded') else '❌'
        banned = '🚫' if user_data.get('banned') else '✅'

        sub_type = user_data.get('subscription_type', '—')
        if sub_type == 'lifetime':
            sub_text = '💎'
        elif sub_type == '365':
            sub_text = '⏰'
        elif sub_type == '30':
            sub_text = '⏰'
        else:
            sub_text = '—'

        users_text += f"{i}. @{username}\n"
        users_text += f"   🆔 ID: {user_id_int}\n"
        users_text += f"   📅 Регистрация: {reg_date}\n"
        users_text += f"   {sub_text} Подписка: {has_sub} | 📥 Файл: {downloaded} | Блок: {banned}\n"
        if user_data.get('invite_code'):
            users_text += f"   🎫 Инвайт: {user_data['invite_code'][:15]}...\n"
        users_text += "\n"

    users_text += f"\n📊 Всего пользователей: {len(all_users)}"

    keyboard = [
        [InlineKeyboardButton("🗑️ Удалить аккаунт", callback_data='delete_account_menu')],
        [InlineKeyboardButton("⬅️ Назад", callback_data='admin_panel')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(users_text, reply_markup=reply_markup, parse_mode=ParseMode.HTML)


async def handle_all_messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик ВСЕХ текстовых сообщений"""
    user_id = update.effective_user.id
    message_text = update.message.text.strip()

    # 1. Проверяем, не админ ли это с активной операцией
    if user_id in ADMIN_IDS:
        # Админ вводит ID для бана
        if 'awaiting_ban' in context.user_data and context.user_data['awaiting_ban']:
            if context.user_data.get('ban_step') == 'user_id':
                try:
                    user_to_ban = int(message_text)
                    context.user_data['user_to_ban'] = user_to_ban
                    context.user_data['ban_step'] = 'reason'

                    await update.message.reply_text(
                        f"Пользователь ID: {user_to_ban}\n\n"
                        f"Введите причину блокировки:",
                        parse_mode=ParseMode.HTML
                    )
                    return
                except ValueError:
                    await update.message.reply_text("❌ Неверный ID! Введите числовой ID пользователя.",
                                                    parse_mode=ParseMode.HTML)
                    return

            elif context.user_data.get('ban_step') == 'reason':
                user_to_ban = context.user_data.get('user_to_ban')
                reason = message_text

                if user_to_ban:
                    success = await db.ban_user(user_to_ban, reason, update.effective_user.first_name)
                    if success:
                        # Отправляем уведомление пользователю о блокировке
                        try:
                            await update.message.bot.send_message(
                                chat_id=user_to_ban,
                                text=f"🚫 <b>ВЫ ЗАБЛОКИРОВАНЫ</b>\n\n"
                                     f"<b>Причина:</b> {reason}\n"
                                     f"<b>Заблокировал:</b> {update.effective_user.first_name}\n"
                                     f"<b>Дата:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                                     f"По вопросам разблокировки обращайтесь к администратору.",
                                parse_mode=ParseMode.HTML
                            )
                        except Exception as e:
                            logger.error(
                                f"Не удалось отправить уведомление о блокировке пользователю {user_to_ban}: {e}")

                        await update.message.reply_text(
                            f"✅ Пользователь ID: {user_to_ban} заблокирован!\n\n"
                            f"Причина: {reason}\n\n"
                            f"Пользователь получил уведомление о блокировке.",
                            parse_mode=ParseMode.HTML
                        )
                    else:
                        await update.message.reply_text("❌ Ошибка блокировки пользователя!", parse_mode=ParseMode.HTML)

                # Очищаем контекст
                if 'awaiting_ban' in context.user_data:
                    del context.user_data['awaiting_ban']
                if 'ban_step' in context.user_data:
                    del context.user_data['ban_step']
                if 'user_to_ban' in context.user_data:
                    del context.user_data['user_to_ban']
                return

        # Админ вводит ID для разбана
        elif 'awaiting_unban' in context.user_data and context.user_data['awaiting_unban']:
            try:
                user_to_unban = int(message_text)
                success = await db.unban_user(user_to_unban, update.effective_user.first_name)

                if success:
                    # Отправляем уведомление пользователю о разблокировке
                    try:
                        await update.message.bot.send_message(
                            chat_id=user_to_unban,
                            text=f"✅ <b>ВЫ РАЗБЛОКИРОВАНЫ</b>\n\n"
                                 f"<b>Разблокировал:</b> {update.effective_user.first_name}\n"
                                 f"<b>Дата:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                                 f"Теперь вы снова можете пользоваться ботом.",
                            parse_mode=ParseMode.HTML
                        )
                    except Exception as e:
                        logger.error(
                            f"Не удалось отправить уведомление о разблокировке пользователю {user_to_unban}: {e}")

                    await update.message.reply_text(
                        f"✅ Пользователь ID: {user_to_unban} разблокирован!\n\n"
                        f"Пользователь получил уведомление о разблокировке.",
                        parse_mode=ParseMode.HTML
                    )
                else:
                    await update.message.reply_text("❌ Пользователь не найден в списке заблокированных!",
                                                    parse_mode=ParseMode.HTML)
            except ValueError:
                await update.message.reply_text("❌ Неверный ID! Введите числовой ID пользователя.",
                                                parse_mode=ParseMode.HTML)

            # Очищаем контекст
            if 'awaiting_unban' in context.user_data:
                del context.user_data['awaiting_unban']
            return

        # Админ удаляет аккаунт
        elif 'awaiting_delete_account' in context.user_data and context.user_data['awaiting_delete_account']:
            try:
                user_to_delete = int(message_text)
                success, message = await db.delete_user_account(user_to_delete, update.effective_user.first_name)

                if success:
                    # Пытаемся отправить уведомление пользователю
                    try:
                        await update.message.bot.send_message(
                            chat_id=user_to_delete,
                            text=f"🗑️ <b>ВАШ АККАУНТ УДАЛЕН</b>\n\n"
                                 f"<b>Удалил:</b> {update.effective_user.first_name}\n"
                                 f"<b>Дата:</b> {datetime.now().strftime('%d.%m.%Y %H:%M')}\n\n"
                                 f"Ваш аккаунт был полностью удален из системы.\n"
                                 f"Вы можете зарегистрироваться заново с новым инвайт-кодом.",
                            parse_mode=ParseMode.HTML
                        )
                    except:
                        pass

                await update.message.reply_text(message, parse_mode=ParseMode.HTML)
            except ValueError:
                await update.message.reply_text("❌ Неверный ID! Введите числовой ID пользователя.",
                                                parse_mode=ParseMode.HTML)

            # Очищаем контекст
            if 'awaiting_delete_account' in context.user_data:
                del context.user_data['awaiting_delete_account']
            return

        # Админ отвечает пользователю
        elif 'awaiting_reply' in context.user_data and context.user_data['awaiting_reply']:
            if context.user_data.get('reply_step') == 'user_id':
                try:
                    user_to_reply = int(message_text)
                    context.user_data['user_to_reply'] = user_to_reply
                    context.user_data['reply_step'] = 'message'

                    await update.message.reply_text(
                        f"Пользователь ID: {user_to_reply}\n\n"
                        f"Введите сообщение для отправки:",
                        parse_mode=ParseMode.HTML
                    )
                    return
                except ValueError:
                    await update.message.reply_text("❌ Неверный ID! Введите числовой ID пользователя.",
                                                    parse_mode=ParseMode.HTML)
                    return

            elif context.user_data.get('reply_step') == 'message':
                user_to_reply = context.user_data.get('user_to_reply')
                reply_message = message_text

                if user_to_reply:
                    success = await send_support_to_user(
                        context, user_to_reply, reply_message, update.effective_user.first_name
                    )

                    if success:
                        await update.message.reply_text(
                            f"✅ Сообщение отправлено пользователю ID: {user_to_reply}",
                            parse_mode=ParseMode.HTML
                        )
                    else:
                        await update.message.reply_text(
                            "❌ Не удалось отправить сообщение. Возможно, пользователь заблокировал бота.",
                            parse_mode=ParseMode.HTML
                        )

                # Очищаем контекст
                if 'awaiting_reply' in context.user_data:
                    del context.user_data['awaiting_reply']
                if 'reply_step' in context.user_data:
                    del context.user_data['reply_step']
                if 'user_to_reply' in context.user_data:
                    del context.user_data['user_to_reply']
                return

    # 2. Проверяем бан для обычных пользователей
    if await db.is_banned(user_id):
        await update.message.reply_text("❌ Вы заблокированы и не можете отправлять сообщения!",
                                        parse_mode=ParseMode.HTML)
        return

    user_data = await db.get_user(user_id)

    # 3. Если пользователь не зарегистрирован - проверяем инвайт
    if not user_data:
        message_text_upper = message_text.strip().upper()
        if message_text_upper.startswith("NEXUS_"):
            success, response = await db.register_user(user_id, update.effective_user.username, message_text_upper)
            if success:
                await update.message.reply_text(response, parse_mode=ParseMode.HTML)

                # Отправляем уведомление админам
                await send_to_admins(
                    context,
                    f"📝 <b>НОВАЯ РЕГИСТРАЦИЯ</b>\n\n"
                    f"👤 <b>Пользователь:</b> {update.effective_user.username or 'Без имени'}\n"
                    f"🆔 <b>ID:</b> {user_id}\n"
                    f"🔑 <b>Инвайт:</b> {message_text_upper}",
                    user_id
                )

                await show_main_menu(update, context)
            else:
                await update.message.reply_text(response, parse_mode=ParseMode.HTML)
        else:
            await update.message.reply_text(
                "❌ <b>Неверный формат инвайт-кода!</b>\n\n"
                "📋 <b>Правильный формат:</b> <code>NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX</code>\n\n"
                f"🛒 <b>Купить инвайт:</b> <a href='{INVITE_SHOP_URL}'>Нажмите здесь</a>",
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True
            )
        return

    # 4. Проверяем, ожидает ли пользователь активации ключа
    if 'awaiting_key' in context.user_data and context.user_data['awaiting_key']:
        context.user_data['awaiting_key'] = False
        success, response, sub_type = await db.activate_key(user_id, message_text)

        if success:
            # Отправляем уведомление админам
            await send_to_admins(
                context,
                f"🔑 <b>АКТИВАЦИЯ КЛЮЧА</b>\n\n"
                f"👤 <b>Пользователь ID:</b> {user_id}\n"
                f"💎 <b>Тип подписки:</b> {sub_type}\n"
                f"🔑 <b>Ключ:</b> {message_text.upper()}",
                user_id
            )

            keyboard = [[InlineKeyboardButton("⬅️ Главное меню", callback_data='main_menu')]]
            reply_markup = InlineKeyboardMarkup(keyboard)

            await update.message.reply_text(
                response,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML
            )
        else:
            await update.message.reply_text(response, parse_mode=ParseMode.HTML)
        return

    # 5. Проверяем, ожидает ли пользователь ответа в поддержку
    if 'awaiting_support' in context.user_data and context.user_data['awaiting_support']:
        context.user_data['awaiting_support'] = False

        # Отправляем сообщение всем админам
        support_message = (
            f"🆘 <b>СООБЩЕНИЕ ОТ ПОЛЬЗОВАТЕЛЯ</b>\n\n"
            f"👤 <b>Имя:</b> {update.effective_user.first_name}\n"
            f"🆔 <b>ID:</b> {user_id}\n"
            f"🔑 <b>Инвайт:</b> {user_data.get('invite_code')}\n\n"
            f"📝 <b>Сообщение:</b>\n"
            f"{message_text}"
        )

        await send_to_admins(context, support_message, user_id)

        keyboard = [[InlineKeyboardButton("⬅️ Главное меню", callback_data='main_menu')]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await update.message.reply_text(
            "✅ Ваше сообщение отправлено администраторам!\n\n"
            "Мы свяжемся с вами в ближайшее время.",
            reply_markup=reply_markup,
            parse_mode=ParseMode.HTML
        )
        return

    # 6. Если ничего не подошло - показываем главное меню
    await show_main_menu(update, context)


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик кнопок"""
    query = update.callback_query
    data = query.data

    try:
        if data == 'main_menu':
            await show_main_menu(update, context)
        elif data == 'profile':
            await profile(update, context)
        elif data == 'buy_subscription':
            await buy_subscription(update, context)
        elif data == 'activate_key':
            await activate_key(update, context)
        elif data == 'download_loader':
            await download_loader(update, context)
        elif data == 'support':
            await support(update, context)
        elif data == 'admin_panel':
            await admin_panel(update, context)
        elif data == 'admin_stats':
            await admin_stats(update, context)
        elif data.startswith('sub_'):
            await buy_subscription(update, context)
        elif data == 'create_invite_menu':
            await create_invite_menu(update, context)
        elif data.startswith('create_invite_'):
            await create_invite_handler(update, context)
        elif data == 'view_invites':
            await view_invites(update, context)
        elif data.startswith('delete_invite_'):
            await delete_invite_handler(update, context)
        elif data == 'generate_key_menu':
            await generate_key_menu(update, context)
        elif data.startswith('gen_key_'):
            await generate_key_handler(update, context)
        elif data == 'view_keys':
            await view_keys(update, context)
        elif data.startswith('delete_key_'):
            await delete_key_handler(update, context)
        elif data == 'list_users':
            await list_users(update, context)
        elif data == 'ban_user_menu':
            await ban_user_menu(update, context)
        elif data == 'unban_user_menu':
            await unban_user_menu(update, context)
        elif data == 'delete_account_menu':
            await delete_account_menu(update, context)
        elif data == 'reply_to_user':
            await reply_to_user(update, context)
    except Exception as e:
        logger.error(f"Ошибка: {e}")
        await query.answer("❌ Ошибка", show_alert=True)


def main():
    TOKEN = "8195639107:AAFD2a78NiuyngzrBDyDQ2xBNO5pM13acdw"
    application = Application.builder().token(TOKEN).build()

    # Регистрируем обработчики
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CallbackQueryHandler(button_handler))

    # ЕДИНСТВЕННЫЙ обработчик для ВСЕХ текстовых сообщений
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_all_messages
    ))

    print("=" * 60)
    print("🤖 NEXUS LOADER BOT ЗАПУЩЕН")
    print("=" * 60)
    print(f"👑 Админы: {ADMIN_IDS}")
    print(f"🔒 Инвайты: NEXUS_XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX")
    print(f"💎 Подписки: 30д=600р, 365д=1300р, Lifetime=2000р")
    print(f"🔑 Ключи: NEXUS_30D_XXXXXXXXXXXXXXXX или NEXUS_LFT_XXXXXXXXXXXXXXXX")
    print(f"📥 Файл: Nexus_loader.exe")
    print(f"🔗 GitHub: {GITHUB_FILE_URL}")
    print(f"🛒 Купить инвайт: {INVITE_SHOP_URL}")
    print("=" * 60)
    print("*ВАЖНОЕ ИЗМЕНЕНИЕ:*")
    print("✅ Лоадер доступен ТОЛЬКО с активной подпиской!")
    print("✅ Без подписки скачать НЕВОЗМОЖНО!")
    print("✅ Кнопка скачивания скрыта у пользователей без подписки")
    print("✅ Двойная проверка при попытке скачать")
    print("=" * 60)

    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()