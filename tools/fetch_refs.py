"""Download per-ayah timings for reference reciters from mp3quran.net."""
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

READS = [int(r) for r in sys.argv[1].split(",")]
OUT = Path(sys.argv[2])

def get(read, surah):
    url = f"https://www.mp3quran.net/api/v3/ayat_timing?surah={surah}&read={read}"
    rows = json.loads(subprocess.run(["curl", "-sfL", "--retry", "3", url], capture_output=True, check=True).stdout)
    return surah, [[x["ayah"], x["start_time"], x["end_time"]] for x in rows]

for read in READS:
    with ThreadPoolExecutor(8) as ex:
        data = dict(ex.map(lambda s: get(read, s), range(1, 115)))
    (OUT / f"{read}.json").write_text(json.dumps(data))
    print(read, "done", sum(len(v) for v in data.values()), "rows")
