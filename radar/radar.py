#!/usr/bin/env python3
"""رادار الآب ستور - الجاروشة ستور.

كل تشغيلة:
  1. يسحب قوائم أعلى التطبيقات في الآب ستور السعودي ويضيف كل تطبيق يظهر فيها لقائمة المراقبة.
  2. يرصد التطبيقات اللي قفزت فجأة لأعلى المراتب (ترند).
  3. يتأكد من كل تطبيق مراقَب هل لسا موجود بالآب ستور السعودي؛ إذا اختفى يومين ورا بعض = انحذف.
  4. يرسل إشعار للجوال عبر ntfy إذا صار شي، ويحدّث state.json و report.md.
بدون مكتبات خارجية.
"""
import datetime as dt
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
STATE_PATH = os.path.join(HERE, "state.json")
REPORT_PATH = os.path.join(HERE, "report.md")
UA = {"User-Agent": "ljstore-radar/1.0"}
CHART_NAMES = {"top-free": "المجانية", "top-paid": "المدفوعة"}


def get_json(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # network hiccup: retry
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def fetch_chart(country, chart, size):
    url = f"https://rss.marketingtools.apple.com/api/v2/{country}/apps/{chart}/{size}/apps.json"
    res = get_json(url)["feed"]["results"]
    return [{"id": a["id"], "name": a["name"], "rank": i + 1, "url": a.get("url", "")}
            for i, a in enumerate(res)]


def lookup(ids, country):
    """يرجع {id: name} للتطبيقات الموجودة فعلاً في متجر الدولة."""
    found = {}
    ids = list(ids)
    for i in range(0, len(ids), 150):
        batch = ids[i:i + 150]
        data = get_json(f"https://itunes.apple.com/lookup?id={','.join(batch)}&country={country}&entity=software")
        for r in data.get("results", []):
            if r.get("kind") == "software" or r.get("wrapperType") == "software":
                found[str(r["trackId"])] = r.get("trackName", "")
        time.sleep(1)
    return found


def notify(title, message, tags="iphone", click=None):
    if not CONFIG.get("notifications", True):  # الإشعارات موقفة من config.json
        return False
    topic = os.environ.get("NTFY_TOPIC") or CONFIG["ntfy_topic"]
    body = {"topic": topic, "title": title, "message": message}  # الإيموجي موجود بالعنوان
    if click:
        body["click"] = click
    req = urllib.request.Request("https://ntfy.sh", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", **UA}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print("notify failed:", e, file=sys.stderr)
        return False


def main():
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime("%Y-%m-%d")
    first_run = not os.path.exists(STATE_PATH)
    state = {"tracked": {}, "last_charts": {}, "removed": [], "runs": 0} if first_run \
        else json.load(open(STATE_PATH, encoding="utf-8"))
    tracked = state["tracked"]
    country = CONFIG["country"]

    # 1) القوائم + الترند
    jumps = []
    for chart in CONFIG["charts"]:
        apps = fetch_chart(country, chart, CONFIG["chart_size"])
        prev = state["last_charts"].get(chart, {})
        for a in apps:
            t = tracked.setdefault(a["id"], {"name": a["name"], "first_seen": today, "missing": 0, "best_rank": a["rank"]})
            t["name"] = a["name"]
            t["best_rank"] = min(t.get("best_rank") or 999, a["rank"])
            t["url"] = a["url"]
            if not first_run and a["rank"] <= CONFIG["jump_top"]:
                old = prev.get(a["id"])
                if old is None or old - a["rank"] >= 30:
                    jumps.append((chart, a, old))
        state["last_charts"][chart] = {a["id"]: a["rank"] for a in apps}

    for sid in CONFIG["seed_app_ids"]:
        tracked.setdefault(sid, {"name": "", "first_seen": today, "missing": 0, "best_rank": None})

    # 2) فحص الحذف
    alive = lookup(tracked.keys(), country)
    removed_now, returned = [], []
    for aid, t in list(tracked.items()):
        if aid in alive:
            if alive[aid]:
                t["name"] = alive[aid]
            if t.get("removed_on"):
                returned.append((aid, t))
                t.pop("removed_on", None)
            t["missing"] = 0
        else:
            t["missing"] = t.get("missing", 0) + 1
            if t["missing"] == CONFIG["missing_days_to_alert"] and not t.get("removed_on"):
                t["removed_on"] = today
                removed_now.append((aid, t))

    # هل انحذف من كل المتاجر ولا من السعودي بس؟
    if removed_now:
        elsewhere = lookup([a for a, _ in removed_now], CONFIG["compare_country"])
        for aid, t in removed_now:
            t["scope"] = "السعودي بس (موجود بالأمريكي)" if aid in elsewhere else "من كل المتاجر"
            state["removed"].append({"id": aid, "name": t["name"], "date": today, "scope": t["scope"]})

    state["runs"] = state.get("runs", 0) + 1
    state["last_run"] = today
    json.dump(state, open(STATE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 3) الإشعارات
    sent = 0
    for aid, t in removed_now:
        sent += notify(f"🚨 انحذف من الآب ستور: {t['name']}",
                       f"التطبيق اختفى من المتجر {t['scope']}.\n"
                       f"كان أعلى ترتيب له: {t.get('best_rank') or '-'}\n"
                       "فرصة ريل: الناس بتدوّره ومو لاقيته.",
                       tags="rotating_light", click=t.get("url"))
    for aid, t in returned:
        sent += notify(f"↩️ رجع للآب ستور: {t['name']}", "التطبيق رجع ينزل من المتجر السعودي.", tags="leftwards_arrow_with_hook")
    if jumps:
        lines = [f"• {a['name']} — #{a['rank']} ب{CHART_NAMES.get(c, c)}" + (f" (كان #{old})" if old else " (جديد)")
                 for c, a, old in jumps[:8]]
        sent += notify(f"🔥 ترند اليوم بالآب ستور ({len(jumps)})", "\n".join(lines), tags="fire")
    if first_run:
        sent += notify("✅ رادار الجاروشة ستور اشتغل",
                       f"يراقب الحين {len(tracked)} تطبيق بالآب ستور السعودي، ويفحص كل يوم.\n"
                       "بيجيك إشعار إذا انحذف تطبيق أو طلع ترند.", tags="white_check_mark")

    # 4) التقرير
    top = sorted(((d, aid) for aid, d in tracked.items() if d.get("best_rank")), key=lambda x: x[0]["best_rank"])[:15]
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write(f"# رادار الآب ستور — آخر فحص {today}\n\n")
        f.write(f"- تطبيقات مراقبة: {len(tracked)}\n- انحذفت اليوم: {len(removed_now)}\n- ترند اليوم: {len(jumps)}\n\n")
        f.write("## سجل المحذوفة\n\n")
        for r in reversed(state["removed"][-30:]):
            f.write(f"- {r['date']} — {r['name']} ({r['scope']})\n")
        if not state["removed"]:
            f.write("- لا شي للحين\n")
        f.write("\n## ترند اليوم\n\n")
        for c, a, old in jumps:
            f.write(f"- {a['name']} — #{a['rank']} ب{CHART_NAMES.get(c, c)}\n")
        if not jumps:
            f.write("- لا شي\n")

    print(json.dumps({"tracked": len(tracked), "removed_today": len(removed_now), "returned": len(returned),
                      "jumps": len(jumps), "notifications_sent": sent, "first_run": first_run}, ensure_ascii=False))


if __name__ == "__main__":
    main()
