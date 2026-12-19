from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

import pytest

from subtitle_info_collection.adapters.base import DownloadContext, ProviderHealth
from subtitle_info_collection.engines.subtitle_engine import CandidateValidation
from subtitle_info_collection.models import (
    DownloadedPayload,
    MovieInfo,
    SubtitleCandidate,
    TaskConfig,
)
from subtitle_info_collection.orchestrator import (
    CollectionControl,
    SubtitleCollectionOrchestrator,
)
from subtitle_info_collection.storage import AppStorage


def _movie(title: str = "Test Movie") -> MovieInfo:
    return MovieInfo(
        movie_id=f"tmdb-{title}",
        tmdb_id=1,
        title=title,
        title_zh=title,
        original_title=title,
        year=2024,
        rating=8.0,
        vote_count=1000,
        popularity=10.0,
    )


def _candidate(provider: str, subtitle_id: str = "1") -> SubtitleCandidate:
    return SubtitleCandidate(
        provider=provider,
        provider_subtitle_id=subtitle_id,
        movie_id="tmdb-1",
        movie_title="Test Movie",
        movie_title_zh="Test Movie",
        subtitle_title=f"{provider}-双语-srt",
        language_type="简体/英语/双语",
        subtitle_format="srt",
        download_url=f"https://example.com/{provider}/{subtitle_id}",
        detail_url=f"https://example.com/{provider}/{subtitle_id}",
        description="简体 英文 双语",
    )


def _srt_bytes() -> bytes:
    block = "1\n00:00:01,000 --> 00:00:02,000\n你好\nHello\n\n"
    return (block * 40).encode("utf-8")


class ControllableProvider:
    def __init__(self, provider_id: str = "assrt") -> None:
        self.id = provider_id
        self.download_supported = True
        self.search_titles: list[str] = []
        self._gate = asyncio.Event()
        self._gate.set()
        self._started = asyncio.Event()

    # 阻塞后续 search，便于测试暂停窗口
    def hold(self) -> None:
        self._gate.clear()

    # 放开 search 阻塞
    def release(self) -> None:
        self._gate.set()

    async def health(self) -> ProviderHealth:
        return ProviderHealth(self.id, enabled=True, healthy=True)

    async def search(self, movie: MovieInfo, log=None) -> list[SubtitleCandidate]:
        self.search_titles.append(movie.title)
        self._started.set()
        await self._gate.wait()
        await asyncio.sleep(0.02)
        return [_candidate(self.id, subtitle_id=movie.title)]

    async def download(self, candidate: SubtitleCandidate, context: DownloadContext):
        return [DownloadedPayload(file_name=f"{self.id}.srt", content=_srt_bytes())]


def _patch_orch(monkeypatch: pytest.MonkeyPatch, movies: list[MovieInfo], provider: ControllableProvider):
    async def fake_resolve(self, config):
        return movies

    monkeypatch.setattr(SubtitleCollectionOrchestrator, "_resolve_movies", fake_resolve)
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.create_provider_registry",
        lambda config: {provider.id: provider},
    )
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.select_providers",
        lambda config, registry: [registry[provider.id]],
    )
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.validate_candidate_metadata",
        lambda candidate, lenient=False: CandidateValidation(valid=True, subtitle_format="srt"),
    )
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.has_movie_identity_match",
        lambda scored, movie: True,
    )
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.score_candidate",
        lambda candidate, movie: candidate,
    )


def _config(tmp_path: Path, limit: int = 3) -> TaskConfig:
    return TaskConfig(
        year=2024,
        limit=limit,
        request_interval_ms=0,
        movie_concurrency=1,
        subtitle_providers=["assrt"],
        provider_priority=["assrt"],
        subtitle_min_bilingual_ratio=0.0,
        output_root=tmp_path,
        assrt_token="token",
    )


@pytest.mark.asyncio
async def test_pause_blocks_next_movie_until_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB"), _movie("MovieC")]
    provider = ControllableProvider()
    control = CollectionControl()
    _patch_orch(monkeypatch, movies, provider)

    orch = SubtitleCollectionOrchestrator(control=control)
    task = asyncio.create_task(orch.run(_config(tmp_path)))

    await asyncio.wait_for(provider._started.wait(), timeout=2)
    provider.hold()
    control.pause()
    await asyncio.sleep(0.05)
    provider.release()
    await asyncio.sleep(0.15)
    assert provider.search_titles == ["MovieA"]

    control.resume()
    result = await asyncio.wait_for(task, timeout=5)
    assert result["runStatus"] == "completed"
    assert provider.search_titles == ["MovieA", "MovieB", "MovieC"]
    assert result["downloadCount"] == 3


@pytest.mark.asyncio
async def test_abort_skips_remaining_movies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB"), _movie("MovieC")]
    provider = ControllableProvider()
    control = CollectionControl()
    _patch_orch(monkeypatch, movies, provider)

    orch = SubtitleCollectionOrchestrator(control=control)
    task = asyncio.create_task(orch.run(_config(tmp_path)))

    await asyncio.wait_for(provider._started.wait(), timeout=2)
    provider.hold()
    control.abort()
    provider.release()
    result = await asyncio.wait_for(task, timeout=5)

    assert result["runStatus"] == "aborted"
    assert provider.search_titles == ["MovieA"]
    assert result["downloadCount"] == 1
    assert result["movieCount"] == 3


@pytest.mark.asyncio
async def test_live_stats_movie_total_and_success_fail_realtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB"), _movie("MovieC")]
    provider = ControllableProvider()
    _patch_orch(monkeypatch, movies, provider)
    progress_payloads: list[dict] = []

    orch = SubtitleCollectionOrchestrator(progress=progress_payloads.append)
    result = await orch.run(_config(tmp_path))

    assert result["runStatus"] == "completed"
    assert result["movieCount"] == 3
    assert result["downloadCount"] == 3
    assert result["failedCount"] == 0
    # 建目录后立即推送 downloadDir（此时电影数仍为 0）
    assert progress_payloads
    assert progress_payloads[0].get("downloadDir")
    assert int(progress_payloads[0]["movieCount"]) == 0
    assert isinstance(progress_payloads[0].get("providerStats"), dict)
    assert "assrt" in progress_payloads[0]["providerStats"]
    assert int(progress_payloads[0]["providerStats"]["assrt"]["downloadCount"]) == 0
    movie_counts = [
        int(p["movieCount"])
        for p in progress_payloads
        if "movieCount" in p and int(p["movieCount"]) > 0
    ]
    # 拉表后电影卡固定为总数，不再按开始数递增
    assert movie_counts
    assert movie_counts[0] == 3
    assert set(movie_counts) == {3}
    assert all(p.get("downloadDir") for p in progress_payloads if "movieCount" in p)
    assert all(isinstance(p.get("providerStats"), dict) for p in progress_payloads if "movieCount" in p)

    # 每完成一部：成功或失败实时 +1，且成功+失败=已完成
    completion_payloads = [
        p for p in progress_payloads if p.get("current") is not None
    ]
    assert len(completion_payloads) == 3
    for payload in completion_payloads:
        current = int(payload["current"])
        success = int(payload["downloadCount"])
        failed = int(payload["failedCount"])
        assert success + failed == current
    assert int(completion_payloads[-1]["downloadCount"]) == 3
    assert int(completion_payloads[-1]["failedCount"]) == 0
    assert int(completion_payloads[-1]["providerStats"]["assrt"]["downloadCount"]) == 3
    assert isinstance(result.get("providerStats"), dict)
    assert int(result["providerStats"]["assrt"]["downloadCount"]) == 3


@pytest.mark.asyncio
async def test_live_stats_movie_failure_counts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB")]

    class EmptySearchProvider(ControllableProvider):
        async def search(self, movie: MovieInfo, log=None) -> list[SubtitleCandidate]:
            self.search_titles.append(movie.title)
            return []

    provider = EmptySearchProvider()
    _patch_orch(monkeypatch, movies, provider)
    progress_payloads: list[dict] = []

    orch = SubtitleCollectionOrchestrator(progress=progress_payloads.append)
    result = await orch.run(_config(tmp_path, limit=2))

    assert result["runStatus"] == "completed"
    assert result["movieCount"] == 2
    assert result["downloadCount"] == 0
    assert result["failedCount"] == 2
    # 明细事件可多于电影级失败数，但卡片口径是电影数
    assert len(result["failedRecords"]) >= 2

    completion_payloads = [
        p for p in progress_payloads if p.get("current") is not None
    ]
    assert len(completion_payloads) == 2
    for payload in completion_payloads:
        assert int(payload["downloadCount"]) + int(payload["failedCount"]) == int(
            payload["current"]
        )
    assert int(completion_payloads[-1]["failedCount"]) == 2


@pytest.mark.asyncio
async def test_collection_control_interruptible_sleep_stops_on_abort():
    control = CollectionControl()
    control.bind_loop(asyncio.get_running_loop())
    t0 = asyncio.get_running_loop().time()
    sleeper = asyncio.create_task(control.interruptible_sleep(2.0))
    await asyncio.sleep(0.05)
    control.abort()
    await asyncio.wait_for(sleeper, timeout=1)
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed < 1.0


class EmptySearchProvider(ControllableProvider):
    async def search(self, movie: MovieInfo, log=None) -> list[SubtitleCandidate]:
        self.search_titles.append(movie.title)
        return []


@pytest.mark.asyncio
async def test_partial_status_written_when_some_movies_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB")]
    provider = EmptySearchProvider()
    _patch_orch(monkeypatch, movies, provider)
    storage = AppStorage(tmp_path / "app.sqlite3")

    orch = SubtitleCollectionOrchestrator(storage=storage)
    result = await orch.run(_config(tmp_path, limit=2))

    assert result["runStatus"] == "completed"
    assert result["failedCount"] == 2
    assert storage.list_task_runs()[0]["status"] == "partial"


class RecordingStorage:
    def __init__(self, inner: AppStorage) -> None:
        self.inner = inner
        self.threads: list[int] = []

    def _record(self) -> None:
        self.threads.append(threading.get_ident())

    def create_task_run(self, year: int, limit: int) -> int:
        self._record()
        return self.inner.create_task_run(year, limit)

    def save_movies(self, movies) -> None:
        self._record()
        self.inner.save_movies(movies)

    def save_candidates(self, candidates) -> None:
        self._record()
        self.inner.save_candidates(candidates)

    def finish_task_run(self, run_id: int, status: str, result: dict) -> None:
        self._record()
        self.inner.finish_task_run(run_id, status, result)


@pytest.mark.asyncio
async def test_storage_writes_run_off_event_loop_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA")]
    provider = ControllableProvider()
    _patch_orch(monkeypatch, movies, provider)
    storage = RecordingStorage(AppStorage(tmp_path / "app.sqlite3"))
    main_thread = threading.get_ident()

    result = await SubtitleCollectionOrchestrator(storage=storage).run(
        _config(tmp_path, limit=1)
    )

    assert result["downloadCount"] == 1
    assert storage.threads
    assert all(thread_id != main_thread for thread_id in storage.threads)


@pytest.mark.asyncio
async def test_storage_failure_does_not_abort_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA")]
    provider = ControllableProvider()
    _patch_orch(monkeypatch, movies, provider)

    class FailingStorage:
        def create_task_run(self, year: int, limit: int) -> int:
            raise sqlite3.OperationalError("database is locked")

        def save_movies(self, movies) -> None:
            raise sqlite3.OperationalError("database is locked")

        def save_candidates(self, candidates) -> None:
            raise sqlite3.OperationalError("database is locked")

        def finish_task_run(self, run_id: int, status: str, result: dict) -> None:
            raise sqlite3.OperationalError("database is locked")

    logs: list[str] = []
    result = await SubtitleCollectionOrchestrator(
        storage=FailingStorage(),
        log=logs.append,
    ).run(_config(tmp_path, limit=1))

    assert result["runStatus"] == "completed"
    assert result["downloadCount"] == 1
    assert any("创建任务记录失败" in line for line in logs)
    assert any("保存电影列表失败" in line for line in logs)
    assert any("保存字幕候选失败" in line for line in logs)


@pytest.mark.asyncio
async def test_aborted_status_stays_aborted_even_with_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB")]
    control = CollectionControl()

    class AbortingEmptyProvider(ControllableProvider):
        async def search(self, movie: MovieInfo, log=None) -> list[SubtitleCandidate]:
            self.search_titles.append(movie.title)
            control.abort()
            return []

    provider = AbortingEmptyProvider()
    _patch_orch(monkeypatch, movies, provider)
    storage = AppStorage(tmp_path / "app.sqlite3")

    orch = SubtitleCollectionOrchestrator(storage=storage, control=control)
    result = await orch.run(_config(tmp_path, limit=2))

    assert result["runStatus"] == "aborted"
    assert storage.list_task_runs()[0]["status"] == "aborted"


class FixedIdProvider(ControllableProvider):
    def __init__(self, provider_id: str, movies: set[str], fail: bool = False) -> None:
        super().__init__(provider_id)
        self.movies = movies
        self.fail = fail

    async def search(self, movie: MovieInfo, log=None) -> list[SubtitleCandidate]:
        self.search_titles.append(movie.title)
        if movie.title not in self.movies:
            return []
        return [
            SubtitleCandidate(
                provider=self.id,
                provider_subtitle_id="shared-id",
                movie_id=movie.movie_id,
                movie_title=movie.title,
                movie_title_zh=movie.title,
                subtitle_title=f"{self.id}-双语-srt",
                language_type="简体/英语/双语",
                subtitle_format="srt",
                download_url=f"https://example.com/{self.id}/shared-id",
                detail_url=f"https://example.com/{self.id}/shared-id",
                description="简体 英文 双语",
            )
        ]

    async def download(self, candidate: SubtitleCandidate, context: DownloadContext):
        if self.fail:
            raise RuntimeError("下载失败")
        return [DownloadedPayload(file_name=f"{self.id}.srt", content=_srt_bytes())]


@pytest.mark.asyncio
async def test_download_success_requires_same_provider_and_subtitle_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    movies = [_movie("MovieA"), _movie("MovieB")]
    first = FixedIdProvider("subdl", movies={"MovieA"})
    second = FixedIdProvider("assrt", movies={"MovieB"}, fail=True)
    _patch_orch(monkeypatch, movies, first)
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.create_provider_registry",
        lambda config: {first.id: first, second.id: second},
    )
    monkeypatch.setattr(
        "subtitle_info_collection.orchestrator.select_providers",
        lambda config, registry: [first, second],
    )
    config = _config(tmp_path, limit=2)
    config.subtitle_providers = ["subdl", "assrt"]
    config.provider_priority = ["subdl", "assrt"]

    orch = SubtitleCollectionOrchestrator()
    result = await orch.run(config)

    assert result["downloadCount"] == 1
    assert result["failedCount"] == 1
    assert second.search_titles == ["MovieB"]
