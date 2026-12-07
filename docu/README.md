# docu: documentary videos for a faceless channel (military history + Canadian personal finance)

One topic in, finished files out: a sourced script, narration, licensed pictures, maps and charts, an edited
MP4 (1080p, 9:16 Short or 16:9), subtitles, a thumbnail and the YouTube text. **Nothing is ever uploaded and
nothing is ever bought**: you publish by hand after checking the files.

## Make a new video from a topic

Ask Claude in this folder: *"make a documentary video about the Battle of Midway (Short)"* or *"make a finance
video: how RRSP contributions work (standard)"*. Claude follows `.claude/skills/make-documentary/SKILL.md`:

1. `python docu/run.py new "Battle of Midway" --category history --format short` makes `docu/projects/battle-of-midway/`.
2. Claude researches with web tools, saves the text of every page it uses in `research/<source id>.txt`, and
   writes `script.json` (format: the docstring at the top of `docu/script.py`).
3. `python docu/run.py all battle-of-midway` runs everything:

| step | what it does | output in the project folder |
|---|---|---|
| check | structure, hook, retention beats every 20-40 s, every fact/number/date tied to a source, quotes found word for word in the saved source, money maths recomputed, sound names exist | nothing renders until it passes |
| voice | one narration file per scene with word timings (free Microsoft voice by default) | `en/voice/` |
| assets | pictures from Wikimedia Commons / Library of Congress, **licence checked** (only public domain, CC0, CC BY, CC BY-SA; NC, ND, GFDL-only and unknown are refused) | `assets.json`, `docu/cache/assets/` |
| render | maps (Natural Earth, public domain), charts, stats, timelines, photos with slow camera moves, transitions, music ducked under the voice, loudness −14 LUFS | `en/out_9x16.mp4` or `en/out_16x9.mp4`, `subtitles.srt/.vtt`, `sheet.jpg` |
| package | title, description with chapters, sources, picture credits, assumptions and the "not financial advice" line; tags; pinned comment; 1280×720 thumbnail | `en/youtube.txt`, `youtube.json`, `thumbnail.jpg` |
| qc | size, fps, codecs, loudness, true peak, black or frozen frames, voice fits each scene, subtitles in sync, licences credited | `en/qc.json` |

Quick look first: `python docu/run.py render <project> --preview` (half size, 15 fps).
French: `python docu/run.py translate <project> fr`, Claude translates `script.fr.json`, then `all <project> --lang fr`.

## The four samples (`docu/samples/`)

| sample | format | state |
|---|---|---|
| `stalingrad_short` | 9:16 Short, ~1 min | script passes check; render needs the Commons pictures |
| `compound_interest` | 16:9, ~5-6 min | script passes check; rendered |
| `napoleon_1812` | 16:9, ~5 min | script passes check, ready to render |
| `tfsa_explained` | 16:9, ~5 min | script passes check, ready to render |

## Accuracy rules the code enforces

- Every fact, figure, date or quote in a scene points to a claim, and every claim to a source with a URL.
- Claims are marked `fact`, `figure` or `interpretation`; disagreements between sources go in `contested`
  and end up in the description.
- A quote must appear in the saved text of its source. No invented documents: the `document` scene only
  shows a real archival scan.
- Finance: every number said or shown is recomputed from `calcs` (`docu/finance.py`); the assumptions are
  required and printed in the description, with the educational disclaimer. Canadian rule data (TFSA limits)
  lives in `docu/data/canada.json` with its CRA source and the date it was checked.

## Settings (`docu/config.json`)

Language, format, voice per language, music mood and volume, subtitle mode, loudness target, picture licences
and minimum width. Your own royalty-free music goes in `docu/music/<mood>/` (for example from the YouTube Audio
Library); with no music file, a quiet generated pad is used.

## Costs and paid options

Everything above is free. Optional paid upgrades are never used without your approval: ElevenLabs voice
(`ELEVENLABS_API_KEY` in `keys.env`), licensed stock footage. Check current prices on the provider's site.

**Voice licence note:** the default free voice uses Microsoft Edge's online read-aloud service through
`edge-tts`, an unofficial tool; its terms don't clearly cover commercial YouTube use. For a monetised channel,
the safer choices are the offline `kokoro` voice (Apache-2.0 model, English) or a paid service with a
commercial licence (ElevenLabs, Azure Speech).

## Tests

`python docu/tests/test_docu.py` (no internet needed).
