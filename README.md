# MaxMedia Video Studio

A standalone, local-first video-production toolkit extracted from a working media workflow. It accepts media files you own or have permission to edit; it does not connect to, sign in to, or post to social platforms by itself.

## Project background and real-world use

MaxMedia grew out of a workflow in which the creator supplied source content, and the internal system prepared and published material on YouTube, Instagram, and Threads. The project has been under development since at least August 2026. The open-source module handles video preparation and verification; integrations with personal accounts are not included in the public release.

## What it does

- Inspect a local video, record its SHA-256, metadata and sampled frames; extract speech audio when present.
- Optionally transcribe with faster-whisper, including word timestamps.
- Build a long-form 1920×1080 episode or portrait 1080×1920 clip from an explicit timeline; create captions, JPEG cover and machine-readable QC.
- Freeze a publication plan and verify its exact contents and media hashes before handing it to an authorized publishing surface. The guard checks local files and planned settings, not live platform status.
- Keep source files unchanged and reject existing output files rather than overwriting them.

The tools do not replace editorial decisions, human visual/audio review, or evidence that a platform accepted a publication. The timeline is supplied by the editor; there is no automatic highlight selection in this release. Loudness normalization is skipped for silent or below-gate audio (avoids non-finite output); machine-readable QC records whether it was applied.

## Requirements

Python 3.10+ and FFmpeg/ffprobe with libx264, AAC and the ASS subtitle filter. This repository does not include FFmpeg binaries. Install them separately from a trusted source, and set FFMPEG_BIN and FFPROBE_BIN if needed.

Create a virtual environment and install dependencies:

```sh
python -m venv .venv
# Activate it using your shell's normal command.
python -m pip install -r requirements.txt
python .agents/skills/video-studio/scripts/studio.py doctor
```

For optional speech recognition, install requirements-transcribe.txt. The first call may download a model; to keep an already-provisioned setup offline, pass --model a locally stored model directory and use trusted local media files. No API credentials are required by the local CLI.

## Example

Run a synthetic, silent end-to-end example and integrity tests using the commands below. The tests generate their own short pattern and non-musical calibration signal. They never upload anything or use real customer recordings or music.

```sh
python -m unittest discover -s tests -v
```

Read [.agents/skills/video-studio/references/production.md](.agents/skills/video-studio/references/production.md) for the JSON timeline format and [.agents/skills/video-studio/references/release.md](.agents/skills/video-studio/references/release.md) for the release manifest. Both guides are currently in Russian. Optional publication workflow descriptions in the latter involve separate third-party services and authorization; these are not installed, connected, or operated by this repository.

For the agent skill, copy PROFILE.example.md to the ignored PROFILE.md and enter your own local preferences. For the intake command, use a fresh target folder:

```sh
python .agents/skills/video-studio/scripts/studio.py inspect input/source.mp4 work/intake
python .agents/skills/video-studio/scripts/studio.py render work/edit.json
python .agents/skills/video-studio/scripts/release_guard.py freeze work/release.json work/frozen.json
python .agents/skills/video-studio/scripts/release_guard.py verify work/frozen.json APPROVED_SHA256 --for-write
```

## Privacy and licensing

The CLI does not upload or publish. Intake manifests, speech, frames, captions, source paths, and exports can contain sensitive media; do not commit them. Do not copy a project archive or its Git history into this folder. Never add keys, account/session files, private manifests, personal profile data or real media to a public repository.

The original software and documentation are licensed under the [MIT License](LICENSE), copyright © 2027 MrPirs. The bundled unmodified Onest variable font is separately licensed under the SIL Open Font License 1.1; see [its copyright notice and license](.agents/skills/video-studio/assets/Onest-OFL.txt). The MIT license does not apply to the font. Third-party dependencies and tools retain their respective licenses.
