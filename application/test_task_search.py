"""Search previous tasks by title or message content."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from application import task_store


class TaskSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmpdir.name) / "search-user.db")
        self.user_id = "search-user"
        self._patches = [
            patch("application.task_store.working_user_db_path", return_value=self.db_path),
            patch("application.task_store.restore_user_db", return_value=False),
            patch("application.task_store.flush_persist"),
            patch("application.task_store.schedule_persist"),
        ]
        for item in self._patches:
            item.start()

    def tearDown(self) -> None:
        for item in self._patches:
            item.stop()
        self._tmpdir.cleanup()

    def test_search_matches_title_and_message_content(self) -> None:
        titled = task_store.create_task(
            self.user_id, title="AWS 솔루션 아키텍트 그리기", persist=False
        )
        messaged = task_store.create_task(
            self.user_id, title="일반 대화", persist=False
        )
        other = task_store.create_task(self.user_id, title="관련 없는 작업", persist=False)
        task_store.add_message(
            messaged["id"],
            "user",
            "논문 그래픽 초록을 다시 그려 주세요",
            user_id=self.user_id,
        )
        task_store.add_message(
            other["id"],
            "assistant",
            "오늘 날씨는 맑습니다",
            user_id=self.user_id,
        )

        title_hits = task_store.search_tasks(self.user_id, "아키텍트")
        self.assertEqual([row["id"] for row in title_hits], [titled["id"]])

        message_hits = task_store.search_tasks(self.user_id, "그래픽 초록")
        self.assertEqual([row["id"] for row in message_hits], [messaged["id"]])
        self.assertIn("그래픽 초록", message_hits[0].get("snippet") or "")

        self.assertEqual(task_store.search_tasks(self.user_id, "없는검색어"), [])
        self.assertEqual(task_store.search_tasks(self.user_id, "   "), [])

    def test_search_treats_like_wildcards_as_literals(self) -> None:
        percent = task_store.create_task(self.user_id, title="진행률 50% 보고", persist=False)
        task_store.create_task(self.user_id, title="진행률 보고", persist=False)

        hits = task_store.search_tasks(self.user_id, "50%")
        self.assertEqual([row["id"] for row in hits], [percent["id"]])


if __name__ == "__main__":
    unittest.main()
