"""Internal task DBs must not be listed as generated chat files."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import chat  # noqa: E402
import langgraph_agent as lg  # noqa: E402


def test_snapshot_excludes_task_db_dir():
    snap = lg._working_dir_files_mtime_snapshot()
    leaked = [
        key
        for key in snap
        if key.replace("\\", "/").lstrip("./").startswith("data/")
        or key.replace("\\", "/").lstrip("./") == "data"
    ]
    assert leaked == []


def test_internal_artifact_path_detects_user_db():
    rel = "data/users/ksdyb.db"
    abs_path = os.path.join(lg.WORKING_DIR, rel)
    assert lg.is_internal_artifact_path(rel)
    assert lg.is_internal_artifact_path(abs_path)
    assert lg.is_internal_artifact_path("data/tasks.db")
    assert not lg.is_internal_artifact_path("artifacts/ksdyb/report.pdf")
    assert not lg.is_internal_artifact_path("https://example.com/ksdyb/artifacts/report.pdf")


def test_chat_file_list_hides_internal_db():
    db_path = os.path.join(lg.WORKING_DIR, "data", "users", "ksdyb.db")
    assert chat._format_artifact_links_markdown([db_path]) == ""

    mixed = chat._format_artifact_links_markdown(
        [db_path, "https://example.com/report.pdf"]
    )
    assert "ksdyb.db" not in mixed
    assert "data/users" not in mixed
    assert "report.pdf" in mixed
    assert "### 생성된 파일" in mixed


def test_execute_code_artifact_parse_skips_internal_db():
    db_path = os.path.join(lg.WORKING_DIR, "data", "users", "ksdyb.db")
    report = os.path.join(lg.WORKING_DIR, "report.md")
    parsed = chat._parse_execute_code_artifact_paths(
        f"ok\n[artifacts]\n{db_path}\n{report}\n"
    )
    assert db_path not in parsed
    assert report in parsed
