# Qarafi Quran

Listen to Sheikh Abdullah Al-Qarafi ayah by ayah, with the Arabic, the Saheeh International translation, and tafsir in English from Ibn Kathir, al-Qurtubi and al-Tabari.

## Open it

Double-click `app/index.html`, or use the hosted copy on GitHub Pages. It needs an internet connection.

- **Long madd / Short madd** switches between the Sheikh's two recordings: mp3quran.net (all 114 surahs) and way2quran.com (59 surahs; its Maryam stops at ayah 64, so it is left out). Which one is slower changes from surah to surah, so **Long madd** plays whichever recording of that surah is longer and **Short madd** the shorter. Where only one recording exists, the switch is greyed out. Switching keeps your place in the surah.
- When a surah ends, the next one starts by itself, including on a phone with the screen off. The lock screen shows the surah, and its next/previous buttons change surah.
- **Swipe** the mushaf page right for the next page and left for the previous one.
- **Tap an ayah** to play from it. **Space** plays and pauses, and the **arrow keys** move between ayahs.
- **Repeat this ayah** (the player button marked 1, **Repeat this ayah** on an ayah, or the **R** key) loops one ayah until you tap it again.
- **Repeat** (in the player, or **Repeat range…** on an ayah) loops a range of ayahs a set number of times, or until you stop it, then carries on.
- **Translation only** (in the mushaf view) swaps the tafsir for just the Saheeh International translation of the ayah being recited, and it moves on with the recitation. **Show tafsir** switches back.
- **Follow the recitation** keeps the tafsir on whichever ayah is being recited. Turn it off to stay on one ayah.
- **Show the Arabic** puts the original under each translated paragraph of al-Qurtubi and al-Tabari.
- **Riwayat** compares other riwayat with Hafs, which is what the Sheikh recites. Tick any of the other 19, and every word they read differently gets a dotted underline. Tap the word to see who reads it which way, or open Quran.com's qira'at page for that ayah, which explains it in proper English.
- **Gems from this page** at the top of the tafsir lists the benefits (fawa'id) that *al-Mukhtasar fi al-Tafsir* draws from that page of the mushaf. Tafsir paragraphs where the scholar flags something as remarkable, a subtle point or a benefit (عجيب، لطيفة، نكتة، فائدة…) are marked **Noteworthy**. This is matched on those words, not on judgement.

## Where things come from

| What | Source |
|---|---|
| Recitation | mp3quran.net and way2quran.com, Abdullah Al-Qarafi, Hafs ʿan ʿĀṣim (one file per surah) |
| Arabic text, English translation | Quran.com API (Uthmani script, Saheeh International) |
| Ibn Kathir | Quran.com API, the English abridgement |
| al-Qurtubi, al-Tabari | Quran.com API in Arabic, translated by Google Translate when you open them |
| Qira'at differences | Tafsir Center database (the `tafsir-mcp` package), exported to `app/qiraat.js` |

al-Qurtubi and al-Tabari have no complete English translation, so the app machine-translates them. The wording will be rough in places, and names and technical terms are sometimes mistranslated. Check anything important against the Arabic.

## Ayah timings

Qarafi's recordings are whole surahs with no published ayah timings, so `tools/align.py` estimates them. It finds the pauses in each recording and picks the ones whose spacing best matches how long each ayah takes six other reciters whose timings are known. When it was tested on reciters with known timings, about 82% of ayah starts landed within a second. Most surahs did better than that, and Al-Fatiha and a few long surahs did worse.

If a highlight is early or late, tap **Ayah starts now** on that ayah (it appears while audio is playing) at the moment the Sheikh begins it. The fix is saved in your browser.

To rebuild the timings:

```
uv run --with numpy python tools/fetch_refs.py 123,54,31,92,30,86 data/refs
uv run --with numpy python tools/align.py https://cdn.mp3quran.net/audio/abdullah-qarafi/r1/ data/qarafi-timings.json
python3 tools/export_timings.py
```

The way2quran recording's timings come from the same tools, written to `data/long-timings-asr.json` (Whisper) and `data/long-timings.json` (pauses). `data/durations.json` holds each surah's length in both recordings. `export_timings.py` writes them all to `app/timings-w2.js`.

To rebuild the qira'at data (it downloads the 214 MB Tafsir Center database once):

```
uv run --with 'mcp<2' --with tafsir-mcp python -c "from tafsir.data_loader import get_db_path; get_db_path()"
python3 tools/export_qiraat.py
python3 tools/export_fawaid.py   # translates the fawa'id into English once; rerun if it stops on a rate limit
```

Five ayahs (2:181, 8:6, 13:37, 15:7, 37:130) have no colour coding, because the database splits their words differently from Quran.com.

`align.py --check <read-id> <folder-url> <surah…>` scores the method against a reciter whose real timings are known.
