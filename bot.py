# -*- coding: utf-8 -*-
"""
Kiro Solver — بوت حل كورسات Qureo (نسخة مصلحة)

اللي اتصلح في النسخة دي بالمقارنة مع النسخة القديمة:
  1. البروكسي بقى ليه شاشة في لوحة التحكم + اختبار حقيقي (مش مكتوب في الكود).
  2. الكود مبقاش بيتحرق لما المحاولة تفشل (كان بيتحرق والرصيد بس هو اللي بيرجع).
  3. العمليات (jobs) بقت بتتقفل done/failed بدل ما تفضل running للأبد.
  4. عدد الكورسات اللي اتحلت بقى بيتزود بعد النجاح بس (كان بيتزود قبل ما يبدأ).
  5. باسورد الطالب مبقاش بيتخزن في الداتابيز خالص.
  6. محرك الحل بقى حقيقي: بيقرا الأسئلة ويجاوبها من answers.json أو من AI اختياري،
     ولو مفيش مصدر إجابات بيقول الحقيقة ويرجّع الرصيد والكود.
  7. رسائل واضحة لكل حالة فشل (حجب بلد / شبكة / بيانات غلط / محرك ناقص).
  8. زرار إلغاء + /cancel، وتقسيم الرسائل الطويلة.

جديد في v8 — «أي حد من أي بلد»:
  • مفيش أي شرط على المستخدم: لا بروكسي ولا VPN ولا بلد. المستخدم بيفتح البوت
    ويحل من أي مكان في العالم، لأن الـ IP اللي المنصة بتشوفه هو IP السيرفر
    (البروكسي بتاعنا)، مش IPه.
  • البروكسي المصري ده **خط اتصال البوت نفسه**، بيتظبط مرة واحدة من لوحة
    التحكم — ومحدش من المستخدمين بيشوفه ولا بيعمل حاجة.
  • بركة بروكسيات: فحص بالتوازي + كاش صحة (نجح = 5 دقايق، وقع = دقيقتين)
    + بروكسي ثابت لكل مستخدم (sticky) + لف على الباقي لو وقع.
  • مراقبة مستمرة كل 5 دقايق: تنبيه للأدمن أول ما تقع كلها وأول ما ترجع.
  • المستخدم عمره ما يشوف كلام تقني عن بروكسي/بلد — رسالة واحدة بسيطة
    والرصيد والكود بيرجعوا فورًا. التفاصيل التقنية بتوصل للأدمن بس.
"""
import json
import os
import re
import sqlite3
import threading
import time
import traceback

import requests

import answer_engine
import qureo

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data.db")

ADMIN_ID = 8993549019
BOT_NAME = "Kiro Solver"

FREE_CREDITS = 1
COST_PER_SOLVE = 1


# ------------------------------------------------------------------ config
def load_token():
    for name in ("bot.env", ".env"):
        p = os.path.join(BASE_DIR, name)
        if os.path.exists(p):
            for line in open(p, encoding="utf-8", errors="ignore"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() in ("BOT_TOKEN", "TOKEN"):
                    return v.strip().strip('"').strip("'")
    return os.environ.get("BOT_TOKEN", "").strip()


TOKEN = load_token()
API = "https://api.telegram.org/bot%s/" % TOKEN

if not TOKEN:
    raise SystemExit("BOT_TOKEN مش موجود — حطه في bot.env")


# ------------------------------------------------------------------ database
_db_lock = threading.Lock()
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
conn.row_factory = sqlite3.Row


def q(sql, args=(), one=False, write=False):
    with _db_lock:
        cur = conn.execute(sql, args)
        if write:
            conn.commit()
            return cur.lastrowid
        rows = cur.fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def qr(sql, args=()):
    """تنفيذ كتابة وبيرجّع عدد الصفوف اللي اتغيرت (للخصم الذري)."""
    with _db_lock:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.rowcount


def init_db():
    with _db_lock:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            name TEXT, username TEXT,
            credits INTEGER DEFAULT 0,
            banned INTEGER DEFAULT 0,
            invited_by INTEGER DEFAULT 0,
            invited_count INTEGER DEFAULT 0,
            solved_count INTEGER DEFAULT 0,
            joined TEXT,
            first_solve INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS used_codes(
            code TEXT PRIMARY KEY,
            user_id INTEGER,
            course TEXT,
            at TEXT
        );
        CREATE TABLE IF NOT EXISTS pending(
            user_id INTEGER PRIMARY KEY,
            step TEXT,
            data TEXT
        );
        CREATE TABLE IF NOT EXISTS payments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER, amount INTEGER, credits INTEGER,
            status TEXT DEFAULT 'waiting',
            at TEXT
        );
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS jobs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER, course TEXT, code TEXT, password TEXT,
            status TEXT DEFAULT 'queued', result TEXT, at TEXT
        );
        """)
        conn.commit()


DEFAULT_PAY_NUMBER = "01042664442"


def seed_defaults():
    if not get_setting("pay_number", "").strip():
        set_setting("pay_number", DEFAULT_PAY_NUMBER)
    if not get_setting("pay_price", "").strip():
        set_setting("pay_price", "10 رصيد = 50 جنيه")


def now():
    return time.strftime("%Y-%m-%d %H:%M", time.localtime())


def get_setting(k, default=""):
    r = q("SELECT v FROM settings WHERE k=?", (k,), one=True)
    return r["v"] if r else default


def set_setting(k, v):
    q("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
      (k, str(v)), write=True)


def get_user(uid):
    return q("SELECT * FROM users WHERE id=?", (uid,), one=True)


def ensure_user(uid, name="", username=""):
    u = get_user(uid)
    if u:
        return u
    q("INSERT INTO users(id,name,username,credits,joined) VALUES(?,?,?,?,?)",
      (uid, name or "", username or "", FREE_CREDITS, now()), write=True)
    return get_user(uid)


def add_credits(uid, n):
    q("UPDATE users SET credits=credits+? WHERE id=?", (n, uid), write=True)


def set_step(uid, step, data=None):
    q("INSERT INTO pending(user_id,step,data) VALUES(?,?,?) "
      "ON CONFLICT(user_id) DO UPDATE SET step=excluded.step, data=excluded.data",
      (uid, step, json.dumps(data or {}, ensure_ascii=False)), write=True)


def get_step(uid):
    r = q("SELECT step,data FROM pending WHERE user_id=?", (uid,), one=True)
    if not r:
        return None, {}
    try:
        return r["step"], json.loads(r["data"] or "{}")
    except Exception:
        return r["step"], {}


def clear_step(uid):
    q("DELETE FROM pending WHERE user_id=?", (uid,), write=True)


# ------------------------------------------------------------------ telegram
def tg(method, **params):
    try:
        r = requests.post(API + method, json=params, timeout=30)
        return r.json()
    except Exception:
        return {"ok": False}


def _chunks(text, size=3900):
    text = text or ""
    if len(text) <= size:
        return [text]
    out, buf = [], ""
    for line in text.split("\n"):
        if len(buf) + len(line) + 1 > size:
            out.append(buf)
            buf = line
        else:
            buf = (buf + "\n" + line) if buf else line
    if buf:
        out.append(buf)
    return out or [""]


def send(chat_id, text, kb=None, reply_to=None, preview=False):
    parts = _chunks(text)
    res = {"ok": False}
    for i, part in enumerate(parts):
        p = {"chat_id": chat_id, "text": part,
             "disable_web_page_preview": not preview}
        if kb and i == len(parts) - 1:
            p["reply_markup"] = {"inline_keyboard": kb}
        if reply_to and i == 0:
            p["reply_to_message_id"] = reply_to
            p["allow_sending_without_reply"] = True
        res = tg("sendMessage", **p)
    return res


def edit(chat_id, msg_id, text, kb=None):
    p = {"chat_id": chat_id, "message_id": msg_id, "text": text,
         "disable_web_page_preview": True}
    if kb:
        p["reply_markup"] = {"inline_keyboard": kb}
    return tg("editMessageText", **p)


def answer_cb(cb_id, text=""):
    try:
        tg("answerCallbackQuery", callback_query_id=cb_id, text=(text or "")[:190])
    except Exception:
        pass


def send_photo(chat_id, path, caption=""):
    try:
        with open(path, "rb") as f:
            r = requests.post(API + "sendPhoto",
                              data={"chat_id": chat_id, "caption": (caption or "")[:900]},
                              files={"photo": f}, timeout=60)
        return r.json()
    except Exception:
        return {"ok": False}


def btn(text, data):
    return {"text": text, "callback_data": data}


# ------------------------------------------------------------------ keyboards
SECTIONS = [
    ("g1", "🥇 أولى ثانوي"),
    ("g2", "🥈 تانية ثانوي"),
]
SECTION_NAMES = dict(SECTIONS)

SECTION_COURSES = {
    "g1": [("🎯 كل كورسات الحساب", ""),
           ("🐍 Python", "python_short_ar"),
           ("🟨 JavaScript", "javascript_ar")],
    "g2": [("🎯 كل كورسات الحساب", ""),
           ("🐍 Python", "python_short_ar"),
           ("🟨 JavaScript", "javascript_ar")],
}


def main_menu(uid, is_admin=False):
    kb = [
        [btn("🚀 ابدأ حل كورس", "solve")],
        [btn("👤 حسابي", "me"), btn("💳 شحن رصيد", "buy")],
        [btn("ℹ️ طريقة الاستخدام", "help")],
    ]
    if is_admin:
        kb.append([btn("⚙️ لوحة التحكم", "admin")])
    return kb


def back_kb(target="home"):
    return [[btn("🔙 رجوع", target)]]


def cancel_kb():
    return [[btn("✖️ إلغاء", "cancel")]]


# ------------------------------------------------------------------ refunds
def release_code(code, uid):
    """يرجّع كود الطالب يستخدم تاني لو المحاولة فشلت."""
    q("DELETE FROM used_codes WHERE code=? AND user_id=?", (code, uid), write=True)


def refund(uid):
    add_credits(uid, COST_PER_SOLVE)


def close_job(job_id, status, result=""):
    q("UPDATE jobs SET status=?, result=? WHERE id=?",
      (status, (result or "")[:400], job_id), write=True)


def fail(uid, code, chat_id, job_id, msg, notify_admin=""):
    """فشل → رصيد يرجع + الكود يتحرر + العملية تتقفل + رسالة واضحة."""
    refund(uid)
    release_code(code, uid)
    close_job(job_id, "failed", msg)
    send(chat_id, msg)
    if notify_admin and ADMIN_ID:
        send(ADMIN_ID, notify_admin)


# ------------------------------------------------------------------ solver
# توزيع البروكسيات بالدور: لو فيه أكتر من بروكسي، كل عملية تبدأ من واحد مختلف
# عشان كذا مستخدم في نفس الوقت ما يزنقوش كلهم على نفس الخط.
_proxy_rr = {"i": 0}
_proxy_rr_lock = threading.Lock()

# عدد العمليات اللي بتشتغل في نفس الوقت (0 = بلا حد)
# القاعدة: ناس كتير بتستخدم البوت في نفس الوقت عادي، لكن كل مستخدم عنده
# عملية واحدة بس شغالة عليه (مش قافلين البوت على حد).
_active = {"n": 0}
_active_users = set()
_active_lock = threading.Lock()


def _parallel_limit():
    """سقف عام اختياري للعمليات المتزامنة. 0 = بلا حد (الافتراضي)."""
    try:
        return int(get_setting("max_parallel", "0") or 0)
    except Exception:
        return 0


def slots_free():
    """فيه مكان لعملية جديدة؟ (بلا حد = دايماً فاضي)"""
    limit = _parallel_limit()
    if limit <= 0:
        return True
    with _active_lock:
        return _active["n"] < limit


def _take_slot(uid=None):
    with _active_lock:
        _active["n"] += 1
        if uid is not None:
            _active_users.add(uid)


def _free_slot(uid=None):
    with _active_lock:
        if _active["n"] > 0:
            _active["n"] -= 1
        if uid is not None:
            _active_users.discard(uid)


def user_busy(uid):
    """المستخدم ده عنده كود بيتحل دلوقتي؟ (من الذاكرة أو من الداتابيز).

    ده اللي بيمنع نفس الحساب يبعت كودين ورا بعض، لكنه ما بيمنعش
    مستخدمين تانيين يشتغلوا في نفس الوقت.
    """
    with _active_lock:
        if uid in _active_users:
            return True
    return q("SELECT 1 FROM jobs WHERE user_id=? AND status='running' LIMIT 1",
             (uid,), one=True) is not None


def reserve(uid):
    """حجز مكان لعملية جديدة **بشكل ذرّي** (فيه قفل واحد).

    بيرجع (ok, reason):
      • "busy" → نفس الحساب عنده عملية شغالة
      • "full" → السقف العام اتملى
    الحجز بيحصل قبل خصم أي رصيد، ولو الخصم فشل بنرجّع المكان بـ _free_slot.
    """
    with _active_lock:
        if uid in _active_users:
            return False, "busy"
        row = q("SELECT 1 FROM jobs WHERE user_id=? AND status='running' LIMIT 1",
                (uid,), one=True)
        if row is not None:
            return False, "busy"
        limit = _parallel_limit()
        if limit > 0 and _active["n"] >= limit:
            return False, "full"
        _active["n"] += 1
        _active_users.add(uid)
        return True, ""


def recover_stale_jobs():
    """بعد ريستارت: أي عملية فضلت 'running' اتقطعت في النص.

    بترجّع الرصيد والكود وتقفل العملية failed — بدل ما الحساب يفضل محظور
    للأبد من user_busy.
    """
    rows = q("SELECT id,user_id,code FROM jobs WHERE status IN ('running','queued')")
    if not rows:
        return 0
    n = 0
    for r in rows:
        close_job(r["id"], "failed", "interrupted")
        if r["code"]:
            release_code(r["code"], r["user_id"])
        refund(r["user_id"])
        n += 1
    try:
        send(ADMIN_ID, "↩️ لقيت %s عملية اتقطعت وأنا كنت واقف — رجّعت الرصيد "
                       "والكود بتاع كل واحدة." % n)
    except Exception:
        pass
    return n


def _rotate(proxies):
    if len(proxies) <= 1:
        return proxies
    with _proxy_rr_lock:
        start = _proxy_rr["i"] % len(proxies)
        _proxy_rr["i"] = start + 1
    return proxies[start:] + proxies[:start]


def proxy_list():
    """كل البروكسيات المتسجلة (من الإعدادات أو متغير البيئة)."""
    return qureo.parse_proxies(get_setting("qureo_proxy", "")
                               or os.environ.get("QUREO_PROXY", ""))


def proxy_only():
    """وضع v8: الخروج على المنصة من بروكسي **دايمًا** — مفيش اتصال مباشر.

    ليه: المنصة بتحجب أي IP بره مصر. الـ IP اللي بتشوفه هو IP البروكسي
    بتاع السيرفر، وده مش علاقته ببلد المستخدم ولا بالـ VPN اللي فاتحه.
    فطالما الخروج مصري، أي حد من أي بلد بيستخدم البوت عادي.
    """
    return get_setting("proxy_only", "1") != "0"


def pick_client(uid=None):
    """يختار اتصال شغال بالمنصة. بيرجع (client, probe, used_proxy, attempts).

    • مفيش بروكسي متسجل → محاولة مباشرة (الأدمن لسه مظبطش) — غالبًا هتتحجب.
    • فيه بروكسي → بنخرج من بروكسي مصري بس، مفيش رجوع للمباشر.
      المستخدم المفضل ليه بروكسي ثابت (sticky)، ولو وقع بنلف على الباقي.
    """
    proxies = proxy_list()

    if not proxies:
        client = qureo.QureoClient(proxy=None)
        p = client.probe()
        p["proxy"] = None
        return (client if p["ok"] else None), p, None, [(None, p)]

    prefer = qureo.sticky_proxy(uid, proxies)
    pr, info, tried = qureo.pick_proxy(proxies, prefer=prefer)
    if not pr:
        return None, info, None, tried
    return qureo.QureoClient(proxy=pr), info, pr, tried


def _extract_list(payload):
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for key in ("questions", "items", "data", "results", "list", "chapters", "lessons"):
            v = payload.get(key)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
            if isinstance(v, dict):
                found = _extract_list(v)
                if found:
                    return found
    return []


def _pick(d, keys, default=None):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def solve_job(uid, course, code, password, chat_id, job_id):
    try:
        _solve_inner(uid, course, code, password, chat_id, job_id)
    except Exception:
        traceback.print_exc()
        fail(uid, code, chat_id, job_id,
             "⚠️ حصل خطأ غير متوقع وأنا بحل. رجّعتلك الرصيد والكود — جرّب تاني.",
             "🔴 خطأ في job #%s\n%s" % (job_id, traceback.format_exc()[:600]))
    finally:
        _free_slot(uid)


def _solve_inner(uid, course, code, password, chat_id, job_id):
    client, probe, used_proxy, attempts = pick_client(uid=uid)

    if client is None:
        # المستخدم عمره ما يشوف كلام تقني (بروكسي/بلد/CloudFront) — ده للأدمن بس
        probe = probe or {}
        kind = probe.get("kind")
        fail(uid, code, chat_id, job_id,
             "⏳ المنصة عليها ضغط دلوقتي ومش راضية تفتح.\n"
             "مفيش أي خصم من رصيدك، والكود بتاعك لسه صالح — جرّب تاني بعد دقيقة.",
             "🔴 مفيش خروج شغال للمنصة — kind=%s HTTP %s\n"
             "متسجل: %s بروكسي | اتجرب: %s"
             % (kind, probe.get("status"), len(proxy_list()), len(attempts)))
        return

    # 📸 دليل حقيقي إن الصفحة فتحت من السيرفر (اختياري)
    if get_setting("screenshot", "1") == "1":
        shot = os.path.join(BASE_DIR, "shot_%s_%s.jpg" % (uid, int(time.time())))
        got = qureo.grab_screenshot(qureo.BASE_URL + "/", shot, proxy=used_proxy)
        if got:
            send_photo(chat_id, got, "📸 صفحة المنصة من السيرفر")
            try:
                os.remove(got)
            except Exception:
                pass

    if not client.api.get("login"):
        fail(uid, code, chat_id, job_id,
             "🔧 المنصة اتفتحت، بس محرك الدخول لسه مش متسجل (محتاج ملف HAR من متصفح).\n"
             "رجّعتلك الرصيد والكود — مش هتخسر حاجة.",
             "🟡 المنصة وصلت، api_map فاضي. محتاج HAR.")
        return

    try:
        client.login(code, password)
    except qureo.LoginFailed:
        fail(uid, code, chat_id, job_id,
             "❌ كود الطالب أو الباسورد غلط. رجّعتلك الرصيد والكود، صحّح البيانات وجرّب.")
        return
    except qureo.ApiMissing:
        fail(uid, code, chat_id, job_id,
             "🔧 محرك الدخول مش متسجل. رجّعتلك الرصيد والكود.")
        return
    except (qureo.PlatformBlocked, qureo.NetworkError):
        fail(uid, code, chat_id, job_id,
             "⚠️ الاتصال بالمنصة اتقطع في نص الطريق. رجّعتلك الرصيد والكود.")
        return

    # --- الحل الحقيقي: من بيانات الدروس نفسها
    import solver

    last_sent = {"t": 0.0}

    def say(msg):
        # تقدّم مباشر للمستخدم (مرة كل ~3 ثواني بالكتير)
        now_t = time.time()
        if now_t - last_sent["t"] < 3 and not msg.startswith(("✅", "📘")):
            return
        last_sent["t"] = now_t
        try:
            send(chat_id, msg[:3800])
        except Exception:
            pass

    try:
        if course:
            rep = solver.solve_syllabus(client, course_id=course, say=say)
        else:
            rep = solver.solve_all_courses(client, say=say)
    except qureo.LoginFailed:
        fail(uid, code, chat_id, job_id,
             "❌ الجلسة اتقطعت وأنا بحل (المنصة رفضت الدخول). رجّعتلك الرصيد والكود.")
        return
    except (qureo.PlatformBlocked, qureo.NetworkError):
        fail(uid, code, chat_id, job_id,
             "⚠️ الاتصال بالمنصة اتقطع في نص الحل. رجّعتلك الرصيد والكود.")
        return
    except Exception as e:
        fail(uid, code, chat_id, job_id,
             "⚠️ وقفت في نص الحل (%s). رجّعتلك الرصيد والكود." % str(e)[:120],
             "🔴 solve error: %s" % str(e)[:400])
        return

    st = rep.stats

    # مفيش أي شغل اتسجل خلاص — لكن ليه؟
    if st["lectures_done"] == 0 and st["chapters_done"] == 0:
        tried = st["lectures_failed"] + st["lectures_locked"] + st["lectures_unconfirmed"]
        if tried:
            fail(uid, code, chat_id, job_id,
                 "⚠️ دخلت المنصة، بس مفيش درس اتسجل خلص فعلاً\n"
                 "(دروس مش مفتوحة: %s / واقعة: %s / مش متأكد منها: %s).\n"
                 "رجّعتلك الرصيد والكود."
                 % (st["lectures_locked"], st["lectures_failed"],
                    st["lectures_unconfirmed"]),
                 "🟡 صفر إنجاز — كورس %s" % course)
        else:
            fail(uid, code, chat_id, job_id,
                 "⚠️ دخلت المنصة، بس مفيش دروس محتاجة حل في الكورس ده "
                 "(كله مخلص قبل كده أو مش مفتوح للحساب).\n"
                 "رجّعتلك الرصيد والكود.",
                 "🟡 مفيش دروس مطلوبة — كورس %s" % course)
        return

    close_job(job_id, "done",
              "chapters=%s partial=%s lectures=%s questions=%s errors=%s"
              % (st["chapters_done"], st["chapters_partial"],
                 st["lectures_done"], st["questions"], st["errors"]))
    q("UPDATE users SET solved_count=solved_count+1, first_solve=1 WHERE id=?", (uid,), write=True)

    extra = ""
    if st["chapters_partial"]:
        extra += "➗ فصول لسه ناقصة: %s\n" % st["chapters_partial"]
    if st["test_answered"]:
        extra += "🧪 اختبارات: %s اتبعتوا / %s صح / %s غلط\n" % (
            st["test_answered"], st["test_correct"], st["test_wrong"])
    if st["test_skipped"]:
        extra += "❔ أسئلة اختبار بلا إجابة معروفة (ما اتبعتتش): %s\n" % st["test_skipped"]
    if st["lectures_locked"]:
        extra += "🔒 دروس مش مفتوحة للحساب: %s\n" % st["lectures_locked"]
    if st["errors"]:
        extra += "⚠️ أخطاء: %s\n" % st["errors"]

    txt = ("✅ خلصت!\n\n"
           "📘 الكورس: %s\n"
           "📗 فصول مكتملة: %s\n"
           "📕 دروس مسجّلة: %s\n"
           "✍️ أسئلة: %s\n"
           "⏭️ متخطّي: %s فصل / %s درس\n"
           "%s") % (
        course, st["chapters_done"], st["lectures_done"], st["questions"],
        st["chapters_skipped"], st["lectures_skipped"], extra)
    send(chat_id, txt)
    if ADMIN_ID:
        send(ADMIN_ID, "✅ job #%s خلص — %s فصل / %s درس / %s سؤال"
             % (job_id, st["chapters_done"], st["lectures_done"], st["questions"]))


def start_solve(uid, chat_id, section, course, code, password):
    if q("SELECT 1 FROM used_codes WHERE code=?", (code,), one=True):
        send(chat_id, "🚫 الكود ده اتحل قبل كده.\nكل كود طالب بيتحل مرة واحدة بس.")
        return False

    u = get_user(uid)
    if not u or u["credits"] < COST_PER_SOLVE:
        send(chat_id,
             "🔒 محاولتك المجانية في البوت خلصت.\n\n"
             "كل حساب تليجرام بياخد محاولة واحدة بس، وبعدها لازم تشحن رصيد "
             "عشان تحل كود تاني.\n"
             "💡 كل واحد تجيبه باللينك بتاعك: انت وهو بتاخدوا ٢٠ رصيد.",
             [[btn("💳 شحن رصيد", "buy")], [btn("🔙 رجوع", "home")]])
        return False

    # حجز ذرّي: نفس الحساب عملية واحدة بس + السقف العام (لو متظبط).
    # الحجز قبل أي خصم — لو اتمنع، مفيش رصيد اتلمس ولا كود اتحرق.
    ok, reason = reserve(uid)
    if not ok:
        if reason == "busy":
            send(chat_id,
                 "⏳ انت عندك كود بيتحل دلوقتي.\n"
                 "استنى لما يخلص الأول — مفيش أي خصم من رصيدك ✅")
        else:
            send(chat_id,
                 "⏳ السيرفر مشغول دلوقتي (الحد الأقصى للعمليات المتزامنة).\n"
                 "مفيش أي خصم من رصيدك — ابعت الكود تاني بعد شوية.")
        return False

    # خصم ذرّي: مستحيل يخصم مرتين أو ينزل بالسالب حتى لو ضغط مرتين ورا بعض
    if qr("UPDATE users SET credits=credits-? WHERE id=? AND credits>=?",
          (COST_PER_SOLVE, uid, COST_PER_SOLVE)) == 0:
        _free_slot(uid)
        send(chat_id,
             "🔒 محاولتك المجانية في البوت خلصت.\n\n"
             "كل حساب تليجرام بياخد محاولة واحدة بس، وبعدها لازم تشحن رصيد "
             "عشان تحل كود تاني.\n"
             "💡 كل واحد تجيبه باللينك بتاعك: انت وهو بتاخدوا ٢٠ رصيد.",
             [[btn("💳 شحن رصيد", "buy")], [btn("🔙 رجوع", "home")]])
        return False

    try:
        q("INSERT INTO used_codes(code,user_id,course,at) VALUES(?,?,?,?)",
          (code, uid, course, now()), write=True)
    except sqlite3.IntegrityError:
        # الكود اتحل في نفس اللحظة من حساب تاني — نرجّع الرصيد والمكان
        add_credits(uid, COST_PER_SOLVE)
        _free_slot(uid)
        send(chat_id, "🚫 الكود ده اتحل قبل كده.\nكل كود طالب بيتحل مرة واحدة بس.")
        return False

    job_id = q("INSERT INTO jobs(user_id,course,code,status,at) VALUES(?,?,?,'running',?)",
               (uid, course, code, now()), write=True)

    send(chat_id, "✅ تمام، بدأت.\nبدخّل على المنصة وبحل الكورس، هبعتلك الملخص أول ما أخلص.")
    t = threading.Thread(target=solve_job,
                         args=(uid, course, code, password, chat_id, job_id), daemon=True)
    t.start()
    return True


# ------------------------------------------------------------------ texts
HELP_TEXT = (
    "🤖 " + BOT_NAME + "\n"
    "بوت بيحل كورسات Qureo مكانك.\n"
    "🌍 شغال لأي حد من أي بلد — مش شرط تكون في مصر.\n\n"
    "📋 طريقة الاستخدام:\n"
    "١ - اضغط «🚀 ابدأ حل كورس»\n"
    "٢ - اختار القسم\n"
    "٣ - اختار الكورس\n"
    "٤ - اكتب كود الطالب\n"
    "٥ - اكتب الباسورد\n"
    "والباقي عليّا ✅\n\n"
    "🔒 قواعد:\n"
    "• ناس كتير بتستخدم البوت في نفس الوقت — مفيش انتظار\n"
    "• كل حساب تليجرام ليه محاولة واحدة، وبعدها لازم يشحن رصيد\n"
    "• كل كود طالب بيتحل مرة واحدة بس\n"
    "• لو المحاولة فشلت، الرصيد والكود بيرجعوا تاني\n"
    "• الباسورد مش بيتخزن عندنا"
)


def show_me(chat_id, uid, msg_id=None):
    u = get_user(uid) or ensure_user(uid)
    solves = q("SELECT COUNT(*) c FROM jobs WHERE user_id=? AND status='done'",
               (uid,), one=True)["c"]
    txt = ("╭─────────── 👤 ───────────╮\n"
           "     حسابك في " + BOT_NAME + "\n"
           "╰──────────────────────────╯\n\n"
           "🆔 رقمك: %s\n"
           "💳 رصيدك: %s\n"
           "✅ كورسات اتحلت: %s\n"
           "📅 معانا من: %s\n") % (uid, u["credits"], solves, u["joined"])
    kb = [[btn("💳 شحن رصيد", "buy")], [btn("🔙 رجوع", "home")]]
    if msg_id:
        edit(chat_id, msg_id, txt, kb)
    else:
        send(chat_id, txt, kb)


def show_buy(chat_id, uid, msg_id=None):
    num = get_setting("pay_number", DEFAULT_PAY_NUMBER)
    price = get_setting("pay_price", "10 رصيد = 50 جنيه")
    txt = ("╭─────────── 💳 ───────────╮\n"
           "        شحن رصيد\n"
           "╰──────────────────────────╯\n\n"
           "💵 السعر: %s\n"
           "📱 فودافون كاش / إنستاباي: %s\n\n"
           "الخطوات:\n"
           "١ - حوّل المبلغ على الرقم\n"
           "٢ - ابعت صورة التحويل هنا\n"
           "٣ - أول ما تتأكد، الرصيد يتحطلك أوتوماتيك ✅") % (price, num)
    kb = [[btn("📤 بعت صورة التحويل", "send_proof")], [btn("🔙 رجوع", "home")]]
    if msg_id:
        edit(chat_id, msg_id, txt, kb)
    else:
        send(chat_id, txt, kb)


def show_sections(chat_id, uid, msg_id=None):
    kb = [[btn(name, "sec:" + sid)] for sid, name in SECTIONS]
    kb.append([btn("🔙 رجوع", "home")])
    txt = "📚 اختار القسم بتاعك 👇"
    if msg_id:
        edit(chat_id, msg_id, txt, kb)
    else:
        send(chat_id, txt, kb)


def show_courses(chat_id, uid, section, msg_id=None):
    courses = SECTION_COURSES.get(section) or SECTION_COURSES["g1"]
    kb = [[btn(name, "course:%s:%s" % (section, code))] for name, code in courses]
    kb.append([btn("🔙 رجوع", "solve")])
    txt = "📘 %s\n\nاختار الكورس اللي عايز أحله 👇" % SECTION_NAMES.get(section, "القسم")
    if msg_id:
        edit(chat_id, msg_id, txt, kb)
    else:
        send(chat_id, txt, kb)


# ------------------------------------------------------------------ admin
def admin_panel(chat_id, msg_id=None):
    users = q("SELECT COUNT(*) c FROM users", one=True)["c"]
    today = time.strftime("%Y-%m-%d", time.localtime())
    newtoday = q("SELECT COUNT(*) c FROM users WHERE joined LIKE ?",
                 (today + "%",), one=True)["c"]
    jobs = q("SELECT COUNT(*) c FROM jobs", one=True)["c"]
    done = q("SELECT COUNT(*) c FROM jobs WHERE status='done'", one=True)["c"]
    running = q("SELECT COUNT(*) c FROM jobs WHERE status='running'", one=True)["c"]
    pays = q("SELECT COUNT(*) c FROM payments WHERE status='waiting'", one=True)["c"]
    credits = q("SELECT COALESCE(SUM(credits),0) s FROM users", one=True)["s"]
    banned = q("SELECT COUNT(*) c FROM users WHERE banned=1", one=True)["c"]

    proxies = proxy_list()
    health = qureo.health_snapshot(proxies)
    api_map = qureo.load_api_map()
    api_ready = sum(1 for k in qureo.API_KEYS if api_map.get(k))
    proxy_line = ("%s متسجل (🟢 %s / 🔴 %s / ❔ %s)"
                  % (len(proxies), len(health["ok"]), len(health["bad"]),
                     len(health["unknown"]))) if proxies else "مفيش ⚠️"

    txt = ("╭━━━━━━━━━━━━━━━━━━━━╮\n"
           "   ⚙️  لوحة التحكم\n"
           "   " + BOT_NAME + "\n"
           "╰━━━━━━━━━━━━━━━━━━━━╯\n\n"
           "📊 نظرة سريعة\n"
           "├ 👥 المستخدمين: %s\n"
           "├ 🆕 النهاردة: %s\n"
           "├ 🚫 محظورين: %s\n"
           "└ 💳 إجمالي الرصيد: %s\n\n"
           "🧩 عمليات الحل\n"
           "├ الكل: %s\n"
           "├ ✅ نجحت: %s\n"
           "└ 🔄 شغالة: %s\n\n"
           "💰 تحويلات مستنية: %s\n\n"
           "🌐 بروكسي: %s\n"
           "🔧 خريطة المنصة: %s/%s\n\n"
           "⚙️ الإعدادات\n"
           "├ 💵 السعر: %s\n"
           "└ 📱 رقم الدفع: %s"
           ) % (users, newtoday, banned, credits, jobs, done, running, pays,
                proxy_line, api_ready, len(qureo.API_KEYS),
                get_setting("pay_price", "—"), get_setting("pay_number", "—"))

    kb = [
        [btn("👥 المستخدمين", "adm:users:0"), btn("💰 التحويلات", "adm:pays:0")],
        [btn("🌐 بروكسي", "adm:proxy"), btn("🔌 تشخيص", "adm:probe")],
        [btn("➕ إضافة رصيد", "adm:addcredit"), btn("🔄 تصفير كود", "adm:resetcode")],
        [btn("📱 رقم الدفع", "adm:setpay"), btn("💵 السعر", "adm:setprice")],
        [btn("📢 رسالة للكل", "adm:broadcast")],
        [btn("🔙 رجوع", "home")],
    ]
    if msg_id:
        edit(chat_id, msg_id, txt, kb)
    else:
        send(chat_id, txt, kb)


def show_proxy(chat_id, msg_id):
    proxies = proxy_list()
    health = qureo.health_snapshot(proxies)
    try:
        limit = _parallel_limit()
    except Exception:
        limit = 0

    if proxies:
        lines = []
        for i, p in enumerate(proxies, 1):
            if p in health["ok"]:
                mark = "🟢"
            elif p in health["bad"]:
                mark = "🔴"
            else:
                mark = "❔"
            lines.append("%s %s" % (mark, p))
        listed = "\n".join(lines)
    else:
        listed = "مفيش — الحل مش هيشتغل غير لما تحط بروكسي مصري ⚠️"

    txt = ("🌐 بروكسي المنصة\n\n"
           "الوضع: %s\n"
           "%s\n\n"
           "الشكل: http://user:pass@host:port\n"
           "ينفع تحط أكتر من واحد (سطر جديد أو فاصلة) والبوت بيفحصهم بالتوازي "
           "وكل مستخدم بيمسك خط ثابت.\n\n"
           "ℹ️ البروكسي ده **خروج البوت** — مش شرط على المستخدم. أي حد من أي بلد "
           "(حتى لو فاتح VPN) بيستخدم البوت عادي، لأن المنصة بتشوف IP البروكسي مش IPه.\n\n"
           "⚠️ لازم يكون بروكسي مصري (بيت/موبايل) — المنصة بترفض أي بلد تانية.\n"
           "📊 فحص تلقائي كل 5 دقايق + تنبيه هنا أول ما تقع كلها أو ترجع."
           % ("🔒 بروكسي إجباري — مفيش اتصال مباشر" if proxy_only()
              else "⛔️ مباشر مسموح (وضع تشخيص — المنصة هتحجب السيرفر)",
              listed))

    kb = [[btn("✏️ تعديل البروكسي", "adm:setproxy")],
          [btn("🧪 اختبار البروكسي", "adm:probe")],
          [btn("🔁 تبديل الوضع", "adm:toggleproxy")],
          [btn("🔙 رجوع", "admin")]]
    edit(chat_id, msg_id, txt, kb)


def probe_report(chat_id, msg_id):
    edit(chat_id, msg_id, "🔌 بعمل اختبار حقيقي... ثانية")
    rep = qureo.diagnose(get_setting("qureo_proxy", "") or os.environ.get("QUREO_PROXY", ""))

    d = rep["direct"]
    if proxy_only() and rep["proxies"]:
        lines = ["🔒 الوضع: بروكسي إجباري — السيرفر المباشر متجاهل"]
    elif d["ok"]:
        lines = ["🟢 السيرفر مباشرة: متاح (HTTP %s)" % d["status"]]
    elif d["kind"] == "country_block":
        lines = ["🔴 السيرفر مباشرة: محجوب بلدي (HTTP %s) — بلد الخروج: %s"
                 % (d["status"], d.get("country"))]
    elif d["kind"] == "network":
        lines = ["🔴 السيرفر مباشرة: مفيش اتصال"]
    else:
        lines = ["🟠 السيرفر مباشرة: HTTP %s" % d["status"]]

    if not rep["proxies"]:
        lines.append("⚠️ مفيش بروكسي متسجل — أضف واحد من «تعديل البروكسي».")

    for i, p in enumerate(rep["proxies"], 1):
        if p["ok"]:
            state = "🟢 شغال"
        elif p["kind"] == "country_block":
            state = "🔴 محجوب (بلد: %s)" % p.get("country")
        else:
            state = "🔴 %s" % p["kind"]
        eg = ""
        if p["ok"] and p.get("country"):
            eg = "  ✅ مصري" if p["country"].upper() == "EG" else \
                 "  ⚠️ مش مصري — المنصة هترفضه"
        lines.append("بروكسي %s — %s%s\n  IP: %s | بلد: %s | %s"
                     % (i, state, eg, p.get("ip", "?"), p.get("country", "?"),
                        (p.get("org") or "?")[:28]))

    api_map = qureo.load_api_map()
    ready = [k for k in qureo.API_KEYS if api_map.get(k)]
    missing = [k for k in qureo.API_KEYS if not api_map.get(k)]
    lines.append("")
    lines.append("🔧 خريطة المنصة: %s/%s" % (len(ready), len(qureo.API_KEYS)))
    if missing:
        lines.append("ناقص: " + ", ".join(missing))
    lines.append("🤖 محرك الإجابات: %s" % ("AI متظبط" if answer_engine.ai_available()
                                        else "answers.json بس"))

    edit(chat_id, msg_id, "🔌 نتيجة التشخيص\n\n" + "\n".join(lines),
         [[btn("🔄 تاني", "adm:probe")], [btn("🔙 رجوع", "admin")]])


def adm_action(data, chat_id, msg_id, uid):
    parts = data.split(":")
    act = parts[1]

    if act == "users":
        page = int(parts[2]) if len(parts) > 2 else 0
        rows = q("SELECT id,name,credits,solved_count,banned FROM users "
                 "ORDER BY rowid DESC LIMIT 10 OFFSET ?", (page * 10,))
        total = q("SELECT COUNT(*) c FROM users", one=True)["c"]
        kb = []
        txt = ("╭──── 👥 المستخدمين ────╮\n"
               "   صفحة %d من %d (%d مستخدم)\n╰──────────────────╯\n\n"
               % (page + 1, max(1, (total + 9) // 10), total))
        if not rows:
            txt += "مفيش مستخدمين لسه."
        for r in rows:
            mark = "🚫" if r["banned"] else "✅"
            kb.append([btn("%s %s — %s رصيد" % (mark, r["name"] or r["id"], r["credits"]),
                           "usr:%d" % r["id"])])
            txt += "%s #%s %s — %s رصيد — %s كورس\n" % (
                mark, r["id"], r["name"] or "-", r["credits"], r["solved_count"])
        nav = []
        if page > 0:
            nav.append(btn("⬅️", "adm:users:%d" % (page - 1)))
        if (page + 1) * 10 < total:
            nav.append(btn("➡️", "adm:users:%d" % (page + 1)))
        if nav:
            kb.append(nav)
        kb.append([btn("🔙 رجوع", "admin")])
        edit(chat_id, msg_id, txt, kb)

    elif act == "pays":
        rows = q("SELECT p.id,p.user_id,p.credits,p.at,u.name FROM payments p "
                 "LEFT JOIN users u ON u.id=p.user_id "
                 "WHERE p.status='waiting' ORDER BY p.id DESC LIMIT 10")
        kb = []
        txt = "╭──── 💰 تحويلات مستنية ────╮\n\n"
        if not rows:
            txt += "مفيش تحويلات مستنية دلوقتي ✅"
        for r in rows:
            txt += "• %s (#%s) — %s رصيد — %s\n" % (
                r["name"] or r["user_id"], r["user_id"], r["credits"], r["at"])
            kb.append([btn("✅ موافقة %s" % (r["name"] or r["user_id"]),
                           "pay:ok:%d:%d" % (r["id"], r["credits"]))])
        kb.append([btn("🔙 رجوع", "admin")])
        edit(chat_id, msg_id, txt, kb)

    elif act == "proxy":
        show_proxy(chat_id, msg_id)

    elif act == "setproxy":
        set_step(uid, "adm_setproxy", {})
        edit(chat_id, msg_id,
             "ابعت البروكسي بالشكل ده:\nhttp://user:pass@1.2.3.4:8080\n\n"
             "أكتر من واحد؟ كل واحد في سطر.\nللحذف ابعت: -\n\n"
             "⚠️ لازم مصري، وإلا المنصة هتفضل ترفض.",
             cancel_kb())

    elif act == "probe":
        probe_report(chat_id, msg_id)

    elif act == "toggleproxy":
        set_setting("proxy_only", "0" if proxy_only() else "1")
        qureo.forget_health()
        show_proxy(chat_id, msg_id)

    elif act == "addcredit":
        set_step(uid, "adm_addcredit", {})
        edit(chat_id, msg_id, "اكتب: رقم_المستخدم الرصيد\nمثال: 5773406187 5", cancel_kb())

    elif act == "resetcode":
        set_step(uid, "adm_resetcode", {})
        edit(chat_id, msg_id, "ابعت كود الطالب اللي عايز تصفّره (يرجع يستخدم تاني).",
             cancel_kb())

    elif act == "setpay":
        set_step(uid, "adm_setpay", {})
        edit(chat_id, msg_id, "ابعت رقم فودافون كاش / إنستاباي اللي الفلوس تروح عليه 👇",
             cancel_kb())

    elif act == "setprice":
        set_step(uid, "adm_setprice", {})
        edit(chat_id, msg_id, "اكتب السعر بالشكل ده: 10 رصيد = 50 جنيه", cancel_kb())

    elif act == "broadcast":
        set_step(uid, "adm_broadcast", {})
        edit(chat_id, msg_id, "اكتب الرسالة اللي تبعتها لكل المستخدمين 👇", cancel_kb())


def show_admin_user(chat_id, msg_id, target):
    u = get_user(target)
    if not u:
        edit(chat_id, msg_id, "مفيش مستخدم بالرقم ده", back_kb("admin"))
        return
    used = q("SELECT code FROM used_codes WHERE user_id=? ORDER BY rowid DESC LIMIT 1",
             (target,), one=True)
    txt = ("╭──── 👤 مستخدم ────╮\n\n"
           "🆔 الرقم: %s\n"
           "📛 الاسم: %s\n"
           "🔗 اليوزر: @%s\n"
           "💳 الرصيد: %s\n"
           "✅ كورسات: %s\n"
           "🚫 محظور: %s\n"
           "🔑 آخر كود: %s\n"
           "📅 من: %s"
           ) % (u["id"], u["name"] or "-", u["username"] or "-", u["credits"],
                u["solved_count"], "نعم" if u["banned"] else "لا",
                used["code"] if used else "-", u["joined"])
    kb = [
        [btn("➖ رصيد", "usrcredit:%d:-1" % target), btn("➕ رصيد", "usrcredit:%d:1" % target)],
        [btn("🚫 حظر/فك حظر", "usrban:%d" % target)],
        [btn("🔙 رجوع", "adm:users:0")],
    ]
    edit(chat_id, msg_id, txt, kb)


def pay_action(data, chat_id, msg_id):
    parts = data.split(":")
    ok = parts[1] == "ok"
    pid = int(parts[2])
    credits = int(parts[3])
    p = q("SELECT * FROM payments WHERE id=?", (pid,), one=True)
    if not p or p["status"] != "waiting":
        edit(chat_id, msg_id, "التحويل ده اتعالج خلاص")
        return
    if ok:
        q("UPDATE payments SET status='done' WHERE id=?", (pid,), write=True)
        add_credits(p["user_id"], credits)
        send(p["user_id"], "✅ تم شحن %s رصيد لحسابك. يلا احل 🚀" % credits)
        edit(chat_id, msg_id, "✅ تقبلت التحويل واتحط الرصيد.")
    else:
        q("UPDATE payments SET status='rejected' WHERE id=?", (pid,), write=True)
        send(p["user_id"], "❌ التحويل مااتقبلش. كلّمنا لو فيه مشكلة.")
        edit(chat_id, msg_id, "❌ رفضت التحويل.")


# ------------------------------------------------------------------ callback
def on_callback(cb):
    uid = cb["from"]["id"]
    chat_id = cb["message"]["chat"]["id"]
    msg_id = cb["message"]["message_id"]
    data = cb.get("data", "")
    u = ensure_user(uid, cb["from"].get("first_name", ""), cb["from"].get("username", ""))

    # المحظور ما يقدرش يستخدم زراير الكولباك (كان يفتح البوت من غير ما يبعت رسالة)
    if u and u["banned"]:
        answer_cb(cb["id"], "🚫")
        return

    if data == "home":
        answer_cb(cb["id"])
        edit(chat_id, msg_id, HELP_TEXT, main_menu(uid, uid == ADMIN_ID))
    elif data == "solve":
        answer_cb(cb["id"])
        show_sections(chat_id, uid, msg_id)
    elif data.startswith("sec:"):
        answer_cb(cb["id"])
        show_courses(chat_id, uid, data.split(":", 1)[1], msg_id)
    elif data.startswith("course:"):
        answer_cb(cb["id"])
        parts = data.split(":")
        section = parts[1] if len(parts) > 2 else "g1"
        course = parts[-1]
        if course == "other":
            set_step(uid, "course_name", {"section": section})
            edit(chat_id, msg_id, "اكتب اسم الكورس زي ما هو مكتوب عندك 👇", cancel_kb())
        else:
            set_step(uid, "code", {"section": section, "course": course})
            edit(chat_id, msg_id,
                 "تمام 👌\nدلوقتي ابعتلي كود الطالب (اللي المنصة بيديهولك).", cancel_kb())
    elif data == "cancel":
        answer_cb(cb["id"], "اتلغى")
        clear_step(uid)
        edit(chat_id, msg_id, HELP_TEXT, main_menu(uid, uid == ADMIN_ID))
    elif data == "me":
        answer_cb(cb["id"])
        show_me(chat_id, uid, msg_id)
    elif data == "buy":
        answer_cb(cb["id"])
        show_buy(chat_id, uid, msg_id)
    elif data == "send_proof":
        answer_cb(cb["id"])
        set_step(uid, "proof", {})
        edit(chat_id, msg_id, "ابعت صورة التحويل هنا 👇", cancel_kb())
    elif data == "help":
        answer_cb(cb["id"])
        edit(chat_id, msg_id, HELP_TEXT, main_menu(uid, uid == ADMIN_ID))
    elif data == "admin" and uid == ADMIN_ID:
        answer_cb(cb["id"])
        admin_panel(chat_id, msg_id)
    elif data.startswith("adm:"):
        if uid != ADMIN_ID:
            answer_cb(cb["id"], "🔒")
            return
        answer_cb(cb["id"])
        adm_action(data, chat_id, msg_id, uid)
    elif data.startswith("pay:"):
        if uid != ADMIN_ID:
            answer_cb(cb["id"], "🔒")
            return
        answer_cb(cb["id"])
        pay_action(data, chat_id, msg_id)
    elif data.startswith("usr:"):
        if uid != ADMIN_ID:
            answer_cb(cb["id"], "🔒")
            return
        answer_cb(cb["id"])
        show_admin_user(chat_id, msg_id, int(data.split(":")[1]))
    elif data.startswith("usrcredit:") or data.startswith("usrban:"):
        if uid != ADMIN_ID:
            answer_cb(cb["id"], "🔒")
            return
        answer_cb(cb["id"])
        parts = data.split(":")
        target = int(parts[1])
        if parts[0] == "usrban":
            row = get_user(target)
            if row:
                q("UPDATE users SET banned=? WHERE id=?",
                  (0 if row["banned"] else 1, target), write=True)
        else:
            amount = int(parts[2])
            add_credits(target, amount)
            if amount > 0:
                send(target, "🎁 اتحطلك %s رصيد. يلا احل 🚀" % amount)
        show_admin_user(chat_id, msg_id, target)
    else:
        answer_cb(cb["id"])


# ------------------------------------------------------------------ messages
def handle_message(msg):
    chat_id = msg["chat"]["id"]
    uid = msg["from"]["id"]
    text = (msg.get("text") or "").strip()
    u = ensure_user(uid, msg.get("from", {}).get("first_name", ""),
                    msg.get("from", {}).get("username", ""))

    if u["banned"]:
        send(chat_id, "🚫 حسابك محظور. كلّمنا لو فيه مشكلة.")
        return

    if text.startswith("/start"):
        clear_step(uid)
        send(chat_id, "أهلاً %s 👋" % (msg["from"].get("first_name") or "بيك"),
             main_menu(uid, uid == ADMIN_ID))
        send(chat_id, HELP_TEXT)
        return
    if text == "/cancel":
        clear_step(uid)
        send(chat_id, "اتلغى ✅", main_menu(uid, uid == ADMIN_ID))
        return
    if text == "/admin" and uid == ADMIN_ID:
        admin_panel(chat_id)
        return
    if text == "/probe" and uid == ADMIN_ID:
        rep = qureo.diagnose(get_setting("qureo_proxy", "") or os.environ.get("QUREO_PROXY", ""))
        d = rep["direct"]
        lines = ["مباشر: %s (%s)" % (d["kind"], d["status"])]
        for i, p in enumerate(rep["proxies"], 1):
            lines.append("بروكسي %s: %s (%s) — %s" % (i, p["kind"], p["status"], p.get("country")))
        send(chat_id, "🔌\n" + "\n".join(lines))
        return
    if text == "/id":
        send(chat_id, "🆔 %s" % uid)
        return

    # photo = payment proof
    if msg.get("photo"):
        step, _ = get_step(uid)
        if step == "proof":
            clear_step(uid)
            pid = q("INSERT INTO payments(user_id,amount,credits,status,at) "
                    "VALUES(?,?,?,'waiting',?)", (uid, 0, 10, now()), write=True)
            kb = [[btn("✅ موافق +10 رصيد", "pay:ok:%d:10" % pid),
                   btn("❌ رفض", "pay:no:%d:10" % pid)]]
            tg("sendPhoto", chat_id=ADMIN_ID, photo=msg["photo"][-1]["file_id"],
               caption="💰 تحويل جديد\nمن: %s (#%s)\nالرصيد المطلوب: 10"
                       % (u["name"], uid),
               reply_markup={"inline_keyboard": kb})
            send(chat_id, "✅ وصلت. أول ما تتأكد، الرصيد يتحطلك.")
            return
        send(chat_id, "اختار من المنيو 👇", main_menu(uid, uid == ADMIN_ID))
        return

    step, data = get_step(uid)
    if not step:
        send(chat_id, "اختار من المنيو 👇", main_menu(uid, uid == ADMIN_ID))
        return

    # ---- admin steps
    if step == "adm_addcredit" and uid == ADMIN_ID:
        try:
            tid, amt = text.split()
            add_credits(int(tid), int(amt))
            clear_step(uid)
            send(chat_id, "✅ تم. اتبعتله إشعار.")
            send(int(tid), "🎁 اتحطلك %s رصيد. يلا احل 🚀" % amt)
        except Exception:
            send(chat_id, "الصيغة غلط. اكتب: رقم_المستخدم الرصيد")
        return
    if step == "adm_resetcode" and uid == ADMIN_ID:
        q("DELETE FROM used_codes WHERE code=?", (text,), write=True)
        clear_step(uid)
        send(chat_id, "✅ الكود %s رجع يستخدم تاني." % text)
        return
    if step == "adm_setproxy" and uid == ADMIN_ID:
        clear_step(uid)
        if text.strip() in ("-", "0", "حذف"):
            set_setting("qureo_proxy", "")
            qureo.forget_health()
            send(chat_id, "✅ اتحذف.\n⚠️ من غير بروكسي مصري البوت مش هيقدر يفتح المنصة "
                           "(السيرفر بره مصر).")
            return
        proxies = qureo.parse_proxies(text)
        if not proxies:
            send(chat_id, "شكل البروكسي مش مفهوم. مثال:\nhttp://user:pass@1.2.3.4:8080")
            return
        set_setting("qureo_proxy", "\n".join(proxies))
        qureo.forget_health()
        send(chat_id, "✅ اتسجل %s بروكسي. بفحصهم كلهم..." % len(proxies))
        snap = qureo.check_proxies(proxies, use_cache=False)
        lines = []
        alive = 0
        for i, p in enumerate(proxies, 1):
            info = snap.get(p) or {}
            if info.get("ok"):
                alive += 1
                lines.append("🟢 %s — شغال" % i)
            elif info.get("kind") == "country_block":
                lines.append("🔴 %s — شبكة شغالة بس المنصة رافضاها (مش مصري)" % i)
            else:
                lines.append("🔴 %s — مش رادّ (%s)" % (i, info.get("kind")))
        send(chat_id, "نتيجة الفحص: %s/%s شغال\n%s\n\n%s"
             % (alive, len(proxies), "\n".join(lines),
                "✅ تمام — أي مستخدم من أي بلد هيقدر يحل."
                if alive else "⚠️ مفيش بروكسي شغال — الحل هيقف ويرجّع الرصيد لحد ما يظبط."))
        return
    if step == "adm_setpay" and uid == ADMIN_ID:
        set_setting("pay_number", text)
        clear_step(uid)
        send(chat_id, "✅ رقم الدفع اتظبط.")
        return
    if step == "adm_setprice" and uid == ADMIN_ID:
        set_setting("pay_price", text)
        clear_step(uid)
        send(chat_id, "✅ السعر اتظبط.")
        return
    if step == "adm_broadcast" and uid == ADMIN_ID:
        clear_step(uid)
        rows = q("SELECT id FROM users")
        n = 0
        for r in rows:
            if send(r["id"], "📢 " + text).get("ok"):
                n += 1
            time.sleep(0.05)
        send(chat_id, "✅ اتبعتت لـ %s مستخدم." % n)
        return

    # ---- solve flow
    if step == "course_name":
        data["course"] = text
        data["section"] = data.get("section", "g1")
        set_step(uid, "code", data)
        send(chat_id, "تمام 👌 ابعتلي كود الطالب.", cancel_kb())
        return
    if step == "code":
        if not re.fullmatch(r"[A-Za-z0-9_\-.]{3,40}", text):
            send(chat_id, "الكود شكله غلط. ابعت الكود زي ما المنصة كتبته (حروف وأرقام).",
                 cancel_kb())
            return
        data["code"] = text
        set_step(uid, "password", data)
        send(chat_id, "🔑 وكلمة السر 👇\n(هحذف الرسالة أول ما أستلمها على طول)", cancel_kb())
        return
    if step == "password":
        data["password"] = text
        clear_step(uid)
        try:
            tg("deleteMessage", chat_id=chat_id, message_id=msg["message_id"])
        except Exception:
            pass
        start_solve(uid, chat_id, data.get("section", "g1"),
                    data.get("course", "javascript_ar"),
                    data.get("code", ""), text)
        return

    send(chat_id, "اختار من المنيو 👇", main_menu(uid, uid == ADMIN_ID))


# ------------------------------------------------------------------ loop
def startup_probe():
    time.sleep(4)
    try:
        proxies = proxy_list()
        if not proxies:
            send(ADMIN_ID, "🟢 البوت اشتغل.\n⚠️ مفيش بروكسي متسجل — الحل مش هيشتغل غير "
                           "لما تحط بروكسي مصري من /admin → 🌐 بروكسي.")
            return
        snap = qureo.check_proxies(proxies, use_cache=False)
        alive = [p for p, i in snap.items() if i.get("ok")]
        if alive:
            send(ADMIN_ID, "🟢 البوت اشتغل. بروكسي شغال: %s/%s ✅\n"
                           "🌍 أي مستخدم من أي بلد يقدر يحل (الخروج مصري، مش شرط عليه)."
                 % (len(alive), len(proxies)))
        else:
            send(ADMIN_ID, "🟢 البوت اشتغل.\n🔴 بس مفيش بروكسي شغال من %s متسجل.\n"
                           "المنصة مش هتفتح من غير خروج مصري — ظبطه من /admin → 🌐 بروكسي."
                 % len(proxies))
    except Exception:
        traceback.print_exc()


def proxy_monitor(interval=300):
    """مراقبة مستمرة: تنبيه أول ما تقع كل البروكسيات، وأول ما ترجع."""
    state = {"ok": None}
    while True:
        try:
            proxies = proxy_list()
            if proxies:
                snap = qureo.check_proxies(proxies, use_cache=False)
                alive = [p for p, i in snap.items() if i.get("ok")]
                now_ok = bool(alive)
                if state["ok"] is None:
                    state["ok"] = now_ok
                    if not now_ok:
                        send(ADMIN_ID, "🔴 كل البروكسيات واقعة — مفيش مستخدم هيقدر يحل دلوقتي.\n"
                                       "ظبط بروكسي مصري من /admin → 🌐 بروكسي.")
                elif now_ok != state["ok"]:
                    state["ok"] = now_ok
                    if now_ok:
                        send(ADMIN_ID, "🟢 البروكسي رجع شغال (%s/%s) — الحل رجع تمام."
                             % (len(alive), len(proxies)))
                    else:
                        send(ADMIN_ID, "🔴 كل البروكسيات وقعت دلوقتي (%s متسجل)."
                             % len(proxies))
        except Exception:
            traceback.print_exc()
        time.sleep(interval)


def run():
    init_db()
    seed_defaults()
    try:
        recover_stale_jobs()
    except Exception:
        traceback.print_exc()
    offset = 0
    me = tg("getMe")
    print("bot:", me.get("result", {}).get("username"), flush=True)
    threading.Thread(target=startup_probe, daemon=True).start()
    threading.Thread(target=proxy_monitor, daemon=True).start()
    while True:
        try:
            r = requests.get(API + "getUpdates",
                             params={"offset": offset, "timeout": 40,
                                     "allowed_updates": json.dumps(
                                         ["message", "callback_query"])},
                             timeout=60).json()
            if not r.get("ok"):
                time.sleep(3)
                continue
            for upd in r.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    if "callback_query" in upd:
                        on_callback(upd["callback_query"])
                    elif "message" in upd:
                        handle_message(upd["message"])
                except Exception:
                    traceback.print_exc()
        except Exception:
            time.sleep(3)


if __name__ == "__main__":
    run()
