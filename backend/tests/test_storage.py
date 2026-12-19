from contextlib import closing

from subtitle_info_collection.models import MovieInfo, SubtitleCandidate
from subtitle_info_collection.orchestrator import get_run_paths
from subtitle_info_collection.storage import AppStorage


def test_storage_saves_task_movie_and_candidate(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    run_id = storage.create_task_run(2026, 5)
    storage.save_movie(MovieInfo(movie_id="tmdb-1", title="Example", year=2026))
    storage.save_candidate(
        SubtitleCandidate(
            provider="subhd",
            provider_subtitle_id="s1",
            movie_id="tmdb-1",
            movie_title="Example",
            subtitle_title="Example.简英双语.srt",
            subtitle_format="srt",
        )
    )
    storage.finish_task_run(run_id, "completed", {"bestCount": 1})
    rows = storage.list_task_runs()
    assert rows[0]["status"] == "completed"
    assert rows[0]["result"]["bestCount"] == 1


def test_storage_clears_task_runs_only(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    run_id = storage.create_task_run(2026, 5)
    storage.save_movie(MovieInfo(movie_id="tmdb-1", title="Example", year=2026))
    storage.save_candidate(
        SubtitleCandidate(
            provider="subhd",
            provider_subtitle_id="s1",
            movie_id="tmdb-1",
            movie_title="Example",
            subtitle_title="Example.简英双语.srt",
            subtitle_format="srt",
        )
    )
    storage.finish_task_run(run_id, "completed", {"bestCount": 1})

    storage.clear_task_runs()

    assert storage.list_task_runs() == []


def test_storage_returns_task_center_summary(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    run_id = storage.create_task_run(2026, 3)
    storage.finish_task_run(
        run_id,
        "completed",
        {
            "movieCount": 3,
            "bestCount": 2,
            "failedCount": 1,
            "downloadCount": 2,
            "subtitlePackagePath": "C:/data/output/subtitles.zip",
            "latestRecords": [
                {
                    "movieTitleZh": "示例电影",
                    "movieTitle": "Example Movie",
                    "provider": "subhd",
                    "subtitleTitle": "Example.简英双语.srt",
                    "totalScore": 98.5,
                }
            ],
            "sourceHealth": {"subhd": {"healthy": True}},
            "providerStats": {"subhd": {"hitCount": 2}},
        },
    )

    summary = storage.task_center_summary()

    assert summary["totals"]["runs"] == 1
    assert summary["totals"]["movies"] == 3
    assert summary["totals"]["best"] == 2
    assert summary["totals"]["failed"] == 1
    assert summary["totals"]["downloads"] == 2
    assert summary["latest_records"][0]["movieTitleZh"] == "示例电影"
    assert summary["recent_runs"][0]["status"] == "completed"
    assert summary["source_health"]["subhd"]["healthy"] is True


def test_run_paths_write_downloads_directly_in_task_output_dir(tmp_path):
    paths = get_run_paths(tmp_path, 2026, 10)

    assert paths.download_dir == paths.output_dir
    assert paths.download_dir.parent == tmp_path


def test_list_task_runs_page_filters_by_status_and_keyword(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    for year, status in ((2024, "completed"), (2024, "partial"), (2024, "aborted"), (2025, "completed")):
        run_id = storage.create_task_run(year, 10)
        storage.finish_task_run(run_id, status, {"note": "100% 完成"})

    by_status, status_total = storage.list_task_runs_page(status="completed,partial,completed")
    by_keyword, keyword_total = storage.list_task_runs_page(keyword="2024", status="aborted")
    by_literal_percent, percent_total = storage.list_task_runs_page(keyword="100%")

    assert status_total == 3
    assert {row["status"] for row in by_status} == {"completed", "partial"}
    assert keyword_total == 1
    assert by_keyword[0]["status"] == "aborted"
    assert percent_total == 4
    assert len(by_literal_percent) == 4


def test_storage_closes_connections_and_enables_wal(tmp_path):
    database = tmp_path / "app.sqlite3"
    storage = AppStorage(database)
    storage.create_task_run(2024, 1)

    connection = storage._connect()
    try:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        connection.close()

    assert database.exists()


def test_storage_batch_saves_movies_and_candidates(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    storage.save_movies(
        [
            MovieInfo(movie_id="tmdb-1", title="One", year=2026),
            MovieInfo(movie_id="tmdb-2", title="Two", year=2026),
        ]
    )
    storage.save_candidates(
        [
            SubtitleCandidate(
                provider="subhd",
                provider_subtitle_id="s1",
                movie_id="tmdb-1",
                movie_title="One",
                subtitle_title="One.srt",
                subtitle_format="srt",
            ),
            SubtitleCandidate(
                provider="subdl",
                provider_subtitle_id="s2",
                movie_id="tmdb-2",
                movie_title="Two",
                subtitle_title="Two.srt",
                subtitle_format="srt",
            ),
        ]
    )

    with closing(storage._connect()) as connection:
        movie_count = connection.execute("select count(*) from movies").fetchone()[0]
        candidate_count = connection.execute(
            "select count(*) from subtitle_candidates"
        ).fetchone()[0]

    assert movie_count == 2
    assert candidate_count == 2


def test_storage_recovers_only_running_task_runs(tmp_path):
    storage = AppStorage(tmp_path / "app.sqlite3")
    running_id = storage.create_task_run(2026, 10)
    completed_id = storage.create_task_run(2026, 10)
    storage.finish_task_run(completed_id, "completed", {"movieCount": 1})

    recovered = storage.recover_interrupted_runs()
    rows = {row["id"]: row for row in storage.list_task_runs()}

    assert recovered == 1
    assert rows[running_id]["status"] == "aborted"
    assert rows[running_id]["finished_at"]
    assert rows[running_id]["result"]["error"]
    assert rows[completed_id]["status"] == "completed"
    assert storage.recover_interrupted_runs() == 0
