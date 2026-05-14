import os
import json
import logging
from telegram import Update, ReplyKeyboardMarkup, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
import gspread
from google.oauth2.service_account import Credentials

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

CATEGORIES = [
    'Коммуникации',
    'Ремонт - Материалы',
    'Ремонт - Работы',
    'Дизайны',
    'ДОМ',
    'Коммисии и прочее',
]

SHEET_ID = '1ptUBGF_aUPi2jhJ95IetmzXfW2VYe74iBPkHJzT3cDY'

def get_sheet():
    creds_json = os.environ.get('GOOGLE_CREDS_JSON')
    creds_dict = json.loads(creds_json)
    scopes = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(SHEET_ID)
    # Try to find the right sheet
    for name in ['📋 Данные', 'Данные', 'Лист1']:
        try:
            return sh.worksheet(name)
        except:
            pass
    return sh.get_worksheet(0)

def main_keyboard():
    return ReplyKeyboardMarkup(
        [['📊 Дашборд', '📋 Все расходы']],
        resize_keyboard=True
    )

def category_keyboard():
    buttons = []
    for cat in CATEGORIES:
        buttons.append([InlineKeyboardButton(cat, callback_data=f'cat_{cat}')])
    return InlineKeyboardMarkup(buttons)

def parse_expense(text):
    import re
    text = text.strip()
    # "название сумма" or "сумма название"
    m = re.match(r'^(.+?)\s+([\d\s]+)\s*₽?\s*$', text)
    if not m:
        m = re.match(r'^([\d\s]+)\s*₽?\s+(.+)$', text)
        if not m:
            return None
        amount_str, name = m.group(1), m.group(2)
    else:
        name, amount_str = m.group(1), m.group(2)
    
    try:
        amount = int(amount_str.replace(' ', ''))
        if amount <= 0:
            return None
        return {'name': name.strip(), 'amount': amount}
    except:
        return None

def format_num(n):
    return f'{int(n):,}'.replace(',', ' ')

def get_all_data():
    ws = get_sheet()
    records = ws.get_all_values()
    rows = []
    for r in records[1:]:  # skip header
        if len(r) >= 3:
            try:
                amt = float(str(r[2]).replace(' ', '').replace(',', '.'))
                cat = r[3] if len(r) > 3 else ''
                rows.append({'name': r[1], 'amount': amt, 'cat': cat})
            except:
                pass
    return rows

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        '👋 Привет! Я бот учёта расходов на ремонт.\n\n'
        'Напиши расход, например:\n'
        '<b>плитка 105000</b>\n\n'
        'Или выбери действие:',
        parse_mode='HTML',
        reply_markup=main_keyboard()
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()

    if 'Дашборд' in text:
        await send_dashboard(update, context)
        return

    if 'расход' in text.lower() or 'Расход' in text:
        await send_summary(update, context)
        return

    parsed = parse_expense(text)
    if parsed:
        context.user_data['pending'] = parsed
        await update.message.reply_text(
            f'💸 <b>{parsed["name"]}</b> — {format_num(parsed["amount"])} ₽\n\nВыбери категорию:',
            parse_mode='HTML',
            reply_markup=category_keyboard()
        )
    else:
        await update.message.reply_text(
            '🤔 Не понял. Напиши расход в формате:\n<b>название сумма</b>\nНапример: <b>плитка 105000</b>',
            parse_mode='HTML',
            reply_markup=main_keyboard()
        )

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data.startswith('cat_'):
        category = query.data[4:]
        pending = context.user_data.get('pending')

        if not pending:
            await query.edit_message_text('❌ Сессия истекла. Введи расход заново.')
            return

        # Write to sheet
        try:
            ws = get_sheet()
            last_row = len(ws.get_all_values())
            ws.append_row([last_row, pending['name'], pending['amount'], category])

            # Calc total
            rows = get_all_data()
            total = sum(r['amount'] for r in rows)
            pct = pending['amount'] / total * 100 if total > 0 else 0

            await query.edit_message_text(
                f'✅ <b>Записал!</b>\n\n'
                f'📝 {pending["name"]}\n'
                f'💰 {format_num(pending["amount"])} ₽\n'
                f'📂 {category}\n'
                f'📊 {pct:.1f}% от общего бюджета',
                parse_mode='HTML'
            )
            context.user_data.pop('pending', None)
            await query.message.reply_text('Что ещё?', reply_markup=main_keyboard())

        except Exception as e:
            logger.error(f'Sheet error: {e}')
            await query.edit_message_text(f'❌ Ошибка записи в таблицу: {e}')

async def send_dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    try:
        rows = get_all_data()
        if not rows:
            await msg.reply_text('Таблица пустая.', reply_markup=main_keyboard())
            return

        total = sum(r['amount'] for r in rows)
        cat_sums = {}
        for r in rows:
            cat_sums[r['cat']] = cat_sums.get(r['cat'], 0) + r['amount']

        sorted_cats = sorted(cat_sums.items(), key=lambda x: x[1], reverse=True)

        text = f'📊 <b>Дашборд расходов</b>\n'
        text += f'━━━━━━━━━━━━━━━━\n'
        text += f'💰 <b>Итого: {format_num(total)} ₽</b>\n'
        text += f'📋 Статей: {len(rows)}\n\n'
        text += '<b>По категориям:</b>\n'

        for cat, amt in sorted_cats:
            pct = amt / total * 100
            filled = round(pct / 10)
            bar = '▓' * filled + '░' * (10 - filled)
            text += f'\n{bar} <b>{cat}</b>\n'
            text += f'   {format_num(amt)} ₽ · {pct:.1f}%\n'

        await msg.reply_text(text, parse_mode='HTML', reply_markup=main_keyboard())

    except Exception as e:
        logger.error(e)
        await msg.reply_text(f'❌ Ошибка: {e}', reply_markup=main_keyboard())

async def send_summary(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    try:
        rows = get_all_data()
        if not rows:
            await msg.reply_text('Таблица пустая.', reply_markup=main_keyboard())
            return

        total = sum(r['amount'] for r in rows)
        recent = rows[-5:][::-1]

        text = '📋 <b>Последние расходы</b>\n━━━━━━━━━━━━━━━━\n\n'
        for r in recent:
            text += f'• <b>{r["name"]}</b> — {format_num(r["amount"])} ₽\n'
            text += f'  <i>{r["cat"]}</i>\n'
        text += f'\n━━━━━━━━━━━━━━━━\n💰 <b>Итого: {format_num(total)} ₽</b>'

        await msg.reply_text(text, parse_mode='HTML', reply_markup=main_keyboard())

    except Exception as e:
        logger.error(e)
        await msg.reply_text(f'❌ Ошибка: {e}', reply_markup=main_keyboard())

def main():
    token = os.environ.get('TELEGRAM_TOKEN')
    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler('start', start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info('Bot started (polling)...')
    app.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()
