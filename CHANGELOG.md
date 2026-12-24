# Changelog

## 2.2.0

**rough-cut**
- Mono mic recorded on two channels: detected, one centered A1 track instead of two that add up and clip in Premiere. True stereo gets outputs and pan.
- `extract_prproj_transcript.py --rush` follows the project's own link to the clip instead of guessing from the duration.
- Known limit: a truly stereo clip and a dual mono clip do not have the same number of audio tracks, so `merge_xml.py` refuses to join them (set `"audio_mono": false` in `meta.json` of the dual mono one before building its XML).
- `time_cuts` accept hand-set boundaries (`{"manuel": true}`), `merge_xml.py` accepts `+60` (60 s of blank between two XML files), the sequence duration is the end of the last clip.

**overlays**
- The Premiere guard now also refuses: frames without video, a b-roll used twice, a still shorter than 3 s, more than one deliverable XML, a conflict copy under its French name.
- Reworking a delivery the editor touched: `--base-editor` checks that nothing of theirs is lost; `--verdict` requires a reviewer's OK on that very file.
- New plan checks (photo duration and size, dates, "usually" next to a photo of the shoot, optional list of photographers).
- `qc-sequence.py tenue` reads clips by role (full-screen or overlay), not by track number; new `autotest` subcommand.
- The guard no longer reports V1 (the clip) as HIDDEN.
- `rush_clips`: `"video": false` is ignored, the clip video stays continuous on V1.
- The `versus` scene shows "vs" instead of "contre" between its two columns (`data.mot` to change it).
- `timeline-from-prproj.py toutes-pistes`, `render-segments.py --xml-sortie`, new scene options (`sequence`, `fondu`, `coche`, `parLigne`, `decimals`).

**Not in the kit**
- Automatic head detection: `zone_libre.py mesurer` is gone (it needed a file the kit never shipped). Write `tetes.json` yourself, the placement and the checks work from it.

## 2.1.1

- **Plugin version**: `plugin.json` now says 2.1.1 (2.1.0 still announced 2.0.0, so `/plugin` did not offer the update).
- **`perceptual-scale` is no longer a rule**: Remotion interpolates the area (scale squared), so a zoom starts fast and settles; the 2.1.0 note said the opposite. It stays as a style option in `motion-design/SKILL.md`.
- WhisperX note made precise: one 47 s French clip, alignment step only.

## 2.1.0

**rough-cut**
- Every join now gets its air (0.27 s + 0.28 s, 0.55 s in all), measured on a speech mask; take cuts that would land in the middle of speech are dropped, and hand-set bounds are never touched.
- `montage_qc.py` fails on dry joins (`--min-air`, 0.30 s by default) and reports possible doubled words at the start of a clip.
- New route for a voice-over read from a script, with no Premiere transcript: `transcribe_chunks.py`, `align_script.py`, `propose_takes.py`, `ecarts_script.py`.
- New `assemble_xml.py`, `qc_assemblage.py` and `rendre_voix.py`: a whole part in one XML with redone sentences in place, and one WAV per module.
- `report_v2.py` takes the version from `meta.json`; new `raccords.py` shared by the QC scripts.

**subtitles**
- WhisperX was measured against this pipeline (whisper.cpp + forced CTC alignment): word boundaries within 34 ms median, so it is not used.

**overlays**
- Page-turning footage of a 29.97 fps media is read at its real rate (NTSC `<in>`), fixing a 50 to 130 ms offset in Premiere.
- Site demos: new `blur` option to hide prices, promos and private figures while keeping the layout; analytics collection is aborted while recording.
- Tella-style edit: per-shoot `geometrie` key in the layout plan, `--media-derush` / `--decalage-cam` when the rough cut was made on a composite, new `nocturne` animated background.
- Checks: `controle-texte.py` tolerates an entrance sliding in from the edge on a single sampled frame; `qc-sequence.py` shows internal cuts of a block and skips windows with no speech.
- `zone_libre.py`: cards keep their original lines, and new left-anchored "Nocturne" overlays (EXIF, correction, note).

**motion-design**
- Font loaders now fail the render with `cancelRender` instead of silently falling back to a substitute font.
- New "Nocturne" scenes: `nt-exif`, `nt-correction`, `nt-note`.
- Workshop rules from the official Remotion skills: `<Img>` instead of `<img>`, several key frames in one bundle with `--frames`, `perceptual-scale` for new animated zooms (corrected in 2.1.1).

## 2.0.0

- **The kit is now in English**: docs, scripts, messages, reports and on-screen default strings. Neutral and MIT licensed.
- **Claude Code plugin**: `/plugin marketplace add ThomasHMD/premiere-rough-cut`, then `/plugin install premiere-rough-cut@premiere-rough-cut`, then one setup line (`bash "${CLAUDE_PLUGIN_ROOT}/install.sh" --data "${CLAUDE_PLUGIN_DATA}"`). The manual install still works. `install.sh` takes `--data`, `--dest` and `--check`.
- **Skills renamed.** If you had 1.x, replace the old folders:

  | 1.x | 2.0.0 |
  |---|---|
  | `premiere-derush` | `rough-cut` |
  | `illustration-video` | `overlays` |
  | `motion-design` | `motion-design` (unchanged) |
  | (none) | `subtitles` (new) |

- **New skill `subtitles`** (the former premiere-sous-titres): fixes Premiere's caption JSON with a local whisper pass, the script for proper nouns, and forced alignment for timings; the result re-imports as is.
- **Language files**: `rough-cut` and `subtitles` read `languages/<code>.json` (fillers, false-start phrases, whisper hallucinations, typography). Choose with `--lang`, else the transcript's language, else `en`. French was tested on real videos; English is written from the same rules and still needs confirmation on a real English clip. Contributions for other languages are welcome.
- **New overlay checks**: `controle-texte.py` (on-screen text), `montre.py` (look at the result), `zone_libre.py` (free zones of the frame).
- **New scenes**: `matrix`, `murs`, `offre`.
- `install.sh` rewritten: also checks fonttools, opencv-python and the `subtitles` packages (ctc-forced-aligner, torch, torchaudio, unidecode), and finishes with a test render.

## 1.2.0

Sounds, from a user's feedback on three voice-over reels and from viewers' complaints about video courses.

- **New: sound list.** Every `render-segments.py` run writes `sons-<video>.md` (and `.json`) next to the XML: each sound numbered, its time, the scene and its text, the words spoken at that moment, the file, the role, the level. The user answers by number ("remove 3, 17 to 19").
- **New: palette of real recordings** (`motion-design/scripts/palette-import.py`): a mapping file says which recording plays for which expected file name, with its role; the script builds `public/sfx/<palette>/` (mono 48 kHz, head silence trimmed, role level, peak capped at -9 dBFS). A missing sound falls back to the default palette. `--modele` writes an empty mapping.
- **Lists without a scale by default**: `son.liste`, `son.vues` and `son.cascade` place one card per item (alternating variants); the rising scale stays available (`son.LISTES = "notes"`).
- `mix.py`: true-peak limiter (4x oversampled, -1.5 dBTP), only when the peak exceeds it; a mix above -1 dBTP is refused (code 1). No more temporary file next to the output.
- `sound-palette.md`: three defaults (no approval sound mid-video, no sound on a problem announcement, lists without a scale), how to have the ear approve sounds, what works with real recordings, rights.
- `AGENTS.md`: Claude picks sounds without hearing them, and what shortens the user's answer.
- `install.sh`: detects a python.org Python without certificates and offers to run its `Install Certificates.command`.

## 1.1.0

- **New: Tella-style edit** of an OBS shoot with cam and screen recorded apart (`montage-tella.py`): four layouts animated with Basic Motion keyframes, screen synced to the cam by voice, rough-cut cuts, overlays on top in the same sequence, check sheet.
- **New: animated background** `FondAnime`: seamless 4K loop in three variants (`papier`, `nuit`, `brume`), card shadows and rounded corners rendered apart; grain made by `scripts/make-grain.py`.
- GIFs: one staple of the overlays (one every 2 to 4 min, on mood or self-mockery), plus an option.
- 4K sequences: scenes render at scale 2 (sharp text); a b-roll of another size is scaled to the sequence.
- `habillage.py`: an overlay stops at the cut of the next full-screen block.
- `garde_premiere.py`: a filmed shot's live sound is no longer taken for a sound effect under a card.
- Scenes: better typography, balanced two-line titles, collapsible caption (`labelWidth`), custom address in the URL bar (`url`), giant numbers sized by length, stamp ring no longer overflows.
- Theme: Inter as fallback for Source Serif.
- Fixed: hard-coded accent colors in highlights of proof and demo scenes now follow the kit's accent.
- Render: concurrency as a percentage of cores (`"85%"`).
- `mix.py`: without `--music`, direct voice mix (much faster). `silence_cuts.py`: cut bounded to the audio when the video outlasts the sound. `hear.py`: help shown without arguments.
- `son.py`: several palettes possible (one subfolder of `public/sfx/` each, `son.palette("<name>")`).

## 1.0.0

First distributed version.

- **premiere-derush**: rough cut by take selection (Premiere transcript read from the `.prproj`, realigned on the audio, cross-checked with whisper.cpp and the script), silence cuts calibrated on finished edits, already-edited Premiere XML (FCP7), end-to-end checks.
- **illustration-video**: timeline read from the `.prproj` after human correction, plan in sentence anchors, animated scenes, lower thirds, quotes, photos, b-rolls, GIFs, mail cards and screenshots, driven site demos, Premiere XML on separate tracks, QC chain, project-write guard.
- **motion-design**: Remotion 4.0.529 workshop (scene catalog, lower thirds, demos), centralized neutral theme (`theme.ts`), free fonts (Inter, Source Serif 4), synthesized sound palette, example synth and score, EBU R128 mix.
- Examples: `plan-example.py` (overlay plan), `screencast-example.json` (demo on a Wikipedia page).
