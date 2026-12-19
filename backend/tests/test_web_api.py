from __future__ import annotations

import concurrent.futures
import os
import sys
from datetime import datetime

import pytest

from subtitle_info_collection import __version__
from subtitle_info_collection.config import (
    ENV_FIELD_META,
    AppSettings,
    EnvBootstrapResult,
)
from subtitle_info_collection.engines.subtitle_engine import MIN_VALID_SUBTITLE_BYTES
from subtitle_info_collection.web import api as api_module
from subtitle_info_collection.web.api import AppApi
from subtitle_info_collection.web.services.collection import build_task_config


ENV_KEYS_TO_RESTORE = [meta.key for meta in ENV_FIELD_META]


@pytest.fixture
def app(tmp_path, monkeypatch):
    """构造使用临时 .env 与数据目录的 AppApi。"""
    data_dir = tmp_path / "data"
    env_path = tmp_path / ".env"
    env_path.write_text(
        f"SUBTITLE_COLLECTION_DATA_DIR={data_dir}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        api_module,
        "bootstrap_env_file",
        lambda: EnvBootstrapResult(env_path=env_path, created=False),
    )

    before = {key: os.environ.get(key) for key in ENV_KEYS_TO_RESTORE}
    for key in ENV_KEYS_TO_RESTORE:
        os.environ.pop(key, None)
    instance = AppApi()
    try:
        yield instance
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_app_info_reports_version_and_paths(app, tmp_path):
    info = app.app_info()

    assert info["version"] == __version__
    assert info["envPath"] == str(tmp_path / ".env")
    assert info["dataDir"] == str((tmp_path / "data").resolve())
    assert info["platform"] == sys.platform
    assert info["frozen"] is False
    assert info["runMode"] == "source"
    assert info["minValidSubtitleBytes"] == MIN_VALID_SUBTITLE_BYTES


def test_config_list_marks_secrets_and_save_writes_env(app, tmp_path):
    groups = app.config_list()
    secrets = next(group for group in groups if group["key"] == "secrets")
    tmdb = next(field for field in secrets["fields"] if field["key"] == "TMDB_TOKEN")

    assert tmdb["secret"] is True
    assert tmdb["widget"] == "secret"

    app.config_save(
        {
            "TMDB_TOKEN": "test-token",
            "SUBTITLE_MOVIE_CONCURRENCY": "3",
        }
    )

    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "TMDB_TOKEN=test-token" in env_text
    assert "SUBTITLE_MOVIE_CONCURRENCY=3" in env_text
    assert app._settings.tmdb_token == "test-token"
    assert app._settings.movie_concurrency == 3


def test_history_list_and_reset(app):
    storage = app._storage()
    run_id = storage.create_task_run(2024, 10)
    storage.finish_task_run(
        run_id,
        "completed",
        {
            "movieCount": 2,
            "failedCount": 1,
            "downloadCount": 2,
            "downloadDir": "D:/output",
        },
    )

    result = app.history_list(page=1, page_size=10, keyword="2024")

    assert result["total"] == 1
    assert result["items"][0]["movieCount"] == 2
    assert result["items"][0]["failedCount"] == 1

    app.history_reset()
    assert app.history_list()["total"] == 0


def test_history_list_searches_and_paginates_in_storage(app):
    storage = app._storage()
    for index in range(5):
        run_id = storage.create_task_run(2020 + index, 10 + index)
        storage.finish_task_run(
            run_id,
            "completed",
            {
                "movieCount": index + 1,
                "failedCount": 0,
                "downloadCount": index + 1,
                "downloadDir": f"D:/output/{index}",
            },
        )

    first = app.history_list(page=1, page_size=2, keyword="2023")
    second = app.history_list(page=2, page_size=2, keyword="2023")

    assert first["total"] == 1
    assert first["items"][0]["year"] == 2023
    assert second["items"] == []


def test_history_maintenance_rejects_active_tasks(app):
    app._collector.set_status("running")

    with pytest.raises(RuntimeError, match="任务运行中"):
        app.history_reset()
    with pytest.raises(RuntimeError, match="任务运行中"):
        app.shell_delete_outputs()
    with pytest.raises(RuntimeError, match="任务运行中"):
        app.config_save({"TMDB_TOKEN": "test-token"})


def test_app_recovers_interrupted_runs(app):
    storage = app._storage()
    running_id = storage.create_task_run(2026, 10)
    completed_id = storage.create_task_run(2026, 10)
    storage.finish_task_run(completed_id, "completed", {})

    app._recover_interrupted_runs()

    rows = {row["id"]: row for row in storage.list_task_runs()}
    assert rows[running_id]["status"] == "aborted"
    assert rows[completed_id]["status"] == "completed"


def test_window_topmost_toggle(app):
    class FakeWindow:
        on_top = False

    app.bind_window(FakeWindow())

    assert app.app_set_always_on_top(True) is True
    assert app._window.on_top is True
    assert app.app_set_always_on_top(False) is False


def test_collector_verification_is_rejected_when_not_requested(app):
    assert app.collector_submit_verification("1234") is False
    assert app.collector_refresh_captcha() is False
    assert app.app_has_active_tasks() is False


def test_parser_start_requires_selected_files(app):
    with pytest.raises(ValueError, match="请先选择字幕文件"):
        app.parser_start({"files": []})


def test_parser_pick_files_uses_window_dialog(app, tmp_path):
    subtitle = tmp_path / "movie.srt"

    class FakeWindow:
        def create_file_dialog(self, *_args, **_kwargs):
            return [str(subtitle)]

    app.bind_window(FakeWindow())
    assert app.parser_pick_files() == [str(subtitle)]


def test_shell_delete_outputs_recreates_output_dir(app):
    data_dir = app._settings.data_dir
    output_dir = data_dir / "output"
    output_dir.mkdir(parents=True)
    (output_dir / "old.srt").write_text("old", encoding="utf-8")

    assert app.shell_delete_outputs() is True

    assert output_dir.exists()
    assert list(output_dir.iterdir()) == []


def test_shell_open_path_rejects_missing_path(app, tmp_path):
    with pytest.raises(FileNotFoundError, match="路径不存在"):
        app.shell_open_path(str(tmp_path / "missing"))


def test_config_check_returns_camel_case_payload(app, tmp_path):
    result = app.config_check()

    assert result["envPath"] == str(tmp_path / ".env")
    assert result["envExists"] is True
    assert result["dataDir"] == str((tmp_path / "data").resolve())
    assert result["minBilingualRatio"] == pytest.approx(0.70)
    assert [provider["id"] for provider in result["providers"]] == [
        "subhd",
        "assrt",
        "opensubtitles",
        "subdl",
    ]
    assert result["providers"][0]["configured"] is True
    assert result["providers"][1]["configured"] is False
    assert isinstance(result["warnings"], list)


def test_config_check_keeps_disabled_provider(app):
    app.config_save({"SUBTITLE_PROVIDER_DISABLED": "opensubtitles"})

    providers = {item["id"]: item for item in app.config_check()["providers"]}

    assert providers["opensubtitles"]["enabled"] is False


def test_config_check_falls_back_to_default_priority(app):
    app.config_save({"SUBTITLE_PROVIDER_PRIORITY": "foo,bar"})

    result = app.config_check()

    assert [item["id"] for item in result["providers"]] == [
        "subhd",
        "assrt",
        "opensubtitles",
        "subdl",
    ]
    assert any("回退" in warning for warning in result["warnings"])


def test_config_save_rejects_invalid_payloads(app):
    with pytest.raises(ValueError, match="格式不正确"):
        app.config_save(["TMDB_TOKEN"])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="未知配置项"):
        app.config_save({"UNKNOWN_KEY": "1"})
    with pytest.raises(ValueError, match="换行"):
        app.config_save({"TMDB_TOKEN": "a\nb"})
    with pytest.raises(ValueError, match="必须是数字"):
        app.config_save({"SUBTITLE_MOVIE_CONCURRENCY": "abc"})


def test_config_save_can_clear_secret(app):
    app.config_save({"ASSRT_TOKEN": "secret"})
    assert app._settings.assrt_token == "secret"

    app.config_save({"ASSRT_TOKEN": ""})

    assert app._settings.assrt_token == ""


def test_collector_start_rejects_missing_tmdb_token_without_changing_status(app):
    with pytest.raises(ValueError, match="TMDB_TOKEN"):
        app.collector_start({})

    assert app._collector.status == "idle"


def test_collector_start_rejects_unknown_provider_without_changing_status(app):
    with pytest.raises(ValueError, match="不可用"):
        app.collector_start({"providers": ["unknown"]})

    assert app._collector.status == "idle"


def test_build_task_config_uses_defaults_for_blank_fields(tmp_path):
    settings = AppSettings(data_dir=tmp_path)

    config = build_task_config(
        settings,
        {"year": "", "limit": " ", "minBilingualRatio": ""},
        tmp_path / ".env",
    )

    assert config.year == datetime.now().year
    assert config.limit == 100
    assert config.subtitle_min_bilingual_ratio == settings.subtitle_min_bilingual_ratio


def test_build_task_config_does_not_treat_zero_as_missing(tmp_path):
    settings = AppSettings(data_dir=tmp_path)

    config = build_task_config(
        settings,
        {"limit": 0, "concurrency": 0, "requestIntervalMs": 1, "minBilingualRatio": 2},
        tmp_path / ".env",
    )

    assert config.limit == 1
    assert config.movie_concurrency == 1
    assert config.request_interval_ms == settings.request_interval_ms
    assert config.subtitle_min_bilingual_ratio == 1.0


def test_build_task_config_rejects_non_numeric_and_out_of_range(tmp_path):
    settings = AppSettings(data_dir=tmp_path)

    with pytest.raises(ValueError, match="年份必须是整数"):
        build_task_config(settings, {"year": "abc"}, tmp_path / ".env")
    with pytest.raises(ValueError, match="年份需在"):
        build_task_config(settings, {"year": 0}, tmp_path / ".env")
    with pytest.raises(ValueError, match="年份需在"):
        build_task_config(
            settings,
            {"year": datetime.now().year + 2},
            tmp_path / ".env",
        )
    with pytest.raises(ValueError, match="双语最低占比必须是数字"):
        build_task_config(settings, {"minBilingualRatio": "abc"}, tmp_path / ".env")
    with pytest.raises(ValueError, match="有限数字"):
        build_task_config(settings, {"minBilingualRatio": "nan"}, tmp_path / ".env")


def test_build_task_config_keeps_requested_provider_order(tmp_path):
    settings = AppSettings(data_dir=tmp_path)

    config = build_task_config(
        settings,
        {"providers": ["assrt", "subhd", "assrt"]},
        tmp_path / ".env",
    )

    assert config.subtitle_providers == ["assrt", "subhd"]
    assert config.provider_priority == ["assrt", "subhd"]


def test_build_task_config_rejects_invalid_ocr_max_attempts(tmp_path):
    settings = AppSettings(data_dir=tmp_path, subhd_captcha_ocr_max_attempts=0)

    with pytest.raises(ValueError, match="SUBHD_CAPTCHA_OCR_MAX_ATTEMPTS"):
        build_task_config(settings, {}, tmp_path / ".env")


def test_shell_open_url_allows_http_and_rejects_other_schemes(app, monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(api_module.webbrowser, "open", lambda url: opened.append(url))

    assert app.shell_open_url("https://example.com/a") is True
    assert opened == ["https://example.com/a"]

    with pytest.raises(ValueError, match="http/https"):
        app.shell_open_url("file:///C:/Windows")
    with pytest.raises(ValueError, match="链接为空"):
        app.shell_open_url("  ")


def test_shutdown_tasks_marks_aborting_and_does_not_raise_on_timeout(app):
    future = concurrent.futures.Future()
    app._parser.set_status("running")
    app._parser.set_future(future)

    app.shutdown_tasks(timeout=0.01)

    assert app._parser.status == "aborting"
    future.cancel()


def test_automation_start_classic_validates_before_reset(app):
    with pytest.raises(ValueError, match="最大页数"):
        app.automation_start_classic({"maxPages": "0"})
    assert app._automation.status == "idle"

    with pytest.raises(ValueError, match="并发数必须是整数"):
        app.automation_start_classic({"concurrency": "abc"})
    assert app._automation.status == "idle"


def test_parser_start_rejects_blank_paths_without_changing_status(app):
    with pytest.raises(ValueError, match="请先选择字幕文件"):
        app.parser_start({"files": ["  "]})

    assert app._parser.status == "idle"


def test_history_list_tolerates_invalid_pagination(app):
    result = app.history_list(page="abc", page_size="xyz")  # type: ignore[arg-type]

    assert result["page"] == 1
    assert result["pageSize"] == 20


def test_history_list_filters_by_status(app):
    storage = app._storage()
    for status in ("completed", "partial", "aborted"):
        run_id = storage.create_task_run(2024, 10)
        storage.finish_task_run(run_id, status, {})

    result = app.history_list(status="completed,partial")

    assert {item["status"] for item in result["items"]} == {"completed", "partial"}
    assert result["total"] == 2
