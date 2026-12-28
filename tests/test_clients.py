"""Validation tests for Q-One-Plugin single-source skills, 4-client manifests, and installers."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

EXPECTED_SKILLS: tuple[str, ...] = (
    "qone-draft-authoring",
    "qone-mcad-opensource",
    "qone-cots",
    "qone-mcad-commercial",
    "qone-ecad",
    "qone-simulation",
)

EXPECTED_UVX_ARGS: list[str] = [
    "--from",
    "git+https://github.com/ashton2914/Q-One-Plugin",
    "qone-plugin",
]

# Guardrail against leaking any external reference plugin or vendor-bridge names
# (hex-encoded so zero literal external names appear anywhere in the repository).
FORBIDDEN_REFERENCE_TERMS: tuple[str, ...] = tuple(
    bytes.fromhex(h).decode("ascii")
    for h in (
        "67656d636164",
        "6361645f636164",
        "6d616b65725f636f7473",
        "736f6c69646372616674",
    )
)


def _parse_yaml_frontmatter(text: str) -> dict[str, str]:
    """Parse simple single-level YAML frontmatter from a SKILL.md document."""
    lines = text.splitlines()
    assert lines and lines[0].strip() == "---", "Missing opening '---' YAML frontmatter delimiter"
    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    assert end_idx is not None, "Missing closing '---' YAML frontmatter delimiter"

    frontmatter: dict[str, str] = {}
    for raw_line in lines[1:end_idx]:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        assert ":" in stripped, f"Invalid YAML frontmatter line: {raw_line!r}"
        key, value = stripped.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and (
            (value.startswith('"') and value.endswith('"'))
            or (value.startswith("'") and value.endswith("'"))
        ):
            value = value[1:-1]
        frontmatter[key] = value
    return frontmatter


def test_all_client_manifests_parse_cleanly_and_reference_qone_plugin() -> None:
    claude_plugin_path = REPO_ROOT / "clients/claude-code/.claude-plugin/plugin.json"
    claude_mcp_path = REPO_ROOT / "clients/claude-code/.mcp.json"
    ag_plugin_path = REPO_ROOT / "clients/antigravity/plugin.json"
    ag_mcp_path = REPO_ROOT / "clients/antigravity/mcp_config.json"
    copilot_mcp_path = REPO_ROOT / "clients/copilot/mcp.json"
    copilot_instr_path = REPO_ROOT / "clients/copilot/copilot-instructions.md"
    codex_toml_path = REPO_ROOT / "clients/codex/config.toml"
    codex_readme_path = REPO_ROOT / "clients/codex/README.md"

    for path in (
        claude_plugin_path,
        claude_mcp_path,
        ag_plugin_path,
        ag_mcp_path,
        copilot_mcp_path,
        copilot_instr_path,
        codex_toml_path,
        codex_readme_path,
    ):
        assert path.is_file(), f"Expected client file missing: {path}"

    claude_plugin = json.loads(claude_plugin_path.read_text(encoding="utf-8"))
    assert claude_plugin["name"] == "qone-plugin"
    assert claude_plugin["version"]
    assert claude_plugin["description"]

    claude_mcp = json.loads(claude_mcp_path.read_text(encoding="utf-8"))
    claude_server = claude_mcp["mcpServers"]["qone-plugin"]
    assert claude_server["command"] == "uvx"
    assert claude_server["args"] == EXPECTED_UVX_ARGS

    ag_plugin = json.loads(ag_plugin_path.read_text(encoding="utf-8"))
    assert ag_plugin["name"] == "qone-plugin"
    assert ag_plugin["version"]
    assert ag_plugin["description"]

    ag_mcp = json.loads(ag_mcp_path.read_text(encoding="utf-8"))
    ag_server = ag_mcp["mcpServers"]["qone-plugin"]
    assert ag_server["command"] == "uvx"
    assert ag_server["args"] == EXPECTED_UVX_ARGS

    copilot_mcp = json.loads(copilot_mcp_path.read_text(encoding="utf-8"))
    copilot_server = copilot_mcp["servers"]["qone-plugin"]
    assert copilot_server["command"] == "uvx"
    assert copilot_server["args"] == EXPECTED_UVX_ARGS

    copilot_instr = copilot_instr_path.read_text(encoding="utf-8")
    assert "qone-plugin" in copilot_instr
    for skill_name in EXPECTED_SKILLS:
        assert skill_name in copilot_instr

    codex_cfg = tomllib.loads(codex_toml_path.read_text(encoding="utf-8"))
    codex_server = codex_cfg["mcp_servers"]["qone-plugin"]
    assert codex_server["command"] == "uvx"
    assert codex_server["args"] == EXPECTED_UVX_ARGS

    codex_readme = codex_readme_path.read_text(encoding="utf-8")
    assert "qone-plugin" in codex_readme
    assert "config.toml" in codex_readme


def test_all_skill_files_have_valid_frontmatter_and_neutral_content() -> None:
    skills_dir = REPO_ROOT / "skills"
    assert skills_dir.is_dir(), "skills/ directory missing"

    actual_dirs = sorted(p.name for p in skills_dir.iterdir() if p.is_dir())
    assert actual_dirs == sorted(EXPECTED_SKILLS)

    for skill_name in EXPECTED_SKILLS:
        skill_path = skills_dir / skill_name / "SKILL.md"
        assert skill_path.is_file(), f"Missing SKILL.md for {skill_name}"
        content = skill_path.read_text(encoding="utf-8")
        fm = _parse_yaml_frontmatter(content)
        assert fm.get("name") == skill_name
        assert fm.get("description") and len(fm["description"]) >= 20
        assert len(content.splitlines()) >= 15

    # Verify strict neutrality across all authored docs, skills, clients, scripts, src, and tests.
    scan_targets: list[Path] = [REPO_ROOT / "README.md"]
    for folder in ("skills", "clients", "scripts", "src", "tests"):
        folder_path = REPO_ROOT / folder
        if folder_path.is_dir():
            scan_targets.extend(
                p for p in folder_path.rglob("*") if p.is_file() and "__pycache__" not in p.parts
            )

    for target in scan_targets:
        lower_text = target.read_text(encoding="utf-8").lower()
        for forbidden in FORBIDDEN_REFERENCE_TERMS:
            assert not re.search(rf"\b{re.escape(forbidden)}\b", lower_text), (
                f"Forbidden reference term {forbidden!r} found in {target}"
            )


def test_install_scripts_support_dry_run_and_idempotent_installation(tmp_path: Path) -> None:
    install_sh = REPO_ROOT / "scripts/install.sh"
    install_ps1 = REPO_ROOT / "scripts/install.ps1"

    assert install_sh.is_file(), "scripts/install.sh missing"
    assert install_ps1.is_file(), "scripts/install.ps1 missing"
    assert bool(install_sh.stat().st_mode & stat.S_IXUSR), "scripts/install.sh must be executable"

    # Syntax check bash script
    syntax = subprocess.run(
        ["bash", "-n", str(install_sh)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert syntax.returncode == 0, f"bash -n failed: {syntax.stderr}"

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    fake_project = tmp_path / "project"
    fake_project.mkdir()
    env = {**os.environ, "HOME": str(fake_home)}

    # Dry-run should not create any files in fake_home or fake_project
    dry = subprocess.run(
        [
            str(install_sh),
            "--client",
            "all",
            "--project-dir",
            str(fake_project),
            "--dry-run",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, f"install.sh --dry-run failed: {dry.stderr}\n{dry.stdout}"
    assert list(fake_home.iterdir()) == []
    assert list(fake_project.iterdir()) == []

    # Invalid client should fail cleanly
    bad = subprocess.run(
        [str(install_sh), "--client", "unknown-client"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0

    # Real run twice (idempotency check)
    for run_idx in range(2):
        res = subprocess.run(
            [
                str(install_sh),
                "--client",
                "all",
                "--project-dir",
                str(fake_project),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"install.sh run {run_idx + 1} failed: {res.stderr}\n{res.stdout}"

    # Verify Claude Code artifacts
    claude_mcp_installed = json.loads(
        (fake_home / ".claude/plugins/qone-plugin/.mcp.json").read_text(encoding="utf-8")
    )
    assert claude_mcp_installed["mcpServers"]["qone-plugin"]["command"] == "uvx"
    assert (fake_home / ".claude/plugins/qone-plugin/skills/qone-draft-authoring/SKILL.md").is_file()

    # Verify Antigravity plugin bundle artifacts
    ag_plugin_installed = json.loads(
        (fake_home / ".gemini/config/plugins/qone-plugin/plugin.json").read_text(encoding="utf-8")
    )
    assert ag_plugin_installed["name"] == "qone-plugin"
    ag_mcp_installed = json.loads(
        (fake_home / ".gemini/config/plugins/qone-plugin/mcp_config.json").read_text(encoding="utf-8")
    )
    assert ag_mcp_installed["mcpServers"]["qone-plugin"]["command"] == "uvx"
    assert (fake_home / ".gemini/config/plugins/qone-plugin/skills/qone-draft-authoring/SKILL.md").is_file()

    # Verify Copilot artifacts
    copilot_mcp_installed = json.loads(
        (fake_project / ".vscode/mcp.json").read_text(encoding="utf-8")
    )
    assert copilot_mcp_installed["servers"]["qone-plugin"]["command"] == "uvx"
    assert (fake_project / ".github/skills/qone-draft-authoring/SKILL.md").is_file()
    copilot_instr_installed = (fake_project / ".github/copilot-instructions.md").read_text(
        encoding="utf-8"
    )
    assert copilot_instr_installed.count("BEGIN Q-ONE-PLUGIN") == 1

    # Verify Codex artifacts (no duplicate TOML sections after 2 runs)
    codex_toml_text = (fake_home / ".codex/config.toml").read_text(encoding="utf-8")
    assert codex_toml_text.count("[mcp_servers.qone-plugin]") == 1
    codex_installed = tomllib.loads(codex_toml_text)
    assert codex_installed["mcp_servers"]["qone-plugin"]["command"] == "uvx"
    assert (fake_home / ".codex/skills/qone-draft-authoring/SKILL.md").is_file()

    # Verify --local fallback mode updates configs cleanly without duplicating entries
    local_res = subprocess.run(
        [
            str(install_sh),
            "--client",
            "all",
            "--project-dir",
            str(fake_project),
            "--local",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert local_res.returncode == 0, f"install.sh --local failed: {local_res.stderr}\n{local_res.stdout}"
    ag_local = json.loads(
        (fake_home / ".gemini/config/plugins/qone-plugin/mcp_config.json").read_text(encoding="utf-8")
    )
    ag_local_entry = ag_local["mcpServers"]["qone-plugin"]
    assert "python" in Path(ag_local_entry["command"]).name.lower()
    assert ag_local_entry["args"] == ["-m", "qone_plugin.server"]
    assert ag_local_entry["env"]["PYTHONPATH"] == str(REPO_ROOT / "src")
    codex_local_text = (fake_home / ".codex/config.toml").read_text(encoding="utf-8")
    assert codex_local_text.count("[mcp_servers.qone-plugin]") == 1
    codex_local = tomllib.loads(codex_local_text)
    assert "python" in Path(codex_local["mcp_servers"]["qone-plugin"]["command"]).name.lower()
    assert codex_local["mcp_servers"]["qone-plugin"]["args"] == ["-m", "qone_plugin.server"]
    assert codex_local["mcp_servers"]["qone-plugin"]["env"]["PYTHONPATH"] == str(REPO_ROOT / "src")

    # Verify PowerShell installer mentions all 4 clients and DryRun
    ps1_text = install_ps1.read_text(encoding="utf-8")
    for token in ("claude", "antigravity", "copilot", "codex", "DryRun"):
        assert token in ps1_text


def test_installers_preserve_existing_json_arrays_nulls_toml_tables_and_copilot_instructions(
    tmp_path: Path,
) -> None:
    install_sh = REPO_ROOT / "scripts/install.sh"
    install_ps1 = REPO_ROOT / "scripts/install.ps1"

    fake_home = tmp_path / "home"
    fake_project = tmp_path / "project"
    env = {**os.environ, "HOME": str(fake_home)}

    # Pre-seed Antigravity JSON with 1-element array, empty array, and null value
    ag_cfg_path = fake_home / ".gemini/config/plugins/qone-plugin/mcp_config.json"
    ag_cfg_path.parent.mkdir(parents=True)
    ag_cfg_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "existing-tool": {
                        "command": "node",
                        "args": ["server.js"],
                        "emptyList": [],
                        "env": None,
                    }
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # Pre-seed Copilot .vscode/mcp.json and .github/copilot-instructions.md
    vscode_mcp_path = fake_project / ".vscode/mcp.json"
    vscode_mcp_path.parent.mkdir(parents=True)
    vscode_mcp_path.write_text(
        json.dumps(
            {
                "servers": {
                    "existing-vscode": {
                        "type": "stdio",
                        "command": "npx",
                        "args": ["tool"],
                        "env": None,
                    }
                }
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    gh_instr_path = fake_project / ".github/copilot-instructions.md"
    gh_instr_path.parent.mkdir(parents=True)
    gh_instr_path.write_text("# Repo Rules\n\nAlways run unit tests.\n", encoding="utf-8")

    # Pre-seed Codex config.toml with legacy commented qone-plugin, [[projects]], and commented other table
    codex_cfg_path = fake_home / ".codex/config.toml"
    codex_cfg_path.parent.mkdir(parents=True)
    codex_cfg_path.write_text(
        'model = "gpt-5"\n\n'
        "[mcp_servers.qone-plugin] # legacy comment\n"
        'command = "legacy"\n'
        'args = ["old"]\n\n'
        "[[projects]]\n"
        'path = "/workspace/demo"\n\n'
        "[mcp_servers.other] # comment\n"
        'command = "other-cmd"\n'
        'args = ["single-arg"]\n',
        encoding="utf-8",
    )

    for _ in range(2):
        res = subprocess.run(
            [str(install_sh), "--client", "all", "--project-dir", str(fake_project)],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"install.sh failed: {res.stderr}\n{res.stdout}"

    # Existing JSON entries preserve 1-element arrays, empty arrays, and nulls
    ag_cfg = json.loads(ag_cfg_path.read_text(encoding="utf-8"))
    assert ag_cfg["mcpServers"]["existing-tool"] == {
        "command": "node",
        "args": ["server.js"],
        "emptyList": [],
        "env": None,
    }
    assert ag_cfg["mcpServers"]["qone-plugin"]["command"] == "uvx"

    vscode_cfg = json.loads(vscode_mcp_path.read_text(encoding="utf-8"))
    assert vscode_cfg["servers"]["existing-vscode"] == {
        "type": "stdio",
        "command": "npx",
        "args": ["tool"],
        "env": None,
    }
    assert vscode_cfg["servers"]["qone-plugin"]["command"] == "uvx"

    # Existing copilot-instructions.md content preserved alongside idempotent plugin block
    instr_text = gh_instr_path.read_text(encoding="utf-8")
    assert "# Repo Rules" in instr_text
    assert "Always run unit tests." in instr_text
    assert instr_text.count("<!-- BEGIN Q-ONE-PLUGIN -->") == 1
    assert instr_text.count("<!-- END Q-ONE-PLUGIN -->") == 1

    # Codex config.toml preserves [[projects]] and [mcp_servers.other] # comment
    codex_raw = codex_cfg_path.read_text(encoding="utf-8")
    codex_cfg = tomllib.loads(codex_raw)
    assert codex_cfg["model"] == "gpt-5"
    assert codex_cfg["projects"] == [{"path": "/workspace/demo"}]
    assert codex_cfg["mcp_servers"]["other"] == {
        "command": "other-cmd",
        "args": ["single-arg"],
    }
    assert codex_cfg["mcp_servers"]["qone-plugin"]["command"] == "uvx"
    assert codex_raw.count("[mcp_servers.qone-plugin]") == 1

    # Verify PowerShell installer preserves arrays/nulls, guards 0-byte files, and uses updated TOML pattern
    ps1_text = install_ps1.read_text(encoding="utf-8")
    assert "if ($null -eq $InputObject) { return $null }" in ps1_text
    assert "if ($null -ne $RawContent)" in ps1_text
    assert "return ,$List" in ps1_text
    assert r"^\s*\[+([^\]]+)\]+(?:\s*#.*)?\s*$" in ps1_text


def test_readme_documents_four_clients_and_local_fallback() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    for expected in (
        "Claude Code",
        "Antigravity",
        "Copilot",
        "Codex",
        "uvx --from git+https://github.com/ashton2914/Q-One-Plugin qone-plugin",
        "install.sh",
        "install.ps1",
        "python3 -m qone_plugin.server",
        "PYTHONPATH",
        "QONE_MCP_URL",
        "QONE_MCP_API_KEY",
    ):
        assert expected in readme, f"README.md missing expected section/token: {expected}"
