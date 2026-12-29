#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
GIT_URL="git+https://github.com/ashton2914/Q-One-Plugin"

CLIENT="all"
PROJECT_DIR="${PWD}"
DRY_RUN=0
USE_LOCAL=0

usage() {
  cat <<'EOF'
Usage: install.sh [OPTIONS]

Install Q-One-Plugin MCP configuration and single-source skills for supported clients.

Options:
  --client <name>       Target client: claude | antigravity | copilot | codex | all (default: all)
  --project-dir <dir>   Target repository directory for Copilot files (default: current directory)
  --local               Use local checkout (`uv --directory <repo> run qone-plugin`) instead of uvx git+
  --dry-run             Print planned actions without modifying the filesystem
  -h, --help            Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --client)
      [[ $# -ge 2 ]] || { echo "Error: --client requires a value" >&2; exit 2; }
      CLIENT="$2"
      shift 2
      ;;
    --client=*)
      CLIENT="${1#*=}"
      shift
      ;;
    --project-dir)
      [[ $# -ge 2 ]] || { echo "Error: --project-dir requires a value" >&2; exit 2; }
      PROJECT_DIR="$2"
      shift 2
      ;;
    --project-dir=*)
      PROJECT_DIR="${1#*=}"
      shift
      ;;
    --local)
      USE_LOCAL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Error: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

case "${CLIENT}" in
  claude|claude-code) CLIENT="claude" ;;
  antigravity|copilot|codex|all) ;;
  *)
    echo "Error: Invalid --client '${CLIENT}'. Expected: claude | antigravity | copilot | codex | all" >&2
    exit 2
    ;;
esac

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "Error: python3 (or python) is required for JSON/TOML config merging." >&2
  exit 1
fi

log() {
  echo "[qone-plugin-install] $*"
}

run_or_dry() {
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    log "[dry-run] $*"
  else
    "$@"
  fi
}

copy_skills() {
  local dest_skills_dir="$1"
  local skill_dir
  if [[ "${DRY_RUN}" -eq 1 ]]; then
    log "[dry-run] mkdir -p ${dest_skills_dir}"
    for skill_dir in "${REPO_ROOT}/skills/"*; do
      [[ -d "${skill_dir}" ]] || continue
      log "[dry-run] sync skill $(basename "${skill_dir}") -> ${dest_skills_dir}/$(basename "${skill_dir}")"
    done
    return 0
  fi

  mkdir -p "${dest_skills_dir}"
  for skill_dir in "${REPO_ROOT}/skills/"*; do
    [[ -d "${skill_dir}" ]] || continue
    local skill_name
    skill_name="$(basename "${skill_dir}")"
    rm -rf "${dest_skills_dir:?}/${skill_name}"
    cp -R "${skill_dir}" "${dest_skills_dir}/${skill_name}"
  done
}

merge_json_server() {
  local target_file="$1"
  local root_key="$2"
  local include_type="$3"

  if [[ "${DRY_RUN}" -eq 1 ]]; then
    log "[dry-run] upsert ${root_key}.qone-plugin in ${target_file} (local=${USE_LOCAL})"
    return 0
  fi

  "${PYTHON_BIN}" - "${target_file}" "${root_key}" "${include_type}" "${USE_LOCAL}" "${REPO_ROOT}" "${GIT_URL}" <<'PY'
import json
import sys
from pathlib import Path

target = Path(sys.argv[1])
root_key = sys.argv[2]
include_type = sys.argv[3] == "1"
use_local = sys.argv[4] == "1"
repo_root = sys.argv[5]
git_url = sys.argv[6]

data = {}
if target.is_file():
    raw = target.read_text(encoding="utf-8").strip()
    if raw:
        data = json.loads(raw)

if not isinstance(data, dict):
    raise SystemExit(f"Expected JSON object in {target}")

servers = data.setdefault(root_key, {})
if not isinstance(servers, dict):
    raise SystemExit(f"Expected '{root_key}' to be a JSON object in {target}")

if use_local:
    entry = {
        "command": sys.executable,
        "args": ["-m", "qone_plugin.server"],
        "env": {
            "PYTHONPATH": str(Path(repo_root) / "src"),
            "QONE_MCP_URL": "http://127.0.0.1:47891/mcp",
        },
    }
else:
    entry = {
        "command": "uvx",
        "args": ["--from", git_url, "qone-plugin"],
        "env": {"QONE_MCP_URL": "http://127.0.0.1:47891/mcp"},
    }

if include_type:
    entry = {"type": "stdio", **entry}

servers["qone-plugin"] = entry
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
}

upsert_copilot_instructions() {
  local target_file="$1"
  local src_file="${REPO_ROOT}/clients/copilot/copilot-instructions.md"

  if [[ "${DRY_RUN}" -eq 1 ]]; then
    log "[dry-run] upsert Q-One-Plugin section in ${target_file}"
    return 0
  fi

  "${PYTHON_BIN}" - "${target_file}" "${src_file}" <<'PY'
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
src = Path(sys.argv[2]).read_text(encoding="utf-8").strip()

begin = "<!-- BEGIN Q-ONE-PLUGIN -->"
end = "<!-- END Q-ONE-PLUGIN -->"
block = f"{begin}\n{src}\n{end}"

target.parent.mkdir(parents=True, exist_ok=True)
if target.is_file():
    existing = target.read_text(encoding="utf-8")
    pattern = re.compile(rf"{re.escape(begin)}.*?{re.escape(end)}", re.DOTALL)
    if pattern.search(existing):
        updated = pattern.sub(block, existing).rstrip() + "\n"
    else:
        sep = "\n\n" if existing.strip() else ""
        updated = existing.rstrip() + sep + block + "\n"
else:
    updated = block + "\n"

target.write_text(updated, encoding="utf-8")
PY
}

upsert_codex_toml() {
  local target_file="$1"

  if [[ "${DRY_RUN}" -eq 1 ]]; then
    log "[dry-run] upsert [mcp_servers.qone-plugin] in ${target_file} (local=${USE_LOCAL})"
    return 0
  fi

  "${PYTHON_BIN}" - "${target_file}" "${USE_LOCAL}" "${REPO_ROOT}" "${GIT_URL}" <<'PY'
import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
use_local = sys.argv[2] == "1"
repo_root = sys.argv[3]
git_url = sys.argv[4]

if use_local:
    src_dir = str(Path(repo_root) / "src")
    section = (
        "[mcp_servers.qone-plugin]\n"
        f'command = "{sys.executable}"\n'
        'args = ["-m", "qone_plugin.server"]\n\n'
        "[mcp_servers.qone-plugin.env]\n"
        f'PYTHONPATH = "{src_dir}"\n'
        'QONE_MCP_URL = "http://127.0.0.1:47891/mcp"\n'
    )
else:
    section = (
        "[mcp_servers.qone-plugin]\n"
        'command = "uvx"\n'
        f'args = ["--from", "{git_url}", "qone-plugin"]\n\n'
        "[mcp_servers.qone-plugin.env]\n"
        'QONE_MCP_URL = "http://127.0.0.1:47891/mcp"\n'
    )

target.parent.mkdir(parents=True, exist_ok=True)
existing = target.read_text(encoding="utf-8") if target.is_file() else ""

# Remove any existing [mcp_servers.qone-plugin] and [mcp_servers.qone-plugin.*] tables
lines = existing.splitlines(keepends=True)
kept: list[str] = []
skip = False
header_re = re.compile(r"^\s*\[+([^\]]+)\]+(?:\s*#.*)?\s*$")
for line in lines:
    match = header_re.match(line)
    if match:
        table_name = match.group(1).strip()
        if table_name == "mcp_servers.qone-plugin" or table_name.startswith("mcp_servers.qone-plugin."):
            skip = True
            continue
        skip = False
    if not skip:
        kept.append(line)

cleaned = "".join(kept).rstrip()
if cleaned:
    updated = cleaned + "\n\n" + section
else:
    updated = section

target.write_text(updated, encoding="utf-8")
PY
}

install_claude() {
  local plugin_dir="${HOME}/.claude/plugins/qone-plugin"
  local skills_dir="${HOME}/.claude/skills"
  log "Installing Claude Code plugin & skills..."
  run_or_dry mkdir -p "${plugin_dir}/.claude-plugin"
  run_or_dry cp "${REPO_ROOT}/clients/claude-code/.claude-plugin/plugin.json" "${plugin_dir}/.claude-plugin/plugin.json"
  merge_json_server "${plugin_dir}/.mcp.json" "mcpServers" "0"
  copy_skills "${plugin_dir}/skills"
  copy_skills "${skills_dir}"
}

install_antigravity() {
  local plugin_dir="${HOME}/.gemini/config/plugins/qone-plugin"
  log "Installing Antigravity plugin bundle to ${plugin_dir}..."
  run_or_dry mkdir -p "${plugin_dir}/assets"
  run_or_dry cp "${REPO_ROOT}/clients/antigravity/plugin.json" "${plugin_dir}/plugin.json"
  run_or_dry cp "${REPO_ROOT}/README.md" "${plugin_dir}/README.md"
  run_or_dry cp "${REPO_ROOT}/assets/logo.svg" "${plugin_dir}/assets/logo.svg"
  merge_json_server "${plugin_dir}/mcp_config.json" "mcpServers" "0"
  copy_skills "${plugin_dir}/skills"
}

install_copilot() {
  local vscode_mcp="${PROJECT_DIR}/.vscode/mcp.json"
  local gh_skills="${PROJECT_DIR}/.github/skills"
  local gh_instr="${PROJECT_DIR}/.github/copilot-instructions.md"
  log "Installing GitHub Copilot MCP config, instructions & skills into ${PROJECT_DIR}..."
  merge_json_server "${vscode_mcp}" "servers" "1"
  copy_skills "${gh_skills}"
  upsert_copilot_instructions "${gh_instr}"
}

install_codex() {
  local codex_cfg="${HOME}/.codex/config.toml"
  local codex_skills="${HOME}/.codex/skills"
  log "Installing OpenAI Codex MCP config & skills..."
  upsert_codex_toml "${codex_cfg}"
  copy_skills "${codex_skills}"
}

case "${CLIENT}" in
  claude) install_claude ;;
  antigravity) install_antigravity ;;
  copilot) install_copilot ;;
  codex) install_codex ;;
  all)
    install_claude
    install_antigravity
    install_copilot
    install_codex
    ;;
esac

log "Done (client=${CLIENT}, dry_run=${DRY_RUN}, local=${USE_LOCAL})."
