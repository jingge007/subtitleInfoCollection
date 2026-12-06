from __future__ import annotations

import asyncio
import math
from datetime import datetime
from pathlib import Path
from typing import Any

from ...config import (
    MIN_REQUEST_INTERVAL_MS,
    AppSettings,
    evaluate_config,
)
from ...models import TaskConfig
from ...orchestrator import CollectionControl, SubtitleCollectionOrchestrator
from ...storage import AppStorage
from ..tasks import TaskContext


# 判断前端参数是否缺省（空串与 None 视为未填写）
def _is_missing(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# 把前端数值参数转换为整数，非数字直接报错
def _parse_int_option(value: Any, label: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须是整数") from exc


# 把前端数值参数转换为浮点数，非数字直接报错
def _parse_float_option(value: Any, label: str) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须是数字") from exc


# 按首次出现去重，保持用户拖动后的顺序
def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


# 将前端采集参数与本地配置合并为领域任务配置
def build_task_config(
    settings: AppSettings,
    options: dict[str, Any],
    env_path: Path | None = None,
) -> TaskConfig:
    check = evaluate_config(settings, env_path)
    available = {provider.id: provider for provider in check.providers if provider.enabled}
    raw_providers = options.get("providers")
    if isinstance(raw_providers, list) and raw_providers:
        requested = _dedupe([str(item).strip().lower() for item in raw_providers if str(item).strip()])
    else:
        requested = list(settings.provider_priority)
    if not requested:
        raise ValueError("请至少选择一个字幕源")
    unavailable = [provider for provider in requested if provider not in available]
    if unavailable:
        raise ValueError(f"以下字幕源不可用：{'、'.join(unavailable)}")
    if not any(available[provider].configured for provider in requested):
        raise ValueError("所选字幕源均未完成配置，请先在配置页填写密钥")

    current_year = datetime.now().year
    year = current_year
    if not _is_missing(options.get("year")):
        year = _parse_int_option(options.get("year"), "年份")
        if year <= 0 or year > current_year + 1:
            raise ValueError(f"年份需在 1～{current_year + 1} 之间")

    limit = 100
    if not _is_missing(options.get("limit")):
        limit = _parse_int_option(options.get("limit"), "采集数量")
    limit = max(1, min(1000, limit))

    concurrency = settings.movie_concurrency
    if not _is_missing(options.get("concurrency")):
        concurrency = _parse_int_option(options.get("concurrency"), "并发数")
    concurrency = max(1, min(4, concurrency))

    request_interval_ms = settings.request_interval_ms
    if not _is_missing(options.get("requestIntervalMs")):
        request_interval_ms = _parse_int_option(options.get("requestIntervalMs"), "请求间隔")
    request_interval_ms = max(MIN_REQUEST_INTERVAL_MS, request_interval_ms)

    min_bilingual_ratio = settings.subtitle_min_bilingual_ratio
    if not _is_missing(options.get("minBilingualRatio")):
        min_bilingual_ratio = _parse_float_option(options.get("minBilingualRatio"), "双语最低占比")
    if not math.isfinite(min_bilingual_ratio):
        raise ValueError("双语最低占比必须是有限数字")
    min_bilingual_ratio = max(0.0, min(1.0, min_bilingual_ratio))

    max_attempts = settings.subhd_captcha_ocr_max_attempts
    if max_attempts is not None and max_attempts <= 0:
        raise ValueError("SUBHD_CAPTCHA_OCR_MAX_ATTEMPTS 必须为正整数或留空")

    return TaskConfig(
        year=year,
        limit=limit,
        subtitle_providers=list(requested),
        subtitle_min_bilingual_ratio=min_bilingual_ratio,
        request_interval_ms=request_interval_ms,
        movie_concurrency=concurrency,
        output_root=settings.data_dir / "output",
        tmdb_token=settings.tmdb_token,
        assrt_token=settings.assrt_token,
        assrt_api_base_url=settings.assrt_api_base_url,
        assrt_site_base_url=settings.assrt_site_base_url,
        subdl_api_key=settings.subdl_api_key,
        subdl_base_url=settings.subdl_base_url,
        subdl_download_base_url=settings.subdl_download_base_url,
        subdl_languages=settings.subdl_languages,
        subdl_include_traditional=settings.subdl_include_traditional,
        opensubtitles_api_key=settings.opensubtitles_api_key,
        opensubtitles_username=settings.opensubtitles_username,
        opensubtitles_password=settings.opensubtitles_password,
        opensubtitles_base_url=settings.opensubtitles_base_url,
        opensubtitles_user_agent=settings.opensubtitles_user_agent,
        provider_priority=list(requested),
        provider_disabled=settings.provider_disabled,
        subhd_captcha_ocr_enabled=settings.subhd_captcha_ocr_enabled,
        subhd_captcha_auto_submit_min_confidence=(
            settings.subhd_captcha_auto_submit_min_confidence
        ),
        subhd_captcha_ocr_max_attempts=max_attempts,
        subhd_search_timeout=settings.subhd_search_timeout,
        provider_search_timeout=settings.provider_search_timeout,
        subhd_download_timeout=settings.subhd_download_timeout,
        provider_download_timeout=settings.provider_download_timeout,
        proxies=settings.proxies(),
    )


# 转发编排器进度到 Web 任务上下文
def _forward_progress(context: TaskContext, payload: dict[str, Any]) -> None:
    if "current" in payload:
        context.set_progress(
            int(payload.get("current") or 0),
            int(payload.get("total") or 0),
            str(payload.get("currentMovie") or ""),
        )
    stats: dict[str, Any] = {}
    if "movieCount" in payload:
        stats.update(
            movieCount=int(payload.get("movieCount") or 0),
            failedCount=int(payload.get("failedCount") or 0),
            downloadCount=int(payload.get("downloadCount") or 0),
        )
    download_dir = str(payload.get("downloadDir") or "").strip()
    if download_dir:
        stats["downloadDir"] = download_dir
    provider_stats = payload.get("providerStats")
    if isinstance(provider_stats, dict):
        stats["providerStats"] = provider_stats
    if stats:
        context.update_stats(**stats)


# 执行完整字幕采集流程并写回任务状态
async def run_collection(
    context: TaskContext,
    config: TaskConfig,
    captcha_sound_enabled: bool,
    storage: AppStorage,
    control: CollectionControl,
) -> None:
    context.captcha_sound_enabled = captcha_sound_enabled
    context.set_status("running")
    try:
        orchestrator = SubtitleCollectionOrchestrator(
            storage=storage,
            log=context.append_log,
            progress=lambda payload: _forward_progress(context, payload),
            request_verification=context.request_verification,
            control=control,
        )
        result = await orchestrator.run(config)
        stats = {
            "movieCount": int(result.get("movieCount") or 0),
            "downloadCount": int(result.get("downloadCount") or 0),
            "failedCount": int(result.get("failedCount") or 0),
            "downloadDir": str(result.get("downloadDir") or ""),
        }
        context.update_stats(**stats)
        context.set_progress(
            int(result.get("movieCount") or 0),
            int(result.get("movieCount") or 0),
        )
        if control.is_aborted():
            context.set_status("aborted")
            context.append_log("采集已中止，已完成结果已保留")
        else:
            context.set_status("finished")
            context.append_log("采集完成")
    except asyncio.CancelledError:
        context.set_status("aborted")
        context.append_log("采集任务已中止")
        raise
    except Exception as exc:  # noqa: BLE001
        context.set_status("error", error=str(exc))
        context.append_log(f"采集失败：{exc}")
