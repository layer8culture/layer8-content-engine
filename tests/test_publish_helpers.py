import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

os.environ.setdefault("POSTIZ_URL", "https://postiz.example.test")
os.environ.setdefault("POSTIZ_API_KEY", "test-key")
import build_pr_preview  # noqa: E402
import changed_queue_files  # noqa: E402
import postiz_dedupe  # noqa: E402
import post_to_postiz  # noqa: E402
import publish_helpers  # noqa: E402


class ChangedQueueFilesTests(unittest.TestCase):
    def test_returns_changed_queue_json_files_that_still_exist(self):
        event = {
            "commits": [
                {
                    "added": [
                        "queue/2026-06-28.json",
                        "queue/2026-06-28.summary.md",
                    ],
                    "modified": ["README.md", "queue/lofi-2026-06-28.json"],
                    "removed": ["queue/old.json"],
                }
            ]
        }
        existing = {"queue/2026-06-28.json", "queue/lofi-2026-06-28.json"}

        files = changed_queue_files.changed_queue_files(event, exists=existing.__contains__)

        self.assertEqual(files, ["queue/2026-06-28.json", "queue/lofi-2026-06-28.json"])

    def test_dedupes_paths_across_commits(self):
        event = {
            "commits": [
                {"added": ["queue/2026-06-28.json"]},
                {"modified": ["queue/2026-06-28.json"]},
            ]
        }

        files = changed_queue_files.changed_queue_files(event, exists=lambda path: True)

        self.assertEqual(files, ["queue/2026-06-28.json"])

    def test_ignores_deleted_or_archived_queue_files(self):
        event = {"commits": [{"added": ["queue/2026-06-28.json"]}]}

        files = changed_queue_files.changed_queue_files(event, exists=lambda path: False)

        self.assertEqual(files, [])

    def test_git_changed_queue_files_filters_existing_queue_json(self):
        files = changed_queue_files.git_changed_queue_files(
            exists={"queue/recovery.json", "queue/other.json"}.__contains__,
            changed_paths=[
                "README.md",
                "queue/recovery.json",
                "queue/recovery.summary.md",
                "queue\\other.json",
            ],
        )

        self.assertEqual(files, ["queue/recovery.json", "queue/other.json"])

    def test_queue_files_for_publish_uses_trigger_range_when_event_has_no_queue_paths(self):
        event = {
            "before": "a" * 40,
            "after": "b" * 40,
            "commits": [],
            "head_commit": {},
        }
        calls = []

        def git_fallback(before, after):
            calls.append((before, after))
            return ["README.md", "queue/recovery.json"]

        files = changed_queue_files.queue_files_for_publish(
            event,
            fallback_all=True,
            exists={"queue/recovery.json"}.__contains__,
            git_fallback=git_fallback,
        )

        self.assertEqual(files, ["queue/recovery.json"])
        self.assertEqual(calls, [("a" * 40, "b" * 40)])

    def test_queue_files_for_publish_does_not_diff_unrelated_head(self):
        event = {"commits": [], "head_commit": {}}

        def fail_git_fallback(_before, _after):
            raise AssertionError("git fallback should require the triggering commit range")

        with self.assertRaises(ValueError):
            changed_queue_files.queue_files_for_publish(
                event, fallback_all=True, git_fallback=fail_git_fallback,
            )


class PostToPostizTests(unittest.TestCase):
    def test_resolve_local_paths_accepts_windows_style_relative_paths(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as tmp:
            original_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                assets = Path("assets") / "generated"
                assets.mkdir(parents=True)
                first = assets / "post-1-1.png"
                second = assets / "post-1-2.png"
                first.write_bytes(b"image-1")
                second.write_bytes(b"image-2")

                paths = publish_helpers.resolve_local_paths(
                    {
                        "format": "carousel",
                        "visual": {
                            "files": [
                                "assets\\generated\\post-1-1.png",
                                "assets\\generated\\post-1-2.png",
                            ]
                        },
                    }
                )
            finally:
                os.chdir(original_cwd)

            self.assertEqual(
                paths,
                [
                    str(Path("assets") / "generated" / "post-1-1.png"),
                    str(Path("assets") / "generated" / "post-1-2.png"),
                ],
            )

    def test_append_new_log_records_skips_duplicate_ids(self):
        log = [{"id": "post-1", "scheduled": True}]
        results = [
            {"id": "post-1", "scheduled": True},
            {"id": "post-2", "scheduled": True},
        ]

        updated = post_to_postiz.append_new_log_records(log, results)

        self.assertEqual([record["id"] for record in updated], ["post-1", "post-2"])

    def test_postiz_response_metadata_extracts_nested_post_id(self):
        payload = {"status": "scheduled", "posts": [{"id": "postiz-123"}]}

        metadata = post_to_postiz.postiz_response_metadata(payload)

        self.assertEqual(
            metadata,
            {"postiz_post_id": "postiz-123", "postiz_status": "scheduled", "provider_status": "scheduled"},
        )

    def test_matching_postiz_post_requires_same_content_and_time(self):
        candidate = {
            "state": "QUEUE",
            "content": "Caption\n\n#Layer8Culture",
            "publishDate": "2026-06-29T14:00:00.000Z",
            "integration": {"id": "ig-1"},
        }

        self.assertTrue(
            post_to_postiz.is_matching_existing_postiz_post(
                candidate,
                "ig-1",
                "Caption\n\n#Layer8Culture",
                "2026-06-29T10:00:00-04:00",
            )
        )
        self.assertFalse(
            post_to_postiz.is_matching_existing_postiz_post(
                candidate,
                "ig-1",
                "Different caption",
                "2026-06-29T10:00:00-04:00",
            )
        )
        self.assertTrue(
            post_to_postiz.is_matching_existing_postiz_post(
                {**candidate, "state": "PUBLISHED"},
                "ig-1",
                "Caption\n\n#Layer8Culture",
                "2026-06-29T10:00:00-04:00",
            )
        )
        self.assertFalse(
            post_to_postiz.is_matching_existing_postiz_post(
                {**candidate, "state": "ERROR"},
                "ig-1",
                "Caption\n\n#Layer8Culture",
                "2026-06-29T10:00:00-04:00",
            )
        )

    def test_schedule_rejects_instagram_carousel_with_missing_media(self):
        original_find = post_to_postiz.find_existing_postiz_duplicate
        original_upload = post_to_postiz.upload_media

        def fail_find(*_args):
            raise AssertionError("duplicate lookup should not run when media is missing")

        def fail_upload(_path):
            raise AssertionError("upload should not run when media is missing")

        post_to_postiz.find_existing_postiz_duplicate = fail_find
        post_to_postiz.upload_media = fail_upload
        try:
            result = post_to_postiz.schedule(
                {
                    "id": "post-missing-media",
                    "account": "layer8culture",
                    "platform": "instagram",
                    "format": "carousel",
                    "schedule_time": "2026-06-29T10:00:00-04:00",
                    "text": "Caption",
                    "visual": {"files": ["assets\\generated\\missing.png"]},
                }
            )
        finally:
            post_to_postiz.find_existing_postiz_duplicate = original_find
            post_to_postiz.upload_media = original_upload

        self.assertEqual(result["scheduled"], False)
        self.assertEqual(result["skip_reason"], "missing_media")
        self.assertEqual(
            result["integration_id"],
            post_to_postiz.INTEGRATIONS[("layer8culture", "instagram")],
        )
        self.assertTrue(post_to_postiz.fatal_publish_failures([result]))

    def test_schedule_skips_existing_queued_duplicate_before_uploading(self):
        original_find = post_to_postiz.find_existing_postiz_duplicate
        original_upload = post_to_postiz.upload_media
        upload_called = False

        def fake_find(integration_id, caption, schedule_time):
            self.assertEqual(integration_id, post_to_postiz.INTEGRATIONS[("layer8culture", "instagram")])
            self.assertEqual(
                caption,
                f"Caption\n\n{publish_helpers.RADIO_CTA_SOCIAL}\n\n#Layer8Culture",
            )
            self.assertEqual(schedule_time, "2026-06-29T10:00:00-04:00")
            return {"id": "postiz-existing", "state": "QUEUE"}

        def fake_upload(_path):
            nonlocal upload_called
            upload_called = True
            return {"id": "media-1", "path": "/media.png"}

        post_to_postiz.find_existing_postiz_duplicate = fake_find
        post_to_postiz.upload_media = fake_upload
        try:
            with tempfile.TemporaryDirectory(dir=ROOT / "tests") as tmp:
                media = Path(tmp) / "post-1.png"
                media.write_bytes(b"image")
                result = post_to_postiz.schedule(
                    {
                        "id": "post-1",
                        "account": "layer8culture",
                        "platform": "instagram",
                        "format": "single",
                        "schedule_time": "2026-06-29T10:00:00-04:00",
                        "text": "Caption",
                        "hashtags": ["#Layer8Culture"],
                        "visual": {"file": str(media)},
                    }
                )
        finally:
            post_to_postiz.find_existing_postiz_duplicate = original_find
            post_to_postiz.upload_media = original_upload

        self.assertFalse(upload_called)
        self.assertTrue(result["scheduled"])
        self.assertTrue(result["reconciled"])
        self.assertEqual(result["delivery_status"], "queued")
        self.assertEqual(result["postiz_post_id"], "postiz-existing")

    def test_main_leaves_queue_unarchived_on_fatal_publish_failure(self):
        original_schedule = post_to_postiz.schedule

        def fake_schedule(_post, **_kwargs):
            return {
                "scheduled": False,
                "integration_id": "ig-1",
                "skip_reason": "missing_media",
                "skip_detail": "no resolved media",
            }

        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as tmp:
            original_cwd = os.getcwd()
            try:
                os.chdir(tmp)
                queue_dir = Path("queue")
                queue_dir.mkdir()
                qpath = queue_dir / "post.json"
                qpath_abs = qpath.resolve()
                archived_abs = Path("posted").resolve() / "post.json"
                qpath.write_text(
                    "[{\"id\":\"post-1\",\"account\":\"layer8culture\","
                    "\"platform\":\"instagram\",\"format\":\"single\","
                    "\"schedule_time\":\"2026-06-29T10:00:00-04:00\","
                    "\"text\":\"Caption\",\"visual\":{}}]",
                    encoding="utf-8",
                )
                post_to_postiz.schedule = fake_schedule

                with patch.object(post_to_postiz, "require_publish_ready"), patch.object(
                    post_to_postiz, "require_approved_payload",
                    return_value={"state": "approved", "commit": "a" * 40, "revision": "approved"},
                ), self.assertRaises(SystemExit) as raised:
                    post_to_postiz.main(str(qpath))
            finally:
                post_to_postiz.schedule = original_schedule
                os.chdir(original_cwd)

            self.assertNotEqual(raised.exception.code, 0)
            self.assertTrue(qpath_abs.exists())
            self.assertFalse(archived_abs.exists())

    def test_postiz_dedupe_groups_only_queued_duplicates_for_integration(self):
        posts = [
            {
                "id": "keep",
                "state": "QUEUE",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "createdAt": "2026-06-29T12:00:00.000Z",
                "integration": {"id": "ig-1"},
            },
            {
                "id": "delete",
                "state": "QUEUE",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "createdAt": "2026-06-29T12:01:00.000Z",
                "integration": {"id": "ig-1"},
            },
            {
                "id": "published",
                "state": "PUBLISHED",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "integration": {"id": "ig-1"},
            },
            {
                "id": "other-integration",
                "state": "QUEUE",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "integration": {"id": "ig-2"},
            },
        ]

        groups = postiz_dedupe.find_duplicate_groups(posts, "ig-1")

        self.assertEqual([[post["id"] for post in group] for group in groups], [["keep", "delete"]])

    def test_postiz_dedupe_groups_all_integrations_by_default(self):
        posts = [
            {
                "id": "ig-keep",
                "state": "QUEUE",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "createdAt": "2026-06-29T12:00:00.000Z",
                "integration": {"id": "ig-1"},
            },
            {
                "id": "ig-delete",
                "state": "QUEUE",
                "content": "Caption",
                "publishDate": "2026-06-29T14:00:00.000Z",
                "createdAt": "2026-06-29T12:01:00.000Z",
                "integration": {"id": "ig-1"},
            },
            {
                "id": "yt-keep",
                "state": "QUEUE",
                "content": "Video",
                "publishDate": "2026-06-29T15:00:00.000Z",
                "createdAt": "2026-06-29T12:00:00.000Z",
                "integration": {"id": "yt-1"},
            },
            {
                "id": "yt-delete",
                "state": "QUEUE",
                "content": "Video",
                "publishDate": "2026-06-29T15:00:00.000Z",
                "createdAt": "2026-06-29T12:01:00.000Z",
                "integration": {"id": "yt-1"},
            },
        ]

        groups = postiz_dedupe.find_duplicate_groups(posts)

        self.assertEqual(
            [[post["id"] for post in group] for group in groups],
            [["ig-keep", "ig-delete"], ["yt-keep", "yt-delete"]],
        )


class BuildCaptionRadioBridgeTests(unittest.TestCase):
    def test_appends_social_radio_footer_to_layer8culture_feed_formats(self):
        for platform, fmt in (
            ("instagram", "single"),
            ("instagram", "carousel"),
            ("instagram", "reel"),
            ("tiktok", "reel"),
        ):
            with self.subTest(platform=platform, fmt=fmt):
                caption, first_comment = publish_helpers.build_caption(
                    {
                        "account": "layer8culture",
                        "platform": platform,
                        "format": fmt,
                        "text": "Builders ship systems.\n\nFollow @layer8culture.",
                        "hashtags": ["#Layer8Culture", "#AIBuilders"],
                        "hashtags_in_first_comment": True,
                    }
                )
                self.assertEqual(
                    caption,
                    "Builders ship systems.\n\nFollow @layer8culture.\n\n"
                    "Coding soundtrack I built this with → @Layer8CultureRadio",
                )
                self.assertEqual(first_comment, "#Layer8Culture #AIBuilders")

    def test_places_radio_footer_before_inline_hashtags(self):
        caption, first_comment = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "instagram",
                "format": "carousel",
                "text": "Hook line.\n\nSave this.",
                "hashtags": ["#Layer8Culture", "#AIFluency"],
            }
        )

        self.assertEqual(
            caption,
            "Hook line.\n\nSave this.\n\n"
            "Coding soundtrack I built this with → @Layer8CultureRadio\n\n"
            "#Layer8Culture #AIFluency",
        )
        self.assertIsNone(first_comment)

    def test_appends_youtube_url_footer_for_layer8culture_youtube_posts(self):
        caption, first_comment = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "youtube",
                "format": "reel",
                "text": "Build with AI.\n\nFollow Layer8Culture.",
                "hashtags": ["#Shorts", "#Layer8Culture"],
                "hashtags_in_first_comment": True,
            }
        )

        self.assertEqual(
            caption,
            "Build with AI.\n\nFollow Layer8Culture.\n\n"
            "Coding soundtrack I built this with → https://www.youtube.com/@Layer8CultureRadio",
        )
        self.assertEqual(first_comment, "#Shorts #Layer8Culture")

    def test_does_not_duplicate_when_radio_is_already_mentioned(self):
        for existing_text in (
            "Late-night coding session powered by @Layer8CultureRadio.",
            "Stream live on Layer8CultureRadio right now.",
            "Soundtrack: https://www.youtube.com/@layer8cultureradio",
        ):
            with self.subTest(existing_text=existing_text):
                caption, _ = publish_helpers.build_caption(
                    {
                        "account": "layer8culture",
                        "platform": "instagram",
                        "format": "reel",
                        "text": existing_text,
                    }
                )
                self.assertEqual(caption, existing_text)

        first_pass, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "tiktok",
                "format": "reel",
                "text": "Ship one real thing tonight.",
            }
        )
        second_pass, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "tiktok",
                "format": "reel",
                "text": first_pass,
            }
        )
        self.assertEqual(second_pass, first_pass)

    def test_skips_lofi_deallab_story_and_explicit_opt_out(self):
        cases = [
            {"account": "lofi", "platform": "instagram", "format": "single"},
            {"account": "lofi", "platform": "youtube", "format": "reel"},
            {"account": "deallab", "platform": "instagram", "format": "carousel"},
            {"account": "layer8culture", "platform": "instagram", "format": "story"},
            {
                "account": "layer8culture",
                "platform": "instagram",
                "format": "reel",
                "radio_cta": False,
            },
            {"platform": "instagram", "format": "single"},
        ]
        for post in cases:
            with self.subTest(post=post):
                caption, _ = publish_helpers.build_caption({**post, "text": "Keep exact copy."})
                self.assertEqual(caption, "Keep exact copy.")
                self.assertNotIn("Layer8CultureRadio", caption)

    def test_respects_platform_caption_character_limits(self):
        cta_suffix_len = len(f"\n\n{publish_helpers.RADIO_CTA_SOCIAL}")
        at_limit_text = "A" * (2200 - cta_suffix_len)
        over_limit_text = "A" * (2200 - cta_suffix_len + 1)

        caption_fit, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "instagram",
                "format": "carousel",
                "text": at_limit_text,
                "hashtags": ["#Layer8Culture"],
                "hashtags_in_first_comment": True,
            }
        )
        self.assertEqual(len(caption_fit), 2200)
        self.assertIn(publish_helpers.RADIO_CTA_SOCIAL, caption_fit)

        caption_skip, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "instagram",
                "format": "carousel",
                "text": over_limit_text,
                "hashtags": ["#Layer8Culture"],
                "hashtags_in_first_comment": True,
            }
        )
        self.assertEqual(caption_skip, over_limit_text)
        self.assertNotIn("Layer8CultureRadio", caption_skip)

        inline_tags = ["#Layer8Culture", "#AIBuilders"]
        inline_len = len("\n\n" + " ".join(inline_tags))
        inline_over_text = "B" * (2200 - inline_len - cta_suffix_len + 1)
        caption_inline_skip, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "instagram",
                "format": "single",
                "text": inline_over_text,
                "hashtags": inline_tags,
            }
        )
        self.assertEqual(caption_inline_skip, f"{inline_over_text}\n\n{' '.join(inline_tags)}")
        self.assertLessEqual(len(caption_inline_skip), 2200)
        self.assertNotIn("Layer8CultureRadio", caption_inline_skip)

        yt_over_text = "C" * (5000 - len(f"\n\n{publish_helpers.RADIO_CTA_YOUTUBE}") + 1)
        yt_skip, _ = publish_helpers.build_caption(
            {
                "account": "layer8culture",
                "platform": "youtube",
                "format": "reel",
                "text": yt_over_text,
            }
        )
        self.assertEqual(yt_skip, yt_over_text)

    def test_pr_preview_renders_radio_footer_for_layer8culture_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets_dir = Path(tmp)
            l8_md = build_pr_preview.render_post(
                {
                    "id": "20260901-layer8culture-instagram-1",
                    "account": "layer8culture",
                    "category": "Build in Public",
                    "platform": "instagram",
                    "format": "reel",
                    "schedule_time": "2026-09-01T10:00:00-04:00",
                    "text": "Hook line.",
                },
                1,
                "layer8culture/layer8-content-engine",
                "abc123",
                assets_dir,
            )
            self.assertIn(publish_helpers.RADIO_CTA_SOCIAL, l8_md)

            lofi_md = build_pr_preview.render_post(
                {
                    "id": "20260901-lofi-instagram-1",
                    "account": "lofi",
                    "category": "loop-reel",
                    "platform": "instagram",
                    "format": "reel",
                    "schedule_time": "2026-09-01T10:00:00-04:00",
                    "text": "Late-night coding session.",
                },
                1,
                "layer8culture/layer8-content-engine",
                "abc123",
                assets_dir,
            )
            self.assertNotIn(publish_helpers.RADIO_CTA_SOCIAL, lofi_md)


if __name__ == "__main__":
    unittest.main()
