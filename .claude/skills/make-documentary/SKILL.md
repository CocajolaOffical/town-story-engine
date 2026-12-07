---
name: make-documentary
description: Make a faceless documentary-style YouTube video (military history or Canadian personal finance) from a topic, start to finish, with docu/run.py - sourced research, script.json, narration, licensed Commons/LOC pictures, maps, charts, edit, subtitles, thumbnail, YouTube text and QC. Use when the user asks for a history or finance video, a documentary, a Short about a battle or a money topic, or "make a video about <topic>" that is not a town/pin story video.
---

# Make a documentary video

Tools: `docu/` (read `docu/README.md` once; the script format is the docstring of `docu/script.py`).
Everything runs free. Never upload, never buy anything, never use a paid API without the user's approval.

## 1. Set up the project

`python docu/run.py new "<topic>" --category history|finance --format short|standard|documentary`
(short = 9:16, 30-60 s; standard = 16:9, 5-10 min; documentary = 16:9, 10-20 min).

## 2. Research (never invent)

- History: museums, archives, academic sources, encyclopedias (IWM, National Army Museum, Britannica,
  national archives). Finance (Canada): canada.ca (CRA, FCAC), Bank of Canada.
- For every page you use, save its text in `research/<source id>.txt`: first line the URL, second line
  `(page text as read on <date>)`, then the text. Quotes are checked against these files.
- Separate documented facts from interpretations. When sources disagree, keep both and add a `contested` entry.
  Never present propaganda as fact or glorify atrocities.
- Canadian rule numbers come from `docu/data/canada.json`; update it from the official page if out of date.

## 3. Write script.json

- Hook first (no "welcome back"), then context, story with a retention beat every 20-40 s, conclusion.
- Every scene with a fact, number or date lists `claims`; money numbers go in `numbers` linked to `calcs`
  (`docu/finance.py`). Finance scripts list every assumption. Advice stays general and educational.
- Pictures: `commons:File:<exact name>`, `loc:<item url>` or `{"search": "..."}`; the licence is checked at
  download. Maps use lon/lat places and arrows, no modern borders on history maps.
- `python docu/run.py check <project>` until there are no PROBLEM lines; fix warnings when reasonable.

## 4. Build

`python docu/run.py all <project>` (check -> voice -> assets -> render -> package -> qc).
If Wikimedia says to wait, run `assets` again later; nothing else needs redoing.
Look at `en/sheet.jpg` and `en/thumbnail.jpg` yourself and fix what looks wrong. You can't hear the audio:
ask the user to listen. Send the finished MP4 and `youtube.txt`.

## 5. Before publishing (the user does this)

The user reviews the video, `youtube.txt` and `qc.json`, then uploads by hand.
