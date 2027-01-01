"""Actual bootstrap command through a POSIX controlling terminal, isolated SQLite.
No real accounts, no production settings, no password output (including failures).
"""
import errno
import os
from pathlib import Path
import pty
import secrets
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
BACKEND=ROOT/"backend"
EMAIL="fixture-first-account@example.invalid"
PASSWORD="Synthetic-"+secrets.token_urlsafe(24)+"-!9"
OTHER="Different-"+secrets.token_urlsafe(24)+"-!9"
PROMPTS=("E-Mail-Adresse:", "Name des Verwaltungsverbunds:", "Passwort (mindestens 12 Zeichen):", "Passwort wiederholen:")

def require(condition,label):
    if not condition: raise AssertionError(label)

def snapshot(path):
    with sqlite3.connect(path) as db:
        names=[row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'core_%' ORDER BY name")]
        return {name:db.execute(f'SELECT * FROM "{name}" ORDER BY 1').fetchall() for name in names}

def command(env,args):
    result=subprocess.run([sys.executable,"manage.py",*args],cwd=BACKEND,env=env,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    require(result.returncode==0,"isolated database migration failed")

def terminal(env, answers, label, expected=1, message="Einrichtung abgebrochen"):
    pid,fd=pty.fork()
    if pid==0:
        os.chdir(BACKEND)
        os.execve(sys.executable,[sys.executable,"manage.py","bootstrap"],env)
    output=bytearray()
    sent=0
    cursor=0
    deadline=time.monotonic()+25
    status=None
    try:
        while time.monotonic()<deadline:
            ready,_,_=select.select([fd],[],[],0.1)
            if ready:
                try:
                    chunk=os.read(fd,65536)
                except OSError as error:
                    if error.errno==errno.EIO: break
                    raise
                if not chunk: break
                output.extend(chunk)
                if sent<len(answers):
                    needle=PROMPTS[sent].encode()
                    index=output.find(needle,cursor)
                    if index!=-1:
                        cursor=index+len(needle)
                        value=answers[sent]
                        os.write(fd,value if isinstance(value,bytes) else (value+"\n").encode())
                        sent+=1
            done,status_now=os.waitpid(pid,os.WNOHANG)
            if done:
                status=status_now
                break
        if status is None:
            done,status_now=os.waitpid(pid,os.WNOHANG)
            if not done:
                os.kill(pid,signal.SIGKILL)
                os.waitpid(pid,0)
                raise AssertionError(label+": terminal timeout")
            status=status_now
    finally:
        os.close(fd)
    # Never print output: a terminal may echo a credential unexpectedly.
    require(PASSWORD.encode() not in output and OTHER.encode() not in output,label+": password echo")
    require(os.WIFEXITED(status) and os.WEXITSTATUS(status)==expected,label+": exit status")
    require(message.encode() in output,label+": expected diagnostic missing")
    require(sent==len(answers),label+": input stage not reached")
    return bytes(output)

def main():
    with tempfile.TemporaryDirectory(prefix="bm-bootstrap-pty-") as tmp:
        work=Path(tmp)
        db=work/"isolated.sqlite3"
        (work/"bm_bootstrap_terminal_settings.py").write_text(
            "from config.test_settings import *\nimport os\n"
            "DATABASES={'default': {'ENGINE':'django.db.backends.sqlite3','NAME':os.environ['BM_TERMINAL_DB']}}\n"
        )
        env={"PATH":os.environ["PATH"],"HOME":os.environ["HOME"],"LANG":"C.UTF-8",
             "PYTHONPATH":str(work)+os.pathsep+str(BACKEND),
             "DJANGO_SETTINGS_MODULE":"bm_bootstrap_terminal_settings",
             "BM_TERMINAL_DB":str(db),"SERVER_ROLE":"internal","PYTHONUNBUFFERED":"1"}
        command(env,["migrate","--noinput","--verbosity","0"])
        before=snapshot(db)
        require(before.get("core_user")==[],"fresh test user table")
        require(before.get("core_organization")==[],"fresh test organization table")
        valid=[EMAIL,"Fiktive Verwaltung",PASSWORD,PASSWORD]
        for marker,name in ((b"\x04","EOF"),(b"\x03","interrupt")):
            for i in range(4):
                terminal(env,valid[:i]+[marker],f"{name} step {i+1}")
                require(snapshot(db)==before,f"{name} changed database")
        for answers,message in (([EMAIL,"X"*201,PASSWORD,PASSWORD],"Name des Verwaltungsverbunds:"),
                                ([EMAIL,"   ",PASSWORD,PASSWORD],"Bezeichnung fehlt"),
                                ([EMAIL,"Fiktive Verwaltung",PASSWORD,OTHER],"Passwörter stimmen nicht")):
            terminal(env,answers,"invalid input",message=message)
            require(snapshot(db)==before,"invalid input changed database")
        for role in ("public","protected"):
            other_env={**env,"SERVER_ROLE":role}
            out=terminal(other_env,[],role,message="Bootstrap ist nur im internen Fachsystem erlaubt.")
            require(not any(p.encode() in out for p in PROMPTS),role+": no prompts")
            require(snapshot(db)==before,role+": changed database")
        print("Bootstrap real PTY: 8 aborts at four prompts, 3 rejected inputs and 2 non-internal role refusals; no DB writes; no password echo.",flush=True)
        name="Fiktive Verwaltung "+"X"*(200-len("Fiktive Verwaltung "))
        terminal(env,[EMAIL,name,PASSWORD,PASSWORD],"successful first run",expected=0,message="Einrichtung abgeschlossen")
        after=snapshot(db)
        require(after!=before,"successful command did not write")
        # Inspect actual persistent database using the same isolated test
        # settings; never pass or print credentials via command arguments.
        sys.path.insert(0,str(work));sys.path.insert(0,str(BACKEND))
        os.environ.update({"DJANGO_SETTINGS_MODULE":env["DJANGO_SETTINGS_MODULE"],"BM_TERMINAL_DB":str(db),"SERVER_ROLE":"internal"})
        import django
        django.setup()
        from core.models import AuditEvent,Membership,Organization,RegistryRecord,SampleBundle,SystemOperator,User
        from django.db import connections
        require(User.objects.count()==1,"one account")
        user=User.objects.get(email=EMAIL)
        require(user.check_password(PASSWORD),"stored synthetic password hash")
        require(Organization.objects.count()==2,"administration and sample organization")
        org=Organization.objects.get(kind=Organization.Kind.ADMINISTRATION)
        require(org.name==name,"200-character organization preserved")
        membership=Membership.objects.get(organization=org,user=user)
        require(membership.role==Membership.Role.ORGANIZATION_ADMIN and user.last_context_id==membership.pk,
                "explicit initial admin and context")
        require(SystemOperator.objects.filter(user=user).count()==1,"one system operator")
        bundle=SampleBundle.objects.get(parent=org)
        require(bundle.organization.is_test_data and len(bundle.record_ids)==3,"marked sample bundle")
        require(RegistryRecord.objects.filter(organization=bundle.organization).count()==3,"sample records")
        require(AuditEvent.objects.filter(action="installation.bootstrapped",object_id=str(org.pk)).count()==1,"one installation audit")
        connections.close_all()
        out=terminal(env,[],"repeat",message="Bereits eingerichtet")
        require(not any(p.encode() in out for p in PROMPTS),"repeat requested inputs")
        require(snapshot(db)==after,"repeat changed persisted database")
        print("Bootstrap real PTY: corrected first run, one account/admin/operator, marked sample bundle with three records, audit, verified password hash, repeat refused before prompts and unchanged DB.",flush=True)

if __name__=="__main__":
    main()
