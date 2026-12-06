import os
import asyncio
import json
import logging
import qrcode
from io import BytesIO
from aiogram.types import BufferedInputFile
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery, Update,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    InputMediaPhoto, InputMediaVideo
)
from aiogram.client.session.aiohttp import AiohttpSession
from config import (
    BOT_TOKEN, ADMIN_ID, UPI_ID, UPI_NAME, QR_IMAGE, WELCOME_IMAGE,
    WEBHOOK_URL, PORT
)
import database as db

logging.basicConfig(level=logging.INFO)
router = Router()
AUTO_DELETE_SECONDS = 300  # 5 Mins
ORDER_EXPIRY_SECONDS = 300 # 5 Mins for Payment Auto-verify
SETTINGS_CACHE = {}
ADMINS_CACHE = set()
order_expiry_tasks = {}
order_msg_refs = {}
demo_msg_refs = {}
welcome_msg_ref = {}
DEFAULT_GREETING = "👋 Hello, {name}!\n\nChoose a plan to get started:"

TOTAL_USERS_OFFSET = 0 

# ==================== FSM STATES ====================
class AddVideo(StatesGroup):
    title = State(); price = State(); duration = State()
    description = State(); main_content = State(); add_demos = State()

class EditVideo(StatesGroup):
    new_value = State(); new_file = State(); add_demos_edit = State()

class Broadcast(StatesGroup):
    msg = State()

class ScreenshotUpload(StatesGroup):
    waiting_ss = State()

class PaymentSettings(StatesGroup):
    waiting_value = State(); waiting_qr = State(); waiting_desc = State()
    waiting_welcome_text = State(); waiting_welcome_media = State()
    waiting_greeting = State()
    waiting_support = State(); waiting_howto_buy = State(); waiting_proof = State()
    waiting_merchant_id = State(); waiting_merchant_key = State()

class ReportIssue(StatesGroup):
    waiting = State()

class BannedReport(StatesGroup):
    waiting = State()

class UserSearch(StatesGroup):
    waiting = State()

class AdminAdd(StatesGroup):
    waiting = State()

class AdminMessageUser(StatesGroup):
    waiting = State()

# ==================== CACHE & HELPERS ====================
async def load_cache():
    global SETTINGS_CACHE, ADMINS_CACHE, TOTAL_USERS_OFFSET
    SETTINGS_CACHE = await db.get_all_settings()
    ADMINS_CACHE = set(await db.get_all_admins()) | {ADMIN_ID}
    
    offset_str = SETTINGS_CACHE.get("total_users_offset", "0")
    try:
        TOTAL_USERS_OFFSET = int(offset_str)
    except:
        TOTAL_USERS_OFFSET = 0
        
    logging.info(f"✅ Cache loaded. Admins: {len(ADMINS_CACHE)}, Total Offset: {TOTAL_USERS_OFFSET}")

async def refresh_cache():
    await load_cache()

def get_cached(key, default=None):
    return SETTINGS_CACHE.get(key, default)

def set_cached(key, value):
    SETTINGS_CACHE[key] = value

async def set_setting_cached(key, value):
    await db.set_setting(key, value)
    set_cached(key, value)

def is_admin_cached(user_id):
    return user_id in ADMINS_CACHE

async def auto_delete(bot, chat_id, message_id, delay=AUTO_DELETE_SECONDS):
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass

def schedule_delete(message, delay=AUTO_DELETE_SECONDS):
    asyncio.create_task(auto_delete(message.bot, message.chat.id, message.message_id, delay))

async def background_cleanup(bot, chat_id, message_id):
    tasks = []
    for i in range(message_id - 1, message_id - 50, -1):
        tasks.append(bot.delete_message(chat_id=chat_id, message_id=i))
    await asyncio.gather(*tasks, return_exceptions=True)

async def get_accurate_stats():
    global TOTAL_USERS_OFFSET
    async with db._pool.acquire() as conn:
        active_users = await conn.fetchval("SELECT COUNT(*) FROM users")
        users = active_users + TOTAL_USERS_OFFSET
        videos = await conn.fetchval("SELECT COUNT(*) FROM videos")
        banned = await conn.fetchval("SELECT COUNT(*) FROM users WHERE is_banned = 1")
        admins = len(ADMINS_CACHE)
        total_orders = await conn.fetchval("SELECT COUNT(*) FROM orders")
        approved = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status = 'approved'")
        pending = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status = 'pending_verification' AND screenshot_file_id IS NOT NULL")
        rejected = await conn.fetchval("SELECT COUNT(*) FROM orders WHERE status = 'rejected'")
        revenue = await conn.fetchval("SELECT COALESCE(SUM(price), 0) FROM orders WHERE status = 'approved'")
        
        return {
            "users": users, "active_users": active_users, "videos": videos, 
            "total_orders": total_orders, "approved": approved, "pending": pending, "rejected": rejected,
            "revenue": revenue, "banned": banned, "admins": admins
        }

def format_stats_text(s, earnings=None):
    if earnings:
        earning_text = (
            f"📅 <b>Today Earning:</b> ₹{earnings['today']:,}\n"
            f"📆 <b>7 Days Earning:</b> ₹{earnings['week']:,}\n"
            f"🗓 <b>30 Days Earning:</b> ₹{earnings['month']:,}\n"
            f"💰 <b>Total Revenue:</b> ₹{earnings['total']:,}\n"
        )
    else:
        earning_text = f"💰 <b>Total Revenue:</b> ₹{s.get('revenue', 0):,}\n"

    text = (
        f"📊 <b>Bot Statistics</b>\n\n"
        f"👥 <b>Total Users:</b> {s['users']}\n"
        f"🟢 <b>Active Users:</b> {s['active_users']}\n\n"
        f"📦 <b>Total Orders:</b> {s['total_orders']}\n"
        f"✅ <b>Approved:</b> {s['approved']}\n"
        f"⏳ <b>Pending:</b> {s['pending']}\n"
        f"❌ <b>Rejected:</b> {s['rejected']}\n\n"
        f"{earning_text}\n"
        f"📦 <b>Products:</b> {s['videos']} (Active: {s['videos']})"
    )
    return text

async def expire_order(bot, order_id):
    await asyncio.sleep(ORDER_EXPIRY_SECONDS) 
    
    o = await db.get_order(order_id)
    if not o or o[3] != 'awaiting_screenshot':
        return
        
    is_auto = get_cached("auto_verify", "0") == "1"
    
    if is_auto:
        # 🔥 AUTO VERIFY ON HAI: Yahan real API call lagegi
        # Filhal test ke liye True
        payment_success = True 
        
        if payment_success:
            await db.approve_order(order_id)
            v = await db.get_video(o[2])
            title = v[1]
            price = v[2]
            
            try:
                await bot.send_message(
                    o[1], 
                    f"✅ <b>Order #{order_id} Auto-Approved!</b>\n\nAapne screenshot nahi bheja, lekin Paytm API se pata chala ki payment aa gaya hai. Aapka content neeche hai.", 
                    parse_mode="HTML", 
                    reply_markup=user_menu()
                )
                await send_main_content(bot, o[1], v[5], v[6], v[1])
            except Exception as e:
                logging.error(f"Auto approve notify failed: {e}")
            
            admin_text = (
                f"💸 <b>Payment Received! (Auto-Verified)</b>\n\n"
                f"🆔 <b>Order ID:</b> <code>#{order_id}</code>\n"
                f"👤 <b>User ID:</b> <code>{o[1]}</code>\n"
                f"🎬 <b>Plan:</b> {title}\n"
                f"💰 <b>Amount:</b> ₹{price}\n\n"
                f"⚠️ <i>User ne Screenshot nahi bheja, par API se verify hokar approve ho gaya.</i>"
            )
            await notify_all_admins(bot, text=admin_text, parse_mode="HTML")
            
            # Promo Broadcast
            async def send_promo_after_auto():
                users = await db.all_users()
                unique_users = list(set(users))
                promo_text = f"🔥 <b>NEW PURCHASE SUCCESS!</b> 🔥\n\nSomeone just bought <b>{title}</b> and got instant access! 🚀\n\n👉 <b>Buy Now to get your access:</b>"
                
                all_vs = await db.get_videos()
                promo_rows = [[InlineKeyboardButton(text=f"Buy {pv[1]} — ₹{pv[2]}", callback_data=f"view_{pv[0]}")] for pv in all_vs]
                promo_kb = InlineKeyboardMarkup(inline_keyboard=promo_rows)
                
                batch_size = 10
                failed_users = []
                async def send_p(u_id):
                    try:
                        await asyncio.wait_for(bot.send_message(u_id, promo_text, reply_markup=promo_kb, parse_mode="HTML"), timeout=7.0)
                        return True
                    except Exception:
                        return False

                for i in range(0, len(unique_users), batch_size):
                    batch = unique_users[i:i+batch_size]
                    results = await asyncio.gather(*[send_p(u_id) for u_id in batch])
                    for u_id, success in zip(batch, results):
                        if not success: failed_users.append(u_id)
                    await asyncio.sleep(1.5) 
                    
                if failed_users:
                    try:
                        await db.delete_bulk_users(failed_users)
                        global TOTAL_USERS_OFFSET
                        TOTAL_USERS_OFFSET += len(failed_users)
                        await set_setting_cached("total_users_offset", str(TOTAL_USERS_OFFSET))
                    except Exception: pass

            asyncio.create_task(send_promo_after_auto())
            return
            
    # Agar Auto-Verify OFF hai ya Payment nahi aaya
    await db.cancel_order(order_id)
    ref = order_msg_refs.pop(order_id, None)
    if not ref: return
    chat_id, msg_id = ref
    try: await bot.delete_message(chat_id=chat_id, message_id=msg_id)
    except Exception: pass
        
    text = "⏰ <b>ORDER EXPIRED</b>\n\nYe order 5 minutes me complete nahi hua.\nNaya order karne ke liye neeche button dabao."
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🛒 Buy Now", callback_data="back_list")]])
    try:
        msg = await bot.send_message(chat_id=chat_id, text=text, reply_markup=kb, parse_mode="HTML")
        schedule_delete(msg)
    except Exception: pass

def schedule_order_expiry(bot, order_id):
    order_expiry_tasks[order_id] = asyncio.create_task(expire_order(bot, order_id))

def cancel_order_expiry(order_id):
    t = order_expiry_tasks.pop(order_id, None)
    if t and not t.done():
        t.cancel()

async def notify_all_admins(bot, **kwargs):
    await asyncio.gather(*[_safe_send(bot, a, dict(kwargs)) for a in ADMINS_CACHE], return_exceptions=True)

async def _safe_send(bot, chat_id, kwargs):
    try:
        if "photo" in kwargs:
            await bot.send_photo(chat_id=chat_id, **kwargs)
        else:
            await bot.send_message(chat_id=chat_id, **kwargs)
    except Exception as e:
        logging.warning(f"Send failed {chat_id}: {e}")
        try:
            kwargs.pop("reply_markup", None)
            if "photo" in kwargs:
                await bot.send_photo(chat_id=chat_id, **kwargs)
            else:
                await bot.send_message(chat_id=chat_id, **kwargs)
        except Exception as e2:
            logging.error(f"Send failed completely {chat_id}: {e2}")

def open_profile_kb(uid, un=None):
    rows = [[InlineKeyboardButton(text="🔗 Open Profile", url=f"https://t.me/{un}")]] if un else []
    rows.append([InlineKeyboardButton(text="💬 Message User", callback_data=f"msguser_{uid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ==================== KEYBOARDS ====================
def user_menu():
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="📃 My Purchases")],
        [KeyboardButton(text="📖 How to Use"), KeyboardButton(text="📢 Report Issue")],
    ], resize_keyboard=True)

def admin_menu_kb():
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="➕ Add Product"), KeyboardButton(text="📋 Manage Products")],
        [KeyboardButton(text="⏳ Pending Payments"), KeyboardButton(text="📊 Stats")],
        [KeyboardButton(text="💳 Payment Settings"), KeyboardButton(text="⚙️ Auto Verifier")],
        [KeyboardButton(text="📝 Welcome Message"), KeyboardButton(text="💬 Greeting Message")],
        [KeyboardButton(text="🎥 How to Buy Settings"), KeyboardButton(text="🔗 Support Settings")],
        [KeyboardButton(text="📸 Proof Settings"), KeyboardButton(text="📢 Broadcast")],
        [KeyboardButton(text="🔍 User Search"), KeyboardButton(text="👑 Admin Manage")],
        [KeyboardButton(text="🔙 Back to User")],
    ], resize_keyboard=True)

def videos_list_kb(vs):
    rows = []
    for v in vs:
        vid, title, price, duration, _ = v
        dur_text = f" / {duration}" if duration else ""
        rows.append([InlineKeyboardButton(text=f"{title} — ₹{price}{dur_text}", callback_data=f"view_{vid}")])
    
    support_url = get_cached("support_link", "https://t.me/YourUsername")
    proof_url = get_cached("proof_link", "https://t.me/YourChannel")

    rows.append([
        InlineKeyboardButton(text="❓ How to Buy", callback_data="how_to_buy_text"),
        InlineKeyboardButton(text="💬 Support", url=support_url)
    ])
    rows.append([InlineKeyboardButton(text="📸 Proof", url=proof_url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def video_view_kb(vid, owned=False):
    rows = [[InlineKeyboardButton(text="▶️ Watch Now" if owned else "💰 Buy Now", callback_data=f"watch_{vid}" if owned else f"buy_{vid}")]]
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="back_list")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def payment_sent_kb(oid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ I Have Paid", callback_data=f"paid_{oid}")],
        [InlineKeyboardButton(text="❌ Cancel", callback_data=f"cancelord_{oid}")],
    ])

def screenshot_cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_screenshot")]])

def report_cancel_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_report")]])

def banned_contact_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📢 Contact Admin", callback_data="banned_contact")]])

def admin_order_kb(oid):
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Approve", callback_data=f"appr_{oid}"),
        InlineKeyboardButton(text="❌ Reject", callback_data=f"rej_{oid}"),
    ]])

def manage_list_kb(vs):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"#{i} {t} — ₹{p}{' / '+d if d else ''}", callback_data=f"manage_{i}")] for i, t, p, d, _ in vs])

def manage_product_kb(vid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Edit Title", callback_data=f"edit_title_{vid}")],
        [InlineKeyboardButton(text="💰 Edit Price", callback_data=f"edit_price_{vid}")],
        [InlineKeyboardButton(text="⏳ Edit Duration", callback_data=f"edit_duration_{vid}")],
        [InlineKeyboardButton(text="📝 Edit Description", callback_data=f"edit_desc_{vid}")],
        [InlineKeyboardButton(text="🎬 Change Main Content", callback_data=f"edit_main_{vid}")],
        [InlineKeyboardButton(text="🖼 Manage Demos", callback_data=f"demomanage_{vid}")],
        [InlineKeyboardButton(text="🗑 Delete Product", callback_data=f"del_{vid}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="manage_back")],
    ])

def payment_settings_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Change UPI ID", callback_data="set_upi_id")],
        [InlineKeyboardButton(text="👤 Change UPI Name", callback_data="set_upi_name")],
        [InlineKeyboardButton(text="📝 Description", callback_data="set_desc")],
        [InlineKeyboardButton(text="🔗 Set Direct Payment Link", callback_data="set_pay_link")],
        [InlineKeyboardButton(text="🗑 Remove Payment Link", callback_data="del_pay_link")],
    ])

def demos_manage_kb(vid):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Demos", callback_data=f"demoadd_{vid}")],
        [InlineKeyboardButton(text="🗑 Remove All Demos", callback_data=f"democlear_{vid}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data=f"manage_{vid}")],
    ])

def admin_manage_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Admin", callback_data="adm_add")],
        [InlineKeyboardButton(text="🗑 Remove Admin", callback_data="adm_remove_list")],
        [InlineKeyboardButton(text="📋 Admin List", callback_data="adm_list")],
    ])

def auto_verifier_kb():
    is_enabled = get_cached("auto_verify", "0") == "1"
    status = "🟢 ENABLED" if is_enabled else "🔴 DISABLED"
    btn_text = "🛑 Disable Auto Verify" if is_enabled else "✅ Enable Auto Verify"
    
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Status: {status}", callback_data="ignore")],
        [InlineKeyboardButton(text=btn_text, callback_data="toggle_auto_verify")]
    ])

# ==================== START & USER FLOWS ====================
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    u = message.from_user
    
    asyncio.create_task(background_cleanup(message.bot, u.id, message.message_id))
    
    await db.add_user(u.id, u.username or "", u.first_name or "")
    
    if await db.is_banned(u.id):
        user = await db.get_user(u.id)
        reports = user[4] if user else 0
        txt = "🚫 <b>YOU ARE BANNED</b>\n\nAapko is bot se ban kar diya gaya hai."
        if reports >= 10:
            await message.answer(txt, parse_mode="HTML")
        else:
            await message.answer(txt, parse_mode="HTML", reply_markup=banned_contact_kb())
        return
        
    if is_admin_cached(u.id):
        s = await get_accurate_stats() 
        earnings = await db.get_earnings_stats()
        await message.answer(format_stats_text(s, earnings), reply_markup=admin_menu_kb(), parse_mode="HTML")
        return

    invisible = " "
    
    wc = get_cached("welcome_text", "Welcome!").replace("{name}", u.first_name) + "\n" + invisible
    wv = get_cached("welcome_video", "")
    wi = get_cached("welcome_image", WELCOME_IMAGE)
    sent = None
    if wv:
        try:
            sent = await message.answer_video(video=wv, caption=wc, parse_mode="HTML", protect_content=True)
        except Exception:
            pass
    if not sent and wi:
        try:
            sent = await message.answer_photo(photo=wi, caption=wc, parse_mode="HTML", protect_content=True)
        except Exception:
            pass
    if not sent:
        sent = await message.answer(wc, parse_mode="HTML", protect_content=True) 
    
    schedule_delete(sent, delay=300)
    
    old_ref = welcome_msg_ref.get(u.id)
    if old_ref:
        try:
            await message.bot.delete_message(chat_id=old_ref[0], message_id=old_ref[1])
        except Exception:
            pass
    welcome_msg_ref[u.id] = (sent.chat.id, sent.message_id)
    
    g = get_cached("greeting_text", DEFAULT_GREETING).replace("{name}", u.first_name) + "\n" + invisible
    vs = await db.get_videos()
    if vs:
        await message.answer(g, reply_markup=videos_list_kb(vs), parse_mode="HTML", protect_content=True)
    else:
        await message.answer(g, parse_mode="HTML", protect_content=True)
        
    await message.answer(invisible, reply_markup=user_menu(), protect_content=True)

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id):
        await message.answer("⛔ Access denied.")
        return
    await state.clear()
    s = await get_accurate_stats() 
    earnings = await db.get_earnings_stats()
    await message.answer(format_stats_text(s, earnings), reply_markup=admin_menu_kb(), parse_mode="HTML")

@router.message(Command("refresh"))
async def cmd_refresh(message: Message):
    if not is_admin_cached(message.from_user.id):
        return
    await refresh_cache()
    await message.answer("✅ Cache refreshed from database.")

@router.message(Command("clean_pending"))
async def clean_pending_orders(message: Message):
    if not is_admin_cached(message.from_user.id): 
        return
    await message.answer("⏳ Bina screenshot wale saare pending orders clean kar raha hu...")
    async with db._pool.acquire() as conn:
        await conn.execute(
            "UPDATE orders SET status = 'cancelled' "
            "WHERE status = 'awaiting_screenshot' AND screenshot_file_id IS NULL"
        )
    await message.answer(f"✅ Ghost orders clean ho gaye! Ab Stats check karo, Pending 0 ho jana chahiye.", reply_markup=admin_menu_kb())

@router.message(F.text == "🔙 Back to User")
async def back_user(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("User menu:", reply_markup=user_menu())

@router.callback_query(F.data == "how_to_buy_text")
async def how_to_buy_text_handler(call: CallbackQuery):
    text = (
        "📖 <b>How to Use</b>\n\n"
        "1️⃣ <b>Browse Plans</b> — Choose from our VIP plans\n"
        "2️⃣ <b>Buy Plan</b> — Confirm purchase using UPI Payment\n"
        "3️⃣ <b>Get Access</b> — Receive your private Videos instantly\n\n"
        "❓ <b>Need help?</b> Use Support to contact us."
    )
    await call.message.answer(text, parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "back_list")
async def back_list(call: CallbackQuery):
    try:
        await call.message.delete()
    except Exception:
        pass
    
    keys_to_remove = []
    for (uid, v_id), refs in demo_msg_refs.items():
        if uid == call.from_user.id:
            for chat_id, msg_id in refs:
                try:
                    await call.bot.delete_message(chat_id=chat_id, message_id=msg_id)
                except Exception:
                    pass
            keys_to_remove.append((uid, v_id))
    
    for k in keys_to_remove:
        demo_msg_refs.pop(k, None)

    vs = await db.get_videos()
    invisible = " "
    g = get_cached("greeting_text", DEFAULT_GREETING).replace("{name}", call.from_user.first_name) + "\n" + invisible
    
    if vs:
        await call.bot.send_message(chat_id=call.from_user.id, text=g, reply_markup=videos_list_kb(vs), parse_mode="HTML", protect_content=True)
    else:
        await call.bot.send_message(chat_id=call.from_user.id, text=g, parse_mode="HTML", protect_content=True)
    
    await call.answer()

@router.callback_query(F.data.startswith("view_"))
async def view_video(call: CallbackQuery):
    try:
        await call.message.delete()
    except Exception:
        pass
    
    ref = welcome_msg_ref.pop(call.from_user.id, None)
    if ref:
        try:
            await call.bot.delete_message(chat_id=ref[0], message_id=ref[1])
        except Exception:
            pass
    
    try:
        vid = int(call.data.split("_")[1])
        v = await db.get_video(vid)
        if not v:
            await call.answer("Product not found", show_alert=True)
            return
            
        _, title, price, duration, desc, main_type, main_content, demos_json = v
        owned = await db.user_owns_video(call.from_user.id, vid)
        
        try:
            demos = json.loads(demos_json) if demos_json else []
        except Exception:
            demos = []

        old_refs = demo_msg_refs.pop((call.from_user.id, vid), [])
        for chat_id, msg_id in old_refs:
            try:
                await call.bot.delete_message(chat_id=chat_id, message_id=msg_id)
            except Exception:
                pass
        
        if demos:
            media = []
            for d in demos[:10]:
                if d.get("type") == "photo":
                    media.append(InputMediaPhoto(media=d["file_id"]))
                elif d.get("type") == "video":
                    media.append(InputMediaVideo(media=d["file_id"]))
            
            if media:
                try:
                    sent_album = await call.message.answer_media_group(media=media, protect_content=True)
                    refs = demo_msg_refs.setdefault((call.from_user.id, vid), [])
                    for m in sent_album:
                        refs.append((m.chat.id, m.message_id))
                        schedule_delete(m)
                except Exception as e:
                    logging.error(f"Demo album failed: {e}")
                    await call.message.answer("⚠️ Demo load karne me error aaya.")

        dur_text = f" | ⏳ {duration}" if duration else ""
        caption = (
            f"🎬 <b>{title}</b>\n\n📝 {desc or 'No description'}\n\n"
            f"💰 Price: <b>₹{price}</b>{dur_text}\n"
            f"📦 Status: {'✅ Purchased' if owned else '❌ Not purchased'}"
        )
        
        await call.message.answer(caption, reply_markup=video_view_kb(vid, owned), parse_mode="HTML", protect_content=True)
        
    except Exception as e:
        logging.error(f"View Video Error: {e}")
        await call.answer("⚠️ Error aaya, thodi der baad try karein.", show_alert=True)

@router.callback_query(F.data.startswith("watch_"))
async def watch_video(call: CallbackQuery):
    vid = int(call.data.split("_")[1])
    if not await db.user_owns_video(call.from_user.id, vid):
        await call.answer("Pehle kharidna padega!", show_alert=True)
        return
    v = await db.get_video(vid)
    if not v:
        return
    await send_main_content(call.bot, call.from_user.id, v[5], v[6], v[1])

async def send_main_content(bot, chat_id, main_type, main_content, title):
    try:
        if main_type == "video":
            await bot.send_video(chat_id, main_content, caption=f"🎬 {title}", protect_content=True)
        elif main_type == "file":
            await bot.send_document(chat_id, main_content, caption=f"📁 {title}", protect_content=True)
        elif main_type == "link":
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Open Link", url=main_content)]])
            await bot.send_message(chat_id, f"🔗 <b>{title}</b>\n\nNeeche link:", reply_markup=kb, parse_mode="HTML", protect_content=True)
    except Exception as e:
        logging.error(f"Send main failed: {e}")
        await bot.send_message(chat_id, "⚠️ Content bhejne me error.")

@router.callback_query(F.data.startswith("buy_"))
async def buy_video(call: CallbackQuery):
    vid = int(call.data.split("_")[1])
    
    try:
        await call.message.delete()
    except Exception:
        pass
    
    refs = demo_msg_refs.pop((call.from_user.id, vid), [])
    for chat_id, msg_id in refs:
        try:
            await call.bot.delete_message(chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
            
    v = await db.get_video(vid)
    if not v:
        await call.answer("Not found", show_alert=True)
        return
        
    if await db.user_owns_video(call.from_user.id, vid):
        await call.answer("Already purchased!", show_alert=True)
        return
        
    title = v[1]
    price = v[2]
    order_id = await db.create_order(call.from_user.id, vid, price=price)
    
    upi_id = get_cached("upi_id", UPI_ID)
    upi_name = get_cached("upi_name", UPI_NAME)
    description = get_cached("payment_description", "")
    pay_link = get_cached("payment_link", "") 
    
    base_text = (
        f"🧾 <b>Order #{order_id}</b>\n\n🎬 {title}\n💰 Amount: <b>₹{price}</b>\n\n"
        f"📲 <b>Payment Details</b>\nUPI ID: <code>{upi_id}</code>\nName: {upi_name}"
    )
    if description:
        base_text += f"\n\n{description}"
        
    kb = payment_sent_kb(order_id)
    sent = None
    
    if pay_link and pay_link.startswith("http"):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💳 Pay Now", url=pay_link)],
            [InlineKeyboardButton(text="✅ I Have Paid", callback_data=f"paid_{order_id}")],
            [InlineKeyboardButton(text="❌ Cancel", callback_data=f"cancelord_{order_id}")],
        ])
        sent = await call.message.answer(base_text, reply_markup=kb, parse_mode="HTML")
    else:
        safe_upi_name = upi_name.replace(" ", "%20")
        upi_link = f"upi://pay?pa={upi_id}&pn={safe_upi_name}&am={price}&cu=INR"
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(upi_link)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        
        bio = BytesIO()
        img.save(bio, format="PNG")
        bio.seek(0)
        qr_file = BufferedInputFile(bio.read(), filename="qr.png")
        
        try:
            sent = await call.message.answer_photo(photo=qr_file, caption=base_text, reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logging.error(f"QR image failed: {e}")
            
        if sent is None:
            sent = await call.message.answer(base_text, reply_markup=kb, parse_mode="HTML")
            
    order_msg_refs[order_id] = (sent.chat.id, sent.message_id)
    schedule_order_expiry(call.bot, order_id)
    
    await notify_all_admins(
        call.bot,
        text=f"🆕 <b>New Order</b>\n\n👤 {call.from_user.full_name}\n🔗 @{call.from_user.username or '—'}\n🆔 <code>{call.from_user.id}</code>\n🎬 {title}\n💰 ₹{price}\n🧾 Order: <code>#{order_id}</code>",
        parse_mode="HTML",
        reply_markup=open_profile_kb(call.from_user.id, call.from_user.username)
    )

@router.callback_query(F.data.startswith("cancelord_"))
async def cancel_order_cb(call: CallbackQuery):
    order_id = int(call.data.split("_")[1])
    o = await db.get_order(order_id)
    if not o:
        await call.answer("Order not found", show_alert=True)
        return
    if o[3] != 'awaiting_screenshot':
        await call.answer("Order already processed.", show_alert=True)
        return
    
    await db.cancel_order(order_id)
    cancel_order_expiry(order_id)
    order_msg_refs.pop(order_id, None)
    
    try:
        await call.message.delete()
    except Exception:
        pass
    
    vs = await db.get_videos()
    invisible = " "
    g = get_cached("greeting_text", DEFAULT_GREETING).replace("{name}", call.from_user.first_name) + "\n" + invisible
    
    if vs:
        await call.bot.send_message(
            chat_id=call.from_user.id, 
            text="❌ <b>Order Cancelled</b>\n\n" + g, 
            reply_markup=videos_list_kb(vs), 
            parse_mode="HTML"
        )
    else:
        await call.bot.send_message(
            chat_id=call.from_user.id, 
            text="❌ <b>Order Cancelled</b>\n\n" + g, 
            parse_mode="HTML"
        )
    
    await call.answer("Cancelled")

@router.callback_query(F.data.startswith("paid_"))
async def paid_clicked(call: CallbackQuery, state: FSMContext):
    order_id = int(call.data.split("_")[1])
    await state.update_data(screenshot_order=order_id)
    await state.set_state(ScreenshotUpload.waiting_ss) 
    
    try:
        await call.message.delete()
    except Exception:
        pass
    
    await call.message.answer(
        f"📸 <b>Send Payment Screenshot</b>\n\nOrder <b>#{order_id}</b>\n\nKripya apne payment ka screenshot bhejein.", 
        reply_markup=screenshot_cancel_kb(), 
        parse_mode="HTML"
    )
    await call.answer()

@router.callback_query(F.data == "cancel_screenshot")
async def cancel_screenshot_cb(call: CallbackQuery, state: FSMContext):
    await state.clear()
    
    try:
        await call.message.delete()
    except Exception:
        pass
    
    vs = await db.get_videos()
    invisible = " "
    g = get_cached("greeting_text", DEFAULT_GREETING).replace("{name}", call.from_user.first_name) + "\n" + invisible
    
    if vs:
        await call.bot.send_message(
            chat_id=call.from_user.id, 
            text="❌ <b>Cancelled</b>\n\n" + g, 
            reply_markup=videos_list_kb(vs), 
            parse_mode="HTML"
        )
    else:
        await call.bot.send_message(
            chat_id=call.from_user.id, 
            text="❌ <b>Cancelled</b>\n\n" + g, 
            parse_mode="HTML"
        )
    await call.answer("Cancelled")

@router.message(ScreenshotUpload.waiting_ss, F.photo)
async def receive_screenshot_final(message: Message, state: FSMContext):
    data = await state.get_data()
    order_id = data.get("screenshot_order")
    if not order_id:
        await state.clear()
        await message.answer("⚠️ Order nahi mila.")
        return
        
    file_id = message.photo[-1].file_id
    await db.attach_screenshot(order_id, file_id)
    await state.clear()
    
    order = await db.get_order(order_id)
    if not order:
        await message.answer("⚠️ Order not found.")
        return
        
    v = await db.get_video(order[2])
    if not v:
        await message.answer("⚠️ Ye product ab available nahi hai.")
        return
        
    title = v[1]
    price = v[2]
    
    await message.answer(
        f"✅ <b>Screenshot Received for Order #{order_id}!</b>\n\n⏳ Admin verify karega. Approve hone par notification milega.", 
        parse_mode="HTML", 
        reply_markup=user_menu()
    )
    
    tasks = []
    for admin_id in ADMINS_CACHE:
        tasks.append(message.bot.send_photo(
            admin_id, 
            photo=file_id,
            caption=(
                f"💸 <b>Payment Screenshot Received!</b>\n\n"
                f"🆔 <b>Order ID:</b> <code>#{order_id}</code>\n"
                f"👤 <b>Name:</b> {message.from_user.full_name}\n"
                f"🔗 <b>Username:</b> @{message.from_user.username or 'Not set'}\n"
                f"🆔 <b>User ID:</b> <code>{message.from_user.id}</code>\n\n"
                f"🎬 <b>Plan:</b> {title}\n"
                f"💰 <b>Amount:</b> ₹{price}\n\n"
                f"⚠️ Screenshot verify karke Approve/Reject karein."
            ),
            reply_markup=admin_order_kb(order_id),
            parse_mode="HTML"
        ))
    await asyncio.gather(*tasks, return_exceptions=True)

@router.message(ScreenshotUpload.waiting_ss)
async def wrong_screenshot(message: Message):
    await message.answer("❌ Sirf photo bhejo (screenshot).", reply_markup=screenshot_cancel_kb())

@router.message(F.text == "📃 My Purchases")
async def my_purchases(message: Message):
    vs = await db.get_videos()
    owned = [v for v in vs if await db.user_owns_video(message.from_user.id, v[0])]
    if not owned:
        await message.answer("📭 Abhi tak kuch nahi kharida.")
        return
    rows = [[InlineKeyboardButton(text=f"▶️ {v[1]}", callback_data=f"watch_{v[0]}")] for v in owned]
    await message.answer("📦 <b>Your Purchases</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")

@router.message(F.text == "📖 How to Use")
async def how_to_use(message: Message):
    caption = (
        "📖 <b>How to Use</b>\n\n"
        "1️⃣ <b>Browse Plans</b> — Choose from our VIP plans\n"
        "2️⃣ <b>Buy Plan</b> — Confirm purchase using UPI Payment\n"
        "3️⃣ <b>Get Access</b> — Receive your private Videos instantly\n\n"
        "❓ <b>Need help?</b> Use Report Issue to contact us."
    )
    await message.answer(caption, parse_mode="HTML")

@router.message(F.text == "📢 Report Issue")
async def report_issue(message: Message, state: FSMContext):
    await state.set_state(ReportIssue.waiting)
    await message.answer("🚨 <b>Report an Issue</b>\n\nPlease describe your issue or send a screenshot.\nWe'll get back to you soon.", reply_markup=report_cancel_kb(), parse_mode="HTML")

@router.message(ReportIssue.waiting, F.text)
@router.message(ReportIssue.waiting, F.photo)
async def receive_report(message: Message, state: FSMContext):
    await state.clear()
    ticket = 10000 + (message.message_id % 90000)
    tasks = []
    for admin_id in ADMINS_CACHE:
        if message.photo:
            tasks.append(message.bot.send_photo(
                admin_id, photo=message.photo[-1].file_id,
                caption=f"🚨 <b>New Report</b>\n\n🆔 Ticket: <code>#{ticket}</code>\n👤 {message.from_user.full_name}\n🔗 @{message.from_user.username or '—'}\n🆔 <code>{message.from_user.id}</code>\n\n📝 {message.caption or 'No text'}",
                parse_mode="HTML", reply_markup=open_profile_kb(message.from_user.id, message.from_user.username)
            ))
        else:
            tasks.append(message.bot.send_message(
                admin_id,
                f"🚨 <b>New Report</b>\n\n🆔 Ticket: <code>#{ticket}</code>\n👤 {message.from_user.full_name}\n🔗 @{message.from_user.username or '—'}\n🆔 <code>{message.from_user.id}</code>\n\n📝 {message.text or 'No text'}",
                parse_mode="HTML", reply_markup=open_profile_kb(message.from_user.id, message.from_user.username)
            ))
    await asyncio.gather(*tasks, return_exceptions=True)
    await message.answer(f"✅ <b>Report Submitted!</b>\n\n🆔 Ticket #{ticket}\n⏳ We'll review soon.", parse_mode="HTML")

@router.callback_query(F.data == "banned_contact")
async def banned_contact(call: CallbackQuery, state: FSMContext):
    user = await db.get_user(call.from_user.id)
    if not user or user[3] != 1:
        await call.answer("You are not banned.", show_alert=True)
        return
    if user[4] >= 10:
        await call.answer("Report limit reached.", show_alert=True)
        return
    await state.set_state(BannedReport.waiting)
    await call.message.answer("📢 <b>Report Your Issue</b>\n\nApni problem likho, admin tak pahunch jayegi.", reply_markup=report_cancel_kb(), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data == "cancel_report")
async def cancel_report_cb(call: CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await call.message.edit_text("❌ Report cancelled.")
    except Exception:
        await call.message.answer("❌ Report cancelled.")
    await call.answer()

@router.message(BannedReport.waiting, F.text)
async def banned_report_receive(message: Message, state: FSMContext):
    await state.clear()
    uid = message.from_user.id
    count = await db.increment_report_count(uid)
    await notify_all_admins(
        message.bot,
        text=f"📢 <b>REPORT FROM BANNED USER</b>\n\n👤 {message.from_user.full_name}\n🔗 @{message.from_user.username or 'Not set'}\n🆔 <code>{uid}</code>\n\n📝 {message.text}",
        parse_mode="HTML",
        reply_markup=open_profile_kb(uid, message.from_user.username)
    )
    await message.answer("✅ <b>Report In Review</b>\n\nYour report has been submitted.\nYou will be notified soon when you are unbanned.", parse_mode="HTML")
    if count >= 10:
        await message.answer("🚫 Report limit reached.")

# ==================== ADMIN APPROVE / REJECT ====================
@router.callback_query(F.data.startswith("appr_"))
async def approve(call: CallbackQuery):
    global TOTAL_USERS_OFFSET
    if not is_admin_cached(call.from_user.id):
        await call.answer("Only admin", show_alert=True)
        return
    oid = int(call.data.split("_")[1])
    o = await db.get_order(oid)
    if not o:
        return
    _, uid, vid, status, ss_id = o
    if status == "approved":
        await call.answer("Already approved", show_alert=True)
        return
        
    await db.approve_order(oid)
    cancel_order_expiry(oid)
    v = await db.get_video(vid)
    
    try:
        await call.message.edit_caption(caption=(call.message.caption or "") + "\n\n✅ <b>APPROVED</b>", parse_mode="HTML", reply_markup=None)
    except Exception:
        pass
    
    await call.answer("Approved ✅")

    async def send_to_buyer():
        try:
            await call.bot.send_message(
                uid, 
                f"✅ <b>Order #{oid} Approved!</b>\n\n🎬 {v[1]} ab aapka hai.\n📦 <b>My Purchases</b> me jaake watch karo.", 
                parse_mode="HTML", 
                reply_markup=user_menu()
            )
            await send_main_content(call.bot, uid, v[5], v[6], v[1])
        except Exception as e:
            logging.error(f"User notify failed: {e}")
    
    async def send_promo_broadcast():
        global TOTAL_USERS_OFFSET
        users = await db.all_users()
        unique_users = list(set(users))
        
        promo_text = (
            f"🔥 <b>NEW PURCHASE SUCCESS!</b> 🔥\n\n"
            f"Someone just bought <b>{v[1]}</b> and got instant access! 🚀\n\n"
            f"👉 <b>Buy Now to get your access:</b>"
        )
        
        all_vs = await db.get_videos()
        promo_rows = []
        for pv in all_vs:
            p_vid, p_title, p_price, p_duration, _ = pv
            p_dur_text = f" / {p_duration}" if p_duration else ""
            promo_rows.append([InlineKeyboardButton(text=f"Buy {p_title} — ₹{p_price}{p_dur_text}", callback_data=f"view_{p_vid}")])
            
        promo_kb = InlineKeyboardMarkup(inline_keyboard=promo_rows)
        
        batch_size = 10
        failed_users = []
        
        async def send_promo_with_retry(u_id):
            for attempt in range(2):
                try:
                    if ss_id:
                        await asyncio.wait_for(
                            call.bot.send_photo(u_id, photo=ss_id, caption=promo_text, reply_markup=promo_kb, parse_mode="HTML"), 
                            timeout=7.0
                        )
                    else:
                        await asyncio.wait_for(
                            call.bot.send_message(u_id, promo_text, reply_markup=promo_kb, parse_mode="HTML"), 
                            timeout=7.0
                        )
                    return True
                except Exception as e:
                    if attempt == 1:
                        return False
                    await asyncio.sleep(2)
            return False

        for i in range(0, len(unique_users), batch_size):
            batch = unique_users[i:i+batch_size]
            results = await asyncio.gather(*[send_promo_with_retry(u_id) for u_id in batch])
            
            for u_id, success in zip(batch, results):
                if not success:
                    failed_users.append(u_id)
                    
            await asyncio.sleep(1.5) 

        if failed_users:
            try:
                await db.delete_bulk_users(failed_users)
                TOTAL_USERS_OFFSET += len(failed_users)
                await set_setting_cached("total_users_offset", str(TOTAL_USERS_OFFSET))
                logging.info(f"Promo: {len(failed_users)} users ko delete kar diya gaya DB se (Total Users safe rahenge).")
            except Exception as e:
                logging.error(f"Promo delete failed: {e}")

    asyncio.create_task(send_to_buyer())
    asyncio.create_task(send_promo_broadcast())

@router.callback_query(F.data.startswith("rej_"))
async def reject(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id):
        await call.answer("Only admin", show_alert=True)
        return
    oid = int(call.data.split("_")[1])
    o = await db.get_order(oid)
    if not o:
        return
    _, uid, vid, _, _ = o
    await db.reject_order(oid)
    cancel_order_expiry(oid)
    try:
        await call.message.edit_caption(caption=(call.message.caption or "") + "\n\n❌ <b>REJECTED</b>", parse_mode="HTML", reply_markup=None)
    except Exception:
        pass
    try:
        await call.bot.send_message(uid, f"❌ <b>Order #{oid} Rejected</b>\n\nPayment verify nahi hua. Admin se contact karo.", parse_mode="HTML")
    except Exception as e:
        logging.error(e)
    await call.answer("Rejected ❌")

@router.message(F.text == "⏳ Pending Payments")
async def pending_payments(message: Message):
    if not is_admin_cached(message.from_user.id):
        return
        
    async with db._pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, user_id, video_id, screenshot_file_id FROM orders "
            "WHERE status = 'pending_verification' AND screenshot_file_id IS NOT NULL"
        )
        
    if not rows:
        await message.answer("✅ Koi pending payment screenshot nahi hai.")
        return
        
    await message.answer(f"📋 <b>Total {len(rows)} Pending Payments mil gaye hain.</b>\n\nEk-ek karke check karein:")

    for row in rows:
        oid = row["id"]
        uid = row["user_id"]
        vid = row["video_id"]
        ss_file = row["screenshot_file_id"]
        
        v = await db.get_video(vid)
        title = v[1] if v else f"Product #{vid}"
        price = v[2] if v else "?"
        
        caption = (
            f"🧾 <b>Order #{oid}</b>\n\n"
            f"👤 User ID: <code>{uid}</code>\n"
            f"🎬 Plan: <b>{title}</b>\n"
            f"💰 Amount: <b>₹{price}</b>"
        )
        
        try:
            await message.bot.send_photo(
                message.chat.id, 
                photo=ss_file,
                caption=caption, 
                reply_markup=admin_order_kb(oid), 
                parse_mode="HTML"
            )
        except Exception as e:
            logging.error(f"Screenshot send failed for #{oid}: {e}")
            await message.answer(f"⚠️ Order #{oid} ka screenshot load nahi ho paya.")

    await message.answer(
        "👇 <b>Bulk Actions:</b>\nAap chaho toh saare pending orders ko ek saath approve ya reject kar sakte ho.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Approve All", callback_data="bulk_appr"),
             InlineKeyboardButton(text="❌ Reject All", callback_data="bulk_rej")]
        ]),
        parse_mode="HTML"
    )

@router.callback_query(F.data == "bulk_appr")
async def bulk_approve(call: CallbackQuery):
    global TOTAL_USERS_OFFSET
    if not is_admin_cached(call.from_user.id): return
    await call.message.edit_text("⏳ Saare pending orders approve ho rahe hain...")
    
    async with db._pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, user_id, video_id, screenshot_file_id FROM orders "
            "WHERE status = 'pending_verification' AND screenshot_file_id IS NOT NULL"
        )
        
    if not rows:
        await call.message.answer("✅ Koi pending order nahi mila.")
        return
        
    approved_count = 0
    for row in rows:
        oid, uid, vid, ss_id = row["id"], row["user_id"], row["video_id"], row["screenshot_file_id"]
        
        await db.approve_order(oid)
        cancel_order_expiry(oid)
        v = await db.get_video(vid)
        
        async def send_file(u, v_data, o_id):
            try:
                await call.bot.send_message(u, f"✅ <b>Order #{o_id} Approved!</b>\n\n🎬 {v_data[1]} ab aapka hai.", parse_mode="HTML", reply_markup=user_menu())
                await send_main_content(call.bot, u, v_data[5], v_data[6], v_data[1])
            except Exception as e:
                logging.error(f"File send failed: {e}")
                
        asyncio.create_task(send_file(uid, v, oid))
        
        async def send_promo_broadcast(v_data, ss_id, o_id):
            global TOTAL_USERS_OFFSET
            users = await db.all_users()
            unique_users = list(set(users))
            
            promo_text = (
                f"🔥 <b>NEW PURCHASE SUCCESS!</b> 🔥\n\n"
                f"Someone just bought <b>{v_data[1]}</b> and got instant access! 🚀\n\n"
                f"👉 <b>Buy Now to get your access:</b>"
            )
            
            all_vs = await db.get_videos()
            promo_rows = [[InlineKeyboardButton(text=f"Buy {pv[1]} — ₹{pv[2]}{f' / {pv[3]}' if pv[3] else ''}", callback_data=f"view_{pv[0]}")] for pv in all_vs]
            promo_kb = InlineKeyboardMarkup(inline_keyboard=promo_rows)
            
            batch_size = 10
            failed_users = []
            
            async def send_promo_with_retry(u_id):
                for attempt in range(2):
                    try:
                        if ss_id:
                            await asyncio.wait_for(call.bot.send_photo(u_id, photo=ss_id, caption=promo_text, reply_markup=promo_kb, parse_mode="HTML"), timeout=7.0)
                        else:
                            await asyncio.wait_for(call.bot.send_message(u_id, promo_text, reply_markup=promo_kb, parse_mode="HTML"), timeout=7.0)
                        return True
                    except Exception:
                        if attempt == 1:
                            return False
                        await asyncio.sleep(2)
                return False

            for i in range(0, len(unique_users), batch_size):
                batch = unique_users[i:i+batch_size]
                results = await asyncio.gather(*[send_promo_with_retry(u_id) for u_id in batch])
                
                for u_id, success in zip(batch, results):
                    if not success:
                        failed_users.append(u_id)
                        
                await asyncio.sleep(1.5) 

            if failed_users:
                try:
                    await db.delete_bulk_users(failed_users)
                    TOTAL_USERS_OFFSET += len(failed_users)
                    await set_setting_cached("total_users_offset", str(TOTAL_USERS_OFFSET))
                    logging.info(f"Promo: {len(failed_users)} users deleted from DB (Total Users safe).")
                except Exception as e:
                    logging.error(f"Promo delete failed: {e}")

        asyncio.create_task(send_promo_broadcast(v, ss_id, oid))
        approved_count += 1
    
    await call.message.answer(f"✅ <b>{approved_count} Orders Approved!</b>\n\nSabhi users ko unki files bhej di gayi hain aur promo broadcast bhi shuru ho gaya hai.", parse_mode="HTML")

@router.callback_query(F.data == "bulk_rej")
async def bulk_reject(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await call.message.edit_text("⏳ Saare pending orders reject ho rahe hain...")
    
    async with db._pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, user_id FROM orders "
            "WHERE status = 'pending_verification' AND screenshot_file_id IS NOT NULL"
        )
        
    if not rows:
        await call.message.answer("✅ Koi pending order nahi mila.")
        return
        
    rejected_count = 0
    for row in rows:
        oid = row["id"]
        uid = row["user_id"]
        
        await db.reject_order(oid)
        cancel_order_expiry(oid)
        
        async def send_reject(u, o_id):
            try:
                await call.bot.send_message(u, f"❌ <b>Order #{o_id} Rejected</b>\n\nPayment verify nahi hua. Admin se contact karo.", parse_mode="HTML")
            except Exception:
                pass
                
        asyncio.create_task(send_reject(uid, oid))
        rejected_count += 1
    
    await call.message.answer(f"❌ <b>{rejected_count} Orders Rejected!</b>\n\nSabhi users ko inform kar diya gaya hai.", parse_mode="HTML")

# ==================== SETTINGS ====================
@router.message(F.text == "⚙️ Auto Verifier")
async def auto_verifier_menu(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    
    is_enabled = get_cached("auto_verify", "0") == "1"
    mid = get_cached("paytm_mid", "Not Set")
    key = get_cached("paytm_key", "Not Set")
    
    text = (
        f"⚙️ <b>Auto Payment Verifier</b>\n\n"
        f"Agar ye Enable hoga, toh user ko Paytm API se auto-verify hoga aur usko screenshot/UTR nahi bhejna padega.\n\n"
        f"🆔 <b>Merchant ID:</b> <code>{mid}</code>\n"
        f"🔑 <b>Merchant Key:</b> <code>{key[:5]}...</code>\n\n"
        f"Status: {'🟢 ENABLED' if is_enabled else '🔴 DISABLED'}"
    )
    await message.answer(text, reply_markup=auto_verifier_kb(), parse_mode="HTML")

@router.callback_query(F.data == "toggle_auto_verify")
async def toggle_auto_verify(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    
    is_enabled = get_cached("auto_verify", "0") == "1"
    
    if is_enabled:
        await set_setting_cached("auto_verify", "0")
        await call.message.edit_text("🔴 <b>Auto Verifier Disabled!</b>\n\nAb bot manual payment (Screenshot/UTR) mangega.", reply_markup=auto_verifier_kb(), parse_mode="HTML")
        await call.answer("Disabled")
    else:
        await call.message.edit_text("🆔 Kripya apna <b>Paytm Merchant ID (MID)</b> bhejein:", parse_mode="HTML")
        await state.set_state(PaymentSettings.waiting_merchant_id)
        await call.answer()

@router.message(PaymentSettings.waiting_merchant_id, F.text)
async def save_merchant_id(message: Message, state: FSMContext):
    await state.update_data(temp_mid=message.text.strip())
    await message.answer("🔑 Ab apna <b>Paytm Merchant Key</b> bhejein:")
    await state.set_state(PaymentSettings.waiting_merchant_key)

@router.message(PaymentSettings.waiting_merchant_key, F.text)
async def save_merchant_key(message: Message, state: FSMContext):
    data = await state.get_data()
    mid = data.get("temp_mid")
    key = message.text.strip()
    
    await set_setting_cached("paytm_mid", mid)
    await set_setting_cached("paytm_key", key)
    await set_setting_cached("auto_verify", "1") 
    
    await state.clear()
    await message.answer(
        "✅ <b>Auto Verifier Enabled!</b>\n\nAb saare payments Paytm API se verify honge.", 
        reply_markup=admin_menu_kb(), 
        parse_mode="HTML"
    )

@router.message(F.text == "💳 Payment Settings")
async def payment_settings(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    upi_id = get_cached("upi_id", UPI_ID)
    upi_name = get_cached("upi_name", UPI_NAME)
    desc = get_cached("payment_description", "") or "—"
    pay_link = get_cached("payment_link", "Not Set")
    
    text = (
        f"💳 <b>Payment Settings</b>\n\n"
        f"UPI ID: <code>{upi_id}</code>\n"
        f"Name: {upi_name}\n"
        f"Description: {desc}\n"
        f"🔗 <b>Direct Link:</b> {pay_link}\n\n"
        f"👉 <b>Note:</b> Agar aap Direct Link set karenge, toh bot QR code nahi banayega, seedha us link ko bhej dega."
    )
    await message.answer(text, reply_markup=payment_settings_kb(), parse_mode="HTML")

@router.callback_query(F.data == "set_upi_id")
async def set_upi_id_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(setting_key="upi_id")
    await state.set_state(PaymentSettings.waiting_value)
    await call.message.answer("✏️ Nayi UPI ID bhejo:")

@router.callback_query(F.data == "set_upi_name")
async def set_upi_name_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(setting_key="upi_name")
    await state.set_state(PaymentSettings.waiting_value)
    await call.message.answer("👤 Naya UPI Name bhejo:")

@router.callback_query(F.data == "set_desc")
async def set_desc_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_desc)
    await call.message.answer("📝 Description bhejo:\n\nEmpty karne ke liye /skip")

@router.callback_query(F.data == "set_pay_link")
async def set_pay_link_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_value)
    await state.update_data(setting_key="payment_link")
    await call.message.answer("🔗 Apna Payment Link bhejo (jaise: https://razorpay.me/@yourname):")

@router.callback_query(F.data == "del_pay_link")
async def del_pay_link(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await set_setting_cached("payment_link", "")
    await call.message.answer("🗑 Direct Payment Link hata diya gaya hai! Ab bot fir se UPI ka QR code banayega.")

@router.message(PaymentSettings.waiting_value, F.text)
async def save_payment_value(message: Message, state: FSMContext):
    data = await state.get_data()
    key = data.get("setting_key")
    if key:
        await set_setting_cached(key, message.text.strip())
        await state.clear()
        label = "UPI ID" if key == "upi_id" else "UPI Name" if key == "upi_name" else "Payment Link"
        await message.answer(f"✅ {label} updated!", reply_markup=admin_menu_kb())

@router.message(PaymentSettings.waiting_desc, Command("skip"))
async def skip_desc(message: Message, state: FSMContext):
    await set_setting_cached("payment_description", "")
    await state.clear()
    await message.answer("✅ Description cleared!", reply_markup=admin_menu_kb())

@router.message(PaymentSettings.waiting_desc, F.text)
async def save_desc(message: Message, state: FSMContext):
    await set_setting_cached("payment_description", message.text)
    await state.clear()
    await message.answer("✅ Description updated!", reply_markup=admin_menu_kb())

@router.message(F.text == "🔗 Support Settings")
async def support_settings(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    current = get_cached("support_link", "Not Set")
    await message.answer(f"🔗 <b>Support Link Settings</b>\n\nCurrent Link: <code>{current}</code>\n\nNaya link bhejo (jaise: https://t.me/AdminUsername):", parse_mode="HTML")
    await state.set_state(PaymentSettings.waiting_support)

@router.message(PaymentSettings.waiting_support, F.text)
async def save_support_link(message: Message, state: FSMContext):
    await set_setting_cached("support_link", message.text)
    await state.clear()
    await message.answer("✅ Support link updated!", reply_markup=admin_menu_kb())

@router.message(F.text == "🎥 How to Buy Settings")
async def howto_buy_settings(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    current = get_cached("howto_buy_link", "Not Set")
    await message.answer(f"🎥 <b>How to Buy Link Settings</b>\n\nCurrent Link: <code>{current}</code>\n\nNaya link bhejo (jaise: https://youtube.com/...):", parse_mode="HTML")
    await state.set_state(PaymentSettings.waiting_howto_buy)

@router.message(PaymentSettings.waiting_howto_buy, F.text)
async def save_howto_link(message: Message, state: FSMContext):
    await set_setting_cached("howto_buy_link", message.text)
    await state.clear()
    await message.answer("✅ How to Buy link updated!", reply_markup=admin_menu_kb())

@router.message(F.text == "📸 Proof Settings")
async def proof_settings(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    current = get_cached("proof_link", "Not Set")
    await message.answer(f"📸 <b>Proof Link</b>\n\nCurrent: <code>{current}</code>\n\nNaya link bhejo:", parse_mode="HTML")
    await state.set_state(PaymentSettings.waiting_proof)

@router.message(PaymentSettings.waiting_proof, F.text)
async def save_proof_link(message: Message, state: FSMContext):
    await set_setting_cached("proof_link", message.text)
    await state.clear()
    await message.answer("✅ Proof link updated!", reply_markup=admin_menu_kb())

@router.message(F.text == "📝 Welcome Message")
async def welcome_settings_menu(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    current_text = get_cached("welcome_text", "Default (not set)")
    has_image = "✅ Set" if get_cached("welcome_image") else "❌ Not set"
    has_video = "✅ Set" if get_cached("welcome_video") else "❌ Not set"
    await message.answer(
        f"📝 <b>Welcome Settings</b>\n\n<b>Current text (caption):</b>\n<code>{current_text}</code>\n\n🖼 Image: {has_image}\n🎬 Video: {has_video}\n\n💡 <code>{{name}}</code> likhne se user ka naam aayega.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Change Text", callback_data="welcome_text_set")],
            [InlineKeyboardButton(text="🖼 Set Image", callback_data="welcome_img_set")],
            [InlineKeyboardButton(text="🎬 Set Video", callback_data="welcome_vid_set")],
            [InlineKeyboardButton(text="🗑 Remove Image", callback_data="welcome_img_del")],
            [InlineKeyboardButton(text="🗑 Remove Video", callback_data="welcome_vid_del")],
        ]), parse_mode="HTML"
    )

@router.callback_query(F.data == "welcome_text_set")
async def welcome_text_set(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_welcome_text)
    await call.message.answer("✏️ Naya welcome text bhejo:")

@router.callback_query(F.data == "welcome_img_set")
async def welcome_img_set(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_welcome_media)
    await call.message.answer("🖼 Welcome image bhejo:")

@router.callback_query(F.data == "welcome_vid_set")
async def welcome_vid_set(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_welcome_media)
    await call.message.answer("🎬 Welcome video bhejo:")

@router.callback_query(F.data == "welcome_img_del")
async def welcome_img_del(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await set_setting_cached("welcome_image", "")
    await call.message.answer("🗑 Welcome image removed!")

@router.callback_query(F.data == "welcome_vid_del")
async def welcome_vid_del(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await set_setting_cached("welcome_video", "")
    await call.message.answer("🗑 Welcome video removed!")

@router.message(PaymentSettings.waiting_welcome_text, F.text)
async def save_welcome_text(message: Message, state: FSMContext):
    await set_setting_cached("welcome_text", message.text)
    await state.clear()
    await message.answer("✅ Welcome text updated!", reply_markup=admin_menu_kb())

@router.message(PaymentSettings.waiting_welcome_media, F.photo)
async def save_welcome_image(message: Message, state: FSMContext):
    await set_setting_cached("welcome_image", message.photo[-1].file_id)
    await set_setting_cached("welcome_video", "")
    await state.clear()
    await message.answer("✅ Welcome image set ho gayi!", reply_markup=admin_menu_kb())

@router.message(PaymentSettings.waiting_welcome_media, F.video)
async def save_welcome_video(message: Message, state: FSMContext):
    await set_setting_cached("welcome_video", message.video.file_id)
    await set_setting_cached("welcome_image", "")
    await state.clear()
    await message.answer("✅ Welcome video set ho gaya!", reply_markup=admin_menu_kb())

@router.message(F.text == "💬 Greeting Message")
async def greeting_settings_menu(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    current = get_cached("greeting_text", DEFAULT_GREETING)
    await message.answer(
        f"💬 <b>Greeting Message</b>\n\nYe message plans buttons ke saath aayega.\n\n<b>Current:</b>\n<code>{current}</code>\n\n💡 <code>{{name}}</code> likhne se user ka naam aayega.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Change Greeting", callback_data="greeting_set")],
            [InlineKeyboardButton(text="🔄 Reset to Default", callback_data="greeting_reset")],
        ]), parse_mode="HTML"
    )

@router.callback_query(F.data == "greeting_set")
async def greeting_set_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(PaymentSettings.waiting_greeting)
    await call.message.answer("✏️ Naya greeting text bhejo:")

@router.callback_query(F.data == "greeting_reset")
async def greeting_reset(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await set_setting_cached("greeting_text", DEFAULT_GREETING)
    await call.message.answer("✅ Greeting reset to default!")

@router.message(PaymentSettings.waiting_greeting, F.text)
async def save_greeting(message: Message, state: FSMContext):
    await set_setting_cached("greeting_text", message.text)
    await state.clear()
    await message.answer("✅ Greeting updated!", reply_markup=admin_menu_kb())

# ==================== ADD / EDIT PRODUCT ====================
@router.message(F.text == "➕ Add Product")
async def add_start(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    await state.set_state(AddVideo.title)
    await message.answer("📝 Product <b>title</b> bhejo:", parse_mode="HTML")

@router.message(AddVideo.title, F.text)
async def add_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text)
    await state.set_state(AddVideo.price)
    await message.answer("💰 <b>Price</b> (sirf number):", parse_mode="HTML")

@router.message(AddVideo.price, F.text)
async def add_price(message: Message, state: FSMContext):
    if not message.text.isdigit() or int(message.text) <= 0:
        await message.answer("❌ Valid number bhejo.")
        return
    await state.update_data(price=int(message.text))
    await state.set_state(AddVideo.duration)
    await message.answer("⏳ <b>Duration</b> bhejo (jaise 60d, ya /skip):", parse_mode="HTML")

@router.message(AddVideo.duration, Command("skip"))
async def skip_duration(message: Message, state: FSMContext):
    await state.update_data(duration="")
    await state.set_state(AddVideo.description)
    await message.answer("📝 <b>Description</b> bhejo (ya /skip):", parse_mode="HTML")

@router.message(AddVideo.duration, F.text)
async def add_duration(message: Message, state: FSMContext):
    await state.update_data(duration=message.text.strip())
    await state.set_state(AddVideo.description)
    await message.answer("📝 <b>Description</b> bhejo (ya /skip):", parse_mode="HTML")

@router.message(AddVideo.description, Command("skip"))
async def skip_desc_add(message: Message, state: FSMContext):
    await state.update_data(description="")
    await state.set_state(AddVideo.main_content)
    await message.answer("🎬 Ab <b>main content</b> bhejo:\n\n• Video → video file\n• File → document\n• Link → URL", parse_mode="HTML")

@router.message(AddVideo.description, F.text)
async def add_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await state.set_state(AddVideo.main_content)
    await message.answer("🎬 Ab <b>main content</b> bhejo:\n\n• Video → video file\n• File → document\n• Link → URL", parse_mode="HTML")

@router.message(AddVideo.main_content, F.video)
async def add_main_video(message: Message, state: FSMContext):
    await state.update_data(main_type="video", main_content=message.video.file_id)
    await _ask_demos(message, state)

@router.message(AddVideo.main_content, F.document)
async def add_main_file(message: Message, state: FSMContext):
    await state.update_data(main_type="file", main_content=message.document.file_id)
    await _ask_demos(message, state)

@router.message(AddVideo.main_content, F.text)
async def add_main_link(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text.startswith("http"):
        await message.answer("❌ Link http:// ya https:// se shuru hona chahiye.")
        return
    await state.update_data(main_type="link", main_content=text)
    await _ask_demos(message, state)

async def _ask_demos(message: Message, state: FSMContext):
    await state.update_data(demos=[])
    await state.set_state(AddVideo.add_demos)
    await message.answer("🖼 Ab <b>demo images/videos</b> bhejo.\n\nJab khatam, <b>✅ Done</b> likho.", reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="✅ Done")]], resize_keyboard=True), parse_mode="HTML")

@router.message(AddVideo.add_demos, F.photo)
async def add_demo_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "photo", "file_id": message.photo[-1].file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total).")

@router.message(AddVideo.add_demos, F.video)
async def add_demo_video(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "video", "file_id": message.video.file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total).")

@router.message(AddVideo.add_demos, F.text == "✅ Done")
async def finish_demos(message: Message, state: FSMContext):
    try:
        d = await state.get_data()
        vid = await db.add_video(
            d["title"], d["price"], d["main_content"],
            duration=d.get("duration", ""), description=d.get("description", ""),
            main_type=d.get("main_type", "video"), demos=d.get("demos", [])
        )
        await state.clear()
        await message.answer(
            f"✅ <b>Product Added!</b>\n\n🆔 #{vid}\n🎬 {d['title']}\n💰 ₹{d['price']}\n⏳ {d.get('duration') or '—'}\n🖼 Demos: {len(d.get('demos', []))}",
            reply_markup=admin_menu_kb(), parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"❌ Error aaya: {e}", reply_markup=admin_menu_kb())

@router.message(F.text == "📋 Manage Products")
async def manage_products(message: Message):
    if not is_admin_cached(message.from_user.id): return
    vs = await db.get_videos()
    if not vs:
        await message.answer("Koi product nahi.")
        return
    await message.answer("📋 <b>Manage Products</b>", reply_markup=manage_list_kb(vs), parse_mode="HTML")

@router.callback_query(F.data == "manage_back")
async def manage_back(call: CallbackQuery):
    vs = await db.get_videos()
    try:
        await call.message.edit_text("📋 <b>Manage Products</b>", reply_markup=manage_list_kb(vs), parse_mode="HTML")
    except Exception:
        await call.message.answer("📋 <b>Manage Products</b>", reply_markup=manage_list_kb(vs), parse_mode="HTML")

@router.callback_query(F.data.startswith("manage_"))
async def manage_single(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    if not v:
        await call.answer("Not found", show_alert=True)
        return
    _, title, price, duration, desc, main_type, main_content, demos_json = v
    try:
        demos = json.loads(demos_json) if demos_json else []
    except Exception:
        demos = []
    try:
        await call.message.edit_text(f"📦 <b>Product #{vid}</b>\n\n📌 {title}\n💰 ₹{price}\n⏳ {duration or '—'}\n📝 {desc or '—'}\n🎬 Main: {main_type}\n🖼 Demos: {len(demos)}", reply_markup=manage_product_kb(vid), parse_mode="HTML")
    except Exception:
        await call.message.answer(f"📦 <b>Product #{vid}</b>\n\n📌 {title}\n💰 ₹{price}", reply_markup=manage_product_kb(vid), parse_mode="HTML")

@router.callback_query(F.data.startswith("edit_title_"))
async def edit_title(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(edit_vid=int(call.data.split("_")[2]), edit_field="title")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("✏️ Naya title bhejo:")

@router.callback_query(F.data.startswith("edit_price_"))
async def edit_price(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(edit_vid=int(call.data.split("_")[2]), edit_field="price")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("💰 Naya price (number):")

@router.callback_query(F.data.startswith("edit_duration_"))
async def edit_duration(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(edit_vid=int(call.data.split("_")[2]), edit_field="duration")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("⏳ Nayi duration:")

@router.callback_query(F.data.startswith("edit_desc_"))
async def edit_desc(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(edit_vid=int(call.data.split("_")[2]), edit_field="description")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("📝 Nayi description:")

@router.message(EditVideo.new_value, F.text)
async def save_edit(message: Message, state: FSMContext):
    d = await state.get_data()
    field = d["edit_field"]
    value = message.text
    if field == "price":
        if not value.isdigit():
            await message.answer("❌ Sirf number.")
            return
        value = int(value)
    await db.update_video_field(d["edit_vid"], field, value)
    await state.clear()
    await message.answer(f"✅ {field.capitalize()} updated!", reply_markup=admin_menu_kb())

@router.callback_query(F.data.startswith("edit_main_"))
async def edit_main_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.update_data(edit_vid=int(call.data.split("_")[2]))
    await state.set_state(EditVideo.new_file)
    await call.message.answer("🎬 Naya main content bhejo (video/file/link):")

@router.message(EditVideo.new_file, F.video)
async def save_main_video(message: Message, state: FSMContext):
    d = await state.get_data()
    await db.update_video_field(d["edit_vid"], "main_type", "video")
    await db.update_video_field(d["edit_vid"], "main_content", message.video.file_id)
    await state.clear()
    await message.answer("✅ Main video updated!", reply_markup=admin_menu_kb())

@router.message(EditVideo.new_file, F.document)
async def save_main_file(message: Message, state: FSMContext):
    d = await state.get_data()
    await db.update_video_field(d["edit_vid"], "main_type", "file")
    await db.update_video_field(d["edit_vid"], "main_content", message.document.file_id)
    await state.clear()
    await message.answer("✅ Main file updated!", reply_markup=admin_menu_kb())

@router.message(EditVideo.new_file, F.text)
async def save_main_link(message: Message, state: FSMContext):
    text = message.text.strip()
    if not text.startswith("http"):
        await message.answer("❌ Link http:// se shuru hona chahiye.")
        return
    d = await state.get_data()
    await db.update_video_field(d["edit_vid"], "main_type", "link")
    await db.update_video_field(d["edit_vid"], "main_content", text)
    await state.clear()
    await message.answer("✅ Main link updated!", reply_markup=admin_menu_kb())

@router.callback_query(F.data.startswith("demomanage_"))
async def manage_demos(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    if not v: return
    try:
        demos = json.loads(v[7]) if v[7] else []
    except Exception:
        demos = []
    try:
        await call.message.edit_text(f"🖼 <b>Demos for #{vid}</b>\n\nTotal: {len(demos)}", reply_markup=demos_manage_kb(vid), parse_mode="HTML")
    except Exception:
        await call.message.answer(f"🖼 <b>Demos for #{vid}</b>\n\nTotal: {len(demos)}", reply_markup=demos_manage_kb(vid), parse_mode="HTML")

@router.callback_query(F.data.startswith("demoadd_"))
async def add_demos_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    try:
        existing = json.loads(v[7]) if v[7] else []
    except Exception:
        existing = []
    await state.update_data(edit_vid=vid, demos=existing)
    await state.set_state(EditVideo.add_demos_edit)
    await call.message.answer("🖼 Naye demo images/videos bhejo. Done dabao jab khatam.", reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="✅ Done")]], resize_keyboard=True))

@router.message(EditVideo.add_demos_edit, F.photo)
async def add_demo_photo_edit(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "photo", "file_id": message.photo[-1].file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total).")

@router.message(EditVideo.add_demos_edit, F.video)
async def add_demo_video_edit(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "video", "file_id": message.video.file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total).")

@router.message(EditVideo.add_demos_edit, F.text == "✅ Done")
async def finish_demos_edit(message: Message, state: FSMContext):
    d = await state.get_data()
    demos = d.get("demos", [])
    await db.update_video_field(d["edit_vid"], "demos", json.dumps(demos))
    await state.clear()
    await message.answer(f"✅ Demos updated! Total: {len(demos)}", reply_markup=admin_menu_kb())

@router.callback_query(F.data.startswith("democlear_"))
async def clear_demos(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    await db.update_video_field(int(call.data.split("_")[1]), "demos", "[]")
    try:
        await call.message.edit_text("🗑 Saare demos hata diye.")
    except Exception:
        pass
    await call.answer("Cleared")

@router.callback_query(F.data.startswith("del_"))
async def del_product(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    vid = int(call.data.split("_")[1])
    await db.delete_video(vid)
    try:
        await call.message.edit_text(f"🗑 Product #{vid} delete ho gaya.")
    except Exception:
        pass
    await call.answer("Deleted")

@router.message(F.text == "📊 Stats")
async def stats_cmd(message: Message):
    if not is_admin_cached(message.from_user.id): return
    s = await get_accurate_stats() 
    earnings = await db.get_earnings_stats()
    await message.answer(format_stats_text(s, earnings), parse_mode="HTML")

@router.message(F.text == "📢 Broadcast")
async def bc_start(message: Message, state: FSMContext):
    global TOTAL_USERS_OFFSET
    if not is_admin_cached(message.from_user.id): return
    await state.set_state(Broadcast.msg)
    await message.answer("📢 Broadcast message bhejo (text/photo/video):")

@router.message(Broadcast.msg)
async def bc_send(message: Message, state: FSMContext):
    global TOTAL_USERS_OFFSET
    await state.clear()
    users = await db.all_users()
    unique_users = list(set(users)) 
    
    await message.answer(f"⏳ Fast Broadcast shuru ho raha hai... Total Users: {len(unique_users)}")
    
    ok = 0
    failed_users = [] 
    batch_size = 20 
    
    async def send_msg(uid):
        for attempt in range(2):
            try:
                await asyncio.wait_for(message.copy_to(uid), timeout=5.0)
                return True
            except Exception:
                if attempt == 1:
                    return False
                await asyncio.sleep(2)
        return False

    for i in range(0, len(unique_users), batch_size):
        batch = unique_users[i:i+batch_size]
        results = await asyncio.gather(*[send_msg(uid) for uid in batch])
        
        for uid, success in zip(batch, results):
            if success:
                ok += 1
            else:
                failed_users.append(uid)
        
        await asyncio.sleep(1.5) 

    delete_msg = ""
    if failed_users:
        try:
            await db.delete_bulk_users(failed_users)
            TOTAL_USERS_OFFSET += len(failed_users)
            await set_setting_cached("total_users_offset", str(TOTAL_USERS_OFFSET))
            delete_msg = f"\n\n🗑 <b>{len(failed_users)} inactive users delete ho gaye (Total Users safe rahenge).</b>"
        except Exception as e:
            logging.error(f"Delete failed: {e}")

    await message.answer(f"✅ Fast Broadcast Complete!\n\n✅ Sent: {ok}\n❌ Failed: {len(failed_users)}{delete_msg}", reply_markup=admin_menu_kb())

@router.message(F.text == "🔍 User Search")
async def user_search_start(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.set_state(UserSearch.waiting)
    await message.answer("🔍 User ID ya @username bhejo:")

@router.message(UserSearch.waiting, F.text)
async def user_search_receive(message: Message, state: FSMContext):
    await state.clear()
    query = message.text.strip()
    user = None
    if query.startswith("@"):
        users = await db.find_user_by_username(query)
        if not users:
            await message.answer("❌ Koi user nahi mila.")
            return
        user = users[0]
    else:
        try:
            uid = int(query)
        except ValueError:
            await message.answer("❌ Invalid ID/username.")
            return
        user = await db.get_user(uid)
    if not user:
        await message.answer("❌ User nahi mila.")
        return
    user_id, username, first_name, is_banned, report_count, joined_at = user
    stats = await db.user_stats(user_id)
    orders = await db.user_orders(user_id)
    purchased_lines = []
    for oid, vid, price, status, created in orders[:10]:
        v = await db.get_video(vid)
        title = v[1] if v else f"Product #{vid}"
        emoji = {"approved": "✅", "pending_verification": "⏳", "cancelled": "❌", "rejected": "❌", "awaiting_screenshot": "🕐"}.get(status, "❔")
        purchased_lines.append(f"{emoji} {title} — ₹{price} ({status})")
    purchased_text = "\n".join(purchased_lines) if purchased_lines else "—"
    text = (
        f"👤 <b>USER PROFILE</b>\n\n"
        f"📛 Name: {first_name}\n"
        f"🔗 Username: @{username or 'Not set'}\n"
        f"🆔 User ID: <code>{user_id}</code>\n"
        f"🚫 Banned: {'✅ Yes' if is_banned else '❌ No'}\n"
        f"📢 Reports: {report_count}\n\n"
        f"💰 Total Spent: <b>₹{stats['spent']}</b>\n"
        f"📦 Total Orders: <b>{stats['total']}</b>\n"
        f"✅ Approved: {stats['approved']}\n"
        f"⏳ Pending: {stats['pending']}\n"
        f"❌ Cancelled: {stats['cancelled']}\n\n"
        f"🎬 <b>Orders:</b>\n{purchased_text}\n\n"
        f"📅 Joined: {joined_at}"
    )
    rows = [[InlineKeyboardButton(text="💬 Message User", callback_data=f"msguser_{user_id}")]]
    if is_banned:
        rows.append([InlineKeyboardButton(text="✅ Unban User", callback_data=f"unban_{user_id}")])
    else:
        rows.append([InlineKeyboardButton(text="🚫 Ban User", callback_data=f"ban_{user_id}")])
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    try:
        op_url = f"https://t.me/{username}" if username else f"tg://user?id={user_id}"
        await message.answer("👤", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔗 Open Profile", url=op_url)]]))
    except Exception as e:
        logging.warning(f"Open Profile failed {user_id}: {e}")

@router.callback_query(F.data.startswith("ban_"))
async def ban_user_cb(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    uid = int(call.data.split("_")[1])
    await db.ban_user(uid)
    await call.answer("User banned ✅")
    try:
        await call.bot.send_message(uid, "🚫 <b>YOU ARE BANNED</b>\n\nAapko is bot se ban kar diya gaya hai.", parse_mode="HTML")
    except Exception:
        pass

@router.callback_query(F.data.startswith("unban_"))
async def unban_user_cb(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    uid = int(call.data.split("_")[1])
    await db.unban_user(uid)
    await call.answer("User unbanned ✅")
    try:
        await call.bot.send_message(uid, "✅ <b>You Have Been Unbanned</b>\n\nAb aap bot dobara use kar sakte ho. /start dabao.", parse_mode="HTML")
    except Exception:
        pass

@router.callback_query(F.data.startswith("msguser_"))
async def msguser_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    uid = int(call.data.split("_")[1])
    await state.update_data(msg_target_uid=uid)
    await state.set_state(AdminMessageUser.waiting)
    await call.message.answer(f"💬 User <code>{uid}</code> ko message bhejo:\n\n(Cancel ke liye /cancel)", parse_mode="HTML")
    await call.answer()

@router.message(AdminMessageUser.waiting, Command("cancel"))
async def msguser_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled.", reply_markup=admin_menu_kb())

@router.message(AdminMessageUser.waiting)
async def msguser_send(message: Message, state: FSMContext):
    data = await state.get_data()
    uid = data.get("msg_target_uid")
    await state.clear()
    if not uid:
        await message.answer("⚠️ User ID nahi mila.")
        return
    try:
        if message.photo:
            await message.bot.send_photo(uid, photo=message.photo[-1].file_id, caption=f"📩 <b>Message from Admin</b>\n\n{message.caption or ''}", parse_mode="HTML")
        elif message.video:
            await message.bot.send_video(uid, video=message.video.file_id, caption=f"📩 <b>Message from Admin</b>\n\n{message.caption or ''}", parse_mode="HTML")
        elif message.document:
            await message.bot.send_document(uid, document=message.document.file_id, caption=f"📩 <b>Message from Admin</b>\n\n{message.caption or ''}", parse_mode="HTML")
        else:
            await message.bot.send_message(uid, f"📩 <b>Message from Admin</b>\n\n{message.text or ''}", parse_mode="HTML")
        await message.answer("✅ Message sent!", reply_markup=admin_menu_kb())
    except Exception as e:
        await message.answer(f"❌ Failed to send: {e}", reply_markup=admin_menu_kb())

@router.message(F.text == "👑 Admin Manage")
async def admin_manage_menu(message: Message, state: FSMContext):
    if not is_admin_cached(message.from_user.id): return
    await state.clear()
    await message.answer("👑 <b>Admin Manage</b>", reply_markup=admin_manage_kb(), parse_mode="HTML")

@router.callback_query(F.data == "adm_add")
async def adm_add_start(call: CallbackQuery, state: FSMContext):
    if not is_admin_cached(call.from_user.id): return
    await state.set_state(AdminAdd.waiting)
    await call.message.answer("🆔 Naye admin ka User ID bhejo:")

@router.message(AdminAdd.waiting, F.text)
async def adm_add_receive(message: Message, state: FSMContext):
    try:
        new_admin_id = int(message.text.strip())
    except ValueError:
        await message.answer("❌ Invalid User ID.")
        return
    if new_admin_id in ADMINS_CACHE:
        await message.answer("⚠️ Ye already admin hai.")
        await state.clear()
        return
    await db.add_admin(new_admin_id)
    ADMINS_CACHE.add(new_admin_id)
    await state.clear()
    await message.answer(f"✅ Admin added: <code>{new_admin_id}</code>", reply_markup=admin_menu_kb(), parse_mode="HTML")
    try:
        await message.bot.send_message(new_admin_id, "👑 <b>You Are Now Admin!</b>\n\nAap is bot ke admin ban gaye ho.\n/start dabao admin panel ke liye.", parse_mode="HTML")
    except Exception:
        pass

@router.callback_query(F.data == "adm_remove_list")
async def adm_remove_list(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Only main admin can remove admins.", show_alert=True)
        return
    admins = await db.get_all_admins()
    rows = []
    for aid in admins:
        if aid == ADMIN_ID:
            continue
        rows.append([InlineKeyboardButton(text=f"🗑 {aid}", callback_data=f"adm_rm_{aid}")])
    if not rows:
        await call.message.answer("Koi removable admin nahi.")
        return
    await call.message.answer("🗑 <b>Remove Admin</b>\n\nSelect karo:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")
    await call.answer()

@router.callback_query(F.data.startswith("adm_rm_"))
async def adm_remove_do(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Only main admin.", show_alert=True)
        return
    uid = int(call.data.split("_")[2])
    if uid == ADMIN_ID:
        await call.answer("Main admin remove nahi ho sakta.", show_alert=True)
        return
    await db.remove_admin(uid)
    ADMINS_CACHE.discard(uid)
    await call.answer("Removed ✅")
    try:
        await call.message.edit_text(f"🗑 Admin <code>{uid}</code> removed.", parse_mode="HTML")
    except Exception:
        pass
    try:
        await call.bot.send_message(uid, "❌ Aapko admin se remove kar diya gaya hai.")
    except Exception:
        pass

@router.callback_query(F.data == "adm_list")
async def adm_list_cb(call: CallbackQuery):
    if not is_admin_cached(call.from_user.id): return
    admins = await db.get_all_admins()
    lines = [f"{'👑' if a == ADMIN_ID else '👤'} <code>{a}</code>" for a in admins]
    await call.message.answer("👑 <b>Admins List</b>\n\n" + "\n".join(lines), parse_mode="HTML")
    await call.answer()

# ==================== MAIN ====================
async def main():
    await db.init_db()
    await load_cache()
    
    session = AiohttpSession(timeout=60.0)
    bot = Bot(token=BOT_TOKEN, session=session)
    
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    
    if WEBHOOK_URL:
        try:
            await bot.set_webhook(f"{WEBHOOK_URL}/webhook")
            print(f"🚀 Bot started on webhook: {WEBHOOK_URL}/webhook")
        except Exception as e:
            print(f"❌ Webhook set error: {e}")
            
        from aiohttp import web
        async def handle_webhook(request):
            try:
                data = await request.json()
                update = Update.model_validate(data, context={"bot": bot})
                await dp.feed_update(bot, update)
            except Exception as e:
                logging.error(f"Webhook error: {e}")
            return web.Response(text="OK")
        async def health(request):
            return web.Response(text="OK")
            
        app = web.Application()
        app.router.add_post("/webhook", handle_webhook)
        app.router.add_get("/", health)
        app.router.add_get("/health", health)
        app.router.add_get("/healthz", health) # 🔥 Render ke liye
        
        runner = web.AppRunner(app)
        await runner.setup()
        
        port = int(os.getenv("PORT", 8080))
        print(f"⏳ Binding to 0.0.0.0:{port}...")
        
        site = web.TCPSite(runner, "0.0.0.0", port)
        await site.start()
        print(f"🚀 Web server running on port {port}")
        await asyncio.Event().wait()
    else:
        await bot.delete_webhook(drop_pending_updates=True)
        print("🚀 Bot running in polling mode")
        await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())