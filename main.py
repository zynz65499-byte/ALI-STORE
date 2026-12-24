
import os
import sqlite3
import logging
import threading

import uvicorn

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
    WebAppInfo,
    LabeledPrice,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    PreCheckoutQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ADMIN_IDS = {8860487743, 9028652069}

# استخدام قاعدة البيانات نفسها في backend.py
DB = os.getenv("DB_PATH", "store.db")

STORE_URL = "https://zynz65499-byte.github.io/ALI-STORE/"

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)


# =========================
# قاعدة البيانات
# =========================

def connect():
    db = sqlite3.connect(DB, timeout=20)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT,
                name TEXT,
                price INTEGER,
                description TEXT
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                product_id INTEGER,
                status TEXT DEFAULT 'pending',
                charge_id TEXT
            )
        """)

        columns = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(orders)"
            ).fetchall()
        }

        additions = {
            "player_id": "TEXT",
            "total_amount": "INTEGER",
            "invoice_payload": "TEXT",
        }

        for name, definition in additions.items():
            if name not in columns:
                db.execute(
                    f"ALTER TABLE orders ADD COLUMN {name} {definition}"
                )

        product_columns = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(products)"
            ).fetchall()
        }

        if "image" not in product_columns:
            db.execute(
                "ALTER TABLE products ADD COLUMN image TEXT"
            )

        if "active" not in product_columns:
            db.execute(
                "ALTER TABLE products ADD COLUMN active INTEGER DEFAULT 1"
            )

        db.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                product_id INTEGER,
                quantity INTEGER,
                unit_price INTEGER
            )
        """)


def is_admin(user_id):
    return user_id in ADMIN_IDS


# =========================
# القوائم
# =========================

def main_keyboard(user_id):
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton(
                "🛍️ فتح المتجر",
                web_app=WebAppInfo(url=STORE_URL)
            )],
            ["💎 جواهر فري فاير", "👑 عضويات فري فاير"],
            ["📦 طلباتي", "📞 الدعم"],
            *([["⚙️ لوحة الأدمن"]] if is_admin(user_id) else []),
        ],
        resize_keyboard=True
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "أهلاً بك في ALI STORE 💎\n\n"
        "متجر جواهر وعضويات فري فاير.\n"
        "اضغط فتح المتجر للتسوق.",
        reply_markup=main_keyboard(update.effective_user.id)
    )


# =========================
# عرض المنتجات
# =========================

async def show_products(update, context, category):
    with connect() as db:
        products = db.execute("""
            SELECT id, name, price
            FROM products
            WHERE category=?
              AND COALESCE(active, 1)=1
            ORDER BY id DESC
        """, (category,)).fetchall()

    if not products:
        await update.message.reply_text(
            "لا توجد باقات متاحة حالياً."
        )
        return

    buttons = []

    for product in products:
        buttons.append([
            InlineKeyboardButton(
                f"{product['name']} - ⭐ {product['price']}",
                callback_data=f"product:{product['id']}"
            )
        ])

    await update.message.reply_text(
        "اختر الباقة:",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def diamonds(update, context):
    await show_products(update, context, "diamonds")


async def memberships(update, context):
    await show_products(update, context, "membership")


async def product_details(update, context):
    query = update.callback_query
    await query.answer()

    try:
        pid = int(query.data.split(":")[1])
    except (ValueError, IndexError):
        return

    with connect() as db:
        product = db.execute("""
            SELECT name, price, description
            FROM products
            WHERE id=? AND COALESCE(active, 1)=1
        """, (pid,)).fetchone()

    if not product:
        await query.message.reply_text("المنتج غير متاح.")
        return

    keyboard = [[
        InlineKeyboardButton(
            "⭐ شراء الآن",
            callback_data=f"buy:{pid}"
        )
    ]]

    await query.message.reply_text(
        f"🛍️ المنتج: {product['name']}\n"
        f"📝 التفاصيل: {product['description']}\n"
        f"💰 السعر: ⭐ {product['price']}",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


# =========================
# شراء من البوت
# =========================

async def buy_product(update, context):
    query = update.callback_query
    await query.answer()

    try:
        pid = int(query.data.split(":")[1])
    except (ValueError, IndexError):
        return

    with connect() as db:
        product = db.execute("""
            SELECT name, price
            FROM products
            WHERE id=? AND COALESCE(active, 1)=1
        """, (pid,)).fetchone()

        if not product:
            await query.message.reply_text("المنتج غير متاح.")
            return

        cursor = db.execute("""
            INSERT INTO orders
            (user_id, product_id, status, total_amount)
            VALUES (?, ?, 'pending', ?)
        """, (
            query.from_user.id,
            pid,
            product["price"]
        ))

        order_id = cursor.lastrowid
        payload = f"bot_order_{order_id}"

        db.execute("""
            UPDATE orders SET invoice_payload=?
            WHERE id=?
        """, (payload, order_id))

    await context.bot.send_invoice(
        chat_id=query.from_user.id,
        title=product["name"],
        description=f"طلب ALI STORE رقم {order_id}",
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(product["name"], product["price"])
        ]
    )


# =========================
# التحقق قبل الدفع
# =========================

async def pre_checkout(update, context):
    query = update.pre_checkout_query

    try:
        payload = query.invoice_payload

        with connect() as db:
            order = db.execute("""
                SELECT user_id, status, total_amount
                FROM orders
                WHERE invoice_payload=?
            """, (payload,)).fetchone()

        valid = (
            order is not None
            and order["user_id"] == query.from_user.id
            and order["status"] == "pending"
            and order["total_amount"] == query.total_amount
            and query.currency == "XTR"
        )

        await query.answer(
            ok=valid,
            error_message=(
                None if valid else
                "الطلب غير صالح أو تغير سعره."
            )
        )

    except Exception:
        logging.exception("Pre-checkout error")
        await query.answer(
            ok=False,
            error_message="تعذر التحقق من الطلب."
        )


# =========================
# الدفع الناجح
# =========================

async def successful_payment(update, context):
    payment = update.message.successful_payment
    user = update.effective_user

    try:
        payload = payment.invoice_payload

        with connect() as db:
            db.execute("BEGIN IMMEDIATE")

            order = db.execute("""
                SELECT *
                FROM orders
                WHERE invoice_payload=?
            """, (payload,)).fetchone()

            if not order:
                await update.message.reply_text(
                    "تعذر العثور على الطلب. تواصل مع الدعم."
                )
                return

            if order["user_id"] != user.id:
                await update.message.reply_text(
                    "تعذر مطابقة صاحب الطلب."
                )
                return

            if (
                payment.currency != "XTR"
                or payment.total_amount != order["total_amount"]
            ):
                await update.message.reply_text(
                    "تعذر مطابقة مبلغ الدفع."
                )
                return

            duplicate = db.execute("""
                SELECT id FROM orders
                WHERE charge_id=?
            """, (
                payment.telegram_payment_charge_id,
            )).fetchone()

            if duplicate:
                await update.message.reply_text(
                    "تم تسجيل هذه الدفعة سابقاً."
                )
                return

            if order["status"] != "pending":
                await update.message.reply_text(
                    "هذا الطلب مسجل مسبقاً."
                )
                return

            db.execute("""
                UPDATE orders
                SET status='paid', charge_id=?
                WHERE id=? AND status='pending'
            """, (
                payment.telegram_payment_charge_id,
                order["id"]
            ))

            order_id = order["id"]
            player_id = order["player_id"]
            total = payment.total_amount

        await update.message.reply_text(
            "✅ تم استلام دفعتك بنجاح!\n\n"
            f"رقم الطلب: #{order_id}\n"
            f"Player ID: {player_id or 'غير محدد'}\n"
            f"المبلغ: ⭐ {total}\n\n"
            "طلبك بانتظار تنفيذ الشحن يدوياً."
        )

        keyboard = [[
            InlineKeyboardButton(
                "✅ تم تنفيذ الشحن",
                callback_data=f"done:{order_id}"
            )
        ]]

        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        "🔔 طلب جديد مدفوع!\n\n"
                        f"رقم الطلب: #{order_id}\n"
                        f"العميل: {user.id}\n"
                        f"Player ID: {player_id or 'غير محدد'}\n"
                        f"المبلغ: ⭐ {total}\n"
                        "الحالة: مدفوع - بانتظار الشحن."
                    ),
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            except Exception:
                logging.exception("Admin notification failed")

    except Exception:
        logging.exception("Payment processing failed")
        await update.message.reply_text(
            "تعذر تحديث الطلب تلقائياً. تواصل مع الدعم لمراجعته."
        )


# =========================
# لوحة الأدمن
# =========================

async def admin_panel(update, context):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("ليس لديك صلاحية.")
        return

    keyboard = [
        ["➕ إضافة منتج"],
        ["📋 عرض المنتجات", "📦 الطلبات"],
        ["🏠 القائمة الرئيسية"]
    ]

    await update.message.reply_text(
        "⚙️ لوحة إدارة ALI STORE",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
            resize_keyboard=True
        )
    )


# =========================
# إضافة منتج
# =========================

CATEGORY, NAME, PRICE, DESCRIPTION = range(4)


async def add_product_start(update, context):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END

    await update.message.reply_text(
        "اختر نوع المنتج:",
        reply_markup=ReplyKeyboardMarkup(
            [["💎 جواهر"], ["👑 عضويات"]],
            resize_keyboard=True,
            one_time_keyboard=True
        )
    )

    return CATEGORY


async def add_category(update, context):
    value = update.message.text

    if value == "💎 جواهر":
        context.user_data["category"] = "diamonds"
    elif value == "👑 عضويات":
        context.user_data["category"] = "membership"
    else:
        await update.message.reply_text("اختر من الأزرار.")
        return CATEGORY

    await update.message.reply_text("اكتب اسم الباقة:")
    return NAME


async def add_name(update, context):
    name = update.message.text.strip()

    if not name or len(name) > 100:
        await update.message.reply_text("اسم المنتج غير صالح.")
        return NAME

    context.user_data["name"] = name

    await update.message.reply_text("اكتب السعر بالنجوم ⭐:")
    return PRICE


async def add_price(update, context):
    try:
        price = int(update.message.text)

        if price <= 0:
            raise ValueError

        context.user_data["price"] = price

    except ValueError:
        await update.message.reply_text("أدخل رقماً صحيحاً أكبر من صفر.")
        return PRICE

    await update.message.reply_text("اكتب وصف الباقة:")
    return DESCRIPTION


async def add_description(update, context):
    data = context.user_data

    with connect() as db:
        db.execute("""
            INSERT INTO products
            (category, name, price, description)
            VALUES (?, ?, ?, ?)
        """, (
            data["category"],
            data["name"],
            data["price"],
            update.message.text.strip()
        ))

    context.user_data.clear()

    await update.message.reply_text(
        "✅ تمت إضافة المنتج بنجاح!"
    )

    return ConversationHandler.END


async def cancel_add(update, context):
    context.user_data.clear()
    await update.message.reply_text("تم إلغاء الإضافة.")
    return ConversationHandler.END


# =========================
# منتجات وطلبات الأدمن
# =========================

async def admin_products(update, context):
    if not is_admin(update.effective_user.id):
        return

    with connect() as db:
        products = db.execute("""
            SELECT id, name, price, category
            FROM products
            ORDER BY id DESC
        """).fetchall()

    if not products:
        await update.message.reply_text("لا توجد منتجات.")
        return

    text = "📋 المنتجات:\n\n"

    for p in products:
        text += (
            f"#{p['id']} - {p['name']}\n"
            f"القسم: {p['category']} | ⭐ {p['price']}\n\n"
        )

    await update.message.reply_text(text)


async def admin_orders(update, context):
    if not is_admin(update.effective_user.id):
        return

    with connect() as db:
        orders = db.execute("""
            SELECT id, user_id, status, player_id, total_amount
            FROM orders
            ORDER BY id DESC
            LIMIT 30
        """).fetchall()

    if not orders:
        await update.message.reply_text("لا توجد طلبات.")
        return

    text = "📦 آخر الطلبات:\n\n"

    for o in orders:
        text += (
            f"#{o['id']} | العميل: {o['user_id']}\n"
            f"Player ID: {o['player_id'] or '-'}\n"
            f"المبلغ: ⭐ {o['total_amount'] or '-'}\n"
            f"الحالة: {o['status']}\n\n"
        )

    await update.message.reply_text(text)


# =========================
# تأكيد تنفيذ الشحن
# =========================

async def mark_done(update, context):
    query = update.callback_query

    if not is_admin(query.from_user.id):
        await query.answer("ليس لديك صلاحية.", show_alert=True)
        return

    try:
        order_id = int(query.data.split(":")[1])
    except (ValueError, IndexError):
        await query.answer("رقم طلب غير صالح.")
        return

    with connect() as db:
        result = db.execute("""
            UPDATE orders
            SET status='completed'
            WHERE id=? AND status='paid'
        """, (order_id,))

        order = db.execute("""
            SELECT user_id FROM orders WHERE id=?
        """, (order_id,)).fetchone()

    if result.rowcount == 0:
        await query.answer(
            "الطلب غير موجود أو تمت معالجته سابقاً.",
            show_alert=True
        )
        return

    await query.answer("تم تحديث الطلب.")

    await query.edit_message_text(
        f"✅ تم تنفيذ الشحن للطلب #{order_id}"
    )

    if order:
        await context.bot.send_message(
            chat_id=order["user_id"],
            text=(
                "🎉 تم تنفيذ طلبك بنجاح!\n"
                f"رقم الطلب: #{order_id}\n"
                "شكراً لطلبك من ALI STORE 💎"
            )
        )


# =========================
# طلباتي
# =========================

async def my_orders(update, context):
    with connect() as db:
        orders = db.execute("""
            SELECT id, status
            FROM orders
            WHERE user_id=?
            ORDER BY id DESC
            LIMIT 20
        """, (update.effective_user.id,)).fetchall()

    if not orders:
        await update.message.reply_text("ليس لديك طلبات.")
        return

    text = "📦 طلباتك:\n\n"

    for order in orders:
        text += f"طلب #{order['id']} - {order['status']}\n"

    await update.message.reply_text(text)


# =========================
# الأزرار الرئيسية
# =========================

async def buttons(update, context):
    value = update.message.text

    if value == "💎 جواهر فري فاير":
        await diamonds(update, context)

    elif value == "👑 عضويات فري فاير":
        await memberships(update, context)

    elif value == "📦 طلباتي":
        await my_orders(update, context)

    elif value == "⚙️ لوحة الأدمن":
        await admin_panel(update, context)

    elif value == "➕ إضافة منتج":
        await add_product_start(update, context)

    elif value == "📋 عرض المنتجات":
        await admin_products(update, context)

    elif value == "📦 الطلبات":
        await admin_orders(update, context)

    elif value == "🏠 القائمة الرئيسية":
        await start(update, context)

    elif value == "📞 الدعم":
        await update.message.reply_text(
            "للدعم الفني تواصل مع إدارة ALI STORE."
        )


# =========================
# تشغيل الخادم والبوت
# =========================

def run_api():
    uvicorn.run(
        "backend:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level="info"
    )


def main():
    if not TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN غير موجود في Secrets."
        )

    init_db()

    threading.Thread(
        target=run_api,
        daemon=True
    ).start()

    app = Application.builder().token(TOKEN).build()

    add_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("addproduct", add_product_start)
        ],
        states={
            CATEGORY: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    add_category
                )
            ],
            NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    add_name
                )
            ],
            PRICE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    add_price
                )
            ],
            DESCRIPTION: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    add_description
                )
            ],
        },
        fallbacks=[
            CommandHandler("cancel", cancel_add)
        ],
        allow_reentry=True
    )

    app.add_handler(add_conversation)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CommandHandler("orders", admin_orders))

    app.add_handler(
        CallbackQueryHandler(
            product_details,
            pattern=r"^product:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            buy_product,
            pattern=r"^buy:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            mark_done,
            pattern=r"^done:"
        )
    )

    app.add_handler(PreCheckoutQueryHandler(pre_checkout))

    app.add_handler(
        MessageHandler(
            filters.SUCCESSFUL_PAYMENT,
            successful_payment
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            buttons
        )
    )

    print("ALI STORE is running...")
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
