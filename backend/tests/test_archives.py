from __future__ import annotations

import ast
import hashlib
import sys
import types
import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from subtitle_info_collection.engines import archives
from subtitle_info_collection.engines.archives import save_downloaded_payloads
from subtitle_info_collection.errors import CollectorError, ErrorType
from subtitle_info_collection.models import DownloadedPayload, SubtitleCandidate


def make_candidate() -> SubtitleCandidate:
    return SubtitleCandidate(
        provider="assrt",
        provider_subtitle_id="sub-1",
        movie_id="movie-1",
        movie_title="Example Movie",
        subtitle_title="Example.Movie.2026.简英双语.srt",
        language_type="简体/英语/双语",
        subtitle_format="srt",
    )


def make_srt_bytes(repeat: int) -> bytes:
    block = "1\n00:00:01,000 --> 00:00:02,000\n你好\nHello world\n\n"
    return (block * repeat).encode()


def make_mixed_srt_bytes(bilingual: int, chinese_only: int) -> bytes:
    blocks = []
    index = 1
    for _ in range(bilingual):
        blocks.append(f"{index}\n00:00:01,000 --> 00:00:02,000\n你好\nHello world\n\n")
        index += 1
    for _ in range(chinese_only):
        blocks.append(f"{index}\n00:00:01,000 --> 00:00:02,000\n你好，这是中文字幕\n\n")
        index += 1
    return "".join(blocks).encode()


def make_zip_payload(file_name: str, content: bytes) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(file_name, content)
    return buffer.getvalue()


def test_save_downloaded_payloads_rejects_zip_with_small_real_subtitle(tmp_path):
    payload = DownloadedPayload(
        file_name="subtitle.zip",
        content=make_zip_payload("small.srt", make_srt_bytes(1)),
    )

    with pytest.raises(CollectorError, match="字幕条目过少"):
        save_downloaded_payloads([payload], tmp_path, "Example Movie", make_candidate())


def test_save_downloaded_payloads_accepts_zip_with_large_real_subtitle(tmp_path):
    payload = DownloadedPayload(
        file_name="subtitle.zip",
        content=make_zip_payload("large.srt", make_srt_bytes(2500)),
    )

    saved_paths = save_downloaded_payloads([payload], tmp_path, "Example Movie", make_candidate())

    assert len(saved_paths) == 1
    assert saved_paths[0].suffix == ".srt"
    assert saved_paths[0].stat().st_size > 100 * 1024


def test_save_downloaded_payloads_rejects_zip_below_bilingual_ratio(tmp_path):
    payload = DownloadedPayload(
        file_name="subtitle.zip",
        content=make_zip_payload("mostly-cn.srt", make_mixed_srt_bytes(2070, 930)),
    )

    with pytest.raises(CollectorError, match=r"双语占比不足\(69\.0%\)"):
        save_downloaded_payloads([payload], tmp_path, "Example Movie", make_candidate())

    assert not list(tmp_path.glob("*.srt"))


def test_save_downloaded_payloads_uses_custom_bilingual_ratio(tmp_path):
    payload = DownloadedPayload(
        file_name="subtitle.zip",
        content=make_zip_payload("half.srt", make_mixed_srt_bytes(1500, 1500)),
    )

    saved_paths = save_downloaded_payloads(
        [payload],
        tmp_path,
        "Example Movie",
        make_candidate(),
        min_bilingual_ratio=0.50,
    )

    assert len(saved_paths) == 1
    assert saved_paths[0].exists()


def test_save_downloaded_payloads_skips_invalid_archive_file_and_saves_valid_one(tmp_path):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("invalid.srt", make_mixed_srt_bytes(2070, 930))
        archive.writestr("valid.srt", make_mixed_srt_bytes(2100, 900))
    payload = DownloadedPayload(file_name="subtitle.zip", content=buffer.getvalue())

    saved_paths = save_downloaded_payloads([payload], tmp_path, "Example Movie", make_candidate())

    assert len(saved_paths) == 1
    assert saved_paths[0].exists()


def test_importing_archives_does_not_prepare_sevenzip():
    tree = ast.parse(Path(archives.__file__).read_text(encoding="utf-8"))

    top_level_calls = [
        node.value.func.id
        for node in tree.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
    ]

    assert "_ensure_sevenzip_available" not in top_level_calls


def test_rar_extraction_prepares_sevenzip_lazily(monkeypatch):
    called: list[bool] = []

    def fake_prepare() -> None:
        called.append(True)
        raise CollectorError("准备失败", ErrorType.DOWNLOAD_FAILED)

    fake_rarfile = types.ModuleType("rarfile")
    fake_rarfile.RarFile = object
    fake_rarfile.RarCannotExec = type("RarCannotExec", (Exception,), {})
    fake_rarfile.BadRarFile = type("BadRarFile", (Exception,), {})
    monkeypatch.setitem(sys.modules, "rarfile", fake_rarfile)
    monkeypatch.setattr(archives, "_prepare_sevenzip", fake_prepare)

    payload = DownloadedPayload(file_name="subtitle.rar", content=b"Rar!\x1a\x07\x00dummy")

    with pytest.raises(CollectorError, match="准备失败"):
        archives._extract_external_archive(payload, make_candidate())

    assert called == [True]


def test_verify_file_requires_matching_hash(tmp_path):
    path = tmp_path / "7za.exe"
    path.write_bytes(b"binary")
    digest = hashlib.sha256(b"binary").hexdigest()

    assert archives._verify_file(path, digest) is True
    assert archives._verify_file(path, "0" * 64) is False
    assert archives._verify_file(tmp_path / "missing.exe", digest) is False


def test_safe_filename_handles_windows_reserved_names_and_trailing_dots():
    assert archives.safe_filename("CON.txt") == "_CON.txt"
    assert archives.safe_filename("movie.srt... ") == "movie.srt"
    assert archives.safe_filename("   ") == "subtitle"
