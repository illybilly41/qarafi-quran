"""Find where each ayah starts by transcribing the recitation and matching it to the text.

Whisper (mlx-whisper, large-v3-turbo) transcribes a whole-surah recording with a timestamp for
every word. The transcript and the Quran text are reduced to bare letters, lined up character
by character, and each ayah's start is the start of the spoken word matched to its first word.

Whisper counts the pause before a word as part of it, so each start is then moved forward to
where the voice actually comes back, using the loudness dips from align.py.

    uv run --with mlx-whisper --with numpy python tools/asr_align.py <audio-folder-url> <name> <out.json> [surah ...]
    uv run --with mlx-whisper --with numpy python tools/asr_align.py --check <read-id> <audio-folder-url> <name> [surah ...]

<name> is a folder name for caching transcripts under data/asr/.
"""
import difflib
import sys as _sys
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_sys.path.insert(0, str(ROOT / "tools"))
MODEL = "mlx-community/whisper-large-v3-turbo"
LEAD_IN = 0.15  # start playback this long before the first word

ISTIADHA = "اعوذ بالله من الشيطان الرجيم"
BASMALA = "بسم الله الرحمن الرحيم"


# ── text ──────────────────────────────────────────────────────────────────
DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")


def bare(word):
    """Letters only, with the spelling variations Whisper and the mushaf disagree on folded together."""
    w = DIACRITICS.sub("", word)
    w = re.sub("[أإآٱ]", "ا", w)
    w = w.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي").replace("ء", "")
    return re.sub(r"[^ء-ي]", "", w)


def ayah_words(surah):
    """[[bare words of ayah 1], [ayah 2], …] from Quran.com's simple (imlaei) script."""
    path = ROOT / "data/text" / f"{surah}.json"
    if path.exists():
        return json.loads(path.read_text())
    path.parent.mkdir(parents=True, exist_ok=True)
    ayahs, page = [], 1
    while True:
        url = (f"https://api.quran.com/api/v4/verses/by_chapter/{surah}?fields=text_imlaei_simple"
               f"&per_page=50&page={page}")
        d = json.loads(subprocess.run(["curl", "-sfL", "--retry", "3", url], capture_output=True, check=True).stdout)
        for v in d["verses"]:
            ayahs.append([b for b in (bare(w) for w in v["text_imlaei_simple"].split()) if b])
        if page >= d["pagination"]["total_pages"]:
            break
        page += 1
    path.write_text(json.dumps(ayahs, ensure_ascii=False))
    return ayahs


# ── speech ────────────────────────────────────────────────────────────────
def transcript(url, name, surah):
    path = ROOT / "data/asr" / name / f"{surah:03d}.json"
    if path.exists():
        return json.loads(path.read_text())
    import mlx_whisper

    path.parent.mkdir(parents=True, exist_ok=True)
    local = ROOT / "data/asr" / name / f"{surah:03d}.mp3"
    subprocess.run(["curl", "-sfL", "--retry", "10", "--retry-all-errors", "--retry-delay", "5",
                    "-o", str(local), url], check=True)
    try:
        r = mlx_whisper.transcribe(
            str(local), path_or_hf_repo=MODEL, language="ar", word_timestamps=True,
            condition_on_previous_text=False,  # stops it looping on repeated phrases
            initial_prompt=BASMALA,
        )
    finally:
        local.unlink(missing_ok=True)
    words = [[w["word"], round(w["start"], 2), round(w["end"], 2)]
             for seg in r["segments"] for w in seg.get("words", [])]
    path.write_text(json.dumps(words, ensure_ascii=False))
    return words


# ── alignment ─────────────────────────────────────────────────────────────
def align(ayahs, spoken, surah):
    """Start time of each ayah (None where nothing in it was matched)."""
    # reference: an optional isti'adha and basmala, then the ayahs, as one string of letters
    intro = [ISTIADHA] if surah in (1, 9) else [ISTIADHA, BASMALA]
    ref_words = [(-1, bare(w)) for line in intro for w in line.split()]
    for i, ws in enumerate(ayahs):
        ref_words += [(i, w) for w in ws]
    ref, ref_owner, ref_start_char = [], [], {}
    for k, (ayah, w) in enumerate(ref_words):
        if ayah >= 0 and ayah not in ref_start_char:
            ref_start_char[ayah] = len(ref)
        ref += list(w) + [" "]
        ref_owner += [k] * (len(w) + 1)

    asr, asr_owner = [], []
    for k, (w, _, _) in enumerate(spoken):
        b = bare(w)
        asr += list(b) + [" "]
        asr_owner += [k] * (len(b) + 1)

    sm = difflib.SequenceMatcher(None, "".join(asr), "".join(ref), autojunk=False)
    ref_to_asr = {}
    for a, b, size in sm.get_matching_blocks():
        for j in range(size):
            ref_to_asr[b + j] = a + j

    starts = []
    for i in range(len(ayahs)):
        lo = ref_start_char[i]
        hi = ref_start_char.get(i + 1, len(ref))
        # the first matched letter of this ayah, preferring one in its first word
        t = None
        for c in range(lo, hi):
            if c in ref_to_asr and ref[c] != " ":
                k = asr_owner[ref_to_asr[c]]
                t = spoken[k][1]
                # if the first match is deep into the ayah, step back by the words skipped
                skipped = ref_owner[c] - ref_owner[lo]
                if skipped:
                    t = None if skipped > 3 else t
                break
        starts.append(t)
    return fill_gaps(starts, spoken)


def word_end(spoken, t):
    """End time of the transcribed word starting at t, if there is one."""
    return next((e for _, s, e in spoken if abs(s - t) < 1e-6), None)


def fill_gaps(starts, spoken):
    """Unmatched ayah starts are placed between their neighbours; order is enforced."""
    end = spoken[-1][2] if spoken else 0.0
    n = len(starts)
    for i in range(n):
        if starts[i] is None:
            prev = next((starts[j] for j in range(i - 1, -1, -1) if starts[j] is not None), 0.0)
            nxt_i = next((j for j in range(i + 1, n) if starts[j] is not None), None)
            nxt = starts[nxt_i] if nxt_i is not None else end
            gap = (nxt_i - i + 1) if nxt_i is not None else (n - i + 1)
            starts[i] = prev + (nxt - prev) / gap
    for i in range(1, n):
        if starts[i] <= starts[i - 1]:
            starts[i] = starts[i - 1] + 0.3
    return starts, end


def snap_to_voice(starts, word_ends, url):
    """Move each start to the strongest 'voice returns' point between it and the word's end."""
    import align as dips  # tools/align.py: loudness curve and dip detection

    cands, _, _ = dips.find_candidates(dips.loudness(url))
    real = [(t, b) for t, b in cands if b > 0]
    out = []
    for s, e in zip(starts, word_ends):
        hi = min(e - 0.1, s + 3.0) if e else s + 3.0
        near = [(t, b) for t, b in real if s - 0.3 <= t <= hi]
        out.append(max(near, key=lambda x: x[1])[0] if near else s)
    return out


def run_surah(folder, name, surah):
    url = f"{folder}{surah:03d}.mp3"
    spoken = transcript(url, name, surah)
    starts, end = align(ayah_words(surah), spoken, surah)
    starts = snap_to_voice(starts, [word_end(spoken, s) for s in starts], url)
    return {"starts": [round(max(0.0, s - LEAD_IN), 2) for s in starts], "end": round(end, 2)}


def main(argv):
    if argv[0] == "--check":
        read, folder, name, surahs = int(argv[1]), argv[2], argv[3], [int(s) for s in argv[4:]]
        truth = json.loads((ROOT / "data/refs" / f"{read}.json").read_text())
        allerr = []
        for s in surahs:
            got = run_surah(folder, name, s)["starts"]
            real = {}
            for a, st, _ in truth[str(s)]:
                if a >= 1 and a not in real:
                    real[a] = st / 1000
            e = [abs(g - real[i + 1]) for i, g in enumerate(got)]
            allerr += e
            print(f"surah {s:3d}: {len(e):3d} ayahs, within 0.5s {sum(x < .5 for x in e) / len(e):4.0%}, "
                  f"within 1s {sum(x < 1 for x in e) / len(e):4.0%}, worst {max(e):.1f}s", flush=True)
        n = len(allerr)
        print(f"ALL: within 0.5s {sum(x < .5 for x in allerr) / n:.0%}, within 1s {sum(x < 1 for x in allerr) / n:.0%}")
        return

    folder, name, out = argv[0], argv[1], Path(argv[2])
    surahs = [int(s) for s in argv[3:]] or list(range(1, 115))
    result = json.loads(out.read_text()) if out.exists() else {}
    for s in surahs:
        if str(s) in result:
            continue
        try:
            result[str(s)] = run_surah(folder, name, s)
        except subprocess.CalledProcessError as e:
            # usually the connection dropping; rerunning picks up the surahs that are missing
            print(f"surah {s} skipped: {e.cmd[0]} failed with exit {e.returncode}", flush=True)
            continue
        out.write_text(json.dumps(result))
        print(f"surah {s} done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
