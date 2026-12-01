#!/usr/bin/env bash
set -Eeuo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
command -v python3 >/dev/null || { echo 'Deployment memerlukan python3 (standard library saja).' >&2; exit 1; }
[ -x /usr/bin/flock ] || { echo 'Deployment VPS Linux memerlukan /usr/bin/flock (util-linux).' >&2; exit 1; }
mkdir -p .deploy
chmod 700 .deploy
exec 9>.deploy/lock
/usr/bin/flock -n 9 || { echo 'Deployment lain masih berjalan.' >&2; exit 1; }

case "${1:-}" in
    --status|--rollback|--help) ;;
    ""|--seed)
        if [ -d .git ]; then
            if [ -n "$(git -c core.fileMode=false status --porcelain --untracked-files=normal)" ]; then
                echo 'Checkout memiliki perubahan lokal. Selesaikan sebelum deploy.' >&2
                exit 1
            fi
            git -c core.fileMode=false pull --ff-only
        fi
        ;;
    *) echo 'Penggunaan: ./deploy.sh [--status|--rollback|--seed]' >&2; exit 1 ;;
esac

# Load orchestration after pulling so it matches the selected commit.
exec python3 scripts/deploy.py "$@"
