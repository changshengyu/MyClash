#!/usr/bin/env bash
# 在干净的工作区运行，验证完成前不提交。只自动处理生成文件的冲突。
set -euo pipefail
ref=${1:-upstream/main}
git diff --quiet && git diff --cached --quiet || { echo '请先保存工作区改动'; exit 1; }
if ! git merge --no-ff --no-commit "$ref"; then
  git rev-parse -q --verify MERGE_HEAD >/dev/null || exit 1
  conflicts=$(git diff --name-only --diff-filter=U)
  [[ -n "$conflicts" ]] || exit 1
  while IFS= read -r file; do
    case "$file" in
      Script/Script.js|Script/concordScript.js|Script/mihomoScript.js|Script/concordScriptLite.js|Script/mihomoScriptLite.js|Config/concordConfig.yaml|Config/mihomoConfig.yaml|Config/concordConfigLite.yaml|Config/mihomoConfigLite.yaml)
        git restore --source=HEAD --staged --worktree -- "$file" ;;
      *) echo "::error::需要人工处理的合并冲突：$file"; exit 1 ;;
    esac
  done <<< "$conflicts"
fi
