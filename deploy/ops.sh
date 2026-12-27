#!/usr/bin/env bash
# Run from a staged release. Only deploy and rollback change the active tag.
set -euo pipefail
umask 077
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
unset DOCKER_HOST DOCKER_CONTEXT DOCKER_CONFIG
fail() { echo "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail "Run with sudo"
base=/opt/krikbuzz/releases
state=/var/lib/krikbuzz
backups=/var/backups/krikbuzz
config=/etc/krikbuzz/production.env
ai=/etc/krikbuzz/ai.env
dir=$(cd "$(dirname "$0")/.." && pwd -P)
release=${dir##*/}
valid_tag() { [[ $1 =~ ^[a-z0-9][a-z0-9_-]{0,47}$ ]]; }
valid_host() {
    [[ $1 =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ && ${#1} -le 253 ]]
}
valid_tag "$release" && [[ $dir == "$base/$release" ]] || fail "Use a staged release"
cd "$dir"
exec 9>"$state/operations.lock"
flock -n 9 || fail "Another operation is running"
action=${1:-}
if [[ $action == init ]]; then
    host=${2:-}
    valid_host "$host" || fail "Supply a bare lower-case public DNS name"
    [[ ! -e $config && ! -e $ai && ! -e $state/current ]] || fail "Existing configuration preserved"
    docker info >/dev/null
    if docker volume inspect krikbuzz-live_pgdata >/dev/null 2>&1; then
        fail "Existing volume found. Recover the original configuration."
    fi
    # Never echo secrets or pass them on a command line.
    cfg=$(mktemp /etc/krikbuzz/production.XXXXXXXX)
    {
        echo "PUBLIC_HOST=$host"
        echo "KRIK_DATABASE=krik"
        echo "KRIK_AI_FILE=$ai"
        for name in PG_SUPERUSER_PASSWORD KRIK_DB_PASSWORD JWT_SECRET; do
            value=$(openssl rand -hex 48)
            printf '%s=%s\n' "$name" "$value"
        done
    } > "$cfg"
    ln "$cfg" "$config"
    unlink "$cfg"
    install -m 0600 deploy/ai.env.example "$ai"
    echo "Created server-only configuration. Back it up securely."
    exit 0
fi

for f in "$config" "$ai"; do
    [[ -f $f && ! -L $f && $(stat -c %u:%a "$f") == 0:600 ]] || fail "Require root:0600 $f"
done
# Do not source environment files as shell programs. Reject unexpected keys.
for f in "$config" "$ai"; do
    template=deploy/${f##*/}.example
    awk -F= 'NR==FNR { if (/^[A-Z_]+=/) keys[$1]=1; next }
        /^#/ || /^$/ {next}
        !($1 in keys) || seen[$1]++ || !/=/{exit 1}' "$template" "$f" || fail "Invalid settings file $f"
done
grep -qx "KRIK_AI_FILE=$ai" "$config" || fail "Unexpected AI configuration path"
host=$(sed -n 's/^PUBLIC_HOST=//p' "$config")
valid_host "$host" || fail "Invalid production hostname"
for name in PG_SUPERUSER_PASSWORD KRIK_DB_PASSWORD JWT_SECRET; do
    grep -Eq "^${name}=[a-f0-9]{96}$" "$config" || fail "Check the original $name setting"
done
if grep -q '^KRIK_MAIL_FILE=' "$config"; then
    mail=/etc/krikbuzz/mail.env
    grep -qx "KRIK_MAIL_FILE=$mail" "$config" || fail "Unexpected mail configuration path"
    [[ -f $mail && ! -L $mail && $(stat -c %u:%a "$mail") == 0:600 ]] || fail "Require root:0600 $mail"
    awk -F= 'NR==FNR {if (/^[A-Z_]+=/) keys[$1]=1; next}
        /^#/ || /^$/ {next}
        !($1 in keys) || seen[$1]++ || !/=/{exit 1}' deploy/mail.env.example "$mail" || fail "Invalid mail configuration"
fi
database=$(sed -n 's/^KRIK_DATABASE=//p' "$config")
[[ $database =~ ^krik(_restore_[0-9]{14})?$ ]] || fail "Unexpected production database"
current=
if [[ -e $state/current ]]; then
    current=$(cat "$state/current")
    valid_tag "$current" || fail "Invalid current tag"
fi
if [[ $action == deploy && -n ${EXPECTED_CURRENT:-} && $current != "$EXPECTED_CURRENT" ]]; then
    fail "Active release has changed. Recheck the baseline."
fi
tag=$current
case "$action" in
    deploy) tag=$release ;;
    rollback)
        [[ -n $current && -s $state/previous ]] || fail "No previous release"
        tag=$(cat "$state/previous")
        # Old readers assume Mumbai always bats first. Once a toss is committed
        # they cannot safely resume a live innings, even on the same DB revision.
        if [[ $current == toss435a && $tag == ground434 ]]; then
            tag=safe435a
        fi ;;
    health|backup|restore|restart|ai-status|ai-off|ai-restore)
        [[ -n $current ]] || fail "No active release" ;;
    *) fail "Commands: init HOST | deploy | health | backup | restore FILE.dump | restart | rollback | ai-status | ai-off | ai-restore" ;;
esac
valid_tag "$tag" && [[ -d $base/$tag ]] || fail "Missing release"
cd "$base/$tag"
dc() {
    env -i PATH="$PATH" HOME=/root APP_TAG="$tag" docker compose --project-name krikbuzz-live \
        --env-file "$config" -f compose.production.yaml "$@"
}
dc config --quiet
if [[ -n $current ]]; then
    docker volume inspect krikbuzz-live_pgdata >/dev/null || fail "Production data volume missing"
fi
sql() { dc exec -T db psql -XAt -v ON_ERROR_STOP=1 -U krik -d "$1" -c "$2"; }
backup() {
    local file
    file=$(mktemp --suffix=.dump "$backups/krik-$(date -u +%Y%m%d%H%M%S)-XXXXXXXX")
    dc exec -T db pg_dump -Fc -U krik -d "$database" > "$file"
    dc exec -T db pg_restore --list < "$file" >/dev/null
    (cd "$backups" && sha256sum "${file##*/}" > "$file.sha256")
    (cd "$backups" && sha256sum -c --status "$file.sha256")
    echo "Backup verified (archive index) $file"
}
check() {
    dc exec -T db pg_isready -q -h 127.0.0.1 -U krik -d "$database"
    [[ $(dc exec -T redis redis-cli ping) == PONG ]] || fail "Redis unavailable"
    dc exec -T app python - < deploy/verify.py
}
case "$action" in
    health) check; exit ;;
    ai-status)
        dc exec -T app python -m app.ai_status
        exit ;;
    ai-off|ai-restore)
        # Compose must recreate the service to reread its protected env file.
        # Never restore a different release, changed file or expired rehearsal.
        marker=$state/ai-disabled
        change_ai() {
            local tmp
            tmp=$(mktemp /etc/krikbuzz/ai.XXXXXXXX)
            sed "s/^AI_ENABLED=.$/AI_ENABLED=$1/" "$ai" > "$tmp"
            mv -f "$tmp" "$ai"
        }
        reconfigure() {
            dc up -d --no-deps --no-build --wait --wait-timeout 100 app && check
        }
        if [[ $action == ai-off ]]; then
            if grep -qx 'AI_ENABLED=1' "$ai"; then
                change_ai 0
                { echo "$tag"; sha256sum "$ai"; } > "$marker"
            fi
            grep -qx 'AI_ENABLED=0' "$ai" || fail "Check AI configuration"
            reconfigure || fail "Check app health after AI shutdown"
        else
            [[ -f $marker && $(head -n 1 "$marker") == "$tag" ]] || fail "No saved AI settings"
            tail -n 1 "$marker" | sha256sum --check --status || fail "AI settings changed"
            grep -qx 'AI_REHEARSAL_UNTIL=0' "$ai" || fail "Rehearsals cannot be restored"
            grep -qx 'AI_FREE_ONLY_CONFIRMED=1' "$ai" || fail "Check free tier"
            change_ai 1
            if ! reconfigure; then
                change_ai 0
                reconfigure
                fail "AI restore failed. Reverted to deterministic mode."
            fi
        fi
        exit ;;
    backup) backup; exit ;;
    restore)
        file=${2:-}
        [[ $file =~ ^krik-[0-9]{14}-[a-zA-Z0-9]{8}\.dump$ ]] || fail "Supply the backup basename"
        (cd "$backups" && sha256sum -c "$file.sha256")
        restored=krik_restore_$(date -u +%Y%m%d%H%M%S)
        dc exec -T db createdb -U postgres -O krik -T template0 "$restored"
        dc exec -T db pg_restore -U krik --no-owner --no-privileges --single-transaction \
            --exit-on-error -d "$restored" < "$backups/$file"
        sql "$restored" "SELECT version_num FROM alembic_version; SELECT count(*) FROM users;"
        [[ $(sql "$restored" "SELECT seq=(SELECT count(*) FROM deliveries WHERE match='demo') FROM matches WHERE id='demo'") == t ]] ||
            fail "Review restored sequence before use"
        echo "Verified isolated database $restored. Active database unchanged."
        exit ;;
    restart)
        dc restart app
        dc up -d --wait --wait-timeout 90 --no-deps --no-build app
        check
        exit ;;
esac

if [[ $action == deploy ]]; then
    if ! docker image inspect "krikbuzz:$tag" >/dev/null 2>&1; then
        dc build app
    fi
    # A second Compose proxy would collide with the live proxy's fixed IP.
    proxy=$(dc config --images | grep '^caddy:')
    docker run --rm --network none -i -e "PUBLIC_HOST=$host" \
        "$proxy" caddy validate --config - --adapter caddyfile < deploy/Caddyfile
fi
dc up -d --wait --wait-timeout 120 --no-recreate db redis
migrate=true
if [[ $action == rollback ]]; then
    docker image inspect "krikbuzz:$tag" >/dev/null
    head=$(dc run --rm --no-deps migrate alembic heads)
    active_revision=$(sql "$database" 'SELECT version_num FROM alembic_version')
    # 009 adds only a read index. The 008 image cannot run Alembic against
    # that newer revision, but can safely serve it with the index retained.
    if [[ $active_revision == 009 && $head == '008 (head)' && $tag == chat4311 ]]; then
        migrate=false
    elif [[ $active_revision == 010 && $head == '009 (head)' && $tag == ai432 ]]; then
        # Roll back only the app. 010 adds a nullable column and an index.
        migrate=false
    elif [[ $head != "$active_revision (head)" ]]; then
        fail "Different schema. Restore to a separate database and review before switching."
    fi
fi
if [[ -n $current ]]; then
    dc stop app
    trap 'echo "Backup failed. Restarting the unchanged app." >&2; dc start app' ERR
    set -E
    backup
    trap - ERR
fi
if [[ $migrate == true ]]; then dc run --rm --no-deps migrate; fi
dc up -d --no-build --no-deps --wait --wait-timeout 100 app
dc up -d --no-deps --wait --wait-timeout 100 caddy
if [[ $current != "$tag" ]]; then
    if [[ -n $current ]]; then
        echo "$current" > "$state/previous.new"
        mv -f "$state/previous.new" "$state/previous"
    fi
    echo "$tag" > "$state/current.new"
    mv -f "$state/current.new" "$state/current"
fi
check
echo "Verified release $tag"
