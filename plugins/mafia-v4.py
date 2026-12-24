import json
import random
import threading
import time
from pathlib import Path
from telebot import types

DATA_FILE = Path(__file__).resolve().parent.parent / "mafia_data.json"
LOCK = threading.RLock()
OWNER_ID = (ur user id of telegram)
AUTO_VOTE_SECONDS = 120  # 2 minutes

# Active games keyed by group chat_id (int)
GAMES = {}

# 15 creative villager titles (pure flavor, zero extra abilities)
VILLAGER_TITLES = [
    "🏺 Potter",
    "🥖 Baker",
    "⚒️ Blacksmith",
    "🌾 Farmer",
    "🪵 Carpenter",
    "🧶 Weaver",
    "🎣 Fisherman",
    "🕯️ Lantern Maker",
    "🎻 Bard",
    "📚 Librarian",
    "🍵 Tea Seller",
    "👞 Cobbler",
    "🕰️ Watchmaker",
    "🌸 Florist",
    "🗝️ Watchman",
    "🤡 Village Fool",
    "🔮 Fake Fortune Teller",
    "🍺 Tavern Drunk",
    "🧙 Soup Wizard",
    "🦆 Duck Whisperer",
    "💤 Professional Napper",
    "🧄 Garlic Hoarder",
    "🐸 Frog Collector",
    "🥸 Suspicious Mustache Guy",
    "🧻 Toilet Paper Merchant",
    "🧀 Cheese Smuggler",
    "🪑 Chair Inspector",
    "🌙 Sleepwalker",
    "🪙 Tax Collector",
    "🎺 Midnight Trumpeter",
]

# Dramatic rotating group messages
NIGHT_INTROS = [
    "🌑 Darkness swallows the village. Lock your doors—someone is hunting tonight...",
    "🌙 Shadows creep down the cobblestone streets. Mafia and Doctor, check your PMs.",
    "🦇 The lanterns flicker out one by one. Tonight, nobody is truly safe.",
]

MORNING_SAVED_LINES = [
    "🌅 Dawn breaks—someone heard footsteps and a scream, but the <b>Doctor</b> intervened just in time! Nobody died.",
    "☀️ A narrow escape! The Mafia struck in the dark, yet the <b>Doctor</b> pulled the victim back from the brink.",
]

MORNING_KILL_LINES = [
    "🌅 A chilling silence hangs over the square... 💀 {name} was found lifeless at dawn!",
    "🚨 Bells ring across the village! 💀 {name} did not survive the night.",
]

VOTE_START_LINES = [
    "🔥 Whispers turn into accusations. It's time to point fingers—check your PM and cast your vote!",
    "⚖️ The village gathers in silence. One of you is hiding blood on their hands. Vote in PM now!",
]


# ==================== PERSISTENT STORAGE ====================
def load_data():
    if DATA_FILE.exists():
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                data.setdefault("chats", {})
                data.setdefault("known_users", [])
                data.setdefault("known_groups", [])
                data.setdefault("relay_messages", {})
                data.setdefault("owner_inbox", {})
                return data
        except Exception:
            pass
    return {
        "chats": {},
        "known_users": [],
        "known_groups": [],
        "relay_messages": {},
        "owner_inbox": {},
    }


def save_data(data):
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"⚠️ Failed to save mafia_data.json: {e}", flush=True)


def track_peer(chat_id=None, user_id=None):
    """Record users and groups so you know where the bot has been used."""
    with LOCK:
        data = load_data()
        changed = False
        if user_id is not None and user_id not in data["known_users"]:
            data["known_users"].append(user_id)
            changed = True
        if chat_id is not None and chat_id < 0 and chat_id not in data["known_groups"]:
            data["known_groups"].append(chat_id)
            changed = True
        if changed:
            save_data(data)


def get_chat_cfg(chat_id):
    data = load_data()
    cid = str(chat_id)
    if cid not in data["chats"]:
        data["chats"][cid] = {
            "mayor_mode": False,
            "mafia_history": {},
            "doctor_history": {},
            "mayor_history": {},
        }
        save_data(data)
    return data, data["chats"][cid]


def save_relay_sent(target_chat_id, sent_msg_id):
    """Save a bot message sent by the owner via /say or /dm so replies route back."""
    with LOCK:
        data = load_data()
        key = f"{target_chat_id}:{sent_msg_id}"
        data["relay_messages"][key] = int(target_chat_id)
        # Keep the map bounded so JSON doesn't grow forever
        if len(data["relay_messages"]) > 1000:
            oldest_key = next(iter(data["relay_messages"]))
            data["relay_messages"].pop(oldest_key, None)
        save_data(data)


def save_owner_inbox_map(owner_msg_id, target_chat_id, reply_to_msg_id):
    """Save forwarded user reply in owner PM so owner can swipe-reply back."""
    with LOCK:
        data = load_data()
        data["owner_inbox"][str(owner_msg_id)] = {
            "target_chat_id": int(target_chat_id),
            "reply_to_msg_id": int(reply_to_msg_id),
        }
        if len(data["owner_inbox"]) > 1000:
            oldest_key = next(iter(data["owner_inbox"]))
            data["owner_inbox"].pop(oldest_key, None)
        save_data(data)


# ==================== HELPERS ====================
def mention_html(user_id, name):
    safe = (
        str(name)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<a href="tg://user?id={user_id}">{safe}</a>'


def parse_cmd(text, bot_username):
    if not text or not text.strip().startswith("/"):
        return None, []
    parts = text.strip().split()
    head = parts[0][1:]
    if "@" in head:
        cmd, target = head.split("@", 1)
        if bot_username and target.lower() != bot_username.lower():
            return None, []
    else:
        cmd = head
    return cmd.lower(), parts[1:]


def alive_players(game):
    return [uid for uid, p in game["players"].items() if p["alive"]]


def cancel_vote_timer(game):
    t = game.get("vote_timer")
    if t is not None:
        try:
            t.cancel()
        except Exception:
            pass
        game["vote_timer"] = None


def pick_fair(candidates, history):
    min_count = min(history.get(str(uid), 0) for uid in candidates)
    pool = [uid for uid in candidates if history.get(str(uid), 0) == min_count]
    return random.choice(pool)


def assign_roles(chat_id, game):
    data, cfg = get_chat_cfg(chat_id)
    uids = list(game["players"].keys())
    random.shuffle(uids)

    mafia_id = pick_fair(uids, cfg["mafia_history"])
    cfg["mafia_history"][str(mafia_id)] = cfg["mafia_history"].get(str(mafia_id), 0) + 1

    non_mafia = [u for u in uids if u != mafia_id]
    doctor_id = pick_fair(non_mafia, cfg["doctor_history"])
    cfg["doctor_history"][str(doctor_id)] = cfg["doctor_history"].get(str(doctor_id), 0) + 1

    mayor_id = None
    if cfg.get("mayor_mode"):
        # Mayor CANNOT be Mafia; CAN be Doctor or any Villager title
        mayor_id = pick_fair(non_mafia, cfg["mayor_history"])
        cfg["mayor_history"][str(mayor_id)] = cfg["mayor_history"].get(str(mayor_id), 0) + 1

    save_data(data)

    game["mafia_id"] = mafia_id
    game["doctor_id"] = doctor_id
    game["mayor_id"] = mayor_id
    game["mayor_mode"] = bool(cfg.get("mayor_mode"))

    titles_pool = list(VILLAGER_TITLES)
    random.shuffle(titles_pool)
    t_idx = 0

    for uid in uids:
        if uid == mafia_id:
            game["players"][uid]["role"] = "Mafia"
            game["players"][uid]["title"] = "🩸 Mafia"
        elif uid == doctor_id:
            game["players"][uid]["role"] = "Doctor"
            game["players"][uid]["title"] = "🩺 Doctor"
        else:
            title = titles_pool[t_idx % len(titles_pool)]
            t_idx += 1
            game["players"][uid]["role"] = "Villager"
            game["players"][uid]["title"] = f"{title} (Villager)"


def format_tally(game, counts):
    lines = []
    for uid, c in sorted(counts.items(), key=lambda x: x[1], reverse=True):
        lines.append(f"• {game['players'][uid]['name']}: <b>{c}</b> vote(s)")
    return "\n".join(lines) if lines else "No votes cast."


def build_lobby_text_and_kb(chat_id, game):
    _, cfg = get_chat_cfg(chat_id)
    mayor_status = "ON" if cfg.get("mayor_mode") else "OFF"
    players = list(game["players"].values())
    if players:
        plist = "\n".join(f"• {p['name']}" for p in players)
    else:
        plist = "<i>Nobody yet — tap Join below!</i>"

    text = (
        f"🎭 <b>Mafia Lobby Opened!</b> (Mayor Mode: <b>{mayor_status}</b>)\n\n"
        f"<b>Players ({len(players)}):</b>\n{plist}\n\n"
        f"Minimum 3 players. Tap <b>Join</b> / <b>Leave</b> below, then use /startgame when ready!"
    )

    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("✅ Join", callback_data=f"lb|{chat_id}|0|join"),
        types.InlineKeyboardButton("🚪 Leave", callback_data=f"lb|{chat_id}|0|leave"),
    )
    kb.add(
        types.InlineKeyboardButton("🚀 Start Game", callback_data=f"lb|{chat_id}|0|start"),
    )
    return text, kb


# ==================== NIGHT PHASE ====================
def start_night(bot, chat_id, bot_username):
    game = GAMES.get(chat_id)
    if not game:
        return

    game["phase"] = "night"
    game["round"] += 1
    game["night_kill"] = None
    game["night_save"] = None
    game["night_done"] = set()
    game["pm_blocked"] = set()

    alive = alive_players(game)
    mafia_id = game["mafia_id"]
    doc_id = game["doctor_id"]

    bot.send_message(
        chat_id,
        f"<b>Night {game['round']}</b>\n{random.choice(NIGHT_INTROS)}",
    )

    # Mafia PM
    if mafia_id in alive:
        kb = types.InlineKeyboardMarkup(row_width=1)
        for uid in alive:
            if uid != mafia_id:
                kb.add(
                    types.InlineKeyboardButton(
                        f"🔪 Kill {game['players'][uid]['name']}",
                        callback_data=f"nk|{chat_id}|{game['round']}|{uid}",
                    )
                )
        try:
            bot.send_message(
                mafia_id,
                f"🌙 <b>Night {game['round']} — Pick your target:</b>",
                reply_markup=kb,
            )
        except Exception:
            game["pm_blocked"].add(mafia_id)
            bot.send_message(
                chat_id,
                f"⚠️ Couldn't PM a player. Open https://t.me/{bot_username}?start=mafia and press /start.",
            )
    else:
        game["night_done"].add("mafia")

    # Doctor PM
    if doc_id in alive:
        kb = types.InlineKeyboardMarkup(row_width=1)
        for uid in alive:
            label = f"🩺 Save {game['players'][uid]['name']}"
            if uid == doc_id:
                label += " (Self)"
            kb.add(
                types.InlineKeyboardButton(
                    label,
                    callback_data=f"ns|{chat_id}|{game['round']}|{uid}",
                )
            )
        try:
            bot.send_message(
                doc_id,
                f"🌙 <b>Night {game['round']} — Pick who to protect:</b>",
                reply_markup=kb,
            )
        except Exception:
            game["pm_blocked"].add(doc_id)
    else:
        game["night_done"].add("doctor")

    if {"mafia", "doctor"}.issubset(game["night_done"]):
        resolve_night(bot, chat_id, bot_username)


def resolve_night(bot, chat_id, bot_username):
    game = GAMES.get(chat_id)
    if not game or game["phase"] != "night":
        return

    killed_id = game["night_kill"]
    saved_id = game["night_save"]

    if killed_id is not None and killed_id == saved_id:
        bot.send_message(chat_id, random.choice(MORNING_SAVED_LINES))
    elif killed_id is not None and game["players"][killed_id]["alive"]:
        game["players"][killed_id]["alive"] = False
        dead_name = mention_html(killed_id, game["players"][killed_id]["name"])
        bot.send_message(chat_id, random.choice(MORNING_KILL_LINES).format(name=dead_name))
    else:
        bot.send_message(chat_id, "🌅 A strangely quiet dawn breaks over the village.")

    start_voting(bot, chat_id, bot_username, revote=False)


# ==================== VOTING PHASE ====================
def auto_vote_timeout(bot, chat_id, vote_round, bot_username):
    with LOCK:
        game = GAMES.get(chat_id)
        if not game or game["phase"] != "voting" or game["vote_round"] != vote_round:
            return
        bot.send_message(
            chat_id,
            "⏳ <b>2-minute timer expired!</b> Closing voting and tallying the votes cast so far...",
        )
        finish_voting(bot, chat_id, bot_username, forced=True)


def start_voting(bot, chat_id, bot_username, candidates=None, revote=False):
    game = GAMES.get(chat_id)
    if not game:
        return

    cancel_vote_timer(game)
    alive = alive_players(game)
    if candidates is None:
        candidates = list(alive)

    game["phase"] = "voting"
    game["vote_round"] += 1
    current_vround = game["vote_round"]
    game["votes"] = {}
    game["candidates"] = list(candidates)
    game["pm_blocked"] = set()
    game["vote_deadline"] = time.time() + AUTO_VOTE_SECONDS

    if not revote:
        game["revote_count"] = 0

    header = random.choice(VOTE_START_LINES) if not revote else "🔁 <b>Revote has started!</b> Choose wisely..."
    cand_lines = "\n".join(f"• {game['players'][u]['name']}" for u in candidates)
    bot.send_message(
        chat_id,
        f"{header}\n\n"
        f"Waiting for all <b>{len(alive)}</b> living players to vote in PM.\n"
        f"⏱ Auto-tally in <b>2 minutes</b> (or anyone can use /forcevote).\n\n"
        f"<b>Suspects:</b>\n{cand_lines}",
    )

    missing_pm = []
    for voter_id in alive:
        kb = types.InlineKeyboardMarkup(row_width=1)
        for target_id in candidates:
            if target_id == voter_id:
                continue  # prevent self-vote
            kb.add(
                types.InlineKeyboardButton(
                    f"👉 {game['players'][target_id]['name']}",
                    callback_data=f"vt|{chat_id}|{current_vround}|{target_id}",
                )
            )
        try:
            bot.send_message(
                voter_id,
                f"🗳️ <b>{'Revote' if revote else 'Day Vote'} — Round {game['round']}</b>\n"
                f"Pick who you suspect is the Mafia:",
                reply_markup=kb,
            )
        except Exception:
            game["pm_blocked"].add(voter_id)
            missing_pm.append(game["players"][voter_id]["name"])

    if missing_pm:
        bot.send_message(
            chat_id,
            f"⚠️ Could not PM: <b>{', '.join(missing_pm)}</b>.\n"
            f"Open https://t.me/{bot_username}?start=mafia and press /start.",
        )

    t = threading.Timer(AUTO_VOTE_SECONDS, auto_vote_timeout, args=(bot, chat_id, current_vround, bot_username))
    t.daemon = True
    game["vote_timer"] = t
    t.start()


def finish_voting(bot, chat_id, bot_username, forced=False):
    game = GAMES.get(chat_id)
    if not game or game["phase"] != "voting":
        return

    cancel_vote_timer(game)

    counts = {uid: 0 for uid in game["candidates"]}
    for target_id in game["votes"].values():
        if target_id in counts:
            counts[target_id] += 1

    total_cast = sum(counts.values())
    if total_cast == 0:
        chosen = random.choice(game["candidates"])
        chosen_name = mention_html(chosen, game["players"][chosen]["name"])
        if game.get("mayor_mode") and game.get("mayor_id") is not None:
            tally_text = "No votes were cast in time."
            send_mayor_decision(bot, chat_id, counts, game["candidates"], tally_text)
            return
        bot.send_message(
            chat_id,
            f"😶 Nobody voted! Fate takes the wheel...\n🎲 Random suspect picked: {chosen_name}",
        )
        end_game_lynch(bot, chat_id, chosen, note="By fate (0 votes cast):")
        return

    tally_text = format_tally(game, counts)
    max_votes = max(counts.values())
    top = [uid for uid, c in counts.items() if c == max_votes]

    # ---------- OPTION B: MAYOR MODE ON ----------
    if game.get("mayor_mode") and game.get("mayor_id") is not None:
        send_mayor_decision(bot, chat_id, counts, top, tally_text)
        return

    # ---------- NORMAL MODE (/mayor off) ----------
    if len(top) == 1:
        end_game_lynch(bot, chat_id, top[0], tally_text=tally_text, note="By village majority vote:")
        return

    # 2-WAY TIE
    if len(top) == 2:
        game["phase"] = "tie_2"
        game["tied"] = top
        p1 = game["players"][top[0]]["name"]
        p2 = game["players"][top[1]]["name"]

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🔁 Revote", callback_data=f"t2|{chat_id}|{game['vote_round']}|revote"),
            types.InlineKeyboardButton("🪙 Flip a Coin", callback_data=f"t2|{chat_id}|{game['vote_round']}|coin"),
        )
        bot.send_message(
            chat_id,
            f"⚖️ <b>DEADLOCK! Tie between {p1} and {p2}!</b>\n\n"
            f"<b>Results:</b>\n{tally_text}\n\n"
            f"Choose to <b>Revote</b> or <b>Flip a Coin</b>:",
            reply_markup=kb,
        )
        return

    # 3+ WAY TIE (3, 4, etc.)
    if game["revote_count"] >= 2:
        chosen = random.choice(top)
        chosen_name = mention_html(chosen, game["players"][chosen]["name"])
        bot.send_message(
            chat_id,
            f"🤦 <b>Previous Results:</b>\n{tally_text}\n\n"
            f"You villagers can't decide a Mafia also, lemme do it by myself!\n"
            f"🎲 Randomly chosen suspect: {chosen_name}",
        )
        end_game_lynch(bot, chat_id, chosen, tally_text=tally_text, note="By the bot's random tie-breaker:")
    else:
        game["revote_count"] += 1
        bot.send_message(
            chat_id,
            f"⚖️ <b>Tie between {len(top)} players!</b> (Revote {game['revote_count']}/2)\n\n"
            f"<b>Previous Results:</b>\n{tally_text}\n\n"
            f"Choose the suspect wisely!",
        )
        start_voting(bot, chat_id, bot_username, candidates=top, revote=True)


# ==================== MAYOR FINAL DECISION ====================
def send_mayor_decision(bot, chat_id, counts, top, tally_text):
    game = GAMES.get(chat_id)
    if not game:
        return

    game["phase"] = "mayor"
    game["last_tally_text"] = tally_text
    game["last_top"] = top
    mayor_id = game["mayor_id"]

    bot.send_message(
        chat_id,
        f"📊 <b>Voting Results:</b>\n{tally_text}\n\n"
        f"🏛️ <b>Waiting for final decision from Mayor...</b>",
    )

    kb = types.InlineKeyboardMarkup(row_width=1)
    if len(top) == 1:
        top_uid = top[0]
        kb.add(
            types.InlineKeyboardButton(
                f"✅ Go with villagers ({game['players'][top_uid]['name']})",
                callback_data=f"my|{chat_id}|{game['vote_round']}|{top_uid}",
            )
        )

    alive = alive_players(game)
    for uid in alive:
        if len(top) == 1 and uid == top[0]:
            continue
        kb.add(
            types.InlineKeyboardButton(
                f"🏛️ Pick {game['players'][uid]['name']}",
                callback_data=f"my|{chat_id}|{game['vote_round']}|{uid}",
            )
        )

    tie_note = " (Votes tied — break the tie!)" if len(top) > 1 else ""
    try:
        bot.send_message(
            mayor_id,
            f"🏛️ <b>Mayor's Final Decision{tie_note}</b>\n\n"
            f"<b>Village tally:</b>\n{tally_text}\n\n"
            f"Back the village or override with your own suspect:",
            reply_markup=kb,
        )
    except Exception:
        fallback = random.choice(top if top else alive)
        bot.send_message(
            chat_id,
            "⚠️ Mayor could not be reached via PM. Falling back to village tally...",
        )
        end_game_lynch(bot, chat_id, fallback, tally_text=tally_text, note="Fallback (Mayor unreachable):")


# ==================== ONE-SHOT LYNCH = END GAME ====================
def end_game_lynch(bot, chat_id, target_id, tally_text="", note=""):
    game = GAMES.pop(chat_id, None)
    if not game:
        return

    cancel_vote_timer(game)

    target_name = mention_html(target_id, game["players"][target_id]["name"])
    is_mafia = target_id == game["mafia_id"]

    mafia_name = mention_html(game["mafia_id"], game["players"][game["mafia_id"]]["name"])
    doc_name = mention_html(game["doctor_id"], game["players"][game["doctor_id"]]["name"])

    if is_mafia:
        verdict = f"🎉 <b>VILLAGERS WIN!</b>\n{target_name} <b>WAS the Mafia!</b>"
    else:
        verdict = f"🩸 <b>MAFIA WINS!</b>\n{target_name} was <b>INNOCENT</b> ({game['players'][target_id]['title']})!"

    cast_lines = []
    for uid, p in game["players"].items():
        status = "💀" if not p["alive"] or uid == target_id else "🟢"
        cast_lines.append(f"{status} {p['name']} — {p['title']}")

    tally_block = f"\n\n<b>Final Votes:</b>\n{tally_text}" if tally_text else ""

    bot.send_message(
        chat_id,
        f"🔨 <b>THE GAVEL FALLS!</b>\n"
        f"{note}\n\n"
        f"{verdict}{tally_block}\n\n"
        f"<b>True Roles:</b>\n"
        f"• 🩸 Mafia: {mafia_name}\n"
        f"• 🩺 Doctor: {doc_name}\n\n"
        f"<b>Village Cast:</b>\n" + "\n".join(cast_lines) + "\n\n"
        f"🏁 <b>Game Over!</b> Tap /begin to play again.",
    )


# ==================== REGISTER HANDLERS ====================
def register(bot, bot_username):
    @bot.message_handler(commands=["start"])
    def handle_start(message):
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        if message.chat.type == "private":
            bot.reply_to(
                message,
                "🎭 <b>Mafia Bot ready!</b>\n"
                "You'll receive your secret role, night actions, and voting buttons right here in PM.\n"
                "Use /help to see all commands.",
            )

    @bot.message_handler(commands=["help"])
    def handle_help(message):
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "help":
            return
        bot.reply_to(
            message,
            "🎭 <b>Mafia Bot — Commands</b>\n\n"
            "<b>Game Commands (Group):</b>\n"
            "• /begin — Open a new Mafia lobby (with Join / Leave buttons)\n"
            "• /join — Join the open lobby (optional fallback)\n"
            "• /startgame — Assign roles & start Night 1 (min 3 players)\n"
            "• /forcevote — Force-tally the current vote immediately (anyone can use)\n"
            "• /stats — Check who has voted, pending votes & blocked PMs\n"
            "• /mayor on | /mayor off — Toggle anonymous Mayor Mode\n"
            "• /endgame (or /stopgame) — Stop the current running game\n\n"
            "<b>General:</b>\n"
            "• /start — Activate bot PM for roles & voting buttons\n"
            "• /ping — Check bot speed\n"
            "• /help — Show this menu\n\n"
            "<b>Owner Only (Bot PM Only — 2-Way Relay):</b>\n"
            "• Reply to any message with /say &lt;group_id&gt; or /dm &lt;user_id&gt;\n"
            "• Or use /say &lt;group_id&gt; &lt;text&gt; | /dm &lt;user_id&gt; &lt;text&gt;\n"
            "<i>Swipe-reply to any relayed message in your PM to continue chatting.</i>",
        )

    @bot.message_handler(commands=["mayor"])
    def handle_mayor(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, args = parse_cmd(message.text, bot_username)
        if cmd != "mayor":
            return

        with LOCK:
            data, cfg = get_chat_cfg(message.chat.id)
            if not args or args[0].lower() not in ("on", "off"):
                status = "ON" if cfg.get("mayor_mode") else "OFF"
                bot.reply_to(
                    message,
                    f"🏛️ Mayor mode is currently <b>{status}</b>.\nUse /mayor on or /mayor off.",
                )
                return
            enabled = args[0].lower() == "on"
            cfg["mayor_mode"] = enabled
            save_data(data)
            bot.reply_to(
                message,
                f"🏛️ Mayor mode is now <b>{'ON' if enabled else 'OFF'}</b> for the next game!",
            )

    @bot.message_handler(commands=["begin"])
    def handle_begin(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "begin":
            return

        chat_id = message.chat.id
        with LOCK:
            if chat_id in GAMES:
                bot.reply_to(message, "⚠️ A game is already running or in lobby here!")
                return
            GAMES[chat_id] = {
                "phase": "lobby",
                "players": {},
                "round": 0,
                "vote_round": 0,
                "revote_count": 0,
                "votes": {},
                "candidates": [],
                "tied": [],
                "night_kill": None,
                "night_save": None,
                "night_done": set(),
                "pm_blocked": set(),
                "vote_timer": None,
                "vote_deadline": None,
                "mafia_id": None,
                "doctor_id": None,
                "mayor_id": None,
                "mayor_mode": False,
                "last_tally_text": "",
                "last_top": [],
                "lobby_msg_id": None,
            }
            text, kb = build_lobby_text_and_kb(chat_id, GAMES[chat_id])
            sent = bot.send_message(chat_id, text, reply_markup=kb)
            GAMES[chat_id]["lobby_msg_id"] = sent.message_id

    @bot.message_handler(commands=["join"])
    def handle_join(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "join":
            return

        chat_id = message.chat.id
        user = message.from_user
        with LOCK:
            game = GAMES.get(chat_id)
            if not game or game["phase"] != "lobby":
                bot.reply_to(message, "No open lobby right now. Use /begin first.")
                return
            if user.id in game["players"]:
                bot.reply_to(message, "You already joined!")
                return
            name = user.first_name or user.username or "Player"
            game["players"][user.id] = {
                "name": name,
                "alive": True,
                "role": "Villager",
                "title": "Villager",
            }
            if game.get("lobby_msg_id"):
                try:
                    text, kb = build_lobby_text_and_kb(chat_id, game)
                    bot.edit_message_text(text, chat_id, game["lobby_msg_id"], reply_markup=kb)
                except Exception:
                    pass
            bot.reply_to(message, f"✅ <b>{name}</b> joined! ({len(game['players'])} players)")

    @bot.message_handler(commands=["startgame"])
    def handle_startgame(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "startgame":
            return

        chat_id = message.chat.id
        with LOCK:
            game = GAMES.get(chat_id)
            if not game or game["phase"] != "lobby":
                bot.reply_to(message, "No open lobby to start.")
                return
            if len(game["players"]) < 3:
                bot.reply_to(message, "Need at least <b>3 players</b> to start!")
                return

            assign_roles(chat_id, game)

            failed_pm = []
            for uid, p in game["players"].items():
                extra = (
                    "\n\n🏛️ <b>SECRET AUTHORITY:</b> You are also the anonymous <b>Mayor</b>! "
                    "Even if killed by the Mafia, you still give the final lynch decision in PM."
                    if uid == game["mayor_id"]
                    else ""
                )
                try:
                    bot.send_message(uid, f"🎭 <b>Your Role:</b> {p['title']}{extra}")
                except Exception:
                    game["pm_blocked"].add(uid)
                    failed_pm.append(p["name"])

            if failed_pm:
                bot.send_message(
                    chat_id,
                    f"⚠️ Could not PM roles to: <b>{', '.join(failed_pm)}</b>.\n"
                    f"Have them open https://t.me/{bot_username}?start=mafia and press /start.",
                )

            bot.send_message(
                chat_id,
                f"🚀 <b>Game Started!</b> ({len(game['players'])} players)\n"
                f"Secret roles sent to your PMs. May the best deceiver survive!",
            )
            start_night(bot, chat_id, bot_username)

    @bot.message_handler(commands=["stats"])
    def handle_stats(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "stats":
            return

        with LOCK:
            game = GAMES.get(message.chat.id)
            if not game:
                bot.reply_to(message, "No active game right now.")
                return

            phase = game["phase"]
            if phase == "lobby":
                names = ", ".join(p["name"] for p in game["players"].values()) or "None"
                bot.reply_to(message, f"📋 <b>Lobby</b> ({len(game['players'])} joined):\n{names}")
                return

            if phase == "night":
                mafia_status = "✅ Done" if "mafia" in game["night_done"] else "⏳ Pending"
                doc_status = "✅ Done" if "doctor" in game["night_done"] else "⏳ Pending"
                blocked = [game["players"][u]["name"] for u in game.get("pm_blocked", set())]
                blocked_txt = f"\n⚠️ <b>PM Blocked:</b> {', '.join(blocked)}" if blocked else ""
                bot.reply_to(
                    message,
                    f"🌙 <b>Night {game['round']} Status:</b>\n"
                    f"• Mafia action: {mafia_status}\n"
                    f"• Doctor action: {doc_status}{blocked_txt}",
                )
                return

            if phase == "mayor":
                bot.reply_to(message, "🏛️ <b>Waiting for final decision from Mayor...</b>")
                return

            if phase == "tie_2":
                bot.reply_to(message, "⚖️ <b>Waiting for tie choice (Revote / Coin Flip) in group.</b>")
                return

            alive = alive_players(game)
            voted = [game["players"][u]["name"] for u in alive if u in game["votes"]]
            blocked_ids = game.get("pm_blocked", set())
            pending = [game["players"][u]["name"] for u in alive if u not in game["votes"] and u not in blocked_ids]
            blocked = [game["players"][u]["name"] for u in alive if u in blocked_ids and u not in game["votes"]]

            remaining = max(0, int((game.get("vote_deadline") or time.time()) - time.time()))
            mins, secs = divmod(remaining, 60)

            bot.reply_to(
                message,
                f"📊 <b>Voting Stats</b> (⏱ {mins}m {secs}s left)\n\n"
                f"✅ <b>Voted ({len(voted)}):</b> {', '.join(voted) if voted else 'None'}\n"
                f"⏳ <b>Pending Vote ({len(pending)}):</b> {', '.join(pending) if pending else 'None'}\n"
                f"🚫 <b>PM Blocked ({len(blocked)}):</b> {', '.join(blocked) if blocked else 'None'}",
            )

    @bot.message_handler(commands=["forcevote"])
    def handle_forcevote(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd != "forcevote":
            return

        with LOCK:
            game = GAMES.get(message.chat.id)
            if not game or game["phase"] != "voting":
                bot.reply_to(message, "No active vote to tally right now.")
                return
            bot.send_message(
                message.chat.id,
                f"⚡ <b>Force-vote triggered by {message.from_user.first_name}!</b> Tallying votes...",
            )
            finish_voting(bot, message.chat.id, bot_username, forced=True)

    @bot.message_handler(commands=["endgame", "stopgame"])
    def handle_stopgame(message):
        if message.chat.type == "private":
            return
        track_peer(chat_id=message.chat.id, user_id=message.from_user.id)
        cmd, _ = parse_cmd(message.text, bot_username)
        if cmd not in ("endgame", "stopgame"):
            return
        with LOCK:
            game = GAMES.pop(message.chat.id, None)
            if game:
                cancel_vote_timer(game)
                bot.reply_to(message, "🛑 Mafia game stopped.")
            else:
                bot.reply_to(message, "No active game running.")

    # ==================== OWNER-ONLY 2-WAY RELAY (/say & /dm) ====================
    @bot.message_handler(commands=["say", "dm"])
    def handle_owner_relay_send(message):
        if message.from_user.id != OWNER_ID or message.chat.type != "private":
            return
        cmd, args = parse_cmd(message.text, bot_username)
        if cmd not in ("say", "dm"):
            return

        if len(args) < 1:
            bot.reply_to(
                message,
                f"Usage (in bot PM): reply to any message with /{cmd} &lt;{'group_id' if cmd == 'say' else 'user_id'}&gt;, "
                f"or /{cmd} &lt;id&gt; &lt;text&gt;",
            )
            return

        try:
            target_id = int(args[0])
        except ValueError:
            bot.reply_to(message, "❌ Invalid numeric ID.")
            return

        replied = message.reply_to_message
        text_body = " ".join(args[1:]).strip()

        try:
            if replied is not None and not text_body:
                sent = bot.copy_message(target_id, replied.chat.id, replied.message_id)
            elif text_body:
                sent = bot.send_message(target_id, text_body)
            else:
                bot.reply_to(
                    message,
                    f"Reply to a message with /{cmd} <code>{target_id}</code> or add text after the ID.",
                )
                return
            save_relay_sent(target_id, sent.message_id)
            bot.reply_to(message, f"✅ Sent to <code>{target_id}</code>.")
        except Exception as e:
            bot.reply_to(message, f"❌ Failed to send: <code>{e}</code>")

    # Handle replies (1) Owner swipe-replying to forwarded inbox msg -> send back,
    # (2) User/group replying ONLY to a bot message originally sent by owner via /say or /dm
    @bot.message_handler(
        func=lambda m: bool(m.reply_to_message),
        content_types=["text", "photo", "sticker", "voice", "audio", "video", "document"],
    )
    def handle_relay_replies(message):
        replied = message.reply_to_message
        if not replied:
            return

        # Ignore slash commands
        if message.text and message.text.strip().startswith("/"):
            return

        # Case 1: Owner replying inside their PM to a forwarded relay message
        if message.chat.type == "private" and message.from_user.id == OWNER_ID:
            with LOCK:
                data = load_data()
                entry = data.get("owner_inbox", {}).get(str(replied.message_id))
            if not entry:
                return
            try:
                sent = bot.copy_message(
                    entry["target_chat_id"],
                    message.chat.id,
                    message.message_id,
                    reply_to_message_id=entry["reply_to_msg_id"],
                )
                save_relay_sent(entry["target_chat_id"], sent.message_id)
                bot.reply_to(message, "✅ Reply sent.")
            except Exception as e:
                bot.reply_to(message, f"❌ Could not deliver reply: <code>{e}</code>")
            return

        # Case 2: Any user/group replying to a message sent by this bot via /say or /dm ONLY
        key = f"{message.chat.id}:{replied.message_id}"
        with LOCK:
            data = load_data()
            is_owner_relay_msg = key in data.get("relay_messages", {})

        if not is_owner_relay_msg:
            return  # Ignore replies to normal bot/game messages

        sender = message.from_user
        sender_name = sender.first_name or sender.username or "Unknown"
        where = "PM" if message.chat.type == "private" else (message.chat.title or "Group")
        header = (
            f"📩 <b>Relay Reply</b>\n"
            f"From: <b>{sender_name}</b> (<code>{sender.id}</code>)\n"
            f"In: <b>{where}</b> (<code>{message.chat.id}</code>)\n"
            f"<i>Swipe-reply to respond through the bot.</i>"
        )
        try:
            # Send header + copy user message so any media/text is preserved
            hdr_msg = bot.send_message(OWNER_ID, header)
            fwd_msg = bot.copy_message(OWNER_ID, message.chat.id, message.message_id, reply_to_message_id=hdr_msg.message_id)
            save_owner_inbox_map(hdr_msg.message_id, message.chat.id, message.message_id)
            save_owner_inbox_map(fwd_msg.message_id, message.chat.id, message.message_id)
        except Exception as e:
            print(f"⚠️ Failed to forward relay reply to owner: {e}", flush=True)

    # ==================== CALLBACK HANDLERS ====================
    @bot.callback_query_handler(func=lambda c: bool(c.data and "|" in c.data))
    def handle_callbacks(call):
        parts = call.data.split("|")
        prefix = parts[0]

        with LOCK:
            try:
                chat_id = int(parts[1])
                round_num = int(parts[2])
            except Exception:
                bot.answer_callback_query(call.id, "Invalid button.", show_alert=True)
                return

            game = GAMES.get(chat_id)
            if not game:
                bot.answer_callback_query(call.id, "Game is no longer active.", show_alert=True)
                return

            # ---- LOBBY JOIN / LEAVE BUTTONS ----
            if prefix == "lb":
                if game["phase"] != "lobby":
                    bot.answer_callback_query(call.id, "Game already started!", show_alert=True)
                    return
                action = parts[3]
                uid = call.from_user.id
                track_peer(chat_id=chat_id, user_id=uid)
                name = call.from_user.first_name or call.from_user.username or "Player"

                if action == "join":
                    if uid in game["players"]:
                        bot.answer_callback_query(call.id, "You're already in the lobby!", show_alert=True)
                        return
                    game["players"][uid] = {
                        "name": name,
                        "alive": True,
                        "role": "Villager",
                        "title": "Villager",
                    }
                    bot.answer_callback_query(call.id, "Joined the lobby!")
                elif action == "leave":
                    if uid not in game["players"]:
                        bot.answer_callback_query(call.id, "You aren't in the lobby.", show_alert=True)
                        return
                    game["players"].pop(uid, None)
                    bot.answer_callback_query(call.id, "Left the lobby.")
                elif action == "start":
                    if len(game["players"]) < 3:
                        bot.answer_callback_query(call.id, "Need at least 3 players to start!", show_alert=True)
                        return
                    bot.answer_callback_query(call.id, "Starting match!")
                    try:
                        bot.edit_message_reply_markup(chat_id, call.message.message_id, reply_markup=None)
                    except Exception:
                        pass
                    assign_roles(chat_id, game)
                    failed_pm = []
                    for puid, p in game["players"].items():
                        extra = (
                            "\n\n🏛️ <b>SECRET AUTHORITY:</b> You are also the anonymous <b>Mayor</b>! "
                            "Even if killed by the Mafia, you still give the final lynch decision in PM."
                            if puid == game["mayor_id"]
                            else ""
                        )
                        try:
                            bot.send_message(puid, f"🎭 <b>Your Role:</b> {p['title']}{extra}")
                        except Exception:
                            game["pm_blocked"].add(puid)
                            failed_pm.append(p["name"])
                    if failed_pm:
                        bot.send_message(
                            chat_id,
                            f"⚠️ Could not PM roles to: <b>{', '.join(failed_pm)}</b>.\n"
                            f"Have them open https://t.me/{bot_username}?start=mafia and press /start.",
                        )
                    bot.send_message(
                        chat_id,
                        f"🚀 <b>Game Started!</b> ({len(game['players'])} players)\n"
                        f"Secret roles sent to your PMs. May the best deceiver survive!",
                    )
                    start_night(bot, chat_id, bot_username)
                    return

                try:
                    text, kb = build_lobby_text_and_kb(chat_id, game)
                    bot.edit_message_text(text, chat_id, call.message.message_id, reply_markup=kb)
                except Exception:
                    pass
                return

            # ---- NIGHT KILL (MAFIA) ----
            if prefix == "nk":
                if game["phase"] != "night" or game["round"] != round_num or call.from_user.id != game["mafia_id"]:
                    bot.answer_callback_query(call.id, "Expired or not allowed.", show_alert=True)
                    return
                if "mafia" in game["night_done"]:
                    bot.answer_callback_query(call.id, "Already chosen!", show_alert=True)
                    return
                target_id = int(parts[3])
                game["night_kill"] = target_id
                game["night_done"].add("mafia")
                bot.answer_callback_query(call.id, "Target locked.")
                bot.edit_message_text(
                    f"🔪 Target locked: <b>{game['players'][target_id]['name']}</b>",
                    call.message.chat.id,
                    call.message.message_id,
                )
                if {"mafia", "doctor"}.issubset(game["night_done"]):
                    resolve_night(bot, chat_id, bot_username)
                return

            # ---- NIGHT SAVE (DOCTOR) ----
            if prefix == "ns":
                if game["phase"] != "night" or game["round"] != round_num or call.from_user.id != game["doctor_id"]:
                    bot.answer_callback_query(call.id, "Expired or not allowed.", show_alert=True)
                    return
                if "doctor" in game["night_done"]:
                    bot.answer_callback_query(call.id, "Already chosen!", show_alert=True)
                    return
                target_id = int(parts[3])
                game["night_save"] = target_id
                game["night_done"].add("doctor")
                bot.answer_callback_query(call.id, "Save locked.")
                bot.edit_message_text(
                    f"🩺 Protecting: <b>{game['players'][target_id]['name']}</b>",
                    call.message.chat.id,
                    call.message.message_id,
                )
                if {"mafia", "doctor"}.issubset(game["night_done"]):
                    resolve_night(bot, chat_id, bot_username)
                return

            # ---- PM VOTE ----
            if prefix == "vt":
                if game["phase"] != "voting" or game["vote_round"] != round_num:
                    bot.answer_callback_query(call.id, "This vote has ended.", show_alert=True)
                    return
                voter_id = call.from_user.id
                if voter_id not in game["players"] or not game["players"][voter_id]["alive"]:
                    bot.answer_callback_query(call.id, "Dead players cannot vote!", show_alert=True)
                    return
                if voter_id in game["votes"]:
                    bot.answer_callback_query(call.id, "You already voted!", show_alert=True)
                    return
                target_id = int(parts[3])
                game["votes"][voter_id] = target_id
                bot.answer_callback_query(call.id, f"Voted for {game['players'][target_id]['name']}!")
                bot.edit_message_text(
                    f"✅ You voted for <b>{game['players'][target_id]['name']}</b>.",
                    call.message.chat.id,
                    call.message.message_id,
                )

                alive = alive_players(game)
                voted_count = len(game["votes"])
                bot.send_message(chat_id, f"🗳️ A vote has been cast! ({voted_count}/{len(alive)})")
                if all(u in game["votes"] for u in alive):
                    finish_voting(bot, chat_id, bot_username)
                return

            # ---- 2-WAY TIE CHOICE (REVOTE / COIN FLIP) ----
            if prefix == "t2":
                if game["phase"] != "tie_2" or game["vote_round"] != round_num:
                    bot.answer_callback_query(call.id, "Already resolved.", show_alert=True)
                    return
                action = parts[3]
                tied = game["tied"]
                bot.answer_callback_query(call.id, "Locked!")
                if action == "revote":
                    bot.edit_message_text(
                        "🔁 <b>Revote selected!</b> Check your PMs.",
                        call.message.chat.id,
                        call.message.message_id,
                    )
                    start_voting(bot, chat_id, bot_username, candidates=tied, revote=True)
                else:
                    heads_id, tails_id = tied[0], tied[1]
                    heads_name = game["players"][heads_id]["name"]
                    tails_name = game["players"][tails_id]["name"]
                    outcome = random.choice(["HEADS", "TAILS"])
                    chosen_id = heads_id if outcome == "HEADS" else tails_id
                    bot.edit_message_text(
                        f"🪙 <b>Coin Flip!</b>\n"
                        f"• Heads: <b>{heads_name}</b>\n"
                        f"• Tails: <b>{tails_name}</b>\n\n"
                        f"Result: <b>{outcome}!</b>",
                        call.message.chat.id,
                        call.message.message_id,
                    )
                    end_game_lynch(bot, chat_id, chosen_id, note=f"By coin flip ({outcome}):")
                return

            # ---- MAYOR FINAL DECISION ----
            if prefix == "my":
                if game["phase"] != "mayor" or game["vote_round"] != round_num or call.from_user.id != game["mayor_id"]:
                    bot.answer_callback_query(call.id, "Expired or not allowed.", show_alert=True)
                    return
                chosen_id = int(parts[3])
                mayor_name = mention_html(game["mayor_id"], game["players"][game["mayor_id"]]["name"])
                chosen_name = mention_html(chosen_id, game["players"][chosen_id]["name"])
                last_top = game.get("last_top", [])
                if len(last_top) == 1 and chosen_id == last_top[0]:
                    mayor_note = f"🏛️ {mayor_name} (the Mayor) agreed with the villagers and judged {chosen_name}!"
                else:
                    mayor_note = f"🏛️ {mayor_name} (the Mayor) judged {chosen_name} — the villagers' voting failed!"
                bot.answer_callback_query(call.id, "Final decision recorded!")
                bot.edit_message_text(
                    f"🏛️ You finalized the lynch: <b>{game['players'][chosen_id]['name']}</b>",
                    call.message.chat.id,
                    call.message.message_id,
                )
                end_game_lynch(
                    bot,
                    chat_id,
                    chosen_id,
                    tally_text=game.get("last_tally_text", ""),
                    note=mayor_note,
                )
                return
