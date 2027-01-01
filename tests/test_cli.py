"""Synthetic, local-only smoke test of the public CLI entry points."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents" / "skills" / "video-studio"
STUDIO = SKILL / "scripts" / "studio.py"
GUARD = SKILL / "scripts" / "release_guard.py"


def run(*args, expected=0, cwd=None):
    cmd = subprocess.run([str(x) for x in args], cwd=cwd,
                         text=True, encoding="utf-8", errors="replace",
                         capture_output=True, timeout=120)
    if cmd.returncode != expected:
        raise AssertionError(f"Expected exit {expected}, got {cmd.returncode}: {cmd.stderr}")
    return cmd.stdout


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class StudioCLI(unittest.TestCase):
    def test_synthetic_pipeline(self):
        doctor = json.loads(run(sys.executable, STUDIO, "doctor"))
        self.assertTrue(doctor["h264"])
        self.assertTrue(doctor["subtitles"])
        self.assertTrue(doctor["pillow"])
        ffmpeg = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
        self.assertTrue(ffmpeg)
        with tempfile.TemporaryDirectory(prefix="studio-synthetic-") as tmp:
            root = Path(tmp)
            source = root / "synthetic.mp4"
            run(ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi",
                "-i", "testsrc2=size=320x240:rate=30", "-t", "2",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", source)
            original = hashlib.sha256(source.read_bytes()).hexdigest()
            run(sys.executable, STUDIO, "inspect", source, root / "intake")
            intake = json.loads((root / "intake" / "intake.json").read_text(encoding="utf-8"))
            self.assertEqual(original, intake["sha256"])
            self.assertEqual(12, len(intake["frames"]))
            self.assertTrue(all((root / "intake" / x["file"]).is_file() for x in intake["frames"]))
            self.assertFalse((root / "intake" / "speech.mp3").exists())

            plan = {"sources": {"camera": "synthetic.mp4"},
                    "out": "exports", "fps": 24, "edits": []}
            for kind in ("full", "short"):
                plan["edits"].append({"id": kind, "format": kind,
                    "segments": [{"source": "camera", "start": 0.1, "end": 1.4}],
                    "captions": [{"start": 0.2, "end": 1.0, "text": "Test caption"}],
                    "cover": {"source": "camera", "at": 0.5, "title": "Synthetic test"}})
            dump(root / "edit.json", plan)
            run(sys.executable, STUDIO, "render", root / "edit.json")
            from PIL import Image
            out = root / "exports"
            for kind, dims, cover_dims in (("full", [1920,1080], (1280,720)),
                                           ("short", [1080,1920], (1080,1920))):
                qc = json.loads((out / f"{kind}.qc.json").read_text(encoding="utf-8"))
                self.assertEqual(dims, qc["dimensions"])
                self.assertTrue(qc["decoded"])
                self.assertFalse(qc["audioNormalizationApplied"])
                self.assertFalse(qc["humanVisualReview"])
                self.assertFalse(qc["humanAudioReview"])
                self.assertEqual(hashlib.sha256((out / f"{kind}.mp4").read_bytes()).hexdigest(),
                                 qc["videoSha256"])
                with Image.open(out / f"{kind}.jpg") as im:
                    self.assertEqual(cover_dims, im.size)
                self.assertIn("Test caption", (out / f"{kind}.srt").read_text(encoding="utf-8"))
            self.assertEqual(original, hashlib.sha256(source.read_bytes()).hexdigest())
            run(sys.executable, STUDIO, "render", root / "edit.json", expected=1)

            slot = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
            release = {"id": "test-release", "timezone": "UTC", "posts": [{
                "id": "synthetic-full", "platform": "youtube", "kind": "full",
                "account": "synthetic-account", "slot": slot,
                "media": "exports/full.mp4", "cover": "exports/full.jpg",
                "title": "Synthetic title", "text": "Synthetic text",
                "settings": {"notifySubscribers": False, "madeForKids": False,
                             "premiere": False}}]}
            dump(root / "release.json", release)
            receipt = json.loads(run(sys.executable, GUARD, "freeze",
                                     root / "release.json", root / "frozen.json"))
            locked = root / "frozen.json"
            self.assertEqual(hashlib.sha256(locked.read_bytes()).hexdigest(), receipt["sha256"])
            result = json.loads(run(sys.executable, GUARD, "verify", locked, receipt["sha256"],
                                    "--for-write"))
            self.assertTrue(result["assetHashesMatch"])
            run(sys.executable, GUARD, "verify", locked, "0" * 64, expected=1)
            with (out / "full.jpg").open("ab") as stream:
                stream.write(b"synthetic tamper")
            run(sys.executable, GUARD, "verify", locked, receipt["sha256"], expected=1)



    def test_audio_normalization_retained_for_test_signal(self):
        # A non-musical 997 Hz calibration tone is synthetic test data only.
        ffmpeg = os.environ.get("FFMPEG_BIN") or shutil.which("ffmpeg")
        self.assertTrue(ffmpeg)
        with tempfile.TemporaryDirectory(prefix="studio-signal-") as tmp:
            root = Path(tmp)
            source = root / "synthetic.mp4"
            run(ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi",
                "-i", "testsrc2=size=320x240:rate=30", "-f", "lavfi",
                "-i", "sine=frequency=997:sample_rate=48000", "-t", "3",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", source)
            plan = {"sources": {"camera": "synthetic.mp4"}, "out": "exports",
                    "fps": 24, "edits": [{"id": "test", "format": "short",
                    "segments": [{"source": "camera", "start": 0.1, "end": 2.4}],
                    "cover": {"source": "camera", "at": 0.5, "title": "Synthetic signal"}}]}
            dump(root / "edit.json", plan)
            run(sys.executable, STUDIO, "render", root / "edit.json")
            qc = json.loads((root / "exports" / "test.qc.json").read_text(encoding="utf-8"))
            self.assertTrue(qc["audioNormalizationApplied"])
            self.assertTrue(qc["decoded"])

    def test_guard_rejects_invalid_slots(self):
        from zoneinfo import ZoneInfo
        with tempfile.TemporaryDirectory(prefix="studio-slots-") as tmp:
            root = Path(tmp)
            zone = ZoneInfo("Europe/Moscow")
            future = datetime.now(zone) + timedelta(days=2)
            row = {"id": "one", "platform": "telegram", "kind": "post",
                   "account": "synthetic-account", "slot": future.isoformat(),
                   "text": "Test message"}
            plan = {"id": "slots", "timezone": "Europe/Moscow", "posts": [row]}
            dump(root / "plan.json", plan)
            freeze = (sys.executable, GUARD, "freeze", root / "plan.json")
            run(*freeze, root / "valid.json")
            row["slot"] = future.astimezone(timezone.utc).isoformat()
            dump(root / "plan.json", plan)
            run(*freeze, root / "invalid-zone.json", expected=1)
            row["slot"] = (datetime.now(zone) - timedelta(days=1)).isoformat()
            dump(root / "plan.json", plan)
            run(*freeze, root / "expired.json", expected=1)
            row["slot"] = future.isoformat()
            plan["posts"] = [row, dict(row, id="two")]
            dump(root / "plan.json", plan)
            run(*freeze, root / "duplicate-slot.json", expected=1)
            self.assertFalse((root / "invalid-zone.json").exists())
            self.assertFalse((root / "expired.json").exists())
            self.assertFalse((root / "duplicate-slot.json").exists())

if __name__ == "__main__":
    unittest.main()
