#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 3 ]; then
  echo "uso: $0 <owner/repo> <local_path> <pr_number>" >&2
  exit 1
fi

REPO=$1
LOCAL_PATH=$2
PR=$3
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/data/spike/${REPO//\//-}-$PR"
mkdir -p "$OUT"

read -r SHA BASE_REF < <(gh api "repos/$REPO/pulls/$PR" --jq '"\(.head.sha) \(.base.ref)"')
WORKTREE="$ROOT/data/worktrees/${REPO//\//-}-$PR-${SHA:0:7}"

git -C "$LOCAL_PATH" fetch -q origin "pull/$PR/head" "$BASE_REF"
git -C "$LOCAL_PATH" worktree add -q --detach "$WORKTREE" "$SHA"
trap 'git -C "$LOCAL_PATH" worktree remove --force "$WORKTREE"' EXIT

PROMPT=$(sed -e "s|{pr_number}|$PR|g" -e "s|{head_sha}|$SHA|g" -e "s|{base_ref}|$BASE_REF|g" \
  -e "s|{ignored_files}|(nenhum)|g" "$ROOT/prompts/review.md")

START=$(date +%s)
(cd "$WORKTREE" && claude -p "$PROMPT" \
  --output-format json \
  --json-schema "$(cat "$ROOT/schema/review.json")" \
  --model "${MODEL:-opus}" --effort "${EFFORT:-high}" \
  --max-budget-usd "${BUDGET:-5}" \
  --allowedTools "Bash(git *)" "Bash(gh pr *)" "Bash(gh api *)" Read Glob Grep Agent Skill \
  --settings '{"disableAllHooks": true}' \
  --strict-mcp-config \
  --no-session-persistence) > "$OUT/result.json"

echo "duração: $(( $(date +%s) - START ))s"
jq '{is_error, subtype, num_turns, total_cost_usd, duration_ms}' "$OUT/result.json"
jq '.structured_output | {comments: (.comments | length), general: (.general | length)}' "$OUT/result.json"
echo "saída completa: $OUT/result.json"
