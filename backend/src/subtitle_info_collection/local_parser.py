from __future__ import annotations

from datetime import datetime
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .adapters.tmdb import TmdbClient
from .engines.subtitle_engine import (
    MIN_VALID_SUBTITLE_BYTES,
    decode_subtitle_bytes,
    parse_subtitle_text,
    validate_is_simplified_chinese_english,
)
from .models import MovieInfo, SubtitleEntry

UNICLOUD_IMPORT_SPLIT_BYTES = 45 * 1024 * 1024

NOISE_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|4k|hdr|hdrip|brrip|bluray|blu-?ray|bdrip|"
    r"webrip|web-?dl|webdl|dvdrip|x264|x265|h264|h265|hevc|aac|dts|ddp|"
    r"atmos|remux|proper|repack|extended|imax|multi|uhd|sub|srt|ass|ssa|"
    r"chs|cht|eng|gb|big5|中字|双语|中英|简中|繁中|字幕)\b",
    re.I,
)


def validate_bilingual_subtitle(text: str) -> tuple[bool, str]:
    """Validate if subtitle contains simplified Chinese and English bilingual content.
    
    Returns:
        (is_valid, message): tuple of validation result and descriptive message
    """
    return validate_is_simplified_chinese_english(text)


@dataclass(slots=True)
class ParsedSubtitleFile:
    source_file: Path
    movie: MovieInfo
    original_subtitle_count: int
    subtitles: list[SubtitleEntry]
    matched_keyword: str = ""

    def payload(self) -> dict[str, object]:
        movie_data = self.movie.to_export_dict()
        return {
            "title": movie_data.get("nm", ""),
            "movieId": movie_data.get("movieId", ""),
            "coverUrl": movie_data.get("img", ""),
            "movieData": movie_data,
            "moviesData": [movie_data],
            "subtitlesData": [item.to_export_dict() for item in self.subtitles],
        }


@dataclass(slots=True)
class MovieExportResult:
    paths: list[Path]
    export_format: str
    split_limit_bytes: int | None = None
    oversized_records: int = 0


@dataclass(slots=True)
class SubtitleExportResult:
    paths: list[Path]
    export_format: str
    split_limit_bytes: int | None = None
    oversized_records: int = 0


@dataclass(slots=True)
class MovieSearchIndexExportResult:
    paths: list[Path]
    export_format: str
    split_limit_bytes: int | None = None
    oversized_records: int = 0


def write_movie_export_files(
    movies: list[dict[str, object]],
    output_dir: Path,
    stamp: str,
    *,
    unicloud_import_format: bool = True,
    split_limit_bytes: int = UNICLOUD_IMPORT_SPLIT_BYTES,
) -> MovieExportResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    base_path = output_dir / f"{stamp}-movies.json"

    if not unicloud_import_format:
        base_path.write_text(
            json.dumps(movies, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return MovieExportResult(paths=[base_path], export_format="json-array")

    if split_limit_bytes <= 0:
        raise ValueError("split_limit_bytes must be greater than 0")

    chunks: list[list[bytes]] = []
    current_chunk: list[bytes] = []
    current_size = 0
    oversized_records = 0

    for movie in movies:
        line = (
            json.dumps(movie, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(line) > split_limit_bytes:
            oversized_records += 1
        if current_chunk and current_size + len(line) > split_limit_bytes:
            chunks.append(current_chunk)
            current_chunk = []
            current_size = 0
        current_chunk.append(line)
        current_size += len(line)

    if current_chunk or not movies:
        chunks.append(current_chunk)

    if len(chunks) == 1:
        base_path.write_bytes(b"".join(chunks[0]))
        return MovieExportResult(
            paths=[base_path],
            export_format="unicloud-jsonl",
            split_limit_bytes=split_limit_bytes,
            oversized_records=oversized_records,
        )

    paths: list[Path] = []
    for index, chunk in enumerate(chunks, start=1):
        path = output_dir / f"{stamp}-movies-{index}.json"
        path.write_bytes(b"".join(chunk))
        paths.append(path)

    return MovieExportResult(
        paths=paths,
        export_format="unicloud-jsonl",
        split_limit_bytes=split_limit_bytes,
        oversized_records=oversized_records,
    )


def write_subtitle_export_files(
    subtitles: list[dict[str, object]],
    output_dir: Path,
    stamp: str,
    *,
    unicloud_import_format: bool = True,
    split_limit_bytes: int = UNICLOUD_IMPORT_SPLIT_BYTES,
) -> SubtitleExportResult:
    output_dir.mkdir(parents=True, exist_ok=True)
    base_path = output_dir / f"{stamp}-subtitles.json"

    if not unicloud_import_format:
        base_path.write_text(
            json.dumps(subtitles, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return SubtitleExportResult(paths=[base_path], export_format="json-array")

    if split_limit_bytes <= 0:
        raise ValueError("split_limit_bytes must be greater than 0")

    chunks: list[list[bytes]] = []
    current_chunk: list[bytes] = []
    current_size = 0
    oversized_records = 0

    for subtitle in subtitles:
        line = (
            json.dumps(subtitle, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(line) > split_limit_bytes:
            oversized_records += 1
        if current_chunk and current_size + len(line) > split_limit_bytes:
            chunks.append(current_chunk)
            current_chunk = []
            current_size = 0
        current_chunk.append(line)
        current_size += len(line)

    if current_chunk or not subtitles:
        chunks.append(current_chunk)

    if len(chunks) == 1:
        base_path.write_bytes(b"".join(chunks[0]))
        return SubtitleExportResult(
            paths=[base_path],
            export_format="unicloud-jsonl",
            split_limit_bytes=split_limit_bytes,
            oversized_records=oversized_records,
        )

    paths: list[Path] = []
    for index, chunk in enumerate(chunks, start=1):
        path = output_dir / f"{stamp}-subtitles-{index}.json"
        path.write_bytes(b"".join(chunk))
        paths.append(path)

    return SubtitleExportResult(
        paths=paths,
        export_format="unicloud-jsonl",
        split_limit_bytes=split_limit_bytes,
        oversized_records=oversized_records,
    )


def write_movie_search_index_file(
    subtitles: list[dict[str, object]],
    movies: list[dict[str, object]],
    output_dir: Path,
    stamp: str,
    *,
    unicloud_import_format: bool = True,
    split_limit_bytes: int = UNICLOUD_IMPORT_SPLIT_BYTES,
) -> MovieSearchIndexExportResult:
    """从已导出字幕和电影数据，聚合生成 movieSearchIndex 文件。

    按 movieId 聚合所有字幕的 searchTokens，合并该电影的 movieNameTokens，
    写入 NDJSON 格式的 {stamp}-movieSearchIndex.json 文件。
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    base_path = output_dir / f"{stamp}-movieSearchIndex.json"

    # Build movie name and movieNameTokens lookup
    movie_name_map: dict[str, str] = {}
    movie_name_tokens_map: dict[str, list[str]] = {}
    for movie in movies:
        mid = str(movie.get("movieId") or "")
        if mid:
            movie_name_map[mid] = str(movie.get("nm") or movie.get("title") or "")
            movie_name_tokens_map[mid] = list(movie.get("movieNameTokens") or [])

    # Group subtitle searchTokens by movieId
    token_map: dict[str, set[str]] = {}
    subtitle_count_map: dict[str, int] = {}
    for sub in subtitles:
        mid = str(sub.get("movieId") or "")
        if not mid:
            continue
        if mid not in token_map:
            token_map[mid] = set()
            subtitle_count_map[mid] = 0
        for t in (sub.get("searchTokens") or []):
            if t:
                token_map[mid].add(str(t))
        subtitle_count_map[mid] += 1

    # Build output records
    now_ms = int(datetime.now().timestamp() * 1000)
    records: list[dict[str, object]] = []
    for mid in sorted(token_map.keys()):
        token_set = token_map[mid]
        # Merge with movieNameTokens
        for t in movie_name_tokens_map.get(mid, []):
            if t:
                token_set.add(t)
        # Sort by length desc, then alphabetically for ties
        sorted_tokens = sorted(token_set, key=lambda x: (-len(x), x))
        records.append({
            "movieId": mid,
            "movieName": movie_name_map.get(mid, ""),
            "searchTokens": sorted_tokens,
            "subtitleCount": subtitle_count_map.get(mid, 0),
            "updatedAt": now_ms,
        })

    if not unicloud_import_format:
        base_path.write_text(
            json.dumps(records, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return MovieSearchIndexExportResult(paths=[base_path], export_format="json-array")

    if split_limit_bytes <= 0:
        raise ValueError("split_limit_bytes must be greater than 0")

    chunks: list[list[bytes]] = []
    current_chunk: list[bytes] = []
    current_size = 0
    oversized_records = 0

    for record in records:
        line = (
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        if len(line) > split_limit_bytes:
            oversized_records += 1
        if current_chunk and current_size + len(line) > split_limit_bytes:
            chunks.append(current_chunk)
            current_chunk = []
            current_size = 0
        current_chunk.append(line)
        current_size += len(line)

    if current_chunk or not records:
        chunks.append(current_chunk)

    if len(chunks) == 1:
        base_path.write_bytes(b"".join(chunks[0]))
        return MovieSearchIndexExportResult(
            paths=[base_path],
            export_format="unicloud-jsonl",
            split_limit_bytes=split_limit_bytes,
            oversized_records=oversized_records,
        )

    paths: list[Path] = []
    for index, chunk in enumerate(chunks, start=1):
        path = output_dir / f"{stamp}-movieSearchIndex-{index}.json"
        path.write_bytes(b"".join(chunk))
        paths.append(path)

    return MovieSearchIndexExportResult(
        paths=paths,
        export_format="unicloud-jsonl",
        split_limit_bytes=split_limit_bytes,
        oversized_records=oversized_records,
    )


def build_movie_search_keywords(filename: str) -> list[str]:
    base_name = re.sub(r"\.[^.]+$", "", Path(filename).name)
    spaced = re.sub(r"[._-]+", " ", base_name)
    cleaned = re.sub(r"[\[\(（【].*?[\]\)）】]", " ", spaced)
    cleaned = re.sub(r"\b\d{3,4}x\d{3,4}\b", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:cd|disc)\s?\d+\b", " ", cleaned, flags=re.I)
    cleaned = NOISE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    chinese = re.search(r"[\u3400-\u9fff][\u3400-\u9fffA-Za-z0-9 :：·.-]*", cleaned)
    english = re.search(r"[A-Za-z][A-Za-z0-9'’:\- ]+", cleaned)
    values = [base_name, spaced, cleaned]
    if chinese:
        values.append(chinese.group(0).strip())
    if english:
        values.append(english.group(0).strip())
    result = []
    for value in values:
        normalized = re.sub(r"\s+", " ", value).strip()
        if normalized and normalized not in result:
            result.append(normalized)
    return result


def _fallback_movie(path: Path) -> MovieInfo:
    title = build_movie_search_keywords(path.name)[-1] if build_movie_search_keywords(path.name) else path.stem
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "local"
    return MovieInfo(movie_id=f"local-{slug}", title=title, original_title=title, title_zh="")


def _normalize_local_movie_id(movie: MovieInfo) -> MovieInfo:
    if movie.movie_id.startswith("tmdb-"):
        return replace(movie, movie_id=movie.movie_id.removeprefix("tmdb-"))
    return movie


async def _match_movie(
    path: Path,
    tmdb_token: str = "",
    proxy: str | None = None,
) -> tuple[MovieInfo, str]:
    if not tmdb_token:
        return _fallback_movie(path), ""
    client = TmdbClient(tmdb_token, proxy=proxy)
    latest_keyword = ""
    for keyword in build_movie_search_keywords(path.name):
        latest_keyword = keyword
        try:
            movie = await client.search_movie(keyword)
        except Exception:
            continue
        if movie:
            return movie, keyword
    return _fallback_movie(path), latest_keyword


async def parse_local_subtitle_file(
    path: Path,
    tmdb_token: str = "",
    proxy: str | None = None,
) -> ParsedSubtitleFile:
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in {"srt", "ass"}:
        raise ValueError("仅支持 .srt 和 .ass 字幕文件")

    try:
        file_bytes = path.read_bytes()
    except Exception as e:
        raise ValueError(f"字幕文件无法读取：{e}")

    if len(file_bytes) < MIN_VALID_SUBTITLE_BYTES:
        raise ValueError(
            f"字幕文件小于 10KB，判定为无效电影字幕（当前 {len(file_bytes) / 1024:.1f} KB）"
        )

    try:
        decoded = decode_subtitle_bytes(file_bytes)
    except Exception as e:
        raise ValueError(f"字幕文件无法解码：{e}")
    
    if not decoded.content:
        raise ValueError("字幕文件无法解码")

    full_text = decoded.content
    is_valid, validation_msg = validate_bilingual_subtitle(full_text)
    if not is_valid:
        raise ValueError(f"字幕校验失败：{validation_msg}")

    movie, keyword = await _match_movie(path, tmdb_token, proxy=proxy)
    movie = _normalize_local_movie_id(movie)
    parsed = parse_subtitle_text(decoded.content, suffix, movie.movie_id)
    original_count = len(parsed)
    filtered = [
        item
        for item in parsed
        if item.zh_content.strip() and item.en_content.strip()
    ]
    if not filtered:
        raise ValueError(f"未找到包含中英文的字幕内容（原始 {original_count} 条字幕全部被过滤）")

    if len(filtered) < 5:
        raise ValueError(f"有效双语字幕条目仅 {len(filtered)} 条，不足 5 条，判定为无效电影字幕文件")

    normalized = [
        SubtitleEntry(
            subtitles_id=f"{movie.movie_id}-{index}",
            movie_id=movie.movie_id,
            start_time=item.start_time,
            end_time=item.end_time,
            zh_content=item.zh_content,
            en_content=item.en_content,
            content=item.content,
        )
        for index, item in enumerate(filtered, start=1)
    ]
    return ParsedSubtitleFile(
        source_file=path,
        movie=movie,
        original_subtitle_count=original_count,
        subtitles=normalized,
        matched_keyword=keyword,
    )
