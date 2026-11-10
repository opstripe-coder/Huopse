import asyncpg
import json
from config import DATABASE_URL

# Connection pool
_pool = None


async def init_db():
    """Initialize connection pool + create/update tables."""
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=DATABASE_URL,
            min_size=1,
            max_size=10,
            command_timeout=60,
        )

    async with _pool.acquire() as conn:
        # 1. Tables create karo (Agar pehle se nahi hain)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                price INTEGER NOT NULL,
                main_content TEXT NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                video_id INTEGER NOT NULL,
                status TEXT DEFAULT 'awaiting_screenshot',
                screenshot_file_id TEXT
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        # 2. Naye columns add karo (Purana data safe rahega)
        await conn.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS duration TEXT DEFAULT '';")
        await conn.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS description TEXT DEFAULT '';")
        await conn.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS main_type TEXT DEFAULT 'video';")
        await conn.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS demos TEXT DEFAULT '[]';")

        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_banned INTEGER DEFAULT 0;")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS report_count INTEGER DEFAULT 0;")
        await conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS joined_at TIMESTAMP DEFAULT NOW();")

        await conn.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS price INTEGER DEFAULT 0;")
        await conn.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT NOW();")

        # 3. Admins table naya banao
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                user_id BIGINT PRIMARY KEY,
                added_at TIMESTAMP DEFAULT NOW()
            )
        """)

        # 4. Indexes (Speed ke liye)
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_video ON orders(video_id)")
        await conn.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)")


def get_pool():
    return _pool


# ==================== SETTINGS ====================
async def get_setting(key, default=None):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT value FROM settings WHERE key = $1", key)
        return row["value"] if row else default


async def set_setting(key, value):
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO settings (key, value) VALUES ($1, $2) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            key, value
        )


async def get_all_settings():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM settings")
        return {r["key"]: r["value"] for r in rows}


# ==================== ADMINS ====================
async def add_admin(user_id):
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO admins (user_id) VALUES ($1) ON CONFLICT DO NOTHING",
            user_id
        )


async def remove_admin(user_id):
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM admins WHERE user_id = $1", user_id)


async def get_all_admins():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT user_id FROM admins")
        return [r["user_id"] for r in rows]


async def is_admin(user_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT 1 FROM admins WHERE user_id = $1", user_id)
        return row is not None


# ==================== USERS ====================
async def add_user(user_id, username, first_name):
    async with _pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO users (user_id, username, first_name) VALUES ($1, $2, $3) "
            "ON CONFLICT (user_id) DO UPDATE SET username = EXCLUDED.username, first_name = EXCLUDED.first_name",
            user_id, username, first_name
        )


async def get_user(user_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT user_id, username, first_name, is_banned, report_count, joined_at "
            "FROM users WHERE user_id = $1",
            user_id
        )
        if not row:
            return None
        return (
            row["user_id"], row["username"], row["first_name"],
            row["is_banned"], row["report_count"], row["joined_at"]
        )


async def find_user_by_username(username):
    username = username.lstrip("@").lower()
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, username, first_name, is_banned, report_count, joined_at "
            "FROM users WHERE LOWER(username) = $1",
            username
        )
        return [
            (r["user_id"], r["username"], r["first_name"],
             r["is_banned"], r["report_count"], r["joined_at"])
            for r in rows
        ]


async def is_banned(user_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT is_banned FROM users WHERE user_id = $1", user_id)
        return row and row["is_banned"] == 1


async def ban_user(user_id):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE users SET is_banned = 1 WHERE user_id = $1", user_id)


async def unban_user(user_id):
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET is_banned = 0, report_count = 0 WHERE user_id = $1",
            user_id
        )


async def increment_report_count(user_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "UPDATE users SET report_count = report_count + 1 "
            "WHERE user_id = $1 RETURNING report_count",
            user_id
        )
        return row["report_count"] if row else 0


async def banned_users_list():
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, username, first_name FROM users WHERE is_banned = 1"
        )
        return [(r["user_id"], r["username"], r["first_name"]) for r in rows]


# 🔥 Fail hue users ko delete karne ke liye (Broadcast fix)
async def delete_bulk_users(user_ids):
    if not user_ids:
        return
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE user_id = ANY($1::bigint[])", user_ids)


# ==================== VIDEOS ====================
async def add_video(title, price, main_content, duration="", description="", main_type="video", demos=None):
    demos_json = json.dumps(demos or [])
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO videos (title, price, duration, description, main_type, main_content, demos) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
            title, price, duration, description, main_type, main_content, demos_json
        )
        return row["id"]


async def get_videos():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, title, price, duration, description FROM videos ORDER BY id")
        return [(r["id"], r["title"], r["price"], r["duration"], r["description"]) for r in rows]


async def get_video(video_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, title, price, duration, description, main_type, main_content, demos "
            "FROM videos WHERE id = $1",
            video_id
        )
        if not row:
            return None
        return (
            row["id"], row["title"], row["price"], row["duration"], row["description"],
            row["main_type"], row["main_content"], row["demos"]
        )


async def update_video_field(video_id, field, value):
    allowed = {"title", "price", "duration", "description", "main_type", "main_content", "demos"}
    if field not in allowed:
        return
    async with _pool.acquire() as conn:
        await conn.execute(f"UPDATE videos SET {field} = $1 WHERE id = $2", value, video_id)


async def delete_video(video_id):
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM videos WHERE id = $1", video_id)


# ==================== ORDERS ====================
async def create_order(user_id, video_id, price=0):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO orders (user_id, video_id, price) VALUES ($1, $2, $3) RETURNING id",
            user_id, video_id, price
        )
        return row["id"]


async def attach_screenshot(order_id, file_id):
    async with _pool.acquire() as conn:
        await conn.execute(
            "UPDATE orders SET screenshot_file_id = $1, status = 'pending_verification' WHERE id = $2",
            file_id, order_id
        )


async def get_order(order_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, user_id, video_id, status, screenshot_file_id FROM orders WHERE id = $1",
            order_id
        )
        if not row:
            return None
        return (row["id"], row["user_id"], row["video_id"], row["status"], row["screenshot_file_id"])


async def approve_order(order_id):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'approved' WHERE id = $1", order_id)


async def reject_order(order_id):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'rejected' WHERE id = $1", order_id)


async def cancel_order(order_id):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = $1", order_id)


async def user_owns_video(user_id, video_id):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT 1 FROM orders WHERE user_id = $1 AND video_id = $2 AND status = 'approved'",
            user_id, video_id
        )
        return row is not None


async def pending_orders():
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, user_id, video_id FROM orders WHERE status = 'pending_verification'"
        )
        return [(r["id"], r["user_id"], r["video_id"]) for r in rows]


async def user_orders(user_id):
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, video_id, price, status, created_at FROM orders "
            "WHERE user_id = $1 ORDER BY id DESC",
            user_id
        )
        return [
            (r["id"], r["video_id"], r["price"], r["status"], r["created_at"])
            for r in rows
        ]


async def user_stats(user_id):
    async with _pool.acquire() as conn:
        total = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE user_id = $1", user_id)
        approved = await conn.fetchval(
            "SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status='approved'", user_id
        )
        pending = await conn.fetchval(
            "SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status IN ('pending_verification', 'awaiting_screenshot')", user_id
        )
        cancelled = await conn.fetchval(
            "SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status IN ('cancelled', 'rejected')", user_id
        )
        spent = await conn.fetchval(
            "SELECT COALESCE(SUM(price),0) FROM orders WHERE user_id = $1 AND status='approved'",
            user_id
        )
        return {
            "total": total, "approved": approved, "pending": pending,
            "cancelled": cancelled, "spent": spent
        }


async def all_users():
    async with _pool.acquire() as conn:
        # DISTINCT lagaya hai taaki duplicate users hat jayen aur broadcast fast ho
        rows = await conn.fetch("SELECT DISTINCT user_id FROM users WHERE is_banned = 0")
        return [r["user_id"] for r in rows]


async def stats():
    async with _pool.acquire() as conn:
        u = await conn.fetchval("SELECT COUNT(*) FROM users")
        v = await conn.fetchval("SELECT COUNT(*) FROM videos")
        # Pending me sirf wahi dikhao jinka screenshot aa chuka hai
        p = await conn.fetchval(
            "SELECT COUNT(*) FROM orders WHERE status = 'pending_verification' AND screenshot_file_id IS NOT NULL"
        )
        a = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status='approved'")
        r = await conn.fetchval("SELECT COALESCE(SUM(price),0) FROM orders WHERE status='approved'")
        b = await conn.fetchval("SELECT COUNT(*) FROM users WHERE is_banned=1")
        ad = await conn.fetchval("SELECT COUNT(*) FROM admins")
        return {
            "users": u, "videos": v, "pending": p,
            "approved": a, "revenue": r, "banned": b, "admins": ad
        }