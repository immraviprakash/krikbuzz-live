#!/usr/bin/env bash
# Run once as root on a dedicated Ubuntu 24.04 amd64 host.
set -euo pipefail
[[ $EUID == 0 ]] || { echo "Run with sudo" >&2; exit 1; }
. /etc/os-release
[[ $ID == ubuntu && $VERSION_ID == 24.04 && $(dpkg --print-architecture) == amd64 ]] ||
    { echo "Expected Ubuntu 24.04 amd64" >&2; exit 1; }
if ! (docker compose version && docker buildx version) >/dev/null 2>&1; then
    for pkg in docker.io docker-compose docker-compose-v2 podman-docker containerd runc; do
        if dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
            echo "Review conflicting package $pkg before continuing" >&2
            exit 1
        fi
    done
    export DEBIAN_FRONTEND=noninteractive
    apt-get update
    apt-get install -y ca-certificates curl openssl
    install -d -m 0755 /etc/apt/keyrings
    tmp=$(mktemp -d)
    trap 'rm -f "$tmp/docker.asc" "$tmp/docker.sources"; rmdir "$tmp"' EXIT
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o "$tmp/docker.asc"
    cat > "$tmp/docker.sources" <<'EOF'
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: noble
Components: stable
Architectures: amd64
Signed-By: /etc/apt/keyrings/docker.asc
EOF
    for target in /etc/apt/keyrings/docker.asc /etc/apt/sources.list.d/docker.sources; do
        source="$tmp/${target##*/}"
        if [[ -e $target ]]; then
            cmp -s "$source" "$target" || { echo "Review existing $target" >&2; exit 1; }
        else
            install -m 0644 "$source" "$target"
        fi
    done
    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
docker version --format '{{.Server.Version}}'
docker compose version
docker buildx version
command -v openssl flock >/dev/null
install -d -m 0700 /etc/krikbuzz /var/lib/krikbuzz /var/backups/krikbuzz
df -h /var/lib/docker
