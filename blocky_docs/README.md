# Blocky Docs Engine

Blocky (voxel) 3D animated history documentaries: a sourced script goes in, and a checked MP4 comes out. Blender draws
every frame from code (characters, sets, lighting, fog, camera). Python does the rest: voice, scene timing,
subtitles, chapters, music, the edit and the quality checks. Everything runs on your own computer and is free.
The free Microsoft voice is the default; ElevenLabs is optional (`ELEVENLABS_API_KEY`, with a monthly character limit).

## Quick start

```bash
python blocky_docs/src/main.py hardware                     # what this computer has (writes output/hardware.json)
python blocky_docs/src/main.py benchmark --quick            # measured render speed (output/benchmark.json)
python blocky_docs/src/main.py start teutoburg_ad9          # copy the 60-second sample
python blocky_docs/src/main.py run teutoburg_ad9 --quality preview
python blocky_docs/src/main.py run teutoburg_ad9 --quality final --approved   # only after you watched the preview
```

The result is `blocky_docs/output/<project>/final/<project>_<quality>.mp4`, with its `.srt`, `chapters.txt`,
`qc_report.md` and `youtube.json`. The video is only exported if QC finds no critical errors.

Set `BLENDER` to your Blender binary if it isn't on the PATH (on a Mac:
`/Applications/Blender.app/Contents/MacOS/Blender`). Blender 4.2 or newer is needed (EEVEE Next).

## How it works

1. **Script** (`output/<project>/scripts/script.json`). It has sections (hook, context, investigation, climax,
   ending), sources with a saved copy of each page under `research/`, and claims. Each claim has evidence quoted
   from the source, and a type: fact or interpretation. `check` refuses a scene with no claims, a number or quote
   that isn't in the evidence, a missing source and a hook over 12 s. Contested points are listed in the script.
   Saved page copies are not committed to git (copyright): save the page text again after cloning.
2. **Voice**: one recording per scene with word timings; the narration sets each scene's length.
3. **Scenes**: `scenes/sNN.json`, one per scene. Each holds the environment and variant, characters (single
   or in formations), moves, actions, camera, lighting, props, effects, on-screen text, sound effects and the
   transition.
4. **Render**: one Blender process at a time; frames are saved one by one, so a stopped render resumes.
   If memory runs low, the engine waits, then resumes.
5. **Assemble**: transitions, colour grade, titles and lower thirds, subtitles, chapters, music ducked under
   the voice, loudness normalized to −14 LUFS.
6. **QC**: black or frozen frames, loudness, music vs. voice level, subtitle timing, research check.

## Registries

| folder | what | add one |
|---|---|---|
| `assets/characters/*.json` | voxel characters (hair, beard, helmet, armour, pattern, kit) | `python blocky_docs/src/character_generator.py new <id> --like legionary` |
| `assets/environments/*.json` | sets: builder, parameters, variants (lighting, weather), named anchors | copy one, then `python blocky_docs/src/environment_generator.py` (validates all) |

The same character id always builds the same model (its fingerprint is checked across scenes).

**Actions:** idle, talk, nod, look, point, salute, raise, cheer, throw, shield_up, brace, sit, kneel, stagger,
despair, lament, stand_up.
**Gaits:** walk, march, run, sneak.
**Cameras:** establishing, wide, medium, close, tracking, dolly_in, dolly_out, orbit, crane_up, low_angle,
over_shoulder. The camera never goes below the terrain.
**Lighting:** golden_fog, overcast_rain, storm_dark, night_torch, morning_camp, map_studio.

## Machines

`config/mac_apple_silicon.yaml` (h264_videotoolbox, Metal) and `config/linux_cpu.yaml` (libx264) are picked
automatically; `BLOCKY_PROFILE` overrides the choice. Run `hardware` and `benchmark` on a new machine before
choosing final settings: the benchmark gives the real seconds per frame and an estimate for 60 s and for 15 minutes.

## Files

`src/`: main (CLI), research, scriptwriter, scene_generator, character_generator, environment_generator,
animation_engine, camera_engine, audio_engine, subtitle_engine, render_engine, video_assembler, quality_control.
`blender/`: voxel (mesh builder, fog), generate_character, generate_environment, animate_character, camera_rig,
lighting, render_settings, generate_scene.
`scripts/`: hardware_monitor, render_benchmark, memory_manager.
`samples/teutoburg_ad9/`: the 60-second proof (one source, 18 claims, 11 scenes).
