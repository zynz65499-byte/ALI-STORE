
import os
import json
import time
import hmac
import hashlib
import sqlite3
from urllib.parse import parse_qsl

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
DB = "store.db"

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

        if "player_id" not in columns:
            db.execute(
                "ALTER TABLE orders ADD COLUMN player_id TEXT"
            )

        if "total_amount" not in columns:
            db.execute(
                "ALTER TABLE orders ADD COLUMN total_amount INTEGER"
            )

        if "invoice_payload" not in columns:
            db.execute(
                "ALTER TABLE orders ADD COLUMN invoice_payload TEXT"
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


class CartItem(BaseModel):
    productId: int
    quantity: int = Field(ge=1, le=20)


class InvoiceRequest(BaseModel):
    initData: str
    playerId: str
    items: list[CartItem]


def verify_init_data(init_data):
    if not TOKEN or not init_data:
        raise HTTPException(401, "تعذر التحقق من تيليجرام.")

    try:
        data = dict(parse_qsl(init_data, strict_parsing=True))
        received_hash = data.pop("hash")

        auth_date = int(data.get("auth_date", "0"))

        if time.time() - auth_date > 86400:
            raise ValueError("Expired authentication")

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
            calculated_hash, received_hash
        ):
            raise ValueError("Invalid hash")

        user = json.loads(data["user"])
        return int(user["id"])

    except Exception:
        raise HTTPException(
            401,
            "بيانات تيليجرام غير صالحة. افتح المتجر من البوت."
        )


@app.on_event("startup")
def startup():
    init_db()


@app.get("/")
def home():
    return {"status": "ALI STORE API is running"}


@app.get("/api/products")
def get_products():
    with connect() as db:
        rows = db.execute("""
            SELECT id, category, name, price,
                   description, image, active
            FROM products
            WHERE COALESCE(active, 1) = 1
            ORDER BY id DESC
        """).fetchall()

    return [dict(row) for row in rows]


@app.post("/api/create-invoice")
async def create_invoice(data: InvoiceRequest):
    user_id = verify_init_data(data.initData)

    if not data.items or len(data.items) > 20:
        raise HTTPException(400, "السلة غير صالحة.")

    if not data.playerId.isdigit() or not 5 <= len(data.playerId) <= 20:
        raise HTTPException(400, "Player ID غير صالح.")

    if not TOKEN:
        raise HTTPException(500, "إعدادات البوت غير مكتملة.")

    with connect() as db:
        products = {}
        total = 0

        for item in data.items:
            product = db.execute("""
                SELECT id, name, price
                FROM products
                WHERE id=? AND COALESCE(active, 1)=1
            """, (item.productId,)).fetchone()

            if not product or product["price"] <= 0:
                raise HTTPException(
                    400, "إحدى الباقات غير متاحة."
                )

            total += product["price"] * item.quantity
            products[item.productId] = (
                product, item.quantity
            )

        if total <= 0:
            raise HTTPException(400, "قيمة الطلب غير صالحة.")

        cursor = db.execute("""
            INSERT INTO orders
            (user_id, product_id, status, player_id,
             total_amount, invoice_payload)
            VALUES (?, ?, 'pending', ?, ?, '')
        """, (
            user_id,
            data.items[0].productId,
            data.playerId,
            total
        ))

        order_id = cursor.lastrowid
        payload = f"ali_store_order_{order_id}"

        db.execute("""
            UPDATE orders
            SET invoice_payload=?
            WHERE id=?
        """, (payload, order_id))

        for product_id, (product, quantity) in products.items():
            db.execute("""
                INSERT INTO order_items
                (order_id, product_id, quantity, unit_price)
                VALUES (?, ?, ?, ?)
            """, (
                order_id,
                product_id,
                quantity,
                product["price"]
            ))

    invoice_data = {
        "title": f"ALI STORE Order #{order_id}",
        "description": f"Free Fire order #{order_id}",
        "payload": payload,
        "provider_token": "",
        "currency": "XTR",
        "prices": [
            {
                "label": f"ALI STORE Order #{order_id}",
                "amount": total
            }
        ]
    }

    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{TOKEN}/createInvoiceLink",
                json=invoice_data
            )

        result = response.json()

        if not response.is_success or not result.get("ok"):
            raise RuntimeError("Telegram invoice creation failed")

        return {
            "invoiceLink": result["result"],
            "orderId": order_id
        }

    except Exception:
        with connect() as db:
            db.execute("""
                UPDATE orders
                SET status='invoice_failed'
                WHERE id=? AND status='pending'
            """, (order_id,))

        raise HTTPException(
            502,
            "تعذر إنشاء فاتورة الدفع. حاول لاحقاً."
        )
