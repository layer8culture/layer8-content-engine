#!/usr/bin/env python3
"""Shared helpers for approved social queue publishers."""
from __future__ import annotations

import json
import os
import pathlib
import time


VIDEO_EXTS = (".mp4", ".mov")

RADIO_BRIDGE_ACCOUNT = "layer8culture"
RADIO_HANDLE_MARKER = "layer8cultureradio"
RADIO_YOUTUBE_URL = "https://www.youtube.com/@Layer8CultureRadio"
RADIO_CTA_SOCIAL = "Coding soundtrack I built this with → @Layer8CultureRadio"
RADIO_CTA_YOUTUBE = f"Coding soundtrack I built this with → {RADIO_YOUTUBE_URL}"

CAPTION_CHAR_LIMITS = {
    "instagram": 2200,
    "tiktok": 2200,
    "youtube": 5000,
    "x": 280,
}
DEFAULT_CAPTION_CHAR_LIMIT = 2200


def local_media_path(path: str | os.PathLike) -> pathlib.Path:
    """Return a local Path for repo media paths written on any OS."""
    return pathlib.Path(str(path).replace("\\", "/"))


def resolve_media_path(path: str | os.PathLike | None) -> str | None:
    if not path:
        return None
    candidate = local_media_path(path)
    return str(candidate) if candidate.exists() else None


def missing_local_paths(post: dict) -> list[str]:
    """Declared media paths that do not resolve on this runner."""
    visual = post.get("visual", {})
    if post.get("format") == "carousel":
        return [
            str(path)
            for path in (visual.get("files") or [])
            if path and not local_media_path(path).exists()
        ]

    path = visual.get("file")
    if path and not local_media_path(path).exists():
        return [str(path)]
    return []


def resolve_local_paths(post: dict) -> list[str]:
    """Ordered list of existing local media paths for the post."""
    visual = post.get("visual", {})
    if post.get("format") == "carousel":
        files = [
            resolved
            for path in (visual.get("files") or [])
            if (resolved := resolve_media_path(path))
        ]
        if files:
            return files

    path = visual.get("file")
    if not path and visual.get("source") == "library":
        hint = (visual.get("library_hint") or "").lower().split()
        lib = pathlib.Path("assets/library")
        for f in lib.glob("*"):
            if any(w in f.name.lower() for w in hint) or not hint:
                path = str(f)
                break
    resolved = resolve_media_path(path)
    if resolved:
        return [resolved]
    return []


def radio_footer_cta(post: dict) -> str | None:
    """Return the soft @Layer8CultureRadio footer CTA when a post qualifies."""
    if post.get("radio_cta") is False:
        return None
    account = str(post.get("account") or "").strip().lower()
    if account != RADIO_BRIDGE_ACCOUNT:
        return None
    fmt = str(post.get("format") or "single").strip().lower()
    if fmt == "story":
        return None
    platform = str(post.get("platform") or "").strip().lower()
    if platform == "youtube":
        return RADIO_CTA_YOUTUBE
    return RADIO_CTA_SOCIAL


def _inline_hashtag_suffix(post: dict) -> str:
    hashtags = post.get("hashtags") or []
    if not hashtags or post.get("hashtags_in_first_comment"):
        return ""
    return "\n\n" + " ".join(hashtags)


def apply_radio_footer_cta(post: dict, text: str | None = None) -> str:
    """Append the soft @Layer8CultureRadio footer when eligible and within limits."""
    caption = post["text"] if text is None else text
    if not caption or not caption.strip():
        return caption
    cta = radio_footer_cta(post)
    if not cta:
        return caption
    if RADIO_HANDLE_MARKER in caption.lower():
        return caption

    platform = str(post.get("platform") or "").strip().lower()
    char_limit = CAPTION_CHAR_LIMITS.get(platform, DEFAULT_CAPTION_CHAR_LIMIT)
    candidate = f"{caption.rstrip()}\n\n{cta}"
    if len(candidate) + len(_inline_hashtag_suffix(post)) > char_limit:
        return caption
    return candidate


def build_caption(post: dict) -> tuple[str, str | None]:
    """Return the caption and optional first comment for a queue post."""
    caption = apply_radio_footer_cta(post)
    hashtags = post.get("hashtags") or []
    first_comment = (post.get("first_comment") or "").strip()
    tag_line = " ".join(hashtags)
    if post.get("hashtags_in_first_comment") and hashtags:
        first_comment = (
            f"{first_comment}\n\n{tag_line}".strip() if first_comment else tag_line
        )
    elif hashtags:
        caption += "\n\n" + tag_line
    return caption, (first_comment or None)


def load_log(log_path: pathlib.Path) -> list[dict]:
    if not log_path.exists():
        return []
    payload = json.loads(log_path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, list) else []


def scheduled_post_ids(log: list[dict]) -> set[str]:
    return {
        str(record.get("id"))
        for record in log
        if isinstance(record, dict) and record.get("id") and record.get("scheduled") is True
    }


def append_new_log_records(log: list[dict], results: list[dict]) -> list[dict]:
    """Append results without duplicating post IDs already present in the log."""
    seen = {str(record.get("id")) for record in log if isinstance(record, dict) and record.get("id")}
    for result in results:
        post_id = str(result.get("id") or "")
        if not post_id:
            log.append(result)
            continue
        if post_id in seen:
            print(f"  ! {post_id}: already present in posted/log.json, not appending duplicate")
            continue
        log.append(result)
        seen.add(post_id)
    return log


def archive_queue_file(qpath: pathlib.Path, posted_dir: pathlib.Path) -> pathlib.Path:
    """Move queue file to posted/, avoiding same-name archive collisions."""
    target = posted_dir / qpath.name
    if not target.exists():
        qpath.rename(target)
        return target

    run_id = os.environ.get("GITHUB_RUN_ID") or str(int(time.time()))
    target = posted_dir / f"{qpath.stem}-run-{run_id}{qpath.suffix}"
    qpath.rename(target)
    print(f"  ! archive {posted_dir / qpath.name} already exists; moved queue to {target}")
    return target
