"""Semantic workloads for the delegation investigation: tasks grep can't do on its own.

  items     Botter Idle's real item list (a read-only copy of project/data/items.json, passed by path), with 12
            planted contradictions between an item's lore and its stats. Extra findings are listed for a
            person to check, because the real data may contain genuine inconsistencies.
  triage    42 bug reports in a realistic format; label each with its underlying cause.
  dupes     the same 42 reports; find the 6 pairs that describe the same bug in different words.

Each workload returns (files, task, truth) like homerig.bench's fixtures, plus a scorer. The log task from
homerig.bench stays in the comparison as a negative control: grep should win it.
"""

import json
import random
import re
from pathlib import Path

# --- items: lore against stats ---------------------------------------------------------

ELEMENT_LORE = {  # lore written for one damage type, planted on a weapon of a different one
    "fire": "Its edge drips with flame; every cut cauterises as it lands.",
    "cold": "Frost creeps along the blade and the wound freezes shut.",
    "lightning": "Sparks leap from the edge and the air smells of a storm.",
    "poison": "The edge sweats a green venom that keeps working after the cut.",
}
SLOT_LORE = {  # lore that plainly describes another slot
    "boots": "Lace them tight and the road seems shorter under your feet.",
    "helm": "The visor narrows the world to whatever you are about to hit.",
    "gloves": "The fingers are stiff at first, then fit like your own hands.",
    "shield": "Brace it against your shoulder and let the blows slide off its face.",
}
CHEAP_LORE = [  # lore that says "worthless" on a legendary, top-tier item
    "A cheap trinket sold by the dozen at any market stall.",
    "Mass-produced for recruits; nobody bothers to keep one.",
    "Bent, tarnished and worth less than the coin it was traded for.",
    "Apprentice work, thrown in for free with a bigger order.",
]


def items_fixture(items_json, seed=5):
    data = json.loads(Path(items_json).read_text(encoding="utf-8"))["items"]
    rng = random.Random(seed)
    items = [dict(i) for i in data]
    planted = {}
    # Element: weapons whose damage type is elemental get lore for a different element.
    elemental = [i for i in items if i.get("slot") == "weapon" and i.get("damage_type") in ELEMENT_LORE]
    for item, (element, lore) in zip(rng.sample(elemental, 4), ELEMENT_LORE.items(), strict=True):
        if element == item["damage_type"]:
            element, lore = next((e, t) for e, t in ELEMENT_LORE.items() if e != item["damage_type"])
        item["lore"] = lore
        planted[item["id"]] = f"lore says {element}, damage type is {item['damage_type']}"
    # Slot: rings and amulets get lore for a different slot.
    jewellery = [i for i in items if i.get("slot") in ("ring", "amulet") and i["id"] not in planted]
    for item, (slot, lore) in zip(rng.sample(jewellery, 4), SLOT_LORE.items(), strict=True):
        item["lore"] = lore
        planted[item["id"]] = f"lore describes {slot}, slot is {item['slot']}"
    # Value: legendary items at the top tier get lore calling them worthless.
    top = [i for i in items if i.get("rarity") == "legendary" and i["id"] not in planted]
    top.sort(key=lambda i: -(i.get("item_tier") or 0))
    for item, lore in zip(rng.sample(top[:30], 4), CHEAP_LORE, strict=True):
        item["lore"] = lore
        planted[item["id"]] = f"lore says worthless, rarity {item['rarity']} tier {item.get('item_tier')}"
    lines = ["id | name | slot | rarity | tier | damage type | lore"]
    for i in items:
        lines.append(f"{i['id']} | {i['name']} | {i.get('slot')} | {i.get('rarity')} | {i.get('item_tier')} | "
                     f"{i.get('damage_type') or '-'} | {i.get('lore') or ''}")
    task = ("items.txt lists every item in a game, one per line. Find items whose lore contradicts their stats: lore "
            "describing a different element than the damage type, a different kind of item than the slot, or "
            "calling the item cheap or worthless when its rarity and tier say otherwise. Ignore flavour that's "
            "merely vague. List each as: item id (the first column, such as iron_sword, not a line number) | "
            "what contradicts what. List nothing else.")
    return {"items.txt": "\n".join(lines) + "\n"}, task, {"planted": planted, "all_ids": [i["id"] for i in items]}


def score_items(answer, truth):
    named = {i for i in truth["all_ids"] if re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", answer)}
    hit = named & set(truth["planted"])
    extra = sorted(named - set(truth["planted"]))
    recall = len(hit) / len(truth["planted"])
    precision = len(hit) / len(named) if named else 0
    return recall, {"found": sorted(hit), "missed": sorted(set(truth["planted"]) - hit), "extra": extra,
                    "precision": round(precision, 2), "recall": round(recall, 2)}


# --- bug reports: triage and duplicates -------------------------------------------------
# Hand-written cores, six per cause, worded so the cause has to be inferred rather than matched.

CAUSES = {
    "timezone": [
        "Orders placed late in the evening show up on the next day's sales report.",
        "Customers in Sydney see their appointment one day earlier than they booked it.",
        "The daily digest email arrives at 1am for half the team and 4pm for the rest.",
        "Twice a year the scheduled backup either runs twice or not at all.",
        "A subscription bought on the 31st renewed on the 1st of the following month, a day early for the buyer.",
        "Exported timestamps match the dashboard for London staff but are hours off for everyone else.",
    ],
    "null_field": [
        "Signing up without a middle name crashes the profile page.",
        "The invoice PDF fails to generate for companies that never filled in a VAT number.",
        "Opening an old ticket from before the priority field existed gives a blank screen.",
        "Guests checking out without an account get a 500 at the payment step.",
        "Products with no image make the whole category page fail to load.",
        "The CSV import stops at the first row where the phone column is empty.",
    ],
    "race": [
        "If two people press approve at the same moment, the expense is paid twice.",
        "Very occasionally the last item in stock is sold to two customers.",
        "Clicking save quickly twice sometimes loses the first edit.",
        "On busy days a few loyalty points go missing; on quiet days the totals are right.",
        "The test suite fails roughly one run in twenty with a different test each time.",
        "Two workers picked up the same job and the customer got the email twice.",
    ],
    "encoding": [
        "Names like Zoë and José turn into strange symbols on the printed badges.",
        "Searching for a café returns nothing although it is in the list.",
        "Emoji in a review cut the rest of the review off when it is saved.",
        "Customers in Japan get question marks in their order confirmation.",
        "The exported spreadsheet shows Ã© where the original had é.",
        "Passwords containing a pound sign never work, even straight after resetting them.",
    ],
    "stale_cache": [
        "After changing my avatar the old one still shows for about an hour.",
        "Price changes in the admin take a long time to reach the shop page, so people are charged the old price.",
        "A deleted product still appears in search results until the next morning.",
        "The permissions screen says I'm an admin but the API still refuses me until I log out and back in.",
        "Edits to the help article show in the editor but visitors keep seeing the old text.",
        "Stock counts on the product page lag behind the warehouse by several minutes.",
    ],
    "off_by_one": [
        "Page two of the results repeats the last item from page one.",
        "The report for March leaves out everything from the 31st.",
        "A ten-item limit lets customers add eleven items to the cart.",
        "The progress bar reaches 100% one step before the wizard actually finishes.",
        "The last row of every export is missing.",
        "Week numbers in the calendar are one higher than the ones in the office diary.",
    ],
}
DUPLICATES = {  # (cause, index of the original) -> the same bug, reported again in other words
    ("timezone", 1): "Our Australian clients keep turning up a day early because the booking screen showed them the wrong date.",
    ("null_field", 3): "Buying as a guest (no login) blows up with a server error when you try to pay.",
    ("race", 0): "Expense claims are occasionally reimbursed twice when both managers sign off at once.",
    ("encoding", 4): "Accented letters come out garbled (é becomes Ã©) when we open the export in Excel.",
    ("stale_cache", 2): "Products we removed keep showing in the search box for hours afterwards.",
    ("off_by_one", 0): "When you go to the next page of results, the first entry is the one you just saw at the bottom.",
}
APPS = ["web shop", "booking app", "admin console", "mobile app", "billing service", "help centre"]
BROWSERS = ["Chrome 131", "Firefox 133", "Safari 18.2", "Edge 131", "iOS app 4.2", "Android app 4.2"]


def ts(r):
    return f"[{r.randint(10, 23)}:{r.randint(10, 59)}:{r.randint(10, 59)}]"


CONSOLE = [
    lambda r: f"{ts(r)} GET /api/v2/session {r.choice([200, 200, 304])} {r.randint(5, 80)}ms",
    lambda r: f"{ts(r)} POST /api/v2/events 202 {r.randint(5, 40)}ms",
    lambda r: f"{ts(r)} analytics: flushed {r.randint(3, 60)} events",
    lambda r: f"{ts(r)} feature flags loaded ({r.randint(20, 90)} flags)",
    lambda r: f"{ts(r)} websocket heartbeat ok, latency {r.randint(20, 300)}ms",
    lambda r: (f"{ts(r)} render: route "
               f"/{r.choice(['home', 'account', 'cart', 'search'])} in {r.randint(40, 900)}ms"),
    lambda r: f"{ts(r)} DeprecationWarning: legacy theme API used by plugin #{r.randint(1, 30)}",
]


def reports(seed=9):
    """[(report id, text, cause, duplicate group or None)] in a fixed shuffled order."""
    rng = random.Random(seed)
    entries = [(text, cause, (cause, i) if (cause, i) in DUPLICATES else None)
               for cause, texts in CAUSES.items() for i, text in enumerate(texts)]
    entries += [(text, key[0], key) for key, text in DUPLICATES.items()]
    rng.shuffle(entries)
    out = []
    for n, (text, cause, group) in enumerate(entries, start=101):
        meta = (f"Reported by: user{rng.randint(10, 999)}\nArea: {rng.choice(APPS)}\nEnvironment: {rng.choice(BROWSERS)}, "
                f"build 2026.{rng.randint(10, 52)}.{rng.randint(1, 9)}\nSeverity: {rng.choice(['low', 'medium', 'high'])}\n"
                f"Votes: {rng.randint(0, 40)}")
        steps = rng.choice(["Happens every time.", "Seen a handful of times this week.", "Reported by several customers.",
                            "Could not reproduce on staging.", "Started after the last release."])
        console = "\n".join(rng.choice(CONSOLE)(rng) for _ in range(14))  # cause-neutral noise, as real reports have
        out.append((f"BUG-{n}", f"## BUG-{n}\n{meta}\n\n{text}\n{steps}\n\nConsole output:\n```\n{console}\n```\n",
                    cause, group))
    return out


def triage_fixture(seed=9):
    rs = reports(seed)
    task = ("reports.md holds bug reports. For each report, give its most likely underlying cause, chosen from: "
            "timezone, null_field, race, encoding, stale_cache, off_by_one. One line per report: BUG-id | cause.")
    return {"reports.md": "\n".join(text for _, text, _, _ in rs)}, task, {rid: cause for rid, _, cause, _ in rs}


def score_triage(answer, truth):
    got = {m.group(1): m.group(2).lower() for m in re.finditer(r"(BUG-\d+)\W+([a-z_]+)", answer, re.I)}
    right = [rid for rid, cause in truth.items() if got.get(rid) == cause]
    return len(right) / len(truth), {"labelled": len(got), "correct": len(right), "of": len(truth)}


def dupes_fixture(seed=9):
    rs = reports(seed)
    groups = {}
    for rid, _, _, group in rs:
        if group:
            groups.setdefault(group, []).append(rid)
    task = ("reports.md holds bug reports. Some describe the same underlying bug in different words. List every "
            "pair of reports that are duplicates of each other, one pair per line: BUG-id | BUG-id. List nothing else.")
    return ({"reports.md": "\n".join(text for _, text, _, _ in rs)}, task,
            {"pairs": [tuple(sorted(v)) for v in groups.values()]})


def score_dupes(answer, truth):
    got = set()
    for line in answer.splitlines():
        ids = re.findall(r"BUG-\d+", line)
        if len(ids) == 2:
            got.add(tuple(sorted(ids)))
    want = set(truth["pairs"])
    if not got:
        return 0.0, {"precision": 0, "recall": 0}
    p, r = len(got & want) / len(got), len(got & want) / len(want)
    return (2 * p * r / (p + r) if p + r else 0.0), {"precision": round(p, 2), "recall": round(r, 2)}
