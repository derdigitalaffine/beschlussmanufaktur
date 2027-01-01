"""Real read-only Compose parser for accepted ordinary .env scalar spellings.
This complements, rather than replaces, the existing stubbed preflight tests.
Never run container, SMTP, DNS or deploy operations; never print config values.
"""
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
real_docker = shutil.which("docker")
if not real_docker:
    raise SystemExit("Real Docker Compose CLI required for read-only parsing")

def require(condition, label):
    if not condition:
        raise AssertionError(label)

def run(args, env, data="", label="command"):
    result = subprocess.run(args, cwd=ROOT, env=env, input=data, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    # No subprocess output or configuration values copied to exceptions.
    require(result.returncode == 0, label + " unexpected exit status")
    return result.stdout, result.stderr

def setup(stack, path, env, data="", mode="--config-only"):
    out, err = run(["bash", "setup.sh", "--stack", stack, "--env-file", str(path), mode],
                   env, data, stack + " " + mode)
    return out + err

def check(stack, path, env, values, secrets):
    before = path.read_bytes()
    require(stat.S_IMODE(path.stat().st_mode) == 0o600 and not path.is_symlink(),
            "private regular file")
    checked = setup(stack, path, env, mode="--check")
    require("Compose-Konfiguration gültig." in checked, "actual guided config check")
    require(path.read_bytes() == before, "check preserved exact bytes")
    reused = setup(stack, path, env)
    require("unverändert übernommen" in reused, "existing config reused")
    require(path.read_bytes() == before, "reuse preserved exact bytes")
    for value in secrets:
        require(value not in checked and value not in reused, "no synthetic private values in setup output")
    compose_file = "compose.yaml" if stack == "internal" else "compose.external.yaml"
    result, _ = run(["docker", "compose", "--env-file", str(path), "-f", compose_file,
                     "config", "--format", "json"], env, label=stack + " real Compose JSON")
    try:
        services = json.loads(result)["services"]
    except Exception:
        raise AssertionError("invalid Compose JSON") from None
    role = "backend" if stack == "internal" else "protected"
    target = services[role]["environment"]
    for key in ("SMTP_HOST", "SMTP_FROM"):
        require(target.get(key) == values[key], role + " ordinary scalar mapping: " + key)
    if stack == "internal":
        require(services["caddy"]["environment"].get("SITE_ADDRESS") == values["SITE_ADDRESS"], "internal Caddy host")
        require(target["SERVER_ROLE"] == "internal", "internal role")
        require(target["APPLICATION_URL"] == "https://" + values["SITE_ADDRESS"] + ":8443", "internal origin")
        for worker in ("exchange-worker", "invitation-worker", "notification-worker", "operations-worker"):
            require(services[worker]["environment"] == target, "worker mapping")
    else:
        require(target["SERVER_ROLE"] == "protected" and services["public"]["environment"]["SERVER_ROLE"] == "public",
                "external roles")
        require(target["DJANGO_ALLOWED_HOSTS"] == values["PROTECTED_HOST"], "protected host")
        require(target["APPLICATION_URL"] == "https://" + values["PROTECTED_HOST"], "protected origin")
        require(target["CSRF_TRUSTED_ORIGINS"] == target["APPLICATION_URL"], "protected CSRF origin")
        require(services["public"]["environment"]["DJANGO_ALLOWED_HOSTS"] == values["PUBLIC_HOST"], "public host")
        for key in ("PROTECTED_HOST", "PUBLIC_HOST"):
            require(services["caddy"]["environment"].get(key) == values[key], "external Caddy host: " + key)
        require(services["protected-notification-worker"]["environment"] == target, "protected worker mapping")
        require("SMTP_HOST" not in services["public"]["environment"] and "SMTP_FROM" not in services["public"]["environment"],
                "public does not receive protected SMTP mapping")
    require(path.read_bytes() == before and stat.S_IMODE(path.stat().st_mode) == 0o600,
            "Compose parse preserved bytes and private mode")

def main():
    with tempfile.TemporaryDirectory(prefix="bm-scalar-compose-") as tmp:
        work = Path(tmp)
        wrap = work / "bin"
        wrap.mkdir()
        # Real Docker CLI can only parse config/version; an unexpected command
        # fails the test instead of starting or observing any containers.
        wrapper = wrap / "docker"
        wrapper.write_text("""#!/bin/bash
set -eu
[[ "$1" == compose ]] || exit 98
shift
if [[ "$*" == version || "$*" == *" config --quiet" || "$*" == *" config --format json" ]]; then
  exec "$BM_REAL_DOCKER" compose "$@"
fi
exit 98
""")
        wrapper.chmod(0o700)
        dns = wrap / "getent"
        dns.write_text("#!/bin/sh\nexit 98\n")
        dns.chmod(0o700)
        env = {"PATH": str(wrap) + os.pathsep + os.environ["PATH"],
               "HOME": os.environ["HOME"], "LC_ALL": "C.UTF-8", "BM_REAL_DOCKER": real_docker}
        verified = 0
        for stack in ("internal", "external"):
            path = work / (stack + " scalar.env")
            if stack == "internal":
                inputs = "verwaltung.localhost\n8443\n\nn\nn\n\n"
                hosts = {"SITE_ADDRESS": "verwaltung.localhost"}
            else:
                inputs = "gremien-demo.localhost\ninfo-demo.localhost\n\nn\n\n"
                hosts = {"PROTECTED_HOST": "gremien-demo.localhost", "PUBLIC_HOST": "info-demo.localhost"}
            setup(stack, path, env, inputs)
            original = path.read_text().splitlines()
            values = {**hosts, "SMTP_HOST": "smtp.example.invalid", "SMTP_FROM": "setup@example.invalid"}
            secrets = []
            for line in original:
                key, value = line.split("=", 1)
                if any(word in key for word in ("SECRET_KEY", "PASSWORD", "ENCRYPTION_KEY", "AGENT_KEY")):
                    unquoted = value.strip("'")
                    if unquoted:
                        secrets.append(unquoted)
            keep = [line for line in original if line.split("=", 1)[0] not in values]
            for variant in ("mixed-quotes", "unquoted-spaces", "mixed-crlf"):
                # Exactly ordinary spellings already exercised by scalar CLI;
                # no interpolation, escape, multiline or comment grammar.
                lines = list(keep)
                for index, (key, value) in enumerate(values.items()):
                    quote = "" if variant == "unquoted-spaces" else ('"' if index % 2 == 0 else "'")
                    lines.append("  " + key + " = " + quote + value + quote + "  ")
                nl = "\r\n" if variant == "mixed-crlf" else "\n"
                path.write_bytes((nl.join(lines) + nl).encode("utf-8"))
                path.chmod(0o600)
                check(stack, path, env, values, secrets)
                verified += 1
                print("Scalar Compose parser: " + stack + "/" + variant + "; actual check, role/host/SMTP mapping, immutable private bytes; no container action.", flush=True)
        require(verified == 6, "six actual configurations")
        print("Scalar Compose parser: 6 accepted configurations, 6 actual read-only checks, 6 byte-stable reuses; no container action or private value output.", flush=True)

if __name__ == "__main__":
    main()
