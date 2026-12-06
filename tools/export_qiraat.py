"""Build app/qiraat.js: for every word where the 20 riwayat differ, which ones differ from Hafs.

Source: the qira'at table in the Tafsir Center database (tafsir-mcp, ~/.cache/tafsir-mcp/quran.db).
Each entry reads "@readers/description@readers/description...", optionally followed by a
"---{عند الوصل}---" section for when the word is joined to the next.

    python3 tools/export_qiraat.py [path/to/quran.db]
"""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".cache/tafsir-mcp/quran.db"

# The ten qurra and their two narrators each, in the traditional order.
RIWAYAT = [
    ("qalun", "Qalun", "nafi"), ("warsh", "Warsh", "nafi"),
    ("bazzi", "al-Bazzi", "ibnkathir"), ("qunbul", "Qunbul", "ibnkathir"),
    ("duri_a", "al-Duri (Abu ʿAmr)", "abuamr"), ("susi", "al-Susi", "abuamr"),
    ("hisham", "Hisham", "ibnamir"), ("ibndhakwan", "Ibn Dhakwan", "ibnamir"),
    ("shuba", "Shuʿba", "asim"), ("hafs", "Hafs", "asim"),
    ("khalaf", "Khalaf (Hamza)", "hamza"), ("khallad", "Khallad", "hamza"),
    ("abulharith", "Abu al-Harith", "kisai"), ("duri_k", "al-Duri (al-Kisaʾi)", "kisai"),
    ("ibnwardan", "Ibn Wardan", "abujafar"), ("ibnjammaz", "Ibn Jammaz", "abujafar"),
    ("ruways", "Ruways", "yaqub"), ("rawh", "Rawh", "yaqub"),
    ("ishaq", "Ishaq", "khalaf10"), ("idris", "Idris", "khalaf10"),
]
BIT = {rid: 1 << i for i, (rid, _, _) in enumerate(RIWAYAT)}
ALL = (1 << len(RIWAYAT)) - 1
HAFS = BIT["hafs"]


def qari(q):
    return sum(BIT[r] for r, _, qq in RIWAYAT if qq == q)


# Arabic names as the data writes them, longest first so "خلف عن حمزة" wins over "حمزة".
NAMES = {
    "قالون عن نافع": BIT["qalun"], "ورش عن نافع": BIT["warsh"], "ورش": BIT["warsh"],
    "البزي عن ابن كثير": BIT["bazzi"], "قنبل عن ابن كثير": BIT["qunbul"],
    "الدوري عن أبي عمرو": BIT["duri_a"], "السوسي عن أبي عمرو": BIT["susi"], "السوسي": BIT["susi"],
    "هشام عن ابن عامر": BIT["hisham"], "هشام": BIT["hisham"], "ابن ذكوان عن ابن عامر": BIT["ibndhakwan"],
    "شعبة عن عاصم": BIT["shuba"], "حفص عن عاصم": BIT["hafs"], "حفص": BIT["hafs"],
    "خلف عن حمزة": BIT["khalaf"], "خلاد عن حمزة": BIT["khallad"],
    "أبو الحارث عن الكسائي": BIT["abulharith"], "الدوري عن الكسائي": BIT["duri_k"],
    "ابن وردان عن أبي جعفر": BIT["ibnwardan"], "ابن جماز عن أبي جعفر": BIT["ibnjammaz"],
    "رويس عن يعقوب": BIT["ruways"], "رويس": BIT["ruways"], "روح عن يعقوب": BIT["rawh"],
    "خلف العاشر": qari("khalaf10"),
    "نافع": qari("nafi"), "ابن كثير": qari("ibnkathir"), "أبو عمرو": qari("abuamr"), "أبوعمرو": qari("abuamr"),
    "ابن عامر": qari("ibnamir"), "عاصم": qari("asim"), "حمزة": qari("hamza"), "الكسائي": qari("kisai"),
    "أبو جعفر": qari("abujafar"), "أبوجعفر": qari("abujafar"), "يعقوب": qari("yaqub"),
    "كل الرواة": ALL,
}
REST = ("باقي الرواة", "باقي القراء")
NAME_RE = re.compile("|".join(map(re.escape, sorted(list(NAMES) + list(REST), key=len, reverse=True))))
NO_DIFF = "لا خلاف بين القراء"
WASL = "---{عند الوصل}---"

unknown = set()


def parse_section(text):
    """[(mask, description)] for one section, with 'the rest' resolved; [] if no difference."""
    text = text.strip()
    if not text or text.startswith(NO_DIFF) or "@" not in text:
        return []
    groups, rest_idx = [], None
    for seg in text.split("@"):
        if "/" not in seg:
            continue
        who, desc = seg.split("/", 1)
        mask, is_rest = 0, False
        for m in NAME_RE.finditer(who):
            if m.group(0) in REST:
                is_rest = True
            else:
                mask |= NAMES[m.group(0)]
        leftover = NAME_RE.sub("", who)
        leftover = re.sub(r"\(.*?\)|في الوجه \S+ عنه|[\sوَ]", "", leftover)
        if leftover:
            unknown.add(who.strip())
        if is_rest:
            rest_idx = len(groups)
        groups.append([mask, desc.strip()])
    if rest_idx is not None:
        named = 0
        for i, (m, _) in enumerate(groups):
            if i != rest_idx:
                named |= m
        groups[rest_idx][0] |= ALL & ~named
    return groups


def differs_from_hafs(groups):
    hafs = next((m for m, _ in groups if m & HAFS), 0)
    if not hafs:
        return 0  # Hafs isn't placed in this section, so nothing can be compared
    out = 0
    for m, _ in groups:
        if not m & HAFS:
            out |= m
    return out


def quran_com_word_counts():
    counts = {}
    for s in range(1, 115):
        page = 1
        while True:
            url = (f"https://api.quran.com/api/v4/verses/by_chapter/{s}?words=true&word_fields=text_uthmani"
                   f"&per_page=50&page={page}")
            d = json.loads(subprocess.run(["curl", "-sfL", "--retry", "3", url], capture_output=True, check=True).stdout)
            for v in d["verses"]:
                counts[v["verse_key"]] = sum(1 for w in v["words"] if w["char_type_name"] == "word")
            if page >= d["pagination"]["total_pages"]:
                break
            page += 1
    return counts


def main():
    con = sqlite3.connect(DB)
    words = {}
    for s, a, w in con.execute("SELECT surahNo, ayahNo, wordNo FROM word_content_rasm ORDER BY surahNo, ayahNo, wordNo"):
        words.setdefault(f"{s}:{a}", []).append(w)
    print("checking word counts against Quran.com…", flush=True)
    qc = quran_com_word_counts()
    mismatched = {k for k, ws in words.items() if len(ws) != qc.get(k)}

    texts, text_idx = [], {}
    out = {}
    entries = differing = 0
    for s, a, w, content in con.execute(
            "SELECT surahNo, ayahNo, wordNo, content FROM qeraat_info WHERE content LIKE '%@%' "
            "ORDER BY surahNo, ayahNo, wordNo"):
        key = f"{s}:{a}"
        if key in mismatched or w not in words.get(key, []):
            continue
        pos = words[key].index(w)  # 0-based position in the ayah, as Quran.com counts words
        main_part, _, wasl_part = content.partition(WASL)
        g_main, g_wasl = parse_section(main_part), parse_section(wasl_part)
        if not g_main and not g_wasl:
            continue
        entries += 1
        diff = differs_from_hafs(g_main) | differs_from_hafs(g_wasl)
        if diff:
            differing += 1
        packed = json.dumps([g_main, g_wasl], ensure_ascii=False)
        if packed not in text_idx:
            text_idx[packed] = len(texts)
            texts.append([g_main, g_wasl])
        out.setdefault(key, []).append([pos, diff, text_idx[packed]])

    meta = [{"id": r, "name": n, "qari": q} for r, n, q in RIWAYAT]
    js = ("// Qira'at differences per word, from the Tafsir Center database (tools/export_qiraat.py).\n"
          "// words: {\"surah:ayah\": [[wordIndex, bitmaskOfRiwayatDifferingFromHafs, detailIndex], …]}\n"
          "// details: [[mainSection, waslSection], …], each section [[bitmaskOfRiwayat, arabicDescription], …]\n"
          "window.QIRAAT = " + json.dumps({"riwayat": meta, "words": out, "details": texts},
                                          ensure_ascii=False, separators=(",", ":")) + ";\n")
    (ROOT / "app/qiraat.js").write_text(js)
    print(f"{entries} words with recorded differences, {differing} where some riwaya differs from Hafs; "
          f"{len(texts)} distinct descriptions; {len(mismatched)} ayahs skipped for word-count mismatch "
          f"{sorted(mismatched)[:12]}")
    if unknown:
        print("unrecognised reader names:", sorted(unknown)[:20])


if __name__ == "__main__":
    main()
