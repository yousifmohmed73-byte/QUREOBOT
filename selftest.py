# -*- coding: utf-8 -*-
"""
selftest.py — اختبارات أوفلاين (من غير نت ولا منصة) للتأكد من إصلاحات v4.

بيشتغل بـ:  python3 selftest.py
كل الاختبارات لازم تعدي. أي فشل معناه إن البج رجع تاني.
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import answer_engine
import qureo
import solver

FAILS = []
PASSED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print("  ✅ %s" % name)
    else:
        FAILS.append(name)
        print("  ❌ %s %s" % (name, detail))


class R:
    """رد HTTP مزيّف."""

    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = {} if body is None else body

    def json(self):
        return self._body

    @property
    def text(self):
        return json.dumps(self._body, ensure_ascii=False)


class FakeClient:
    def __init__(self, lectures, test_questions=None, behavior=None):
        self.lectures_meta = lectures
        self.test_questions = test_questions or []
        self.behavior = behavior or {}
        self.progress = {str(l["id"]): None for l in lectures}
        self.calls = []
        self.test_started = False
        self.chapter_done_at = None

    # ---- قراءات
    def chapter(self, cid):
        return {"lectures": self.lectures_meta}

    def lectures(self, cid):
        return [{"lecture_id": int(lid), "completed_at": at}
                for lid, at in self.progress.items()]

    def lecture(self, lid):
        b = self.behavior.get("lecture_" + str(lid))
        if b == "notfound":
            raise qureo.NotFound("lecture %s" % lid)
        return {"lecture": {"id": lid, "title": "درس %s" % lid}, "talks": []}

    def start_lecture(self, lid):
        self.calls.append(("start_lecture", lid))
        return R(200)

    def complete_lecture(self, lid):
        self.calls.append(("complete_lecture", lid))
        b = self.behavior.get("complete_" + str(lid))
        if b == "notfound":
            raise qureo.NotFound("lecture %s" % lid)
        if b == "error":
            return R(500, {"error": "boom"})
        if b == "blocked":
            raise qureo.ApiError("complete", 400,
                                 json.dumps({"last_lecture_not_completed": [1]}))
        if b == "unconfirmed":
            return R(200, {})          # 2xx بس مش مسجل
        self.progress[str(lid)] = "2026-12-15T00:00:00Z"
        return R(200, {"ok": True})

    # ---- اختبار الفصل
    def test_status(self, cid):
        if self.behavior.get("test") == "notfound":
            raise qureo.NotFound("test %s" % cid)
        return {"questions": self.test_questions if self.test_started else []}

    def start_test(self, cid):
        self.calls.append(("start_test", cid))
        if self.behavior.get("start_test") == "blocked":
            return R(400, {"last_lecture_not_completed": {"id": 1}})
        self.test_started = True
        return R(200, {})

    def answer_choice(self, qid, cid, review=False):
        self.calls.append(("answer_choice", qid, cid))
        mode = self.behavior.get("choice", "ok")
        if mode == "500":
            raise qureo.ApiError("answer/choice", 500, "{}")
        if mode == "already":
            raise qureo.ApiError("answer/choice", 400,
                                 json.dumps({"already_answered": True}))
        if mode == "wrong":
            return {"complete": {"result": {
                "choiceResults": [{"questionId": qid, "correct": False}]}}}
        if mode == "silent":
            return {}
        return {"complete": {"result": {
            "choiceResults": [{"questionId": qid, "correct": True}]}}}

    def answer_description(self, qid, code, review=False):
        self.calls.append(("answer_description", qid))
        mode = self.behavior.get("description", "ok")
        if mode == "500":
            raise qureo.ApiError("answer/description", 500, "{}")
        if mode == "silent":
            return {}
        return {"complete": {"result": {
            "descriptionResults": [{"questionId": qid, "correct": True}]}}}

    def test_result(self, cid):
        raise qureo.NotFound("no result")

    # ---- كورس/فصول (مش مستخدمة في الاختبارات دي)
    def courses(self):
        return {"courses": [{"id": 1, "name": "كورس"}]}

    def course(self, cid):
        return {"basic_section": {"id": 9}}

    def section(self, sid):
        return {"chapters": []}

    def chapters(self, sid):
        return [{"chapter_id": 77, "completed_at": self.chapter_done_at}]


def lec(i):
    return {"id": i, "seq": i}


# ===================================================================
def t1_no_guess():
    print("\n[1] سؤال اختيار من غير إجابة معروفة → مفيش أي إرسال")
    q = {"id": 501, "type": "choice", "text": "إيه الناتج؟",
         "choices": [{"id": 1, "content": "A"}, {"id": 2, "content": "B"}]}
    c = FakeClient([lec(1)], test_questions=[q])
    rep = solver.Reporter(verbose=False)
    # بنقفل محرك الإجابات عشان نتأكد إن الصمت هو التصرف الافتراضي
    old = answer_engine.answer
    answer_engine.answer = lambda *a, **k: None
    try:
        res = solver.solve_test(c, 77, rep, delay=0)
    finally:
        answer_engine.answer = old
    sends = [x for x in c.calls if x[0].startswith("answer")]
    check("مفيش أي إجابة اتبعتت", sends == [], sends)
    check("اتسجل متخطّي", res["skipped"] == 1 and res["answered"] == 0, res)
    check("مش محسوب صح", res["correct"] == 0, res)


def t2_single_attempt_wrong():
    print("\n[2] إجابة معروفة بس طلعت غلط → محاولة واحدة بس، مفيش إعادة")
    q = {"id": 502, "type": "choice", "text": "سؤال",
         "choices": [{"id": 11, "content": "A", "correct": True},
                     {"id": 12, "content": "B"}]}
    c = FakeClient([lec(1)], test_questions=[q], behavior={"choice": "wrong"})
    rep = solver.Reporter(verbose=False)
    res = solver.solve_test(c, 77, rep, delay=0)
    sends = [x for x in c.calls if x[0] == "answer_choice"]
    check("محاولة واحدة بس", len(sends) == 1, sends)
    check("استخدم الاختيار الصح المعلّم", sends and sends[0][2] == 11, sends)
    check("اتسجل غلط", res["wrong"] == 1 and res["correct"] == 0, res)


def t3_silent_response():
    print("\n[3] رد من غير حكم واضح → مش متأكد، مش صح")
    q = {"id": 503, "type": "choice", "text": "سؤال",
         "choices": [{"id": 21, "content": "A", "correct": True}]}
    c = FakeClient([lec(1)], test_questions=[q], behavior={"choice": "silent"})
    rep = solver.Reporter(verbose=False)
    res = solver.solve_test(c, 77, rep, delay=0)
    check("مش محسوب صح", res["correct"] == 0, res)
    check("متسجل مش متأكد", res["unconfirmed"] == 1, res)


def t4_description_rejected():
    print("\n[4] إجابة كود والسيرفر رفضها → مش محسوبة")
    q = {"id": 504, "type": "description", "text": "اكتب كود",
         "descriptions": [{"model_answer": "print(1)", "lang": "python"}]}
    c = FakeClient([lec(1)], test_questions=[q], behavior={"description": "500"})
    rep = solver.Reporter(verbose=False)
    res = solver.solve_test(c, 77, rep, delay=0)
    check("مش محسوبة كإجابة", res["answered"] == 0, res)
    check("مش محسوبة صح", res["correct"] == 0, res)
    check("الفصل مش اتحسب خلص", rep.stats["chapters_done"] == 0, rep.stats)


def t5_chapter_partial():
    print("\n[5] درس وقع في النص → الفصل مش بيتحسب خلص")
    c = FakeClient([lec(1), lec(2), lec(3)],
                   behavior={"complete_2": "error"})
    rep = solver.Reporter(verbose=False)
    ch = {"id": 77, "name": "فصل"}
    state = solver.solve_chapter(c, ch, rep, delay=0)
    check("حالة الفصل ناقص", state == solver.C_PARTIAL, state)
    check("دروس تمام = 2", rep.stats["lectures_done"] == 2, rep.stats)
    check("درس وقع متسجل", rep.stats["lectures_failed"] == 1, rep.stats)


def t6_stop_on_locked():
    print("\n[6] درس مش مفتوح (404) → وقف باقي الفصل بدل ما يكمل")
    c = FakeClient([lec(1), lec(2), lec(3)],
                   behavior={"lecture_2": "notfound"})
    rep = solver.Reporter(verbose=False)
    state = solver.solve_chapter(c, {"id": 77, "name": "فصل"}, rep, delay=0)
    done = [x for x in c.calls if x[0] == "complete_lecture"]
    hit3 = [x for x in c.calls if 3 in x[1:]]
    check("مكملش الدرس التالت", hit3 == [], hit3)
    check("وقف عند الدرس المكسور", len(done) == 1, done)
    check("الفصل مش مكتمل", state in (solver.C_PARTIAL, solver.C_FAILED), state)


def t7_unconfirmed():
    print("\n[7] رد 2xx بس المنصة ما سجلتش الدرس → مش تمام")
    c = FakeClient([lec(1)], behavior={"complete_1": "unconfirmed"})
    rep = solver.Reporter(verbose=False)
    state = solver.solve_chapter(c, {"id": 77, "name": "فصل"}, rep, delay=0)
    check("مش محسوب مسجل", rep.stats["lectures_done"] == 0, rep.stats)
    check("متسجل مش متأكد", rep.stats["lectures_unconfirmed"] == 1, rep.stats)
    check("الفصل مش خلص", state != solver.C_DONE, state)


def t8_done_requires_test():
    print("\n[8] الدروس كلها تمام بس الاختبار فيه سؤال مجهول → مش خلص")
    q = {"id": 505, "type": "choice", "text": "سؤال",
         "choices": [{"id": 31, "content": "A"}]}
    c = FakeClient([lec(1), lec(2)], test_questions=[q])
    rep = solver.Reporter(verbose=False)
    old = answer_engine.answer
    answer_engine.answer = lambda *a, **k: None
    try:
        state = solver.solve_chapter(c, {"id": 77, "name": "فصل"}, rep, delay=0)
    finally:
        answer_engine.answer = old
    check("حالة = دروس بس", state == solver.C_LECTURES, state)


def t9_done_when_all_correct():
    print("\n[9] دروس + اختبار كله صح → الفصل خلص فعلاً")
    q = {"id": 506, "type": "choice", "text": "سؤال",
         "choices": [{"id": 41, "content": "A", "correct": True}]}
    c = FakeClient([lec(1)], test_questions=[q])
    rep = solver.Reporter(verbose=False)
    state = solver.solve_chapter(c, {"id": 77, "name": "فصل"}, rep, delay=0)
    check("الفصل خلص", state == solver.C_DONE, state)


def t10_chapter_is_done():
    print("\n[10] تحديد الفصل المخلص: مش completed_at لوحده")
    c = FakeClient([lec(1), lec(2)])
    c.progress["1"] = "2026-12-15T00:00:00Z"
    c.progress["2"] = "2026-12-15T00:00:00Z"
    check("كل الدروس تمام = خلص", solver.chapter_is_done(c, {"id": 77}) is True)
    c2 = FakeClient([lec(1), lec(2)])
    c2.progress["1"] = "2026-12-15T00:00:00Z"
    check("درس ناقص = مش خلص", solver.chapter_is_done(c2, {"id": 77}) is False)
    c3 = FakeClient([lec(1)])
    check("completed_at = خلص", solver.chapter_is_done(
        c3, {"id": 77, "completed_at": "2026-12-14"}) is True)


def t11_env_file():
    print("\n[11] answer_engine يقرا bot.env من غير export")
    tmp = tempfile.mkdtemp(prefix="zaka-env-")
    try:
        shutil.copy(os.path.join(HERE, "answer_engine.py"),
                    os.path.join(tmp, "answer_engine.py"))
        with open(os.path.join(tmp, "bot.env"), "w", encoding="utf-8") as f:
            f.write("BOT_TOKEN=x\nAI_BASE_URL=https://api.example.com/v1\n"
                    "AI_KEY=sk-test\nAI_MODEL=gpt-4o-mini\n")
        for k in ("AI_BASE_URL", "AI_KEY", "AI_MODEL"):
            os.environ.pop(k, None)
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "ae_tmp", os.path.join(tmp, "answer_engine.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        check("قرى المفاتيح من الملف", mod.ai_available() is True,
              mod.status())
        # تعديل الملف والسيرفر شغّال
        with open(os.path.join(tmp, "bot.env"), "w", encoding="utf-8") as f:
            f.write("AI_BASE_URL=https://api.example.com/v1\n"
                    "AI_KEY=sk-test2\nAI_MODEL=other-model\n")
        os.environ["AI_MODEL"] = ""
        mod.AI_KEY = ""
        mod._env_state["stamp"] = None
        mod._maybe_reload()
        check("بيعيد القراءة بعد التعديل", mod.AI_MODEL == "other-model",
              mod.AI_MODEL)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class CourseClient:
    """عميل مزيّف لكورس كامل (فصلين) — من غير نت."""

    def __init__(self):
        self.lectures_map = {"11": [1, 2], "22": [3, 4]}
        self.progress = {"1": None, "2": None, "3": None, "4": None}
        self.chapters_meta = [
            {"id": 11, "name": "فصل سليم", "seq": 1},
            {"id": 22, "name": "فصل فيه درس واقع", "seq": 2},
        ]
        self.calls = []

    # ---- كورس / أقسام / فصول
    def courses(self):
        return {"courses": [{"id": 1, "name": "كورس"}]}

    def course(self, cid):
        return {"basic_section": {"id": 9}}

    def section(self, sid):
        return {"chapters": self.chapters_meta}

    def chapters(self, sid):
        rows = []
        for ch in self.chapters_meta:
            ids = self.lectures_map[str(ch["id"])]
            all_done = all(self.progress[str(i)] for i in ids)
            rows.append({"chapter_id": ch["id"],
                         "completed_at": "2026-12-15T00:00:00Z" if all_done else None})
        return rows

    # ---- دروس
    def chapter(self, cid):
        return {"lectures": [{"id": i, "seq": i}
                             for i in self.lectures_map[str(cid)]]}

    def lectures(self, cid):
        return [{"lecture_id": i, "completed_at": self.progress[str(i)]}
                for i in self.lectures_map[str(cid)]]

    def lecture(self, lid):
        return {"lecture": {"id": lid, "title": "درس %s" % lid}, "talks": []}

    def start_lecture(self, lid):
        self.calls.append(("start_lecture", lid))
        return R(200)

    def complete_lecture(self, lid):
        self.calls.append(("complete_lecture", lid))
        if str(lid) == "3":                 # الدرس الواقع
            return R(500, {"error": "boom"})
        self.progress[str(lid)] = "2026-12-15T00:00:00Z"
        return R(200, {"ok": True})

    # ---- اختبار الفصل (مفيش اختبار في الكورس التجريبي)
    def test_status(self, cid):
        raise qureo.NotFound("test %s" % cid)

    def start_test(self, cid):
        self.calls.append(("start_test", cid))
        return R(200, {})

    def test_result(self, cid):
        raise qureo.NotFound("no result")


def t12_solve_syllabus_counts():
    print("\n[12] solve_syllabus: الفصل الناقص ما بيزيدش chapters_done")
    c = CourseClient()
    rep = solver.solve_syllabus(c, course_id=1, delay=0, skip_finished=False)
    st = rep.stats
    check("فصل واحد بس اتحسب خلص", st["chapters_done"] == 1, st)
    check("الفصل الناقص متسجل ناقص", st["chapters_partial"] == 1, st)
    check("الدرس الواقع متسجل",
          st["lectures_failed"] == 1 and st["lectures_done"] == 3, st)
    check("مفيش إعادة محاولة للدرس الواقع",
          len([x for x in c.calls if x[0] == "complete_lecture" and x[1] == 3]) == 1,
          c.calls)
    check("المنصة بتقول 1 فصل مخلص", rep.really_done == 1, rep.really_done)


def t13_remember_answers():
    print("\n[13] محرك الإجابات: حفظ الإجابة الصح + قراءتها فوراً")
    tmp = tempfile.mkdtemp(prefix="zaka-ans-")
    old_path = answer_engine.ANSWERS_PATH
    answer_engine.ANSWERS_PATH = os.path.join(tmp, "answers.json")
    try:
        ok = answer_engine.remember("إيه ناتج 2 + 2؟", "4")
        check("اتحفظت", ok is True, ok)
        check("اترجعت فورًا", answer_engine.local_answer("إيه ناتج 2 + 2؟") == "4",
              answer_engine.local_answer("إيه ناتج 2 + 2؟"))
        check("مفيش إجابة لسؤال تاني", answer_engine.local_answer("سؤال مختلف") is None)
        check("سؤال فاضي مرفوض", answer_engine.remember("", "4") is False)
    finally:
        answer_engine.ANSWERS_PATH = old_path
        shutil.rmtree(tmp, ignore_errors=True)


def t14_test_remembers_verified_answer():
    print("\n[14] إجابة من المحرك + المنصة أكدتها → تتحفظ (والغلط ما يتخزنش)")
    tmp = tempfile.mkdtemp(prefix="zaka-ans2-")
    old_path = answer_engine.ANSWERS_PATH
    old_ans = answer_engine.answer
    answer_engine.ANSWERS_PATH = os.path.join(tmp, "answers.json")
    answer_engine.answer = lambda *a, **k: "B"
    try:
        q = {"id": 601, "type": "choice", "text": "سؤال بيتعلم",
             "choices": [{"id": 1, "content": "A"}, {"id": 2, "content": "B"}]}
        c = FakeClient([lec(1)], test_questions=[q])
        rep = solver.Reporter(verbose=False)
        res = solver.solve_test(c, 77, rep, delay=0)
        check("الإجابة اتبعتت واتقبلت", res["correct"] == 1, res)
        check("الإجابة اتحفظت للمرة الجاية",
              answer_engine.local_answer("سؤال بيتعلم") == "B",
              answer_engine.local_answer("سؤال بيتعلم"))

        q2 = {"id": 602, "type": "choice", "text": "سؤال غلط",
              "choices": [{"id": 3, "content": "A"}, {"id": 4, "content": "B"}]}
        c2 = FakeClient([lec(1)], test_questions=[q2],
                        behavior={"choice": "wrong"})
        rep2 = solver.Reporter(verbose=False)
        solver.solve_test(c2, 77, rep2, delay=0)
        check("الإجابة الغلط ما اتحفظتش",
              answer_engine.local_answer("سؤال غلط") is None,
              answer_engine.local_answer("سؤال غلط"))
    finally:
        answer_engine.ANSWERS_PATH = old_path
        answer_engine.answer = old_ans
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("=" * 60)
    print("اختبارات v4 — من غير نت")
    print("=" * 60)
    t1_no_guess()
    t2_single_attempt_wrong()
    t3_silent_response()
    t4_description_rejected()
    t5_chapter_partial()
    t6_stop_on_locked()
    t7_unconfirmed()
    t8_done_requires_test()
    t9_done_when_all_correct()
    t10_chapter_is_done()
    t11_env_file()
    t12_solve_syllabus_counts()
    t13_remember_answers()
    t14_test_remembers_verified_answer()
    print("\n" + "=" * 60)
    print("نجح: %s / %s" % (len(PASSED), len(PASSED) + len(FAILS)))
    if FAILS:
        print("فشل:")
        for f in FAILS:
            print("  - %s" % f)
        return 1
    print("كله تمام ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
