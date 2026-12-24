
import os
import sqlite3
import logging

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, LabeledPrice
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, PreCheckoutQueryHandler,
    ConversationHandler, ContextTypes, filters
)

# =========================
# إعدادات المتجر
# =========================

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

ADMIN_IDS = {8860487743, 9028652069}

DB = "store.db"

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)

# =========================
# قاعدة البيانات
# =========================

def connect():
    return sqlite3.connect(DB)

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

# =========================
# الأدوات
# =========================

def is_admin(user_id):
    return user_id in ADMIN_IDS

def main_keyboard(user_id):
    keyboard = [
        ["💎 جواهر فري فاير", "👑 عضويات فري فاير"],
        ["📦 طلباتي", "📞 الدعم"]
    ]

    if is_admin(user_id):
        keyboard.append(["⚙️ لوحة الأدمن"])

    return ReplyKeyboardMarkup(
        keyboard,
        resize_keyboard=True
    )

# =========================
# بدء البوت
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    await update.message.reply_text(
        f"أهلاً بك في ALI STORE 💎\n\n"
        f"متجر شحن جواهر وعضويات فري فاير.\n"
        f"اختر القسم الذي تريده:",
        reply_markup=main_keyboard(user.id)
    )

# =========================
# عرض المنتجات
# =========================

async def show_products(update, context, category):
    with connect() as db:
        products = db.execute(
            "SELECT id, name, price FROM products WHERE category=?",
            (category,)
        ).fetchall()

    if not products:
        await update.message.reply_text(
            "لا توجد باقات متاحة حالياً."
        )
        return

    buttons = []

    for pid, name, price in products:
        buttons.append([
            InlineKeyboardButton(
                f"{name} - ⭐ {price}",
                callback_data=f"product:{pid}"
            )
        ])

    await update.message.reply_text(
        "اختر الباقة التي تريدها:",
        reply_markup=InlineKeyboardMarkup(buttons)
    )

async def diamonds(update, context):
    await show_products(update, context, "diamonds")

async def memberships(update, context):
    await show_products(update, context, "membership")

# =========================
# تفاصيل المنتج
# =========================

async def product_details(update, context):
    query = update.callback_query
    await query.answer()

    pid = int(query.data.split(":")[1])

    with connect() as db:
        product = db.execute(
            "SELECT name, price, description FROM products WHERE id=?",
            (pid,)
        ).fetchone()

    if not product:
        await query.message.reply_text("المنتج غير موجود.")
        return

    name, price, description = product

    keyboard = [[
        InlineKeyboardButton(
            "⭐ شراء الآن",
            callback_data=f"buy:{pid}"
        )
    ]]

    await query.message.reply_text(
        f"🛍 المنتج: {name}\n\n"
        f"📝 التفاصيل: {description}\n\n"
        f"💰 السعر: ⭐ {price}",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# =========================
# إنشاء فاتورة النجوم
# =========================

async def buy_product(update, context):
    query = update.callback_query
    await query.answer()

    pid = int(query.data.split(":")[1])
    user_id = query.from_user.id

    with connect() as db:
        product = db.execute(
            "SELECT name, price FROM products WHERE id=?",
            (pid,)
        ).fetchone()

        if not product:
            await query.message.reply_text("المنتج غير موجود.")
            return

        name, price = product

        cursor = db.execute(
            """INSERT INTO orders
            (user_id, product_id, status)
            VALUES (?, ?, 'pending')""",
            (user_id, pid)
        )

        order_id = cursor.lastrowid

    await context.bot.send_invoice(
        chat_id=user_id,
        title=name,
        description=f"طلب من ALI STORE رقم {order_id}",
        payload=f"order_{order_id}",
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(name, price)
        ]
    )

# =========================
# التحقق قبل الدفع
# =========================

async def pre_checkout(update, context):
    query = update.pre_checkout_query

    try:
        order_id = int(query.invoice_payload.split("_")[1])

        with connect() as db:
            order = db.execute(
                "SELECT status, user_id FROM orders WHERE id=?",
                (order_id,)
            ).fetchone()

        valid = (
            order is not None
            and order[0] == "pending"
            and order[1] == query.from_user.id
        )

        await query.answer(
            ok=valid,
            error_message=None if valid else "الطلب غير صالح."
        )

    except Exception:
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
        order_id = int(payment.invoice_payload.split("_")[1])

        with connect() as db:
            order = db.execute(
                "SELECT user_id FROM orders WHERE id=?",
                (order_id,)
            ).fetchone()

            if not order or order[0] != user.id:
                await update.message.reply_text(
                    "وصل إشعار الدفع، لكن تعذر مطابقة الطلب. تواصل مع الدعم."
                )
                return

            db.execute(
                """UPDATE orders
                SET status='paid', charge_id=?
                WHERE id=? AND status='pending'""",
                (payment.telegram_payment_charge_id, order_id)
            )

        await update.message.reply_text(
            f"✅ تم استلام دفعتك بنجاح!\n"
            f"رقم الطلب: #{order_id}\n"
            f"سيتم تنفيذ الشحن يدوياً بعد مراجعة الطلب."
        )

        for admin_id in ADMIN_IDS:
            try:
                keyboard = [[
                    InlineKeyboardButton(
                        "✅ تم تنفيذ الشحن",
                        callback_data=f"done:{order_id}"
                    )
                ]]

                await context.bot.send_message(
                    chat_id=admin_id,
                    text=(
                        f"🔔 طلب جديد مدفوع!\n\n"
                        f"رقم الطلب: #{order_id}\n"
                        f"العميل: {user.id}\n"
                        f"المبلغ: ⭐ {payment.total_amount}\n"
                        f"حالة الطلب: مدفوع - بانتظار الشحن."
                    ),
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            except Exception:
                logging.exception("Admin notification failed")

    except Exception:
        logging.exception("Payment processing failed")
        await update.message.reply_text(
            "تم استلام إشعار الدفع، يرجى التواصل مع الدعم لمراجعة الطلب."
        )

# =========================
# لوحة الأدمن
# =========================

async def admin_panel(update, context):
    user_id = update.effective_user.id

    if not is_admin(user_id):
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
# إضافة المنتجات
# =========================

CATEGORY, NAME, PRICE, DESCRIPTION = range(4)

async def add_product_start(update, context):
    if not is_admin(update.effective_user.id):
        return ConversationHandler.END

    keyboard = [
        ["💎 جواهر"],
        ["👑 عضويات"]
    ]

    await update.message.reply_text(
        "اختر نوع المنتج:",
        reply_markup=ReplyKeyboardMarkup(
            keyboard,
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
        await update.message.reply_text("اختر نوعاً من الأزرار.")
        return CATEGORY

    await update.message.reply_text("اكتب اسم الباقة:")
    return NAME

async def add_name(update, context):
    context.user_data["name"] = update.message.text.strip()

    await update.message.reply_text(
        "اكتب سعر الباقة بالنجوم ⭐ (رقم صحيح):"
    )

    return PRICE

async def add_price(update, context):
    try:
        price = int(update.message.text)

        if price <= 0:
            raise ValueError

        context.user_data["price"] = price

    except ValueError:
        await update.message.reply_text(
            "أدخل رقماً صحيحاً أكبر من صفر."
        )
        return PRICE

    await update.message.reply_text(
        "اكتب وصف الباقة:"
    )

    return DESCRIPTION

async def add_description(update, context):
    data = context.user_data

    with connect() as db:
        db.execute(
            """INSERT INTO products
            (category, name, price, description)
            VALUES (?, ?, ?, ?)""",
            (
                data["category"],
                data["name"],
                data["price"],
                update.message.text.strip()
            )
        )

    await update.message.reply_text(
        "✅ تمت إضافة المنتج بنجاح!"
    )

    context.user_data.clear()
    return ConversationHandler.END

async def cancel_add(update, context):
    context.user_data.clear()

    await update.message.reply_text(
        "تم إلغاء الإضافة."
    )

    return ConversationHandler.END

# =========================
# عرض المنتجات للأدمن
# =========================

async def admin_products(update, context):
    if not is_admin(update.effective_user.id):
        return

    with connect() as db:
        products = db.execute(
            "SELECT id, name, price FROM products"
        ).fetchall()

    if not products:
        await update.message.reply_text("لا توجد منتجات.")
        return

    text = "📋 المنتجات:\n\n"

    for pid, name, price in products:
        text += f"#{pid} - {name} - ⭐ {price}\n"

    await update.message.reply_text(text)

# =========================
# عرض الطلبات
# =========================

async def admin_orders(update, context):
    if not is_admin(update.effective_user.id):
        return

    with connect() as db:
        orders = db.execute("""
            SELECT id, user_id, status
            FROM orders
            ORDER BY id DESC
            LIMIT 30
        """).fetchall()

    if not orders:
        await update.message.reply_text("لا توجد طلبات.")
        return

    text = "📦 آخر الطلبات:\n\n"

    for oid, uid, status in orders:
        text += f"#{oid} | العميل: {uid} | الحالة: {status}\n"

    await update.message.reply_text(text)

# =========================
# تأكيد الشحن
# =========================

async def mark_done(update, context):
    query = update.callback_query

    if not is_admin(query.from_user.id):
        await query.answer("ليس لديك صلاحية.", show_alert=True)
        return

    order_id = int(query.data.split(":")[1])

    with connect() as db:
        result = db.execute(
            """UPDATE orders SET status='completed'
            WHERE id=? AND status='paid'""",
            (order_id,)
        )

        changed = result.rowcount

        order = db.execute(
            "SELECT user_id FROM orders WHERE id=?",
            (order_id,)
        ).fetchone()

    if not changed:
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
            chat_id=order[0],
            text=(
                f"🎉 تم تنفيذ طلبك بنجاح!\n"
                f"رقم الطلب: #{order_id}\n"
                f"شكراً لطلبك من ALI STORE 💎"
            )
        )

# =========================
# طلباتي
# =========================

async def my_orders(update, context):
    user_id = update.effective_user.id

    with connect() as db:
        orders = db.execute(
            """SELECT id, status FROM orders
            WHERE user_id=?
            ORDER BY id DESC LIMIT 20""",
            (user_id,)
        ).fetchall()

    if not orders:
        await update.message.reply_text("ليس لديك طلبات.")
        return

    text = "📦 طلباتك:\n\n"

    for oid, status in orders:
        text += f"طلب #{oid} - {status}\n"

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
        await update.message.reply_text(
            "استخدم أمر /addproduct لإضافة منتج."
        )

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
# تشغيل البوت
# =========================

def main():
    if not TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN غير موجود في GitHub Secrets"
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    add_conversation = ConversationHandler(
        entry_points=[
            CommandHandler("addproduct", add_product_start)
        ],
        states={
            CATEGORY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_category)
            ],
            NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_name)
            ],
            PRICE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_price)
            ],
            DESCRIPTION: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_description)
            ]
        },
        fallbacks=[
            CommandHandler("cancel", cancel_add)
        ]
    )

    app.add_handler(add_conversation)

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CommandHandler("orders", admin_orders))

    app.add_handler(
        CallbackQueryHandler(product_details, pattern=r"^product:")
    )
    app.add_handler(
        CallbackQueryHandler(buy_product, pattern=r"^buy:")
    )
    app.add_handler(
        CallbackQueryHandler(mark_done, pattern=r"^done:")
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
