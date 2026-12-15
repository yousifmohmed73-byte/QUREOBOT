# -*- coding: utf-8 -*-
"""
test_multiuser.py — اختبارات أوفلاين لتعدد المستخدمين (v6).

قاعدة التشغيل في v6:
  • ناس كتير بتستخدم البوت في نفس الوقت عادي — مفيش «واحد في المرة».
  • كل حساب تليجرام عنده عملية واحدة بس شغالة عليه (كودين ورا بعض ممنوع).
  • كل حساب تليجرام ليه محاولة مجانية واحدة، وبعدها لازم يشحن رصيد.
  • كل كود طالب بيتحل مرة واحدة بس (حتى لو جه من حساب تاني).
  • أي محاولة اتمنعت → مفيش خصم ومفيش كود بيتحرق.

بيشتغل بـ:  python3 test_multiuser.py
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAILS = []
PASSED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  ✅ %s" % name)
    else:
        FAILS.append(name)
        print("  ❌ %s %s" % (name, detail))


def load_bot_in_temp():
    """بينسخ الملفات في مجلد مؤقت عشان الاختبار ما يلمسش داتابيز حقيقية."""
    tmp = tempfile.mkdtemp(prefix="kiro-test-")
    for f in ("bot.py", "qureo.py", "answer_engine.py"):
        shutil.copy(os.path.join(HERE, f), os.path.join(tmp, f))
    with open(os.path.join(tmp, "bot.env"), "w", encoding="utf-8") as fh:
        fh.write("BOT_TOKEN=123456:TEST-TOKEN\n")
    sys.path.insert(0, tmp)
    import bot  # noqa: E402

    bot.init_db()
    bot.seed_defaults()

    # مفيش نت في الاختبار
    bot.send = lambda *a, **k: None
    bot.send_photo = lambda *a, **k: None
    bot.tg = lambda *a, **k: {"result": []}
    # مفيش threads حقيقية
    bot.threading.Thread = lambda *a, **k: type("T", (), {"start": lambda self: None})()
    bot.solve_job = lambda *a, **k: None
    return bot, tmp


def make_user(bot, uid, credits=5):
    bot.ensure_user(uid, "u%s" % uid, "u%s" % uid)
    bot.q("UPDATE users SET credits=? WHERE id=?", (credits, uid), write=True)
    return uid


def finish_user(bot, uid):
    """بنقفل عملية المستخدم كأنها خلصت (عشان نختبر اللي بعدها)."""
    bot.q("UPDATE jobs SET status='done' WHERE user_id=? AND status='running'",
          (uid,), write=True)
    bot._free_slot(uid)


def credits_of(bot, uid):
    return bot.get_user(uid)["credits"]


def main():
    bot, tmp = load_bot_in_temp()

    print("١) توزيع البروكسيات بالدور")
    proxies = ["http://a:1@1.1.1.1:1", "http://b:2@2.2.2.2:2", "http://c:3@3.3.3.3:3"]
    starts = []
    for _ in range(3):
        order = bot._rotate(proxies)
        check("الترتيب محافظ على نفس العناصر", sorted(order) == sorted(proxies))
        starts.append(order[0])
    check("كل عملية بدأت من بروكسي مختلف", len(set(starts)) == 3, str(starts))
    check("الترتيب بيلف ويرجع زي الأول", bot._rotate(proxies)[0] == starts[0])

    print("٢) ناس كتير في نفس الوقت — كله بيبدأ (مفيش «واحد في المرة»)")
    bot.set_setting("max_parallel", "0")
    check("البوت بلا حد افتراضيًا", bot.slots_free() is True)
    u1, u2, u3 = (make_user(bot, 900001), make_user(bot, 900002), make_user(bot, 900003))
    check("مستخدم ١ بدأ", bot.start_solve(u1, 111, "sec", "c1", "CODE-U1", "pw") is True)
    check("مستخدم ٢ بدأ في نفس الوقت (مش مستني)",
          bot.start_solve(u2, 222, "sec", "c2", "CODE-U2", "pw") is True)
    check("مستخدم ٣ بدأ في نفس الوقت (مش مستني)",
          bot.start_solve(u3, 333, "sec", "c3", "CODE-U3", "pw") is True)
    for u in (u1, u2, u3):
        check("رصيد %s اتخصم مرة واحدة بس" % u, credits_of(bot, u) == 4,
              credits_of(bot, u))
        n = bot.q("SELECT COUNT(*) c FROM jobs WHERE user_id=? AND status='running'",
                  (u,), one=True)["c"]
        check("عملية شغالة واحدة لـ %s" % u, n == 1, n)

    print("٣) نفس الحساب ما يبعتش كودين ورا بعض")
    check("محاولة تانية لنفس المستخدم اتمنعت",
          bot.start_solve(u1, 111, "sec", "c1", "CODE-U1B", "pw") is False)
    check("الرصيد ما اتخصمش تاني", credits_of(bot, u1) == 4, credits_of(bot, u1))
    check("الكود التاني ما اتحرقش",
          bot.q("SELECT 1 FROM used_codes WHERE code=?", ("CODE-U1B",), one=True) is None)
    check("مفيش عملية زيادة اتعملت",
          bot.q("SELECT COUNT(*) c FROM jobs WHERE user_id=?", (u1,), one=True)["c"] == 1)
    finish_user(bot, u1)
    check("بعد ما الأول خلص → يقدر يبعت تاني",
          bot.start_solve(u1, 111, "sec", "c1", "CODE-U1B", "pw") is True)

    print("٤) محاولة مجانية واحدة لكل حساب تليجرام — بعدها لازم شحن")
    u4 = make_user(bot, 900004, credits=bot.FREE_CREDITS)
    check("الحساب الجديد رصيده = تكلفة الحل",
          credits_of(bot, u4) == bot.COST_PER_SOLVE, credits_of(bot, u4))
    check("أول حل للمستخدم بدأ", bot.start_solve(u4, 444, "sec", "c4", "CODE-U4", "pw") is True)
    check("الرصيد فضل صفر بعد المحاولة المجانية", credits_of(bot, u4) == 0,
          credits_of(bot, u4))
    finish_user(bot, u4)
    check("محاولة تانية بدون شحن اتمنعت",
          bot.start_solve(u4, 444, "sec", "c4", "CODE-U4B", "pw") is False)
    check("الكود ما اتحرقش وهو ممنوع",
          bot.q("SELECT 1 FROM used_codes WHERE code=?", ("CODE-U4B",), one=True) is None)
    check("مفيش خصم بالسالب", credits_of(bot, u4) == 0, credits_of(bot, u4))
    bot.add_credits(u4, bot.COST_PER_SOLVE)
    check("بعد الشحن → الحل بدأ",
          bot.start_solve(u4, 444, "sec", "c4", "CODE-U4B", "pw") is True)
    check("اتخصم من الشحن", credits_of(bot, u4) == 0, credits_of(bot, u4))

    print("٥) كود الطالب بيتحل مرة واحدة بس (حتى من حساب تاني)")
    u5 = make_user(bot, 900005, credits=5)
    check("كود مستخدم بالفعل اتمنع",
          bot.start_solve(u5, 555, "sec", "c5", "CODE-U4", "pw") is False)
    check("رصيد الحساب التاني ما اتلمسش", credits_of(bot, u5) == 5, credits_of(bot, u5))
    check("مفيش عملية اتعملت للحساب التاني",
          bot.q("SELECT 1 FROM jobs WHERE user_id=?", (u5,), one=True) is None)

    print("٦) سقف العمليات المتزامنة اختياري (لو الأدمن ظبطه)")
    bot._active["n"] = 0
    bot._active_users.clear()
    bot.set_setting("max_parallel", "1")
    a, b = make_user(bot, 900006, 5), make_user(bot, 900007, 5)
    check("أول واحد بدأ", bot.start_solve(a, 666, "sec", "c6", "CODE-A1", "pw") is True)
    check("تاني واحد اتمنع لأن السقف ١",
          bot.start_solve(b, 777, "sec", "c7", "CODE-B1", "pw") is False)
    check("رصيد الممنوع ما اتخصمش", credits_of(bot, b) == 5, credits_of(bot, b))
    check("كود الممنوع ما اتحرقش",
          bot.q("SELECT 1 FROM used_codes WHERE code=?", ("CODE-B1",), one=True) is None)
    finish_user(bot, a)
    check("بعد ما الأول خلص → التاني بدأ",
          bot.start_solve(b, 777, "sec", "c7", "CODE-B1", "pw") is True)

    print("٧) استرجاع العمليات اللي اتقطعت بعد ريستارت")
    # نقفل أي عمليات قديمة من الاختبارات اللي فاتت عشان العدد يبقى معروف
    bot.q("UPDATE jobs SET status='done' WHERE status='running'", write=True)
    bot._active_users.clear()
    bot._active["n"] = 0
    u7 = make_user(bot, 900008, 5)
    check("بدء عملية عادية",
          bot.start_solve(u7, 7777, "sec", "c8", "CODE-STALE", "pw") is True)
    check("الرصيد اتخصم", credits_of(bot, u7) == 4, credits_of(bot, u7))
    # نحاكي إن السيرفر قام من جديد: الذاكرة فاضية والـ job لسه running
    bot._active_users.clear()
    bot._active["n"] = 0
    n = bot.recover_stale_jobs()
    check("عملية واحدة اتسترجعت", n == 1, n)
    check("الرصيد رجع", credits_of(bot, u7) == 5, credits_of(bot, u7))
    check("الكود اتحرر",
          bot.q("SELECT 1 FROM used_codes WHERE code=?", ("CODE-STALE",),
                one=True) is None)
    check("العملية اتقفلت failed",
          bot.q("SELECT status FROM jobs WHERE user_id=?", (u7,),
                one=True)["status"] == "failed")
    check("الحساب يقدر يبدأ تاني",
          bot.start_solve(u7, 7777, "sec", "c8", "CODE-STALE", "pw") is True)

    print("٨) المحظور ما يستخدمش البوت + /start بينضّف الخطوة")
    u8 = make_user(bot, 900009, 5)
    bot.q("UPDATE users SET banned=1 WHERE id=?", (u8,), write=True)
    bot.set_step(u8, "code", {})
    seen = []
    old_tg = bot.tg
    bot.tg = lambda method, **kw: (seen.append((method, kw)),
                                   {"result": []})[1]
    try:
        bot.on_callback({"id": "cb1",
                         "from": {"id": u8, "first_name": "u8", "username": "u8"},
                         "message": {"chat": {"id": u8}, "message_id": 1},
                         "data": "solve"})
    finally:
        bot.tg = old_tg
    blocked = any(m == "answerCallbackQuery" and kw.get("text") == "🚫"
                  for m, kw in seen)
    check("الكولباك اترد عليه بالرفض", blocked, seen)

    u9 = make_user(bot, 900010, 5)
    bot.set_step(u9, "password", {})
    bot.handle_message({"chat": {"id": u9},
                        "from": {"id": u9, "first_name": "u9", "username": "u9"},
                        "text": "/start", "message_id": 5})
    check("الخطوة اتمسحت بعد /start", bot.get_step(u9)[0] is None,
          bot.get_step(u9))

    print("٩) أي حد من أي بلد — الخروج من بروكسي مصري دايمًا (v8)")
    q_ = bot.qureo
    pool = ["http://u1:p1@1.1.1.1:1111", "http://u2:p2@2.2.2.2:2222",
            "http://u3:p3@3.3.3.3:3333"]

    check("الوضع الافتراضي: بروكسي إجباري", bot.proxy_only() is True,
          bot.get_setting("proxy_only", ""))

    check("نفس المستخدم → نفس البروكسي دايماً",
          q_.sticky_proxy(555, pool) == q_.sticky_proxy(555, pool))
    spread = {q_.sticky_proxy(x, pool) for x in range(100, 400)}
    check("التوزيع بيغطي كل خطوط البروكسي", len(spread) == len(pool), spread)

    calls = []

    class FakeQureo:
        """عميل مزيّف: أي بروكسي فيه كلمة dead يبقى واقع."""

        def __init__(self, proxy=None, timeout=30, api_map=None):
            self.proxy = proxy

        def probe(self):
            calls.append(self.proxy)
            ok = self.proxy is not None and "dead" not in self.proxy
            return {"ok": ok, "status": 200 if ok else 403,
                    "kind": "ok" if ok else "country_block", "detail": ""}

    real_client = q_.QureoClient
    real_fail = bot.fail
    q_.QureoClient = FakeQureo
    q_.forget_health()
    try:
        pr, info, _ = q_.pick_proxy(pool, prefer=pool[1])
        check("بيختار البروكسي المفضل لو شغال", pr == pool[1], pr)

        dead_first = ["http://dead:1@9.9.9.9:9", pool[2]]
        q_.forget_health()
        pr2, _, _ = q_.pick_proxy(dead_first, prefer=dead_first[0])
        check("المفضل واقع → بيلف على اللي بعده", pr2 == dead_first[1], pr2)

        q_.forget_health()
        check("كلهم واقعين → مفيش اتصال",
              q_.pick_proxy(["http://dead:1@9.9.9.9:9"])[0] is None)

        q_.forget_health()
        before = len(calls)
        q_.probe_proxy(pool[0])
        q_.probe_proxy(pool[0])
        check("فحص البروكسي بيتكاش (مش كل عملية تدفع الشبكة)",
              len(calls) - before == 1, len(calls) - before)

        bot.set_setting("qureo_proxy", "\n".join(pool))
        q_.forget_health()
        client, info, used, tried = bot.pick_client(uid=123)
        check("pick_client بيخرج من بروكسي (مفيش اتصال مباشر)", used in pool, used)
        check("كل المحاولات كانت ببروكسي", all(p for p, _ in tried), tried)

        bot.set_setting("qureo_proxy", "http://dead:1@9.9.9.9:9")
        q_.forget_health()
        client2, _, used2, _ = bot.pick_client(uid=123)
        check("كل البروكسيات واقعة → مفيش رجوع للمباشر",
              client2 is None and used2 is None, used2)

        # رسالة المستخدم ما فيهاش أي كلام تقني
        msgs = []
        bot.fail = lambda *a, **k: msgs.append(a[4] if len(a) > 4 else "")
        try:
            bot._solve_inner(900099, "c", "CODE-X", "pw", 900099, 999)
        finally:
            bot.fail = real_fail
        low = msgs[-1] if msgs else ""
        check("رسالة المستخدم بسيطة (مفيش بروكسي/بلد/مصر)",
              bool(low) and "بروكسي" not in low and "مصر" not in low, low)
    finally:
        q_.QureoClient = real_client
        bot.fail = real_fail
        q_.forget_health()
        bot.set_setting("qureo_proxy", "")

    print()
    print("نجح %s / %s" % (len(PASSED), len(PASSED) + len(FAILS)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
