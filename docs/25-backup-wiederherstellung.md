# Betriebssicherung und Wiederherstellung

Betriebswerkzeuge laufen beim lokalen Betreiber, niemals mit Docker-Socket in einer Fachanwendung. Der Wartungsmodus friert HTTP-Schreibanfragen ein und erhält lesenden Zugriff. Auf PostgreSQL warten exklusiver Wartungswechsel und gemeinsame Schreibsperren auf bereits laufende Transaktionen; danach beginnen keine neuen Änderungen. Antworten enthalten 503/Retry-After, keine scheinbar gespeicherten Änderungen. Offline-Schriftführung bleibt lokal und wird nach Wartung abgeglichen. Lokale administrative Managementbefehle bleiben in der Verantwortung des Betreibers.

`manage.py maintenance on|off|status` ist die kontrollierte lokale Schnittstelle. Fach-/Transfer-/Mailworker müssen während einer konsistenten Sicherung ebenfalls pausieren. `manage.py backup_manifest` liefert die Rolle und Prüfsummen aller Codemigrationen ohne Fachinhalte. Backup enthält Datenbank inklusive offener Journale/Prüfaufträge und Dateien; Laufzeitschlüssel werden getrennt gesichert.

Die folgenden Hostwerkzeuge ergänzen verschlüsselte Sicherung, prüfbaren Restore und tägliche Ausführung. Für zusammenhängende Zwei-Host-Restorepunkte beide Seiten in Wartung nehmen, intern initiierte Übertragung pausieren und erst nach Sicherung beider Seiten in kontrollierter Reihenfolge wieder freigeben. Eine beliebige Mischung unterschiedlicher Sicherungszeiten ist kein konsistenter Gesamtstand.

## Verschlüsselte Hostwerkzeuge

`ops/backup.py` wird lokal durch den Betreiber ausgeführt. Benötigt Python/cryptography und Docker-Compose-Rechte auf dem Host; niemals den Docker-Socket in ein Web-/Worker-Container einbinden. 256-Bit-Sicherungsschlüssel separat als private Datei (0600) sichern, beispielsweise `openssl rand -base64 32`. Der Schlüsselpfad darf nicht im Sicherungsziel liegen. Das Ziel muss außerhalb des Repositorys liegen und auf getrenntem Datenträger beziehungsweise sicherem externem Speicher eingebunden sein.

```
python ops/backup.py backup --stack internal --target /mnt/ris-backups --key-file /etc/beschlussmanufaktur/backup.key
python ops/backup.py backup --stack external --target /mnt/ris-backups --key-file /etc/beschlussmanufaktur/backup.key
```

Der Befehl pausiert nur zuvor laufende Fach-/Mail-/Transfer-/TLS-Dienste, friert Fachschreibanfragen ein und sichert PostgreSQL-Custom-Dumps sowie Datei-, Caddy- und TLS-Agentenvolume. Journale, offene Rückgaben, persönliche Notizen, Rechte, OTP-/Passkey-Daten und ausstehende Mailaufträge sind in der jeweiligen Datenbank enthalten. TLS-Proxies werden während dieser konsistenten Sicherung kurz pausiert. Temporäre Klartextbestandteile liegen ausschließlich in einem privaten lokalen Arbeitsverzeichnis und werden anschließend entfernt; das getrennte Ziel erhält ausschließlich authentifiziert verschlüsselte AES-256-GCM-Archive und neutrale Statusmetadaten. Das verschlüsselte Archiv wird auf dem Sicherungsdatenträger zunächst in einem privaten Zwischenverzeichnis gelesen, entschlüsselt und gegen sämtliche Manifestprüfsummen geprüft. Erst danach erhält es den endgültigen Dateinamen mit der Endung `.bmbak`. Scheitert diese Prüfung, wird die Zwischenkopie entfernt; ein bereits vorhandenes Archiv für denselben Zeitpunkt bleibt unverändert. Keine automatische Löschung alter Sicherungen ohne festgelegte Aufbewahrung.

Vor der Sicherung muss jede Anwendung eindeutig melden, ob sie bereits in Wartung ist. Ein unbekannter Zustand führt ohne Änderungen zum Abbruch; bereits eingerichtete Wartung einschließlich ihres Grundes bleibt erhalten. Bei neu eingeschalteter Wartung wird vor einem Dump die Antwort auf den Zustandswechsel geprüft.

Der Sicherungslauf meldet Erfolg erst, wenn der vorherige Wartungszustand wiederhergestellt ist und Docker Compose alle Fach-/Portaldienste sowie die zuvor pausierten Dienste wieder als laufend meldet. Das ist eine Zustandsprüfung zum Ende des Laufs, kein Ersatz für einen Funktions- oder TLS-Test. Scheitert die Wiederherstellung des Wartungszustands, werden die anderen betroffenen Anwendungen geprüft, pausierte Worker und Proxies aber nicht automatisch gestartet. Bei einem Wiederanlauffehler bleibt ein bereits geprüftes Archiv erhalten (Dateiname und Prüfsumme im privaten Status); der Lauf endet mit Fehler. Vor manueller Freigabe den tatsächlichen Wartungszustand und alle betroffenen Dienste kontrollieren.

Laufzeitgeheimnisse aus `.env`, Datenverschlüsselungs-/Sicherungsschlüssel und CA-Vertrauen separat sichern. Eine gültige verschlüsselte Sicherung ohne passenden Schlüssel ist nicht wiederherstellbar. Bei Prozess-/Hostabbruch Wartungsstatus und pausierte Dienste bewusst prüfen; nichts wird durch einen unkontrollierten Neustart scheinbar freigegeben.

## Täglich und vor Updates

Die Vorlagen `ops/beschlussmanufaktur-backup@.service`/`.timer` nach `/etc/systemd/system/` installieren. Arbeitsverzeichnis `/srv/beschlussmanufaktur` und Pythonumgebung anpassen; `/etc/beschlussmanufaktur/backup-internal.env` beziehungsweise `backup-external.env` enthält `BACKUP_TARGET` und `BACKUP_KEY_FILE`.

**Vor der ersten Timer-Aktivierung:** Den in `ExecStart` hinterlegten Python-Interpreter mit dem Dienstkonto und im vorgesehenen Arbeitsverzeichnis prüfen. Bei unveränderter Vorlage ist das dort `/usr/bin/python3 ops/backup.py backup --help`. Bei angepasster Installation den tatsächlich konfigurierten Interpreter verwenden. Der Aufruf lädt die Python-Abhängigkeiten, liest aber keinen Sicherungsschlüssel, startet keinen Dienst und erzeugt kein Archiv. Scheitert er, den Timer noch nicht aktivieren. Ein erfolgreicher Hilfeaufruf ersetzt keinen belegten Lauf des geplanten Dienstes.

Erst danach den passenden Timer bewusst mit `systemctl enable --now beschlussmanufaktur-backup@internal.timer` beziehungsweise `external.timer` aktivieren. Standard 02:30 mit kleiner Zufallsverschiebung. Vor jeder Migration eine Sicherung ausführen und den erfolgreichen Lauf belegen; bei fehlgeschlagener Sicherung nicht aktualisieren.

### Den letzten Lauf und die letzte gute Sicherung getrennt prüfen

Der Timer zeigt den Zeitplan, nicht das Ergebnis der Sicherung. Prüfe für jede installierte Profilinstanz den Dienst und sein Journal. Die folgenden Befehle lesen nur, sie starten oder aktivieren nichts. Für eine separate externe Installation `internal` durch `external` ersetzen.

```bash
systemctl list-timers --all beschlussmanufaktur-backup@internal.timer
systemctl show beschlussmanufaktur-backup@internal.service \
  --property=Result --property=ExecMainCode --property=ExecMainStatus
journalctl -u beschlussmanufaktur-backup@internal.service -n 40 --no-pager
```

- **Letzter Versuch:** Ergebnis und Uhrzeit des erwarteten Laufs im Dienstjournal prüfen. Ein abgeschlossener `oneshot`-Dienst muss nicht dauerhaft aktiv sein. Fehlender oder nicht zuordenbarer Journaleintrag ist kein Erfolgsnachweis.
- **Letzter gültiger Sicherungspunkt:** Zeitstempel im privaten `last-backup.json`, Archivdatei und Prüfsumme getrennt prüfen. Ein früher Fehler, etwa eine fehlende Schlüsseldatei oder ein nicht laufendes Backend, kann die Statusdatei der letzten erfolgreichen Sicherung unverändert lassen. Ein altes `ok: true` bestätigt dann nur den früheren Lauf, nicht diesen Versuch.
  Für `internal` und `external` getrennte Zielverzeichnisse verwenden. `last-backup.json` gehört zum Zielordner und enthält bei einem gemeinsam genutzten Ziel nur den zuletzt dort geschriebenen Status. Vor dem Restore daher `stack`, Profilpräfix im Archivnamen und Prüfsumme gemeinsam abgleichen.
- **Entscheidung vor Updates:** Bei einem fehlgeschlagenen oder nicht nachgewiesenen aktuellen Lauf nicht aktualisieren. Ursache beheben, Sicherung erneut bewusst ausführen und die Wiederherstellbarkeit des gewählten Archivs unabhängig prüfen. Alte geprüfte Archive dabei behalten.

## Restore und Rückweg

```
python ops/backup.py restore --stack internal --archive /mnt/ris-backups/DATEI.bmbak --destination /srv/private-restore-check --key-file /etc/beschlussmanufaktur/backup.key
```

Die Vorprüfung prüft die authentifizierte Entschlüsselung, Rollen-/Manifestkonsistenz, Prüfsummen und das vollständige Inventar des gewählten Profils. Auch ein korrekt verschlüsseltes Teilarchiv wird abgelehnt, wenn etwa ein Datenbankdump, ein Datei-, Caddy- oder TLS-Volume oder ein erwarteter Rolleneintrag fehlt. Unerwartete Einträge werden ebenfalls abgelehnt. Die Vorprüfung ändert keine Installation und ersetzt keinen Test-Restore. Das Prüfziel muss neu sein und in einem lokal kontrollierten, ausreichend großen Verzeichnis liegen. Ein falscher Schlüssel, ein falsches Profil oder ein ungültiges Archiv hinterlässt dort kein Prüfziel; nach Korrektur kann derselbe Pfad erneut angegeben werden. Vorhandene Ziele werden nicht überschrieben. Entschlüsseltes Prüfziel ist vertraulich und muss nach Abschluss kontrolliert entfernt werden. Fremde Pfade, Links, doppelte Einträge und manipulierte Archive werden abgewiesen.

**Für die tatsächliche Wiederherstellung ein zweites, noch nicht vorhandenes Prüfverzeichnis angeben.** Ein erfolgreicher Prüflauf hat `/srv/private-restore-check` bereits angelegt. Derselbe Pfad mit `--apply` wird deshalb vor jeder Compose-Aktion abgewiesen. Das erste Prüfverzeichnis muss für die Wiederherstellung nicht gelöscht werden. Auf dem isolierten Ziel mit ausschließlich laufenden Profil-Datenbanken zum Beispiel:

```
python ops/backup.py restore --stack internal --archive /mnt/ris-backups/DATEI.bmbak --destination /srv/private-restore-apply --key-file /etc/beschlussmanufaktur/backup.key --apply
```

Der Befehl überprüft das verschlüsselte Archiv nochmals und verwendet nicht die entpackten Dateien des ersten Prüflaufs. Beide Prüfverzeichnisse enthalten vertraulichen Klartext. Ausreichend Platz für beide Prüfverzeichnisse und die temporäre Entschlüsselung einplanen; nach Abschluss kontrolliert entfernen.

`--apply` ist der bewusste lokale Wiederherstellungsbefehl: nur passende Codemigrationen, alle und ausschließlich die zum Profil gehörenden laufenden Ziel-Datenbanken, leere Datenbanken und leere Dateivolumes. Die Dienstliste wird vor dem Image-Build und erneut unmittelbar vor dem ersten Schreibzugriff geprüft. Der Befehl startet keine fehlenden Dienste; keine parallelen Compose-Aktionen am isolierten Ziel ausführen. Kein Überschreiben bestehender Installationen. Restorepunkte deshalb auf einem neuen, isolierten Ziel wiederherstellen; bei Teilfehler das neue Ziel vollständig verwerfen und erneut beginnen. Meldet der Befehl eine fehlgeschlagene Datenbank oder ein fehlgeschlagenes Volume in der Schreibphase, kann auch der zuletzt gemeldete Schritt das Ziel bereits verändert haben. Auf diesem Ziel keine Dienste starten und den Restore nicht dort fortsetzen. Wartungsflags bleiben nach Restore gesetzt. Fachrechte, Veröffentlichungswiderrufe, aktuelle Mandatsenden, ausstehende Rückgaben und Schlüssel prüfen, bevor Dienste freigegeben werden. Veraltete veröffentlichte Daten dürfen durch einen Restore nicht ungeprüft wieder öffentlich erscheinen.

Update-Rückweg: passenden vorigen Code/Image-Stand und dessen vollständige Sicherung auf einem neuen isolierten Ziel herstellen, prüfen und kontrolliert umschalten. Datenbankmigrationen nicht blind rückwärts ausführen. Die praktische Wiederherstellung beider produktiven Hosts, Schlüsselverlustfälle und Betriebszuständigkeiten gehören vor Freigabe zur Abnahme in Etappe 11.

## Automatisierte Restore-Nachweise

Die Foundation-CI prüft die interne Rolle sowie die externe Installation mit den getrennten Rollen `protected` und `public` auf leeren, eindeutigen Docker-Testzielen. Der externe Test nutzt erfundene Datensätze, prüft die Rollentrennung der Datenbanken, den weiterhin aktiven Wartungsmodus auf dem Ziel sowie Beispielinhalte im geschützten Datei-, Caddy- und TLS-Volume. Eine über den Fachablauf vorbereitete Sitzungsrückgabe muss im geschützten Ziel unbearbeitet samt Basisfassung, Prüfsumme, Akteur und Protokollinhalt erhalten bleiben und im öffentlichen Ziel fehlen. Der Test sendet oder übernimmt diese Rückgabe nicht. Ein erneuter Restore in die bereits befüllten Datenbanken muss scheitern. Die Volume-Beispiele belegen den Datentransport, nicht die Einsatzfähigkeit echter Zertifikate oder einen vollständigen TLS-/Exchange-Wiederanlauf. Die Tests veröffentlichen keine Ports und nutzen keine Produktivdaten. Das Einzelserverprofil (#109/#110) und die praktische, zusammenhängende Wiederanlaufabnahme bleiben davon unabhängig offen.
