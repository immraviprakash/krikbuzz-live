# Packaging is local unless -Send is explicitly supplied.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-z0-9][a-z0-9_-]{0,47}$')][string]$Tag,
    [switch]$Send,
    [string]$Address,
    [string]$IdentityFile,
    [string]$KnownHostsFile
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if ($Tag -cnotmatch '^[a-z0-9][a-z0-9_-]{0,47}$') { throw 'Invalid release tag' }
$items = @(
    'Dockerfile', '.dockerignore', 'compose.production.yaml',
    'deploy/bootstrap.sh', 'deploy/ops.sh', 'deploy/verify.py', 'deploy/Caddyfile',
    'deploy/compose.commentary.yaml', 'deploy/init.sql', 'deploy/production.env.example', 'deploy/ai.env.example', 'deploy/mail.env.example',
    'server/alembic.ini', 'server/alembic/env.py', 'server/requirements.txt', 'server/requirements.lock',
    'web/package.json', 'web/package-lock.json', 'web/tsconfig.json', 'web/vite.config.ts',
    'web/index.html', 'web/build-sw.mjs', 'web/sw.js', 'web/public/appearance.js',
    'web/public/manifest.webmanifest', 'web/public/mark.svg', 'web/public/cricket-bat.svg',
    'web/public/fonts/BarlowCondensed-BoldItalic.ttf', 'web/public/fonts/Barlow-OFL.txt',
    'web/public/cricket-ball.svg', 'web/public/fonts/inter-latin-wght-normal.woff2',
    'web/public/batting-stance.svg', 'web/public/batting-drive.svg',
    'web/public/fonts/LICENSE', 'web/public/icon-192.png', 'web/public/icon-512.png', 'web/src/field.svg'
)
foreach ($dir in 'server/app','server/app/domain','server/alembic/versions','web/src') {
    $pattern = if ($dir -eq 'web/src') { '^[\w-]+\.(ts|tsx|css)$' } else { '^[\w-]+\.py$' }
    foreach ($file in Get-ChildItem -LiteralPath (Join-Path $root $dir) -File) {
        if ($file.Name -cmatch $pattern) {
            if ($file.Name -match 'secret|credential|private|^local[_.-]') { throw 'Unexpected private source file' }
            $items += "$dir/$($file.Name)"
        }
    }
}
foreach ($name in $items) {
    $current = $root
    foreach ($part in $name.Split('/')) {
        $current = Join-Path $current $part
        if ((Get-Item -Force -LiteralPath $current).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "Refusing linked release path $name"
        }
    }
    if ($name -notmatch '\.(png|woff2|ttf)$') {
        $source = [IO.File]::ReadAllText($current)
        if ($source -cmatch '-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:AKIA|ASIA)[A-Z0-9]{16}|(?:AIza|gsk_|ghp_|sk-proj-)[\w-]{22,}') {
            throw "Review potential secret in $name"
        }
        if ($name.EndsWith('.env.example') -and $source -cmatch '(?m)^(?:JWT_SECRET|MAIL_FROM|SMTP_USERNAME|\w+_(?:PASSWORD|TOKEN|API_KEY|ACCOUNT_ID|SMTP_USER))=[^\r\n]+') {
            throw "Credential placeholders must be empty in $name"
        }
        if ($name.EndsWith('.sh') -and $source.Contains([char]13)) { throw "Use LF line endings in $name" }
    }
}
$folder = Join-Path $root '.local/releases'
New-Item -ItemType Directory -Force -Path $folder | Out-Null
$archive = Join-Path $folder "krikbuzz-$Tag.tar.gz"
if (Test-Path -LiteralPath $archive) { throw 'Use a new tag for every package' }
& tar.exe -czf $archive -C $root @items
if ($LASTEXITCODE) { throw 'Archive creation failed' }
$contents = & tar.exe -tzf $archive
if ($LASTEXITCODE -or (Compare-Object $items $contents -CaseSensitive)) { throw 'Unexpected archive contents' }
$digest = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
Write-Output "$archive ($($items.Count) files) SHA256 $digest"
if (!$Send) { return }
$ip = [IPAddress]::None
if (![IPAddress]::TryParse($Address,[ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or $Address -ne $ip.ToString()) {
    throw 'Use the verified public IPv4 address'
}
$key = (Resolve-Path -LiteralPath $IdentityFile).Path
$argsSSH = @('-i',$key,'-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ForwardAgent=no')
if ($KnownHostsFile) {
    $pin = (Resolve-Path -LiteralPath $KnownHostsFile).Path
    $argsSSH += @('-o',"UserKnownHostsFile=$pin",'-o','HostKeyAlgorithms=ssh-ed25519',
        '-o','UpdateHostKeys=no','-o','BatchMode=yes','-o','ClearAllForwardings=yes')
}
$remote = "ubuntu@$Address"
$stage = ".krikbuzz-$Tag-$([guid]::NewGuid().ToString('N'))"
& ssh.exe @argsSSH $remote "umask 077 && mkdir $stage"
if ($LASTEXITCODE) { throw 'Staging failed. Check the independently verified SSH host key' }
& scp.exe @argsSSH $archive "${remote}:$stage/release.tar.gz"
if ($LASTEXITCODE) { throw 'Upload failed' }
$release = "/opt/krikbuzz/releases/$Tag"
$extract = "set -eu; cd $stage; echo '$digest  release.tar.gz' | sha256sum -c -; sudo -n install -d -m 0755 /opt/krikbuzz/releases; sudo -n mkdir -m 0755 $release; sudo -n tar --no-same-owner --no-same-permissions -xzf release.tar.gz -C $release; rm release.tar.gz; cd ..; rmdir $stage"
& ssh.exe @argsSSH $remote $extract
if ($LASTEXITCODE) { throw 'Extraction failed or release already exists. Inspect staging before retrying.' }
Write-Output "Staged $release. No services changed."
