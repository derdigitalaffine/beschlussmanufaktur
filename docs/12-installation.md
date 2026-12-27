# Installation des Entwicklungsstands

Voraussetzungen: Linux, Docker Engine mit Compose v2, DNS/Hostauflösung für die gewählten Domains, administrativer Hostzugriff und funktionierender SMTP-Versand. Die folgenden Schritte betreffen den Entwicklungsstand, nicht eine bereits abgenommene Produktivinstallation.

## Geführte Erstinstallation (Bash-Setup)

Das Repository bietet für den **Entwicklungsstand** einen interaktiven, wiederholbar prüfbaren Einstieg. Beide Compose-Zonen werden auf **getrennten Linux-Hosts** eingerichtet; der interne Host darf nicht versehentlich das öffentliche Frontend beherbergen. Docker Engine, Docker Compose v2 und Python 3 müssen auf dem Linux-Host bereits installiert sein. Das Skript installiert keine Systempakete, verändert keine Firewall und löscht keine Volumes.

| Auswahl | Was wird eingerichtet? | Wo ausführen? |
| --- | --- | --- |
| `internal` | Nur das Fachsystem einschließlich einmaliger Anlage des ersten Verwaltungskontos | Auf dem internen Host |
| `external` | Geschütztes Mandatsträgerportal und öffentliche Bürgerinformation; kein lokales Einrichtungskonto | Auf einem separaten externen Host |
| `single` | Geplantes Komplettprofil für alle drei Rollen | [Noch nicht verfügbar](#einzelserver-stand-und-abnahme) |

**Nur ein Host vorhanden?** Für ein internes Fachsystem kann `internal` allein eingesetzt werden. Für alle drei Rollen ist das kein Ersatz für das ausstehende Einzelserver-Profil. Beide aktuellen Stacks nicht auf demselben Docker-Host starten.

```bash
# Auf dem internen Host, aus dem Wurzelverzeichnis des Repositorys:
bash setup.sh --stack internal

# Auf einem eigenen externen Host mit eigenem Checkout:
bash setup.sh --stack external

# Vorbereiten/Prüfen ohne Containerstart (gut für erste Konfigurationsprüfung):
bash setup.sh --stack internal --config-only
bash setup.sh --stack internal --check

# Erstes Konto nach abgebrochener Installation nachholen,
# ohne Migrationen, Image-Build oder Worker-Neustart:
bash setup.sh --stack internal --initial-user-only

# Bei Bedarf: --env-file /absoluter/pfad/zur/privaten/datei.env
```

Der Assistent fragt die für den jeweiligen Host nötigen Domains, den SMTP-Transport und optional IMAP, Datenaustausch sowie ein separates verschlüsseltes Backupziel ab. Er erzeugt mit Python kryptografisch zufällige, verschiedene Django-, Datenbank-, TLS-Agent- und Fernet-Schlüssel und legt die lokale `.env` ausschließlich für den Eigentümer lesbar an (`0600`). **Ein bereits vorhandenes `.env` wird nicht überschrieben**. Im internen Dialog wählen Sie den HTTPS-Port für den Browserzugriff; HTTPS kann nicht den bereits für HTTP vorgesehenen Port 80 verwenden. Bei älteren Dateien mit doppeltem `HTTPS_PORT` behalten Sie den gewünschten Eintrag genau einmal und passen `APPLICATION_URL` und `CSRF_TRUSTED_ORIGINS` dazu an. Die vorhandenen Schlüssel bleiben unverändert. Die Zugehörigkeit zur Betriebszone und wesentliche Eingaben werden vor dem Start überprüft. In beiden Split-Profilen müssen `HTTP_PORT` und `HTTPS_PORT` unterschiedliche dezimale Einzelports zwischen 1 und 65535 sein (Standard: 80 und 443). `--check` erkennt ungültige oder kollidierende Werte in der Datei und in wirksamen Shell-Overrides auch ohne Docker. Ob der Host die Ports tatsächlich frei hat, prüft das nicht. `--check` gibt **keine** Geheimnisse aus. Bewahren Sie `.env` und Backup-Schlüssel getrennt, verschlüsselt und zugriffsbeschränkt auf; nie in Git, Screenshots oder Supporttickets posten. Der Assistent deaktiviert bei fehlender SMTP-Konfiguration den realen Deploy, weil ansonsten Anmeldecodes nicht sicher versendet werden können.

Nach `--config-only` zeigt das Skript einen kopierbaren `--check`-Befehl mit derselben Konfigurationsdatei, auch wenn sie in einem anderen Verzeichnis liegt oder ihr Pfad Leerzeichen enthält. Führen Sie den Befehl aus dem Repository aus; er startet keine Container.

**Externe Portal-Hostnamen prüfen:** `PROTECTED_HOST` und `PUBLIC_HOST` müssen zwei verschiedene DNS-Namen sein. Groß- und Kleinschreibung macht DNS-Namen nicht verschieden. `--check` prüft die Datei und gegebenenfalls wirksame Shell-Overrides vor Docker. `--config-only` prüft nur die Datei. Die Prüfung löst die Namen nicht auf und prüft keine Zertifikate.

**Externer HTTPS-Port und Browseradresse sind nicht dasselbe:** Für einen
direkt erreichbaren externen Split-Host verwenden Sie HTTPS-Port **443**.
`HTTPS_PORT` ändert die Portweiterleitung zu Caddy, aber nicht die in der
Anwendung hinterlegte Adresse des geschützten Portals. Ein grüner
`--check` bei z. B. `HTTPS_PORT=8445` bestätigt nur die Konfiguration,
nicht den direkten Zugriff über `https://<geschützter-host>:8445`.
Passkeys erwarten die hinterlegte Adresse einschließlich ihres Ports.
Für den internen Stack setzt der Assistent bei der Ersterstellung hingegen
einen gewählten HTTPS-Port auch in der Browseradresse und beim CSRF-Schutz.
Vorgeschaltete Weiterleitungen und echtes Browser-/TLS-Verhalten sind
gesondert abzunehmen.

**SMTP prüfen:** `--check` prüft den SMTP-Port (1–65535) und die TLS-Schalter mit den tatsächlichen Standardwerten und Shell-Overrides. STARTTLS ist standardmäßig aktiv (`SMTP_STARTTLS=true`, `SMTP_SSL=false`, Port 587). Für direktes TLS, etwa Port 465, setze `SMTP_STARTTLS=false` und `SMTP_SSL=true`. Der Check baut keine SMTP-Verbindung auf und versendet keine E-Mail. Vor einer echten Installation müssen `SMTP_HOST` und `SMTP_FROM` wirksam gesetzt sein. Eine leere Variable in der Shell überschreibt auch einen gefüllten Wert aus der `.env`; vor dem Aufruf aus der Shell entfernen (z. B. `unset SMTP_HOST SMTP_FROM`) oder korrekt setzen. Der Testmodus bleibt auch ohne Mailserver nutzbar.

Nach Bestätigung baut der Assistent zuerst die Images aller aktiven Dienste, einschließlich Caddy mit der Weboberfläche und der Hintergrunddienste. Schlägt dieser Build fehl, startet das Setup keine Datenbank, führt keine Migration aus und legt kein Konto an. Erst nach erfolgreichem Build folgen Datenbankstart und Migration; beim anschließenden Dienststart wird nicht erneut gebaut. **Das erste persönliche Verwaltungskonto und der zugehörige Verwaltungsverbund werden direkt im geführten Setup angelegt (nur im internen Modus).** Hierfür fragt das vorhandene Django-Bootstrap E-Mail-Adresse, Namen des Verwaltungsverbunds, ein selbst gewähltes Passwort und die Passwortbestätigung ab. Die Passworteingabe erfolgt verdeckt am interaktiven Terminal direkt im Docker-Container. Das Setup übergibt **kein** Passwort als Prozessargument, speichert es nicht in `.env` und legt keine Standardzugangsdaten an. Django prüft das Passwort gemäß seinen Passwortvalidierungsregeln und erstellt die Organisationsverwaltungsrolle mit geprüftem Anfangskontext.

Wenn genau dieser Schritt wegen eines Terminal- oder Eingabefehlers unterbrochen wurde, kann er **ohne erneuten Build, erneute Migration oder Neustart** nachgeholt werden. Verwenden Sie dabei dieselbe private Konfigurationsdatei wie bei der ursprünglichen Einrichtung (im Beispiel `env_file`; bei Standardinstallation `.env`):

```bash
env_file="/absoluter/pfad/zur/privaten/datei.env" # tatsächlichen Pfad einsetzen
bash setup.sh --stack internal --env-file "$env_file" --initial-user-only
```

Dazu müssen die interne Datenbank bereits laufen und ihre Migrationen abgeschlossen sein. Der Modus benötigt ein interaktives Terminal und die vorhandene private `.env`. Bei **bereits bestehenden Benutzern** wird aus Sicherheitsgründen **kein** weiteres Konto angelegt. Zusätzliche Benutzer erhalten über **Menschen und Rollen** eine Einladung aus dem authentifizierten, berechtigten Administrationsbereich. `--initial-user-only` ist auf `external` und mit `--config-only`/`--check` gesperrt. Der externe Host erhält **kein** eigenes Bootstrap-Konto. Der Konto-Nachholmodus startet keine Web-, Hintergrund- oder Caddy-Dienste. Wenn nach abgebrochenem Setup bisher nur die interne Datenbank läuft, setzen Sie die Erstinstallation mit `bash setup.sh --stack internal --env-file "$env_file"` und demselben vorher gewählten Pfad fort. Dieser erkennt das vorhandene Konto, legt kein zweites an und startet die übrigen Dienste. Sind Anwendungskontainer bereits vorhanden, verwenden Sie stattdessen die Betriebsdiagnose unten. Vorhandene laufende Fachanwendungen werden nicht als vermeintlich frische Installation neu aufgesetzt. Für bestehende Installationen gilt das gesonderte Update-/Backup-Verfahren.

**Datenaustausch:** Es genügt nicht, auf beiden Hosts unabhängig zufällige Werte zu erzeugen. `EXCHANGE_SOURCE` (UUID), `EXCHANGE_PROTECTED_KEY` und `EXCHANGE_PUBLIC_KEY` müssen zwischen dem internen und dem externen Host übereinstimmen. Konfigurieren Sie zunächst die interne Seite; übertragen Sie UUID und Schlüssel ausschließlich über einen gesicherten Administrationskanal und geben Sie sie beim externen Setup verdeckt ein. Der interne Host benötigt die zwei HTTPS-Portal-Origins; bei lokaler Caddy-CA muss das **öffentliche** Root-PEM sicher auf den internen Host übertragen und für die Transfer-TLS-Prüfung im Dateienvolume bereitgestellt werden. `EXCHANGE_CA_FILE` muss auf den Containerpfad zeigen. **Keine** TLS-Prüfung deaktivieren, kein privates CA-Schlüsselmaterial übermitteln. Vor den ersten echten Transfers müssen Körperschaft, Rollen, Bereitstellungsfreigaben und die erforderliche Rückrichtung im Fachsystem kontrolliert werden. Ohne aktivierten Datenaustausch funktionieren die externen Portale nicht als vollständiges Gremiensystem.

**TLS/DNS:** Die ausgelieferten Caddyfiles verwenden zunächst `tls internal` und stellen die Verbindung über eine lokal betriebene CA aus, **nicht** automatisch über Let's Encrypt. Der Wizard prüft Hostsyntax und gibt (sofern verfügbar) einen DNS-Auflösungs-Hinweis, aber keine verbindliche öffentliche DNS-, Zertifikats- oder Portfreigabe. Das öffentliche CA-Root-Zertifikat kann ein Administrator nach dem Start aus dem Caddy-Volume exportieren; das Skript zeigt dazu einen passenden Befehl. Dieses **öffentliche** Zertifikat muss auf allen zugelassenen Browser-/Mobilgeräten als vertrauenswürdig installiert werden. Private CA-Schlüssel niemals exportieren. Externe Domains benötigen vor realer Nutzung separat geprüfte DNS-/Firewall-Regeln und einen abgesicherten TLS-Modus; ein erfolgreicher Container-Start beweist keine externe HTTPS-Erreichbarkeit.

**Backup:** Optional wird ein absoluter Backup-Zielpfad außerhalb des Repositorys und ein **separater**, privat gespeicherter 256-Bit-Schlüssel vorbereitet. Wenn das Host-Python-Modul `cryptography` vorhanden ist und `.env` den normalen Repo-Pfad nutzt, kann ein Erstbackup mit dem **vorhandenen** `ops/backup.py` ausgelöst werden. Es verwendet den bestehenden authentisierten AES-256-GCM-Betriebsmechanismus; Ziel und Schlüssel sollen sich auf getrennten, gesichert betriebenen Medien befinden. Ein übersprungenes Backup ist **kein** positives Backup- oder Restore-Ergebnis. Die Produktionsvorgaben aus [Betrieb](07-betrieb.md) (Zeitplan, 14/8/12 Aufbewahrung, Benachrichtigungen, getrennter Aufbewahrungsort, vollständiger isolierter Restore mit Event-/Replay-Zuständen) sind damit **nicht** automatisch erfüllt. Backup und Restore nur nach dokumentiertem Betriebsverfahren; nie `docker compose down -v` zur Fehlerbehebung benutzen.

**Abnahmegrenze:** Das Skript ist ein Hilfsmittel für einen konservativen First Install, **keine** unbeaufsichtigte Update-, Restore-, Firewall-, ACME-, Secret-Rotation- oder Produktivfreigabeautomatik. Nach der Installation sind SMTP-Testzustellung, Browser-Login einschließlich E-Mail-Code, realer HTTPS-Zugriff und Clientvertrauen, Rollen-/Datentrennung, Einladungen, Datenaustausch, regelmäßige Sicherung und isolierter Restore sowie die fachlichen und barrierefreien Bedienwege einzeln nachzuweisen. Bei Abbruch bleiben bestehende Volumes erhalten; Ursache beseitigen und den Lauf kontrolliert fortsetzen. Einzelne Fehlversuche werden nicht durch das Löschen von Datenbanken korrigiert. Nach einem Fehler beim Datenbankstart, bei der Migration, beim Dienststart oder bei der Bereitschaftsprüfung zeigt das Setup einen kopierbaren `docker compose … ps --all`-Befehl mit derselben Konfigurationsdatei und derselben Compose-Datei. Der Befehl liest nur den Containerstatus, auch gestoppter Container; das Setup führt ihn nicht aus. Sind Anwendungskontainer vorhanden, zunächst die Betriebsdiagnose verwenden statt die Erstinstallation zu wiederholen.

### Fehlerdiagnose und erneuter Aufruf

Verwenden Sie auf jedem Host **dieselbe Konfigurationsdatei, dasselbe Compose-Projekt und dieselbe Compose-Datei wie beim ursprünglichen Start**. Setzen Sie `env_file` auf den tatsächlich verwendeten Pfad (`.env` bei Standardinstallation). Wenn Sie Docker Compose zuvor mit `--project-name` aufgerufen haben, geben Sie diesen Namen auch bei den **direkten Docker-Compose-Diagnosebefehlen** an. `setup.sh` selbst kennt diese Option nicht. Bei einer abweichenden Projektidentität setzen Sie das Setup erst fort, nachdem die bisherige Compose-Projektauswahl eindeutig geklärt ist; starten Sie nicht versehentlich ein zweites Projekt.

```bash
# Interner Host:
env_file=".env" # bei abweichender Datei den tatsächlichen Pfad einsetzen
bash setup.sh --stack internal --env-file "$env_file" --check
docker compose --env-file "$env_file" -f compose.yaml ps --all
docker compose --env-file "$env_file" -f compose.yaml logs --tail=100 backend

# Separater externer Host, dessen eigene Konfigurationsdatei verwenden:
env_file=".env" # bei abweichender Datei den tatsächlichen Pfad einsetzen
bash setup.sh --stack external --env-file "$env_file" --check
docker compose --env-file "$env_file" -f compose.external.yaml ps --all
```

Fehlgeschlagene Anmeldungen nicht durch Loggen von SMTP-Passwörtern, Einmalcodes oder `.env` untersuchen. Für einen kontrollierten Rückweg vor Änderungen eine bestätigte und isoliert wiederhergestellte Sicherung anfertigen; ein Downgrade eines Containerimages allein setzt migrierte Daten nicht zurück.

## Einzelserver: Stand und Abnahme

Das Komplettprofil auf einem physischen Linux-Host ist entschieden, aber nicht Teil des heutigen Installers ([#109 Umsetzung](https://github.com/derdigitalaffine/beschlussmanufaktur/issues/109), [#110 Gesamtabnahme](https://github.com/derdigitalaffine/beschlussmanufaktur/issues/110)). Drei logisch getrennte Dienste auf einem Host sind keine physische Trennung. Die verbindliche Freigabe und das Wiederherstellungskonzept bleiben in [#48](https://github.com/derdigitalaffine/beschlussmanufaktur/issues/48) offen.

Für den späteren Nachweis einen **wegwerfbaren Linux-Testhost**, fiktive Daten, Testpostfach und eigene Test-Origins verwenden. Kein Produktionssystem, keine dauerhafte Testinstallation und keine vorhandenen Volumes für Experimente verwenden. Pro Lauf Commit, Compose-Version und bereinigte Testergebnisse dokumentieren; keine Zugangsdaten, Einmalcodes oder privaten Schlüssel in Ausgaben aufnehmen.

| Prüfschritt | Erfolgskriterium |
| --- | --- |
| Vorbereitung und Wiederanlauf | Konfiguration im Prüfmodus anlegen und prüfen, ohne Dienste zu starten. Nach Abbruch ist ein kontrollierter Wiederanlauf möglich, ohne Schlüssel zu überschreiben oder ein zweites Konto anzulegen. |
| Rollen und HTTPS | Drei getrennte Origins, Datenbanken, Dateien und Anmeldekontexte; nur der vorgesehene interne Netzzugang darf das Fachsystem erreichen. Vertrauenswürdige HTTPS-Verbindungen und echte Anmeldung mit E-Mail-Code nachweisen. |
| Fachablauf | Fiktive Schulweg-Vorlage intern erstellen, geschützt bereitstellen und nur den ausdrücklich freigegebenen Text öffentlich lesen. Interne Anlagen bleiben nichtöffentlich. Ausstehende Rückgabe erfassen. |
| Wiederherstellung | Isoliert und auf frischem Ziel alle drei Datenbanken, freigegebene und geschützte Dateien, TLS-Zustand und ausstehende Austauschereignisse wiederherstellen und prüfen. Erst danach kontrolliert freigeben. |

Compose-Validierung und Container-Readiness allein bestehen diese Abnahme nicht. Bis sie vorliegt, keine Produktiv- oder Restore-Freigabe behaupten.

### Welche Wiederherstellung ist bereits geprüft?

Die Foundation-CI prüft die vorhandenen Betriebsprofile in **getrennten** Testläufen. Die Ergebnisse sind eine Ausgangsbasis, kein Nachweis für das Einzelserver-Profil.

| CI-Probe | Geprüft | Daraus nicht ableiten |
| --- | --- | --- |
| [Internes Fachsystem](../tests/backup_restore_smoke.sh) | Verschlüsseltes Backup von PostgreSQL und Fachdateien auf leeres Ziel umgezogen. Testkonto und Testdatei sind vorhanden, Wartungsmodus bleibt aktiv. Wiederholter Restore in ein belegtes Ziel wird abgewiesen. | Kein Restore der beiden Portale und kein Browser-Login. |
| [Geschütztes und öffentliches Portal](../tests/backup_external_restore_smoke.sh) | Beide Datenbanken getrennt auf einem frischen Testziel wiederhergestellt. Eine ausstehende Rückgabe bleibt mit Sitzungs- und Protokollstand geschützt; in der öffentlichen Rolle existieren weder Rückgabe noch geschützte Datei. Testmarker in Caddy- und TLS-Speichern kommen zurück. | Marker belegen das Wiederherstellen der Speicher, nicht das Vertrauen eines Browsers in ein Zertifikat. Die Rückgabe wird hier nicht bis zur internen Freigabe und erneuten Veröffentlichung durchgespielt. |

Für [#110](https://github.com/derdigitalaffine/beschlussmanufaktur/issues/110) die **gemeinsame** Probe nachholen: alle drei Rollen aus zusammengehörigen Sicherungen isoliert wiederanlaufen lassen, Erreichbarkeit und Rollen im Browser prüfen und eine vor der Sicherung begonnene Rückgabe nach der Wiederherstellung bis zum genehmigten internen Abschluss nachweisen. Öffentliche Inhalte mit der ausdrücklich freigegebenen Projektion vergleichen. Bis zum Abschluss dieser Prüfungen keine Dienste für Nutzer freigeben. Getrennte Hosts begrenzen den Zugriff auf eine kompromittierte Maschine anders als ein gemeinsamer Host: Ein Ausfall oder administrativer Zugriff auf den Einzelhost betrifft potenziell alle drei Rollen.

## Internes Fachsystem (kein Komplettprofil)

1. Repository klonen und `.env.example` nach `.env` kopieren.
2. `DJANGO_SECRET_KEY` mit mindestens 50 zufälligen Zeichen und `POSTGRES_PASSWORD` setzen. Zum Generieren separat `python -c "import secrets; print(secrets.token_urlsafe(64))"` verwenden. Werte nicht committen.
3. `SITE_ADDRESS`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` und `APPLICATION_URL` passend setzen, beispielsweise `ris.intern.example`, `ris.intern.example`, `https://ris.intern.example` und `https://ris.intern.example`. Bei abweichendem HTTPS-Port den Origin inklusive Port setzen. `APPLICATION_URL` ist die vertrauenswürdige Basis der Einladungslinks und wird niemals aus einem Request-Host übernommen.
4. SMTP-Host, Port, Benutzer, Passwort und den einen Absender einstellen. STARTTLS und implizites SSL nicht gleichzeitig aktivieren. Kein Konsolen-Mailbackend: Anmeldecodes gehören nicht in Containerlogs.
5. Installation prüfen, Image bauen, Datenbank migrieren und erstes Konto interaktiv einrichten:

```sh
docker compose config --quiet
docker compose build
docker compose up -d db
docker compose run --rm backend python manage.py migrate
docker compose run --rm backend python manage.py bootstrap
docker compose up -d
```

Bootstrap fragt E-Mail, Verbundname und Passwort ab. Es erzeugt ausdrücklich eine Organisationsverwaltungsrolle und ist bei vorhandenen Konten gesperrt. Keine voreingestellten Zugangsdaten. Anmeldung erfolgt mit Passwort und anschließendem E-Mail-Code. Domain muss auf den Host zeigen; internes Verwaltungssystem nicht unkontrolliert ins öffentliche Internet exponieren.

Weitere Nutzer werden unter „Menschen und Rollen“ des ausgewählten Organisationskontexts eingeladen. Rollenverwaltung und Einladung sind im aktuellen Stand ausschließlich intern erreichbar. Details: [Konten und Rollen bedienen](13-konten-rollen.md).

## TLS-Vertrauen

Caddy erstellt eine lokale CA. Deren öffentliches Wurzelzertifikat liegt im Caddy-Datenvolume unter `caddy/pki/authorities/local/root.crt`. Über die Hostadministration auslesen und auf den vorgesehenen Endgeräten vertrauenswürdig installieren. Den privaten CA-Schlüssel niemals verteilen. Browserwarnungen nicht als dauerhaften Betriebsweg übergehen. Die spätere Umstellung auf Let's Encrypt im Adminbereich ist noch nicht implementiert.

### HTTPS auf einer Test-VM prüfen

Bei einem TLS-Fehler ohne HTTP-Status zuerst **Name und Port**, danach **Zertifikatsvertrauen und App** prüfen. Die folgenden Beispiele ändern keine Container oder Einstellungen. Führen Sie die Compose-Befehle mit demselben Projekt, derselben Compose-Datei und derselben `.env` wie beim Start aus (bei Bedarf auch mit Ihrem `--project-name`).

```bash
# Auf dem Testserver: Nur veröffentlichte Portbindung und den Hostnamen auslesen.
env_file=".env" # bei abweichender Datei den tatsächlichen Pfad einsetzen
docker compose --env-file "$env_file" -f compose.yaml port caddy 443
docker compose --env-file "$env_file" -f compose.yaml exec -T caddy printenv SITE_ADDRESS
```

Für die externe Installation `compose.external.yaml` verwenden und `PROTECTED_HOST` bzw. `PUBLIC_HOST` einzeln abfragen und prüfen. Ein Mapping wie `0.0.0.0:8444` bedeutet: Von außen lautet der Port `8444`, nicht `443`. Verwenden Sie in der URL den konfigurierten DNS-Namen, **nicht** die VM-IP. Steht dort `localhost`, ist das zunächst eine Adresse für den lokalen Test auf dem Server. Für einen anderen Rechner einen internen DNS-Namen auf die VM zeigen lassen und `SITE_ADDRESS`, `DJANGO_ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` und `APPLICATION_URL` wie oben aufeinander abstimmen. `SITE_ADDRESS` und `DJANGO_ALLOWED_HOSTS` enthalten dabei keinen veröffentlichten Port, die beiden Origins bei abweichendem HTTPS-Port schon. Der Aufruf per IP prüft einen anderen TLS-Namen; auch übersprungene Zertifikatsprüfung würde den falschen Namen beim Verbindungsaufbau nicht korrigieren.

Fordern Sie für den ausgelieferten `tls internal`-Modus nur das **öffentliche** Zertifikat der Caddy-CA über einen vertrauenswürdigen Administrationsweg an (`root.crt`, nie `root.key`). Beispiel für einen Client im zugelassenen Netz, mit ersetztem Hostnamen, Port und Zertifikatspfad:

```bash
host=ris.intern.example
port=8444
ca=./caddy-local-root.crt
curl --silent --show-error --output /dev/null --write-out 'HTTP %{http_code}\n' \
  --connect-timeout 5 --max-time 10 --cacert "$ca" \
  "https://$host:$port/health/ready/"
```

Falls der DNS-Eintrag noch fehlt, lässt sich auf einem Client mit direkter Verbindung für **diesen einen `curl`-Aufruf** die Auflösung mit `--resolve "$host:$port:192.0.2.10"` auf die tatsächliche, erlaubte VM-Adresse lenken. Dabei bleiben der Name in der URL und die Zertifikatsprüfung erhalten. Funktioniert der gezielte Aufruf, der normale Aufruf aber nicht, prüfen Sie DNS, Netzroute oder Proxy des Clients. Für regulären Browserzugriff müssen DNS und Zertifikatsvertrauen auf dem Endgerät korrekt eingerichtet sein.

| Beobachtung | Nächster Schritt |
| --- | --- |
| Kein HTTP-Status, Verbindungsfehler | Veröffentlichte Portbindung, Firewall, DNS und Erreichbarkeit vom Client prüfen. |
| TLS-Handshake bricht ab | URL-Host, Caddy-Site, Port und gegebenenfalls das ausgewählte Zertifikat prüfen. |
| Zertifikat wird nicht vertraut oder der Name passt nicht | Richtige öffentliche CA-Datei verwenden und den angesprochenen DNS-Namen mit dem Zertifikat abgleichen. Zertifikatsprüfung nicht abschalten. |
| `HTTP 502` | Caddy ist erreichbar, der Anwendungsdienst antwortet aber nicht korrekt. Status und Logs des zuständigen Dienstes prüfen. |
| `HTTP 503` auf `/health/ready/` | Anwendungs- und Datenbankstatus prüfen. Kein Grund, die Datenbank zu löschen oder neu anzulegen. |
| `HTTP 200` auf `/health/ready/` | HTTPS und Datenbank-Bereitschaft sind für diesen Aufruf bestätigt; Anmeldung, Mail, Rechte und Datenaustausch separat testen. |

## Externer Server

Separater Host, eigene `.env`, getrennte `PROTECTED_SECRET_KEY`/`PUBLIC_SECRET_KEY` und `PROTECTED_DB_PASSWORD`/`PUBLIC_DB_PASSWORD`, Domains `PROTECTED_HOST` und `PUBLIC_HOST`. Diese Dateien verwenden keine interne Datenbankadresse und öffnen keine Verbindung ins interne Netz.

```sh
docker compose -f compose.external.yaml config --quiet
docker compose -f compose.external.yaml build
docker compose -f compose.external.yaml up -d protected-db public-db
docker compose -f compose.external.yaml run --rm protected python manage.py migrate
docker compose -f compose.external.yaml run --rm public python manage.py migrate
docker compose -f compose.external.yaml up -d
```

Konten und Rechte werden intern verwaltet und geschützt provisioniert. Keinen externen Bootstrap öffnen und keine Passwortkopien improvisieren. Der öffentliche Dienst zeigt ausschließlich ausdrücklich freigegebene Daten. Für Datenaustausch auf beiden Hosts dieselbe Installations-UUID in `EXCHANGE_SOURCE` setzen; für jeden Kanal einen eigenen zufälligen Schlüssel (mindestens 32 Zeichen) erzeugen. Der interne Host erhält beide Schlüssel, der geschützte Dienst nur `EXCHANGE_PROTECTED_KEY`, der öffentliche Dienst nur `EXCHANGE_PUBLIC_KEY`. Interne Origins `EXCHANGE_PROTECTED_URL`/`EXCHANGE_PUBLIC_URL` als feste HTTPS-Origins ohne Pfad konfigurieren.

Bei lokaler externer Caddy-CA deren öffentliches Root-PEM sicher zum internen Host kopieren, im internen Dateivolume beispielsweise unter `/app/data/exchange-ca.pem` ablegen und `EXCHANGE_CA_FILE` entsprechend setzen. Niemals TLS-Prüfung abschalten oder private CA-Schlüssel kopieren. Dieses CA-Zertifikat muss außerdem auf den vorgesehenen Endgeräten vertrauenswürdig installiert sein, damit Offline-Funktionen einen sicheren Browserkontext haben.

Intern „Datenbereitstellung“ je Körperschaft ausdrücklich konfigurieren. Nach Migrationen Worker starten und den ersten Transfer prüfen:

```sh
docker compose run --rm backend python manage.py exchange_worker --snapshot
```

Der regelmäßige Worker überträgt freigegebene Metadaten/Dateien und holt externe Vorschläge und Sitzungsrückgaben ab. Beim Transferfehler wird erneut versucht; nach 24 Stunden ohne frischen geschützten Rechtebestand sind externe Arbeitskontexte gesperrt. Details: docs/14–16. Das externe Netz darf keinen initiierbaren Zugang zum internen Host bekommen; Host-Firewall/VLAN-Regeln sind zusätzlich erforderlich.

Für externe Sitzungsführung intern Einladung ausgeben, führenden Dienst aktivieren und erfolgreiche Bereitstellung prüfen. Extern Schriftführung übernehmen und Besetzung vorbereiten. Nach Abschluss Sitzung/Niederschrift über „Kontrollierte Rückgabe“ einfrieren. Intern das abgeholte Journal prüfen und genehmigen. Erst die folgende Übertragung macht die externe Fassung zur internen Lesekopie. Offline-Arbeit: docs/19.

## Betriebshinweise

Keine Datenbankports sind veröffentlicht. Caddy ist der einzige veröffentlichte Eingang. `/health/live/` prüft Prozessantwort, `/health/ready/` die Datenbankverbindung; Bereitschaft ersetzt keine Prüfung bereits erfolgter Migrationen. Volumes sind persistent. `docker compose down -v` löscht Daten und ist kein normaler Neustartbefehl.

Die Compose-Dienste vertrauen Caddys Forwarded-Clientadresse ausdrücklich, damit Anmelde-/Einladungslimits nicht alle Nutzer hinter dem Proxy gemeinsam treffen. `TRUST_PROXY_HEADERS=true` ist nur bei diesem privaten, ausschließlich über Caddy erreichbaren Backend zulässig; bei direktem Backendzugang deaktivieren. Caddy muss eingehende Forwarded-Header weiterhin aus nicht vertrauenswürdigen Quellen überschreiben.

Backup/Restore und TLS-/Domainverwaltung sind noch nicht automatisiert. Containerimages verwenden zurzeit Major-Tags; geprüfte Digest-Pins folgen im Releaseprozess. Vor öffentlichem Produktiveinsatz müssen die im Anforderungskatalog beschriebenen Kernfunktionen und Abnahmen abgeschlossen sein.


## Aktualisierung dieses Entwicklungsstands

Alle Worker vor Schema-/Vertragsänderungen anhalten. Neue Images auf beiden Hosts bauen, Datenbankbackup anlegen, Migrationen intern sowie geschützt/öffentlich ausführen und erst danach Dienste/Worker wieder starten. Kompatible Codeversionen auf beiden Hosts verwenden; nicht einzelne alte Transferdienste mit einem neuen Vertrag weiterbetreiben. Migration 0022 entfernt ausschließlich hostlokale Stimm-/Befangenheitsnummern aus wartenden Austauschverträgen; Fachwerte und dauerhafte Stimm-IDs bleiben erhalten. Rollback nach Fachänderungen benötigt einen konsistenten Restore, nicht nur ein älteres Image. Automatisierte Update-/Restoreverwaltung folgt später.

Der geschützte Host betreibt einen eigenen Notification-Worker für dort entstehende Prüfhinweise; sein `APPLICATION_URL` ist der geschützte HTTPS-Origin. Öffentliche Dienste besitzen keinen Mailworker. Interne Einladungen für bereitgestellte externe Fachkontexte enthalten den geschützten Arbeitsplatz und werden erst nach bestätigter Übertragung dieses Versandstands versendet. Bis dahin bleibt der Versand ausstehend und wird erneut versucht. Ohne geschützte Bereitstellung wird der konfigurierte interne Arbeitsplatz verwendet. Alle Links stammen aus geprüfter Konfiguration, niemals aus dem Request-Host.
