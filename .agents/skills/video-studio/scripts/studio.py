"""Local, offline media inspection, rendering and export checks."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


FONT = Path(__file__).resolve().parents[1] / "assets" / "Onest-Variable.ttf"
SIZES = {"full": (1920, 1080), "short": (1080, 1920)}
COVER_SIZES = {"full": (1280, 720), "short": (1080, 1920)}
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}\Z")


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def binary(name):
    path = os.getenv(name.upper() + "_BIN") or shutil.which(name)
    if not path:
        raise ValueError(f"Install {name} or set {name.upper()}_BIN")
    return str(Path(path).resolve())


def command(program, *args, cwd=None):
    proc = subprocess.run([binary(program), *map(str, args)], cwd=cwd, capture_output=True)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", errors="replace")[-4500:])
    return proc.stdout


def ff(*args, cwd=None):
    return command("ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-n", *args, cwd=cwd)


def probe(path):
    return json.loads(command("ffprobe", "-v", "error", "-show_streams", "-show_format",
                              "-of", "json", path))


def streams(meta, kind):
    return [s for s in meta["streams"] if s["codec_type"] == kind]


def duration(meta):
    return float(meta["format"]["duration"])


def output_new(path):
    if path.exists():
        raise ValueError(f"Output exists: {path}. Use a new path for revisions.")
    path.parent.mkdir(parents=True, exist_ok=True)


def frame(source, at, target, width=None):
    args = ["-ss", at, "-i", source, "-map", "0:v:0", "-frames:v", 1]
    if width:
        args += ["-vf", f"scale={width}:-2"]
    ff(*args, "-q:v", 2, target)
    if not target.is_file():
        raise ValueError(f"No picture at {at}s in {source.name}")


def inspect(source, out):
    out.mkdir(parents=True, exist_ok=False)
    meta = probe(source)
    end = duration(meta)
    if not streams(meta, "video") or not math.isfinite(end) or end <= 0:
        raise ValueError("Source has no usable picture or duration")
    photos = []
    for i in range(12):
        at = end * (i + 0.5) / 12
        dest = out / f"frame-{i + 1:02}.jpg"
        frame(source, at, dest, 640)
        photos.append({"at": round(at, 3), "file": dest.name})
    if streams(meta, "audio"):
        ff("-i", source, "-map", "0:a:0", "-vn", "-ac", 1, "-ar", 16000, out / "speech.mp3")
    save_json(out / "intake.json", {"source": str(source), "sha256": digest(source),
                                      "probe": meta, "frames": photos})


def transcribe(source, target, language, model):
    from faster_whisper import WhisperModel

    output_new(target)
    engine = WhisperModel(model, device="cpu", compute_type="int8")
    result, info = engine.transcribe(str(source), language=language, word_timestamps=True)
    segments = [{"start": s.start, "end": s.end, "text": s.text.strip(),
                 "words": [{"start": w.start, "end": w.end, "text": w.word} for w in (s.words or [])]}
                for s in result]
    save_json(target, {"source": source.name, "sha256": digest(source),
                       "language": info.language, "segments": segments, "reviewed": False})


def timestamp(seconds, ass=False):
    units = 100 if ass else 1000
    total = round(seconds * units)
    sec, fraction = divmod(total, units)
    minutes, sec = divmod(sec, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:{minutes:02}:{sec:02}.{fraction:02}" if ass else
            f"{hours:02}:{minutes:02}:{sec:02},{fraction:03}")


def validate_cues(cues, length):
    for cue in cues:
        if not 0 <= float(cue["start"]) < float(cue["end"]) <= length + 0.01:
            raise ValueError(f"Caption or overlay outside the edit: {cue}")
        if not cue["text"].strip() or any(c in cue["text"] for c in ("{", "}", "\\")):
            raise ValueError("Caption text is empty or contains ASS control characters")


def captions_file(path, captions):
    content = "".join(f'{i}\n{timestamp(c["start"])} --> {timestamp(c["end"])}\n{c["text"]}\n\n'
                      for i, c in enumerate(captions, 1))
    path.write_text(content, encoding="utf-8")


def subtitle_ass(path, width, height, captions, overlays):
    vertical = height > width
    left, right, bottom = (105, 195, 550) if vertical else (115, 115, 95)
    styles = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Caption,Onest,56,&H00FFFFFF,&H00FFFFFF,&H00081520,&H80081520,"
        f"-1,0,0,0,100,100,0,0,1,4,0,2,{left},{right},{bottom},1\n"
        f"Style: Overlay,Onest,{72 if vertical else 86},&H00E8EBFF,&H00FFFFFF,"
        f"&H00081520,&H80081520,-1,0,0,0,100,100,0,0,1,5,0,8,{left},{right},"
        f"{290 if vertical else 115},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    entries = [("Caption", x) for x in captions] + [("Overlay", x) for x in overlays]
    data = []
    for style, c in entries:
        value = c["text"].strip().replace("\n", r"\N")
        data.append(f'Dialogue: 0,{timestamp(c["start"], True)},{timestamp(c["end"], True)},'
                    f'{style},,0,0,0,,{value}')
    path.write_text(styles + "\n".join(data) + "\n", encoding="utf-8")


def picture_filter(segment, width, height, fps):
    x, y = float(segment.get("focusX", .5)), float(segment.get("focusY", .5))
    if not 0 <= x <= 1 or not 0 <= y <= 1:
        raise ValueError("focusX and focusY must be within 0..1")
    mode = segment.get("framing", "crop")
    if mode == "fit":
        framing = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x101822")
    elif mode == "crop":
        framing = (f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
                   f"crop={width}:{height}:(iw-ow)*{x}:(ih-oh)*{y}")
    else:
        raise ValueError(f"Unknown framing: {mode}")
    return f"{framing},setsar=1,fps={fps},format=yuv420p"


def segment_file(source, meta, segment, target, width, height, fps):
    start, end = float(segment["start"]), float(segment["end"])
    if not 0 <= start < end <= duration(meta) + 0.005:
        raise ValueError(f"Segment outside source duration: {segment}")
    args = ["-ss", start, "-i", source]
    if streams(meta, "audio"):
        audio_map = "0:a:0"
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio_map = "1:a:0"
    ff(*args, "-t", end - start, "-map", "0:v:0", "-map", audio_map, "-vf",
       picture_filter(segment, width, height, fps), "-af", "apad", "-c:v", "libx264",
       "-preset", "fast", "-crf", 19, "-c:a", "aac", "-b:a", "192k", "-ar", 48000, "-ac", 2, target)
    return end - start


def cover_image(source, at, title, kind, target, work):
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    width, height = COVER_SIZES[kind]
    temp = work / "cover-source.jpg"
    frame(source, at, temp)
    with Image.open(temp) as photo:
        base = ImageOps.fit(photo.convert("RGB"), (width, height), centering=(.5, .40)).convert("RGBA")
    shade = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(shade)
    for y in range(height):
        opacity = int(220 * max(0, (y / height - .25) / .75))
        draw.line((0, y, width, y), fill=(10, 17, 28, opacity))
    base.alpha_composite(shade)
    draw = ImageDraw.Draw(base)
    max_width = int(width * .77)
    text = " ".join(title.split())
    if not text:
        raise ValueError("Empty cover title")
    for size in range(round(width * .077), round(width * .035) - 1, -2):
        font = ImageFont.truetype(str(FONT), size)
        font.set_variation_by_axes([750])
        lines, line = [], ""
        for word in text.split():
            candidate = " ".join(filter(None, (line, word)))
            if line and draw.textlength(candidate, font=font) > max_width:
                lines.append(line)
                line = word
            else:
                line = candidate
        lines.append(line)
        if len(lines) <= 3 and all(draw.textlength(s, font=font) <= max_width for s in lines):
            break
    else:
        raise ValueError("Shorten the thumbnail title")
    title_text = "\n".join(lines)
    spacing = round(size * .12)
    rect = draw.multiline_textbbox((0, 0), title_text, font=font, spacing=spacing, stroke_width=2)
    y = int(height * (.70 if kind == "short" else .86)) - (rect[3] - rect[1])
    x = int(width * .10)
    draw.rounded_rectangle((x, y - 26, x + width * .08, y - 17), radius=3, fill="#ffd28c")
    draw.multiline_text((x, y - rect[1]), title_text, font=font, spacing=spacing, fill="#ffffff",
                        stroke_width=2, stroke_fill="#101822")
    base.convert("RGB").save(target, "JPEG", quality=91, optimize=True)


def has_measurable_loudness(work):
    """Measure only the joined audio; silence is below loudnorm's gate."""
    proc = subprocess.run(
        [binary("ffmpeg"), "-hide_banner", "-nostdin", "-v", "info",
         "-f", "concat", "-safe", "1", "-i", "concat.txt", "-map", "0:a:0",
         "-af", "highpass=f=70,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
         "-f", "null", "-"],
        cwd=work, capture_output=True,
    )
    report = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode:
        raise ValueError(f"Audio loudness measurement failed: {report[-1000:]}")
    measured = re.search(r'"input_i"\s*:\s*"([^"]+)"', report)
    if not measured:
        raise ValueError("FFmpeg did not report integrated input loudness")
    return math.isfinite(float(measured.group(1)))


def normalize_filter(music, gain, normalize=True):
    # All-silent/below-gate audio can produce NaN in loudnorm and fail AAC.
    # Preserve the quiet track instead of attempting to amplify it.
    loudness = ",loudnorm=I=-16:TP=-1.5:LRA=11" if normalize else ""
    audio = "[0:a]highpass=f=70" + loudness + ",aresample=48000,apad"
    if not music:
        return audio + "[outa]"
    return (audio + ",asplit=2[voice][key];"
            f"[1:a]aresample=48000,volume={gain}dB[bed];"
            "[bed][key]sidechaincompress=threshold=0.04:ratio=5:attack=25:release=400[ducked];"
            "[voice][ducked]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.84[outa]")


def render(plan_file):
    plan_file = plan_file.resolve()
    plan = json.loads(plan_file.read_text(encoding="utf-8-sig"))
    resolve = lambda value: (plan_file.parent / value).resolve()
    sources = {key: resolve(value) for key, value in plan["sources"].items()}
    probes = {key: probe(path) for key, path in sources.items()}
    if any(not streams(meta, "video") for meta in probes.values()):
        raise ValueError("Every source must contain video")
    out = resolve(plan["out"])
    if out.exists() and not out.is_dir():
        raise ValueError("Output path is not a directory")
    fps = int(plan.get("fps", 30))
    if fps not in {24, 25, 30, 50, 60}:
        raise ValueError("fps must be 24, 25, 30, 50 or 60")
    edits = plan["edits"]
    names = [edit["id"] for edit in edits]
    if not names or len(names) != len(set(names)) or not all(ID.fullmatch(name) for name in names):
        raise ValueError("Use unique IDs made of letters, numbers, hyphens and underscores")
    for edit in edits:
        for ext in (".mp4", ".jpg", ".srt", ".qc.json"):
            output_new(out / (edit["id"] + ext))
        render_edit(edit, sources, probes, out, fps, resolve)


def render_edit(edit, sources, probes, out, fps, resolve):
    name, kind = edit["id"], edit["format"]
    width, height = SIZES[kind]
    captions, overlays = edit.get("captions", []), edit.get("overlays", [])
    with tempfile.TemporaryDirectory(prefix="studio-", dir=out) as folder:
        work = Path(folder)
        length = sum(segment_file(sources[s["source"]], probes[s["source"]], s,
                                  work / f"p{i:04}.mp4", width, height, fps)
                     for i, s in enumerate(edit["segments"]))
        if length <= 0:
            raise ValueError("No usable edit segments")
        validate_cues(captions + overlays, length)
        (work / "concat.txt").write_text("".join(
            f"file 'p{i:04}.mp4'\n" for i in range(len(edit["segments"]))), encoding="ascii")
        args = ["-f", "concat", "-safe", 1, "-i", "concat.txt"]
        music = edit.get("music")
        gain = None
        if music:
            gain = float(music.get("gainDb", -27))
            if not -60 <= gain <= -6:
                raise ValueError("Background gain must be between -60 and -6 dB")
            args += ["-stream_loop", -1, "-i", resolve(music["file"])]
        if captions or overlays:
            subtitle_ass(work / "text.ass", width, height, captions, overlays)
            (work / "fonts").mkdir()
            shutil.copyfile(FONT, work / "fonts/Onest.ttf")
            args += ["-vf", "ass=text.ass:fontsdir=fonts"]
        video = work / "video.mp4"
        normalize = has_measurable_loudness(work)
        ff(*args, "-filter_complex", normalize_filter(music, gain, normalize), "-map", "0:v:0",
           "-map", "[outa]", "-t", length, "-c:v", "libx264", "-preset", "fast", "-crf", 18,
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", 48000,
           "-movflags", "+faststart", video, cwd=work)
        cover = edit["cover"]
        jpg = work / "cover.jpg"
        cover_image(sources[cover["source"]], float(cover["at"]), cover["title"], kind, jpg, work)
        measured = probe(video)
        vs = streams(measured, "video")
        aus = streams(measured, "audio")
        if len(vs) != 1 or (vs[0]["width"], vs[0]["height"], vs[0]["codec_name"]) != (
                width, height, "h264") or len(aus) != 1 or aus[0]["codec_name"] != "aac":
            raise ValueError(f"Encoding check failed for {name}")
        if abs(duration(measured) - length) > max(0.15, len(edit["segments"]) / fps):
            raise ValueError(f"Output duration check failed for {name}")
        ff("-xerror", "-i", video, "-f", "null", "-")
        if captions:
            captions_file(work / "captions.srt", captions)
        record = {"id": name, "format": kind, "video": name + ".mp4", "cover": name + ".jpg",
                  "videoSha256": digest(video), "coverSha256": digest(jpg),
                  "durationSeconds": duration(measured), "dimensions": [width, height],
                  "decoded": True, "audioNormalizationApplied": normalize,
                  "humanVisualReview": False, "humanAudioReview": False}
        save_json(work / "qc.json", record)
        for item, ext in (("video.mp4", ".mp4"), ("cover.jpg", ".jpg"),
                          ("captions.srt", ".srt"), ("qc.json", ".qc.json")):
            if (work / item).exists():
                (work / item).rename(out / (name + ext))
    print(json.dumps(record, ensure_ascii=False))


def doctor():
    import importlib.util
    filters = command("ffmpeg", "-v", "error", "-filters").decode(errors="replace")
    encoders = command("ffmpeg", "-v", "error", "-encoders").decode(errors="replace")
    command("ffprobe", "-version")
    print(json.dumps({"ffmpeg": binary("ffmpeg"), "ffprobe": binary("ffprobe"),
                      "h264": "libx264" in encoders, "subtitles": bool(re.search(r"\bass\s+V", filters)),
                      "pillow": importlib.util.find_spec("PIL") is not None,
                      "whisperOptional": importlib.util.find_spec("faster_whisper") is not None}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor")
    p = sub.add_parser("inspect")
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p = sub.add_parser("transcribe")
    p.add_argument("source", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--language", default=None)
    p.add_argument("--model", default="small")
    p = sub.add_parser("render")
    p.add_argument("plan", type=Path)
    args = parser.parse_args()
    if args.action == "doctor":
        doctor()
    elif args.action == "inspect":
        inspect(args.source.resolve(), args.out.resolve())
    elif args.action == "transcribe":
        transcribe(args.source.resolve(), args.out.resolve(), args.language, args.model)
    else:
        render(args.plan)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, ImportError) as exc:
        raise SystemExit(str(exc)) from exc
