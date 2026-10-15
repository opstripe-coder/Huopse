import asyncio
import json
import logging
import random
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    InputMediaPhoto, InputMediaVideo
)

from config import BOT_TOKEN, ADMIN_ID, UPI_ID, UPI_NAME, QR_IMAGE, WELCOME_IMAGE
import database as db

logging.basicConfig(level=logging.INFO)
router = Router()


# ==================== FSM STATES ====================
class AddVideo(StatesGroup):
    title = State()
    price = State()
    duration = State()
    description = State()
    main_content = State()
    add_demos = State()

class EditVideo(StatesGroup):
    new_value = State()
    new_file = State()
    add_demos_edit = State()

class Broadcast(StatesGroup):
    msg = State()

class ScreenshotUpload(StatesGroup):
    waiting = State()

class PaymentSettings(StatesGroup):
    waiting_value = State()
    waiting_qr = State()
    waiting_welcome = State()
    waiting_welcome_text = State()
    waiting_welcome_media = State()
    waiting_howto_video = State()

class ReportIssue(StatesGroup):
    waiting = State()


# ==================== KEYBOARDS ====================
def user_menu():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📃 My Purchases")],
            [KeyboardButton(text="📖 How to Use"), KeyboardButton(text="📢 Report Issue")],
        ],
        resize_keyboard=True
    )


def admin_menu_kb():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="➕ Add Product"), KeyboardButton(text="📋 Manage Products")],
            [KeyboardButton(text="⏳ Pending Payments"), KeyboardButton(text="📊 Stats")],
            [KeyboardButton(text="💳 Payment Settings"), KeyboardButton(text="📝 Welcome Message")],
            [KeyboardButton(text="🎬 How-to Video"), KeyboardButton(text="📢 Broadcast")],
            [KeyboardButton(text="🔙 Back to User")],
        ],
        resize_keyboard=True
    )


def videos_list_kb(videos):
    rows = []
    for v in videos:
        vid, title, price, duration, _ = v
        dur_text = f" / {duration}" if duration else ""
        rows.append([InlineKeyboardButton(
            text=f"{title} — ₹{price}{dur_text}",
            callback_data=f"view_{vid}"
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def video_view_kb(video_id, owned=False):
    rows = []
    if owned:
        rows.append([InlineKeyboardButton(text="▶️ Watch Now", callback_data=f"watch_{video_id}")])
    else:
        rows.append([InlineKeyboardButton(text="💰 Buy Now", callback_data=f"buy_{video_id}")])
    rows.append([InlineKeyboardButton(text="⬅️ Back", callback_data="back_list")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def payment_sent_kb(order_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📸 I've Paid — Send Screenshot", callback_data=f"paid_{order_id}")]
    ])


def admin_order_kb(order_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Approve", callback_data=f"appr_{order_id}"),
            InlineKeyboardButton(text="❌ Reject", callback_data=f"rej_{order_id}"),
        ]
    ])


def manage_list_kb(videos):
    rows = []
    for v in videos:
        vid, title, price, duration, _ = v
        dur_text = f" / {duration}" if duration else ""
        rows.append([InlineKeyboardButton(
            text=f"#{vid} {title} — ₹{price}{dur_text}",
            callback_data=f"manage_{vid}"
        )])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def manage_product_kb(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Edit Title", callback_data=f"edit_title_{video_id}")],
        [InlineKeyboardButton(text="💰 Edit Price", callback_data=f"edit_price_{video_id}")],
        [InlineKeyboardButton(text="⏳ Edit Duration", callback_data=f"edit_duration_{video_id}")],
        [InlineKeyboardButton(text="📝 Edit Description", callback_data=f"edit_desc_{video_id}")],
        [InlineKeyboardButton(text="🎬 Change Main Content", callback_data=f"edit_main_{video_id}")],
        [InlineKeyboardButton(text="🖼 Manage Demos", callback_data=f"demomanage_{video_id}")],
        [InlineKeyboardButton(text="🗑 Delete Product", callback_data=f"del_{video_id}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data="manage_back")],
    ])


def payment_settings_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Change UPI ID", callback_data="set_upi_id")],
        [InlineKeyboardButton(text="👤 Change UPI Name", callback_data="set_upi_name")],
        [InlineKeyboardButton(text="🖼 Change QR Code", callback_data="set_qr")],
    ])


def demos_manage_kb(video_id):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Add Demos", callback_data=f"demoadd_{video_id}")],
        [InlineKeyboardButton(text="🗑 Remove All Demos", callback_data=f"democlear_{video_id}")],
        [InlineKeyboardButton(text="⬅️ Back", callback_data=f"manage_{video_id}")],
    ])


# ==================== START ====================
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    u = message.from_user
    await db.add_user(u.id, u.username or "", u.first_name or "")

    if u.id == ADMIN_ID:
    s = await db.stats()
    await message.answer(
        f"🛠 <b>ADMIN PANEL</b>\n\n"
        f"👥 Users: <b>{s['users']}</b>\n"
        f"🎬 Products: <b>{s['videos']}</b>\n"
        f"⏳ Pending: <b>{s['pending']}</b>\n"
        f"✅ Approved: <b>{s['approved']}</b>\n"
        f"❌ Rejected: <b>{s['rejected']}</b>\n"
        f"📦 Total Orders: <b>{s['total_orders']}</b>\n"
        f"💰 Revenue: <b>₹{s['revenue']:,}</b>",
        reply_markup=admin_menu_kb(),
        parse_mode="HTML"
    )
    return

    default_welcome = (
        f"👋 Welcome <b>{u.first_name}</b>!\n\n"
        "🎬 Premium videos kharidne ke liye <b>🎬 Videos</b> par click karo."
    )
    welcome_text_template = await db.get_setting("welcome_text", default_welcome)
    welcome_text = welcome_text_template.replace("{name}", u.first_name)

    welcome_video = await db.get_setting("welcome_video", "")
    welcome_image = await db.get_setting("welcome_image", WELCOME_IMAGE)

    if welcome_video:
        try:
            await message.answer_video(
                video=welcome_video,
                caption=welcome_text,
                reply_markup=user_menu(),
                parse_mode="HTML"
            )
        except Exception as e:
            logging.error(f"Welcome video failed: {e}")
            await message.answer(welcome_text, reply_markup=user_menu(), parse_mode="HTML")
    elif welcome_image:
        try:
            await message.answer_photo(
                photo=welcome_image,
                caption=welcome_text,
                reply_markup=user_menu(),
                parse_mode="HTML"
            )
        except Exception as e:
            logging.error(f"Welcome image failed: {e}")
            await message.answer(welcome_text, reply_markup=user_menu(), parse_mode="HTML")
    else:
        await message.answer(welcome_text, reply_markup=user_menu(), parse_mode="HTML")

    videos = await db.get_videos()
    if videos:
        await message.answer(
            f"👋 Hello, <b>{u.first_name}</b>!\n\n"
            f"Choose a plan to get started:",
            reply_markup=videos_list_kb(videos),
            parse_mode="HTML"
        )


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await message.answer("⛔ Access denied.")
        return
    await state.clear()
s = await db.stats()
await message.answer(
    f"🛠 <b>ADMIN PANEL</b>\n\n"
    f"👥 Users: <b>{s['users']}</b>\n"
    f"🎬 Products: <b>{s['videos']}</b>\n"
    f"⏳ Pending: <b>{s['pending']}</b>\n"
    f"✅ Approved: <b>{s['approved']}</b>\n"
    f"❌ Rejected: <b>{s['rejected']}</b>\n"
    f"📦 Total Orders: <b>{s['total_orders']}</b>\n"
    f"💰 Revenue: <b>₹{s['revenue']:,}</b>",
    reply_markup=admin_menu_kb(),
    parse_mode="HTML"
)


@router.message(F.text == "🔙 Back to User")
async def back_user(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("User menu:", reply_markup=user_menu())


# ==================== VIDEOS ====================
@router.message(F.text == "🎬 Videos")
async def list_videos(message: Message):
    videos = await db.get_videos()
    if not videos:
        await message.answer("😕 Abhi koi video available nahi hai.")
        return
    await message.answer(
        "🎬 <b>Available Plans</b>\n\nSelect karo:",
        reply_markup=videos_list_kb(videos),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "back_list")
async def back_list(call: CallbackQuery):
    videos = await db.get_videos()
    await call.message.edit_text(
        "🎬 <b>Available Plans</b>\n\nSelect karo:",
        reply_markup=videos_list_kb(videos),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("view_"))
async def view_video(call: CallbackQuery):
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    if not v:
        await call.answer("Not found", show_alert=True)
        return

    _, title, price, duration, desc, main_type, main_content, demos_json = v
    owned = await db.user_owns_video(call.from_user.id, vid)

    try:
        demos = json.loads(demos_json) if demos_json else []
    except Exception:
        demos = []

    if demos:
        media = []
        for d in demos[:10]:
            if d["type"] == "photo":
                media.append(InputMediaPhoto(media=d["file_id"]))
            elif d["type"] == "video":
                media.append(InputMediaVideo(media=d["file_id"]))
        if media:
            try:
                await call.message.answer_media_group(media=media)
            except Exception as e:
                logging.error(f"Demo album failed: {e}")

    dur_text = f" | ⏳ {duration}" if duration else ""
    caption = (
        f"🎬 <b>{title}</b>\n\n"
        f"📝 {desc or 'No description'}\n\n"
        f"💰 Price: <b>₹{price}</b>{dur_text}\n"
        f"📦 Status: {'✅ Purchased' if owned else '❌ Not purchased'}"
    )

    kb = video_view_kb(vid, owned)
    try:
        await call.message.answer(caption, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logging.error(f"Caption failed: {e}")


@router.callback_query(F.data.startswith("watch_"))
async def watch_video(call: CallbackQuery):
    vid = int(call.data.split("_")[1])
    if not await db.user_owns_video(call.from_user.id, vid):
        await call.answer("Pehle kharidna padega!", show_alert=True)
        return
    v = await db.get_video(vid)
    if not v:
        return
    await send_main_content(call.message, v[5], v[6], v[1])


async def send_main_content(message: Message, main_type, main_content, title):
    try:
        if main_type == "video":
            await message.answer_video(main_content, caption=f"🎬 {title}")
        elif main_type == "file":
            await message.answer_document(main_content, caption=f"📁 {title}")
        elif main_type == "link":
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔗 Open Link", url=main_content)]
            ])
            await message.answer(f"🔗 <b>{title}</b>\n\nNeeche link:", reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        logging.error(f"Send main failed: {e}")
        await message.answer("⚠️ Content bhejne me error.")


# ==================== BUY FLOW ====================
@router.callback_query(F.data.startswith("buy_"))
async def buy_video(call: CallbackQuery):
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    if not v:
        await call.answer("Not found", show_alert=True)
        return
    if await db.user_owns_video(call.from_user.id, vid):
        await call.answer("Already purchased!", show_alert=True)
        return

    title = v[1]
    price = v[2]
    order_id = await db.create_order(call.from_user.id, vid)

    qr_image = await db.get_setting("qr_image", QR_IMAGE)
    upi_id = await db.get_setting("upi_id", UPI_ID)
    upi_name = await db.get_setting("upi_name", UPI_NAME)

    payment_text = (
        f"🧾 <b>Order #{order_id}</b>\n\n"
        f"🎬 {title}\n"
        f"💰 Amount: <b>₹{price}</b>\n\n"
        f"📲 <b>Payment Details</b>\n"
        f"UPI ID: <code>{upi_id}</code>\n"
        f"Name: {upi_name}\n\n"
        f"⚠️ <b>Steps:</b>\n"
        f"1. QR scan karo ya UPI ID pe pay karo\n"
        f"2. Payment ka <b>screenshot</b> lo\n"
        f"3. Neeche button dabao aur screenshot bhejo\n"
        f"4. Admin verify karega\n"
        f"5. Approve hone par video unlock ✅"
    )

    if qr_image:
        try:
            await call.message.answer_photo(
                photo=qr_image,
                caption=payment_text,
                reply_markup=payment_sent_kb(order_id),
                parse_mode="HTML"
            )
            await call.message.delete()
        except Exception as e:
            logging.error(f"QR image failed: {e}")
            await call.message.edit_text(payment_text, reply_markup=payment_sent_kb(order_id), parse_mode="HTML")
    else:
        await call.message.edit_text(payment_text, reply_markup=payment_sent_kb(order_id), parse_mode="HTML")

    try:
        await call.bot.send_message(
            ADMIN_ID,
            f"🆕 <b>New Order</b>\n\n"
            f"👤 {call.from_user.full_name}\n"
            f"🔗 @{call.from_user.username or '—'}\n"
            f"🆔 <code>{call.from_user.id}</code>\n"
            f"🎬 {title}\n"
            f"💰 ₹{price}\n"
            f"🧾 Order: <code>#{order_id}</code>",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.error(f"Admin notify failed: {e}")


@router.callback_query(F.data.startswith("paid_"))
async def paid_clicked(call: CallbackQuery, state: FSMContext):
    order_id = int(call.data.split("_")[1])
    await state.update_data(screenshot_order=order_id)
    await state.set_state(ScreenshotUpload.waiting)
    await call.message.answer(
        f"📸 Order <b>#{order_id}</b> ka payment <b>screenshot</b> bhejo.\n\n"
        f"(Cancel ke liye /cancel)",
        parse_mode="HTML"
    )
    await call.answer()


@router.message(ScreenshotUpload.waiting, Command("cancel"))
async def cancel_screenshot(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled.", reply_markup=user_menu())


@router.message(ScreenshotUpload.waiting, F.photo)
async def receive_screenshot(message: Message, state: FSMContext):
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
    _, user_id, video_id, _, _ = order
    v = await db.get_video(video_id)

    await message.answer(
        f"✅ Screenshot received for Order <b>#{order_id}</b>!\n\n"
        f"⏳ Admin verify karega. Approve hone par notification milega.",
        parse_mode="HTML",
        reply_markup=user_menu()
    )

    try:
        await message.bot.send_photo(
            ADMIN_ID,
            photo=file_id,
            caption=(
                f"📸 <b>Payment Screenshot</b>\n\n"
                f"🧾 Order: <code>#{order_id}</code>\n"
                f"👤 {message.from_user.full_name}\n"
                f"🔗 @{message.from_user.username or '—'}\n"
                f"🆔 <code>{message.from_user.id}</code>\n"
                f"🎬 {v[1]}\n"
                f"💰 ₹{v[2]}\n\n"
                f"⚠️ Verify karke Approve/Reject karo."
            ),
            reply_markup=admin_order_kb(order_id),
            parse_mode="HTML"
        )
    except Exception as e:
        logging.error(f"Admin forward failed: {e}")


@router.message(ScreenshotUpload.waiting)
async def wrong_screenshot(message: Message):
    await message.answer("❌ Sirf photo bhejo (screenshot).")


# ==================== MY PURCHASES ====================
@router.message(F.text == "📃 My Purchases")
async def my_purchases(message: Message):
    videos = await db.get_videos()
    owned = [v for v in videos if await db.user_owns_video(message.from_user.id, v[0])]
    if not owned:
        await message.answer("📭 Abhi tak kuch nahi kharida.")
        return
    rows = [[InlineKeyboardButton(text=f"▶️ {v[1]}", callback_data=f"watch_{v[0]}")] for v in owned]
    await message.answer(
        "📦 <b>Your Purchases</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML"
    )


# ==================== HELP / HOW TO / REPORT ====================
@router.message(F.text == "ℹ️ Help")
async def help_user(message: Message):
    await message.answer(
        "ℹ️ <b>Help</b>\n\n"
        "1️⃣ 🎬 Videos\n"
        "2️⃣ Plan select karo\n"
        "3️⃣ Demo dekho (album me)\n"
        "4️⃣ 💰 Buy Now\n"
        "5️⃣ QR/UPI se pay karo\n"
        "6️⃣ 📸 Screenshot bhejo\n"
        "7️⃣ ✅ Approve → video unlock\n\n"
        f"Koi dikkat? Admin: <code>{ADMIN_ID}</code>",
        parse_mode="HTML"
    )


@router.message(F.text == "📖 How to Use")
async def how_to_use(message: Message):
    howto_video = await db.get_setting("howto_video", "")
    caption = (
        "📖 <b>How to Use</b>\n\n"
        "1️⃣ <b>Browse Plans</b> — Choose from our VIP plans\n"
        "2️⃣ <b>Buy Plan</b> — Confirm purchase using your Upi Payment\n"
        "3️⃣ <b>Get Access</b> — Receive your private Videos &amp; channel invite instantly\n\n"
        "💡 <b>Rs Rate:</b> ₹1 = 1 Rs\n\n"
        "❓ <b>Need help?</b> Use Report Issue to contact us."
    )
    if howto_video:
        try:
            await message.answer_video(howto_video, caption=caption, parse_mode="HTML")
            return
        except Exception as e:
            logging.error(f"How-to video failed: {e}")
    await message.answer(caption, parse_mode="HTML")


@router.message(F.text == "📢 Report Issue")
async def report_issue(message: Message, state: FSMContext):
    await state.set_state(ReportIssue.waiting)
    cancel_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Cancel", callback_data="cancel_report")]
    ])
    await message.answer(
        "🚨 <b>Report an Issue</b>\n\n"
        "Please describe your issue or send a screenshot.\n"
        "We'll get back to you as soon as possible.",
        reply_markup=cancel_kb,
        parse_mode="HTML"
    )


@router.callback_query(F.data == "cancel_report")
async def cancel_report(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text("❌ Report cancelled.")
    await call.answer()


@router.message(ReportIssue.waiting, Command("cancel"))
async def cancel_report_cmd(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Report cancelled.")


@router.message(ReportIssue.waiting)
async def receive_report(message: Message, state: FSMContext):
    await state.clear()
    ticket_num = random.randint(10000, 99999)
    try:
        if message.photo:
            await message.bot.send_photo(
                ADMIN_ID,
                photo=message.photo[-1].file_id,
                caption=(
                    f"🚨 <b>New Report</b>\n\n"
                    f"🆔 Ticket: <code>#{ticket_num}</code>\n"
                    f"👤 {message.from_user.full_name}\n"
                    f"🔗 @{message.from_user.username or '—'}\n"
                    f"🆔 <code>{message.from_user.id}</code>\n\n"
                    f"📝 {message.caption or 'No text'}"
                ),
                parse_mode="HTML"
            )
        else:
            await message.bot.send_message(
                ADMIN_ID,
                f"🚨 <b>New Report</b>\n\n"
                f"🆔 Ticket: <code>#{ticket_num}</code>\n"
                f"👤 {message.from_user.full_name}\n"
                f"🔗 @{message.from_user.username or '—'}\n"
                f"🆔 <code>{message.from_user.id}</code>\n\n"
                f"📝 {message.text or 'No text'}",
                parse_mode="HTML"
            )
    except Exception as e:
        logging.error(f"Report forward failed: {e}")
    await message.answer(
        f"✅ <b>Report Submitted!</b>\n\n"
        f"🆔 Ticket #{ticket_num}\n"
        f"⏳ We'll review and respond soon.",
        parse_mode="HTML"
    )


# ==================== ADMIN: APPROVE / REJECT ====================
@router.callback_query(F.data.startswith("appr_"))
async def approve(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Only admin", show_alert=True)
        return
    oid = int(call.data.split("_")[1])
    o = await db.get_order(oid)
    if not o:
        return
    _, uid, vid, status, _ = o
    if status == "approved":
        await call.answer("Already approved", show_alert=True)
        return
    await db.approve_order(oid)
    v = await db.get_video(vid)

    try:
        await call.message.edit_caption(
            caption=(call.message.caption or "") + "\n\n✅ <b>APPROVED</b>",
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    try:
        await call.bot.send_message(
            uid,
            f"✅ <b>Order #{oid} Approved!</b>\n\n"
            f"🎬 {v[1]} ab aapka hai.\n"
            f"📦 <b>My Purchases</b> me jaake watch karo.",
            parse_mode="HTML",
            reply_markup=user_menu()
        )
        await send_main_content(call.bot, v[5], v[6], v[1])
    except Exception as e:
        logging.error(f"User notify failed: {e}")
    await call.answer("Approved ✅")


@router.callback_query(F.data.startswith("rej_"))
async def reject(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Only admin", show_alert=True)
        return
    oid = int(call.data.split("_")[1])
    o = await db.get_order(oid)
    if not o:
        return
    _, uid, vid, _, _ = o
    await db.reject_order(oid)

    try:
        await call.message.edit_caption(
            caption=(call.message.caption or "") + "\n\n❌ <b>REJECTED</b>",
            parse_mode="HTML",
            reply_markup=None
        )
    except Exception:
        pass

    try:
        await call.bot.send_message(
            uid,
            f"❌ <b>Order #{oid} Rejected</b>\n\n"
            f"Payment verify nahi hua. Admin se contact karo: <code>{ADMIN_ID}</code>",
            parse_mode="HTML"
        )
    except Exception as e:
        logging.error(e)
    await call.answer("Rejected ❌")


@router.message(F.text == "⏳ Pending Payments")
async def pending_payments(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    rows = await db.pending_orders()
    if not rows:
        await message.answer("✅ Koi pending payment nahi.")
        return
    for oid, uid, vid in rows:
        v = await db.get_video(vid)
        o = await db.get_order(oid)
        if o and o[4]:
            try:
                await message.bot.send_photo(
                    ADMIN_ID,
                    photo=o[4],
                    caption=(
                        f"🧾 Order <code>#{oid}</code>\n"
                        f"👤 <code>{uid}</code>\n"
                        f"🎬 {v[1]}\n💰 ₹{v[2]}"
                    ),
                    reply_markup=admin_order_kb(oid),
                    parse_mode="HTML"
                )
            except Exception as e:
                logging.error(e)
    await message.answer(f"📋 {len(rows)} pending bheje.")


# ==================== ADMIN: PAYMENT SETTINGS ====================
@router.message(F.text == "💳 Payment Settings")
async def payment_settings(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    upi_id = await db.get_setting("upi_id", UPI_ID)
    upi_name = await db.get_setting("upi_name", UPI_NAME)
    qr_set = "✅ Set" if await db.get_setting("qr_image", QR_IMAGE) else "❌ Not set"
    await message.answer(
        f"💳 <b>Payment Settings</b>\n\n"
        f"UPI ID: <code>{upi_id}</code>\n"
        f"Name: {upi_name}\n"
        f"QR: {qr_set}\n\n"
        f"Kya change karna hai?",
        reply_markup=payment_settings_kb(),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "set_upi_id")
async def set_upi_id_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.update_data(setting_key="upi_id")
    await state.set_state(PaymentSettings.waiting_value)
    await call.message.answer("✏️ Nayi UPI ID bhejo:")


@router.callback_query(F.data == "set_upi_name")
async def set_upi_name_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.update_data(setting_key="upi_name")
    await state.set_state(PaymentSettings.waiting_value)
    await call.message.answer("👤 Naya UPI Name bhejo:")


@router.callback_query(F.data == "set_qr")
async def set_qr_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.set_state(PaymentSettings.waiting_qr)
    await call.message.answer("🖼 QR code ki image bhejo:")


@router.message(PaymentSettings.waiting_value)
async def save_payment_value(message: Message, state: FSMContext):
    data = await state.get_data()
    key = data.get("setting_key")
    if key:
        await db.set_setting(key, message.text.strip())
        await state.clear()
        label = "UPI ID" if key == "upi_id" else "UPI Name"
        await message.answer(f"✅ {label} updated!", reply_markup=admin_menu_kb())


@router.message(PaymentSettings.waiting_qr, F.photo)
async def save_qr(message: Message, state: FSMContext):
    file_id = message.photo[-1].file_id
    await db.set_setting("qr_image", file_id)
    await state.clear()
    await message.answer("✅ QR Code set ho gaya!", reply_markup=admin_menu_kb())


# ==================== ADMIN: WELCOME MESSAGE ====================
@router.message(F.text == "📝 Welcome Message")
async def welcome_settings_menu(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()

    current_text = await db.get_setting("welcome_text", "Default (not set)")
    has_image = "✅ Set" if await db.get_setting("welcome_image") else "❌ Not set"
    has_video = "✅ Set" if await db.get_setting("welcome_video") else "❌ Not set"

    await message.answer(
        f"📝 <b>Welcome Settings</b>\n\n"
        f"<b>Current text:</b>\n<code>{current_text}</code>\n\n"
        f"🖼 Image: {has_image}\n"
        f"🎬 Video: {has_video}\n\n"
        f"<b>Kya change karna hai?</b>\n"
        f"💡 <code>{{name}}</code> likhne se user ka naam aayega.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Change Text", callback_data="welcome_text_set")],
            [InlineKeyboardButton(text="🖼 Set Image", callback_data="welcome_img_set")],
            [InlineKeyboardButton(text="🎬 Set Video", callback_data="welcome_vid_set")],
            [InlineKeyboardButton(text="🗑 Remove Image", callback_data="welcome_img_del")],
            [InlineKeyboardButton(text="🗑 Remove Video", callback_data="welcome_vid_del")],
        ]),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "welcome_text_set")
async def welcome_text_set(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.set_state(PaymentSettings.waiting_welcome_text)
    await call.message.answer("✏️ Naya welcome text bhejo:\n(Cancel ke liye /cancel)")


@router.callback_query(F.data == "welcome_img_set")
async def welcome_img_set(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.set_state(PaymentSettings.waiting_welcome_media)
    await call.message.answer("🖼 Welcome image bhejo:\n(Cancel ke liye /cancel)")


@router.callback_query(F.data == "welcome_vid_set")
async def welcome_vid_set(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.set_state(PaymentSettings.waiting_welcome_media)
    await call.message.answer("🎬 Welcome video bhejo:\n(Cancel ke liye /cancel)")


@router.callback_query(F.data == "welcome_img_del")
async def welcome_img_del(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    await db.set_setting("welcome_image", "")
    await call.message.answer("🗑 Welcome image removed!")


@router.callback_query(F.data == "welcome_vid_del")
async def welcome_vid_del(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    await db.set_setting("welcome_video", "")
    await call.message.answer("🗑 Welcome video removed!")


@router.message(PaymentSettings.waiting_welcome_text, Command("cancel"))
async def cancel_welcome_text(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled.", reply_markup=admin_menu_kb())


@router.message(PaymentSettings.waiting_welcome_text, F.text)
async def save_welcome_text(message: Message, state: FSMContext):
    await db.set_setting("welcome_text", message.text)
    await state.clear()
    await message.answer(
        f"✅ Welcome text updated!\n\n{message.text}",
        reply_markup=admin_menu_kb()
    )


@router.message(PaymentSettings.waiting_welcome_media, Command("cancel"))
async def cancel_welcome_media(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled.", reply_markup=admin_menu_kb())


@router.message(PaymentSettings.waiting_welcome_media, F.photo)
async def save_welcome_image(message: Message, state: FSMContext):
    file_id = message.photo[-1].file_id
    await db.set_setting("welcome_image", file_id)
    await db.set_setting("welcome_video", "")
    await state.clear()
    await message.answer("✅ Welcome image set ho gayi!", reply_markup=admin_menu_kb())


@router.message(PaymentSettings.waiting_welcome_media, F.video)
async def save_welcome_video(message: Message, state: FSMContext):
    file_id = message.video.file_id
    await db.set_setting("welcome_video", file_id)
    await db.set_setting("welcome_image", "")
    await state.clear()
    await message.answer("✅ Welcome video set ho gaya!", reply_markup=admin_menu_kb())


# ==================== ADMIN: HOW-TO VIDEO ====================
@router.message(F.text == "🎬 How-to Video")
async def howto_video_menu(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    current = "✅ Set" if await db.get_setting("howto_video") else "❌ Not set"
    await message.answer(
        f"🎬 <b>How-to Video Settings</b>\n\n"
        f"Current: {current}\n\n"
        f"Kya karna hai?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎬 Set/Change Video", callback_data="howto_set")],
            [InlineKeyboardButton(text="🗑 Remove Video", callback_data="howto_del")],
        ]),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "howto_set")
async def howto_set(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    await state.set_state(PaymentSettings.waiting_howto_video)
    await call.message.answer("🎬 How-to video bhejo:\n(Cancel ke liye /cancel)")


@router.callback_query(F.data == "howto_del")
async def howto_del(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    await db.set_setting("howto_video", "")
    await call.message.answer("🗑 How-to video removed!")


@router.message(PaymentSettings.waiting_howto_video, Command("cancel"))
async def cancel_howto(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Cancelled.", reply_markup=admin_menu_kb())


@router.message(PaymentSettings.waiting_howto_video, F.video)
async def save_howto_video(message: Message, state: FSMContext):
    await db.set_setting("howto_video", message.video.file_id)
    await state.clear()
    await message.answer("✅ How-to video set ho gayi!", reply_markup=admin_menu_kb())


# ==================== ADMIN: ADD PRODUCT ====================
@router.message(F.text == "➕ Add Product")
async def add_start(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await state.set_state(AddVideo.title)
    await message.answer("📝 Product <b>title</b> bhejo:", parse_mode="HTML")


@router.message(AddVideo.title)
async def add_title(message: Message, state: FSMContext):
    await state.update_data(title=message.text)
    await state.set_state(AddVideo.price)
    await message.answer("💰 <b>Price</b> (sirf number):", parse_mode="HTML")


@router.message(AddVideo.price)
async def add_price(message: Message, state: FSMContext):
    if not message.text.isdigit():
        await message.answer("❌ Sirf number bhejo.")
        return
    await state.update_data(price=int(message.text))
    await state.set_state(AddVideo.duration)
    await message.answer("⏳ <b>Duration</b> bhejo (jaise 60d, 30d, ya /skip):", parse_mode="HTML")


@router.message(AddVideo.duration, Command("skip"))
async def skip_duration(message: Message, state: FSMContext):
    await state.update_data(duration="")
    await state.set_state(AddVideo.description)
    await message.answer("📝 <b>Description</b> bhejo (ya /skip):", parse_mode="HTML")


@router.message(AddVideo.duration)
async def add_duration(message: Message, state: FSMContext):
    await state.update_data(duration=message.text.strip())
    await state.set_state(AddVideo.description)
    await message.answer("📝 <b>Description</b> bhejo (ya /skip):", parse_mode="HTML")


@router.message(AddVideo.description, Command("skip"))
async def skip_desc(message: Message, state: FSMContext):
    await state.update_data(description="")
    await state.set_state(AddVideo.main_content)
    await message.answer(
        "🎬 Ab <b>main content</b> bhejo:\n\n"
        "• Video → video file\n"
        "• File → document\n"
        "• Link → URL type karo",
        parse_mode="HTML"
    )


@router.message(AddVideo.description)
async def add_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await state.set_state(AddVideo.main_content)
    await message.answer(
        "🎬 Ab <b>main content</b> bhejo:\n\n"
        "• Video → video file\n"
        "• File → document\n"
        "• Link → URL type karo",
        parse_mode="HTML"
    )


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
    await message.answer(
        "🖼 Ab <b>demo images/videos</b> bhejo (ek-ek karke).\n\n"
        "Jab sab bhej do, <b>✅ Done</b> likho.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="✅ Done")]],
            resize_keyboard=True
        ),
        parse_mode="HTML"
    )


@router.message(AddVideo.add_demos, F.photo)
async def add_demo_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "photo", "file_id": message.photo[-1].file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total). Aur bhejo ya Done dabao.")


@router.message(AddVideo.add_demos, F.video)
async def add_demo_video(message: Message, state: FSMContext):
    data = await state.get_data()
    demos = data.get("demos", [])
    demos.append({"type": "video", "file_id": message.video.file_id})
    await state.update_data(demos=demos)
    await message.answer(f"✅ Demo add hua ({len(demos)} total). Aur bhejo ya Done dabao.")


@router.message(AddVideo.add_demos, F.text == "✅ Done")
async def finish_demos(message: Message, state: FSMContext):
    d = await state.get_data()
    vid = await db.add_video(
        d["title"], d["price"], d["main_content"],
        duration=d.get("duration", ""),
        description=d.get("description", ""),
        main_type=d.get("main_type", "video"),
        demos=d.get("demos", [])
    )
    await state.clear()
    await message.answer(
        f"✅ <b>Product Added!</b>\n\n"
        f"🆔 #{vid}\n"
        f"🎬 {d['title']}\n"
        f"💰 ₹{d['price']}\n"
        f"⏳ {d.get('duration') or '—'}\n"
        f"🖼 Demos: {len(d.get('demos', []))}",
        reply_markup=admin_menu_kb(),
        parse_mode="HTML"
    )


# ==================== ADMIN: MANAGE PRODUCTS ====================
@router.message(F.text == "📋 Manage Products")
async def manage_products(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    videos = await db.get_videos()
    if not videos:
        await message.answer("Koi product nahi.")
        return
    await message.answer(
        "📋 <b>Manage Products</b>",
        reply_markup=manage_list_kb(videos),
        parse_mode="HTML"
    )


@router.callback_query(F.data == "manage_back")
async def manage_back(call: CallbackQuery):
    videos = await db.get_videos()
    await call.message.edit_text(
        "📋 <b>Manage Products</b>",
        reply_markup=manage_list_kb(videos),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("manage_"))
async def manage_single(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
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
    await call.message.edit_text(
        f"📦 <b>Product #{vid}</b>\n\n"
        f"📌 {title}\n💰 ₹{price}\n"
        f"⏳ {duration or '—'}\n"
        f"📝 {desc or '—'}\n"
        f"🎬 Main: {main_type}\n"
        f"🖼 Demos: {len(demos)}",
        reply_markup=manage_product_kb(vid),
        parse_mode="HTML"
    )


# ==================== ADMIN: EDIT FIELDS ====================
@router.callback_query(F.data.startswith("edit_title_"))
async def edit_title(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[2])
    await state.update_data(edit_vid=vid, edit_field="title")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("✏️ Naya title bhejo:")


@router.callback_query(F.data.startswith("edit_price_"))
async def edit_price(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[2])
    await state.update_data(edit_vid=vid, edit_field="price")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("💰 Naya price (number):")


@router.callback_query(F.data.startswith("edit_duration_"))
async def edit_duration(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[2])
    await state.update_data(edit_vid=vid, edit_field="duration")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("⏳ Nayi duration bhejo (jaise 60d):")


@router.callback_query(F.data.startswith("edit_desc_"))
async def edit_desc(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[2])
    await state.update_data(edit_vid=vid, edit_field="description")
    await state.set_state(EditVideo.new_value)
    await call.message.answer("📝 Nayi description:")


@router.message(EditVideo.new_value)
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


# ==================== ADMIN: CHANGE MAIN CONTENT ====================
@router.callback_query(F.data.startswith("edit_main_"))
async def edit_main_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[2])
    await state.update_data(edit_vid=vid)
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
        await message.answer("❌ Link http:// ya https:// se shuru hona chahiye.")
        return
    d = await state.get_data()
    await db.update_video_field(d["edit_vid"], "main_type", "link")
    await db.update_video_field(d["edit_vid"], "main_content", text)
    await state.clear()
    await message.answer("✅ Main link updated!", reply_markup=admin_menu_kb())


# ==================== ADMIN: MANAGE DEMOS ====================
@router.callback_query(F.data.startswith("demomanage_"))
async def manage_demos(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    if not v:
        return
    try:
        demos = json.loads(v[7]) if v[7] else []
    except Exception:
        demos = []
    await call.message.edit_text(
        f"🖼 <b>Demos for #{vid}</b>\n\nTotal: {len(demos)}",
        reply_markup=demos_manage_kb(vid),
        parse_mode="HTML"
    )


@router.callback_query(F.data.startswith("demoadd_"))
async def add_demos_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[1])
    v = await db.get_video(vid)
    try:
        existing = json.loads(v[7]) if v[7] else []
    except Exception:
        existing = []
    await state.update_data(edit_vid=vid, demos=existing)
    await state.set_state(EditVideo.add_demos_edit)
    await call.message.answer(
        "🖼 Naye demo images/videos bhejo. Done dabao jab khatam ho.",
        reply_markup=ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="✅ Done")]],
            resize_keyboard=True
        )
    )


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
    vid = d.get("edit_vid")
    demos = d.get("demos", [])
    await db.update_video_field(vid, "demos", json.dumps(demos))
    await state.clear()
    await message.answer(
        f"✅ Demos updated! Total: {len(demos)}",
        reply_markup=admin_menu_kb()
    )


@router.callback_query(F.data.startswith("democlear_"))
async def clear_demos(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[1])
    await db.update_video_field(vid, "demos", "[]")
    await call.message.edit_text("🗑 Saare demos hata diye.", reply_markup=None)
    await call.bot.send_message(ADMIN_ID, "Admin menu:", reply_markup=admin_menu_kb())


# ==================== ADMIN: DELETE PRODUCT ====================
@router.callback_query(F.data.startswith("del_"))
async def del_product(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        return
    vid = int(call.data.split("_")[1])
    await db.delete_video(vid)
    await call.message.edit_text(f"🗑 Product #{vid} delete ho gaya.")
    await call.bot.send_message(ADMIN_ID, "Admin menu:", reply_markup=admin_menu_kb())


# ==================== ADMIN: STATS ====================
@router.message(F.text == "📊 Stats")
async def stats_cmd(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    s = await db.stats()
    await message.answer(
        f"📊 <b>Bot Statistics</b>\n\n"
        f"👥 Total Users: <b>{s['users']}</b>\n"
        f"📦 Total Orders: <b>{s['total_orders']}</b>\n"
        f"✅ Approved: <b>{s['approved']}</b>\n"
        f"⏳ Pending: <b>{s['pending']}</b>\n"
        f"❌ Rejected: <b>{s['rejected']}</b>\n\n"
        f"💰 Total Revenue: <b>₹{s['revenue']:,}</b>\n\n"
        f"🎁 Products: <b>{s['videos']}</b> (Active: <b>{s['videos']}</b>)",
        parse_mode="HTML"
    )


# ==================== ADMIN: BROADCAST ====================
@router.message(F.text == "📢 Broadcast")
async def bc_start(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.set_state(Broadcast.msg)
    await message.answer("📢 Broadcast message bhejo (text/photo/video):")


@router.message(Broadcast.msg)
async def bc_send(message: Message, state: FSMContext):
    users = await db.all_users()
    ok = fail = 0
    for uid in users:
        try:
            await message.copy_to(uid)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await state.clear()
    await message.answer(
        f"✅ Sent: {ok}\n❌ Failed: {fail}",
        reply_markup=admin_menu_kb()
    )


# ==================== MAIN ====================
def main():
    asyncio.run(db.init_db())

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    WEBHOOK_URL = os.getenv("WEBHOOK_URL", "")
    PORT = int(os.getenv("PORT", 8080))

    from aiohttp import web
    from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

    async def set_webhook_on_start():
        await bot.set_webhook(f"{WEBHOOK_URL}/webhook")
        print(f"🚀 Bot started on webhook: {WEBHOOK_URL}/webhook")
        await bot.session.close()

    app = web.Application()
    handler = SimpleRequestHandler(dispatcher=dp, bot=bot)
    handler.register(app, path="/webhook")
    setup_application(app, dp, bot=bot)

    async def health(request):
        return web.Response(text="OK")

    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    asyncio.run(set_webhook_on_start())

    print(f"🌐 Server starting on port {PORT}")
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()