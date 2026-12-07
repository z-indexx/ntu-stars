#!/usr/bin/env bash
# Leak check for a PUBLIC repo (grep based, no installs).
#
# Reports WHAT kind of thing was found and WHERE, never the matched text,
# because CI logs of a public repo are public too.
#
# Usage: scripts/leak_check.sh [--staged] [--tree] [--history] [--file PATH]... [--extra FILE]...
#   no scan flags   = --staged --tree --history
#   --staged        staged files (pre-commit hook) + git identity
#   --tree          every tracked file as it is now
#   --history       full history: every diff, commit message, author, file name, branch name
#   --file PATH     any text file, e.g. a saved workflow log
#   --extra FILE    more fixed-string patterns (one per line), like .leak_patterns.local
#
# Personal patterns (your name, machine name, emails, chat ID, the course codes
# and indexes you track...) go in .leak_patterns.local: one fixed string per line,
# '#' for comments, matched case-insensitively. That file is gitignored, and it
# is itself reported as a leak if it is ever committed.
set -u
set +x
export LC_ALL=C

ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || { echo "leak_check: not in a git repo"; exit 2; }
cd "$ROOT" || exit 2

DO_STAGED=0; DO_TREE=0; DO_HISTORY=0; FILES=(); EXTRAS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --staged) DO_STAGED=1 ;;
    --tree) DO_TREE=1 ;;
    --history) DO_HISTORY=1 ;;
    --file) shift; FILES+=("$1") ;;
    --extra) shift; EXTRAS+=("$1") ;;
    *) echo "leak_check: unknown option"; exit 2 ;;
  esac
  shift
done
if [ $DO_STAGED -eq 0 ] && [ $DO_TREE -eq 0 ] && [ $DO_HISTORY -eq 0 ] && [ ${#FILES[@]} -eq 0 ]; then
  DO_STAGED=1; DO_TREE=1; DO_HISTORY=1
fi

# ---- patterns: name, extended regex, optional "allow" regex for false positives ----
NAMES=(); REGEXES=(); ALLOWS=()
pat() { NAMES+=("$1"); REGEXES+=("$2"); ALLOWS+=("${3:-}"); }
pat "Telegram bot token"      '[0-9]{8,10}:[A-Za-z0-9_-]{35}'
pat "GitHub token"            '(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})'
pat "private key"             '-----BEGIN [A-Z ]*PRIVATE KEY-----'
pat "NTU matric number"       '\b[UGN][0-9]{7}[A-Z]\b'
pat "NTU email"               '@(e\.)?ntu\.edu\.sg'
pat "email address"           '[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}' '(@users\.noreply\.github\.com|:noreply@github\.com)$'
pat "Singapore mobile number" '\+65[ -]?[89][0-9]{3}[ -]?[0-9]{4}'
pat "home folder path"        '([A-Za-z]:(\\|/)+Users(\\|/)+[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+/|/home/[A-Za-z0-9._-]+/|/[a-z]/Users/[A-Za-z0-9._-]+)' '/home/runner/'

# Files that must never be tracked (plaintext state, secrets, this build prompt, screenshots, shell history)
BAD_NAMES='(^|/)(BUILD_PROMPT\.md|\.env(\.[A-Za-z0-9_-]+)?|[^/]*\.plain\.json|state\.json|\.leak_patterns\.local|[^/]*\.(png|jpe?g|gif|bmp|heic|webp)|\.?[a-z]*_history|ConsoleHost_history\.txt)$'

TMPDIR_LC=$(mktemp -d)
trap 'rm -rf "$TMPDIR_LC"' EXIT
PFILE="$TMPDIR_LC/personal"
: > "$PFILE"
for f in .leak_patterns.local "${EXTRAS[@]+"${EXTRAS[@]}"}"; do
  [ -f "$f" ] && grep -v '^[[:space:]]*#' "$f" | sed 's/[[:space:]]*$//' | grep -v '^$' >> "$PFILE"
done

FAIL=0
found() { echo "LEAK: $1 in $2"; FAIL=1; }

# Map matching line numbers of a combined scan file back to the nearest "@@src" marker.
where() {  # file label lines
  local srcs
  srcs=$(awk -v want="$(echo $3)" 'BEGIN{n=split(want,a," "); for(i=1;i<=n;i++) w[a[i]]=1}
          /^@@leakcheck-src /{s=substr($0,17)} (NR in w){print s}' "$1" | sort -u | head -8 | tr '\n' ',' )
  echo "$2: ${srcs%,}"
}

scan() {  # file label   (file may contain "@@leakcheck-src <name>" markers)
  local file=$1 label=$2 i hits
  for i in "${!NAMES[@]}"; do
    hits=$(grep -anoE -e "${REGEXES[$i]}" "$file" 2>/dev/null \
           | { if [ -n "${ALLOWS[$i]}" ]; then grep -avE -e "${ALLOWS[$i]}"; else cat; fi; } \
           | cut -d: -f1 | sort -un | head -50)
    [ -n "$hits" ] && found "${NAMES[$i]}" "$(where "$file" "$label" "$hits")"
  done
  if [ -s "$PFILE" ]; then
    hits=$(grep -anoiF -f "$PFILE" "$file" 2>/dev/null | cut -d: -f1 | sort -un | head -50)
    [ -n "$hits" ] && found "personal pattern (.leak_patterns.local/--extra)" "$(where "$file" "$label" "$hits")"
  fi
}

check_names() {  # newline-separated paths on stdin, label
  local bad
  bad=$(grep -aE -e "$BAD_NAMES" | sort -u | head -8 | tr '\n' ',')
  [ -n "$bad" ] && found "forbidden file" "$1: ${bad%,}"
}

is_encrypted() { [ "$(head -c 8)" = "Salted__" ]; }

if [ $DO_STAGED -eq 1 ]; then
  email=$(git config user.email || true)
  if ! printf '%s' "$email" | grep -qE '^[0-9]+\+[^@]+@users\.noreply\.github\.com$'; then
    found "git user.email is not your GitHub no-reply address" "git config"
  fi
  STAGED=$(git diff --cached --name-only --diff-filter=ACMR)
  if [ -n "$STAGED" ]; then
    printf '%s\n' "$STAGED" | check_names "staged files"
    out="$TMPDIR_LC/staged"; : > "$out"
    while IFS= read -r f; do
      if [ "$f" = "state.enc" ]; then
        git show ":$f" | is_encrypted || found "unencrypted state.enc" "staged files"
        continue
      fi
      printf '@@leakcheck-src %s\n%s\n' "$f" "$f" >> "$out"
      git show ":$f" >> "$out" 2>/dev/null; echo >> "$out"
    done <<< "$STAGED"
    scan "$out" "staged files"
  fi
fi

if [ $DO_TREE -eq 1 ]; then
  git ls-files | check_names "tracked files"
  out="$TMPDIR_LC/tree"; : > "$out"
  while IFS= read -r f; do
    [ -f "$f" ] || continue
    if [ "$f" = "state.enc" ]; then
      is_encrypted < "$f" || found "unencrypted state.enc" "tracked files"
      continue
    fi
    printf '@@leakcheck-src %s\n%s\n' "$f" "$f" >> "$out"
    cat "$f" >> "$out"; echo >> "$out"
  done < <(git ls-files)
  scan "$out" "tracked files"
fi

if [ $DO_HISTORY -eq 1 ] && git rev-parse -q --verify HEAD >/dev/null; then
  git log --all --name-only --format='' | check_names "git history"
  out="$TMPDIR_LC/history"
  {
    git log -p --all --no-color --no-ext-diff \
      --format='@@leakcheck-src commit %h%nauthor: %an <%ae>%ncommitter: %cn <%ce>%n%B'
    echo "@@leakcheck-src branch/tag names"
    git for-each-ref --format='%(refname:short)'
  } > "$out"
  scan "$out" "git history"
  bad_ids=$(git log --all --format='%ae%n%ce' | sort -u \
    | grep -avE '^([0-9]+\+[^@]+@users\.noreply\.github\.com|noreply@github\.com)$' | wc -l)
  [ "$bad_ids" -gt 0 ] && found "author/committer email that is not a GitHub no-reply address" "git history"
  for c in $(git log --all --format=%h -- state.enc); do
    if git cat-file -e "$c:state.enc" 2>/dev/null; then
      git show "$c:state.enc" | is_encrypted || found "unencrypted state.enc" "git history: commit $c"
    fi
  done
fi

for f in "${FILES[@]+"${FILES[@]}"}"; do
  [ -f "$f" ] || { echo "leak_check: no such file"; exit 2; }
  out="$TMPDIR_LC/file"
  { echo "@@leakcheck-src $(basename "$f")"; cat "$f"; } > "$out"
  scan "$out" "file"
done

if command -v gitleaks >/dev/null 2>&1 && [ $DO_HISTORY -eq 1 ]; then
  if gitleaks git --no-banner --redact >/dev/null 2>&1; then echo "gitleaks: clean"; else found "gitleaks finding (run: gitleaks git --redact -v)" "git history"; fi
fi

if [ $FAIL -ne 0 ]; then
  echo "Leak check: FOUND problems (see above). Do not commit/push until fixed."
  exit 1
fi
echo "Leak check: clean"
