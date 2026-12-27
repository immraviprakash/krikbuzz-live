# Production on one Ubuntu server

Use [compose.production.yaml](../compose.production.yaml) through [ops.sh](../deploy/ops.sh). Never run the development Compose file on the server. An example configuration uses Ubuntu 24.04 amd64, two vCPUs, 8 GiB RAM and 40 GiB encrypted storage. Keep SSH restricted to the owner's current IP. Allow public TCP 80 and 443 only for web traffic. Keep PostgreSQL, Redis and Uvicorn internal. Use a stable public address and point the chosen hostname at it. Remove any stale AAAA record if IPv6 is unavailable.

Caddy obtains and renews trusted certificates after public DNS and inbound connectivity are ready. Its data and PostgreSQL live in separate named volumes. Keep `krikbuzz-live` as the project name. Check the proxy subnet in the Compose template for conflicts before deploying. Docker rotates container logs at three 8 MiB files per service.

### Package and stage from Windows

Review the source and run a local-only package check with a unique tag. The release script includes runtime source, build inputs and deployment templates. It excludes databases, local environment files, private keys, dependencies, browser artifacts and test suites.

```powershell
.\deploy\release.ps1 -Tag review-001
tar.exe -tzf .local\releases\krikbuzz-review-001.tar.gz
```

When remote work is authorized, verify the SSH host fingerprint independently and establish a trusted known-hosts entry first. Set the following variables for your server. Never commit the key or store it inside the project. Use a fresh tag for each upload. The transfer checks the archive SHA-256, requires noninteractive sudo and refuses an existing release directory.

```powershell
$ip = '<verified public IPv4>'
$key = '<absolute path to owner SSH key>'
$pin = (Resolve-Path '<path to trusted known_hosts>').Path
ssh-keygen.exe -lf $pin -E sha256
# Only for a new release, after confirming the ED25519 fingerprint against EC2.
.\deploy\release.ps1 -Tag prod-001 -Send -Address $ip -IdentityFile $key -KnownHostsFile $pin
ssh.exe -o StrictHostKeyChecking=yes -o "UserKnownHostsFile=$pin" -o HostKeyAlgorithms=ssh-ed25519 -o UpdateHostKeys=no -o IdentitiesOnly=yes -o ForwardAgent=no -i $key "ubuntu@$ip"
```

### First deployment on the server

Review the uploaded scripts before executing them. [Bootstrap](../deploy/bootstrap.sh) uses the [official Docker Ubuntu repository](https://docs.docker.com/engine/install/ubuntu/) with Docker Engine, Buildx and Compose. It refuses conflicting distro packages. It does not alter SSH, firewalls, billing or AWS resources.

```bash
cd /opt/krikbuzz/releases/prod-001
sudo bash deploy/bootstrap.sh
sudo bash deploy/ops.sh init play.example.com
```

Replace the example domain with the actual public hostname. Initialization creates independent database and JWT secrets in root-owned mode 0600 files outside the source tree. It refuses existing files. Securely escrow the configuration files separately before relying on the service. See [production.env.example](../deploy/production.env.example) for names. Keep `KRIK_DATABASE=krik` on initial installation. Never use credentials from development.

```bash
sudo bash deploy/ops.sh deploy
sudo bash deploy/ops.sh health
```

The deploy command builds a missing tagged image, validates the proxy offline, waits for PostgreSQL and Redis, runs Alembic to head and starts one app and Caddy. It checks TLS, redirection, static routes, health and successive WSS deliveries over the private Docker network. Certificate issuance may need time. If the proxy is up but the check failed, inspect DNS and Caddy logs before repeating `health`. Also verify the public hostname from a separate device. Confirm account restoration, fan predictions, chat, WSS recovery and the service worker. Local checks cannot establish internet reachability.

### Updates, restart and recovery

For routine checks, skip the upload. Use the pinned SSH command above. From the Ubuntu shell, enter the active release and inspect health and resource use. Compare free space, database volume size and backup size over time. Check the public `/api/health` endpoint separately over HTTPS.

```bash
cd "/opt/krikbuzz/releases/$(sudo cat /var/lib/krikbuzz/current)"
sudo bash deploy/ops.sh health
sudo docker ps --filter label=com.docker.compose.project=krikbuzz-live
sudo docker stats --no-stream
free -h
df -h /
sudo du -sh /var/lib/docker/volumes/krikbuzz-live_pgdata /var/backups/krikbuzz
```

If the public IP changes, confirm the same instance ID and new address in EC2. Update the DNS record with your provider. Check the A record using `Resolve-DnsName play.example.com -Type A`. Compare the new IP's ED25519 key fingerprint with the EC2 system log before adding a new address to the pinned file. Stop on any trust conflict. Recheck public HTTPS and WSS after DNS converges. A DNS change alone does not require initialization or redeployment.

For updates, stage a new tag, change into that release directory and run `sudo bash deploy/ops.sh deploy`. Preserve the previous release directory and image. The script serializes operations, pauses the previous app, backs up the database and migrates before replacement. Expect brief downtime and a delivery gap. Do not change infrastructure images or database major versions as part of an ordinary app update. Existing DB and Redis containers are intentionally retained.

```bash
sudo bash deploy/ops.sh health
sudo bash deploy/ops.sh backup
sudo bash deploy/ops.sh restart
```

Backups are custom-format PostgreSQL archives plus SHA-256 checksums under `/var/backups/krikbuzz`. They contain sensitive account and chat data. Set up an encrypted off-host copy, a retention schedule and regular recovery drills. The scripts never prune data. Monitor volume space, WAL, backup growth, CPU credits, memory and container restarts. A backup on the same server cannot survive loss of the disk.

For an application rollback with an unchanged schema, first restore the matching protected configuration for the previous image. Older releases can reject newer keys such as `GRANITE_AFTER_SEQ`. Preserve the latest usage ledger and all account data. Then run `sudo bash deploy/ops.sh rollback`. This uses the previous retained tag and refuses a different Alembic head. If migration failed before switching tags, check the actual schema and redeploy the last compatible release from its directory. Never downgrade a live database blindly. Inspect active tags in `/var/lib/krikbuzz/current` and `previous`.

To rehearse recovery, pass the trusted backup basename to `sudo bash deploy/ops.sh restore FILE.dump`. It verifies the checksum, creates a unique database, restores atomically and checks the revision, user count and delivery continuity. It does not switch the active app. Review account and quota changes since the backup. For a separately authorized cutover, stop writes, preserve the current DB, disable AI, select a schema-compatible release and set `KRIK_DATABASE` to the verified restore name in the server configuration. Rotate the signing secret if revocations may have been rolled back. Redeploy and check health and account access before reopening traffic. Keep both databases until the recovery is accepted. Never use `down -v` on production.

This is a single-host deployment. It needs planned maintenance, off-host recovery and independent availability monitoring. A successful health check does not measure sustained capacity.

## External services

The optional Windows setup helpers require an independently verified ED25519 fingerprint, a dedicated known-hosts file containing just the expected IPv4 entry, and a private key outside the project. Use the same `$ip`, `$key` and `$pin` inputs as for staging. Store the verified fingerprint in `$fingerprint` in OpenSSH SHA256 format. These commands are for a fresh installation. Run only the helper you need.

```powershell
.\deploy\gmail.ps1 -Address $ip -IdentityFile $key -KnownHostsFile $pin -HostKeyFingerprint $fingerprint
py -3.13 deploy/stage_ai.py --address $ip --identity-file $key --known-hosts-file $pin --host-key-fingerprint $fingerprint cloudflare
```

Both helpers verify the host pin before transferring credentials. Enter secrets only at hidden prompts. The mail helper stages mail settings without sending email. The AI helper stages selected keys separately and requires an inactive, unconfigured AI file. Neither command activates a provider.

Use separate server-only configuration for [mail](../deploy/mail.env.example) and [AI](../deploy/ai.env.example). New installations have no working SMTP sender. Verify registration and recovery privately with a controlled recipient before public use. Gmail requires an app password, matching username and sender, and verified STARTTLS on port 587. SES is an explicit alternative. Do not put production credentials in the repository or pass passwords as command arguments.

Only after separate approval, confirm free-tier eligibility, account-wide usage and reserve at least 20%. Reconcile prior attempts and rolling guards before considering a different host. A new database does not inherit another machine's campaign ledger. Never use a new deployment to restart a diagnostic allowance. Keep diagnostics on the original ledger. Preserve usage history on recovery and keep AI off if recent usage is missing.

For a later approved activation, use the server-only AI file to set provider credentials, per-feature routes, raw provider request/token ceilings, Cloudflare Neurons, pool and feature budgets and both explicit enable flags. Use the existing `deploy` command from the active tag to recreate the app with its new settings. No image rebuild is needed. The same process applies to disabling AI. A simple container restart does not reload edited files.

