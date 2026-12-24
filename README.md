
# 🎭 Telegram Mafia Bot

A lightweight, plugin-based Telegram Mafia moderator bot built with `pyTelegramBotAPI` and Flask. Designed for smooth group games with private PM voting, fair role rotation, dramatic narration, and zero clutter.

## ✨ Features

* **Interactive Lobby:** Open a lobby with `/begin` featuring **Join**, **Leave**, and **Start Game** inline buttons with a live player list.
* **Private PM Voting:** Living players vote secretly via inline buttons in bot PM (dead players cannot vote). Includes a **2-minute auto-vote timer** and open `/forcevote` fallback so rounds never stall.
* **Smart Tie-Breakers:**
  * **2-way tie:** Group buttons to **Revote** or **Flip a Coin** (Heads/Tails).
  * **3+ way tie:** Displays previous vote counts, allows up to **2 revotes**, then picks randomly from the tied suspects.
* **Anonymous Mayor Mode (`/mayor on` | `/mayor off`):** Assigns a hidden Mayor (can be Doctor or Villager, never Mafia). After voting finishes, the Mayor gets a PM to agree with the village or override the decision—even if killed by the Mafia during the night.
* **One-Shot Lynch Finale:** As soon as one player is lynched, the bot reveals the true roles (Mafia, Doctor, and the full village cast) and wraps up the match cleanly.
* **30 Creative Villager Titles:** Pure flavor roles (Potter, Baker, Blacksmith, Village Fool, Soup Wizard, Cheese Smuggler, and more) with zero extra mechanics.
* **Fair Role Rotation:** Persistently tracks Mafia, Doctor, and Mayor history in `mafia_data.json` so players don't get stuck with the same role repeatedly.
* **Live Status Board (`/stats`):** Check who has voted, who is pending, and whose PM is blocked without leaking vote choices or the Mayor's identity.
* **Owner 2-Way Relay (PM Only):** Locked to the configured `OWNER_ID` for `/say` (group) and `/dm` (user) messaging with reply-to-send support.
* **Keep-Alive Web Server:** Built-in Flask endpoint on `/` for free-tier cloud hosting panels.

## 📁 Project Structure

```text
├── app.py                  # Main bot runner, Flask keep-alive & plugin loader
├── plugins/
│   └── mafia.py            # Complete Mafia game plugin
├── requirements.txt        # Python dependencies
├── .env.example            # Environment variable template
└── mafia_data.json         # Auto-generated persistent data (rotation & settings)
```

## 🚀 Setup & Deployment

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
   *(Required packages: `pyTelegramBotAPI>=4.20.0`, `flask>=3.0.0`, `python-dotenv>=1.0.0`)*

2. **Configure environment variables:**
   Rename `.env.example` to `.env` (or add the variables in your hosting panel) and set your Telegram bot token:
   ```env
   BOT_TOKEN=your_telegram_bot_token_here
   PORT=8080
   ```

3. **Set your Owner ID:**
   In `plugins/mafia.py`, update `OWNER_ID` to your numeric Telegram user ID if you want to use `/say` and `/dm`.

4. **Run the bot:**
   ```bash
   python app.py
   ```

> **Note:** Every player needs to open a PM with the bot and press `/start` once so Telegram allows the bot to send roles and voting buttons.

## 🎮 Commands

### Game Commands (Group)
| Command | Description |
| :--- | :--- |
| `/begin` | Open a new Mafia lobby with Join / Leave / Start Game buttons |
| `/join` | Join the open lobby (optional text fallback) |
| `/startgame` | Assign roles and start Night 1 (minimum 3 players) |
| `/forcevote` | Force-tally the current vote immediately (anyone can use) |
| `/stats` | View voted, pending, and PM-blocked players |
| `/mayor on` / `/mayor off` | Toggle anonymous Mayor Mode for the group |
| `/endgame` (or `/stopgame`) | Stop the current running game |

### General Commands
| Command | Description |
| :--- | :--- |
| `/start` | Activate bot PM for roles and voting buttons |
| `/ping` | Check bot response latency |
| `/help` | Show the full command list |

### Owner Only (Bot PM Only)
| Command | Description |
| :--- | :--- |
| `/say <group_id> [text]` | Send a message (or reply to a message) to a group as the bot |
| `/dm <user_id> [text]` | Send a message (or reply to a message) to a user in PM as the bot |

## 📜 License

MIT License — feel free to fork and customize for your group.
