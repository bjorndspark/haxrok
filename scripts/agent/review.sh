#!/usr/bin/env bash
#
# review.sh — prepare a pre-fab review for a coding agent, check what it wrote,
# and run the board's simulations.
#
# Usage:
#   ./scripts/agent/review.sh prepare <project folder> [--pcb]
#   ./scripts/agent/review.sh facts <run id> <ref> <facts.json>
#   ./scripts/agent/review.sh context <run id> <project folder> [--pcb]
#   ./scripts/agent/review.sh check <run id> <answer.json>
#   ./scripts/agent/review.sh simulate <run id> <project folder> [--pcb] [--analyses <list>]
#
# prepare: reads the KiCad project and writes data/agent/<run id>/ in this
#   repo: instructions.md, input.md and schema.json. --pcb also reads the
#   project's .kicad_pcb. Each IC's datasheet is looked up at the schematic's
#   URL, then at LCSC, and its text goes to datasheets/ in that folder.
# facts: checks the facts read from one IC's datasheet and records them.
#   Exits 2 when they don't fit datasheets/schema.json.
# context: writes input.md again with the recorded facts. Takes the same
#   project folder, and --pcb when prepare had it; exits 2 when the files
#   aren't the ones prepare read.
# check: checks the answer against the prepared input and prints each claim's
#   label. Exits 2 when the answer doesn't fit schema.json.
# simulate: runs the simulations the web page runs, with the recorded facts,
#   and writes a report for each to simulations/ in that folder. Takes the
#   same project folder, and --pcb, as context does. Looks up each IC's SPICE
#   model online, and can take many minutes. --analyses picks the vendor-model
#   simulations: startup (the default), load_step, dropout, comma-separated.
#
# The backend container must be up (make up). The files go to the container
# as a tar on stdin, and no copy of the project stays in data/. No command
# here calls a model (backend/scripts/review.py).
#
set -euo pipefail

REPO="$(CDPATH='' cd -- "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

usage() {
  echo "usage: review.sh prepare <project folder> [--pcb]" >&2
  echo "       review.sh facts <run id> <ref> <facts.json>" >&2
  echo "       review.sh context <run id> <project folder> [--pcb]" >&2
  echo "       review.sh check <run id> <answer.json>" >&2
  echo "       review.sh simulate <run id> <project folder> [--pcb] [--analyses <list>]" >&2
  exit 2
}

# --user keeps data/agent/ and the run record host-owned; LOG_FILE= leaves the
# server's log alone.
in_container() {
  docker compose --project-directory "$REPO" exec -T \
    --user "$(id -u):$(id -g)" -e LOG_FILE= \
    backend .venv/bin/python /app/scripts/review.py "$@"
}

# The files the web page sends, in FILES: sentFiles and runFiles in
# frontend/src/features/debug/files.ts hold the same rule. Shell can't share
# that code, so a change to what leaves the project folder goes in both, and
# files.test.ts beside files.ts fails when the two differ.
FILES=()
pick_files() {
  local pcb="$1" path pro="" roots=()
  while IFS= read -r -d '' path; do
    [[ -f "$path" ]] || continue # a link to nothing, or to a folder
    FILES+=("$path")
    [[ -z "$pro" && "$path" == *.kicad_pro ]] && pro="$path"
    [[ "$path" == *.kicad_sch ]] && roots+=("$path")
  done < <(find . \( -name '*-backups' -o -name .history \) -prune -o \
    \( -type f -o -type l \) \( -iname '*.kicad_pro' -o -iname '*.kicad_sch' \) -print0)
  if [[ ${#FILES[@]} -eq 0 ]]; then
    echo "error: no .kicad_pro or .kicad_sch file in $PWD" >&2
    exit 2
  fi
  if [[ -n "$pro" ]]; then
    [[ -f "${pro%.kicad_pro}.review.json" ]] && FILES+=("${pro%.kicad_pro}.review.json")
    roots=("$pro")
  fi
  [[ "$pcb" == yes ]] || return 0
  # The + form: bash 3.2 (macOS) calls an empty array unset.
  for path in ${roots[@]+"${roots[@]}"}; do
    [[ -f "${path%.kicad_*}.kicad_pcb" ]] && FILES+=("${path%.kicad_*}.kicad_pcb")
  done
  return 0
}

# send_project <project folder> <--pcb or nothing> <review.py command>...
send_project() {
  local folder="$1" pcb="$2"
  shift 2
  [[ -z "$pcb" || "$pcb" == --pcb ]] || usage
  [[ -d "$folder" ]] || { echo "error: no folder $folder" >&2; exit 2; }
  # CDPATH= : an exported CDPATH could pick another folder of the same name.
  CDPATH='' cd -- "$folder"
  pick_files "$([[ -n "$pcb" ]] && echo yes || echo no)"
  # COPYFILE_DISABLE: macOS tar adds a ._ file beside each file without it.
  # -h: a sheet that is a link goes as the file it names.
  COPYFILE_DISABLE=1 tar -chf - "${FILES[@]}" | in_container "$@"
}

case "${1:-}" in
  prepare)
    [[ $# -eq 2 || $# -eq 3 ]] || usage
    send_project "$2" "${3:-}" prepare
    ;;
  facts)
    [[ $# -eq 4 ]] || usage
    [[ -f "$4" ]] || { echo "error: no file $4" >&2; exit 2; }
    in_container facts "$2" "$3" <"$4"
    ;;
  context)
    [[ $# -eq 3 || $# -eq 4 ]] || usage
    send_project "$3" "${4:-}" context "$2"
    ;;
  check)
    [[ $# -eq 3 ]] || usage
    [[ -f "$3" ]] || { echo "error: no file $3" >&2; exit 2; }
    in_container check "$2" <"$3"
    ;;
  simulate)
    [[ $# -ge 3 ]] || usage
    run="$2" folder="$3" pcb="" analyses=startup
    shift 3
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --pcb) pcb=--pcb; shift ;;
        --analyses) [[ $# -ge 2 ]] || usage; analyses="$2"; shift 2 ;;
        *) usage ;;
      esac
    done
    send_project "$folder" "$pcb" simulate "$run" "--analyses=$analyses"
    ;;
  *) usage ;;
esac
