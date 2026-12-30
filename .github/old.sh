#!/bin/bash
# After the run on the new files: the same on main's, then both by turns.
set -eux
run() { cargo nextest run -p flectar-mail -p flectar-renderer-probe --locked --no-fail-fast --lib --test=costs --success-output=final -E 'test(renderer::samples::)' 2>&1 | sed "s/^ *\\(SET\\|RESULT\\|PNG-\\)/ OLD\\1/"; }
binary() { cargo test -p flectar-mail -p flectar-renderer-probe --locked --lib --test=costs --no-run --message-format=json 2>/dev/null | jq -r 'select(.executable != null and .target.name == "costs").executable'; }
cp "$(binary)" /tmp/new
git apply .github/to-main.patch
git diff --stat | tail -1
run
cp "$(binary)" /tmp/old
! cmp /tmp/new /tmp/old
set +x
for side in old new; do /tmp/$side costs --exact --nocapture | grep COST | sed "s/^/$side whole /"; done
for turn in 1 2 3 4 5 6 7 8; do for side in old new; do
  ONLY='5000 plain rows,5000 plain nested tables' /tmp/$side costs --exact --nocapture | grep COST | sed "s/^/$side turn $turn /"
done; done
