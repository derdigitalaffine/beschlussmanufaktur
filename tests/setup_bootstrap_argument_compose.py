"""Read-only real Compose parser acceptance for six existing setup path forms.
Synthetic temporary configurations only. Do not start/inspect containers,
contact DNS/SMTP, print values or read any operator environment file.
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

def run(args, cwd, env, data="", label="command"):
    result = subprocess.run(args,cwd=cwd,env=env,input=data,text=True,
                            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    # Do not print captured output or values, including on failure.
    require(result.returncode == 0,label+" unexpected exit status")
    return result.stdout,result.stderr

def setup(stack, arg, cwd, env, data="", mode="--config-only"):
    out,err=run(["bash",str(ROOT/"setup.sh"),"--stack",stack,"--env-file",arg,mode],
               cwd,env,data,stack+" "+mode)
    return out+err

def inspect(stack,cwd,arg,target,env,trace,inputs):
    # Generation and reuse must leave only the intended private file; all
    # execution takes place outside the repository checkout.
    trace.write_text("")
    created=setup(stack,arg,cwd,env,inputs)
    require(not trace.read_text(),"config-only must not invoke Compose")
    require(target.is_file() and not target.is_symlink(),"regular config file")
    require(stat.S_IMODE(target.stat().st_mode)==0o600,"private mode")
    require(list(cwd.iterdir())==[target],"only requested target created")
    original=target.read_bytes()
    values={}
    for line in target.read_text().splitlines():
        key,value=line.split("=",1)
        require(value.startswith("'") and value.endswith("'"),"ordinary quoted installer value")
        values[key]=value[1:-1]
    require(values["BM_SETUP_STACK"]==stack,"profile marker")
    checked=setup(stack,arg,cwd,env,mode="--check")
    require("Compose-Konfiguration gültig." in checked,"actual guided config check")
    require(trace.read_text().splitlines()==["version","check"],"actual read-only config invoked exact path")
    require(target.read_bytes()==original,"check preserved exact bytes")
    reused=setup(stack,arg,cwd,env)
    require("unverändert übernommen" in reused,"existing config reused")
    require(trace.read_text().splitlines()==["version","check"],"reuse must not invoke Compose")
    require(target.read_bytes()==original,"reuse preserved exact bytes")
    result,_=run(["docker","compose","--env-file",str(target),"-f",env["BM_EXPECT_COMPOSE"],
                  "config","--format","json"],cwd,env,label=stack+" actual Compose JSON")
    require(trace.read_text().splitlines()==["version","check","json"],"actual parser accepted exact target")
    try:
        services=json.loads(result)["services"]
    except Exception:
        raise AssertionError("invalid Compose JSON") from None
    ports={int(p["target"]):int(p["published"]) for p in services["caddy"]["ports"]}
    require(ports=={80:80,443:int(values["HTTPS_PORT"])},"correct host ports")
    if stack=="internal":
        e=services["backend"]["environment"]
        require(e["SERVER_ROLE"]=="internal","internal server role")
        for key in ("DJANGO_SECRET_KEY","POSTGRES_PASSWORD","DATA_ENCRYPTION_KEY","APPLICATION_URL",
                    "DJANGO_ALLOWED_HOSTS","CSRF_TRUSTED_ORIGINS"):
            require(e.get(key)==values[key],"internal mapping "+key)
        require(services["caddy"]["environment"]["SITE_ADDRESS"]==values["SITE_ADDRESS"],"internal Caddy host")
    else:
        protected=services["protected"]["environment"];public=services["public"]["environment"]
        require(protected["SERVER_ROLE"]=="protected" and public["SERVER_ROLE"]=="public","external roles")
        for prefix,e in (("PROTECTED",protected),("PUBLIC",public)):
            require(e["DJANGO_SECRET_KEY"]==values[prefix+"_SECRET_KEY"],"correct role secret")
            require(e["POSTGRES_PASSWORD"]==values[prefix+"_DB_PASSWORD"],"correct role database")
            require(e["DJANGO_ALLOWED_HOSTS"]==values[prefix+"_HOST"],"correct role host")
        require(protected["APPLICATION_URL"]=="https://"+values["PROTECTED_HOST"],"protected origin")
        require(protected["CSRF_TRUSTED_ORIGINS"]==protected["APPLICATION_URL"],"protected CSRF origin")
        require(services["caddy"]["environment"]["PUBLIC_HOST"]==values["PUBLIC_HOST"],"public Caddy host")
        require("DATA_ENCRYPTION_KEY" not in public,"protected key not mapped to public")
    for key,value in values.items():
        if value and any(word in key for word in ("SECRET_KEY","PASSWORD","ENCRYPTION_KEY","AGENT_KEY","EXCHANGE_PROTECTED_KEY","EXCHANGE_PUBLIC_KEY")):
            require(value not in created and value not in checked and value not in reused,"no synthetic private output")
    require(target.read_bytes()==original and stat.S_IMODE(target.stat().st_mode)==0o600,"immutable private config")
    require(list(cwd.iterdir())==[target],"no extra files")

def main():
    with tempfile.TemporaryDirectory(prefix="bm-argument-compose-") as tmp:
        work=Path(tmp);wrap=work/"bin";wrap.mkdir()
        trace=work/"trace"
        # Only exact read-only Compose parser calls may reach genuine Docker.
        # Both path and compose file must resolve exactly as intended.
        docker=wrap/"docker"
        docker.write_text("""#!/bin/bash
set -eu
[[ "$1" == compose ]] || exit 98
shift
if [[ "$#" == 1 && "$1" == version ]]; then
  printf '%s\\n' version >> "$BM_TRACE"
  exec "$BM_REAL_DOCKER" compose version
fi
[[ "$#" -ge 6 && "$1" == --env-file && "$3" == -f && "$5" == config ]] || exit 98
[[ "$(realpath -e -- "$2")" == "$BM_EXPECT_TARGET" && "$(realpath -e -- "$4")" == "$BM_EXPECT_COMPOSE" ]] || exit 98
if [[ "$#" == 6 && "$6" == --quiet ]]; then
  printf '%s\\n' check >> "$BM_TRACE"
elif [[ "$#" == 7 && "$6" == --format && "$7" == json ]]; then
  printf '%s\\n' json >> "$BM_TRACE"
else
  exit 98
fi
exec "$BM_REAL_DOCKER" compose "$@"
""")
        docker.chmod(0o700)
        dns=wrap/"getent";dns.write_text("#!/bin/sh\nexit 98\n");dns.chmod(0o700)
        n=0
        for stack in ("internal","external"):
            for variant in ("ordinary-space","qualified-relative","qualified-absolute"):
                cwd=work/(stack+" "+variant);cwd.mkdir()
                if variant=="ordinary-space":arg="private config.env";target=cwd/arg
                elif variant=="qualified-relative":arg="./--check";target=cwd/"--check"
                else:target=cwd/"-config";arg=str(target)
                env={"PATH":str(wrap)+os.pathsep+os.environ["PATH"],"HOME":os.environ["HOME"],"LC_ALL":"C.UTF-8",
                     "BM_REAL_DOCKER":real_docker,"BM_TRACE":str(trace),"BM_EXPECT_TARGET":str(target.resolve()),
                     "BM_EXPECT_COMPOSE":str(ROOT/("compose.yaml" if stack=="internal" else "compose.external.yaml"))}
                inputs="verwaltung.localhost\n8443\n\nn\nn\n\n" if stack=="internal" else "gremien-demo.localhost\ninfo-demo.localhost\n\nn\n\n"
                inspect(stack,cwd,arg,target,env,trace,inputs)
                n+=1
                print("Argument Compose parser: "+stack+"/"+variant+", true foreign cwd, exact path/role/ports/origin, immutable 0600; no container action.",flush=True)
        require(n==6,"six accepted path cases")
        print("Argument Compose parser: six actual read-only checks, six byte-stable reuses and six exact Compose JSON parses; no extra files, engine or private output.",flush=True)
if __name__=="__main__":
    main()
