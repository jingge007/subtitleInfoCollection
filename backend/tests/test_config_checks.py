from pathlib import Path
import threading
from datetime import datetime

import pytest
from dotenv import dotenv_values

from subtitle_info_collection.config import (
    DEFAULT_PROVIDER_PRIORITY,
    ENV_FIELD_META,
    AppSettings,
    bootstrap_env_file,
    evaluate_config,
    parse_csv,
    read_env_values,
    upsert_env_values,
)
from subtitle_info_collection.models import TaskConfig
from subtitle_info_collection import config as config_module


ENV_KEYS = [
    "TMDB_TOKEN",
    "ASSRT_TOKEN",
    "ASSRT_API_BASE_URL",
    "ASSRT_SITE_BASE_URL",
    "SUBDL_API_KEY",
    "SUBDL_BASE_URL",
    "SUBDL_DOWNLOAD_BASE_URL",
    "SUBDL_LANGUAGES",
    "SUBDL_INCLUDE_TRADITIONAL",
    "OPENSUBTITLES_API_KEY",
    "OPENSUBTITLES_USERNAME",
    "OPENSUBTITLES_PASSWORD",
    "OPENSUBTITLES_BASE_URL",
    "OPENSUBTITLES_USER_AGENT",
    "TODAYS_LINES_USERNAME",
    "TODAYS_LINES_PASSWORD",
    "TODAYS_LINES_TOKEN",
    "TODAYS_LINES_TOKEN_TIME",
    "BAIDU_TRANSLATE_APP_ID",
    "BAIDU_TRANSLATE_SECRET",
    "SUBTITLE_PROVIDER_PRIORITY",
    "SUBTITLE_PROVIDER_DISABLED",
    "SUBTITLE_REQUEST_INTERVAL_MS",
    "SUBTITLE_MOVIE_CONCURRENCY",
    "SUBTITLE_MIN_BILINGUAL_RATIO",
    "SUBHD_CAPTCHA_OCR_ENABLED",
    "SUBHD_CAPTCHA_AUTO_SUBMIT_MIN_CONFIDENCE",
    "SUBHD_CAPTCHA_OCR_MAX_ATTEMPTS",
    "SUBHD_SEARCH_TIMEOUT",
    "PROVIDER_SEARCH_TIMEOUT",
    "SUBHD_DOWNLOAD_TIMEOUT",
    "PROVIDER_DOWNLOAD_TIMEOUT",
    "CAPTCHA_SOUND_ENABLED",
    "SUBTITLE_COLLECTION_PACKAGE_DIST_DIR",
    "SUBTITLE_COLLECTION_DATA_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
]


def test_bootstrap_env_file_copies_example_without_overwriting(tmp_path):
    example = tmp_path / ".env.example"
    env = tmp_path / ".env"
    example.write_text("TMDB_TOKEN=\nSUBTITLE_COLLECTION_DATA_DIR=\n", encoding="utf-8")

    first = bootstrap_env_file(tmp_path)
    second = bootstrap_env_file(tmp_path)

    assert first.created is True
    assert second.created is False
    assert env.read_text(encoding="utf-8") == example.read_text(encoding="utf-8")


def test_bootstrap_env_file_uses_pyinstaller_internal_template(tmp_path):
    internal = tmp_path / "_internal"
    internal.mkdir()
    example = internal / ".env.example"
    env = tmp_path / ".env"
    example.write_text("TMDB_TOKEN=packaged\n", encoding="utf-8")

    result = bootstrap_env_file(tmp_path)

    assert result.created is True
    assert result.env_path == env
    assert env.read_text(encoding="utf-8") == "TMDB_TOKEN=packaged\n"


def test_app_config_dir_follows_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert config_module.app_config_dir() == (tmp_path / "subtitleInfoCollection").resolve()


def test_bootstrap_env_file_migrates_legacy_exe_env(monkeypatch, tmp_path):
    exe_dir = tmp_path / "app"
    exe_dir.mkdir()
    legacy_env = exe_dir / ".env"
    legacy_env.write_text("TMDB_TOKEN=legacy\n", encoding="utf-8")
    appdata = tmp_path / "appdata"

    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(config_module.sys, "executable", str(exe_dir / "app.exe"))

    result = bootstrap_env_file()

    target = appdata / "subtitleInfoCollection" / ".env"
    assert result.env_path == target
    assert result.created is True
    assert result.migrated_from == legacy_env
    assert target.read_text(encoding="utf-8") == "TMDB_TOKEN=legacy\n"
    assert legacy_env.exists()


def test_bootstrap_env_file_keeps_appdata_env_when_present(monkeypatch, tmp_path):
    exe_dir = tmp_path / "app"
    exe_dir.mkdir()
    (exe_dir / ".env").write_text("TMDB_TOKEN=legacy\n", encoding="utf-8")
    appdata = tmp_path / "appdata"
    target = appdata / "subtitleInfoCollection" / ".env"
    target.parent.mkdir(parents=True)
    target.write_text("TMDB_TOKEN=current\n", encoding="utf-8")

    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(config_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(config_module.sys, "executable", str(exe_dir / "app.exe"))

    result = bootstrap_env_file()

    assert result.env_path == target
    assert result.created is False
    assert result.migrated_from is None
    assert target.read_text(encoding="utf-8") == "TMDB_TOKEN=current\n"


def test_bootstrap_env_file_does_not_migrate_for_explicit_root(tmp_path):
    example = tmp_path / ".env.example"
    example.write_text("TMDB_TOKEN=\n", encoding="utf-8")

    result = bootstrap_env_file(tmp_path)

    assert result.created is True
    assert result.migrated_from is None
    assert result.env_path == tmp_path / ".env"


def test_evaluate_config_reports_missing_tokens_and_provider_readiness(tmp_path):
    settings = AppSettings(
        data_dir=tmp_path,
        tmdb_token="",
        assrt_token="",
        opensubtitles_api_key="",
        opensubtitles_username="",
        opensubtitles_password="",
        provider_disabled=["opensubtitles"],
    )

    result = evaluate_config(settings, tmp_path / ".env")

    assert result.ready is False
    assert result.env_exists is False
    assert result.tmdb_configured is False
    assert result.data_dir_exists is True
    assert result.enabled_provider_count == 3
    assert result.configured_provider_count == 1
    assert [provider.id for provider in result.providers] == [
        "subhd",
        "assrt",
        "opensubtitles",
        "subdl",
    ]
    assert result.providers[0].configured is True
    assert result.providers[1].configured is False
    assert result.providers[2].enabled is False
    assert result.providers[3].configured is False
    assert any("TMDb" in warning for warning in result.warnings)


def test_env_example_documents_each_config_item_in_chinese():
    env_example = (Path(__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8")
    lines = env_example.splitlines()

    for key in ENV_KEYS:
        key_index = next(index for index, line in enumerate(lines) if line.startswith(f"{key}="))
        previous = lines[key_index - 1] if key_index > 0 else ""
        assert previous.startswith("#")
        assert any("\u4e00" <= char <= "\u9fff" for char in previous)


def test_app_settings_reads_and_clamps_subtitle_min_bilingual_ratio(tmp_path):
    env = tmp_path / ".env"

    env.write_text("SUBTITLE_MIN_BILINGUAL_RATIO=0.55\n", encoding="utf-8")
    assert AppSettings.from_env(env).subtitle_min_bilingual_ratio == 0.55

    env.write_text("SUBTITLE_MIN_BILINGUAL_RATIO=\n", encoding="utf-8")
    assert AppSettings.from_env(env).subtitle_min_bilingual_ratio == 0.70

    env.write_text("SUBTITLE_MIN_BILINGUAL_RATIO=not-a-number\n", encoding="utf-8")
    assert AppSettings.from_env(env).subtitle_min_bilingual_ratio == 0.70

    env.write_text("SUBTITLE_MIN_BILINGUAL_RATIO=1.25\n", encoding="utf-8")
    assert AppSettings.from_env(env).subtitle_min_bilingual_ratio == 1.0

    env.write_text("SUBTITLE_MIN_BILINGUAL_RATIO=-0.25\n", encoding="utf-8")
    assert AppSettings.from_env(env).subtitle_min_bilingual_ratio == 0.0


def test_upsert_env_values_preserves_comments_and_updates_secrets(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# TMDB_TOKEN：测试注释\n"
        "TMDB_TOKEN=old-token\n"
        "\n"
        "# ASSRT_TOKEN：另一注释\n"
        "ASSRT_TOKEN=\n",
        encoding="utf-8",
    )

    upsert_env_values(
        env,
        {
            "TMDB_TOKEN": "new-token",
            "ASSRT_TOKEN": "assrt-secret",
            "HTTP_PROXY": "http://127.0.0.1:7890",
        },
    )

    text = env.read_text(encoding="utf-8")
    assert "# TMDB_TOKEN：测试注释" in text
    assert "TMDB_TOKEN=new-token" in text
    assert "# ASSRT_TOKEN：另一注释" in text
    assert "ASSRT_TOKEN=assrt-secret" in text
    assert "HTTP_PROXY=http://127.0.0.1:7890" in text


def test_app_settings_reads_automation_and_package_fields(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "TODAYS_LINES_USERNAME=user@example.com\n"
        "TODAYS_LINES_PASSWORD=secret\n"
        "TODAYS_LINES_TOKEN=cached-token\n"
        "TODAYS_LINES_TOKEN_TIME=123456\n"
        "BAIDU_TRANSLATE_APP_ID=app-id\n"
        "BAIDU_TRANSLATE_SECRET=app-secret\n"
        "SUBTITLE_COLLECTION_PACKAGE_DIST_DIR=D:\\dist\\app\n"
        "SUBHD_CAPTCHA_OCR_MAX_ATTEMPTS=12\n"
        "SUBHD_SEARCH_TIMEOUT=\n"
        "PROVIDER_SEARCH_TIMEOUT=\n",
        encoding="utf-8",
    )

    settings = AppSettings.from_env(env)
    assert settings.todays_lines_username == "user@example.com"
    assert settings.todays_lines_password == "secret"
    assert settings.todays_lines_token == "cached-token"
    assert settings.todays_lines_token_time == "123456"
    assert settings.baidu_translate_app_id == "app-id"
    assert settings.baidu_translate_secret == "app-secret"
    assert settings.package_dist_dir == r"D:\dist\app"
    assert settings.subhd_captcha_ocr_max_attempts == 12
    assert settings.subhd_search_timeout == 120
    assert settings.provider_search_timeout == 90
    assert settings.subhd_download_timeout == 180
    assert settings.provider_download_timeout == 60


def test_app_settings_clamps_request_interval_floor(tmp_path):
    from subtitle_info_collection.config import MIN_REQUEST_INTERVAL_MS

    env = tmp_path / ".env"
    env.write_text("SUBTITLE_REQUEST_INTERVAL_MS=1000\n", encoding="utf-8")
    assert AppSettings.from_env(env).request_interval_ms == MIN_REQUEST_INTERVAL_MS


def test_env_field_meta_covers_all_env_keys():
    meta_keys = {item.key for item in ENV_FIELD_META}
    assert meta_keys == set(ENV_KEYS)


def test_app_settings_to_env_values_roundtrip_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TMDB_TOKEN=abc\nSUBTITLE_MOVIE_CONCURRENCY=3\n", encoding="utf-8")
    settings = AppSettings.from_env(env)
    values = settings.to_env_values()
    assert set(ENV_KEYS).issubset(set(values))
    assert values["TMDB_TOKEN"] == "abc"
    assert values["SUBTITLE_MOVIE_CONCURRENCY"] == "3"


def test_upsert_env_values_roundtrips_through_dotenv(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TMDB_TOKEN=\n", encoding="utf-8")

    upsert_env_values(
        env,
        {
            "TMDB_TOKEN": "a #b",
            "ASSRT_TOKEN": "it's",
            "SUBTITLE_COLLECTION_DATA_DIR": r"D:\Program Files\subs",
            "SUBTITLE_PROVIDER_PRIORITY": "  spaced  ",
            "TODAYS_LINES_TOKEN": "plain-token",
        },
    )

    parsed = dotenv_values(env, interpolate=False, encoding="utf-8")
    assert parsed["TMDB_TOKEN"] == "a #b"
    assert parsed["ASSRT_TOKEN"] == "it's"
    assert parsed["SUBTITLE_COLLECTION_DATA_DIR"] == r"D:\Program Files\subs"
    assert parsed["SUBTITLE_PROVIDER_PRIORITY"] == "  spaced  "
    assert parsed["TODAYS_LINES_TOKEN"] == "plain-token"


def test_upsert_env_values_rejects_interpolation_and_unsafe_backslash(tmp_path):
    env = tmp_path / ".env"

    with pytest.raises(ValueError, match="插值"):
        upsert_env_values(env, {"TMDB_TOKEN": "${HOME}"})
    with pytest.raises(ValueError, match="反斜杠结尾"):
        upsert_env_values(env, {"TMDB_TOKEN": "abc\\"})


def test_upsert_env_values_allows_path_roots_and_unc(tmp_path):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")

    upsert_env_values(
        env,
        {
            "SUBTITLE_COLLECTION_DATA_DIR": "D:\\",
            "SUBTITLE_COLLECTION_PACKAGE_DIST_DIR": "\\\\server\\share\\",
        },
    )

    parsed = dotenv_values(env, interpolate=False, encoding="utf-8")
    assert parsed["SUBTITLE_COLLECTION_DATA_DIR"] == "D:\\"
    assert parsed["SUBTITLE_COLLECTION_PACKAGE_DIST_DIR"] == "\\\\server\\share\\"


# 路径结尾反斜杠且含特殊字符时应拒绝，不能静默改写成正斜杠
def test_upsert_env_values_rejects_ambiguous_trailing_backslash_path(tmp_path):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="反斜杠结尾"):
        upsert_env_values(env, {"SUBTITLE_COLLECTION_DATA_DIR": "D:\\it's\\"})
    with pytest.raises(ValueError, match="反斜杠结尾"):
        upsert_env_values(env, {"SUBTITLE_COLLECTION_DATA_DIR": "D:\\a #b\\"})
    assert not env.read_text(encoding="utf-8").strip()


def test_upsert_env_values_keeps_empty_path_empty(tmp_path):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")

    upsert_env_values(env, {"SUBTITLE_COLLECTION_DATA_DIR": ""})

    assert dotenv_values(env, interpolate=False, encoding="utf-8")[
        "SUBTITLE_COLLECTION_DATA_DIR"
    ] == ""


def test_upsert_env_values_preserves_crlf(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"TMDB_TOKEN=old\r\nASSRT_TOKEN=x\r\n")

    upsert_env_values(env, {"TMDB_TOKEN": "new"})

    data = env.read_bytes()
    assert b"\r\n" in data
    assert b"\n" not in data.replace(b"\r\n", b"")
    assert dotenv_values(env, interpolate=False, encoding="utf-8")["TMDB_TOKEN"] == "new"


def test_upsert_env_values_serializes_concurrent_writes(tmp_path):
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    barrier = threading.Barrier(2)

    def writer(key: str, prefix: str) -> None:
        barrier.wait()
        for index in range(20):
            upsert_env_values(env, {key: f"{prefix}-{index}"})

    threads = [
        threading.Thread(target=writer, args=("TMDB_TOKEN", "a")),
        threading.Thread(target=writer, args=("ASSRT_TOKEN", "b")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    parsed = dotenv_values(env, interpolate=False, encoding="utf-8")
    assert parsed["TMDB_TOKEN"] == "a-19"
    assert parsed["ASSRT_TOKEN"] == "b-19"


def test_read_env_values_matches_dotenv_decoding(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "TMDB_TOKEN='a #b'\nASSRT_TOKEN='it\\'s'\nSUBTITLE_PROVIDER_PRIORITY=  spaced  \n",
        encoding="utf-8",
    )

    values = read_env_values(env)
    parsed = dotenv_values(env, interpolate=False, encoding="utf-8")

    assert values == {key: "" if value is None else str(value) for key, value in parsed.items()}


def test_app_settings_keeps_interpolation_literal(tmp_path):
    env = tmp_path / ".env"
    env.write_text("TMDB_TOKEN='pa${HOME}'\n", encoding="utf-8")

    assert AppSettings.from_env(env).tmdb_token == "pa${HOME}"


def test_bootstrap_env_file_strips_bom_from_existing_env(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"\xef\xbb\xbfTMDB_TOKEN=abc\n")

    result = bootstrap_env_file(tmp_path)

    assert result.created is False
    assert result.env_path == env
    assert not env.read_bytes().startswith(b"\xef\xbb\xbf")
    assert AppSettings.from_env(env).tmdb_token == "abc"


def test_parse_csv_preserves_order_and_deduplicates():
    assert parse_csv("subhd, SubHD ,assrt") == ["subhd", "assrt"]


def test_task_config_defaults_align_with_provider_priority():
    config = TaskConfig()

    assert config.subtitle_providers == DEFAULT_PROVIDER_PRIORITY
    assert config.provider_priority == DEFAULT_PROVIDER_PRIORITY
    assert config.year == datetime.now().year
    assert config.subdl_languages == "ZH"
