from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def copy_build_script(tmp_path: Path) -> tuple[Path, Path]:
    project_root = tmp_path / "project"
    script_path = project_root / "scripts" / "build_windows.ps1"
    script_path.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "build_windows.ps1", script_path)
    return project_root, script_path


def run_resolve_only(project_root: Path, script_path: Path, *arguments: str) -> str:
    powershell = next(
        (
            executable
            for name in ("powershell.exe", "powershell", "pwsh")
            if (executable := shutil.which(name))
        ),
        None,
    )
    if not powershell:
        pytest.skip("当前环境没有 PowerShell")
    completed = subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
            "-ResolveOnly",
            *arguments,
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return completed.stdout.replace("\\", "/")


def test_spec_targets_webui_and_has_no_pyside_dependency():
    spec = read_text(BACKEND / "字幕采集工具.spec")

    assert "PySide6" not in spec
    assert "frontend" in spec
    assert '"webui"' in spec
    assert ".env.example" in spec
    assert "webview" in spec
    assert "velopack" in spec
    assert '".env"' not in spec


def test_build_script_builds_frontend_and_velopack_assets():
    script = read_text(ROOT / "scripts" / "build_windows.ps1")

    assert "npm" in script
    assert '"run", "build"' in script
    assert "--packId" in script
    assert "releases.win.json" in script
    assert "PySide6" not in script
    assert 'Join-Path $resolvedOutputRoot "app"' in script
    assert 'Join-Path $resolvedOutputRoot "releases"' in script


def test_resolve_only_uses_default_output_root_without_side_effects(tmp_path: Path):
    project_root, script_path = copy_build_script(tmp_path)

    output = run_resolve_only(project_root, script_path)

    expected_root = str(project_root / "dist").replace("\\", "/")
    assert f"{expected_root}/app" in output
    assert f"{expected_root}/releases" in output
    assert not (project_root / "dist").exists()


def test_resolve_only_reads_output_root_from_env(tmp_path: Path):
    project_root, script_path = copy_build_script(tmp_path)
    env_output = tmp_path / "configured-output"
    (project_root / ".env").write_text(
        f"SUBTITLE_COLLECTION_PACKAGE_DIST_DIR={env_output}\n",
        encoding="utf-8",
    )

    output = run_resolve_only(project_root, script_path)

    expected_root = str(env_output).replace("\\", "/")
    assert f"{expected_root}/app" in output
    assert f"{expected_root}/releases" in output
    assert not env_output.exists()


def test_resolve_only_cli_output_root_overrides_env(tmp_path: Path):
    project_root, script_path = copy_build_script(tmp_path)
    env_output = tmp_path / "configured-output"
    cli_output = tmp_path / "cli-output"
    (project_root / ".env").write_text(
        f"SUBTITLE_COLLECTION_PACKAGE_DIST_DIR={env_output}\n",
        encoding="utf-8",
    )

    output = run_resolve_only(project_root, script_path, "-OutputRoot", str(cli_output))

    expected_root = str(cli_output).replace("\\", "/")
    assert f"{expected_root}/app" in output
    assert f"{expected_root}/releases" in output
    assert str(env_output).replace("\\", "/") not in output
    assert not cli_output.exists()


def test_resolve_only_resolves_relative_output_root_against_project(tmp_path: Path):
    project_root, script_path = copy_build_script(tmp_path)

    output = run_resolve_only(project_root, script_path, "-OutputRoot", "relative-output")

    expected_root = str(project_root / "relative-output").replace("\\", "/")
    assert f"{expected_root}/app" in output
    assert f"{expected_root}/releases" in output
    assert not (project_root / "relative-output").exists()


def test_powershell_scripts_use_utf8_bom():
    for path in (ROOT / "scripts").glob("*.ps1"):
        data = path.read_bytes()
        assert data.startswith(b"\xef\xbb\xbf"), f"{path.name} 缺少 UTF-8 BOM"


def test_env_file_is_ignored_but_example_is_tracked():
    ignore_text = read_text(ROOT / ".gitignore")

    assert ".env" in ignore_text
    assert "!.env.example" in ignore_text
