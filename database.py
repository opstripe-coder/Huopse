import asyncpg
import json
import time
from config import DATABASE_URL

_pool = None
_cache = {}
_cache_time = {}


async def get_pool():
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=5,
            command_timeout=10,
            max_inactive_connection_lifetime=60,
        )
        async with _pool.acquire() as db:
            await db.execute("""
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
            await db.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    first_name TEXT
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    video_id INTEGER NOT NULL,
                    status TEXT DEFAULT 'awaiting_screenshot',
                    screenshot_file_id TEXT DEFAULT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            await db.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            """)
    return _pool


async def get_setting(key, default=None):
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT value FROM settings WHERE key = $1", key)
        return row["value"] if row else default


async def set_setting(key, value):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute(
            "INSERT INTO settings (key, value) VALUES ($1, $2) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            key, value
        )


async def add_user(user_id, username, first_name):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute(
            "INSERT INTO users (user_id, username, first_name) VALUES ($1, $2, $3) "
            "ON CONFLICT (user_id) DO NOTHING",
            user_id, username, first_name
        )


async def add_video(title, price, main_content, duration="", description="", main_type="video", demos=None):
    demos_json = json.dumps(demos or [])
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "INSERT INTO videos (title, price, duration, description, main_type, main_content, demos) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id",
            title, price, duration, description, main_type, main_content, demos_json
        )
        _cache.pop("videos", None)
        return row["id"]


async def get_videos():
    now = time.time()
    if "videos" in _cache and now - _cache_time.get("videos", 0) < 300:
        return _cache["videos"]
    pool = await get_pool()
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT id, title, price, duration, description FROM videos ORDER BY id")
        result = [tuple(r) for r in rows]
        _cache["videos"] = result
        _cache_time["videos"] = now
        return result


async def get_video(video_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "SELECT id, title, price, duration, description, main_type, main_content, demos "
            "FROM videos WHERE id = $1",
            video_id
        )
        return tuple(row) if row else None


async def update_video_field(video_id, field, value):
    allowed = {"title", "price", "duration", "description", "main_type", "main_content", "demos"}
    if field not in allowed:
        return
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute(f"UPDATE videos SET {field} = $1 WHERE id = $2", value, video_id)
    _cache.pop("videos", None)


async def delete_video(video_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute("DELETE FROM videos WHERE id = $1", video_id)
    _cache.pop("videos", None)


async def create_order(user_id, video_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "INSERT INTO orders (user_id, video_id) VALUES ($1, $2) RETURNING id",
            user_id, video_id
        )
        return row["id"]


async def attach_screenshot(order_id, file_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute(
            "UPDATE orders SET screenshot_file_id = $1, status = 'pending_verification' WHERE id = $2",
            file_id, order_id
        )


async def get_order(order_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "SELECT id, user_id, video_id, status, screenshot_file_id FROM orders WHERE id = $1",
            order_id
        )
        return tuple(row) if row else None


async def approve_order(order_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute("UPDATE orders SET status = 'approved' WHERE id = $1", order_id)


async def reject_order(order_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        await db.execute("UPDATE orders SET status = 'rejected' WHERE id = $1", order_id)


async def user_owns_video(user_id, video_id):
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow(
            "SELECT 1 FROM orders WHERE user_id = $1 AND video_id = $2 AND status = 'approved' LIMIT 1",
            user_id, video_id
        )
        return row is not None


async def pending_orders():
    pool = await get_pool()
    async with pool.acquire() as db:
        rows = await db.fetch(
            "SELECT id, user_id, video_id FROM orders WHERE status = 'pending_verification' ORDER BY id"
        )
        return [tuple(r) for r in rows]


async def all_users():
    pool = await get_pool()
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT user_id FROM users")
        return [r["user_id"] for r in rows]


async def stats():
    pool = await get_pool()
    async with pool.acquire() as db:
        row = await db.fetchrow("""
            SELECT
                (SELECT COUNT(*) FROM users) AS users,
                (SELECT COUNT(*) FROM videos) AS videos,
                (SELECT COUNT(*) FROM orders) AS total_orders,
                (SELECT COUNT(*) FROM orders WHERE status='pending_verification') AS pending,
                (SELECT COUNT(*) FROM orders WHERE status='approved') AS approved,
                (SELECT COUNT(*) FROM orders WHERE status='rejected') AS rejected,
                (SELECT COALESCE(SUM(v.price), 0) FROM orders o JOIN videos v ON v.id=o.video_id WHERE o.status='approved') AS revenue
        """)
        return {
            "users": row["users"],
            "videos": row["videos"],
            "total_orders": row["total_orders"],
            "pending": row["pending"],
            "approved": row["approved"],
            "rejected": row["rejected"],
            "revenue": row["revenue"] or 0,
        }