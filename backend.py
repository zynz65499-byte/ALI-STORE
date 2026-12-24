
import os
import json
import time
import hmac
import hashlib
import sqlite3
import logging

from urllib.parse import parse_qsl

import httpx

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


# =========================
# إعدادات المتجر
# =========================

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
DB = os.getenv("DB_PATH", "store.db")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("ALI_STORE_API")

app = FastAPI(title="ALI STORE API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://zynz65499-byte.github.io"
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


# =========================
# قاعدة البيانات
# =========================

def connect():
    db = sqlite3.connect(DB, timeout=30)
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

        order_columns = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(orders)"
            ).fetchall()
        }

        additions = {
            "player_id": "TEXT",
            "total_amount": "INTEGER",
            "invoice_payload": "TEXT"
        }

        for name, definition in additions.items():
            if name not in order_columns:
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
            db.execute("""
                ALTER TABLE products
                ADD COLUMN active INTEGER DEFAULT 1
            """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER,
                product_id INTEGER,
                quantity INTEGER,
                unit_price INTEGER
            )
        """)


# =========================
# نماذج الطلبات
# =========================

class CartItem(BaseModel):
    productId: int
    quantity: int = Field(ge=1, le=20)


class InvoiceRequest(BaseModel):
    initData: str
    playerId: str = Field(min_length=5, max_length=20)
    items: list[CartItem] = Field(min_length=1, max_length=20)


# =========================
# التحقق من تيليجرام
# =========================

def verify_init_data(init_data):

    if not TOKEN or not init_data:
        raise HTTPException(
            status_code=401,
            detail="تعذر التحقق من حساب تيليجرام."
        )

    try:
        data = dict(
            parse_qsl(
                init_data,
                strict_parsing=True
            )
        )

        received_hash = data.pop("hash")

        auth_date = int(data.get("auth_date", "0"))

        current_time = int(time.time())

        if auth_date <= 0 or auth_date > current_time + 60:
            raise ValueError("Invalid authentication date")

        if current_time - auth_date > 86400:
            raise ValueError("Authentication expired")

        check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret = hmac.new(
            b"WebAppData",
            TOKEN.encode(),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret,
            check_string.encode(),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            raise ValueError("Invalid signature")

        user = json.loads(data["user"])

        return int(user["id"])

    except Exception:
        raise HTTPException(
            status_code=401,
            detail="بيانات تيليجرام غير صالحة. افتح المتجر من البوت."
        )


# =========================
# تشغيل قاعدة البيانات
# =========================

@app.on_event("startup")
def startup():
    init_db()
    logger.info("ALI STORE database initialized")


# =========================
# الصفحة الرئيسية
# =========================

@app.get("/")
def home():
    return {
        "name": "ALI STORE",
        "status": "running",
        "version": "1.0"
    }


@app.get("/health")
def health():
    return {
        "status": "ok"
    }


# =========================
# عرض المنتجات
# =========================

@app.get("/api/products")
def get_products():

    with connect() as db:

        products = db.execute("""
            SELECT
                id,
                category,
                name,
                price,
                description,
                image,
                active
            FROM products
            WHERE COALESCE(active, 1) = 1
            ORDER BY id DESC
        """).fetchall()

    return [
        dict(product)
        for product in products
    ]


# =========================
# إنشاء فاتورة تيليجرام
# =========================

@app.post("/api/create-invoice")
async def create_invoice(data: InvoiceRequest):

    user_id = verify_init_data(data.initData)

    if not TOKEN:
        raise HTTPException(
            status_code=500,
            detail="إعدادات البوت غير مكتملة."
        )

    if not data.playerId.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Player ID غير صالح."
        )

    # منع تكرار المنتج في السلة
    quantities = {}

    for item in data.items:
        quantities[item.productId] = (
            quantities.get(item.productId, 0)
            + item.quantity
        )

        if quantities[item.productId] > 20:
            raise HTTPException(
                status_code=400,
                detail="الكمية المطلوبة كبيرة جداً."
            )

    total = 0
    order_products = []

    # =========================
    # التحقق من المنتجات والأسعار
    # =========================

    try:

        with connect() as db:

            db.execute("BEGIN IMMEDIATE")

            for product_id, quantity in quantities.items():

                product = db.execute("""
                    SELECT id, name, price
                    FROM products
                    WHERE id=?
                    AND COALESCE(active, 1)=1
                """, (product_id,)).fetchone()

                if not product:
                    raise HTTPException(
                        status_code=400,
                        detail="إحدى الباقات غير متاحة."
                    )

                price = product["price"]

                if price is None or price <= 0:
                    raise HTTPException(
                        status_code=400,
                        detail="سعر المنتج غير صالح."
                    )

                total += price * quantity

                order_products.append({
                    "id": product["id"],
                    "name": product["name"],
                    "price": price,
                    "quantity": quantity
                })

            if total <= 0:
                raise HTTPException(
                    status_code=400,
                    detail="قيمة الطلب غير صالحة."
                )

            if total > 100000:
                raise HTTPException(
                    status_code=400,
                    detail="إجمالي الطلب يتجاوز الحد المسموح."
                )

            # =========================
            # إنشاء الطلب
            # =========================

            cursor = db.execute("""
                INSERT INTO orders (
                    user_id,
                    product_id,
                    status,
                    player_id,
                    total_amount,
                    invoice_payload
                )
                VALUES (?, ?, 'pending', ?, ?, '')
            """, (
                user_id,
                order_products[0]["id"],
                data.playerId,
                total
            ))

            order_id = cursor.lastrowid

            payload = f"ali_store_order_{order_id}"

            db.execute("""
                UPDATE orders
                SET invoice_payload=?
                WHERE id=?
            """, (
                payload,
                order_id
            ))

            # =========================
            # حفظ تفاصيل السلة
            # =========================

            for product in order_products:

                db.execute("""
                    INSERT INTO order_items (
                        order_id,
                        product_id,
                        quantity,
                        unit_price
                    )
                    VALUES (?, ?, ?, ?)
                """, (
                    order_id,
                    product["id"],
                    product["quantity"],
                    product["price"]
                ))

    except HTTPException:
        raise

    except Exception:
        logger.exception("Database order creation failed")

        raise HTTPException(
            status_code=500,
            detail="تعذر إنشاء الطلب."
        )

    # =========================
    # إنشاء فاتورة Telegram Stars
    # =========================

    invoice_data = {
        "title": f"ALI STORE #{order_id}",
        "description": f"Free Fire order #{order_id}",
        "payload": payload,
        "provider_token": "",
        "currency": "XTR",
        "prices": [
            {
                "label": f"ALI STORE #{order_id}",
                "amount": total
            }
        ]
    }

    try:

        async with httpx.AsyncClient(
            timeout=20
        ) as client:

            response = await client.post(
                f"https://api.telegram.org/bot{TOKEN}/createInvoiceLink",
                json=invoice_data
            )

        result = response.json()

        if not response.is_success or not result.get("ok"):
            logger.error(
                "Telegram invoice error: %s",
                result
            )

            raise RuntimeError(
                "Invoice creation failed"
            )

        return {
            "success": True,
            "invoiceLink": result["result"],
            "orderId": order_id,
            "total": total,
            "currency": "XTR"
        }

    except Exception:

        logger.exception(
            "Invoice creation failed"
        )

        with connect() as db:
            db.execute("""
                UPDATE orders
                SET status='invoice_failed'
                WHERE id=?
                AND status='pending'
            """, (order_id,))

        raise HTTPException(
            status_code=502,
            detail="تعذر إنشاء فاتورة الدفع. حاول لاحقاً."
        )


# =========================
# تشغيل محلي للاختبار
# =========================

if __name__ == "__main__":

    import uvicorn

    uvicorn.run(
        "backend:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level="info"
    )
