"""Stage selected provider keys outside the release. Never activate inference."""

import argparse
import base64
import getpass
import json
from ipaddress import IPv4Address
from pathlib import Path
import subprocess
import sys
import warnings

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {
    "cloudflare": ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"),
    "groq": ("GROQ_API_KEY",),
    "gemini": ("GEMINI_API_KEY",),
}
# Only this fixed reader is present in argv. Credentials travel on SSH stdin.
READER = r"""
import os,sys,stat,json,re,resource,tempfile
from pathlib import Path
def stage():
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    os.umask(0o077)
    folder=Path('/etc/krikbuzz')
    active=folder/'ai.env'
    for path,mode in [(folder,stat.S_IFDIR|0o700),(active,stat.S_IFREG|0o600)]:
        st=path.lstat()
        if st.st_uid or st.st_mode!=mode:
            sys.exit('Unexpected owner or mode')
    fields={'CLOUDFLARE_ACCOUNT_ID','CLOUDFLARE_API_TOKEN','GEMINI_API_KEY','GROQ_API_KEY'}
    config=dict(line.split('=',1) for line in active.read_text().splitlines() if '=' in line and not line.startswith('#'))
    dest=folder/'ai.keys.staged'
    if config.get('AI_ENABLED')!='0' or any(config.get(k) for k in fields) or os.path.lexists(dest):
        sys.exit('Existing settings preserved. Refusing to overwrite.')
    values=json.loads(sys.stdin.buffer.read(8192))
    if not values or not set(values)<=fields or any(not re.fullmatch('[A-Za-z0-9_.=-]{16,512}',v) for v in values.values()):
        sys.exit('Invalid input. No change.')
    if 'CLOUDFLARE_ACCOUNT_ID' in values and not re.fullmatch('[a-fA-F0-9]{32}',values['CLOUDFLARE_ACCOUNT_ID']):
        sys.exit('Invalid account. No change.')
    with tempfile.NamedTemporaryFile(mode='w',dir=folder) as f:
        for k,v in values.items():
            print(k+'='+v,file=f)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name,dest)
    print('Protected keys staged. Active configuration unchanged.')
try:
    stage()
except Exception:
    sys.exit('Staging failed. Check protected configuration.')
"""


def ssh(args):
    address = str(IPv4Address(args.address))
    pin = args.known_hosts_file.resolve(strict=True)
    identity = args.identity_file.resolve(strict=True)
    check = subprocess.run(
        ["ssh-keygen.exe", "-lf", str(pin), "-E", "sha256"],
        capture_output=True, check=True, text=True,
    )
    expected = f"256 {args.host_key_fingerprint} {address} (ED25519)"
    if check.stdout.strip().splitlines() != [expected]:
        sys.exit("Host key pin mismatch")
    return [
        "ssh.exe",
        "-F",
        "none",
        "-T",
        "-i",
        str(identity),
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "ConnectTimeout=12",
        "-o",
        "ForwardAgent=no",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "HostKeyAlgorithms=ssh-ed25519",
        "-o",
        "GlobalKnownHostsFile=none",
        "-o",
        "UserKnownHostsFile=" + pin.as_posix(),
        f"ubuntu@{address}",
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--address", required=True, type=IPv4Address)
    parser.add_argument("--identity-file", type=Path, required=True)
    parser.add_argument("--known-hosts-file", type=Path, required=True)
    parser.add_argument("--host-key-fingerprint", required=True)
    parser.add_argument("providers", nargs="+", choices=FIELDS)
    parser.add_argument(
        "--existing",
        action="store_true",
        help="Use only selected existing local credentials",
    )
    args = parser.parse_args()
    command = ssh(args)
    keys = [k for p in args.providers for k in FIELDS[p]]
    if args.existing:
        from dotenv import dotenv_values

        settings = dotenv_values(ROOT / ".env", interpolate=False)
        values = {k: settings.get(k) for k in keys}
    else:
        if not sys.stdin.isatty():
            sys.exit("Interactive terminal required")
        warnings.simplefilter("error", getpass.GetPassWarning)
        values = {k: getpass.getpass(k + " (hidden): ").strip() for k in keys}
    if not all(values.values()):
        sys.exit("Missing selected credential")
    payload = base64.b64encode(READER.encode()).decode()
    remote = (
        "sudo -n python3 -I -c 'import base64,sys;exec(base64.b64decode(sys.argv[1]))' "
        + payload
    )
    if subprocess.run(command + [remote], input=json.dumps(values).encode()).returncode:
        sys.exit("Staging refused")


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        sys.exit("Setup failed or cancelled. No credential details printed.")
