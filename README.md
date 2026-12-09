# Git Repo Archiver

.
Watches public Git repositories for new commits, downloads each commit as a `.zip` archive, and uploads it to Telegram groups or channels
Built with Kurigram, FastAPI, and MongoDB. All configuration happens through the Telegram bot and a small web login page — no need to edit config files or redeploy when adding accounts or repos.

## Supported Platforms

- GitHub (supports multiple API tokens with automatic rate-limit rotation)
- GitLab (`gitlab.com` and self-hosted instances, including nested groups)
- Codeberg, Gitea, and Forgejo
- Bitbucket
- Hugging Face (models, datasets, and spaces via `huggingface_hub`)

## How It Works

1. You add one or more Telegram user accounts through a single-use web login link (`/adduseraccount`) — either by phone + OTP/2FA or by pasting a session string. Session strings are encrypted with Fernet and stored in MongoDB.
2. You register repositories with `/addrepo` and pick the branches, check interval, initial sync mode, and destination Telegram chats.
3. When a new commit is detected, the app checks free disk space, downloads the exact commit archive, verifies the `.zip` and SHA-256 hash, splits files over 1.8 GB (attaching a `merge_*.py` script), publishes optional commit details to Telegra.ph, uploads via the user account to the bot, and delivers to your destination chats.

## Setup

### Requirements

- Python 3.11+
- MongoDB database
- Telegram Bot Token (`@BotFather`) and `API_ID` / `API_HASH` (`my.telegram.org`)

### Local Run

```bash
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

- `BOT_TOKEN` — Telegram bot token
- `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` — Telegram API credentials
- `MONGODB_URI` — MongoDB connection string
- `MONGODB_DB_NAME` — Database name (default: `github_archiver`)
- `ENCRYPTION_KEY` — Fernet key or passphrase for encrypting sessions and tokens
- `INITIAL_ADMIN_IDS` — Comma-separated Telegram user IDs for initial admins
- `PUBLIC_BASE_URL` — Public HTTPS URL for `/auth/{token}` links (e.g. `https://your-app.onrender.com`)
- `GITHUB_TOKEN` — Optional bootstrap GitHub token

Start the app:

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Or run directly:

```bash
python -m app.main
```

### Render / PaaS

`render.yaml` is included. Set the environment variables above in your service dashboard and use:

- **Build command:** `pip install -r requirements.txt`
- **Start command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- **Health check:** `/health`

## Bot Commands

### General & Access
- `/start`, `/menu` — Open the main menu
- `/help` — Show all commands
- `/health` — CPU, memory, disk, and rate-limit status
- `/settings` — Configure intervals, download concurrency, and Telegra.ph
- `/users`, `/allowuser <id>`, `/revokeuser <id>` — Manage who can use the bot
- `/admins` — Manage administrator IDs

### Telegram Accounts
- `/adduseraccount` — Generate a 5-minute login link (phone or session string)
- `/useraccounts`, `/accountstatus` — View connected accounts and stats
- `/checkaccount <id>` — Verify an account's session against Telegram
- `/pauseuseraccount <id>` / `/resumeuseraccount <id>` — Pause or resume uploads
- `/setdefaultaccount <id>` — Set the default upload account
- `/logoutuseraccount <id>` / `/loginuseraccount <id>` — Log out or log back in
- `/removeuseraccount <id>` — Remove an account

### Repositories & Tokens
- `/addrepo` — Interactive setup wizard for a new repository
- `/repos`, `/repoinfo <id>` — List or inspect repositories
- `/editrepo <id>`, `/setbranch`, `/setinterval`, `/setchat`, `/setrepoaccount` — Update repo settings
- `/pauserepo <id>` / `/resumerepo <id>` / `/removerepo <id>` — Pause, resume, or remove a repo
- `/sync [repo_id]` — Check for new commits immediately
- `/archive <repo_id> <sha> [branch]` — Archive a specific commit
- `/history [repo_id]` — Browse past uploads
- `/githubtokens`, `/setgithubtoken <token|clear>`, `/checkgithubtoken` — Manage GitHub token pool
- `/setprovidertoken <provider> <token|clear>` — Set tokens for `huggingface`, `gitlab`, `codeberg`, `gitea`, or `bitbucket`
- `/about` — Bot info and credits

## Credits & Source

- **Source Code:** https://github.com/ArtRuntime/github-repo-backup-Telegram-bot
- **Created by:** [t.me/ALEX5402](https://t.me/ALEX5402)
