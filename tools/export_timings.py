"""Write the ayah timings out as app/timings.js, so the app works from a double-click.

Uses the speech-based timings (data/qarafi-timings-asr.json, from asr_align.py) for every surah
they cover, and the older pause-based ones (data/qarafi-timings.json, from align.py) for the rest.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    p = ROOT / "data" / name
    return {k: v for k, v in json.loads(p.read_text()).items() if not k.startswith("_")} if p.exists() else {}


old = load("qarafi-timings.json")
# qarafi-timings-priority.json holds surahs aligned ahead of the main run
new = {**load("qarafi-timings-priority.json"), **load("qarafi-timings-asr.json")}
out = {k: {"starts": v["starts"], "end": v["end"]} for k, v in {**old, **new}.items()}
(ROOT / "app/timings.js").write_text(
    "// Ayah start times (seconds) in Sheikh Abdullah Al-Qarafi's surah recordings (tools/asr_align.py)\n"
    "window.QARAFI_TIMINGS = " + json.dumps(out, separators=(",", ":")) + ";\n")
print(f"{len(out)} surahs written: {len(new)} speech-aligned, {len(out) - len(new)} pause-aligned")
