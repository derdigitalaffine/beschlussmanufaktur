#!/usr/bin/env python3
"""Local operator only. Never mount Docker's socket into the application."""
import argparse,fcntl,hashlib,json,os,stat,subprocess,sys,tarfile,tempfile
from datetime import datetime,timezone
UTC=timezone.utc
from pathlib import Path,PurePosixPath
from backup_crypto import read_key,encrypt,decrypt
ROOT=Path(__file__).resolve().parents[1]
STACKS={
 'internal':{'file':'compose.yaml','apps':['backend'],'databases':[('db','beschlussmanufaktur','beschlussmanufaktur')],'volumes':['files','caddy','tls'],'workers':['exchange-worker','notification-worker','invitation-worker','operations-worker','tls-agent','caddy']},
 'external':{'file':'compose.external.yaml','apps':['protected','public'],'databases':[('protected-db','beschlussmanufaktur','protected'),('public-db','beschlussmanufaktur','public')],'volumes':['files','caddy','tls'],'workers':['protected-notification-worker','tls-agent','caddy']}}

class Compose:
 def __init__(self,stack):self.config=STACKS[stack];self.base=['docker','compose','-f',str(ROOT/self.config['file'])]
 def run(self,*args,output=None,input=None):
    result=subprocess.run([*self.base,*args],cwd=ROOT,stdin=input,stdout=output or subprocess.PIPE,stderr=subprocess.PIPE,check=False)
    if result.returncode:
       detail=(' Volumewerkzeug: '+result.stderr.decode(errors='replace')[-1500:]) if 'volume_stream.py' in args else ''
       raise RuntimeError('Compose-Betriebsaktion fehlgeschlagen: '+' '.join(args[:6])+'; Dienstkonfiguration lokal prüfen.'+detail)
    return result.stdout.decode().strip() if output is None else ''
 def manage(self,app,*args):return self.run('exec','-T',app,'python','manage.py',*args)

def sha(path):
 value=hashlib.sha256()
 with path.open('rb') as stream:
    while block:=stream.read(1024*1024):value.update(block)
 return value.hexdigest()

def backup(args):
 target=Path(args.target).resolve();keyfile=Path(args.key_file).resolve()
 if target==ROOT or ROOT in target.parents or target==keyfile.parent or target in keyfile.parents:raise ValueError('Separates Sicherungsziel und getrennten Schlüsselpfad wählen.')
 summary=prepare_summary_path(args.status_file,target,keyfile,args.stack) if args.status_file else None
 c=Compose(args.stack)
 target.mkdir(parents=True,exist_ok=True);target.chmod(0o700);key=read_key(keyfile)
 lock=open(target/'.backup.lock','a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 running=set(c.run('ps','--status','running','--services').splitlines());apps=c.config['apps']
 if not set(apps)<=running:raise ValueError('Fach-/Portaldienste müssen vor der Sicherung laufen.')
 pause=[s for s in c.config['workers'] if s in running]
 # Work directory is private local temporary storage, never the remote backup target.
 with tempfile.TemporaryDirectory(prefix='bm-backup-') as tmp:
    work=Path(tmp);work.chmod(0o700)
    failure=None
    resumed=True
    paused_requested=False
    enabled_by_backup=[]
    try:
        previous={app:c.manage(app,'maintenance','status') for app in apps}
        if any(state not in {'on','off'} for state in previous.values()):
            raise ValueError('Wartungsstatus unklar; keine Sicherung gestartet.')
        if pause:
            paused_requested=True
            c.run('stop',*pause)
        for app,state in previous.items():
            if state=='off':
                enabled_by_backup.append(app)
                if c.manage(app,'maintenance','on','--reason','Konsistente Betriebssicherung')!='on':
                    raise RuntimeError('Wartungsmodus nicht bestätigt; keine Sicherung erstellt.')
        manifest={'schema':1,'stack':args.stack,'created_at':datetime.now(UTC).isoformat(),'apps':{app:json.loads(c.manage(app,'backup_manifest')) for app in apps},'files':{}}
        for service,user,db in c.config['databases']:
            path=work/(service+'.dump')
            with path.open('wb') as out:c.run('exec','-T',service,'pg_dump','-U',user,'-d',db,'--format=custom','--no-owner',output=out)
        for volume in c.config['volumes']:
            path=work/(volume+'.tar')
            with path.open('wb') as out:c.run('run','-T','--rm','--no-deps','backup-tools','python','volume_stream.py','pack','/backup/'+volume,output=out)
        for path in sorted(work.iterdir()):manifest['files'][path.name]={'sha256':sha(path),'size':path.stat().st_size}
        (work/'manifest.json').write_text(json.dumps(manifest,sort_keys=True))
        archive=work/'archive.tar'
        with tarfile.open(archive,'w') as tar:
            for name in ['manifest.json',*manifest['files']]:tar.add(work/name,arcname=name,recursive=False)
        name='bm-'+args.stack+'-'+datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')+'.bmbak'
        final=target/name
        # Write and read back on the destination filesystem, but keep the
        # final name out of rotation until authentication and checksums pass.
        with tempfile.TemporaryDirectory(prefix='.bm-archive-',dir=target) as staging:
            partial=Path(staging)/(name+'.partial')
            encrypt(archive,partial,key,{'schema':1,'stack':args.stack,'created_at':manifest['created_at']})
            validate(partial,key,work/'verified')
            digest=sha(partial)
            # All backup runs for this target share the lock above.
            if final.exists() or final.is_symlink():
                raise FileExistsError('Für diesen Sicherungszeitpunkt existiert bereits ein Archiv; es wurde nicht überschrieben.')
            partial.replace(final)
        status={'ok':True,'created_at':manifest['created_at'],'stack':args.stack,'archive':name,'sha256':digest}
    except Exception as exc:
        failure=exc
        status={'ok':False,'created_at':datetime.now(UTC).isoformat(),'stack':args.stack,'error':'Sicherung fehlgeschlagen; lokalen Betriebszustand prüfen.'}
    finally:
        # Try every affected app, but do not start paused workers or proxies
        # while the original maintenance state cannot be restored.
        for app in enabled_by_backup:
            try:
                if c.manage(app,'maintenance','off')!='off':resumed=False
            except Exception:resumed=False
        if resumed:
            try:
                if paused_requested:c.run('start',*pause)
                # A successful start request is not proof that a process stayed up.
                running_after=set(c.run('ps','--status','running','--services').splitlines())
                resumed=set(apps+pause)<=running_after
            except Exception:resumed=False
    if not resumed:
        status.update(ok=False,error='Wiederanlauf nicht bestätigt; Wartungsstatus und Dienste lokal prüfen.')
    write_status(target,status)
    if summary is not None:write_summary(summary,status)
    if not resumed:
        raise RuntimeError(status['error']) from failure
    if failure:
        raise failure
    print(str(final))

def existing_summary(path,stack):
 """Accept only the existing minimal status schema of this same profile."""
 try:
    # Do not follow a symlink or block on an accidental special file.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 except FileNotFoundError:
    return False
 except OSError:
    raise ValueError('Statusziel muss eine eigene reguläre Statusdatei sein.') from None
 try:
    info=os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size>4096:raise ValueError()
    raw=os.read(fd,4097)
    if len(raw)>4096 or len(raw)!=info.st_size:raise ValueError()
    data=json.loads(raw)
    if (not isinstance(data,dict) or set(data)!= {'ok','created_at','stack'}
        or type(data['ok']) is not bool or data['stack']!=stack
        or not isinstance(data['created_at'],str)
        or datetime.fromisoformat(data['created_at']).utcoffset() is None):
        raise ValueError()
 except (OSError,ValueError,TypeError):
    raise ValueError('Vorhandene Datei ist keine gültige Statuszusammenfassung dieses Stacks; anderes Statusziel wählen.') from None
 finally:
    os.close(fd)
 return True

def prepare_summary_path(filename,target,keyfile,stack):
 requested=Path(filename)
 if requested.name in ('','.','..'):raise ValueError('Eigene Statusdatei außerhalb des Sicherungsziels wählen.')
 # Resolve the directory, not an existing file link at the destination.
 path=requested.parent.resolve()/requested.name
 if (path==target or target in path.parents or path in target.parents
     or path==keyfile or path in keyfile.parents
     or (path.exists() and keyfile.exists() and path.samefile(keyfile))):
    raise ValueError('Statusdatei muss von Sicherungsziel und Schlüssel getrennt sein.')
 existing_summary(path,stack)
 try:
    # Check that a private temporary file is possible before any backup operation.
    # An existing directory's permissions are deliberately left as-is.
    path.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    with tempfile.TemporaryFile(dir=path.parent):pass
 except OSError:
    raise ValueError('Statusverzeichnis ist nicht beschreibbar; Sicherung nicht gestartet.') from None
 return path

def write_summary(filename,status):
 path=Path(filename)
 existing_summary(path,status['stack'])
 tmp=None
 try:
    # A unique private file in the same directory prevents overwriting a
    # fixed temporary name. Publish only the already existing minimal schema.
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',prefix='.bm-status-',
                                    dir=path.parent,delete=False) as out:
        tmp=Path(out.name)
        json.dump({k:status[k] for k in ('ok','created_at','stack')},out)
        out.flush()
        os.fchmod(out.fileno(),0o644)
        os.fsync(out.fileno())
    # Recheck the file immediately before publication; a new target is
    # created without clobbering an entry another process may have added.
    if existing_summary(path,status['stack']):
        tmp.replace(path)
    else:
        os.link(tmp,path)
 finally:
    if tmp is not None:tmp.unlink(missing_ok=True)

def write_status(target,status):
 tmp=target/'last-backup.new';tmp.write_text(json.dumps(status));tmp.chmod(0o600);tmp.replace(target/'last-backup.json')

def validate(archive,key,destination):
 destination=Path(destination);destination.mkdir(mode=0o700,parents=True,exist_ok=False);plain=destination/'archive.tar';metadata=decrypt(archive,plain,key)
 with tarfile.open(plain,'r:') as tar:
    members=tar.getmembers()
    if len(members)>20:raise ValueError('Zu viele Sicherungsbestandteile.')
    for member in members:
        name=PurePosixPath(member.name)
        if not member.isfile() or name.is_absolute() or len(name.parts)!=1 or member.size>128*1024**3:raise ValueError('Unzulässiger Sicherungseintrag.')
        path=destination/member.name
        if path.exists():raise ValueError('Doppelter Sicherungseintrag.')
        with path.open('xb') as out:
            stream=tar.extractfile(member)
            while block:=stream.read(1024*1024):out.write(block)
        path.chmod(0o600)
 manifest=json.loads((destination/'manifest.json').read_text())
 if manifest['schema']!=1 or manifest['stack']!=metadata['stack'] or set(manifest['files'])!=set(m.name for m in members)-{'manifest.json'}:raise ValueError('Sicherungsmanifest widersprüchlich.')
 for name,value in manifest['files'].items():
    path=destination/name
    if path.stat().st_size!=value['size'] or sha(path)!=value['sha256']:raise ValueError('Prüfsumme einer Sicherung stimmt nicht.')
 plain.unlink();return manifest

def validate_restore_inventory(manifest, stack):
 config=STACKS[stack]
 expected_files={service+'.dump' for service,_,_ in config['databases']}
 expected_files.update(volume+'.tar' for volume in config['volumes'])
 for key,expected in (('apps',set(config['apps'])),('files',expected_files)):
    actual=manifest.get(key)
    if not isinstance(actual,dict):
        raise ValueError(f'Sicherungsmanifest: ungültiges Inventar für {key}.')
    missing=expected-actual.keys()
    unexpected=actual.keys()-expected
    if missing or unexpected:
        details=[]
        if missing:details.append('fehlt: '+', '.join(sorted(missing)))
        if unexpected:details.append('unerwartete Einträge: '+str(len(unexpected)))
        raise ValueError(f'Sicherungsmanifest passt nicht zum Profil {stack} ({key}; '+'; '.join(details)+').')

def prepare_restore(archive, key, destination, stack):
 # Validate privately on the destination filesystem, without occupying the requested path.
 if destination.exists() or destination.is_symlink():raise ValueError('Prüfziel muss neu und leer sein.')
 destination.parent.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='.bm-restore-',dir=destination.parent) as tmp:
    work=Path(tmp)/'verified'
    manifest=validate(archive,key,work)
    if manifest['stack']!=stack:raise ValueError('Sicherung gehört zum anderen Stack.')
    validate_restore_inventory(manifest,stack)
    try:destination.mkdir(mode=0o700,exist_ok=False)
    except FileExistsError:raise ValueError('Prüfziel muss neu und leer sein.') from None
    # Link only checked 0600 files. The directory handle prevents following a replaced
    # leaf, and link never overwrites an entry even if another tool occupies a name.
    fd=os.open(destination,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for name in ('manifest.json',*manifest['files']):
            os.link(work/name,name,dst_dir_fd=fd)
    finally:os.close(fd)
 return manifest

def require_restore_databases(c):
 running=set(c.run('ps','--status','running','--services').splitlines())
 expected={service for service,_,_ in c.config['databases']}
 if running-expected:raise ValueError('Restore nur auf neuem Ziel mit ausschließlich laufenden Datenbanken.')
 if missing:=expected-running:
    raise ValueError('Fehlende Datenbankdienste: '+', '.join(sorted(missing))+'. Nur die Datenbanken des isolierten Ziels starten.')

def restore(args):
 key=read_key(args.key_file);requested=Path(args.destination)
 destination=requested.parent.resolve()/requested.name
 manifest=prepare_restore(args.archive,key,destination,args.stack)
 if not args.apply:print('Authentifizierte Sicherung vollständig geprüft: '+str(destination));return
 c=Compose(args.stack);require_restore_databases(c)
 # Build missing target images separately: BuildKit progress is not manifest JSON.
 c.run('build',*c.config['apps'],'restore-tools')
 for app,code in manifest['apps'].items():
    current=json.loads(c.run('run','-T','--rm','--no-deps',app,'python','manage.py','backup_manifest'))
    if current!=code:raise ValueError('Code-/Migrationsstand abweichend. Passenden Release bereitstellen.')
 for service,user,db in c.config['databases']:
    count=c.run('exec','-T',service,'psql','-U',user,'-d',db,'-Atc',"SELECT count(*) FROM pg_tables WHERE schemaname='public'")
    if count!='0':raise ValueError('Zieldatenbank nicht leer; kein Überschreiben bestehender Installation.')
 for volume in c.config['volumes']:
    c.run('run','-T','--rm','--no-deps','restore-tools','python','volume_stream.py','check-empty','/backup/'+volume)
 # Recheck after the build and empty-target checks. This is not a host lock.
 require_restore_databases(c)
 try:
  for service,user,db in c.config['databases']:
     phase='Datenbank '+service
     with (destination/(service+'.dump')).open('rb') as inp:c.run('exec','-T',service,'pg_restore','-U',user,'-d',db,'--no-owner','--exit-on-error',input=inp)
  for volume in c.config['volumes']:
     phase='Volume '+volume
     with (destination/(volume+'.tar')).open('rb') as inp:c.run('run','-T','--rm','--no-deps','restore-tools','python','volume_stream.py','restore','/backup/'+volume,input=inp)
 except (OSError, RuntimeError) as exc:
    raise RuntimeError(f'Restore fehlgeschlagen ({phase}). Das Ziel kann teilweise befüllt sein. '
                       'Keine Dienste starten. Restore auf einem neuen, isolierten Ziel wiederholen.') from exc
 # Backup maintenance flags deliberately remain active; never auto-publish after restore.
 print('Restore auf leerem Ziel abgeschlossen. Vor Start Rechte, Journale, Veröffentlichungen und Laufzeitschlüssel prüfen; Wartung bleibt aktiv.')

def main():
 parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='operation',required=True)
 p=sub.add_parser('backup');p.add_argument('--target',required=True);p.add_argument('--status-file',help='Optionale eigene Statuszusammenfassung außerhalb von Sicherungsziel und Schlüssel; nur vorhandene Statusdateien dieses Stacks werden aktualisiert.')
 r=sub.add_parser('restore');r.add_argument('--archive',required=True);r.add_argument('--destination',required=True);r.add_argument('--apply',action='store_true')
 for item in (p,r):item.add_argument('--stack',choices=STACKS,required=True);item.add_argument('--key-file',required=True)
 args=parser.parse_args()
 try:(backup if args.operation=='backup' else restore)(args)
 except Exception as exc:print(str(exc),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
