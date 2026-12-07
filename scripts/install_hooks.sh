#!/usr/bin/env bash
# Install the leak check as git hooks: pre-commit (staged files) and pre-push (tree + history).
set -eu
ROOT=$(git rev-parse --show-toplevel)
HOOKS=$(git rev-parse --git-path hooks)
mkdir -p "$HOOKS"
printf '#!/usr/bin/env bash\nexec bash "%s" --staged\n' 'scripts/leak_check.sh' > "$HOOKS/pre-commit"
printf '#!/usr/bin/env bash\nexec bash "%s" --tree --history\n' 'scripts/leak_check.sh' > "$HOOKS/pre-push"
chmod +x "$HOOKS/pre-commit" "$HOOKS/pre-push"
cd "$ROOT"
echo "Installed pre-commit and pre-push leak-check hooks."
