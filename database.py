import asyncpg
import json
from config import DATABASE_URL

# 🔥 Connection pool (global)
_pool = None


async def init_db():
    """Initialize connection pool + create tables."""
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            dsn=DATABASE_URL,
            min_size=1,
            max_size=10,
            command_timeout=60,
        )

    async with _pool.acquire() as conn:
        # VIDEOS
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                price INTEGER NOT NULL,
                duration TEXT DEFAULT '',
                description TEXT DEFAULT '',
                main_type TEXT DEFAULT 'video',
                main_content TEXT NOT NULL,
                demos TEXT DEFAULT '[]'
            )
        """)
        # USERS
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id BIGINT PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                is_banned INTEGER DEFAULT 0,
                report_count INTEGER DEFAULT 0,
                joined_at TIMESTAMP DEFAULT NOW()
            )
        """)
        # ORDERS
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                video_id INTEGER NOT NULL,
                price INTEGER DEFAULT 0,
                status TEXT DEFAULT 'awaiting_screenshot',
                screenshot_file_id TEXT DEFAULT NULL,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)
        # SETTINGS
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        # ADMINS
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS admins (
                user_id BIGINT PRIMARY KEY,
                added_at TIMESTAMP DEFAULT NOW()
            )
        """)

        # Indexes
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
            "ON CONFLICT (user_id) DO NOTHING",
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
    username = username.lstrip("@")
    async with _pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT user_id, username, first_name, is_banned, report_count, joined_at "
            "FROM users WHERE username = $1",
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
            "SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status='pending_verification'", user_id
        )
        cancelled = await conn.fetchval(
            "SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status='cancelled'", user_id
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
        rows = await conn.fetch("SELECT user_id FROM users WHERE is_banned = 0")
        return [r["user_id"] for r in rows]


async def stats():
    async with _pool.acquire() as conn:
        u = await conn.fetchval("SELECT COUNT(*) FROM users")
        v = await conn.fetchval("SELECT COUNT(*) FROM videos")
        p = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status='pending_verification'")
        a = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status='approved'")
        r = await conn.fetchval("SELECT COALESCE(SUM(price),0) FROM orders WHERE status='approved'")
        b = await conn.fetchval("SELECT COUNT(*) FROM users WHERE is_banned=1")
        ad = await conn.fetchval("SELECT COUNT(*) FROM admins")
        return {
            "users": u, "videos": v, "pending": p,
            "approved": a, "revenue": r, "banned": b, "admins": ad
        }