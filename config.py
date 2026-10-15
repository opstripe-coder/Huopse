import os

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))
UPI_ID = os.getenv("UPI_ID", "yourshop@upi")
UPI_NAME = os.getenv("UPI_NAME", "Video Store")
QR_IMAGE = os.getenv("QR_IMAGE", "")
WELCOME_IMAGE = os.getenv("WELCOME_IMAGE", "")
DB_PATH = os.getenv("DB_PATH", "shop.db")