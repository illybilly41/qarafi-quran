"""Build app/fawaid.js: the benefits (fawa'id) from al-Mukhtasar fi al-Tafsir, per mushaf page,
with an English translation made once here so the app doesn't translate them on every view.

Source: mokhtasar_fawaed in the Tafsir Center database (tafsir-mcp, ~/.cache/tafsir-mcp/quran.db).

    python3 tools/export_fawaid.py [path/to/quran.db]
"""
import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".cache/tafsir-mcp/quran.db"
CACHE = ROOT / "data/fawaid-en.json"
URL = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=ar&tl=en&dt=t"


def translate(text):
    for attempt in range(3):
        r = subprocess.run(["curl", "-sfL", "-X", "POST", URL, "--data-urlencode", f"q={text}"], capture_output=True)
        if r.returncode == 0:
            return "".join(seg[0] or "" for seg in json.loads(r.stdout)[0])
        time.sleep(5 * (attempt + 1))  # the service drops bursts; back off and retry
    raise RuntimeError(f"translation kept failing (curl exit {r.returncode})")


def mostly_arabic(s):
    return len(re.findall(r"[؀-ۿ]", s)) > len(s) * 0.3


def translate_batch(texts):
    parts = translate("\n\n".join(texts)).split("\n\n")
    if len(parts) != len(texts):
        parts = [translate(t) for t in texts]
    return [translate(t) if mostly_arabic(p) else p.strip() for t, p in zip(texts, parts)]


def main():
    con = sqlite3.connect(DB)
    rows = [(page, re.sub(r"^\s*•\s*", "", c).strip())
            for page, c in con.execute("SELECT page, content FROM mokhtasar_fawaed ORDER BY page, rowid")]
    done = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    todo = sorted({ar for _, ar in rows if ar not in done})
    batches = [todo[i:i + 25] for i in range(0, len(todo), 25)]
    print(f"{len(rows)} fawa'id, {len(todo)} to translate in {len(batches)} batches", flush=True)
    for n, batch in enumerate(batches, 1):
        try:
            done.update(zip(batch, translate_batch(batch)))
        except RuntimeError as e:
            # usually a rate limit; write what we have, the app translates the rest when shown
            print(f"stopping translation early: {e}. Run this again later to fill in the rest.")
            break
        CACHE.write_text(json.dumps(done, ensure_ascii=False))
        if n % 10 == 0:
            print(f"  {n}/{len(batches)}", flush=True)
    pages = {}
    for page, ar in rows:
        pages.setdefault(page, []).append([ar, done.get(ar)])
    (ROOT / "app/fawaid.js").write_text(
        "// Benefits (fawa'id) from al-Mukhtasar fi al-Tafsir per Madani mushaf page, Arabic and a machine\n"
        "// translation into English where made (tools/export_fawaid.py). {page: [[arabic, english or null], …]}\n"
        "window.FAWAID = " + json.dumps(pages, ensure_ascii=False, separators=(",", ":")) + ";\n")
    print(f"{len(pages)} pages written")


if __name__ == "__main__":
    main()
