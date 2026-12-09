---
name: make-pin-video
description: Make a vertical story Short in the "2D characters, 3D camera" style with AI pictures and an AI video model through Kie.ai (pins = keyframes, character sheets, one clip per camera move, retime, measure, yellow word captions). Use when the user asks for a "pin video", a "2D world 3D camera" / comic-book animated Short, a Kie.ai / Nano Banana / MiniMax H3 video, or a story video that is NOT the blocky Roblox town style. Costs money (about 10 cents per second of video): always show the estimate first.
---

# Make a pinned-keyframe video (2D characters, 3D camera)

This is the method from the MIRFAN Studios tutorial (Dec 2026): flat 2D comic-book characters, but the camera
flies through the world as if it were 3D. **It's not the drawings, it's the camera.** Pictures come from Nano
Banana 2.1, motion from MiniMax H3, both through one Kie.ai account. Tools: `pins/` (read `pins/README.md` once).

Talk to the user like the rest of this project: short, friendly, plain words, you run every command.

## 0. Ready?

- `python pins/kie.py credits` must say the key works. If not: the user makes a key at https://kie.ai/api-key,
  adds credit, and puts `KIE_API_KEY=...` in `keys.env` themselves. Never ask for the key in chat.
- ffmpeg and the Python packages come from the normal `setup` skill.

## 1. Story

- Their script: use it word for word. Their idea: write it with the `town-story-scripts` skill's hook rules (a big
  moment in the first second). Original stories and characters only: never copy another channel's story, frames
  or characters, and never name a studio in the prompts.
- Length: a first video is 10-30 s. One clip is 4-15 s (whole seconds).
- Folder name: lowercase with underscores. `python pins/run.py new <name> --text "<script>"`

## 2. Shots: write pins/clips/<name>/shots.json

Format and every rule: the docstring of `pins/plan_shots.py`. Example: `examples/pin_demo/shots.json`.

- **One camera move = one clip.** A move that flies from one person to another in one go is ONE clip with several
  pins, not several clips. Write the move in `move` ("start straight above, swoop down over her shoulder, push into
  her eyes").
- **Pins**: a picture of exactly what the frame shows at an exact second. A new angle at least every 2 s.
  **Action clips** (`"action": true`: fights, falls, laughs, anything fast): a pin every 0.5 s, or the motion
  floats.
- **Camera rules** across the video: push right into the eyes (`eyes`), straight above (`top-down`), over the
  shoulder (`over-shoulder`), pans between scenes. A camera that just sits there looks like AI slop.
- **Cause before effect**: list what must happen in order in `events` ("the gun flashes", "the target breaks").
  Put a pin on the exact moment.
- Talking characters: `"lipsync": true` sends that clip's voice as an audio reference (free), so mouths match.
- At most 9 images per clip (pins + the sheets of who is in it). Split a long move into two clips if needed.
- `style`: one look for everything. `characters`: a full description per main character (age, face, hair,
  clothes, colours).

Then `python pins/run.py check <name>` and fix every `[FIX]` line. Tell the user the estimated cost in one line.
If it's over `max_usd` (default $5), ask before raising it.

## 3. Sheets and pins (paid, cheap)

```
python pins/run.py sheets <name>      one sheet per character: front, side, three-quarter, back on white
python pins/run.py pins <name>        every pin, drawn with the sheets as references
python pins/run.py review <name>      -> review.jpg
```

Look at `review.jpg` yourself: same faces and clothes in every pin? the right angle for each pin? no text or
captions in the pictures? Redo a bad picture by deleting its file and running the step again (only missing files
are made, so only that one is paid for).

**Review gate:** if `"review": true` in shots.json, show the user `review.jpg` and wait for a yes before the
clips. If `"review": false` (the default), carry on. If the user has told you to make videos without asking, keep
it false.

## 4. Voice

`python pins/run.py voice <name>`: the voice from settings.json (free by default), stretched to the video's length,
word timings for the captions, one voice piece per clip. A recording of their own at
`pins/clips/<name>/audio/vo_raw.mp3` always wins.

## 5. Clips (paid: most of the cost)

`python pins/run.py clips <name>`. Each clip takes a few minutes. Run it in the background and keep the user
posted. If it stops on a timeout, run it again: it collects the job instead of paying twice. If credits run out
(402), tell the user to top up at kie.ai, then run it again.

## 6. Retime and measure

```
python pins/run.py retime <name>      pins land on their exact seconds (real frames only, never blended)
python pins/run.py measure <name>     sharpness, motion, blended frames, pin timing -> PASS / FAIL
```

**Don't decide by eye whether it looks good: use the numbers.** Fix every FAIL:
- *pins on their second* fails: the model missed a pin badly. Add a pin between, or reword the clip prompt, and
  remake that clip (delete `clips/<id>_raw.mp4`).
- *motion kept* or *no blended frames* fails: something mixed frames. The retime never does; check nothing else
  re-encoded the clip with frame blending.
- *sharpness kept* fails: the clip was resized or compressed twice. Remake from `_raw.mp4`.
Also look at `pins/clips/<name>/sheets/` after the final: right picture for each line, faces consistent.

## 7. Final

`python pins/run.py final <name>` -> `pins/clips/<name>/out.mp4` (1080x1920, yellow captions word by word).

## 8. Done

Tell them where the file is, what it cost (`python pins/run.py cost <name>`), what you measured, and that you
can't hear the audio: ask them to listen. Lessons that worked go in `my-notes/what-works.md`.
