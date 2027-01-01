"""Read-only real Compose parsing of corrected guided installer output.
Only temporary synthetic configurations; never print values or invoke deployment.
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

def run(args, env, data="", label="command", expected=0):
    result = subprocess.run(args, cwd=ROOT, env=env, input=data, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    # No exception containing captured output or synthetic values.
    require(result.returncode == expected, label + " unexpected exit status")
    return result.stdout + result.stderr

def env_values(path):
    require(stat.S_IMODE(path.stat().st_mode) == 0o600, "private file mode")
    require(not path.is_symlink(), "private file identity")
    values = {}
    for line in path.read_text().splitlines():
        key, value = line.split("=", 1)
        require(value.startswith("'") and value.endswith("'"), "quoted installer value")
        values[key] = value[1:-1]
    return values

def setup(stack, path, env, data="", mode="--config-only", expected=0):
    return run(["bash", "setup.sh", "--stack", stack, "--env-file", str(path), mode],
               env, data, stack + " " + mode, expected)

def compare(environment, key, values, config_key=None):
    require(environment.get(key) == values.get(config_key or key), "Compose value mismatch: " + key)

def inspect(stack, path, env):
    values = env_values(path)
    before = path.read_bytes()
    check = setup(stack, path, env, mode="--check")
    require("Compose-Konfiguration gültig." in check, "real CLI config check")
    require(path.read_bytes() == before, "check preserved exact bytes")
    reuse = setup(stack, path, env)
    require("unverändert übernommen" in reuse, "existing config reused")
    require(path.read_bytes() == before, "reuse preserved exact bytes")
    compose_file = "compose.yaml" if stack == "internal" else "compose.external.yaml"
    result = subprocess.run(["docker", "compose", "--env-file", str(path), "-f", compose_file,
                             "config", "--format", "json"], cwd=ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    require(result.returncode == 0, "real Compose JSON config parsing")
    try:
        services = json.loads(result.stdout)["services"]
    except Exception:
        raise AssertionError("invalid Compose JSON") from None
    ports = {int(p["target"]): int(p["published"]) for p in services["caddy"]["ports"]}
    require(ports == {80: 80, 443: int(values["HTTPS_PORT"])}, "generated host port mapping")
    if stack == "internal":
        e = services["backend"]["environment"]
        require(e["SERVER_ROLE"] == "internal", "internal role")
        for key in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "DATA_ENCRYPTION_KEY",
                    "TLS_INTERNAL_AGENT_KEY", "APPLICATION_URL", "DJANGO_ALLOWED_HOSTS",
                    "CSRF_TRUSTED_ORIGINS"):
            compare(e, key, values)
        compare(services["db"]["environment"], "POSTGRES_PASSWORD", values)
        compare(services["caddy"]["environment"], "SITE_ADDRESS", values)
        compare(services["tls-agent"]["environment"], "TLS_AGENT_KEY", values, "TLS_INTERNAL_AGENT_KEY")
        for worker in ("exchange-worker", "invitation-worker", "notification-worker", "operations-worker"):
            require(services[worker]["environment"] == e, "worker environment matches backend")
        for key in ("EXCHANGE_SOURCE", "EXCHANGE_PROTECTED_KEY", "EXCHANGE_PUBLIC_KEY",
                    "EXCHANGE_PROTECTED_URL", "EXCHANGE_PUBLIC_URL"):
            require(e.get(key, "") == values.get(key, ""), "internal exchange mapping")
    else:
        protected = services["protected"]["environment"]
        public = services["public"]["environment"]
        require(protected["SERVER_ROLE"] == "protected" and public["SERVER_ROLE"] == "public",
                "external roles")
        for role, e in (("protected", protected), ("public", public)):
            prefix = role.upper()
            compare(e, "DJANGO_SECRET_KEY", values, prefix + "_SECRET_KEY")
            compare(e, "POSTGRES_PASSWORD", values, prefix + "_DB_PASSWORD")
            compare(e, "DJANGO_ALLOWED_HOSTS", values, prefix + "_HOST")
            compare(services[role + "-db"]["environment"], "POSTGRES_PASSWORD", values, prefix + "_DB_PASSWORD")
            require(e["POSTGRES_HOST"] == role + "-db", "role-specific database")
            require(e.get("EXCHANGE_SOURCE", "") == values.get("EXCHANGE_SOURCE", ""), "exchange source")
            require(e.get("EXCHANGE_" + prefix + "_KEY", "") == values.get("EXCHANGE_" + prefix + "_KEY", ""),
                    "role-specific exchange key")
        compare(protected, "DATA_ENCRYPTION_KEY", values, "PROTECTED_DATA_ENCRYPTION_KEY")
        require(protected["APPLICATION_URL"] == "https://" + values["PROTECTED_HOST"], "protected origin")
        require(protected["CSRF_TRUSTED_ORIGINS"] == protected["APPLICATION_URL"], "protected CSRF origin")
        require("EXCHANGE_PROTECTED_KEY" not in public and "EXCHANGE_PUBLIC_KEY" not in protected,
                "separate channel mappings")
        require("DATA_ENCRYPTION_KEY" not in public, "public does not receive protected encryption key")
        compare(services["tls-agent"]["environment"], "TLS_AGENT_KEY", values, "TLS_EXTERNAL_AGENT_KEY")
        require(services["protected-notification-worker"]["environment"] == protected, "protected worker mapping")
    # Only a synthetic generated value, and only compare privately in memory.
    for key, value in values.items():
        if value and any(word in key for word in ("SECRET_KEY", "PASSWORD", "ENCRYPTION_KEY", "AGENT_KEY", "EXCHANGE_PROTECTED_KEY", "EXCHANGE_PUBLIC_KEY")):
            require(value not in check and value not in reuse, "no private values in installer output")
    require(path.read_bytes() == before, "Compose parsing preserved env file")
    return values

def main():
    with tempfile.TemporaryDirectory(prefix="bm-compose-config-") as tmp:
        work = Path(tmp)
        wrap = work / "bin"
        wrap.mkdir()
        # Guard all Docker calls in this test, including the actual setup.sh
        # --check: only version/config can reach the real CLI.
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
        env = {"PATH": str(wrap) + os.pathsep + os.environ["PATH"],
               "HOME": os.environ["HOME"], "LC_ALL": "C.UTF-8", "BM_REAL_DOCKER": real_docker}
        all_paths = []
        for enabled in (False, True):
            internal = work / ("internal paired.env" if enabled else "internal standalone.env")
            external = work / ("external paired.env" if enabled else "external standalone.env")
            internal_data = "internal.example.invalid\n8443\n\nn\n"
            if enabled:
                failed = setup("internal", internal, env, internal_data + "j\nhttps://" + "a"*64 + ".example.invalid\n\n\n\n", expected=1)
                require(not internal.exists() and not list(work.glob(".bm-setup.*")), "invalid internal draft absent")
                require("Keine endgültige .env angelegt" in failed, "internal draft diagnostic")
                internal_data += "j\nhttps://gremien.example.invalid\nhttps://info.example.invalid\n\n\n"
            else:
                internal_data += "n\n\n"
            setup("internal", internal, env, internal_data)
            iv = inspect("internal", internal, env)
            ext_data = "gremien.example.invalid\ninfo.example.invalid\n\n"
            if enabled:
                failed = setup("external", external, env, ext_data + "j\nnot-a-uuid\n" + iv["EXCHANGE_PROTECTED_KEY"] + "\n" + iv["EXCHANGE_PUBLIC_KEY"] + "\n\n", expected=1)
                require(not external.exists() and not list(work.glob(".bm-setup.*")), "invalid external draft absent")
                require("Keine endgültige .env angelegt" in failed, "external draft diagnostic")
                ext_data += "j\n" + iv["EXCHANGE_SOURCE"] + "\n" + iv["EXCHANGE_PROTECTED_KEY"] + "\n" + iv["EXCHANGE_PUBLIC_KEY"] + "\n\n"
            else:
                ext_data += "n\n\n"
            setup("external", external, env, ext_data)
            ev = inspect("external", external, env)
            if enabled:
                for key in ("EXCHANGE_SOURCE", "EXCHANGE_PROTECTED_KEY", "EXCHANGE_PUBLIC_KEY"):
                    require(iv[key] == ev[key], "paired installation exchange identity")
                require(iv["EXCHANGE_PROTECTED_KEY"] != iv["EXCHANGE_PUBLIC_KEY"], "distinct paired channels")
            all_paths.extend((internal, external))
            print("Installer real Compose parser: internal/external " + ("paired corrected" if enabled else "standalone") +
                  ", role/ports/origin/private mappings and immutable 0600 files verified.", flush=True)
        require(len(all_paths) == 4, "four actual installer outputs")
        require(not list(work.glob(".bm-setup.*")), "no remaining temporary drafts")
        print("Installer real Compose parser: four configurations, two late rejections, four config checks, four byte-stable reuses; no container action.", flush=True)

if __name__ == "__main__":
    main()
