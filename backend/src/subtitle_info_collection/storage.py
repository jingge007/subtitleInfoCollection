from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .models import MovieInfo, SubtitleCandidate, now_iso

DB_STATUSES = {"completed", "partial", "failed", "aborted", "running"}

_MOVIE_UPSERT_SQL = """
insert into movies (
    movie_id, tmdb_id, title, original_title, title_zh, year, rating,
    vote_count, release_date, raw_json, updated_at
)
values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
on conflict(movie_id) do update set
    tmdb_id = excluded.tmdb_id,
    title = excluded.title,
    original_title = excluded.original_title,
    title_zh = excluded.title_zh,
    year = excluded.year,
    rating = excluded.rating,
    vote_count = excluded.vote_count,
    release_date = excluded.release_date,
    raw_json = excluded.raw_json,
    updated_at = excluded.updated_at
"""

_CANDIDATE_UPSERT_SQL = """
insert into subtitle_candidates (
    provider, provider_subtitle_id, movie_id, subtitle_title, subtitle_format,
    language_type, download_count, total_score, raw_json, updated_at
)
values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
on conflict(provider, provider_subtitle_id, movie_id) do update set
    subtitle_title = excluded.subtitle_title,
    subtitle_format = excluded.subtitle_format,
    language_type = excluded.language_type,
    download_count = excluded.download_count,
    total_score = excluded.total_score,
    raw_json = excluded.raw_json,
    updated_at = excluded.updated_at
"""


# 转义 LIKE 通配符，避免用户关键字被当作模式
def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AppStorage:
    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    def _init_schema(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                create table if not exists task_runs (
                    id integer primary key autoincrement,
                    started_at text not null,
                    finished_at text,
                    year integer,
                    limit_count integer,
                    status text not null,
                    result_json text not null default '{}'
                );

                create table if not exists movies (
                    movie_id text primary key,
                    tmdb_id integer,
                    title text,
                    original_title text,
                    title_zh text,
                    year integer,
                    rating real,
                    vote_count integer,
                    release_date text,
                    raw_json text,
                    updated_at text not null
                );

                create table if not exists subtitle_candidates (
                    provider text not null,
                    provider_subtitle_id text not null,
                    movie_id text not null,
                    subtitle_title text,
                    subtitle_format text,
                    language_type text,
                    download_count integer,
                    total_score real,
                    raw_json text,
                    updated_at text not null,
                    primary key (provider, provider_subtitle_id, movie_id)
                );
                """
            )

    def create_task_run(self, year: int, limit: int) -> int:
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                insert into task_runs (started_at, year, limit_count, status)
                values (?, ?, ?, ?)
                """,
                (now_iso(), year, limit, "running"),
            )
            return int(cursor.lastrowid)

    def finish_task_run(self, run_id: int, status: str, result: dict[str, Any]) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """
                update task_runs
                set finished_at = ?, status = ?, result_json = ?
                where id = ?
                """,
                (now_iso(), status, json.dumps(result, ensure_ascii=False), run_id),
            )

    def list_task_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with closing(self._connect()) as connection, connection:
            rows = connection.execute(
                """
                select id, started_at, finished_at, year, limit_count, status, result_json
                from task_runs
                order by id desc
                limit ?
                """,
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["result"] = json.loads(item.pop("result_json") or "{}")
            except json.JSONDecodeError:
                item["result"] = {}
            return_key_map = {"limit_count": "limit"}
            for old, new in return_key_map.items():
                item[new] = item.pop(old)
            result.append(item)
        return result

    # 按关键字与状态分页查询任务历史，搜索与总数都由 SQLite 完成
    def list_task_runs_page(
        self,
        page: int = 1,
        page_size: int = 20,
        keyword: str = "",
        status: str = "",
    ) -> tuple[list[dict[str, Any]], int]:
        page = max(1, int(page))
        page_size = min(max(1, int(page_size)), 200)
        offset = (page - 1) * page_size
        text = str(keyword or "").strip()
        clauses: list[str] = []
        params: list[Any] = []
        if text:
            pattern = f"%{_escape_like(text)}%"
            clauses.append(
                "("
                "cast(year as text) like ? escape '\\' "
                "or lower(status) like lower(?) escape '\\' "
                "or lower(started_at) like lower(?) escape '\\' "
                "or lower(result_json) like lower(?) escape '\\'"
                ")"
            )
            params.extend([pattern, pattern, pattern, pattern])
        statuses = [
            item.strip().lower()
            for item in str(status or "").split(",")
            if item.strip()
        ]
        statuses = [item for item in dict.fromkeys(statuses) if item in DB_STATUSES]
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"lower(status) in ({placeholders})")
            params.extend(statuses)
        where_sql = f"where {' and '.join(clauses)}" if clauses else ""

        with closing(self._connect()) as connection, connection:
            total = int(
                connection.execute(
                    f"select count(*) from task_runs {where_sql}",
                    params,
                ).fetchone()[0]
            )
            rows = connection.execute(
                f"""
                select id, started_at, finished_at, year, limit_count, status, result_json
                from task_runs
                {where_sql}
                order by id desc
                limit ? offset ?
                """,
                [*params, page_size, offset],
            ).fetchall()

        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["result"] = json.loads(item.pop("result_json") or "{}")
            except json.JSONDecodeError:
                item["result"] = {}
            item["limit"] = item.pop("limit_count")
            result.append(item)
        return result, total

    def task_center_summary(self, limit: int = 6) -> dict[str, Any]:
        recent_runs = self.list_task_runs(limit)
        totals = {
            "runs": len(recent_runs),
            "movies": 0,
            "best": 0,
            "failed": 0,
            "downloads": 0,
        }
        latest_records: list[dict[str, Any]] = []
        source_health: dict[str, Any] = {}
        provider_stats: dict[str, Any] = {}
        package_path = ""

        for run in recent_runs:
            result = run.get("result", {})
            totals["movies"] += int(result.get("movieCount") or 0)
            totals["best"] += int(result.get("bestCount") or 0)
            totals["failed"] += int(result.get("failedCount") or 0)
            totals["downloads"] += int(result.get("downloadCount") or 0)
            if not latest_records:
                latest_records = list(result.get("latestRecords") or [])[:5]
            if not source_health:
                source_health = dict(result.get("sourceHealth") or {})
            if not provider_stats:
                provider_stats = dict(result.get("providerStats") or {})
            if not package_path:
                package_path = str(result.get("downloadDir") or "")

        return {
            "totals": totals,
            "recent_runs": recent_runs,
            "latest_records": latest_records,
            "source_health": source_health,
            "provider_stats": provider_stats,
            "package_path": package_path,
        }

    def clear_task_runs(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute("delete from task_runs")

    def delete_task_runs_by_ids(self, ids: list[str]) -> None:
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        with closing(self._connect()) as connection, connection:
            connection.execute(f"delete from task_runs where id in ({placeholders})", ids)

    # 把上次异常退出遗留的运行中记录标记为已中止
    def recover_interrupted_runs(self) -> int:
        result = json.dumps(
            {"error": "应用异常退出，任务未正常结束"},
            ensure_ascii=False,
        )
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                """
                update task_runs
                set finished_at = ?, status = 'aborted', result_json = ?
                where status = 'running' and finished_at is null
                """,
                (now_iso(), result),
            )
            return int(cursor.rowcount or 0)

    # 批量保存电影信息，单事务提交减少连接与写入次数
    def save_movies(self, movies: list[MovieInfo]) -> None:
        if not movies:
            return
        updated_at = now_iso()
        rows = [
            (
                movie.movie_id,
                movie.tmdb_id,
                movie.title,
                movie.original_title,
                movie.title_zh,
                movie.year,
                movie.rating,
                movie.vote_count,
                movie.release_date,
                json.dumps(movie.raw, ensure_ascii=False),
                updated_at,
            )
            for movie in movies
        ]
        with closing(self._connect()) as connection, connection:
            connection.executemany(_MOVIE_UPSERT_SQL, rows)

    def save_movie(self, movie: MovieInfo) -> None:
        self.save_movies([movie])

    # 批量保存字幕候选，单事务提交减少连接与写入次数
    def save_candidates(self, candidates: list[SubtitleCandidate]) -> None:
        if not candidates:
            return
        updated_at = now_iso()
        rows = [
            (
                candidate.provider,
                candidate.provider_subtitle_id,
                candidate.movie_id,
                candidate.subtitle_title,
                candidate.subtitle_format,
                candidate.language_type,
                candidate.download_count,
                candidate.total_score,
                json.dumps(candidate.to_export_dict(), ensure_ascii=False),
                updated_at,
            )
            for candidate in candidates
        ]
        with closing(self._connect()) as connection, connection:
            connection.executemany(_CANDIDATE_UPSERT_SQL, rows)

    def save_candidate(self, candidate: SubtitleCandidate) -> None:
        self.save_candidates([candidate])
