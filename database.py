import aiosqlite
import json
from config import DB_PATH


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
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
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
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
        await db.commit()


async def get_setting(key, default=None):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row[0] if row else default


async def set_setting(key, value):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, value)
        )
        await db.commit()


async def add_user(user_id, username, first_name):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username, first_name) VALUES (?, ?, ?)",
            (user_id, username, first_name)
        )
        await db.commit()


async def add_video(title, price, main_content, duration="", description="", main_type="video", demos=None):
    demos_json = json.dumps(demos or [])
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO videos (title, price, duration, description, main_type, main_content, demos) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, price, duration, description, main_type, main_content, demos_json)
        )
        await db.commit()
        return cur.lastrowid


async def get_videos():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT id, title, price, duration, description FROM videos")
        return await cur.fetchall()


async def get_video(video_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, title, price, duration, description, main_type, main_content, demos FROM videos WHERE id = ?",
            (video_id,)
        )
        return await cur.fetchone()


async def update_video_field(video_id, field, value):
    allowed = {"title", "price", "duration", "description", "main_type", "main_content", "demos"}
    if field not in allowed:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE videos SET {field} = ? WHERE id = ?", (value, video_id))
        await db.commit()


async def delete_video(video_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM videos WHERE id = ?", (video_id,))
        await db.commit()


async def create_order(user_id, video_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO orders (user_id, video_id) VALUES (?, ?)",
            (user_id, video_id)
        )
        await db.commit()
        return cur.lastrowid


async def attach_screenshot(order_id, file_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE orders SET screenshot_file_id = ?, status = 'pending_verification' WHERE id = ?",
            (file_id, order_id)
        )
        await db.commit()


async def get_order(order_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, user_id, video_id, status, screenshot_file_id FROM orders WHERE id = ?",
            (order_id,)
        )
        return await cur.fetchone()


async def approve_order(order_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE orders SET status = 'approved' WHERE id = ?", (order_id,))
        await db.commit()


async def reject_order(order_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE orders SET status = 'rejected' WHERE id = ?", (order_id,))
        await db.commit()


async def user_owns_video(user_id, video_id):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT 1 FROM orders WHERE user_id = ? AND video_id = ? AND status = 'approved'",
            (user_id, video_id)
        )
        return await cur.fetchone() is not None


async def pending_orders():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, user_id, video_id FROM orders WHERE status = 'pending_verification'"
        )
        return await cur.fetchall()


async def all_users():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id FROM users")
        return [r[0] for r in await cur.fetchall()]


async def stats():
    async with aiosqlite.connect(DB_PATH) as db:
        u = (await (await db.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
        v = (await (await db.execute("SELECT COUNT(*) FROM videos")).fetchone())[0]
        p = (await (await db.execute("SELECT COUNT(*) FROM orders WHERE status='pending_verification'")).fetchone())[0]
        a = (await (await db.execute("SELECT COUNT(*) FROM orders WHERE status='approved'")).fetchone())[0]
        return {"users": u, "videos": v, "pending": p, "approved": a}