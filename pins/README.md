# Pin videos: 2D characters, 3D camera

A second way to make Shorts, next to the Blender town engine. Flat 2D comic-book characters, with a camera that
flies through the world as if it were 3D: it swoops over people, pushes right into their eyes and glides through
doorways in one shot. It's built from the method in the MIRFAN Studios tutorial *"How to Make Viral Zelva Animated
Shorts With Claude"* (Dec 2026). That tutorial's own skill file is not included. This is a rebuild from what the
video explains.

**Cost:** this one is **not free**. The pictures and the motion come from AI models on [Kie.ai](https://kie.ai):
about **10 cents per second** of finished video (a 30 s video ≈ $3.50, a 10 s test ≈ $0.60–1.50). Every video has a
spend limit (`max_usd`, default $5); nothing is sent that would go over it.

## How it works (the tutorial's five steps)

| step | what | tool |
|---|---|---|
| 0 | one Kie.ai account and wallet, key in `keys.env`; Claude sends, waits, downloads, files | `pins/kie.py` |
| 1 | **pins**: pictures of exactly what the shot shows at an exact second | Nano Banana 2.1 |
| 2 | **character sheets**: front, side, three-quarter, back on white, so nobody changes between shots | Nano Banana 2.1 |
| 3 | **one clip per camera move**: up to 9 images (pins + sheets), the prompt says which image lands when | MiniMax H3 reference-to-video |
| 4 | **fix the timing**: find each pin in the clip, stretch or squeeze time so it lands on its second | `pins/retime.py` |
| 5 | **voice + yellow captions** timed word by word | `audio_tools/`, `bounce/tools/vo_prep.py`, `post.py` |

The lessons from the tutorial are built in:
- **never blend frames** when retiming: only real frames are repeated or skipped (blending made it smeared and
  about 25 % less moving);
- **cause before effect** in the prompt (`events`);
- **a pin every 0.5 s** in action clips (otherwise floaty);
- **the voice as an audio reference** for lip sync (`lipsync`);
- **measure, don't guess**: `pins/measure.py` gives sharpness, motion, blended frames and pin timing, then PASS/FAIL.

Camera rules (`pins/plan_shots.py check`): a new angle at least every 2 s; somewhere a push into the eyes, a shot
from straight above and an over-the-shoulder shot.

## Set up (once)

1. Make an account at **https://kie.ai** and add some credit.
2. Make a key at **https://kie.ai/api-key**.
3. Open `keys.env` and add the line `KIE_API_KEY=your key`. Never paste it into a chat.
4. `python pins/kie.py credits` should say the key works.

## Make one

Just ask Claude: *"Make a pin video about a lighthouse keeper who…"* (the `make-pin-video` skill does the rest).
By hand:

```
python pins/run.py new my_video --text "the narration"
# write pins/clips/my_video/shots.json (format: pins/plan_shots.py; example: examples/pin_demo/shots.json)
python pins/run.py check my_video        free: rules + cost estimate
python pins/run.py all my_video          sheets, pins, review.jpg, voice, clips, retime, measure, final
```

The video appears at `pins/clips/my_video/out.mp4` (1080x1920). `python pins/run.py cost my_video` shows what it
cost. Steps can be run one by one (`sheets`, `pins`, `review`, `voice`, `clips`, `retime`, `measure`, `final`), and
running one again only makes what's missing.

## Free tests

`python pins/tests/test_pins.py` checks the rule checker, the retime (on a made-up clip whose pins come late), the
blend detector and the spend limit, with no key and no internet.
