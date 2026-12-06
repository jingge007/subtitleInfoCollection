from __future__ import annotations

import base64

from subtitle_info_collection.engines.captcha_solver import (
    _OcrAttempt,
    _vote_best_result,
    solve_captcha_data_uri,
)


def test_vote_best_result_returns_message_without_type_error():
    attempts = [
        _OcrAttempt("ABCD", 0.80, "prep-1"),
        _OcrAttempt("ABCD", 0.70, "prep-2"),
        _OcrAttempt("XY", 0.90, "prep-3"),
    ]

    best = _vote_best_result(attempts)

    assert best is not None
    assert best.text == "ABCD"
    assert "voted from 3 attempts" in best.message
    assert "2 agreed" in best.message


def test_vote_best_result_prefers_four_character_majority():
    attempts = [
        _OcrAttempt("AB", 0.99, "short"),
        _OcrAttempt("WXYZ", 0.60, "long-1"),
        _OcrAttempt("WXYZ", 0.60, "long-2"),
    ]

    best = _vote_best_result(attempts)

    assert best is not None
    assert best.text == "WXYZ"


def test_vote_best_result_returns_none_for_empty_attempts():
    assert _vote_best_result([]) is None


def test_solve_captcha_data_uri_accepts_max_attempts():
    payload = base64.b64encode(b"not-an-image").decode("ascii")

    result = solve_captcha_data_uri(
        f"data:image/png;base64,{payload}",
        max_attempts=2,
    )

    assert result.text == ""
