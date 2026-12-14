"""Estimate where each ayah starts in a whole-surah recording.

The recording is decoded to a loudness curve, its dips become candidate ayah
boundaries, and a dynamic programme picks one candidate per ayah so that the
gaps between them match the relative ayah lengths of reference reciters whose
timings are known (mp3quran.net, fetched by fetch_refs.py).

    uv run --with numpy python tools/align.py <audio-folder-url> <out.json> [surah ...]
    uv run --with numpy python tools/align.py --check <read-id> <audio-folder-url> [surah ...]
"""
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data/cache"
REFS = [123, 54, 31, 92, 30, 86]
RATE = 8000
FRAME = 0.02  # seconds per loudness frame
LEAD_IN = 0.15  # start playback this long before the reciter's voice returns
GRID = 0.5  # spacing of fallback boundary points, for ayahs joined without a pause

# cost weights
W_LEN = 10.0  # an ayah's length differing from what the references predict
W_INTRO = 0.4  # same, for the isti'adha/basmala before ayah 1, which varies more
W_POS = 0.5  # drifting from the proportional position
NO_INTRO = 1.0  # ayah 1 starting at the very first sound
WEAK = -1.2  # bonus (a penalty) for a fallback point that isn't a dip
BONUS = 1.0  # scale on how much a real pause is worth
W_INTRO_KNOWN = 4.0  # intro length differing from the reciter's own usual intro

# short-to-medium surahs used to learn how long a reciter's intro usually is
PROBE = [36, 50, 55, 56, 67, 71, 75, 78, 80, 87, 89, 93, 97, 100, 103, 108, 112, 114]


def load_refs(exclude=()):
    refs = []
    for read in REFS:
        if read in exclude:
            continue
        data = json.loads((ROOT / "data/refs" / f"{read}.json").read_text())
        refs.append({int(s): rows for s, rows in data.items()})
    return refs


def ref_shares(refs, surah):
    """Median share of the recording taken by the intro (index 0) and each ayah."""
    shares = []
    for ref in refs:
        seen = {}
        for ayah, start, end in ref[surah]:
            if ayah >= 1 and ayah not in seen:
                seen[ayah] = (start / 1000, end / 1000)
        n = max(seen)
        if sorted(seen) != list(range(1, n + 1)):
            continue
        starts = [seen[a][0] for a in range(1, n + 1)]
        lengths = [b - a for a, b in zip(starts, starts[1:])] + [seen[n][1] - starts[-1]]
        if min(lengths) <= 0:
            continue
        intro = max(starts[0] - 0.3, 0.0)  # recordings open with a little silence
        row = [intro] + lengths
        total = sum(row)
        shares.append([x / total for x in row])
    # a reference with a different ayah count has bad data for this surah; go with the majority
    counts = [len(s) for s in shares]
    usual = max(set(counts), key=counts.count)
    med = np.median(np.array([s for s in shares if len(s) == usual]), axis=0)
    return med / med.sum()


def loudness(url):
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".npy")
    if cached.exists():
        return np.load(cached)
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", url, "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"],
        capture_output=True, check=True,
    ).stdout
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    hop = int(RATE * FRAME)
    x = x[: len(x) // hop * hop].reshape(-1, hop)
    db = 20 * np.log10(np.sqrt((x ** 2).mean(axis=1) + 1e-6))
    np.save(cached, db)
    return db


def find_candidates(db):
    """Candidate ayah starts as (time_s, bonus) pairs, plus speech start and end.

    A candidate is a dip in loudness relative to the speech on both sides of it;
    deeper and longer dips earn a bigger bonus. Reverb means gaps are rarely
    silent, so depth is measured against the neighbouring peaks, not a fixed floor.
    """
    env = np.convolve(db, np.ones(5) / 5, mode="same")
    speech = np.percentile(env, 90)
    voiced = np.flatnonzero(env > speech - 20)
    first, last = voiced[0] * FRAME, (voiced[-1] + 1) * FRAME

    reach = int(1.0 / FRAME)
    pad = np.pad(env, reach, mode="edge")
    peak_l = windows(pad[:-reach], reach + 1).max(axis=1)[: len(env)]
    peak_r = windows(pad[reach:], reach + 1).max(axis=1)[: len(env)]
    depth = np.minimum(peak_l, peak_r) - env

    near = int(0.3 / FRAME)
    local_min = env <= windows(np.pad(env, near, mode="edge"), 2 * near + 1).min(axis=1)[: len(env)]

    dips = []
    for i in np.flatnonzero(local_min & (depth >= 8)):
        if i * FRAME <= first + 0.3 or i * FRAME >= last - 0.3:
            continue
        d = depth[i]
        lo = i
        while lo > 0 and depth[lo - 1] >= d / 2:
            lo -= 1
        hi = i
        while hi < len(env) - 1 and depth[hi + 1] >= d / 2:
            hi += 1
        width = (hi - lo + 1) * FRAME
        # the ayah starts where the voice comes back
        t = (hi + 1) * FRAME
        b = BONUS * (0.07 * d + 0.5 * math.log1p(width / 0.2))
        if dips and t - dips[-1][0] < 0.3:
            if b > dips[-1][1]:
                dips[-1] = (t, b)
        else:
            dips.append((t, b))
    grid = [(float(t), WEAK) for t in np.arange(first + GRID, last - 0.3, GRID)]
    return sorted(dips + grid), first, last


def align(shares, cands, first, last, intro=None):
    """Return the start time of every ayah (shares[0] is the intro).

    `intro` is this reciter's usual intro length in seconds, when known; it is
    then held to that length instead of the references' share.
    """
    n = len(shares) - 1
    span = last - first
    exp_len = shares * span
    w_intro = W_INTRO
    if intro is not None:
        rest = shares[1:] / shares[1:].sum()
        exp_len = np.concatenate([[intro], rest * max(span - intro, 1.0)])
        w_intro = W_INTRO_KNOWN
    exp_pos = first + np.concatenate([[0], np.cumsum(exp_len)[:-1]])  # exp_pos[k] = start of segment k
    t = np.array([first] + [c[0] for c in cands])
    bonus = np.array([0.0] + [c[1] for c in cands])
    win = max(30.0, 0.12 * span)

    # cost[j] = best cost with the latest placed ayah starting at node j
    # ayah 1 (segment 1): the intro runs from `first` to its start
    lo, hi = np.searchsorted(t, [exp_pos[1] - win, exp_pos[1] + win])
    cost = np.full(len(t), np.inf)
    for j in range(max(lo, 0), hi):
        if j == 0:
            c = NO_INTRO if exp_len[0] > 1.5 or intro is None else 0.0
        else:
            r = math.log((t[j] - first) / max(exp_len[0], 0.5))
            c = w_intro * r * r - bonus[j]
        cost[j] = c + W_POS * ((t[j] - exp_pos[1]) / win) ** 2
    back = []
    for k in range(2, n + 1):  # place the start of ayah k
        new = np.full(len(t), np.inf)
        arg = np.full(len(t), -1, dtype=np.int64)
        L = exp_len[k - 1]
        lo, hi = np.searchsorted(t, [exp_pos[k] - win, exp_pos[k] + win])
        for j in range(max(lo, 1), hi):
            p_lo, p_hi = np.searchsorted(t, [t[j] - 3.0 * L - 1.0, t[j] - max(0.33 * L, 0.6)], side="right")
            if p_hi <= p_lo:
                continue
            pc = cost[p_lo:p_hi]
            if not np.isfinite(pc).any():
                continue
            r = np.log((t[j] - t[p_lo:p_hi]) / L)
            c = pc + W_LEN * r * r
            m = int(np.argmin(c))
            new[j] = c[m] + W_POS * ((t[j] - exp_pos[k]) / win) ** 2 - bonus[j]
            arg[j] = p_lo + m
        cost = new
        back.append(arg)
    # the last ayah runs to the end of speech
    ok = np.flatnonzero(np.isfinite(cost) & (t < last - 0.3))
    r = np.log((last - t[ok]) / exp_len[n])
    j = int(ok[np.argmin(cost[ok] + W_LEN * r * r)])
    idx = [j]
    for arg in reversed(back):
        j = int(arg[j])
        idx.append(j)
    return [float(t[i]) for i in reversed(idx)]


# Al-Fatiha's basmala is its first ayah and At-Tawbah has none, so their intros
# aren't like the rest.
ODD_INTRO = {1, 9}


def run_surah(folder, surah, refs, intro=None):
    shares = ref_shares(refs, surah)
    cands, first, last = find_candidates(loudness(f"{folder}{surah:03d}.mp3"))
    starts = align(shares, cands, first, last, None if surah in ODD_INTRO else intro)
    return {"starts": [round(max(0.0, s - LEAD_IN), 2) for s in starts], "end": round(last, 2),
            "intro": starts[0] - first}


def typical_intro(folder, surahs, refs):
    """Median intro length over a first pass, ignoring the odd surahs."""
    lens = [run_surah(folder, s, refs)["intro"] for s in surahs if s not in ODD_INTRO]
    return float(np.median(lens)) if lens else None


def main(argv):
    if argv[0] == "--check":
        read, folder, surahs = int(argv[1]), argv[2], [int(s) for s in argv[3:]]
        truth = json.loads((ROOT / "data/refs" / f"{read}.json").read_text())
        refs = load_refs(exclude={read})
        intro = typical_intro(folder, PROBE, refs)
        print(f"typical intro {intro:.1f}s")
        errs = []
        for s in surahs:
            got = run_surah(folder, s, refs, intro)["starts"]
            real = {}
            for a, st, _ in truth[str(s)]:
                if a >= 1 and a not in real:
                    real[a] = st / 1000
            e = [abs(g - real[a + 1]) for a, g in enumerate(got)]
            errs += e
            print(f"surah {s:3d}: {len(e):3d} ayahs, median err {np.median(e):5.2f}s, "
                  f"within 1s {np.mean(np.array(e) < 1):4.0%}, within 3s {np.mean(np.array(e) < 3):4.0%}, "
                  f"worst {max(e):.1f}s", flush=True)
        errs = np.array(errs)
        print(f"ALL: median {np.median(errs):.2f}s, within 1s {np.mean(errs < 1):.0%}, "
              f"within 3s {np.mean(errs < 3):.0%}")
        return

    folder, out = argv[0], Path(argv[1])
    surahs = [int(s) for s in argv[2:]] or list(range(1, 115))
    refs = load_refs()
    result = json.loads(out.read_text()) if out.exists() else {}
    if "_intro" not in result:
        # only probe surahs this recording has (a partial set may lack some)
        result["_intro"] = typical_intro(folder, [p for p in PROBE if p in surahs] or PROBE, refs)
        print(f"typical intro {result['_intro']:.1f}s", flush=True)
    for s in surahs:
        if str(s) in result:
            continue
        result[str(s)] = run_surah(folder, s, refs, result["_intro"])
        out.write_text(json.dumps(result))
        print(f"surah {s} done ({len(result[str(s)]['starts'])} ayahs)", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
