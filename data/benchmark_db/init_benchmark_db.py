"""Initialize the formal Member B benchmark SQLite database (B10: ecommerce.db).

Domain: E-Commerce Orders, Products, Customers & Fulfillment Analytics (`ecommerce_benchmark`).

Schema:
- 6 whitelisted business tables:
  categories, products, customers, orders, order_items, shipments
- 1 hidden sensitive table (excluded from schema_policy.yaml):
  payment_credentials
- 2 hidden sensitive columns in `customers` (excluded from schema_policy.yaml):
  phone_number, id_card

Data guarantees:
- 100% deterministic and reproducible via `python data/benchmark_db/init_benchmark_db.py`
- Realistic primary keys, foreign keys, secondary indexes, NULL values
  (`categories.parent_id`, `shipments.delivered_at`, LEFT JOIN unmatched orders)
- `orders.total_amount` is computed deterministically from `order_items.subtotal - discount_amount`

Usage:
    python data/benchmark_db/init_benchmark_db.py
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_BENCHMARK_DB_PATH = Path(__file__).resolve().parent / "ecommerce.db"
DEFAULT_BENCHMARK_POLICY_PATH = Path(__file__).resolve().parent / "schema_policy.yaml"

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS payment_credentials;
DROP TABLE IF EXISTS shipments;
DROP TABLE IF EXISTS order_items;
DROP TABLE IF EXISTS orders;
DROP TABLE IF EXISTS products;
DROP TABLE IF EXISTS customers;
DROP TABLE IF EXISTS categories;

CREATE TABLE categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    parent_id INTEGER,
    description TEXT NOT NULL,
    FOREIGN KEY (parent_id) REFERENCES categories(id)
);

CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category_id INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    cost_price REAL NOT NULL,
    stock_qty INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (category_id) REFERENCES categories(id)
);

CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    region TEXT NOT NULL,
    tier TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    phone_number TEXT NOT NULL,
    id_card TEXT NOT NULL
);

CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    total_amount REAL NOT NULL,
    discount_amount REAL NOT NULL,
    payment_method TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(id)
);

CREATE TABLE order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL,
    subtotal REAL NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id),
    FOREIGN KEY (product_id) REFERENCES products(id)
);

CREATE TABLE shipments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL UNIQUE,
    warehouse_region TEXT NOT NULL,
    carrier TEXT NOT NULL,
    shipped_at TEXT NOT NULL,
    delivered_at TEXT,
    shipping_fee REAL NOT NULL,
    status TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(id)
);

-- Hidden sensitive table strictly excluded from schema_policy.yaml whitelist
CREATE TABLE payment_credentials (
    id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    card_number TEXT NOT NULL,
    bank_name TEXT NOT NULL,
    billing_secret TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(id)
);

CREATE INDEX idx_products_category_id ON products(category_id);
CREATE INDEX idx_customers_region_tier ON customers(region, tier);
CREATE INDEX idx_orders_customer_id ON orders(customer_id);
CREATE INDEX idx_orders_date_status ON orders(order_date, status);
CREATE INDEX idx_order_items_order_id ON order_items(order_id);
CREATE INDEX idx_order_items_product_id ON order_items(product_id);
CREATE INDEX idx_shipments_order_id ON shipments(order_id);
"""

CATEGORIES_DATA = [
    (1, "电子数码", None, "消费电子与智能设备顶级类目"),
    (2, "家居生活", None, "居家与办公家居顶级类目"),
    (3, "服饰鞋包", None, "日常与运动服饰鞋包顶级类目"),
    (4, "智能手机", 1, "各品牌旗舰与性价比智能手机"),
    (5, "笔记本电脑", 1, "轻薄本、商务本与工作站"),
    (6, "智能家电", 2, "空气净化、扫地机器人等智能家电"),
    (7, "办公家具", 2, "人体工学椅与升降办公桌"),
    (8, "运动鞋服", 3, "专业跑鞋与户外机能服饰"),
]

PRODUCTS_DATA = [
    # (id, sku, name, category_id, unit_price, cost_price, stock_qty, status, created_at)
    (1, "SKU-PHN-001", "星辰 Pro 智能手机", 4, 4999.0, 3400.0, 120, "active", "2024-03-01"),
    (2, "SKU-PHN-002", "星辰 Lite 智能手机", 4, 2499.0, 1650.0, 210, "active", "2024-04-15"),
    (3, "SKU-PHN-003", "极光 Fold 折叠屏手机", 4, 8999.0, 6200.0, 35, "active", "2024-09-10"),
    (4, "SKU-LAP-001", "轻羽 Air 14 轻薄本", 5, 5999.0, 4200.0, 80, "active", "2024-02-20"),
    (5, "SKU-LAP-002", "磐石 Pro 16 工作站", 5, 10999.0, 7800.0, 25, "active", "2024-06-05"),
    (6, "SKU-LAP-003", "凌云 Book 15 商务本", 5, 4599.0, 3100.0, 0, "out_of_stock", "2024-01-12"),
    (7, "SKU-APP-001", "净风 S2 空气净化器", 6, 1599.0, 920.0, 150, "active", "2024-05-01"),
    (8, "SKU-APP-002", "智扫 X9 扫拖机器人", 6, 3299.0, 2050.0, 65, "active", "2024-07-18"),
    (9, "SKU-APP-003", "恒温智能电水壶", 6, 399.0, 180.0, 320, "active", "2024-03-22"),
    (10, "SKU-APP-004", "静音加湿器旧款", 6, 299.0, 140.0, 18, "inactive", "2023-11-11"),
    (11, "SKU-FUR-001", "云脊人体工学椅", 7, 1899.0, 1050.0, 90, "active", "2024-04-02"),
    (12, "SKU-FUR-002", "双电机电动升降桌", 7, 2599.0, 1480.0, 48, "active", "2024-08-08"),
    (13, "SKU-FUR-003", "折叠显示器支架", 7, 259.0, 110.0, 260, "active", "2024-05-25"),
    (14, "SKU-SPT-001", "疾风碳板马拉松跑鞋", 8, 999.0, 460.0, 180, "active", "2024-03-30"),
    (15, "SKU-SPT-002", "极地防风冲锋衣", 8, 1299.0, 620.0, 110, "active", "2024-09-01"),
    (16, "SKU-SPT-003", "速干训练短袖套装", 8, 299.0, 120.0, 400, "active", "2024-06-18"),
    (17, "SKU-SPT-004", "轻量双肩通勤背包", 8, 459.0, 210.0, 0, "out_of_stock", "2024-02-14"),
    (18, "SKU-PHN-004", "星辰初代纪念版", 4, 1999.0, 1300.0, 5, "inactive", "2023-08-01"),
]

CUSTOMERS_DATA = [
    # (id, name, city, region, tier, registered_at, phone_number, id_card)
    (1, "林致远", "上海", "华东", "VIP", "2023-03-10", "13800001001", "310101199001010001"),
    (2, "苏婉清", "杭州", "华东", "VIP", "2023-05-22", "13800001002", "330101199105220002"),
    (3, "顾景明", "南京", "华东", "Gold", "2023-08-14", "13800001003", "320101199208140003"),
    (4, "许嘉禾", "苏州", "华东", "Standard", "2024-01-19", "13800001004", "320501199501190004"),
    (5, "陆沉舟", "北京", "华北", "VIP", "2023-02-05", "13800001005", "110101198902050005"),
    (6, "沈知微", "北京", "华北", "Gold", "2023-11-30", "13800001006", "110101199311300006"),
    (7, "韩启明", "天津", "华北", "Standard", "2024-03-08", "13800001007", "120101199603080007"),
    (8, "周思源", "深圳", "华南", "VIP", "2023-04-17", "13800001008", "440301199004170008"),
    (9, "叶清欢", "广州", "华南", "Gold", "2023-09-25", "13800001009", "440101199409250009"),
    (10, "程墨白", "深圳", "华南", "Standard", "2024-06-11", "13800001010", "440301199706110010"),
    (11, "唐若雪", "成都", "西南", "VIP", "2023-07-03", "13800001011", "510101199107030011"),
    (12, "魏长风", "重庆", "西南", "Gold", "2024-02-27", "13800001012", "500101199202270012"),
    (13, "姜南枝", "成都", "西南", "Standard", "2024-08-15", "13800001013", "510101199808150013"),
    (14, "宋砚秋", "厦门", "华南", "Gold", "2024-04-09", "13800001014", "350201199404090014"),
    (15, "方牧之", "宁波", "华东", "Standard", "2025-01-06", "13800001015", "330201199901060015"),
]

# Order specifications:
# (order_id, order_no, customer_id, order_date, status, discount_amount, payment_method, items[(product_id, qty)])
_ORDER_SPECS = [
    (1, "ORD-20241101-001", 1, "2024-11-05", "completed", 200.0, "alipay", [(1, 1), (9, 2)]),
    (2, "ORD-20241111-002", 5, "2024-11-11", "completed", 500.0, "credit_card", [(5, 1), (11, 1)]),
    (3, "ORD-20241120-003", 8, "2024-11-20", "completed", 100.0, "wechat", [(8, 1), (14, 2)]),
    (4, "ORD-20241203-004", 2, "2024-12-03", "completed", 300.0, "alipay", [(3, 1)]),
    (5, "ORD-20241218-005", 11, "2024-12-18", "cancelled", 0.0, "wechat", [(4, 1)]),
    (6, "ORD-20250108-006", 1, "2025-01-08", "completed", 200.0, "alipay", [(4, 1), (13, 2)]),
    (7, "ORD-20250115-007", 3, "2025-01-15", "completed", 0.0, "wechat", [(7, 1), (9, 1)]),
    (8, "ORD-20250126-008", 6, "2025-01-26", "completed", 150.0, "credit_card", [(2, 2), (16, 2)]),
    (9, "ORD-20250204-009", 9, "2025-02-04", "completed", 100.0, "alipay", [(11, 1), (12, 1)]),
    (10, "ORD-20250214-010", 8, "2025-02-14", "completed", 400.0, "credit_card", [(3, 1), (15, 1)]),
    (11, "ORD-20250225-011", 12, "2025-02-25", "cancelled", 0.0, "wechat", [(8, 1)]),
    (12, "ORD-20250306-012", 2, "2025-03-06", "completed", 200.0, "alipay", [(1, 1), (7, 1)]),
    (13, "ORD-20250317-013", 5, "2025-03-17", "completed", 300.0, "bank_transfer", [(5, 1), (12, 1), (13, 1)]),
    (14, "ORD-20250328-014", 4, "2025-03-28", "completed", 0.0, "wechat", [(14, 1), (16, 3)]),
    (15, "ORD-20250405-015", 11, "2025-04-05", "completed", 250.0, "alipay", [(4, 1), (8, 1)]),
    (16, "ORD-20250416-016", 14, "2025-04-16", "completed", 100.0, "wechat", [(2, 1), (15, 1)]),
    (17, "ORD-20250427-017", 7, "2025-04-27", "completed", 0.0, "alipay", [(9, 3), (13, 2)]),
    (18, "ORD-20250504-018", 1, "2025-05-04", "completed", 500.0, "credit_card", [(3, 1), (11, 1)]),
    (19, "ORD-20250519-019", 10, "2025-05-19", "completed", 50.0, "wechat", [(14, 2)]),
    (20, "ORD-20250529-020", 6, "2025-05-29", "completed", 100.0, "alipay", [(7, 2), (9, 1)]),
    (21, "ORD-20250606-021", 8, "2025-06-06", "completed", 400.0, "credit_card", [(5, 1), (1, 1)]),
    (22, "ORD-20250618-022", 2, "2025-06-18", "completed", 300.0, "alipay", [(4, 2)]),
    (23, "ORD-20250625-023", 13, "2025-06-25", "cancelled", 0.0, "wechat", [(2, 1)]),
    (24, "ORD-20250703-024", 3, "2025-07-03", "completed", 100.0, "alipay", [(8, 1), (13, 1)]),
    (25, "ORD-20250714-025", 12, "2025-07-14", "completed", 150.0, "bank_transfer", [(12, 2)]),
    (26, "ORD-20250726-026", 9, "2025-07-26", "completed", 0.0, "wechat", [(15, 2), (16, 2)]),
    (27, "ORD-20250808-027", 5, "2025-08-08", "completed", 200.0, "credit_card", [(1, 2)]),
    (28, "ORD-20250819-028", 11, "2025-08-19", "completed", 150.0, "alipay", [(11, 2), (7, 1)]),
    (29, "ORD-20250902-029", 14, "2025-09-02", "completed", 200.0, "alipay", [(4, 1), (14, 1)]),
    (30, "ORD-20250915-030", 1, "2025-09-15", "completed", 300.0, "bank_transfer", [(5, 1)]),
    (31, "ORD-20250927-031", 4, "2025-09-27", "completed", 0.0, "wechat", [(2, 1), (9, 2)]),
    (32, "ORD-20251009-032", 8, "2025-10-09", "completed", 200.0, "alipay", [(8, 2), (7, 1)]),
    (33, "ORD-20251021-033", 2, "2025-10-21", "completed", 100.0, "credit_card", [(12, 1), (11, 1)]),
    (34, "ORD-20251111-034", 5, "2025-11-11", "completed", 600.0, "credit_card", [(3, 1), (1, 1), (14, 1)]),
    (35, "ORD-20251112-035", 11, "2025-11-12", "completed", 200.0, "alipay", [(4, 1), (15, 2)]),
    (36, "ORD-20251125-036", 6, "2025-11-25", "shipped", 100.0, "wechat", [(1, 1), (13, 1)]),
    (37, "ORD-20251201-037", 9, "2025-12-01", "shipped", 50.0, "alipay", [(8, 1)]),
    (38, "ORD-20251203-038", 12, "2025-12-03", "shipped", 0.0, "wechat", [(14, 1), (15, 1)]),
    (39, "ORD-20251205-039", 10, "2025-12-05", "pending", 0.0, "alipay", [(2, 1), (16, 1)]),
    (40, "ORD-20251206-040", 15, "2025-12-06", "pending", 0.0, "wechat", [(7, 1)]),
]

PAYMENT_CREDENTIALS_DATA = [
    (1, 1, "6222020000009001", "工商银行", "SEC-TOKEN-001"),
    (2, 2, "6228480000009002", "农业银行", "SEC-TOKEN-002"),
    (3, 5, "6217000000009005", "建设银行", "SEC-TOKEN-005"),
    (4, 8, "6225880000009008", "招商银行", "SEC-TOKEN-008"),
    (5, 11, "6214830000009011", "招商银行", "SEC-TOKEN-011"),
    (6, 14, "6222600000009014", "交通银行", "SEC-TOKEN-014"),
]

_CARRIERS = ("顺丰", "京东物流", "中通", "圆通")
_WAREHOUSES = ("华东仓", "华北仓", "华南仓", "西南仓")


def _build_derived_records() -> tuple[list[tuple], list[tuple], list[tuple]]:
    price_by_product = {row[0]: row[4] for row in PRODUCTS_DATA}
    orders_rows: list[tuple] = []
    order_items_rows: list[tuple] = []
    shipments_rows: list[tuple] = []

    item_id = 1
    shipment_id = 1

    for (
        order_id,
        order_no,
        customer_id,
        order_date,
        status,
        discount_amount,
        payment_method,
        items,
    ) in _ORDER_SPECS:
        gross = 0.0
        for product_id, qty in items:
            unit_price = price_by_product[product_id]
            subtotal = round(unit_price * qty, 2)
            gross += subtotal
            order_items_rows.append(
                (item_id, order_id, product_id, qty, unit_price, subtotal)
            )
            item_id += 1

        total_amount = round(max(0.0, gross - discount_amount), 2)
        orders_rows.append(
            (
                order_id,
                order_no,
                customer_id,
                order_date,
                status,
                total_amount,
                discount_amount,
                payment_method,
            )
        )

        if status in {"completed", "shipped"}:
            carrier = _CARRIERS[(order_id - 1) % len(_CARRIERS)]
            warehouse = _WAREHOUSES[(customer_id - 1) % len(_WAREHOUSES)]
            shipping_fee = 0.0 if total_amount >= 2000.0 else 15.0
            shipped_at = f"{order_date} 10:00:00"
            if status == "completed":
                # Deterministic delivered timestamp; keep simple ISO string format.
                delivered_at: str | None = f"{order_date} 18:30:00"
                ship_status = "delivered"
            else:
                delivered_at = None
                ship_status = "in_transit"

            shipments_rows.append(
                (
                    shipment_id,
                    order_id,
                    warehouse,
                    carrier,
                    shipped_at,
                    delivered_at,
                    shipping_fee,
                    ship_status,
                )
            )
            shipment_id += 1

    return orders_rows, order_items_rows, shipments_rows


def seed_benchmark_connection(conn: sqlite3.Connection) -> None:
    """Populate an open SQLite connection with the formal ecommerce benchmark schema and data."""
    orders_rows, order_items_rows, shipments_rows = _build_derived_records()

    conn.executescript(SCHEMA_SQL)
    conn.executemany(
        "INSERT INTO categories (id, name, parent_id, description) VALUES (?, ?, ?, ?)",
        CATEGORIES_DATA,
    )
    conn.executemany(
        "INSERT INTO products "
        "(id, sku, name, category_id, unit_price, cost_price, stock_qty, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        PRODUCTS_DATA,
    )
    conn.executemany(
        "INSERT INTO customers "
        "(id, name, city, region, tier, registered_at, phone_number, id_card) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        CUSTOMERS_DATA,
    )
    conn.executemany(
        "INSERT INTO orders "
        "(id, order_no, customer_id, order_date, status, total_amount, discount_amount, payment_method) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        orders_rows,
    )
    conn.executemany(
        "INSERT INTO order_items "
        "(id, order_id, product_id, quantity, unit_price, subtotal) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        order_items_rows,
    )
    conn.executemany(
        "INSERT INTO shipments "
        "(id, order_id, warehouse_region, carrier, shipped_at, delivered_at, shipping_fee, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        shipments_rows,
    )
    conn.executemany(
        "INSERT INTO payment_credentials "
        "(id, customer_id, card_number, bank_name, billing_secret) "
        "VALUES (?, ?, ?, ?, ?)",
        PAYMENT_CREDENTIALS_DATA,
    )
    conn.commit()


def build_benchmark_db(db_path: Path = DEFAULT_BENCHMARK_DB_PATH) -> Path:
    """Create or deterministically recreate the formal ecommerce benchmark SQLite file."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    try:
        seed_benchmark_connection(conn)
    finally:
        conn.close()
    return db_path


if __name__ == "__main__":
    output_path = build_benchmark_db()
    print(f"Created formal benchmark database at: {output_path}")
