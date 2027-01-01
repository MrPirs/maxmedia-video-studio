"""Freeze or verify a release plan without uploading or posting."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from studio import ID, digest, output_new


PLATFORMS = {"youtube": {"full", "short"}, "instagram": {"reel"}, "telegram": {"post"}}
ASSETS = {"media": {".mp4", ".mov"}, "cover": {".jpg", ".jpeg", ".png"}}
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local_slot(value, zone):
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(when.tzinfo is not None, "A slot must have an explicit UTC offset")
    local = when.astimezone(zone)
    require(local.replace(tzinfo=None) == when.replace(tzinfo=None)
            and local.utcoffset() == when.utcoffset(), f"Timezone and slot disagree: {value}")
    return when.astimezone(timezone.utc)


def validate_plan(plan, for_write=False):
    require(bool(ID.fullmatch(plan["id"])), "Invalid package ID")
    zone = ZoneInfo(plan["timezone"])
    posts = plan["posts"]
    require(isinstance(posts, list) and posts, "Missing posts")
    rows = {p["id"]: p for p in posts}
    require(len(rows) == len(posts), "Duplicate row ID")
    used_slots = set()
    now = datetime.now(timezone.utc)
    for row in posts:
        ref = row["id"]
        require(bool(ID.fullmatch(ref)), f"Invalid row ID: {ref}")
        platform = row["platform"]
        require(row["kind"] in PLATFORMS.get(platform, ()), f"Invalid platform or kind: {ref}")
        account = row["account"].strip()
        require(account and "СВОЙ_ID" not in account, f"Set the real destination account: {ref}")
        slot = local_slot(row["slot"], zone)
        if for_write:
            require(slot > now, f"Slot has passed: {ref}")
        key = (platform, account, slot)
        require(key not in used_slots, f"Duplicate destination slot: {ref}")
        used_slots.add(key)
        require(isinstance(row["text"], str) and row["text"].strip(), f"Empty text: {ref}")
        if platform in {"youtube", "instagram"}:
            require(bool(row.get("media") and row.get("cover")), f"Media and cover are required: {ref}")
        settings = row.get("settings", {})
        require(isinstance(settings, dict), f"Invalid settings: {ref}")
        if platform == "youtube":
            title = row.get("title", "").strip()
            require(0 < len(title) <= 100 and len(row["text"].encode("utf-8")) <= 5000,
                    f"Invalid YouTube title or description length: {ref}")
            require(all(isinstance(settings.get(k), bool) for k in
                        ("notifySubscribers", "madeForKids", "premiere")),
                    f"Specify YouTube audience, notifications and premiere: {ref}")
            if row["kind"] == "short":
                local, native = row.get("related"), row.get("relatedVideoId")
                require(bool(local) != bool(native), f"Specify one Related source: {ref}")
                if local:
                    parent = rows.get(local, {})
                    require(parent.get("platform") == "youtube" and parent.get("kind") == "full"
                            and parent.get("account") == account, f"Wrong Related source: {ref}")
                    require(local_slot(parent["slot"], zone) < slot, f"Parent slot must be earlier: {ref}")
                else:
                    require(bool(VIDEO_ID.fullmatch(native)), f"Invalid Related video ID: {ref}")
        if platform == "instagram":
            require(len(row["text"]) <= 2200, f"Instagram caption exceeds 2200 characters: {ref}")
            require(settings.get("trial", False) in (False, True), f"Set Trial explicitly: {ref}")
        if platform == "telegram":
            length = len(row["text"].encode("utf-16-le")) // 2
            require(length <= (1024 if row.get("media") else 4096), f"Telegram text too long: {ref}")
            require(not row.get("cover") or bool(row.get("media")), f"Cover without media: {ref}")
    return rows


def asset_rows(plan, base):
    for row in plan["posts"]:
        for key, extensions in ASSETS.items():
            if not row.get(key):
                continue
            path = (base / row[key]).resolve()
            require(path.is_file() and path.suffix.lower() in extensions,
                    f"Missing or unexpected {key} for {row['id']}: {path}")
            yield row, key, path


def freeze(plan_file, output):
    plan = json.loads(plan_file.read_text(encoding="utf-8-sig"))
    validate_plan(plan, for_write=True)
    output_new(output)
    output = output.resolve()
    for row, key, path in asset_rows(plan, plan_file.resolve().parent):
        try:
            relative = os.path.relpath(path, output.parent)
        except ValueError as exc:
            raise ValueError("Keep approved media and the frozen file on the same drive") from exc
        row[key] = Path(relative).as_posix()
        row[key + "Sha256"] = digest(path)
    plan["frozenAt"] = datetime.now(timezone.utc).isoformat()
    output.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"id": plan["id"], "posts": len(plan["posts"]), "sha256": digest(output)}))


def verify(path, expected, for_write, selection=None):
    require(re.fullmatch(r"[a-fA-F0-9]{64}", expected) is not None, "Provide an approved SHA-256")
    require(digest(path) == expected.lower(), "Frozen plan does not match the approved hash")
    plan = json.loads(path.read_text(encoding="utf-8"))
    rows = validate_plan(plan, for_write=for_write and not selection)
    if selection:
        require(selection in rows, f"Unknown release row: {selection}")
        if for_write:
            require(local_slot(rows[selection]["slot"], ZoneInfo(plan["timezone"])) >
                    datetime.now(timezone.utc), f"Slot has passed: {selection}")
    for row, key, asset in asset_rows(plan, path.resolve().parent):
        require(digest(asset) == row.get(key + "Sha256"), f"Asset changed: {row['id']} {key}")
    print(json.dumps({"id": plan["id"], "assetHashesMatch": True,
                      "checkedTimeFor": selection or "all" if for_write else None}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    lock = sub.add_parser("freeze")
    lock.add_argument("plan", type=Path)
    lock.add_argument("out", type=Path)
    check = sub.add_parser("verify")
    check.add_argument("frozen", type=Path)
    check.add_argument("approved_sha")
    check.add_argument("--for-write", action="store_true")
    check.add_argument("--id")
    args = parser.parse_args()
    if args.action == "freeze":
        freeze(args.plan, args.out)
    else:
        verify(args.frozen, args.approved_sha, args.for_write, args.id)


if __name__ == "__main__":
    try:
        main()
    except ZoneInfoNotFoundError as exc:
        raise SystemExit("Timezone data missing or the zone is unknown. Install tzdata and check the name.") from exc
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise SystemExit(str(exc)) from exc
