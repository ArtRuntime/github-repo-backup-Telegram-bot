"""Self-contained HTML/CSS/JS templates for landing UI and secure Telegram account login."""

from __future__ import annotations

import html
import json
import re
from typing import Any, Optional


_BOT_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")

_FONT_STACK = (
    '"JetBrainsMono NF", "JetBrainsMono Nerd Font", "JetBrains Mono", '
    'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace'
)

_FONT_HEAD_LINKS = """  <link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/mshaugh/nerdfont-webfonts@v3.3.0/build/jetbrainsmono-nf.css" />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/mshaugh/nerdfont-webfonts@v3.3.0/build/jetbrainsmono-nf-medium.css" />
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/mshaugh/nerdfont-webfonts@v3.3.0/build/jetbrainsmono-nf-semibold.css" />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600;700&display=swap" />"""

_SHARED_CSS = """
    :root {
      --bg: #080d1a;
      --card: rgba(15, 23, 42, 0.68);
      --surface: rgba(15, 23, 42, 0.54);
      --input-bg: rgba(8, 13, 26, 0.62);
      --text: #f8fafc;
      --muted: #cbd5e1;
      --accent: #38bdf8;
      --accent-2: #818cf8;
      --accent-hover: #0ea5e9;
      --danger: #f87171;
      --success: #4ade80;
      --border: rgba(148, 163, 184, 0.22);
    }
    * {
      box-sizing: border-box;
      font-family: inherit;
    }
    html, body { min-height: 100%; }
    body {
      margin: 0;
      font-family: __FONT_STACK__;
      font-feature-settings: "liga" 1, "calt" 1;
      background-color: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1.5rem 1rem;
      overflow-x: hidden;
      position: relative;
      cursor: default;
    }
    .bg-layer {
      position: fixed;
      top: -32px;
      right: -32px;
      bottom: -32px;
      left: -32px;
      z-index: 0;
      background: url('/static/banner.jpg') center center / cover no-repeat;
      -webkit-filter: blur(8px) brightness(0.58) saturate(1.22);
      filter: blur(8px) brightness(0.58) saturate(1.22);
      -webkit-transform: scale(1.06);
      transform: scale(1.06);
      transition: transform 0.25s ease-out;
      pointer-events: none;
    }
    .bg-vignette {
      position: fixed;
      top: 0;
      right: 0;
      bottom: 0;
      left: 0;
      z-index: 0;
      background:
        radial-gradient(circle at 20% 20%, rgba(129, 140, 248, 0.22) 0%, transparent 45%),
        radial-gradient(circle at 80% 80%, rgba(56, 189, 248, 0.20) 0%, transparent 48%),
        linear-gradient(180deg, rgba(8, 13, 26, 0.35) 0%, rgba(8, 13, 26, 0.72) 100%);
      pointer-events: none;
    }
    #fx-canvas {
      position: fixed;
      top: 0;
      right: 0;
      bottom: 0;
      left: 0;
      width: 100%;
      height: 100%;
      z-index: 1;
      pointer-events: none;
    }
    @keyframes fadeUp {
      from { opacity: 0; transform: translateY(16px) scale(0.985); }
      to { opacity: 1; transform: translateY(0) scale(1); }
    }
    @keyframes stepFadeIn {
      from { opacity: 0; transform: translateY(8px); }
      to { opacity: 1; transform: translateY(0); }
    }
    .glass-panel {
      position: relative;
      z-index: 2;
      width: 100%;
      background: var(--card);
      backdrop-filter: blur(18px) saturate(135%);
      -webkit-backdrop-filter: blur(18px) saturate(135%);
      border: 1px solid var(--border);
      border-radius: 20px;
      box-shadow:
        0 28px 64px rgba(0, 0, 0, 0.62),
        inset 0 1px 0 rgba(255, 255, 255, 0.12);
      animation: fadeUp 0.6s cubic-bezier(0.16, 1, 0.3, 1) both;
      overflow: hidden;
    }
    .glass-panel::before {
      content: "";
      position: absolute;
      top: 0;
      right: 0;
      bottom: 0;
      left: 0;
      background: radial-gradient(
        420px circle at var(--mx, 50%) var(--my, 30%),
        rgba(56, 189, 248, 0.13),
        transparent 60%
      );
      pointer-events: none;
      z-index: 0;
    }
    .glass-panel > * {
      position: relative;
      z-index: 1;
    }
    @keyframes ctaSheen {
      0% { transform: rotate(22deg) translateX(-160%); }
      100% { transform: rotate(22deg) translateX(460%); }
    }
    @keyframes ctaLaunchPulse {
      0% { transform: scale(0.96); box-shadow: 0 0 0 0 rgba(56, 189, 248, 0.75); }
      45% { transform: scale(1.025); box-shadow: 0 0 34px 10px rgba(129, 140, 248, 0.55); }
      100% { transform: scale(1); box-shadow: 0 10px 26px rgba(56, 189, 248, 0.28); }
    }
    @keyframes ctaInnerRipple {
      0% { transform: translate(-50%, -50%) scale(0); opacity: 0.75; }
      100% { transform: translate(-50%, -50%) scale(3.8); opacity: 0; }
    }
    .cta-ripple {
      position: absolute;
      width: 140px;
      height: 140px;
      border-radius: 50%;
      background: radial-gradient(circle, rgba(255, 255, 255, 0.75) 0%, rgba(56, 189, 248, 0.35) 55%, transparent 72%);
      pointer-events: none;
      z-index: 1;
      animation: ctaInnerRipple 0.68s cubic-bezier(0.16, 1, 0.3, 1) forwards;
    }
    @keyframes ringPop {
      0% { transform: translate(-50%, -50%) scale(0.15); opacity: 0.9; }
      100% { transform: translate(-50%, -50%) scale(1.85); opacity: 0; }
    }
    .click-ring {
      position: fixed;
      width: 58px;
      height: 58px;
      border-radius: 50%;
      border: 2px solid rgba(56, 189, 248, 0.85);
      box-shadow: 0 0 18px rgba(129, 140, 248, 0.65);
      pointer-events: none;
      z-index: 9999;
      animation: ringPop 0.62s cubic-bezier(0.16, 1, 0.3, 1) forwards;
    }
    @keyframes shockwavePop {
      0% { transform: translate(-50%, -50%) scale(0.15); opacity: 0.95; }
      100% { transform: translate(-50%, -50%) scale(4.8); opacity: 0; }
    }
    .cta-shockwave {
      position: fixed;
      width: 96px;
      height: 96px;
      border-radius: 50%;
      border: 2px solid rgba(56, 189, 248, 0.9);
      box-shadow: 0 0 28px rgba(129, 140, 248, 0.75), inset 0 0 22px rgba(56, 189, 248, 0.35);
      pointer-events: none;
      z-index: 9998;
      animation: shockwavePop 0.82s cubic-bezier(0.16, 1, 0.3, 1) forwards;
    }
""".replace("__FONT_STACK__", _FONT_STACK)

_BG_CANVAS_HTML = """  <div class="bg-layer" id="bg-layer" aria-hidden="true"></div>
  <div class="bg-vignette" aria-hidden="true"></div>
  <canvas id="fx-canvas" aria-hidden="true"></canvas>"""

_FX_CANVAS_SCRIPT = """  <script>
    (function () {
      try {
        var canvas = document.getElementById("fx-canvas");
        if (!canvas || !canvas.getContext) return;
        var ctx = canvas.getContext("2d");
        if (!ctx) return;
        var bg = document.getElementById("bg-layer");
        var card = document.getElementById("main-card");
        var reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

        function removeNode(el) {
          if (el && el.parentNode) el.parentNode.removeChild(el);
        }
        function closestEl(el, matchFn) {
          while (el && el.nodeType === 1) {
            if (matchFn(el)) return el;
            el = el.parentNode;
          }
          return null;
        }

        var w = 0, h = 0, dpr = 1;
        function resize() {
          dpr = Math.min(window.devicePixelRatio || 1, 2);
          w = window.innerWidth || document.documentElement.clientWidth || 360;
          h = window.innerHeight || document.documentElement.clientHeight || 640;
          canvas.width = Math.floor(w * dpr);
          canvas.height = Math.floor(h * dpr);
          canvas.style.width = w + "px";
          canvas.style.height = h + "px";
          if (ctx.setTransform) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        resize();
        window.addEventListener("resize", resize);

        var FLAKE_COUNT = reducedMotion ? 16 : 56;
        var flakes = [];
        var bursts = [];
        var trail = [];
        var windOffset = 0;
        var windBoost = 0;

        function makeFlake(randomY) {
          var depth = Math.random();
          return {
            x: Math.random() * w,
            y: randomY ? Math.random() * h : -12,
            r: 1.1 + depth * 2.6,
            vy: 0.45 + depth * 1.15,
            vx: (Math.random() - 0.5) * 0.4,
            phase: Math.random() * Math.PI * 2,
            alpha: 0.25 + depth * 0.55,
            crystal: depth > 0.72
          };
        }
        for (var i = 0; i < FLAKE_COUNT; i++) flakes.push(makeFlake(true));

        var palette = ["#38bdf8", "#818cf8", "#e0f2fe", "#c4b5fd", "#ffffff"];
        function spawnClickBurst(x, y) {
          var ring = document.createElement("span");
          ring.className = "click-ring";
          ring.style.left = x + "px";
          ring.style.top = y + "px";
          document.body.appendChild(ring);
          ring.addEventListener("animationend", function () { removeNode(ring); });
          setTimeout(function () { removeNode(ring); }, 800);

          var count = reducedMotion ? 6 : 14;
          for (var j = 0; j < count; j++) {
            var angle = (Math.PI * 2 * j) / count + (Math.random() - 0.5) * 0.35;
            var speed = 1.8 + Math.random() * 4.2;
            bursts.push({
              x: x,
              y: y,
              vx: Math.cos(angle) * speed,
              vy: Math.sin(angle) * speed - 0.8,
              size: 1.8 + Math.random() * 2.8,
              life: 1.0,
              decay: 0.02 + Math.random() * 0.02,
              color: palette[Math.floor(Math.random() * palette.length)]
            });
          }
        }

        function spawnElementLaunch(btn, x, y, options) {
          var opts = options || {};
          var rect = btn.getBoundingClientRect();
          var cx = x || (rect.left + rect.width / 2);
          var cy = y || (rect.top + rect.height / 2);

          var ripple = document.createElement("span");
          ripple.className = "cta-ripple";
          ripple.style.left = (cx - rect.left) + "px";
          ripple.style.top = (cy - rect.top) + "px";
          btn.appendChild(ripple);
          ripple.addEventListener("animationend", function () { removeNode(ripple); });
          setTimeout(function () { removeNode(ripple); }, 850);

          var waveDelays = opts.shockwaves === false ? [] : [0, 120];
          for (var wi = 0; wi < waveDelays.length; wi++) {
            (function (delay) {
              setTimeout(function () {
                var wave = document.createElement("span");
                wave.className = "cta-shockwave";
                wave.style.left = cx + "px";
                wave.style.top = cy + "px";
                document.body.appendChild(wave);
                wave.addEventListener("animationend", function () { removeNode(wave); });
                setTimeout(function () { removeNode(wave); }, 950);
              }, delay);
            })(waveDelays[wi]);
          }

          btn.classList.remove("launching");
          void btn.offsetWidth;
          btn.classList.add("launching");

          windBoost = reducedMotion ? 0.6 : (opts.windBoost || 2.2);
          var count = reducedMotion ? 10 : (opts.particles || 22);
          for (var k = 0; k < count; k++) {
            var px = rect.left + Math.random() * rect.width;
            var py = rect.top + Math.random() * rect.height;
            var angle = Math.atan2(py - cy, px - cx) + (Math.random() - 0.5) * 0.7;
            var speed = 2.2 + Math.random() * 5.0;
            bursts.push({
              x: cx + (Math.random() - 0.5) * 24,
              y: cy + (Math.random() - 0.5) * 12,
              vx: Math.cos(angle) * speed,
              vy: Math.sin(angle) * speed - 1.1,
              size: 2.0 + Math.random() * 3.2,
              life: 1.0,
              decay: 0.015 + Math.random() * 0.015,
              color: palette[Math.floor(Math.random() * palette.length)]
            });
          }
        }

        var enterBtn = document.getElementById("enter-bot-btn");
        var botCard = enterBtn ? closestEl(enterBtn, function (el) {
          return el.classList && el.classList.contains("bot-card");
        }) : null;
        var ctaResetTimer = null;
        if (enterBtn) {
          enterBtn.addEventListener("click", function (e) {
            var rect = enterBtn.getBoundingClientRect();
            var cx = e.clientX || (rect.left + rect.width / 2);
            var cy = e.clientY || (rect.top + rect.height / 2);
            spawnElementLaunch(enterBtn, cx, cy, { windBoost: 3.2, particles: 30 });

            if (botCard) {
              botCard.classList.remove("launching");
              void botCard.offsetWidth;
              botCard.classList.add("launching");
            }
            var labelEl = enterBtn.querySelector(".cta-label");
            if (labelEl) {
              if (!labelEl.getAttribute("data-orig-text")) {
                labelEl.setAttribute("data-orig-text", labelEl.textContent);
              }
              labelEl.textContent = "Opening Telegram Chat...";
              clearTimeout(ctaResetTimer);
              ctaResetTimer = setTimeout(function () {
                labelEl.textContent = labelEl.getAttribute("data-orig-text") || "Enter Bot Chat";
                enterBtn.classList.remove("launching");
                if (botCard) botCard.classList.remove("launching");
              }, 1500);
            }
          });
        }

        var primaryBtns = document.querySelectorAll("button.primary");
        for (var bi = 0; bi < primaryBtns.length; bi++) {
          (function (btn) {
            btn.addEventListener("click", function (e) {
              if (btn.disabled) return;
              var rect = btn.getBoundingClientRect();
              var cx = e.clientX || (rect.left + rect.width / 2);
              var cy = e.clientY || (rect.top + rect.height / 2);
              spawnElementLaunch(btn, cx, cy, { windBoost: 1.8, particles: 20 });
            });
          })(primaryBtns[bi]);
        }

        window.__fxCelebrate = function () {
          if (!card) return;
          var rect = card.getBoundingClientRect();
          spawnElementLaunch(
            card,
            rect.left + rect.width / 2,
            rect.top + rect.height / 2,
            { windBoost: 3.2, particles: 32 }
          );
        };

        var downEvt = window.PointerEvent ? "pointerdown" : "mousedown";
        window.addEventListener(downEvt, function (e) {
          var hitBtn = closestEl(e.target, function (el) {
            return el.id === "enter-bot-btn" || (el.tagName === "BUTTON" && el.classList && el.classList.contains("primary"));
          });
          if (hitBtn) return;
          spawnClickBurst(e.clientX || (w / 2), e.clientY || (h / 2));
        });

        var lastTrail = 0;
        var moveEvt = window.PointerEvent ? "pointermove" : "mousemove";
        window.addEventListener(moveEvt, function (e) {
          var nx = ((e.clientX || 0) / Math.max(w, 1)) - 0.5;
          var ny = ((e.clientY || 0) / Math.max(h, 1)) - 0.5;
          windOffset = nx * 0.9;
          if (!reducedMotion && bg) {
            bg.style.transform = "scale(1.06) translate3d(" + (-nx * 14).toFixed(1) + "px," + (-ny * 10).toFixed(1) + "px,0)";
          }
          if (card) {
            var rect = card.getBoundingClientRect();
            card.style.setProperty("--mx", (e.clientX - rect.left) + "px");
            card.style.setProperty("--my", (e.clientY - rect.top) + "px");
          }
          var now = Date.now();
          if (!reducedMotion && now - lastTrail > 38) {
            lastTrail = now;
            trail.push({
              x: e.clientX,
              y: e.clientY,
              r: 1.6 + Math.random() * 1.4,
              life: 0.85,
              color: Math.random() > 0.5 ? "#38bdf8" : "#818cf8"
            });
          }
        });

        function drawCrystal(x, y, r, alpha) {
          ctx.save();
          ctx.translate(x, y);
          ctx.strokeStyle = "rgba(224,242,254," + alpha.toFixed(2) + ")";
          ctx.lineWidth = 1;
          ctx.beginPath();
          for (var a = 0; a < 3; a++) {
            var ang = (a * Math.PI) / 3;
            var dx = Math.cos(ang) * r * 1.45;
            var dy = Math.sin(ang) * r * 1.45;
            ctx.moveTo(-dx, -dy);
            ctx.lineTo(dx, dy);
          }
          ctx.stroke();
          ctx.restore();
        }

        var raf = window.requestAnimationFrame || function (cb) { return setTimeout(cb, 33); };
        function tick() {
          ctx.clearRect(0, 0, w, h);
          windBoost *= 0.96;
          if (windBoost < 0.01) windBoost = 0;

          for (var fi = 0; fi < flakes.length; fi++) {
            var f = flakes[fi];
            f.phase += 0.018;
            f.y += f.vy + windBoost * 0.45;
            f.x += f.vx + Math.sin(f.phase) * 0.45 + windOffset + windBoost;
            if (f.y > h + 14) {
              flakes[fi] = makeFlake(false);
              continue;
            }
            if (f.x < -12) f.x = w + 10;
            if (f.x > w + 12) f.x = -10;

            if (f.crystal) {
              drawCrystal(f.x, f.y, f.r, f.alpha);
            } else {
              ctx.beginPath();
              ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
              ctx.fillStyle = "rgba(226,232,240," + f.alpha.toFixed(2) + ")";
              ctx.fill();
            }
          }

          for (var ti = trail.length - 1; ti >= 0; ti--) {
            var t = trail[ti];
            t.life -= 0.035;
            t.y -= 0.25;
            if (t.life <= 0) { trail.splice(ti, 1); continue; }
            ctx.globalAlpha = t.life * 0.55;
            ctx.fillStyle = t.color;
            ctx.beginPath();
            ctx.arc(t.x, t.y, t.r * t.life, 0, Math.PI * 2);
            ctx.fill();
          }

          for (var bi2 = bursts.length - 1; bi2 >= 0; bi2--) {
            var b = bursts[bi2];
            b.x += b.vx;
            b.y += b.vy;
            b.vy += 0.08;
            b.vx *= 0.97;
            b.life -= b.decay;
            if (b.life <= 0) { bursts.splice(bi2, 1); continue; }
            ctx.globalAlpha = b.life;
            ctx.fillStyle = b.color;
            ctx.beginPath();
            ctx.arc(b.x, b.y, b.size * b.life, 0, Math.PI * 2);
            ctx.fill();
          }

          ctx.globalAlpha = 1;
          raf(tick);
        }
        raf(tick);
      } catch (_err) {}
    })();
  </script>"""


def _fmt_uptime(seconds: float) -> str:
    secs = max(0, int(seconds))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins, s = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins or not parts:
        parts.append(f"{mins}m")
    if not days and not hours and not mins:
        return f"{s}s"
    return " ".join(parts)


def _render_creator_credit(
    admin_username: Optional[str] = None,
    admin_name: Optional[str] = None,
    admin_id: Optional[int] = None,
) -> str:
    safe_user = (
        admin_username.lstrip("@")
        if admin_username and _BOT_USERNAME_RE.match(admin_username.lstrip("@"))
        else None
    )
    if safe_user:
        esc = html.escape(safe_user, quote=True)
        return (
            f'Created by <a href="https://t.me/{esc}" target="_blank" '
            f'rel="noopener noreferrer">@{esc}</a>'
        )
    if admin_id is not None:
        label = html.escape(admin_name or str(admin_id))
        return (
            f'Created by <a href="tg://user?id={int(admin_id)}">{label}</a>'
        )
    return "Created by Administrator"


def render_home_page(
    *,
    bot_username: Optional[str] = None,
    bot_name: Optional[str] = None,
    has_bot_avatar: bool = False,
    admin_username: Optional[str] = None,
    admin_name: Optional[str] = None,
    admin_id: Optional[int] = None,
    db_connected: bool = True,
    uptime_seconds: float = 0.0,
) -> str:
    safe_username = (
        bot_username.lstrip("@")
        if bot_username and _BOT_USERNAME_RE.match(bot_username.lstrip("@"))
        else None
    )
    safe_bot_name = html.escape(bot_name or "Git Repository Archiver Bot")
    status_label = "Online" if db_connected else "Degraded (DB disconnected)"
    status_dot_color = "#4ade80" if db_connected else "#f59e0b"
    status_bg = "rgba(74, 222, 128, 0.12)" if db_connected else "rgba(245, 158, 11, 0.12)"
    status_border = "rgba(74, 222, 128, 0.35)" if db_connected else "rgba(245, 158, 11, 0.35)"
    uptime_label = html.escape(_fmt_uptime(uptime_seconds))
    avatar_inner_html = (
        f'<img src="/static/bot-avatar" alt="{safe_bot_name}" '
        'onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'flex\';" />'
        '<span class="bot-avatar-fallback" style="display:none;">🤖</span>'
        if has_bot_avatar
        else '<span class="bot-avatar-fallback">🤖</span>'
    )

    if safe_username:
        esc_user = html.escape(safe_username, quote=True)
        bot_cta_html = f"""
        <div class="bot-card">
          <div class="bot-meta">
            <div class="bot-avatar" aria-hidden="true">{avatar_inner_html}</div>
            <div>
              <div class="bot-name">{safe_bot_name}</div>
              <div class="bot-handle">@{esc_user}</div>
            </div>
          </div>
          <a class="cta-btn" id="enter-bot-btn" href="https://t.me/{esc_user}" target="_blank" rel="noopener noreferrer">
            <span class="cta-content">
              <svg class="cta-plane" viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
              </svg>
              <span class="cta-label">Enter Bot Chat (@{esc_user})</span>
              <span class="cta-arrow" aria-hidden="true">→</span>
            </span>
          </a>
          <p class="cta-hint">
            Open the chat on Telegram and send <code>/start</code> or <code>/help</code> to add repositories,
            connect upload accounts, and manage archive tasks.
          </p>
        </div>"""
    else:
        bot_cta_html = """
        <div class="bot-card">
          <div class="bot-meta">
            <div class="bot-avatar" aria-hidden="true">{avatar_inner_html}</div>
            <div>
              <div class="bot-name">Telegram Management Bot</div>
              <div class="bot-handle">Connecting...</div>
            </div>
          </div>
          <p class="cta-hint" style="margin-top: 0.75rem;">
            Bot username is currently unavailable. Open your configured Telegram bot chat directly and send
            <code>/start</code> once connected.
          </p>
        </div>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0" />
  <title>GitHub Repo Monitor &amp; Telegram Archiver</title>
{_FONT_HEAD_LINKS}
  <style>
{_SHARED_CSS}
    .wrap {{
      max-width: 740px;
      padding: 2rem;
    }}
    .top-bar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 0.65rem;
      margin-bottom: 1.15rem;
    }}
    .pill {{
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.32rem 0.8rem;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 600;
      background: {status_bg};
      border: 1px solid {status_border};
      color: var(--text);
      backdrop-filter: blur(8px);
      -webkit-backdrop-filter: blur(8px);
    }}
    .dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: {status_dot_color};
      box-shadow: 0 0 10px {status_dot_color};
      display: inline-block;
    }}
    .uptime {{
      font-size: 0.78rem;
      color: var(--muted);
    }}
    h1 {{
      margin: 0 0 0.55rem;
      font-size: 1.48rem;
      letter-spacing: -0.02em;
      line-height: 1.3;
      background: linear-gradient(120deg, #f8fafc 30%, #a5b4fc 68%, #38bdf8 100%);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
    }}
    .lead {{
      margin: 0 0 1.45rem;
      font-size: 0.87rem;
      line-height: 1.6;
      color: var(--muted);
    }}
    .bot-card {{
      background: var(--surface);
      border: 1px solid rgba(129, 140, 248, 0.28);
      border-radius: 14px;
      padding: 1.25rem;
      margin-bottom: 1.5rem;
      box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06);
      transition: border-color 0.2s ease, transform 0.2s ease;
    }}
    .bot-card:hover {{
      border-color: rgba(56, 189, 248, 0.55);
    }}
    .bot-meta {{
      display: flex;
      align-items: center;
      gap: 0.85rem;
      margin-bottom: 1rem;
    }}
    .bot-avatar {{
      width: 48px;
      height: 48px;
      border-radius: 13px;
      background: linear-gradient(135deg, rgba(129, 140, 248, 0.28), rgba(56, 189, 248, 0.24));
      border: 1px solid rgba(129, 140, 248, 0.45);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 1.4rem;
      flex-shrink: 0;
      overflow: hidden;
      box-shadow: 0 0 18px rgba(56, 189, 248, 0.22);
      transition: transform 0.2s ease, border-color 0.2s ease;
    }}
    .bot-card:hover .bot-avatar {{
      transform: scale(1.05);
      border-color: rgba(56, 189, 248, 0.72);
    }}
    .bot-avatar img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .bot-avatar-fallback {{
      width: 100%;
      height: 100%;
      display: flex;
      align-items: center;
      justify-content: center;
    }}
    .bot-name {{
      font-size: 1.02rem;
      font-weight: 700;
    }}
    .bot-handle {{
      font-size: 0.86rem;
      color: var(--accent);
      margin-top: 0.1rem;
    }}
    .cta-btn {{
      position: relative;
      display: block;
      width: 100%;
      text-align: center;
      padding: 0.88rem 1rem;
      border-radius: 11px;
      background: linear-gradient(135deg, var(--accent) 0%, var(--accent-2) 100%);
      color: #060b16;
      font-weight: 700;
      font-size: 0.96rem;
      text-decoration: none;
      overflow: hidden;
      box-shadow: 0 10px 26px rgba(56, 189, 248, 0.28);
      transition: filter 0.18s ease, transform 0.14s ease, box-shadow 0.18s ease;
    }}
    .cta-btn:hover {{
      filter: brightness(1.08);
      transform: translateY(-2px);
      box-shadow: 0 14px 32px rgba(129, 140, 248, 0.36);
    }}
    .cta-btn:active {{
      transform: translateY(0) scale(0.975);
    }}
    .cta-btn::after {{
      content: "";
      position: absolute;
      top: -40%;
      left: -45%;
      width: 38%;
      height: 180%;
      background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.5), transparent);
      transform: rotate(22deg) translateX(-160%);
      pointer-events: none;
    }}
    .cta-btn:hover::after {{
      animation: ctaSheen 0.85s ease forwards;
    }}
    .cta-content {{
      position: relative;
      z-index: 2;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 0.55rem;
    }}
    .cta-plane, .cta-arrow {{
      display: inline-flex;
      flex-shrink: 0;
      transition: transform 0.25s cubic-bezier(0.16, 1, 0.3, 1);
    }}
    .cta-btn:hover .cta-plane {{
      transform: translate(3px, -2px) scale(1.1);
    }}
    .cta-btn:hover .cta-arrow {{
      transform: translateX(4px);
    }}
    .cta-btn.launching {{
      animation: ctaLaunchPulse 0.72s cubic-bezier(0.16, 1, 0.3, 1);
    }}
    .cta-btn.launching::after {{
      animation: ctaSheen 0.65s ease forwards;
    }}
    .cta-btn.launching .cta-plane {{
      animation: planeTakeoff 0.85s cubic-bezier(0.22, 1, 0.36, 1);
    }}
    .bot-card.launching {{
      animation: cardAuraPulse 0.9s cubic-bezier(0.16, 1, 0.3, 1);
    }}
    @keyframes cardAuraPulse {{
      0% {{ border-color: rgba(56, 189, 248, 0.9); box-shadow: 0 0 0 0 rgba(56, 189, 248, 0.45); }}
      50% {{ border-color: rgba(129, 140, 248, 0.95); box-shadow: 0 0 36px 4px rgba(129, 140, 248, 0.28); }}
      100% {{ border-color: rgba(129, 140, 248, 0.28); box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.06); }}
    }}
    @keyframes planeTakeoff {{
      0% {{ transform: translate(0, 0) scale(1) rotate(0deg); opacity: 1; }}
      45% {{ transform: translate(28px, -22px) scale(1.3) rotate(14deg); opacity: 0; }}
      50% {{ transform: translate(-22px, 16px) scale(0.75) rotate(-10deg); opacity: 0; }}
      100% {{ transform: translate(0, 0) scale(1) rotate(0deg); opacity: 1; }}
    }}
    .cta-hint {{
      margin: 0.78rem 0 0;
      font-size: 0.82rem;
      color: var(--muted);
      line-height: 1.45;
    }}
    code {{
      background: rgba(148, 163, 184, 0.16);
      padding: 0.12rem 0.38rem;
      border-radius: 5px;
      color: var(--text);
      font-size: 0.8rem;
    }}
    .section-title {{
      font-size: 0.82rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
      margin: 0 0 0.85rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 0.85rem;
      margin-bottom: 1.5rem;
    }}
    .feat {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1rem;
      transition: transform 0.18s ease, border-color 0.2s ease, background 0.2s ease;
      cursor: pointer;
      user-select: none;
    }}
    .feat:hover {{
      transform: translateY(-2px);
      border-color: rgba(56, 189, 248, 0.45);
      background: rgba(30, 41, 59, 0.62);
    }}
    .feat:active {{
      transform: scale(0.985);
    }}
    .feat h3 {{
      margin: 0 0 0.35rem;
      font-size: 0.92rem;
      color: var(--text);
    }}
    .feat p {{
      margin: 0;
      font-size: 0.82rem;
      line-height: 1.45;
      color: var(--muted);
    }}
    .footer {{
      border-top: 1px solid var(--border);
      padding-top: 1rem;
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    .footer a {{
      color: var(--accent);
      text-decoration: none;
    }}
    .footer a:hover {{
      text-decoration: underline;
    }}
    .creator-badge {{
      margin-left: auto;
      padding: 0.3rem 0.72rem;
      border-radius: 999px;
      background: rgba(15, 23, 42, 0.62);
      border: 1px solid rgba(56, 189, 248, 0.26);
      font-size: 0.78rem;
    }}
  </style>
</head>
<body>
{_BG_CANVAS_HTML}

  <main class="wrap glass-panel" id="main-card">
    <div class="top-bar">
      <span class="pill"><span class="dot"></span>{html.escape(status_label)}</span>
      <span class="uptime">Uptime: {uptime_label}</span>
    </div>

    <h1>📦 GitHub Repo Monitor &amp; Telegram Archiver</h1>
    <p class="lead">
      Continuously monitors public repositories across GitHub, GitLab, Codeberg, Gitea, Bitbucket, and Hugging Face,
      tracks every commit, and archives exact-commit source code ZIPs directly to Telegram chats, groups, and channels.
    </p>

    {bot_cta_html}

    <div class="section-title">About This Bot</div>
    <section class="grid">
      <div class="feat">
        <h3>🔀 Multi-Platform Tracking</h3>
        <p>Monitors multiple branches per repository with ETag caching, rate-limit handling, and multi-token pooling.</p>
      </div>
      <div class="feat">
        <h3>🗜️ 1.8 GB Auto-Split + Merge</h3>
        <p>Automatically splits huge archives into Telegram-safe chunks and attaches a SHA-256 Python merge script.</p>
      </div>
      <div class="feat">
        <h3>🔐 Dynamic User Accounts</h3>
        <p>Connect multiple Telegram uploading accounts via encrypted single-use web auth — no plain-text secrets.</p>
      </div>
      <div class="feat">
        <h3>📰 Changelogs &amp; Recovery</h3>
        <p>Publishes commit changelogs to Telegra.ph / Graph.org and persists tasks in MongoDB across restarts.</p>
      </div>
    </section>

    <footer class="footer">
      <span>
        Open Source at
        <a href="https://github.com/ArtRuntime/github-repo-backup-Telegram-bot" target="_blank" rel="noopener noreferrer">GitHub</a>
        · <a href="/health">Health JSON (/health)</a>
      </span>
      <span class="creator-badge">{_render_creator_credit(admin_username, admin_name, admin_id)}</span>
    </footer>
  </main>

{_FX_CANVAS_SCRIPT}
</body>
</html>"""


def _safe_js_json(value: Any) -> str:
    return json.dumps(value).replace("</", "<\\/")


def render_auth_page(
    token: str,
    purpose: str,
    expires_iso: str,
    expires_epoch_ms: int = 0,
    admin_username: Optional[str] = None,
    admin_name: Optional[str] = None,
    admin_id: Optional[int] = None,
    initial_step: str = "awaiting_phone",
    initial_client_type: str = "kurigram",
    initial_code_info: Optional[dict[str, Any]] = None,
    initial_notice: Optional[str] = None,
) -> str:
    safe_token = html.escape(token, quote=True)
    safe_client = "telethon" if initial_client_type == "telethon" else "kurigram"
    title = "Reauthenticate Telegram Account" if purpose == "reauth" else "Connect Telegram Account"
    start_phone_cls = "step-pane" if initial_step == "awaiting_phone" else "step-pane hidden"
    start_code_cls = "step-pane" if initial_step == "awaiting_code" else "step-pane hidden"
    start_pw_cls = "step-pane" if initial_step == "awaiting_password" else "step-pane hidden"
    tabs_cls = "tabs" if initial_step == "awaiting_phone" else "tabs hidden"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0" />
  <title>{title}</title>
{_FONT_HEAD_LINKS}
  <style>
{_SHARED_CSS}
    .card {{
      max-width: 470px;
      padding: 1.85rem;
    }}
    .auth-badge {{
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.28rem 0.72rem;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 600;
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid rgba(56, 189, 248, 0.35);
      color: var(--accent);
      margin-bottom: 0.85rem;
    }}
    h1 {{
      font-size: 1.28rem;
      margin: 0 0 0.45rem;
      letter-spacing: -0.02em;
      background: linear-gradient(120deg, #f8fafc 30%, #a5b4fc 70%, #38bdf8 100%);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
    }}
    p.sub {{ font-size: 0.82rem; color: var(--muted); margin: 0 0 1.25rem; line-height: 1.5; }}
    .tabs {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.4rem;
      background: var(--input-bg);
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
      font-size: 0.82rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.18s ease;
    }}
    .tab.active {{
      background: linear-gradient(135deg, var(--accent) 0%, var(--accent-2) 100%);
      color: #060b16;
      box-shadow: 0 4px 14px rgba(56, 189, 248, 0.25);
    }}
    .step-pane {{
      animation: stepFadeIn 0.32s cubic-bezier(0.16, 1, 0.3, 1);
    }}
    label {{ display: block; font-size: 0.8rem; font-weight: 500; margin-bottom: 0.45rem; color: var(--muted); }}
    input, textarea {{
      width: 100%;
      padding: 0.75rem 0.9rem;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: var(--input-bg);
      color: var(--text);
      font-size: 0.9rem;
      margin-bottom: 1rem;
      transition: border-color 0.18s ease, box-shadow 0.18s ease, background 0.18s ease;
    }}
    textarea {{
      font-size: 0.78rem;
      resize: vertical;
      min-height: 108px;
      line-height: 1.45;
    }}
    input:focus, textarea:focus {{
      outline: none;
      border-color: var(--accent);
      background: rgba(8, 13, 26, 0.82);
      box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.18);
    }}
    button.primary {{
      position: relative;
      overflow: hidden;
      width: 100%;
      padding: 0.82rem 1rem;
      border-radius: 10px;
      border: none;
      background: linear-gradient(135deg, var(--accent) 0%, var(--accent-2) 100%);
      color: #060b16;
      font-weight: 700;
      font-size: 0.92rem;
      cursor: pointer;
      box-shadow: 0 10px 26px rgba(56, 189, 248, 0.25);
      transition: filter 0.18s ease, transform 0.14s ease, box-shadow 0.18s ease, opacity 0.15s ease;
    }}
    button.primary::after {{
      content: "";
      position: absolute;
      top: -40%;
      left: -45%;
      width: 38%;
      height: 180%;
      background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.48), transparent);
      transform: rotate(22deg) translateX(-160%);
      pointer-events: none;
    }}
    button.primary:hover:not(:disabled) {{
      filter: brightness(1.08);
      transform: translateY(-2px);
      box-shadow: 0 14px 32px rgba(129, 140, 248, 0.34);
    }}
    button.primary:hover:not(:disabled)::after {{
      animation: ctaSheen 0.85s ease forwards;
    }}
    button.primary:active:not(:disabled) {{
      transform: translateY(0) scale(0.975);
    }}
    button.primary.launching {{
      animation: ctaLaunchPulse 0.68s cubic-bezier(0.16, 1, 0.3, 1);
    }}
    button.primary:disabled {{ opacity: 0.6; cursor: not-allowed; }}
    button.secondary {{
      width: 100%;
      padding: 0.7rem;
      border-radius: 10px;
      margin-top: 0.65rem;
      background: rgba(15, 23, 42, 0.45);
      color: var(--muted);
      border: 1px solid var(--border);
      font-weight: 600;
      font-size: 0.84rem;
      cursor: pointer;
      transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
    }}
    button.secondary:hover:not(:disabled) {{
      color: var(--text);
      border-color: rgba(148, 163, 184, 0.48);
      background: rgba(30, 41, 59, 0.55);
    }}
    .hint {{ font-size: 0.76rem; color: var(--muted); margin: -0.55rem 0 1rem; }}
    .msg {{
      margin-top: 1rem;
      font-size: 0.82rem;
      padding: 0.72rem 0.88rem;
      border-radius: 10px;
      display: none;
      line-height: 1.45;
      animation: stepFadeIn 0.25s ease;
    }}
    .msg.error {{ display: block; background: rgba(248, 113, 113, 0.14); border: 1px solid rgba(248, 113, 113, 0.35); color: var(--danger); }}
    .msg.success {{ display: block; background: rgba(74, 222, 128, 0.14); border: 1px solid rgba(74, 222, 128, 0.35); color: var(--success); }}
    .hidden {{ display: none; }}
    .footer {{
      margin-top: 1.35rem;
      padding-top: 1rem;
      border-top: 1px solid var(--border);
      font-size: 0.74rem;
      color: var(--muted);
      text-align: center;
      line-height: 1.55;
    }}
    .footer a {{ color: var(--accent); text-decoration: none; }}
    .footer a:hover {{ text-decoration: underline; }}
    .client-pills {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 0.45rem;
      margin-bottom: 0.85rem;
    }}
    .client-pill {{
      padding: 0.55rem 0.65rem;
      border-radius: 10px;
      border: 1px solid var(--border);
      background: rgba(15, 23, 42, 0.7);
      color: var(--muted);
      font-family: inherit;
      font-size: 0.78rem;
      font-weight: 600;
      cursor: pointer;
      transition: border-color 0.2s, color 0.2s, background 0.2s;
    }}
    .client-pill.active {{
      border-color: var(--accent);
      color: var(--text);
      background: rgba(56, 189, 248, 0.14);
    }}
    .qr-wrap {{
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 0.75rem;
      margin-bottom: 0.85rem;
    }}
    .qr-frame {{
      width: 210px;
      height: 210px;
      border-radius: 14px;
      background: #ffffff;
      padding: 10px;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
    }}
    .qr-frame img {{
      width: 100%;
      height: 100%;
      display: block;
    }}
    .qr-placeholder {{
      color: #475569;
      font-size: 0.78rem;
      text-align: center;
      padding: 0.75rem;
    }}
  </style>
</head>
<body>
{_BG_CANVAS_HTML}

  <div class="card glass-panel" id="main-card">
    <div class="auth-badge">🔐 Encrypted Single-Use Session</div>
    <h1>{title}</h1>
    <p class="sub">Credentials are verified live against Telegram and never logged or stored in plain text.</p>

    <div id="mode-tabs" class="{tabs_cls}">
      <button id="tab-phone" class="tab active" onclick="switchMode('phone')">Phone OTP</button>
      <button id="tab-qr" class="tab" onclick="switchMode('qr')">QR Code</button>
      <button id="tab-session" class="tab" onclick="switchMode('session')">Session</button>
    </div>

    <div id="step-phone" class="{start_phone_cls}">
      <label>Auth Client</label>
      <div class="client-pills">
        <button id="pill-kurigram" type="button" class="client-pill {'active' if safe_client == 'kurigram' else ''}" onclick="selectClient('kurigram')">⚡ Kurigram</button>
        <button id="pill-telethon" type="button" class="client-pill {'active' if safe_client == 'telethon' else ''}" onclick="selectClient('telethon')">📡 Telethon</button>
      </div>
      <label for="phone">Telegram Phone Number (with country code)</label>
      <input id="phone" type="tel" inputmode="tel" maxlength="16" pattern="^\\+[1-9][0-9]{{6,14}}$" placeholder="+919876543210 or +15551234567" autocomplete="tel" />
      <div class="hint">Include full country code (e.g. +91 for India, +1 for US). Or use QR Code / Session String if Telegram blocks OTP.</div>
      <button id="btn-send-code" class="primary" onclick="sendCode()">Send Verification Code</button>
    </div>

    <div id="step-qr" class="step-pane hidden">
      <div class="qr-wrap">
        <div class="qr-frame" id="qr-frame">
          <div class="qr-placeholder">Generating QR code...</div>
        </div>
        <div class="hint" id="qr-hint" style="margin:0;text-align:center;">
          Open <b>Telegram</b> on your phone → <b>Settings</b> → <b>Devices</b> → <b>Link Desktop Device</b> and scan this QR code.
        </div>
      </div>
      <button id="btn-qr-refresh" class="primary" type="button" onclick="startQrLogin()">Refresh QR Code</button>
    </div>

    <div id="step-session" class="step-pane hidden">
      <label for="session-str">Kurigram / Pyrogram Session String</label>
      <textarea id="session-str" maxlength="2048" placeholder="Paste your exported session string here..."></textarea>
      <div class="hint">Validated live against Telegram and encrypted with Fernet before saving.</div>
      <button id="btn-import-session" class="primary" onclick="importSession()">Connect with Session String</button>
    </div>

    <div id="step-code" class="{start_code_cls}">
      <label for="code">Telegram Verification Code</label>
      <input id="code" type="text" inputmode="numeric" maxlength="8" pattern="^[0-9]{{4,8}}$" placeholder="12345" autocomplete="one-time-code" />
      <div id="code-delivery-hint" class="hint">Check the official Telegram service chat (+42777 / 777000) in your app, SMS, or email.</div>
      <button id="btn-verify-code" class="primary" onclick="verifyCode()">Verify Code</button>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.5rem;margin-top:0.1rem;">
        <button id="btn-resend-code" class="secondary hidden" onclick="resendCode()" type="button">Resend Code</button>
        <button id="btn-use-session" class="secondary" onclick="useSessionFallback()" type="button">Use Session String</button>
      </div>
      <button id="btn-change-phone" class="secondary" onclick="changePhone()" type="button">Change Phone Number</button>
    </div>

    <div id="step-password" class="{start_pw_cls}">
      <label for="password">Two-Step Verification Password</label>
      <input id="password" type="password" maxlength="256" placeholder="Enter 2FA password" autocomplete="current-password" />
      <button id="btn-verify-pw" class="primary" onclick="verifyPassword()">Complete Sign-In</button>
    </div>

    <div id="step-done" class="step-pane hidden">
      <p style="color: var(--success); font-weight: 600; margin: 0;">Account connected successfully! You can close this window and return to Telegram.</p>
    </div>

    <button id="btn-cancel" class="secondary" onclick="cancelAuth()">Cancel Session</button>
    <div id="status-msg" class="msg"></div>
    <div class="footer">
      <span id="countdown">Expires in 05:00</span> ({html.escape(expires_iso)})<br/>
      <span style="display:inline-block;margin-top:6px;">
        Open Source at <a href="https://github.com/ArtRuntime/github-repo-backup-Telegram-bot" target="_blank" rel="noopener noreferrer">GitHub</a> · {_render_creator_credit(admin_username, admin_name, admin_id)}
      </span>
    </div>
  </div>

{_FX_CANVAS_SCRIPT}
  <script>
    var TOKEN = "{safe_token}";
    var EXPIRES_AT_MS = {expires_epoch_ms};
    var INITIAL_STEP = {_safe_js_json(initial_step)};
    var INITIAL_CODE_INFO = {_safe_js_json(initial_code_info)};
    var INITIAL_NOTICE = {_safe_js_json(initial_notice)};
    var selectedClient = {_safe_js_json(safe_client)};
    var sessionEnded = false;
    var resendTimer = null;
    var qrPollTimer = null;
    var resendNextLabel = "SMS";

    function pad2(n) {{
      return n < 10 ? "0" + n : String(n);
    }}
    function setClass(el, cls, on) {{
      if (!el) return;
      if (on) el.classList.add(cls);
      else el.classList.remove(cls);
    }}
    function trimStr(s) {{
      return String(s || "").replace(/^\\s+|\\s+$/g, "");
    }}

    window.addEventListener("pageshow", function (event) {{
      if (event && event.persisted) window.location.reload();
    }});

    function lockForm() {{
      sessionEnded = true;
      var els = document.querySelectorAll("input, textarea, button");
      for (var i = 0; i < els.length; i++) {{
        els[i].disabled = true;
      }}
    }}

    function updateCountdown() {{
      if (sessionEnded || !EXPIRES_AT_MS) return;
      var diffSec = Math.max(0, Math.floor((EXPIRES_AT_MS - Date.now()) / 1000));
      var mins = pad2(Math.floor(diffSec / 60));
      var secs = pad2(diffSec % 60);
      var el = document.getElementById("countdown");
      if (el) el.textContent = "Expires in " + mins + ":" + secs;
      if (diffSec <= 0) {{
        lockForm();
        showMsg("Session expired after 5 minutes. Request a new link from the bot.", true);
        httpJson("POST", "/auth/" + TOKEN + "/cancel", {{}}, function () {{}}, function () {{}});
      }}
    }}
    updateCountdown();
    var countdownTimer = setInterval(updateCountdown, 1000);

    function showMsg(text, isError) {{
      var el = document.getElementById("status-msg");
      if (!el) return;
      el.textContent = text;
      el.className = "msg " + (isError ? "error" : "success");
    }}
    function clearMsg() {{
      var el = document.getElementById("status-msg");
      if (!el) return;
      el.className = "msg";
      el.textContent = "";
    }}
    function showStep(id) {{
      var steps = ["step-phone", "step-qr", "step-session", "step-code", "step-password", "step-done"];
      for (var i = 0; i < steps.length; i++) {{
        setClass(document.getElementById(steps[i]), "hidden", steps[i] !== id);
      }}
      if (id !== "step-qr") {{
        stopQrPoll();
      }}
      var tabs = document.getElementById("mode-tabs");
      if (id === "step-code" || id === "step-password" || id === "step-done") {{
        setClass(tabs, "hidden", true);
      }} else {{
        setClass(tabs, "hidden", false);
      }}
      if (id === "step-done") {{
        sessionEnded = true;
        clearInterval(countdownTimer);
        clearInterval(resendTimer);
        stopQrPoll();
        setClass(document.getElementById("btn-cancel"), "hidden", true);
        if (window.__fxCelebrate) window.__fxCelebrate();
      }}
    }}
    function selectClient(client) {{
      selectedClient = client === "telethon" ? "telethon" : "kurigram";
      setClass(document.getElementById("pill-kurigram"), "active", selectedClient === "kurigram");
      setClass(document.getElementById("pill-telethon"), "active", selectedClient === "telethon");
    }}
    function stopQrPoll() {{
      if (qrPollTimer) {{
        clearInterval(qrPollTimer);
        qrPollTimer = null;
      }}
    }}
    function setupResendButton(data) {{
      clearInterval(resendTimer);
      var btn = document.getElementById("btn-resend-code");
      var hint = document.getElementById("code-delivery-hint");
      if (hint && data && data.message) hint.textContent = data.message;
      if (!btn) return;
      if (!data || !data.next_type) {{
        setClass(btn, "hidden", true);
        return;
      }}
      resendNextLabel = String(data.next_type).replace(/_/g, " ").toUpperCase();
      var left = Math.max(0, parseInt(data.timeout || 0, 10) || 0);
      setClass(btn, "hidden", false);
      if (left <= 0) {{
        btn.disabled = false;
        btn.textContent = "Resend (" + resendNextLabel + ")";
        return;
      }}
      btn.disabled = true;
      btn.textContent = "Resend (" + left + "s)";
      resendTimer = setInterval(function () {{
        left -= 1;
        if (left <= 0 || sessionEnded) {{
          clearInterval(resendTimer);
          if (!sessionEnded) {{
            btn.disabled = false;
            btn.textContent = "Resend (" + resendNextLabel + ")";
          }}
        }} else {{
          btn.textContent = "Resend (" + left + "s)";
        }}
      }}, 1000);
    }}
    function httpJson(method, path, body, onSuccess, onError) {{
      try {{
        var xhr = new XMLHttpRequest();
        xhr.open(method, path, true);
        xhr.timeout = 30000;
        if (method !== "GET") {{
          xhr.setRequestHeader("Content-Type", "application/json");
        }}
        xhr.onreadystatechange = function () {{
          if (xhr.readyState !== 4) return;
          var data = {{}};
          try {{
            data = xhr.responseText ? JSON.parse(xhr.responseText) : {{}};
          }} catch (_e) {{
            data = {{}};
          }}
          if (xhr.status >= 200 && xhr.status < 300) {{
            onSuccess(data);
          }} else {{
            onError(new Error(data.detail || ("Request failed (" + xhr.status + ")")));
          }}
        }};
        xhr.onerror = function () {{
          onError(new Error("Network error. Check your connection and try again."));
        }};
        xhr.ontimeout = function () {{
          onError(new Error("Request timed out. Please try again."));
        }};
        xhr.send(method === "GET" ? null : JSON.stringify(body || {{}}));
      }} catch (err) {{
        onError(err);
      }}
    }}
    function setBusy(btnId, label, busy) {{
      var btn = document.getElementById(btnId);
      if (!btn) return;
      if (busy) {{
        if (!btn.getAttribute("data-orig")) btn.setAttribute("data-orig", btn.textContent);
        btn.disabled = true;
        btn.textContent = label;
      }} else {{
        btn.disabled = false;
        btn.textContent = btn.getAttribute("data-orig") || label;
      }}
    }}
    function changePhone() {{
      clearInterval(resendTimer);
      clearMsg();
      httpJson("POST", "/auth/" + TOKEN + "/reset-phone", {{}}, function () {{ switchMode("phone"); }}, function () {{ switchMode("phone"); }});
    }}
    function useSessionFallback() {{
      clearInterval(resendTimer);
      clearMsg();
      httpJson("POST", "/auth/" + TOKEN + "/reset-phone", {{}}, function () {{ switchMode("session"); }}, function () {{ switchMode("session"); }});
    }}
    (function restoreInitialStep() {{
      if (INITIAL_STEP === "awaiting_code") {{
        showStep("step-code");
        if (INITIAL_CODE_INFO) {{
          setupResendButton(INITIAL_CODE_INFO);
          if (INITIAL_CODE_INFO.message) showMsg(INITIAL_CODE_INFO.message, false);
        }}
      }} else if (INITIAL_STEP === "awaiting_password") {{
        showStep("step-password");
        showMsg(INITIAL_NOTICE || "Two-step verification is enabled. Enter your password.", false);
      }} else if (INITIAL_NOTICE) {{
        showMsg(INITIAL_NOTICE, true);
      }}
    }})();
    function switchMode(mode) {{
      clearMsg();
      setClass(document.getElementById("tab-phone"), "active", mode === "phone");
      setClass(document.getElementById("tab-qr"), "active", mode === "qr");
      setClass(document.getElementById("tab-session"), "active", mode === "session");
      if (mode === "qr") {{
        showStep("step-qr");
        startQrLogin();
      }} else if (mode === "session") {{
        showStep("step-session");
      }} else {{
        showStep("step-phone");
      }}
    }}
    function startQrLogin() {{
      stopQrPoll();
      var frame = document.getElementById("qr-frame");
      if (frame) frame.innerHTML = '<div class="qr-placeholder">Generating QR code...</div>';
      setBusy("btn-qr-refresh", "Generating...", true);
      httpJson("POST", "/auth/" + TOKEN + "/qr/start", {{}}, function (data) {{
        setBusy("btn-qr-refresh", "Refresh QR Code", false);
        if (frame && data.qr_data_uri) {{
          frame.innerHTML = '<img src="' + data.qr_data_uri + '" alt="Telegram QR Login" />';
        }}
        showMsg("Scan the QR code in your Telegram app (Devices -> Link Desktop Device).", false);
        qrPollTimer = setInterval(pollQrStatus, 1800);
      }}, function (e) {{
        setBusy("btn-qr-refresh", "Refresh QR Code", false);
        if (frame) frame.innerHTML = '<div class="qr-placeholder">Failed to load QR code.</div>';
        showMsg(e.message, true);
      }});
    }}
    function pollQrStatus() {{
      if (sessionEnded) {{ stopQrPoll(); return; }}
      httpJson("GET", "/auth/" + TOKEN + "/qr/status", null, function (data) {{
        if (data.status === "completed") {{
          stopQrPoll();
          showMsg("QR code verified and account connected!", false);
          showStep("step-done");
        }} else if (data.status === "password_required") {{
          stopQrPoll();
          showMsg("Two-step verification is enabled. Enter your password.", false);
          showStep("step-password");
        }} else if (data.status === "expired") {{
          stopQrPoll();
          showMsg("QR code expired. Click Refresh QR Code to generate a new one.", true);
        }} else if (data.status === "error") {{
          stopQrPoll();
          showMsg(data.error || "QR login failed.", true);
        }}
      }}, function () {{}});
    }}
    function sendCode() {{
      var phone = trimStr(document.getElementById("phone").value);
      if (!/^\\+[1-9][0-9]{{6,14}}$/.test(phone)) {{
        showMsg("Enter a valid phone number with country code (e.g., +919876543210).", true);
        return;
      }}
      setBusy("btn-send-code", "Sending...", true);
      httpJson("POST", "/auth/" + TOKEN + "/send-code", {{
        phone_number: phone,
        client_type: selectedClient
      }}, function (data) {{
        setBusy("btn-send-code", "Send Verification Code", false);
        showMsg(data.message || "Verification code requested.", false);
        showStep("step-code");
        setupResendButton(data);
      }}, function (e) {{
        setBusy("btn-send-code", "Send Verification Code", false);
        showMsg(e.message, true);
      }});
    }}
    function resendCode() {{
      setBusy("btn-resend-code", "Resending...", true);
      httpJson("POST", "/auth/" + TOKEN + "/resend-code", {{}}, function (data) {{
        setBusy("btn-resend-code", "Resend Code", false);
        showMsg(data.message || "Verification code resent.", false);
        setupResendButton(data);
      }}, function (e) {{
        setBusy("btn-resend-code", "Resend Code", false);
        showMsg(e.message, true);
      }});
    }}
    function importSession() {{
      var session_string = trimStr(document.getElementById("session-str").value);
      if (!/^[A-Za-z0-9_=-]{{50,2048}}$/.test(session_string)) {{
        showMsg("Invalid session string format.", true);
        return;
      }}
      setBusy("btn-import-session", "Validating & Connecting...", true);
      httpJson("POST", "/auth/" + TOKEN + "/import-session", {{ session_string: session_string }}, function () {{
        setBusy("btn-import-session", "Connect with Session String", false);
        showMsg("Session string verified and connected!", false);
        showStep("step-done");
      }}, function (e) {{
        setBusy("btn-import-session", "Connect with Session String", false);
        showMsg(e.message, true);
      }});
    }}
    function verifyCode() {{
      var code = trimStr(document.getElementById("code").value);
      if (!/^[0-9]{{4,8}}$/.test(code)) {{
        showMsg("Enter a valid numeric verification code.", true);
        return;
      }}
      setBusy("btn-verify-code", "Verifying...", true);
      httpJson("POST", "/auth/" + TOKEN + "/verify-code", {{ code: code }}, function (data) {{
        setBusy("btn-verify-code", "Verify Code", false);
        if (data.status === "password_required") {{
          showMsg("Two-step verification is enabled. Enter your password.", false);
          showStep("step-password");
        }} else {{
          showMsg("Authenticated!", false);
          showStep("step-done");
        }}
      }}, function (e) {{
        setBusy("btn-verify-code", "Verify Code", false);
        showMsg(e.message, true);
      }});
    }}
    function verifyPassword() {{
      var password = document.getElementById("password").value;
      setBusy("btn-verify-pw", "Signing In...", true);
      httpJson("POST", "/auth/" + TOKEN + "/verify-password", {{ password: password }}, function () {{
        setBusy("btn-verify-pw", "Complete Sign-In", false);
        showMsg("Authenticated!", false);
        showStep("step-done");
      }}, function (e) {{
        setBusy("btn-verify-pw", "Complete Sign-In", false);
        showMsg(e.message, true);
      }});
    }}
    function cancelAuth() {{
      httpJson("POST", "/auth/" + TOKEN + "/cancel", {{}}, function () {{
        clearInterval(countdownTimer);
        lockForm();
        showMsg("Authentication session cancelled.", true);
      }}, function (e) {{
        showMsg(e.message, true);
      }});
    }}
    document.getElementById("phone").addEventListener("input", function () {{
      var hadPlus = this.value.indexOf("+") === 0;
      var digits = this.value.replace(/[^0-9]/g, "");
      this.value = (hadPlus ? "+" : (digits ? "+" : "")) + digits.slice(0, 15);
    }});
    document.getElementById("code").addEventListener("input", function () {{
      this.value = this.value.replace(/[^0-9]/g, "").slice(0, 8);
    }});
    document.getElementById("session-str").addEventListener("input", function () {{
      this.value = this.value.replace(/[^A-Za-z0-9_=-]/g, "");
    }});
    document.getElementById("phone").addEventListener("keydown", function (e) {{ if ((e.keyCode || 0) === 13 || e.key === "Enter") sendCode(); }});
    document.getElementById("code").addEventListener("keydown", function (e) {{ if ((e.keyCode || 0) === 13 || e.key === "Enter") verifyCode(); }});
    document.getElementById("password").addEventListener("keydown", function (e) {{ if ((e.keyCode || 0) === 13 || e.key === "Enter") verifyPassword(); }});
  </script>
</body>
</html>"""


def render_error_page(message: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0" />
  <title>Authentication Unavailable</title>
{_FONT_HEAD_LINKS}
  <style>
{_SHARED_CSS}
    .card {{
      max-width: 440px;
      padding: 1.9rem;
      text-align: center;
    }}
    h1 {{ color: #f87171; font-size: 1.15rem; margin: 0 0 0.65rem; }}
    p {{ color: var(--muted); font-size: 0.86rem; line-height: 1.5; margin: 0; }}
  </style>
</head>
<body>
{_BG_CANVAS_HTML}

  <div class="card glass-panel" id="main-card">
    <h1>Authentication Session Unavailable</h1>
    <p>{html.escape(message)}</p>
  </div>

{_FX_CANVAS_SCRIPT}
</body>
</html>"""
