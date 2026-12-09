import asyncpg
import logging
from config import DATABASE_URL
from datetime import datetime, timedelta
import pytz

_pool = None

async def init_db():
    global _pool
    logging.info("⏳ Connecting to Database...")
    try:
        # 🔥 Supabase Session Pooler ke liye ssl aur statement_cache_size zaroori hai
        _pool = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=10,
            ssl="require",
            statement_cache_size=0 
        )
        logging.info("✅ Database Connected Successfully!")
        
        # Tables create karo agar nahi hain toh
        async with _pool.acquire() as conn:
            # Users Table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    id BIGINT PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    is_banned INTEGER DEFAULT 0,
                    report_count INTEGER DEFAULT 0,
                    joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            # Videos Table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS videos (
                    id SERIAL PRIMARY KEY,
                    title TEXT,
                    price INTEGER,
                    duration TEXT,
                    description TEXT,
                    main_type TEXT,
                    main_content TEXT,
                    demos TEXT
                );
            """)
            
            # Orders Table (created_at column ke saath)
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS orders (
                    id SERIAL PRIMARY KEY,
                    user_id BIGINT,
                    video_id INTEGER,
                    price INTEGER,
                    status TEXT,
                    screenshot_file_id TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            
            # Settings Table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
            """)
            
            # Admins Table
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS admins (
                    user_id BIGINT PRIMARY KEY
                );
            """)
            
    except Exception as e:
        logging.error(f"❌ Database Connection Failed: {e}")
        raise e

# ==================== USERS ====================
async def add_user(uid, username, first_name):
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO users (id, username, first_name) VALUES ($1, $2, $3)
            ON CONFLICT (id) DO UPDATE SET username = $2, first_name = $3
        """, uid, username, first_name)

async def get_user(uid):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM users WHERE id = $1", uid)
        return tuple(row.values()) if row else None

async def is_banned(uid):
    async with _pool.acquire() as conn:
        res = await conn.fetchval("SELECT is_banned FROM users WHERE id = $1", uid)
        return res == 1 if res is not None else False

async def ban_user(uid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE users SET is_banned = 1 WHERE id = $1", uid)

async def unban_user(uid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE users SET is_banned = 0, report_count = 0 WHERE id = $1", uid)

async def increment_report_count(uid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE users SET report_count = report_count + 1 WHERE id = $1", uid)
        return await conn.fetchval("SELECT report_count FROM users WHERE id = $1", uid)

async def find_user_by_username(username):
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM users WHERE username ILIKE $1", f"%{username.replace('@', '')}%")
        return [tuple(r.values()) for r in rows]

async def all_users():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT id FROM users")
        return [r['id'] for r in rows]

async def delete_bulk_users(uids):
    if not uids: return
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM users WHERE id = ANY($1::bigint[])", uids)

async def user_stats(uid):
    async with _pool.acquire() as conn:
        spent = await conn.fetchval("SELECT COALESCE(SUM(price), 0) FROM orders WHERE user_id = $1 AND status = 'approved'", uid)
        total = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE user_id = $1", uid)
        approved = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status = 'approved'", uid)
        pending = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status = 'pending_verification'", uid)
        cancelled = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE user_id = $1 AND status IN ('cancelled', 'rejected')", uid)
        return {"spent": spent, "total": total, "approved": approved, "pending": pending, "cancelled": cancelled}

# ==================== VIDEOS (PRODUCTS) ====================
async def add_video(title, price, main_content, duration="", description="", main_type="video", demos=None):
    import json
    demos_str = json.dumps(demos) if demos else "[]"
    async with _pool.acquire() as conn:
        vid = await conn.fetchval("""
            INSERT INTO videos (title, price, duration, description, main_type, main_content, demos) 
            VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id
        """, title, price, duration, description, main_type, main_content, demos_str)
        return vid

async def get_videos():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT id, title, price, duration, description FROM videos ORDER BY id ASC")
        return [tuple(r.values()) for r in rows]

async def get_video(vid):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM videos WHERE id = $1", vid)
        return tuple(row.values()) if row else None

async def delete_video(vid):
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM videos WHERE id = $1", vid)

async def update_video_field(vid, field, value):
    allowed_fields = ["title", "price", "duration", "description", "main_type", "main_content", "demos"]
    if field not in allowed_fields:
        return
    async with _pool.acquire() as conn:
        query = f"UPDATE videos SET {field} = $1 WHERE id = $2"
        await conn.execute(query, value, vid)

# ==================== ORDERS ====================
async def create_order(uid, vid, price):
    async with _pool.acquire() as conn:
        oid = await conn.fetchval("""
            INSERT INTO orders (user_id, video_id, price, status) 
            VALUES ($1, $2, $3, 'awaiting_screenshot') RETURNING id
        """, uid, vid, price)
        return oid

async def get_order(oid):
    async with _pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
        if row:
            return (row['id'], row['user_id'], row['video_id'], row['status'], row['screenshot_file_id'])
        return None

async def attach_screenshot(oid, file_id):
    async with _pool.acquire() as conn:
        await conn.execute("""
            UPDATE orders SET screenshot_file_id = $1, status = 'pending_verification' 
            WHERE id = $2
        """, file_id, oid)

async def approve_order(oid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'approved' WHERE id = $1", oid)

async def reject_order(oid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'rejected' WHERE id = $1", oid)

async def cancel_order(oid):
    async with _pool.acquire() as conn:
        await conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = $1", oid)

async def user_owns_video(uid, vid):
    async with _pool.acquire() as conn:
        res = await conn.fetchval("""
            SELECT COUNT(*) FROM orders WHERE user_id = $1 AND video_id = $2 AND status = 'approved'
        """, uid, vid)
        return res > 0

async def user_orders(uid):
    async with _pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, video_id, price, status, created_at FROM orders 
            WHERE user_id = $1 ORDER BY id DESC
        """, uid)
        return [(r['id'], r['video_id'], r['price'], r['status'], r['created_at']) for r in rows]

# 🔥 Earnings Stats (100% Accurate India Time)
async def get_earnings_stats():
    ist = pytz.timezone('Asia/Kolkata')
    now_ist = datetime.now(ist)
    
    today_date = now_ist.date()
    week_date = (now_ist - timedelta(days=7)).date()
    month_date = (now_ist - timedelta(days=30)).date()

    async with _pool.acquire() as conn:
        orders = await conn.fetch("SELECT price, created_at FROM orders WHERE status = 'approved'")
        
        today_earning = 0
        week_earning = 0
        month_earning = 0
        total_earning = 0

        for order in orders:
            price = order['price']
            created_at = order['created_at']
            
            if created_at:
                # UTC se IST me convert karo
                order_date_ist = created_at.replace(tzinfo=pytz.utc).astimezone(ist).date()
                
                total_earning += price
                if order_date_ist == today_date:
                    today_earning += price
                if order_date_ist >= week_date:
                    week_earning += price
                if order_date_ist >= month_date:
                    month_earning += price

        return {
            "today": today_earning,
            "week": week_earning,
            "month": month_earning,
            "total": total_earning
        }

# ==================== SETTINGS ====================
async def get_all_settings():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT key, value FROM settings")
        return {r['key']: r['value'] for r in rows}

async def set_setting(key, value):
    async with _pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO settings (key, value) VALUES ($1, $2)
            ON CONFLICT (key) DO UPDATE SET value = $2
        """, key, value)

# ==================== ADMINS ====================
async def get_all_admins():
    async with _pool.acquire() as conn:
        rows = await conn.fetch("SELECT user_id FROM admins")
        return [r['user_id'] for r in rows]

async def add_admin(uid):
    async with _pool.acquire() as conn:
        await conn.execute("INSERT INTO admins (user_id) VALUES ($1) ON CONFLICT DO NOTHING", uid)

async def remove_admin(uid):
    async with _pool.acquire() as conn:
        await conn.execute("DELETE FROM admins WHERE user_id = $1", uid)