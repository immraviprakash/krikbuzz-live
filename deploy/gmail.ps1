# Run locally. Only the fixed setup program crosses the command line.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Address,
    [Parameter(Mandatory)][string]$IdentityFile,
    [Parameter(Mandatory)][string]$KnownHostsFile,
    [Parameter(Mandatory)][ValidatePattern('^SHA256:[A-Za-z0-9+/]{43}$')][string]$HostKeyFingerprint
)
$ErrorActionPreference = 'Stop'
$ip = [IPAddress]::None
if (![IPAddress]::TryParse($Address,[ref]$ip) -or $ip.AddressFamily -ne 'InterNetwork' -or $Address -ne $ip.ToString()) {
    throw 'Use the verified public IPv4 address'
}
$hostsFile = (Resolve-Path -LiteralPath $KnownHostsFile).Path.Replace('\','/')
$identity = (Resolve-Path -LiteralPath $IdentityFile).Path
$fingerprint = @(ssh-keygen.exe -lf $hostsFile -E sha256)
if ($LASTEXITCODE -or $fingerprint.Count -ne 1 -or
    $fingerprint[0] -cne "256 $HostKeyFingerprint $Address (ED25519)") {
    throw 'Production host key pin mismatch'
}
$program = [Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $PSScriptRoot 'gmail_setup.py')))
$command = "sudo -n python3 -I -c 'import base64,sys;exec(base64.b64decode(sys.argv[1]))' $program"
& ssh.exe -F none -tt -i $identity -o BatchMode=yes -o ConnectTimeout=12 -o IdentitiesOnly=yes -o ForwardAgent=no -o ClearAllForwardings=yes -o GlobalKnownHostsFile=none -o StrictHostKeyChecking=yes -o HostKeyAlgorithms=ssh-ed25519 -o UpdateHostKeys=no -o "UserKnownHostsFile=$hostsFile" "ubuntu@$Address" $command
if ($LASTEXITCODE) { throw 'Gmail staging did not complete. Check the SSH terminal message.' }
