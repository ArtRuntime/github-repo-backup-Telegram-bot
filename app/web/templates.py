"""Self-contained HTML/CSS/JS template for secure Telegram user account login."""

from __future__ import annotations

import html


def render_auth_page(
    token: str, purpose: str, expires_iso: str, expires_epoch_ms: int = 0
) -> str:
    safe_token = html.escape(token, quote=True)
    title = "Reauthenticate Telegram Account" if purpose == "reauth" else "Connect Telegram Account"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <style>
    :root {{
      --bg: #0b1120;
      --card: #131c31;
      --surface: #0f172a;
      --text: #f8fafc;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --accent-hover: #0ea5e9;
      --danger: #f87171;
      --success: #4ade80;
      --border: #26334d;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top, #172554 0%, var(--bg) 55%);
      color: var(--text);
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      padding: 1rem;
    }}
    .card {{
      width: 100%;
      max-width: 450px;
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 1.75rem;
      box-shadow: 0 24px 48px rgba(0, 0, 0, 0.5);
    }}
    h1 {{ font-size: 1.3rem; margin: 0 0 0.4rem; letter-spacing: -0.01em; }}
    p.sub {{ font-size: 0.85rem; color: var(--muted); margin: 0 0 1.25rem; line-height: 1.45; }}
    .tabs {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.4rem;
      background: var(--surface);
      padding: 0.3rem;
      border-radius: 10px;
      border: 1px solid var(--border);
      margin-bottom: 1.25rem;
    }}
    .tab {{
      padding: 0.55rem 0.75rem;
      border-radius: 7px;
      border: none;
      background: transparent;
      color: var(--muted);
      font-size: 0.85rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .tab.active {{
      background: var(--accent);
      color: #0b1120;
    }}
    label {{ display: block; font-size: 0.82rem; font-weight: 500; margin-bottom: 0.45rem; color: var(--muted); }}
    input, textarea {{
      width: 100%;
      padding: 0.75rem 0.9rem;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      font-size: 0.95rem;
      margin-bottom: 1rem;
      transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }}
    textarea {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.82rem;
      resize: vertical;
      min-height: 108px;
      line-height: 1.4;
    }}
    input:focus, textarea:focus {{
      outline: none;
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.15);
    }}
    button.primary {{
      width: 100%;
      padding: 0.78rem;
      border-radius: 9px;
      border: none;
      background: var(--accent);
      color: #0b1120;
      font-weight: 700;
      font-size: 0.95rem;
      cursor: pointer;
      transition: background 0.15s ease, opacity 0.15s ease;
    }}
    button.primary:hover:not(:disabled) {{ background: var(--accent-hover); }}
    button.primary:disabled {{ opacity: 0.6; cursor: not-allowed; }}
    button.secondary {{
      width: 100%;
      padding: 0.7rem;
      border-radius: 9px;
      margin-top: 0.65rem;
      background: transparent;
      color: var(--muted);
      border: 1px solid var(--border);
      font-weight: 600;
      font-size: 0.88rem;
      cursor: pointer;
    }}
    button.secondary:hover:not(:disabled) {{ color: var(--text); border-color: #475569; }}
    .hint {{ font-size: 0.78rem; color: var(--muted); margin: -0.55rem 0 1rem; }}
    .msg {{
      margin-top: 1rem;
      font-size: 0.86rem;
      padding: 0.7rem 0.85rem;
      border-radius: 9px;
      display: none;
      line-height: 1.4;
    }}
    .msg.error {{ display: block; background: rgba(248, 113, 113, 0.14); border: 1px solid rgba(248, 113, 113, 0.35); color: var(--danger); }}
    .msg.success {{ display: block; background: rgba(74, 222, 128, 0.14); border: 1px solid rgba(74, 222, 128, 0.35); color: var(--success); }}
    .hidden {{ display: none; }}
    .footer {{ margin-top: 1.25rem; font-size: 0.75rem; color: var(--muted); text-align: center; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{title}</h1>
    <p class="sub">Single-use encrypted authentication session. Credentials are never logged or stored in plain text.</p>

    <div id="mode-tabs" class="tabs">
      <button id="tab-phone" class="tab active" onclick="switchMode('phone')">Phone Number</button>
      <button id="tab-session" class="tab" onclick="switchMode('session')">Session String</button>
    </div>

    <div id="step-phone">
      <label for="phone">Telegram Phone Number (with country code)</label>
      <input id="phone" type="tel" inputmode="tel" maxlength="16" pattern="^\\+[1-9][0-9]{{6,14}}$" placeholder="+15551234567" autocomplete="tel" />
      <button id="btn-send-code" class="primary" onclick="sendCode()">Send Verification Code</button>
    </div>

    <div id="step-session" class="hidden">
      <label for="session-str">Kurigram / Pyrogram Session String</label>
      <textarea id="session-str" maxlength="2048" placeholder="Paste your exported session string here..."></textarea>
      <div class="hint">Validated live against Telegram and encrypted with Fernet before saving.</div>
      <button id="btn-import-session" class="primary" onclick="importSession()">Connect with Session String</button>
    </div>

    <div id="step-code" class="hidden">
      <label for="code">Telegram Verification Code</label>
      <input id="code" type="text" inputmode="numeric" maxlength="8" pattern="^[0-9]{{4,8}}$" placeholder="12345" autocomplete="one-time-code" />
      <button id="btn-verify-code" class="primary" onclick="verifyCode()">Verify Code</button>
    </div>

    <div id="step-password" class="hidden">
      <label for="password">Two-Step Verification Password</label>
      <input id="password" type="password" maxlength="256" placeholder="Enter 2FA password" autocomplete="current-password" />
      <button id="btn-verify-pw" class="primary" onclick="verifyPassword()">Complete Sign-In</button>
    </div>

    <div id="step-done" class="hidden">
      <p style="color: var(--success); font-weight: 600; margin: 0;">Account connected successfully! You can close this window and return to Telegram.</p>
    </div>

    <button id="btn-cancel" class="secondary" onclick="cancelAuth()">Cancel Session</button>
    <div id="status-msg" class="msg"></div>
    <div class="footer">
      <span id="countdown">Expires in 05:00</span> ({html.escape(expires_iso)})<br/>
      <span style="display:inline-block;margin-top:6px;">
        Open Source at <a href="https://github.com/ArtRuntime/github-repo-backup-Telegram-bot" target="_blank" style="color:var(--accent);text-decoration:none;">GitHub</a> · Created by <a href="https://t.me/ALEX5402" target="_blank" style="color:var(--accent);text-decoration:none;">t.me/ALEX5402</a>
      </span>
    </div>
  </div>

  <script>
    const TOKEN = "{safe_token}";
    const EXPIRES_AT_MS = {expires_epoch_ms};
    let sessionEnded = false;

    window.addEventListener("pageshow", function (event) {{
      if (event.persisted) window.location.reload();
    }});

    function lockForm() {{
      sessionEnded = true;
      document.querySelectorAll("input, textarea, button").forEach(el => {{
        el.disabled = true;
      }});
    }}

    function updateCountdown() {{
      if (sessionEnded || !EXPIRES_AT_MS) return;
      const diffSec = Math.max(0, Math.floor((EXPIRES_AT_MS - Date.now()) / 1000));
      const mins = String(Math.floor(diffSec / 60)).padStart(2, "0");
      const secs = String(diffSec % 60).padStart(2, "0");
      const el = document.getElementById("countdown");
      if (el) el.textContent = "Expires in " + mins + ":" + secs;
      if (diffSec <= 0) {{
        lockForm();
        showMsg("Session expired after 5 minutes. Request a new link from the bot.", true);
        fetch(`/auth/${{TOKEN}}/cancel`, {{ method: "POST" }}).catch(() => {{}});
      }}
    }}
    updateCountdown();
    const countdownTimer = setInterval(updateCountdown, 1000);
    function showMsg(text, isError) {{
      const el = document.getElementById("status-msg");
      el.textContent = text;
      el.className = "msg " + (isError ? "error" : "success");
    }}
    function clearMsg() {{
      const el = document.getElementById("status-msg");
      el.className = "msg";
      el.textContent = "";
    }}
    function showStep(id) {{
      ["step-phone", "step-session", "step-code", "step-password", "step-done"].forEach(s => {{
        document.getElementById(s).classList.toggle("hidden", s !== id);
      }});
      if (id === "step-code" || id === "step-password" || id === "step-done") {{
        document.getElementById("mode-tabs").classList.add("hidden");
      }}
      if (id === "step-done") {{
        sessionEnded = true;
        clearInterval(countdownTimer);
        document.getElementById("btn-cancel").classList.add("hidden");
      }}
    }}
    function switchMode(mode) {{
      clearMsg();
      document.getElementById("tab-phone").classList.toggle("active", mode === "phone");
      document.getElementById("tab-session").classList.toggle("active", mode === "session");
      showStep(mode === "phone" ? "step-phone" : "step-session");
    }}
    async function withBusy(btnId, label, fn) {{
      const btn = document.getElementById(btnId);
      const prev = btn.textContent;
      btn.disabled = true;
      btn.textContent = label;
      try {{ await fn(); }} finally {{ btn.disabled = false; btn.textContent = prev; }}
    }}
    async function postJson(path, body) {{
      const res = await fetch(path, {{
        method: "POST",
        headers: {{ "Content-Type": "application/json" }},
        body: JSON.stringify(body)
      }});
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Request failed");
      return data;
    }}
    async function sendCode() {{
      await withBusy("btn-send-code", "Sending...", async () => {{
        try {{
          const phone = document.getElementById("phone").value.trim();
          if (!/^\\+[1-9][0-9]{{6,14}}$/.test(phone)) {{
            throw new Error("Enter a valid phone number with country code (e.g., +15551234567).");
          }}
          await postJson(`/auth/${{TOKEN}}/send-code`, {{ phone_number: phone }});
          showMsg("Verification code sent to your Telegram app.", false);
          showStep("step-code");
        }} catch (e) {{ showMsg(e.message, true); }}
      }});
    }}
    async function importSession() {{
      await withBusy("btn-import-session", "Validating & Connecting...", async () => {{
        try {{
          const session_string = document.getElementById("session-str").value.trim();
          if (!/^[A-Za-z0-9_=-]{{50,2048}}$/.test(session_string)) {{
            throw new Error("Invalid session string format.");
          }}
          await postJson(`/auth/${{TOKEN}}/import-session`, {{ session_string }});
          showMsg("Session string verified and connected!", false);
          showStep("step-done");
        }} catch (e) {{ showMsg(e.message, true); }}
      }});
    }}
    async function verifyCode() {{
      await withBusy("btn-verify-code", "Verifying...", async () => {{
        try {{
          const code = document.getElementById("code").value.trim();
          if (!/^[0-9]{{4,8}}$/.test(code)) {{
            throw new Error("Enter a valid numeric verification code.");
          }}
          const data = await postJson(`/auth/${{TOKEN}}/verify-code`, {{ code }});
          if (data.status === "password_required") {{
            showMsg("Two-step verification is enabled. Enter your password.", false);
            showStep("step-password");
          }} else {{
            showMsg("Authenticated!", false);
            showStep("step-done");
          }}
        }} catch (e) {{ showMsg(e.message, true); }}
      }});
    }}
    async function verifyPassword() {{
      await withBusy("btn-verify-pw", "Signing In...", async () => {{
        try {{
          const password = document.getElementById("password").value;
          await postJson(`/auth/${{TOKEN}}/verify-password`, {{ password }});
          showMsg("Authenticated!", false);
          showStep("step-done");
        }} catch (e) {{ showMsg(e.message, true); }}
      }});
    }}
    async function cancelAuth() {{
      try {{
        await postJson(`/auth/${{TOKEN}}/cancel`, {{}});
        clearInterval(countdownTimer);
        lockForm();
        showMsg("Authentication session cancelled.", true);
      }} catch (e) {{ showMsg(e.message, true); }}
    }}
    document.getElementById("phone").addEventListener("input", function () {{
      const hadPlus = this.value.startsWith("+");
      const digits = this.value.replace(/[^0-9]/g, "");
      this.value = (hadPlus ? "+" : (digits ? "+" : "")) + digits.slice(0, 15);
    }});
    document.getElementById("code").addEventListener("input", function () {{
      this.value = this.value.replace(/[^0-9]/g, "").slice(0, 8);
    }});
    document.getElementById("session-str").addEventListener("input", function () {{
      this.value = this.value.replace(/[^A-Za-z0-9_=-]/g, "");
    }});
    document.getElementById("phone").addEventListener("keydown", e => {{ if (e.key === "Enter") sendCode(); }});
    document.getElementById("code").addEventListener("keydown", e => {{ if (e.key === "Enter") verifyCode(); }});
    document.getElementById("password").addEventListener("keydown", e => {{ if (e.key === "Enter") verifyPassword(); }});
  </script>
</body>
</html>"""


def render_error_page(message: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Authentication Unavailable</title>
  <style>
    body {{
      margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0b1120; color: #f8fafc; display: flex; align-items: center;
      justify-content: center; min-height: 100vh; padding: 1rem;
    }}
    .card {{
      max-width: 420px; background: #131c31; border: 1px solid #26334d;
      border-radius: 16px; padding: 1.75rem; text-align: center;
    }}
    h1 {{ color: #f87171; font-size: 1.2rem; }}
    p {{ color: #94a3b8; font-size: 0.9rem; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>Authentication Session Unavailable</h1>
    <p>{html.escape(message)}</p>
  </div>
</body>
</html>"""
