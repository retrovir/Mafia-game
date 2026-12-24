import importlib.util
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
import telebot

# Ensure logs show up immediately on cloud hosting panels
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError("❌ BOT_TOKEN is missing! Set it in .env or your panel's Environment Variables.")

# ==================== FLASK KEEP-ALIVE SERVER ====================
app = Flask(__name__)


@app.route("/")
def home():
    return "🎭 Telegram Mafia Bot is online!"


def run_web_server():
    port = int(os.getenv("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


# ==================== BOT INIT ====================
bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML", threaded=True, num_threads=4)
BOT_USERNAME = ""


def parse_command(text):
    """Parse '/cmd@bot arg1 arg2' -> (cmd_lower, target_bot_lower, args_list)."""
    if not text:
        return None, None, []
    text = text.strip()
    if not text.startswith("/"):
        return None, None, []
    parts = text.split()
    head = parts[0][1:]
    if "@" in head:
        cmd, target = head.split("@", 1)
    else:
        cmd, target = head, ""
    return cmd.lower(), target.lower(), parts[1:]


# ==================== BUILT-IN /ping ====================
@bot.message_handler(func=lambda m: bool(m.text and m.text.strip().lower().startswith("/ping")))
def handle_ping(message):
    cmd, target, _ = parse_command(message.text)
    if cmd != "ping" or (target and BOT_USERNAME and target != BOT_USERNAME):
        return
    try:
        start = time.perf_counter()
        sent = bot.reply_to(message, "Testing latency...")
        latency_ms = int((time.perf_counter() - start) * 1000)
        bot.edit_message_text(
            f"🏓 <b>Pong!</b>\nSpeed: <code>{latency_ms}ms</code>",
            chat_id=sent.chat.id,
            message_id=sent.message_id,
        )
    except Exception as err:
        print(f"❌ /ping error: {err}", flush=True)


# ==================== PLUGIN LOADER (DIRECT FILE PATH) ====================
# Loads every plugins/*.py directly without relying on sys.path or __init__.py
def load_plugins(bot_username):
    plugins_dir = Path(__file__).resolve().parent / "plugins"
    plugins_dir.mkdir(exist_ok=True)

    for path in sorted(plugins_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"plugin_{path.stem}", str(path))
            if spec is None or spec.loader is None:
                print(f"⚠️ Could not create loader spec for {path.name}", flush=True)
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "register") and callable(mod.register):
                mod.register(bot, bot_username)
                print(f"🔌 Loaded Plugin: {path.stem}", flush=True)
            else:
                print(f"⚠️ Skipped {path.name}: missing register(bot, bot_username)", flush=True)
        except Exception:
            print(f"❌ Failed to load plugin {path.name}:", flush=True)
            traceback.print_exc()


if __name__ == "__main__":
    threading.Thread(target=run_web_server, daemon=True).start()
    print("🌐 Keep-alive web server started.", flush=True)

    try:
        bot.remove_webhook()
    except Exception:
        pass

    me = bot.get_me()
    BOT_USERNAME = (me.username or "").lower()
    print(f"✅ Connected as @{me.username} (ID: {me.id})", flush=True)

    load_plugins(BOT_USERNAME)
    print("🎭 Mafia Bot is ready and listening!", flush=True)

    bot.infinity_polling(
        timeout=20,
        long_polling_timeout=20,
        skip_pending=True,
        allowed_updates=["message", "callback_query"],
    )
    