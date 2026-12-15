# -*- coding: utf-8 -*-
"""
har_to_map.py — بيحوّل ملف HAR من المتصفح لخريطة API جاهزة (api_map.json).

طريقة الاستخدام:
  1) افتح المنصة في Chrome/Edge على نت مصري وسجّل دخول بحساب طالب.
  2) افتح كورس واعمل سؤال واحد على الأقل (عشان طلب الإرسال يتسجل).
  3) F12 → Network → كليك يمين → Save all as HAR with content.
  4) شغّل:
        python3 har_to_map.py capture.har
     هيكتب api_map.json جنب الكود + تقرير بالطلبات كلها.

الكود مش بيعمل أي اختراق: هو بس بيقرا اللي متصفحك سجله.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = os.path.join(HERE, "api_map.json")

# (اسم المفتاح، نبدأ بأقوى تطابق)
RULES = [
    ("login", "POST", r"(login|signin|sign-in|auth|session|token|otp)"),
    ("submit", "POST", r"(answer|submit|attempt|judge|exec|run|check|result)"),
    ("finish", "POST", r"(finish|complete|clear|close|end|done)"),
    ("questions", "GET", r"(question|task|exercise|problem|quiz)"),
    ("chapter", "GET", r"(chapter|lesson|unit|step)"),
    ("courses", "GET", r"(course|curriculum|subject)"),
]

SKIP_EXT = re.compile(r"\.(js|css|png|jpe?g|gif|svg|woff2?|ttf|ico|map|webp|mp4|m4a|mp3)(\?|$)", re.I)
STATIC_HOSTS = ("google", "gstatic", "facebook", "doubleclick", "sentry", "hotjar",
                "segment", "mixpanel", "cloudflareinsights", "googletagmanager")


def load_entries(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        har = json.load(f)
    return (har.get("log") or {}).get("entries") or []


def url_of(e):
    return ((e.get("request") or {}).get("url") or "")


def method_of(e):
    return ((e.get("request") or {}).get("method") or "GET").upper()


def mime_of(e):
    return ((e.get("response") or {}).get("content") or {}).get("mimeType") or ""


def is_api(e):
    u = url_of(e)
    if not u or SKIP_EXT.search(u):
        return False
    if any(h in u for h in STATIC_HOSTS):
        return False
    m = mime_of(e)
    return ("json" in m) or ("javascript" not in m and "html" not in m
                             and re.search(r"/(api|v\d)", u) is not None)


def clean(url):
    """يشيل الباراميترز المتغيرة من المسار، بس بيسيب الـ query."""
    return url.split("#")[0]


def score(url, path_part):
    """المسار اللي فيه الكلمة في آخر جزء بياخد نقط أعلى."""
    tail = " ".join(path_part.split("/")[-3:])
    return 3 if re.search(tail) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("har")
    ap.add_argument("-o", "--out", default=OUT_PATH)
    args = ap.parse_args()

    if not os.path.exists(args.har):
        print("مفيش ملف بالاسم ده:", args.har)
        return 1

    entries = [e for e in load_entries(args.har) if is_api(e)]
    if not entries:
        print("مفيش طلبات API في الملف. اتأكد إنك سجلت الشبكة أثناء تسجيل الدخول.")
        return 1

    host = None
    for e in entries:
        m = re.match(r"https?://([^/]+)", url_of(e))
        if m and "qureo" in m.group(1):
            host = m.group(0)
            break
    if not host:
        host = re.match(r"https?://[^/]+", url_of(entries[0])).group(0)

    result = {}
    report = []

    for e in entries:
        u = clean(url_of(e))
        meth = method_of(e)
        path = re.sub(r"^https?://[^/]+", "", u)
        report.append((meth, u))

        for key, want, pattern in RULES:
            if key in result:
                continue
            if meth != want:
                continue
            if not re.search(pattern, path, re.I):
                continue
            # لو المفتاح GET ومساره فيه معرّف متغير بعد كلمة قابلة للتطابق
            result[key] = u
            break

    # خريطة ناقصة؟ اطبع أقرب مرشحين للمفاتيح اللي مش اتلقطت
    missing = [k for k, _, _ in RULES if k not in result]

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({k: result.get(k) for k, _, _ in RULES}, f,
                  ensure_ascii=False, indent=2)

    print("=== اتلقط ===")
    for k, _, _ in RULES:
        print("  %-9s %s" % (k, result.get(k) or "—"))
    if missing:
        print("\n=== ناقص: %s ===" % ", ".join(missing))
        print("شوف القائمة دي وابعتلي اسم المسار الصح:")
    print("\n=== كل طلبات API اللي في الملف ===")
    for meth, u in report[:120]:
        print("  %-5s %s" % (meth, u))
    print("\nاتكتب:", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
