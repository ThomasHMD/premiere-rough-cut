#!/usr/bin/env python3
"""Premiere guard: refuses an XML (or an imported sequence) that Premiere would display
wrongly. Called by `render-segments.py` BEFORE writing the delivered XML: an XML that fails is
never delivered. Can also be used on its own:

    python3 garde_premiere.py <sequence.xml>                       # before import
    python3 garde_premiere.py <sequence.xml> --projet <.prproj> [--sequence NAME]   # after import
    python3 garde_premiere.py <sequence.xml> --base-editor <.prproj|.xml> [--sequence-editor NAME]
        [--decalage T=D ...] [--ignorer NAME ...] [--rush NAME ...] [--retraits-voulus removals.json]   # reworked version
        [--livre-precedent <my previous delivery.xml>]   # tells THEIR additions, THEIR version and MINE apart
    python3 garde_premiere.py <sequence.xml> --verdict <review.md>   # the reviewer's verdict on THIS file
    python3 garde_premiere.py --self-test

Exit code 1 on the slightest defect. Each rule comes from a delivered file that came out wrong:

- ORDER. In each track, clips are listed in chronological order and do not overlap.
  Premiere keeps the file order and uses it as an index: an out-of-order clip becomes a
  GHOST (it shows in the picture but not on the timeline, it cannot be seen or cut, and it
  vanishes or jumps when you zoom). Typical case: white mattes appended after the b-rolls
  on V2, wrongly diagnosed as a 29.97 bug.
- FILES. Each <file> is defined in full exactly once, at its first appearance, and tells
  the truth about the media (ffprobe: frame rate, frame count, dimensions). A lying <file>
  gives a black clip on playback.
- DURATION. A clip does not ask for more than its media holds (more than one frame beyond =
  black or a frozen frame at the end of the clip).
- FRAME RATE. A clip of 29.97 media whose <in> is counted at a flat 30 (clip rate ntsc FALSE)
  is refused as soon as the gap exceeds 1.5 frames (in point beyond about 50 s), with or
  without an edit map.
- SYNC POINT. A clip of the rush (zoom on its camera) shows the picture of its own edit at
  the same instant (<rush>_timeline.json): Premiere reads <in> in the media's real rate.
- SOUNDS. Each sound effect falls during a visible element that matches it: a sound with no
  picture (element deleted, hidden, or ghost) is an error, not a detail. The live sound of a
  filmed shot (same file as a video clip of the sequence: the voice of the camera in a
  Tella-style edit) is not a sound effect: it keeps going under a full-screen card.
- HIDDEN. An element covered by more than half by an opaque element on a higher track is not
  seen: its screen time and its sound effect are wrong. V1 (the continuous clip) is exempt.
- GAP. No frame without video over the union of the tracks: the video of the clip stays
  CONTINUOUS on V1, under every b-roll and scene.
- B-ROLL TWICE. No file of the Brolls/ folder is placed twice in the sequence. Wipes, which do
  come back, live in "... - rendus/" and are not concerned.
- SHORT PHOTO. A still image (jpg, png) placed as a clip stays at least 3 s.
- LOST EDITOR WORK (option `--base-editor`). Every clip of THE EDITOR'S sequence (any track, video
  and sound) that is neither the clip being edited nor a file of a "... - rendus/" folder (which we
  regenerate) must be found again in the delivered XML (same media, start within 0.5 s after the
  `--decalage T=D` realignment), otherwise the guard fails with a list sorted by kind (social
  networks, subscribe button, outro, MOGRT, music, sounds). Removals: `--retraits-voulus
  removals.json` ({media: reason}), written by whoever supervises the job, never by the one who
  builds the XML; every removal is printed ("DECLARED REMOVAL").
  `--livre-precedent <xml>`: the editor's sequence minus my previous delivery = THEIR ADDITIONS
  (untouchable); a clip of mine that they moved or trimmed = THEIR VERSION (untouchable, duration
  included); a clip of mine left as is = MINE (removing it must be declared in `--retraits-voulus`,
  otherwise "MY CLIP, UNDECLARED REMOVAL": leaving it untouched counts as approval).
- EDITOR'S BASE REQUIRED. If the .prproj (option `--projet`, or the only .prproj at the root of the
  video folder) holds a sequence named like a previous delivery (the name of an XML already
  delivered in Illustration/ or Illustration/_travail/, or the name of its sequence), the guard fails
  until `--base-editor` is given. Only when the checked XML sits in an `Illustration/` folder.
- ONE DELIVERABLE (command line only). A single .xml at the root of the Illustration folder of the
  checked XML; everything else goes to `_travail/` or to the trash. Same condition: an XML written
  next to the clip is not concerned.
- VERDICT (`--verdict <file>`). The reviewer writes a small file: line 1 `VERDICT: OK` or
  `VERDICT: TO FIX`, line 2 `sha256: <hash of the reviewed XML>`. Refused if the file is missing,
  if the verdict is not OK, or if the hash is not the one of the checked XML ("STALE REVIEW").
- CLOUD SYNC. No conflict copy next to a media file: a sync service can restore an old version of
  a file and rename the good one "conflicted copy". Premiere would read the old one.
- PROJECT (after import): the clip lists of the imported sequence are sorted
  (`prproj_lib.check_track_order`), and every clip of the XML is in its place.
"""
from __future__ import annotations

import argparse
import functools
import importlib.util
import json
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

TICKS = 254_016_000_000
OPAQUE_EXT = {".mp4", ".m4v", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}
STILL_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}


def _rate(el) -> float:
    tb = int(el.findtext("rate/timebase") or 30)
    return tb * 1000 / 1001 if (el.findtext("rate/ntsc") or "").upper() == "TRUE" else float(tb)


@functools.lru_cache(maxsize=None)
def _probe(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,r_frame_rate,nb_frames,width,height,sample_rate,channels",
                          "-show_entries", "format=duration", "-of", "json", path],
                         capture_output=True, text=True)
    if out.returncode:
        return {}
    d = json.loads(out.stdout)
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    return {"dur": float(d.get("format", {}).get("duration") or 0), "v": v, "a": a}


def _path(file_el) -> Path | None:
    u = file_el.findtext("pathurl")
    if not u:
        return None
    return Path(urllib.parse.unquote(u.replace("file://localhost", "", 1).replace("file://", "", 1)))


def _items(track):
    """Clips of a track in file order (clipitem and generatoritem)."""
    return [c for c in track if c.tag in ("clipitem", "generatoritem")]


def _clips(seq, kind):
    out = []
    for ti, tr in enumerate(seq.findall(f"media/{kind}/track"), 1):
        out.append([(c, int(c.findtext("start")), int(c.findtext("end"))) for c in _items(tr)])
    return out


RX_CONFLIT = re.compile(r"conflicted copy|copie en conflit", re.I)   # fr-ok (sync tools name these copies in the system language)


def valider_xml(xml_path: Path) -> list[str]:
    err: list[str] = []
    try:
        root = ET.parse(xml_path).getroot()
    except ET.ParseError as e:
        return [f"XML unreadable: {e}"]
    seqs = root.findall(".//sequence")
    if len(seqs) != 1:
        return [f"{len(seqs)} sequences in the file (one expected)"]
    seq = seqs[0]
    fps = _rate(seq)
    one = 1 / fps

    # Files: full definition at first appearance, only once
    files, seen = {}, set()
    for f in root.iter("file"):
        fid = f.get("id")
        full = f.find("pathurl") is not None or f.find("mediaSource") is not None
        if fid not in seen:
            seen.add(fid)
            if not full:
                err.append(f"FILES: {fid} referenced before being defined")
        elif full:
            err.append(f"FILES: {fid} defined twice")
        if full:
            files[fid] = f

    # cloud sync: a conflict copy next to a media file = the media file may be the old one
    dossiers = {p.parent for p in (_path(f) for f in files.values()) if p} | {Path(xml_path).resolve().parent}
    for d in sorted(dossiers):
        for c in sorted(c for c in d.glob("*") if RX_CONFLIT.search(c.name)):
            err.append(f"CLOUD SYNC: conflict copy {c.name} in {d.name}/: the version in place may "
                       f"be the old one, compare dates first")

    # Truth about the media
    for fid, f in files.items():
        p = _path(f)
        if p is None:
            continue
        if not p.exists():
            err.append(f"FILES: {p.name} not found on disk")
            continue
        m = _probe(str(p))
        if p.suffix.lower() in STILL_EXT or not m:
            continue
        if m["v"] and f.find("media/video") is not None:
            num, den = (int(x) for x in m["v"]["r_frame_rate"].split("/"))
            real = num / den
            if abs(_rate(f) - real) > 0.01:
                err.append(f"FILES: {p.name} declared at {_rate(f):.3f} fps, actual {real:.3f}")
            nb = int(m["v"].get("nb_frames") or 0) or round(m["dur"] * real)
            dec = f.findtext("duration")
            if dec and abs(int(dec) - nb) > 1:
                err.append(f"FILES: {p.name} declared {dec} frames, actual {nb}")
            w, h = f.findtext("media/video/samplecharacteristics/width"), f.findtext("media/video/samplecharacteristics/height")
            if w and (int(w), int(h)) != (int(m["v"]["width"]), int(m["v"]["height"])):
                err.append(f"FILES: {p.name} declared {w}x{h}, actual {m['v']['width']}x{m['v']['height']}")

    def fichier(c):
        fe = c.find("file")
        return files.get(fe.get("id")) if fe is not None else None

    def nom(c):
        f = fichier(c)
        p = _path(f) if f is not None else None
        return p.name if p else (c.findtext("name") or "?")

    # Order, bounds, duration asked of the media
    for kind, label in (("video", "V"), ("audio", "A")):
        for k, items in enumerate(_clips(seq, kind), 1):
            prev = None
            for c, s, e in items:
                if e <= s:
                    err.append(f"BOUNDS: {label}{k} {nom(c)} end {e} <= start {s}")
                if prev and s < prev[1]:
                    quoi = "out of order vs" if s < prev[0] else "overlaps"
                    err.append(f"ORDER: {label}{k} {nom(c)} at {s / fps:.2f} s {quoi} {nom(prev[2])} "
                               f"({prev[0] / fps:.2f}-{prev[1] / fps:.2f} s): ghost clip in Premiere")
                prev = (s, e, c) if not prev or e >= prev[1] else prev
                f = fichier(c)
                p = _path(f) if f is not None else None
                if c.tag != "clipitem" or p is None or p.suffix.lower() in STILL_EXT or not p.exists():
                    continue
                m = _probe(str(p))
                ti = c.findtext("pproTicksIn")
                debut = int(ti) / TICKS if ti else int(c.findtext("in") or 0) / fps
                besoin = debut + (e - s) / fps
                if m and besoin > m["dur"] + 0.001:
                    err.append(f"DURATION: {label}{k} {nom(c)} at {s / fps:.2f} s needs {besoin:.2f} s, "
                               f"the media is {m['dur']:.2f}")

    # B-ROLL TWICE and SHORT PHOTO
    emplois = {}
    for k, items in enumerate(_clips(seq, "video"), 1):
        for c, s_, e_ in items:
            f = fichier(c)
            p = _path(f) if f is not None else None
            if p is None:
                continue
            if p.parent.name == "Brolls":
                emplois.setdefault(p.name, []).append(s_ / fps)
            if p.suffix.lower() in STILL_EXT and (e_ - s_) / fps < 3.0 - 0.05:
                err.append(f"SHORT PHOTO: V{k} {p.name} at {s_ / fps:.2f} s only stays {(e_ - s_) / fps:.2f} s (minimum 3 s)")
    for n_, l_ in emplois.items():
        if len(l_) > 1:
            err.append(f"B-ROLL TWICE: {n_} at " + ", ".join(f"{x:.2f} s" for x in l_))

    # Hidden by an opaque element on a higher track
    vids = _clips(seq, "video")
    opaques = []
    for k, items in enumerate(vids, 1):
        for c, s, e in items:
            f = fichier(c)
            p = _path(f) if f is not None else None
            alpha = (c.findtext("alphatype") or "none") != "none"
            if c.tag == "generatoritem" or (p and p.suffix.lower() in OPAQUE_EXT and not alpha):
                opaques.append((k, s, e))

    def visible(k, s, e):
        cov = sorted((max(s, a), min(e, b)) for kk, a, b in opaques if kk > k and a < e and b > s)
        tot, cur = 0, s
        for a, b in cov:
            if b > cur:
                tot += b - max(a, cur)
                cur = b
        return 1 - tot / (e - s)

    for k, items in enumerate(vids, 1):
        if k == 1:
            continue   # V1 is the background (the continuous clip): hidden by design under full shots; see GAP
        for c, s, e in items:
            v = visible(k, s, e)
            if v < 0.5:
                err.append(f"HIDDEN: V{k} {nom(c)} at {s / fps:.2f} s is only {v:.0%} visible "
                           f"(covered by an opaque higher track)")

    # GAP: no frame without video over the union of the tracks (a one-frame black at the join of two pieces, a b-roll
    # shorter than planned under which the clip had been removed). Only opaque elements count.
    cov = sorted((s, e) for items in vids for c, s, e in items
                 if (c.findtext("alphatype") or "none") == "none")
    if cov and vids and vids[0]:   # without the clip on V1 (--no-rush: V1 is for the editor's cut), nothing to guarantee
        debut = min(s for s, _ in cov)
        fin = max(e for _, e in cov)
        trous, cur = [], 0
        for s, e in cov:
            if s > cur:
                trous.append((cur, s))
            cur = max(cur, e)
        if debut > 0:
            trous.insert(0, (0, debut))
        if trous:
            n = sum(b - a for a, b in trous)
            err.append(f"GAP: {n} frame(s) without video over the union of the tracks; first gaps " +
                       ", ".join(f"{a / fps:.2f}-{b / fps:.2f} s" for a, b in trous[:6]))

    # Each sound effect falls during a visible element that matches it
    tous = [(k, c, s, e, nom(c)) for k, items in enumerate(vids, 1) for c, s, e in items]
    filmes = {c.find("file").get("id") for _, c, _, _, _ in tous if c.find("file") is not None}
    for k, items in enumerate(_clips(seq, "audio"), 1):
        for c, s, e in items:
            if c.find("file") is not None and c.find("file").get("id") in filmes:
                continue   # live sound of a filmed shot, not a sound effect
            if (c.get("id") or "").startswith("rush_a"):
                continue   # its voice laid by render-segments (raw rush or processed WAV), not a sound effect
            n = nom(c)
            m = re.match(r"ANIM-(S|SC)-(.+)-son\.wav$", n)
            if m:
                cible = (lambda x: x.startswith(f"ANIM-S-{m.group(2)}.")) if m.group(1) == "S" else \
                        (lambda x: x == f"{m.group(2)}.mp4")
                cands = [t for t in tous if cible(t[4])]
            else:   # default sound of a type (lower third, photo): laid at the start of its element
                cands = [t for t in tous if abs(t[2] - s) <= 2]
            ok = [t for t in cands if t[2] - 2 <= s < t[3] and visible(t[0], t[2], t[3]) >= 0.5]
            if not ok:
                err.append(f"SOUNDS: A{k} {n} at {s / fps:.2f} s falls on no visible element "
                           f"that matches it")
    # SYNC POINT: a clip of the rush laid on its sequence (zooms of the long video) shows the picture of ITS edit at the
    # same instant. Premiere reads <in> in the media's REAL rate: counted at a flat 30 on a 29.97 rush, a zoom
    # started 0.74 s too late and showed a cut passage. Map: <rush>_timeline.json.
    for items in vids:
        for c, s0, e0 in items:
            f = fichier(c)
            p = _path(f) if f is not None else None
            if not p or c.tag != "clipitem":
                continue
            # FRAME RATE, no map: <in> counted at a flat 30 (clip rate FALSE) on 29.97 media shifts the picture by 0.1%
            # of the in point; beyond 1.5 frames (in point > about 50 s) it is visible (up to 0.84 s on a reel).
            if f.findtext("rate/ntsc") == "TRUE" and c.findtext("rate/ntsc") == "FALSE":
                n_in = int(c.findtext("in"))
                if n_in / _rate(f) - n_in / _rate(c) > 1.5 / _rate(f):
                    err.append(f"FRAME RATE: {p.name} at {s0 / fps:.2f} s: <in> {n_in} counted at {_rate(c):g} fps on {_rate(f):.3f} "
                               f"media: Premiere will read {(n_in / _rate(f) - n_in / _rate(c)) * 1000:+.0f} ms further")
            carte = p.with_name(p.stem + "_timeline.json")
            if not carte.exists():
                continue
            tl = [x for x in json.loads(carte.read_text()) if x.get("media", p.name) == p.name]
            # the map describes ITS edit, left on its V1 (empty in the XML): a sequence that carries the rush itself
            # on V1 (a reel we edited) has its own edit and is not read against it
            if any(fichier(x) is not None and _path(fichier(x)) == p for x, _, _ in (vids[0] if vids else [])):
                continue
            t = s0 / fps
            # a zoom starting exactly on one of its cuts falls in both clips (the cut rounded to within 0.1 ms):
            # it belongs to the clip that STARTS there (otherwise refused with a large offset, the previous clip taken as its own)
            cands = [x for x in tl if x["seq_in"] - one / 2 <= t < x["seq_out"]]
            clip = max(cands, key=lambda x: x["seq_in"]) if cands else None
            if clip is None:
                err.append(f"SYNC POINT: {p.name} at {t:.2f} s outside its edit")
                continue
            lu = int(c.findtext("in")) / _rate(f)
            voulu = clip["src_in"] + t - clip["seq_in"]
            if abs(lu - voulu) > 1.5 / _rate(f):
                err.append(f"SYNC POINT: {p.name} at {t:.2f} s: Premiere will read the source at {lu:.2f} s, its edit shows {voulu:.2f} s "
                           f"({(lu - voulu) * 1000:+.0f} ms)")
            if lu + (e0 - s0) / fps > clip["src_out"] + one:
                err.append(f"SYNC POINT: {p.name} at {t:.2f} s runs past its edit clip (cuts at {clip['seq_out']:.2f} s)")

    last = max((e for items in vids + _clips(seq, "audio") for _, _, e in items), default=0)
    if int(seq.findtext("duration") or 0) < last:
        err.append(f"BOUNDS: sequence of {seq.findtext('duration')} frames, last clip at {last}")
    return err


def valider_projet(prproj: Path, xml_path: Path, sequence: str | None = None) -> list[str]:
    """After import: does the sequence have ghost clips, and is every clip of the XML in
    its place? (The editor's additions are allowed: only order and absence count.)"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import prproj_lib as P
    root, by_id, by_uid = P.load(prproj)
    xr = ET.parse(xml_path).getroot()
    xseq = xr.find(".//sequence")
    name = sequence or xseq.findtext("name")
    seqs = [s for s in root.iter("Sequence") if s.findtext("Name") == name]
    if not seqs:
        return [f"PROJECT: sequence {name} missing from {prproj.name}"]
    err = []
    spec = __import__("importlib.util").util.spec_from_file_location(
        "tl", Path(__file__).resolve().parent / "timeline-from-prproj.py")
    tl = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(tl)
    fps = _rate(xseq)
    files = {f.get("id"): _path(f) for f in xr.iter("file") if f.find("pathurl") is not None}
    pistes = tl.video_tracks(seqs[0], by_id, by_uid)
    for k, items in enumerate(pistes, 1):
        st = []
        for it in items:
            h = it
            for tag in ("ClipTrackItem", "TrackItem"):
                n = h.find(tag)
                if n is not None:
                    h = n
            st.append(int(h.findtext("Start") or 0))
        inv = sum(1 for a, b in zip(st, st[1:]) if b < a)
        if inv:
            err.append(f"PROJECT: V{k} of {name} has {inv} out-of-order clip(s) = ghosts (invisible on the timeline)")
    for start, n in P.check_track_order(root):
        err.append(f"PROJECT: a list of {n} clips (start {start / TICKS:.2f} s) is not sorted/numbered "
                   f"in {prproj.name} (prproj_lib.check_track_order)")
    xv = _clips(xseq, "video")
    for k, items in enumerate(xv, 1):
        have = [tl.clip_info(i, by_id, by_uid) for i in (pistes[k - 1] if k <= len(pistes) else [])]
        for c, s, e in items:
            p = files.get(c.find("file").get("id")) if c.find("file") is not None else None
            n = p.name if p else c.findtext("name")
            if not any(h and h[4] == n and abs(h[0] - s / fps) < 1.5 / fps for h in have):
                err.append(f"PROJECT: V{k} {n} at {s / fps:.2f} s missing from the imported sequence")
    return err


# --- LOST EDITOR WORK ---------------------------------------------------------------------------------------------------

TOL_BASE = 0.5   # seconds: tolerated start offset between the editor's sequence (realigned) and the delivered XML

NATURES = [   # (kind, pattern on the media name or path), first match wins
    ("social networks", r"r[ée]seaux|social|facebook|instagram|threads|tiktok|linkedin|twitter|youtube-logo|\bfb\b|\binsta\b"),  # fr-ok
    ("subscribe", r"abonn|subscribe|s.?abonner|cloche|\bbell\b"),
    ("outro", r"outro|fin-de-video|end-?screen|generique"),
    ("sounds", r"click|clic\b|-son\.wav$|sfx|bruitage|whoosh"),
    ("music", r"music|musique|\.mp3$|\.m4a$|\.aif+$|bande-?son|piste-sonore"),
    ("MOGRT", r"\.mogrt$|\.aegraphic$"),
    ("sounds", r"\.wav$"),
]


def _nature_mogrt(chemin: str) -> str | None:
    """A Premiere title saved as an untitled .aegraphic does not say what it is: read the file names inside its archive."""
    import zipfile
    try:
        with zipfile.ZipFile(chemin) as z:
            noms = " ".join(z.namelist()).lower()
    except (OSError, zipfile.BadZipFile):
        return None
    if "social" in noms:
        return "social networks"
    if "abonn" in noms or "subscribe" in noms:
        return "subscribe"
    return None


def nature(c: dict) -> str:
    texte = ((c.get("chemin") or "") + " " + c["media"]).lower()
    if texte.strip().endswith(".aegraphic") and c.get("chemin"):
        n = _nature_mogrt(c["chemin"])
        if n:
            return n
    for n, motif in NATURES:
        if re.search(motif, texte):
            return n
    return "other"


def clips_xml(xml_path: Path) -> list[dict]:
    """Every clip (video and audio) of an FCP7 XML, same shape as `timeline-from-prproj.toutes_pistes` (seconds)."""
    root = ET.parse(xml_path).getroot()
    seq = root.find(".//sequence")
    fps = _rate(seq)
    files = {f.get("id"): _path(f) for f in root.iter("file") if f.find("pathurl") is not None}
    out = []
    for kind, g in (("video", "V"), ("audio", "A")):
        for k, tr in enumerate(seq.findall(f"media/{kind}/track"), 1):
            for c in tr:
                if c.tag != "clipitem" or int(c.findtext("start") or -1) < 0:
                    continue
                fe = c.find("file")
                p = files.get(fe.get("id")) if fe is not None else None
                out.append({"piste": f"{g}{k}", "debut": int(c.findtext("start")) / fps, "fin": int(c.findtext("end")) / fps,
                            "media": p.name if p else (c.findtext("name") or "?"), "chemin": str(p) if p else None})
    return out


def clips_editor_base(base: Path, sequence: str | None) -> list[dict]:
    if base.suffix.lower() == ".xml":
        return clips_xml(base)
    spec = importlib.util.spec_from_file_location("tl", Path(__file__).resolve().parent / "timeline-from-prproj.py")
    tl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tl)
    root, by_id, by_uid = tl.load(base)
    seqs = [s for s in root.iter("Sequence") if s.findtext("Name") == sequence]
    if len(seqs) != 1:
        raise SystemExit(f"LOST EDITOR WORK: sequence {sequence!r}: {len(seqs)} found in {base.name} "
                         f"(--sequence-editor NAME)")
    return tl.toutes_pistes(seqs[0], by_id, by_uid)


TOL_PREC = 0.1      # s: tolerated start and duration gap between my previous delivery and the editor's sequence ("left as is")
MIN_DECALAGE = 3    # one same offset shared by 3 clips or more = a ripple (insert added), not a move made by hand

def decalages_communs(base: list[dict], precedent: list[dict]) -> set[float]:
    """Offsets (the editor's sequence minus my previous delivery) shared by 3 clips or more: an added insert, a cut...
    Measured on media present exactly ONCE on each side (no ambiguity in pairing), renders included."""
    nb: dict[str, list[dict]] = {}
    np_: dict[str, list[dict]] = {}
    for c in base:
        nb.setdefault(c["media"], []).append(c)
    for x in precedent:
        np_.setdefault(x["media"], []).append(x)
    compte: dict[float, int] = {}
    for m, cb in nb.items():
        cp = np_.get(m, [])
        if len(cb) == 1 and len(cp) == 1 and abs((cb[0]["fin"] - cb[0]["debut"]) - (cp[0]["fin"] - cp[0]["debut"])) <= TOL_PREC:
            d = round(cb[0]["debut"] - cp[0]["debut"], 1)
            compte[d] = compte.get(d, 0) + 1
    return {d for d, n in compte.items() if n >= MIN_DECALAGE} | {0.0}


def classer_clips(base: list[dict], precedent: list[dict], tous_base: list[dict] | None = None,
                  tous_precedent: list[dict] | None = None) -> dict[int, str]:
    """For each clip of the editor's sequence (index in `base`): "added" (not in my previous delivery), "their version"
    (a clip of mine that they moved or trimmed) or "mine" (left as is, the ripple of an insert included: an offset
    shared by 3 clips or more is not a manual move). `tous_*`: the whole sequences (renders included), to measure the
    shared offsets."""
    partages = decalages_communs(tous_base or base, tous_precedent or precedent)

    def ecart(c, x):   # gap to the closest shared offset
        return min(abs((c["debut"] - x["debut"]) - d) for d in partages)
    libres = set(range(len(precedent)))
    out: dict[int, str] = {}
    ordre = sorted(range(len(base)), key=lambda i: base[i]["debut"])
    for i in ordre:   # 1) left as is: same media, same duration, at the shared offset
        c = base[i]
        cands = [(ecart(c, precedent[j]), j) for j in libres if precedent[j]["media"] == c["media"]
                 and abs((c["fin"] - c["debut"]) - (precedent[j]["fin"] - precedent[j]["debut"])) <= TOL_PREC
                 and ecart(c, precedent[j]) <= TOL_PREC]
        if cands:
            libres.discard(min(cands)[1])
            out[i] = "mine"
    for i in ordre:   # 2) same media, elsewhere or trimmed: their version; 3) otherwise: their addition
        if i in out:
            continue
        c = base[i]
        cands = [(abs(c["debut"] - precedent[j]["debut"]), j) for j in libres if precedent[j]["media"] == c["media"]]
        if cands:
            libres.discard(min(cands)[1])
            out[i] = "their version"
        else:
            out[i] = "added"
    return out


def travail_perdu(livre: list[dict], base: list[dict], decalages: list[tuple[float, float]] = (), ignorer=(), rush=(),
                  retraits: dict | None = None, precedent: list[dict] | None = None, infos: list[str] | None = None) -> list[str]:
    """Clips of the editor's sequence (`base`) that are not in the delivered XML (`livre`). List of errors, grouped by kind.
    With `precedent` (my previous delivery): only THEIR ADDITIONS and THEIR VERSION are untouchable; MINE missing fails
    unless declared in `retraits` ("MY CLIP, UNDECLARED REMOVAL"). `infos` receives every "DECLARED REMOVAL"."""
    retraits = retraits or {}
    infos = infos if infos is not None else []
    # the clip being edited: a media placed in 5 pieces or more on V1/A1, plus those given by name
    compte: dict[str, int] = {}
    for c in base:
        if c["piste"] in ("V1", "A1"):
            compte[c["media"]] = compte.get(c["media"], 0) + 1
    rushs = {m for m, n in compte.items() if n >= 5} | set(rush)

    def exclu(c):
        ch = (c.get("chemin") or "").replace("\\", "/")
        return (c["media"] in rushs or Path(ch).parent.name.lower().endswith(" - rendus")
                or any(i in c["media"] for i in ignorer))

    def decale(t):
        return t + sum(d for T, d in decalages if t >= T - 1e-6)

    classes = {}
    if precedent is not None:
        utiles = [i for i, c in enumerate(base) if not exclu(c)]
        sous = classer_clips([base[i] for i in utiles], [x for x in precedent if not exclu(x)], base, precedent)
        classes = {utiles[k]: v for k, v in sous.items()}

    dispo = list(livre)
    perdus = []
    utilises: dict[str, int] = {}
    for idx, c in sorted(enumerate(base), key=lambda ic: (ic[1]["debut"], ic[1]["piste"])):
        if exclu(c):
            continue
        t = decale(c["debut"])
        cl = classes.get(idx)
        cands = []
        for j, x in enumerate(dispo):
            if x["media"] != c["media"] or abs(x["debut"] - t) > TOL_BASE:
                continue
            if cl == "their version" and abs((x["fin"] - x["debut"]) - (c["fin"] - c["debut"])) > TOL_BASE:
                continue   # their trim was not carried over: their version is wanted, not mine
            cands.append((abs(x["debut"] - t), j))
        if cands:
            dispo.pop(min(cands)[1])
            continue
        raison = retraits.get(c["media"])
        if raison:
            utilises[c["media"]] = utilises.get(c["media"], 0) + 1
            continue
        if cl == "mine":
            perdus.append((nature(c), c, t, "mine"))
            continue
        perdus.append((nature(c), c, t, cl))
    for m, r in retraits.items():
        n = utilises.get(m, 0)
        infos.append(f"DECLARED REMOVAL: {m}: {r} ({n} matching clip(s) absent from the XML)")
    err = []
    ordre = list(dict.fromkeys(n for n, _ in NATURES)) + ["other"]
    titres = {"added": " (THEIR ADDITIONS)", "their version": " (THEIR VERSION)",
              "mine": " (MY CLIP, UNDECLARED REMOVAL: declare it in the --retraits-voulus file, or put it back)", None: ""}
    for cl in ("added", "their version", "mine", None):
        for n in ordre:
            lot = [(c, t) for nn, c, t, k in perdus if nn == n and k == cl]
            if not lot:
                continue
            err.append(f"LOST EDITOR WORK{titres[cl]}: {n}: {len(lot)} clip(s) of the editor's sequence absent from the delivered XML")
            for c, t in lot[:25]:
                err.append(f"    {c['piste']} {c['media']} at {c['debut']:.2f} s in their sequence (expected around {t:.2f} s in the XML)")
            if len(lot) > 25:
                err.append(f"    ... and {len(lot) - 25} more")
    return err


def _lire_retraits(p: Path | None) -> dict:
    if not p:
        return {}
    d = json.loads(p.read_text())
    if isinstance(d, list):
        d = {x["media"]: x.get("raison", "") for x in d}
    vides = [m for m, r in d.items() if not str(r).strip()]
    if vides:
        raise SystemExit(f"--retraits-voulus: a reason is required for {', '.join(vides)}")
    return d


# --- VERDICT, ONE DELIVERABLE, EDITOR'S BASE REQUIRED -------------------------------------------------------------------

def verifier_verdict(verdict: Path | None, xml_path: Path) -> list[str]:
    """The reviewer wrote: line 1 `VERDICT: OK` or `VERDICT: TO FIX`, line 2 `sha256: <hash of the reviewed XML>`."""
    import hashlib
    if verdict is None or not Path(verdict).exists():
        return [f"VERDICT: review file missing ({verdict}): no delivery without the reviewer's verdict on this file"]
    lignes = [l.strip() for l in Path(verdict).read_text(encoding="utf-8-sig").splitlines() if l.strip()]
    m1 = re.match(r"VERDICT\s*:\s*(.+)$", lignes[0], re.I) if lignes else None
    if not m1:
        return ['VERDICT: the first line must be "VERDICT: OK" or "VERDICT: TO FIX"']
    err = []
    if m1.group(1).strip().upper() != "OK":
        err.append(f"VERDICT: \"{m1.group(1).strip()}\" (\"OK\" is required): fix, then get it reviewed again")
    m2 = re.match(r"sha256\s*:\s*([0-9a-fA-F]{64})\s*$", lignes[1]) if len(lignes) > 1 else None
    if not m2:
        err.append('VERDICT: the second line must be "sha256: <hash of the reviewed XML>"')
        return err
    reel = hashlib.sha256(Path(xml_path).read_bytes()).hexdigest()
    if m2.group(1).lower() != reel:
        err.append(f"STALE REVIEW: the review is about hash {m2.group(1)[:12]}..., the checked XML is "
                   f"{reel[:12]}...: the file changed since, get it reviewed again")
    return err


def dossier_illustration(xml_path: Path) -> Path:
    x = Path(xml_path).resolve()
    return next((d for d in x.parents if d.name == "Illustration"), x.parent)


def un_seul_livrable(xml_path: Path) -> list[str]:
    ill = dossier_illustration(xml_path)
    if ill.name != "Illustration":
        return []   # no Illustration/ folder: the XML sits next to the clip, with the rough cut's
    xmls = sorted(p for p in ill.glob("*.xml") if not p.name.startswith("."))
    if len(xmls) != 1:
        return [f"ONE DELIVERABLE: {len(xmls)} .xml at the root of {ill.name}/ ({', '.join(p.name for p in xmls) or 'none'}): "
                f"only one, the rest goes to _travail/ or to the trash"]
    if not xmls[0].samefile(xml_path):
        return [f"ONE DELIVERABLE: the .xml at the root of {ill.name}/ is {xmls[0].name}, not the checked XML "
                f"({Path(xml_path).name})"]
    return []


def livraisons_precedentes(xml_path: Path) -> set[str]:
    """Delivery names: the name of every other XML of Illustration/ and Illustration/_travail/, and the name of its sequence."""
    ill = dossier_illustration(xml_path)
    noms = set()
    if ill.name != "Illustration":
        return noms
    for d in (ill, ill / "_travail"):
        for p in d.glob("*.xml"):
            if p.name.startswith(".") or p.samefile(xml_path):
                continue
            try:
                n = ET.parse(p).getroot().findtext(".//sequence/name")
            except ET.ParseError:
                n = None
            for nom in (p.stem, n):
                if nom:
                    noms.add(nom)
                    noms.add(re.sub(r"\s+[Vv]\d+$", "", nom))   # "12 Illustration V2": the delivery before was "12 Illustration"
    return noms


def _module_timeline():
    spec = importlib.util.spec_from_file_location("tl", Path(__file__).resolve().parent / "timeline-from-prproj.py")
    tl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tl)
    return tl


def sequences_projet(prproj: Path) -> list[str]:
    tl = _module_timeline()
    root, _, _ = tl.load(prproj)
    return sorted({s.findtext("Name") for s in root.iter("Sequence") if s.findtext("Name")})


def projets_du_dossier(xml_path: Path) -> list[Path]:
    """The .prproj files at the root of the video folder (the parent of Illustration/)."""
    video = dossier_illustration(xml_path).parent
    return sorted(p for p in video.glob("*.prproj") if not p.name.startswith("."))


def base_exigee(sequences: list[str], livraisons: set[str]) -> list[str]:
    """Project sequences named like a previous delivery: the editor's version exists, their base is required."""
    return [n for n in sequences if n in livraisons]


def verifier_base_exigee(xml_path: Path, projets: list[Path]) -> list[str]:
    liv = livraisons_precedentes(xml_path)
    err = []
    for pr in projets:
        try:
            trouvees = base_exigee(sequences_projet(pr), liv)
        except Exception as e:   # unreadable project: say so, never let it pass silently
            err.append(f"EDITOR'S BASE: {pr.name} unreadable ({e}): cannot tell whether it holds their version")
            continue
        if trouvees:
            err.append(f"EDITOR'S BASE REQUIRED: {pr.name} holds the sequence \"{trouvees[0]}\", the name of a previous delivery: "
                       f"it was imported and reworked. Run again with --base-editor {pr.name} --sequence-editor \"{trouvees[0]}\"")
    return err


def _self_test() -> int:
    import hashlib
    import tempfile
    resultats = []

    def verifie(nom, ok):
        resultats.append(ok)
        print(("  OK    " if ok else "  FAIL  ") + nom)

    def c(piste, debut, fin, media, chemin=None):
        return {"piste": piste, "debut": debut, "fin": fin, "media": media, "chemin": chemin or f"/v/Illustration/{media}"}
    rush = [c("V1", i * 10, i * 10 + 10, "clip.MOV") for i in range(6)]
    base = rush + [c("V3", 20, 25, "logo-social.mp4"), c("V4", 30, 34, "Subscribe button.mogrt"),
                   c("V1", 60, 80, "Outro 20s.mp4"), c("V2", 40, 43, "scene.mp4", "/v/Illustration/x - rendus/scene.mp4"),
                   c("A3", 70, 71, "ANIM-S-a-son.wav")]
    # delivered: shifted by +5 s after 50 s, without the social logo button or the outro (nor the render, always excluded)
    livre_ko = [c("V1", 0, 60, "clip.MOV"), c("A3", 75, 76, "ANIM-S-a-son.wav"), c("V3", 20, 25, "logo-social.mp4")]
    dec = [(50.0, 5.0)]
    err = travail_perdu(livre_ko, base, dec)
    ok_ko = (any("subscribe" in e for e in err) and any("outro" in e for e in err)
             and not any("scene.mp4" in e or "logo-social" in e or "ANIM" in e for e in err))
    livre_ok = livre_ko + [c("V4", 30, 34, "Subscribe button.mogrt"), c("V1", 65, 85, "Outro 20s.mp4")]
    ok_ok = travail_perdu(livre_ok, base, dec) == []
    retrait = travail_perdu(livre_ko, base, dec, retraits={"Outro 20s.mp4": "wanted", "Subscribe button.mogrt": "wanted"}) == []
    sans_dec = travail_perdu(livre_ok, base) != []   # without realignment the sound and the outro fall outside 0.5 s
    for nom, v in (("outro and subscribe button missing: fails", ok_ko), ("everything there (realigned): passes", ok_ok),
                   ("wanted removals: passes", retrait), ("without realignment: fails", sans_dec)):
        verifie(nom, v)

    # DECLARED REMOVAL: each removal is printed, with its reason and the number of matching clips
    infos: list[str] = []
    travail_perdu(livre_ko, base, dec, retraits={"Outro 20s.mp4": "asked for no outro", "unused.mp4": "x"}, infos=infos)
    verifie("DECLARED REMOVAL printed (1 matching clip, 0 for the unused one)",
            any(i.startswith("DECLARED REMOVAL: Outro 20s.mp4: asked for no outro") and "1 matching" in i for i in infos)
            and any("unused.mp4" in i and "0 matching" in i for i in infos))

    # --livre-precedent: THEIR ADDITIONS / THEIR VERSION / MINE (insert added = +48 s ripple after 100 s in their sequence)
    prec = rush + [c("V3", 10, 14, "broll-01.mp4"), c("V3", 20, 24, "broll-02.mp4"), c("V3", 30, 34, "broll-03.mp4"),
                   c("V3", 40, 44, "broll-04.mp4"),    # left as is: MINE
                   c("V3", 50, 54, "broll-05.mp4"),    # trimmed by the editor: THEIR VERSION
                   c("V3", 60, 64, "broll-06.mp4"),    # moved by the editor: THEIR VERSION
                   c("V3", 110, 114, "broll-07.mp4"), c("V3", 120, 124, "broll-08.mp4"), c("V3", 130, 134, "broll-09.mp4")]
    sa_base = rush + [c("V3", 10, 14, "broll-01.mp4"), c("V3", 20, 24, "broll-02.mp4"), c("V3", 30, 34, "broll-03.mp4"),
                      c("V3", 40, 44, "broll-04.mp4"), c("V3", 50, 52, "broll-05.mp4"), c("V3", 66, 70, "broll-06.mp4"),
                      c("V3", 158, 162, "broll-07.mp4"), c("V3", 168, 172, "broll-08.mp4"), c("V3", 178, 182, "broll-09.mp4"),
                      c("V2", 0, 10, "Untitled.aegraphic")]   # their addition
    cl = classer_clips(sa_base, prec)
    par = {sa_base[i]["media"]: v for i, v in cl.items()}
    verifie("sorting: added / their version / mine (ripple of an insert included)",
            par["Untitled.aegraphic"] == "added" and par["broll-05.mp4"] == "their version" and par["broll-06.mp4"] == "their version"  # fr-ok (identifiers, not French)
            and all(par[f"broll-0{n}.mp4"] == "mine" for n in (1, 2, 3, 4, 7, 8, 9)))
    # delivered: neither their addition, nor b-roll 01 (mine, left as is), nor their trimmed b-roll 05 (left at 4 s); 06 in place
    livre = [x for x in sa_base if x["media"] not in ("Untitled.aegraphic", "broll-01.mp4", "broll-05.mp4")]
    livre = [dict(x, debut=x["debut"] - 2, fin=x["fin"] - 2) if x["debut"] > 100 else x for x in livre]
    livre.append(c("V3", 50, 54, "broll-05.mp4"))
    infos = []
    err = travail_perdu(livre, sa_base, [(100.0, -2.0)], precedent=prec, infos=infos)
    verifie("previous delivery: their lost addition fails as THEIR ADDITIONS", any("(THEIR ADDITIONS)" in e and "MOGRT" in e for e in err))
    verifie("previous delivery: their trim not carried over fails as THEIR VERSION", any("(THEIR VERSION)" in e for e in err)
            and any("broll-05.mp4" in e for e in err))
    verifie("previous delivery: my untouched b-roll removed without saying so = MY CLIP, UNDECLARED REMOVAL (fails)",
            any("MY CLIP, UNDECLARED REMOVAL" in e for e in err) and any("broll-01.mp4" in e for e in err)
            and not any("broll-06.mp4" in e or "broll-07.mp4" in e for e in err))
    infos2 = []
    err2 = travail_perdu(livre, sa_base, [(100.0, -2.0)], precedent=prec, infos=infos2, retraits={"broll-01.mp4": "review"})
    verifie("previous delivery: my b-roll removed and declared = DECLARED REMOVAL, accepted",
            any(i.startswith("DECLARED REMOVAL") and "broll-01.mp4" in i for i in infos2) and not any("broll-01.mp4" in e for e in err2))
    sans_prec = travail_perdu(livre, sa_base, [(100.0, -2.0)])
    verifie("no previous delivery: b-roll 01 counts as lost", any("broll-01.mp4" in e for e in sans_prec))

    # VERDICT
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        x = d / "delivery.xml"
        x.write_text("<xmeml/>")
        h = hashlib.sha256(x.read_bytes()).hexdigest()
        v = d / "review.md"
        v.write_text(f"VERDICT: OK\nsha256: {h}\nnothing to report\n")
        verifie("verdict OK on this file: passes", verifier_verdict(v, x) == [])
        verifie("verdict missing: refused", any("missing" in e for e in verifier_verdict(d / "nul.md", x)))
        v.write_text(f"VERDICT: TO FIX\nsha256: {h}\n")
        verifie("verdict TO FIX: refused", any("TO FIX" in e for e in verifier_verdict(v, x)))
        v.write_text(f"VERDICT: OK\nsha256: {h}\n")
        x.write_text("<xmeml>edited</xmeml>")
        verifie("XML changed after the review: STALE REVIEW", any("STALE REVIEW" in e for e in verifier_verdict(v, x)))
        v.write_text("VERDICT: OK\n")
        verifie("verdict without a hash: refused", verifier_verdict(v, x) != [])

        # ONE DELIVERABLE
        ill = d / "Video 1" / "Illustration"
        (ill / "_travail").mkdir(parents=True)
        (ill / "1 Illustration.xml").write_text("<xmeml/>")
        verifie("a single .xml at the root: passes", un_seul_livrable(ill / "1 Illustration.xml") == [])
        (ill / "1 Illustration V2.xml").write_text("<xmeml/>")
        verifie("two .xml at the root: ONE DELIVERABLE fails", any("ONE DELIVERABLE" in e for e in un_seul_livrable(ill / "1 Illustration.xml")))
        (ill / "1 Illustration V2.xml").rename(ill / "_travail" / "1 Illustration V2.xml")
        verifie("the other one moved to _travail/: passes", un_seul_livrable(ill / "1 Illustration.xml") == [])

        # EDITOR'S BASE REQUIRED: previous delivery name = sequence name of the project
        (ill / "_travail" / "1 Illustration V2.xml").write_text(
            "<xmeml><sequence><name>1 Illustration</name></sequence></xmeml>")
        (ill / "1 Illustration fixed.xml").write_text("<xmeml><sequence><name>1 Illustration fixed</name></sequence></xmeml>")
        liv = livraisons_precedentes(ill / "1 Illustration fixed.xml")
        verifie("previous deliveries: XML name, sequence name, and without the version suffix",
                {"1 Illustration V2", "1 Illustration"} <= liv and "1 Illustration fixed" not in liv)
        verifie("sequence \"1 Illustration\" in the project: base required", base_exigee(["1 Illustration", "Edit"], liv) == ["1 Illustration"])
        verifie("project without a delivery sequence (first delivery): nothing required", base_exigee(["Edit"], liv) == [])
        neuve = d / "Video 2" / "Illustration"
        neuve.mkdir(parents=True)
        (neuve / "2 Illustration.xml").write_text("<xmeml><sequence><name>2 Illustration</name></sequence></xmeml>")
        verifie("first delivery (no XML before): nothing required",
                livraisons_precedentes(neuve / "2 Illustration.xml") == set() and base_exigee(["2 Illustration"], set()) == [])
        (d / "Video 1" / "Project.prproj").write_text("")
        verifie("prproj found at the root of the video folder", projets_du_dossier(ill / "1 Illustration.xml") == [(d / "Video 1" / "Project.prproj").resolve()])

    # CLOUD SYNC: conflict copies, in English and in French
    with tempfile.TemporaryDirectory() as d_:
        d = Path(d_)
        x = d / "t.xml"
        r = "<rate><timebase>30</timebase><ntsc>TRUE</ntsc></rate>"
        x.write_text(f"<xmeml><sequence><duration>600</duration>{r}<media><video><track/></video></media></sequence></xmeml>")
        conflits = lambda: [e for e in valider_xml(x) if "conflict copy" in e]
        (d / "working copy.mov").write_bytes(b"")
        verifie("a name with \"copy\" alone is not a conflict", conflits() == [])
        for nom in ("a (conflicted copy 2026-01-01).mov", "b (Copie en conflit 2026-01-01).mov"):  # fr-ok
            (d / nom).write_bytes(b"")
        verifie("conflict copy refused, English and French names", len(conflits()) == 2)
    return 0 if all(resultats) else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("xml", type=Path, nargs="?")
    ap.add_argument("--projet", type=Path)
    ap.add_argument("--sequence")
    ap.add_argument("--base-editor", type=Path, help="the editor's sequence: .prproj (with --sequence-editor) or an XML of it")
    ap.add_argument("--sequence-editor")
    ap.add_argument("--decalage", action="append", default=[], metavar="T=D",
                    help="everything after T s in the editor's sequence is shifted by D s in the XML (insert added, cut)")
    ap.add_argument("--ignorer", action="append", default=[], metavar="NAME", help="media of their sequence not to require (old insert)")
    ap.add_argument("--rush", action="append", default=[], metavar="NAME", help="media of the clip being edited, besides those detected")
    ap.add_argument("--retraits-voulus", type=Path,
                    help="JSON {media: reason} of the media removed on purpose, written by the supervisor (never by the builder of the XML)")
    ap.add_argument("--livre-precedent", type=Path,
                    help="XML of my previous delivery: their sequence minus it = THEIR ADDITIONS; a clip of mine they moved "
                         "or trimmed = THEIR VERSION; a clip of mine left as is = MINE (removal listed)")
    ap.add_argument("--verdict", type=Path, help="review file: \"VERDICT: OK\" then \"sha256: <hash of the XML>\"")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        sys.exit(_self_test())
    if a.xml is None:
        ap.error("the XML is required")
    if a.livre_precedent and not a.base_editor:
        ap.error("--livre-precedent only works with --base-editor")
    err = valider_xml(a.xml)
    err += un_seul_livrable(a.xml)
    if a.projet:
        err += valider_projet(a.projet, a.xml, a.sequence)
    if not a.base_editor:
        err += verifier_base_exigee(a.xml, [a.projet] if a.projet else projets_du_dossier(a.xml))
    infos: list[str] = []
    if a.base_editor:
        dec = [(float(t), float(d)) for t, d in (x.split("=") for x in a.decalage)]
        prec = clips_xml(a.livre_precedent) if a.livre_precedent else None
        err += travail_perdu(clips_xml(a.xml), clips_editor_base(a.base_editor, a.sequence_editor),
                             dec, a.ignorer, a.rush, _lire_retraits(a.retraits_voulus), prec, infos)
    if a.verdict:
        err += verifier_verdict(a.verdict, a.xml)
    for i in infos:
        print("  ℹ " + i)
    for e in err:
        print(e if e.startswith("    ") else "  ✗ " + e)
    print(f"{sum(1 for e in err if not e.startswith('    '))} defect(s)" if err else "OK: no defects")
    sys.exit(1 if err else 0)


if __name__ == "__main__":
    main()
