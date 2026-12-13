# Balter EVO Server

Steuert eine Balter-EVO-Türsprechanlage (Qualvision/XM-Sofia-OEM, UMSP-P2P auf
Port 5801) aus einem Python-Prozess, nur mit der Standardbibliothek:

* weckt den On-Demand-Sensor, damit der RTSP-Stream ein echtes Live-Bild liefert
* RTSP-Proxy auf `:8554`, der die Kamera nur weckt, solange jemand zuschaut
* HTTPS-API auf `:8443` (Token-Auth) für Türöffner, Wake, Status und Standbild
* Gegensprechen über WebSocket mit mitgelieferter Intercom-Seite
* Klingel-Erkennung mit Event-Stream und Webhook

Läuft auf Windows und Linux.

Getestet mit der Balter-EVO-Türstation-Firmware **V500R001B003**.

## Einschränkungen

Der Sensor der Station hat einen festen Duty-Cycle (etwa 60 bis 90 s an, dann
kurz aus, geräteweit, nicht pro Verbindung). Daraus folgen etwa 75 bis 80 %
Live-Bild mit kurzen Schwarzphasen von 3 bis 5 s. Dieselbe Grenze hat die
Hersteller-App. Lückenloses Dauerbild geht nur über die Hardware (UART-Root,
Duty-Cycle in der Firmware aus).

Sprechen (Mikro → Station) funktioniert. Hören (Station → Browser) nur während
eines aktiven Türrufs.

_Im Leerlauf ist das Mikrofon der Station aus._

## Setup

Voraussetzung: Python 3 und `openssl` (einmalig für das self-signed Zertifikat).

```
cp evo.env.example evo.env      # IP und PIN eintragen
```

`evo.env` (gitignored):

```
EVO_HOST=192.168.1.10
EVO_PIN=1234
```

Der Server liest `evo.env` beim Start selbst ein, auch ohne Startskript (z.B.
als Dienst mit `PYTHONPATH=src python3 -m evo`). Bereits gesetzte
Umgebungsvariablen haben Vorrang. Kommentare hinter einem Wert
(`EVO_GRACE=8   # Nachlauf`) sind erlaubt.

### Konfiguration

| Variable | Default | Bedeutung |
|---|---|---|
| `EVO_HOST` | `192.168.1.10` | IP der Türstation |
| `EVO_PIN` | | PIN der Station |
| `EVO_MODE` | `ondemand` | `ondemand` oder `always` |
| `EVO_BIND` | `0.0.0.0` | Lausch-IP; `127.0.0.1` = nur lokal; mehrere per Komma, z.B. `192.168.178.203,172.18.0.1` |
| `EVO_TOKEN` | | API-Token; leer: wird erzeugt und in `secrets/evo_token.txt` gespeichert |
| `EVO_HTTPS_PORT` | `8443` | Port der HTTPS-API |
| `EVO_RTSP_PORT` | `8554` | Port des RTSP-Proxys |
| `EVO_MEDIA_PORT` | `0` | Port für Klingelton per HTTP (Cast, Nest Hub); `0` = aus |
| `EVO_GONG_REPEAT` | `3` | Anzahl Ding-Dong im eingebauten Gong (1 bis 10) |
| `EVO_DOOR_FIELD` | `1` | Tür-Index, `1` = Türöffner 2, `0` = Türöffner 1 |
| `EVO_DOOR_WAKE_SETTLE` | `1.2` | Wartezeit in s nach dem Wecken, bevor das Relais schaltet |
| `EVO_GRACE` | `8` | Nachlauf in s, bis der Sensor nach dem letzten Client freigegeben wird |
| `EVO_RTSP_IDLE` | `20` | s ohne Datenfluss zum RTSP-Client, danach Zwangstrennung; `0` = aus |
| `EVO_TALK_MAX` | `300` | Maximaldauer einer Gegensprech-Session in s; `0` = unbegrenzt |
| `EVO_RING` | `1` | Klingel-Erkennung; `0` = aus |
| `EVO_RING_DEDUP` | `8` | Fenster in s, in dem Folge-Events zu einer Meldung zusammengefasst werden |
| `EVO_RING_HOLD` | `0` | Klingel-Vorrang: Sperrzeit in s nach einem Klingeln während einer aktiven Session; `0` = aus |
| `EVO_RING_WEBHOOK` | | URL, die bei jedem Klingeln ein POST bekommt |
| `EVO_FFMPEG` | `ffmpeg` | Pfad zu ffmpeg für das Standbild |
| `EVO_SNAP_FPS` | `1` | Bilder pro Sekunde des Standbild-Mitschnitts |
| `EVO_SNAP_MIN_BYTES` | `8000` | kleinere Bilder (Sensor aus) werden verworfen; `0` = aus |
| `EVO_SNAP_KEYONLY` | `0` | `1` = ffmpeg dekodiert nur Keyframes |
| `EVO_SNAP_PERSIST` | `1` | letztes Standbild in `cache/snapshot.jpg` sichern; `0` = aus |
| `EVO_LOG_MAX_KB` | `1024` | Logdatei ab dieser Größe rotieren; `0` = nie |
| `EVO_LOG_KEEP` | `3` | Anzahl aufbewahrter alter Logdateien |
| `EVO_CERT`, `EVO_KEY` | `secrets/cert.pem`, `secrets/key.pem` | eigenes TLS-Zertifikat |

Der Türöffner wirkt nur bei wachem Sensor. Schläft er, weckt der Server ihn
kurz, löst aus und gibt ihn sofort wieder frei.

## Starten

Windows: `start_evo.cmd` (Menü) oder `start_evo_ondemand.cmd` / `start_evo_always.cmd`.

Linux:

```
./start_evo.sh            # ondemand
./start_evo.sh always
```

systemd:

```ini
[Unit]
Description=Balter EVO
Wants=network-online.target
After=network-online.target

[Service]
WorkingDirectory=/opt/balter-evo
ExecStart=/opt/balter-evo/start_evo.sh ondemand
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Fehlt eine Adresse aus `EVO_BIND` beim Start noch (LAN, VPN oder Docker-Bridge
kommen beim Booten oft später hoch), steht im Log `wartet, Adresse noch nicht
vorhanden`. Der Server versucht es alle 2 s erneut und lauscht, sobald sie da ist.

`ondemand` gibt die Station frei, sobald niemand mehr zuschaut, sodass die
Hersteller-App zugreifen kann. `always` hält sie dauerhaft wach und blockiert
die App.

## API

Token bei jedem Aufruf per `?token=…`, `Authorization: Bearer …` oder
`X-Auth-Token`. Es steht in `secrets/evo_token.txt` (beim ersten Start erzeugt). TLS ist
self-signed, Clients also ohne Zertifikatsprüfung (`curl -k`, `verify_ssl: false`).

| Methode / Pfad | Body | Funktion |
|---|---|---|
| `GET /` | | Intercom-Seite (Tür und Push-to-Talk) |
| `GET /api/status` | | Modus, Wake-Status mit Grund, RTSP-Verbindungen, Klingel-Vorrang, letztes Klingeln, Alter des Standbilds |
| `GET /api/events` | SSE | Event-Stream, sendet `ring` beim Klingeln |
| `GET /api/snapshot.jpg` | | JPEG-Standbild (braucht ffmpeg auf dem Server) |
| `POST /api/door/open` | `{"door":2}` | Türöffner 2 auslösen (weckt bei Bedarf kurz) |
| `POST /api/wake` | `{"seconds":60}` | Kamera N Sekunden wach halten (0 bis 3600) |
| `GET /ws/talk` | WebSocket | Gegensprechen (a-law) |

`/api/door/open` nimmt alternativ `{"field":N}` (Tür-Index wie `EVO_DOOR_FIELD`)
und antwortet bei einem ungültigen Index mit `400`. Gleichzeitige Türbefehle
werden nacheinander ausgeführt. Bodies über 64 KB lehnt die API mit `413` ab.

RTSP für Player und Home Assistant.
**TCP erzwingen** (VLC: `--rtsp-tcp`):

```
rtsp://admin:<PIN>@<server-ip>:8554/mode=real&idc=1&ids=1
```

Der Proxy weckt den Sensor erst, wenn der Client `PLAY` sendet. Ein bloßer
Verbindungsaufbau, `OPTIONS` oder `DESCRIBE` (Prüfungen, abgebrochene Versuche)
wecken nicht.

`/api/status` zeigt, wer das Gerät gerade wach hält:

```json
{
  "woke": true,
  "wake_reason": "rtsp=1",
  "rtsp_clients": 1,
  "rtsp": [{"peer": "172.18.0.2", "seconds": 42, "playing": true}],
  "ring_hold": 0
}
```

`wake_reason` nennt den Grund (`rtsp=N`, `talk=N`, `wake Ns` über `/api/wake`,
`nachlauf` für `EVO_GRACE`, `always`). `rtsp` listet alle offenen Verbindungen
mit IP und Dauer, `playing` ist `true` ab `PLAY`. `rtsp_clients` zählt nur
Verbindungen mit `PLAY`. Dieselben Angaben stehen im Log, z.B.
`Sensor geweckt (ondemand: rtsp=1)` und `RTSP-Client getrennt: 172.18.0.2 (3s, ohne PLAY)`.

Beispiele:

```
TOKEN=$(cat secrets/evo_token.txt)
curl -sk "https://<server-ip>:8443/api/status?token=$TOKEN"
curl -sk -X POST "https://<server-ip>:8443/api/door/open?token=$TOKEN" -d '{"door":2}'
```

## Home Assistant

Kamera über den RTSP-Proxy. Die "Generische Kamera" wird in aktuellen HA-Versionen
über die UI eingerichtet (nicht mehr per YAML):

Einstellungen → Geräte & Dienste → Integration hinzufügen → "Generische Kamera":

```
Stream-Quell-URL:  rtsp://admin:<PIN>@<server-ip>:8554/mode=real&idc=1&ids=1
Standbild-URL:     https://<server-ip>:8443/api/snapshot.jpg?token=<TOKEN>
RTSP-Transport:    tcp
SSL prüfen:        aus
```

> Die Standbild-URL ist wichtig: ohne sie scheitert die Vorschau des HA-Dialogs
> am Keyframe-Timeout ("Zeitüberschreitung"). Der Endpunkt antwortet immer sofort
> und weckt das Gerät **nie** selbst: das Standbild wird **passiv** mitgeschnitten,
> solange ohnehin ein RTSP-Client streamt (Gerät dann wach), und das zuletzt
> gesehene Bild bleibt gespeichert. So bleibt der Klingelruf frei und der Sensor
> schläft, bis wirklich jemand zuschaut. Braucht `ffmpeg` auf dem Server.
> Bricht ffmpeg während eines Streams ab, startet der Server es neu.
>
> Das letzte Bild landet zusätzlich in `cache/snapshot.jpg` (höchstens einmal pro
> Minute und am Stream-Ende geschrieben) und steht damit auch nach einem Neustart
> bereit. Nur wenn es noch nie ein Bild gab, liefert der Endpunkt `503`. Die
> Antwort trägt `Last-Modified` und `X-Snapshot-Age` (Alter in Sekunden), so ist
> erkennbar, wie aktuell das Bild ist.
>
> Frames bei ausgeschaltetem Sensor (schwarz/dunkel) sind sehr klein (etwa 5 KB),
> echte Live-Bilder deutlich größer. `EVO_SNAP_MIN_BYTES` verwirft alles darunter,
> sodass nie ein Sensor-aus-Bild gespeichert wird. Liefert die Live-Ansicht ein
> echtes Bild, der Snapshot aber `503`, den Wert senken; `0` schaltet den Filter ab.
>
> Auf schwacher Hardware (Raspberry Pi, NAS) senkt `EVO_SNAP_KEYONLY=1` die
> CPU-Last deutlich. ffmpeg dekodiert dann nur Keyframes, das Standbild wird
> entsprechend seltener aktualisiert.

> Läuft HA im Docker-Container auf demselben Rechner wie der Server, erreicht der
> HA-Core-Container die wg/LAN-IP des Hosts oft nicht. Dann den Server zusätzlich
> auf die Docker-Gateway-IP binden (`EVO_BIND=<lan-ip>,<docker-gw>`) und in den
> HA-URLs die Gateway-IP verwenden. Gateway ermitteln:
> `docker exec <ha-container> ip route | grep default` (z.B. `172.18.0.1`).

### Gerät nur bei aktivem Ansehen wach halten

Das Gerät kann jeweils nur **einen** Client bedienen: solange HA den RTSP-Stream
offen hält, ist das Gerät belegt und **der Klingelruf im Haus geht nicht**. Damit
der Stream nur beim aktiven Ansehen läuft:

* Im Dashboard eine **Bild-Entität**-Karte (Picture Entity/Glance) mit
  `camera_view: auto` nutzen (Default), **nicht** `live`. So zeigt die Karte das
  Standbild (`/api/snapshot.jpg`, weckt nicht) und streamt erst beim Anklicken.
* In den Einstellungen der Kamera-Entität **"Stream vorladen" ausschalten**. Sonst
  hält HA die RTSP-Verbindung dauerhaft offen.
* **WebRTC über go2rtc** nutzen (ab HA 2024.11 enthalten, über `default_config:`
  oder die go2rtc-Integration). go2rtc trennt die Quelle, sobald niemand mehr
  zuschaut. Beim HLS-Fallback hält HA die Verbindung nach dem Schließen noch 30 s
  offen, verbindet sie bei einem Abbruch nach 10, 20, 30 s neu und hält das Gerät
  so länger wach.
* Prüfen, dass im Leerlauf nichts streamt:
  `curl -sk "https://<server-ip>:8443/api/status?token=<TOKEN>"` liefert
  `rtsp_clients: 0` und `rtsp: []`, wenn niemand zusieht. Steht dort eine
  Verbindung, zeigt `peer`, wer sie hält.
* `EVO_GRACE` klein halten (z.B. `2`), dann gibt der Server das Gerät nach dem
  letzten Client schneller frei.

Zusätzlich trennt der Server eine RTSP-Verbindung zwangsweise, wenn
`EVO_RTSP_IDLE` Sekunden lang keine Daten beim Client ankommen. Das gilt für eine
schweigende Kamera ebenso wie für einen Client, der nichts mehr abnimmt (Tablet im
Standby, WLAN weg). Tote oder pausierte Verbindungen können das Gerät so nicht
blockieren. Nach dem letzten Client wird der Sensor nach `EVO_GRACE` Sekunden
freigegeben, ohne das Ende der laufenden Wake-Session abzuwarten.

```yaml
# Dashboard-Karte: zeigt Standbild, live nur bei Klick
type: picture-entity
entity: camera.tuerstation
camera_view: auto
```

```yaml
rest_command:
  evo_door:
    url: "https://<server-ip>:8443/api/door/open?token=<TOKEN>"
    method: POST
    payload: '{"door":2}'
    content_type: "application/json"
    verify_ssl: false

template:
  - button:
      - name: "Tür öffnen"
        unique_id: evo_tuer_oeffnen
        press:
          - service: rest_command.evo_door
```

Die Entität heißt dann `button.tur_offnen`.

Intercom als Dashboard-Karte:

```yaml
type: iframe
url: "https://<server-ip>:8443/?token=<TOKEN>"
aspect_ratio: 60%
```

### Gegensprechen

Die Intercom-Seite meldet "live" erst, wenn die Station bereit ist; vorher
aufgenommenes Audio wird verworfen statt verzögert nachgeschoben. Eine Session
endet beim Loslassen der Taste, wenn die Seite in den Hintergrund geht, nach
15 s ohne Audiodaten oder spätestens nach `EVO_TALK_MAX` Sekunden. So bleibt das
Gerät auch bei einem hängenden Browser nicht dauerhaft belegt.

### Klingel-Erkennung

Im Leerlauf hält der Server dafür eine schlanke Steuer-Session (Login und Config,
**kein** Realplay, weckt den Sensor nicht, blockiert den Klingelruf nicht). Sieht
gerade jemand die Kamera an, wertet stattdessen die ohnehin laufende Wake-Session
das Event aus. So belegt immer nur **eine** Session das Gerät (sonst weckt der
Sensor nicht), und das Klingeln wird trotzdem erkannt (wie die Hersteller-App).
Die Steuer-Session wird geschlossen, bevor eine Wake-Session, ein Türbefehl oder
eine Gegensprech-Session das Gerät öffnet.
Beim Klingeln sendet das Gerät ein Event (`0505`), das der Server auswertet.
Abschalten mit `EVO_RING=0`.

Ein Klingeln löst am Gerät mehrere `0505` aus (z.B. `type=7` und kurz darauf
`type=18`). Der Server lauscht auf alle, fasst sie aber per `EVO_RING_DEDUP`
(Default 8 s) zu **einer** Meldung zusammen. Ein echtes zweites Klingeln später
zählt wieder.

**Klingel-Vorrang.** Ist beim Klingeln gerade eine Wake-Session oder ein Stream
aktiv, ist das Gerät belegt und der Ruf kommt im Haus nicht an. Mit
`EVO_RING_HOLD=<Sekunden>` (z.B. `60`) gibt der Server das Gerät dann sofort frei:
er schließt die Wake-Session, trennt alle RTSP-Verbindungen und weckt für die
angegebene Zeit nicht mehr. Neue RTSP-Verbindungen werden in dieser Zeit
abgewiesen, ein `/api/wake` greift erst nach Ablauf. Gegensprechen und
Türöffner bleiben möglich, weil sie bewusst ausgelöst werden. Klingel-Erkennung,
Event-Stream und Webhook laufen weiter, das Standbild liefert das zuletzt
gesehene Bild. Nach Ablauf weckt erst ein neuer Client das Gerät wieder.
`/api/status` zeigt die Restzeit in `ring_hold`. Klingelt es ohne aktive Session,
ändert sich nichts.

Ob die Station den Ruf nach der Freigabe noch ins Haus durchstellt, hängt von der
Firmware ab und sollte einmal getestet werden.

**Push per Webhook.** In HA eine Automatisierung mit Trigger
"Webhook" anlegen (ID z.B. `evo_ring`), dann am Server setzen:
`EVO_RING_WEBHOOK=http://<ha-erreichbar>:8123/api/webhook/evo_ring`. Bei jedem
Klingeln kommt ein POST `{"event":"ring","id":...,"type":...,"ts":...}`.

Ist HA kurz nicht erreichbar oder antwortet mit einem Serverfehler (`5xx`),
versucht der Server es nach 2 s und nach weiteren 5 s erneut. Bei `4xx` (falsche
Webhook-ID, WAF-Block) gibt es keinen weiteren Versuch.

Verlangt die HA-Instanz **mTLS Client-Auth** (z.B. hinter Cloudflare, sonst
WAF-Block), Client-Zertifikat mitgeben:

```ini
EVO_RING_WEBHOOK=https://ha.example.com/api/webhook/evo_ring
EVO_RING_WEBHOOK_CERT=/opt/balter-evo/secrets/client.pem
EVO_RING_WEBHOOK_KEY=/opt/balter-evo/secrets/client.key
# EVO_RING_WEBHOOK_CA=/pfad/ca.pem        # falls eigene CA
# EVO_RING_WEBHOOK_INSECURE=1             # Server-Zertifikat nicht pruefen
```

Steckt der Key im Zertifikat, `EVO_RING_WEBHOOK_KEY` leer lassen.

**Gong auf Nest Hub und Cast-Lautsprechern.** Cast-Geräte laden Audio selbst
per URL. Self-signed HTTPS, mTLS und interne Hostnamen (Cast nutzt fest Googles
DNS) scheitern; der Hub zeigt dann nur "Default Media Receiver" und bleibt
stumm. Mit `EVO_MEDIA_PORT=8099` liefert der Server einen Gong über einfaches
HTTP ohne Token:

```
http://<server-ip>:8099/gong.wav
```

Der Gong ist eingebaut (WAV) und braucht keine TTS-Erzeugung, er startet daher
schneller als eine Sprachansage. Er spielt `EVO_GONG_REPEAT` mal Ding-Dong
(Default 3, etwa 8 s) nach einer kurzen Stille, weil Cast den Anfang oft
verschluckt. Pro Aufruf lässt sich die Anzahl mit `?n=1` bis `?n=10` wählen,
z.B. `gong.wav?n=5`. Eigene Klänge (`.mp3`, `.wav`, `.ogg`,
`.m4a`, `.aac`, `.flac`) in den Ordner `media/` legen, sie stehen dann unter
`http://<server-ip>:8099/<datei>` bereit; eine eigene `gong.wav` ersetzt den
eingebauten Gong. Ausgeliefert werden nur Audiodateien direkt aus `media/`.
Der Port lauscht auf `EVO_BIND`, daher nur an IPs binden, die der Hub erreichen
soll (LAN oder WireGuard). In der URL immer die IP verwenden, keinen Hostnamen.
Test: die URL im Heimnetz am Handy öffnen, spielt sie dort, spielt sie auch der
Hub.

Nach dem Abspielen bleibt die Cast-App auf dem Hub offen (blaues Cast-Logo).
Die Automatisierung beendet sie daher selbst, sobald der Gong fertig ist:

```yaml
mode: restart
actions:
  - parallel:
      - sequence:
          - action: media_player.play_media
            target: {entity_id: media_player.nest_hub}
            data:
              media_content_id: "http://<server-ip>:8099/gong.wav"
              media_content_type: audio/wav
          - wait_for_trigger:
              - trigger: state
                entity_id: media_player.nest_hub
                from: playing
            timeout: "00:00:20"
          - action: media_player.turn_off
            target: {entity_id: media_player.nest_hub}
      - action: media_player.volume_set
        target: {entity_id: media_player.nest_hub}
        data: {volume_level: 0.6}
```

`media_player.turn_off` beendet bei Cast-Geräten die laufende App, der Hub kehrt
zur Startansicht zurück. Lief vorher Musik über Cast, wird sie dabei ebenfalls
beendet.

```yaml
automation:
  - alias: Tuerklingel
    trigger:
      - platform: webhook
        webhook_id: evo_ring
        allowed_methods: [POST]
        local_only: true
    action:
      - service: notify.mobile_app_handy
        data:
          title: Türklingel
          message: Es klingelt an der Tür.
```

## Logs

`logs/evo_server.log` und `logs/evo_waker.log` werden ab `EVO_LOG_MAX_KB`
rotiert (`.1`, `.2`, …), aufbewahrt werden `EVO_LOG_KEEP` alte Dateien.

## Dateien

```
src/evo/app.py          Start und Verdrahtung aller Komponenten
src/evo/config.py       evo.env einlesen, Einstellungen
src/evo/device/         UMSP-Protokoll: Frames, Pakete, Login, Session, Tür, Talk
src/evo/services/       Wake-Manager, Klingel-Listener, Webhook, Standbild
src/evo/server/         RTSP-Proxy, HTTPS-API, WebSocket-Talk, Medien-HTTP, TLS, Token
src/evo/audio/          eingebauter Gong
src/evo/waker.py        Standalone-Dauerwecken (python -m evo.waker)
web/intercom.html       Gegensprech-Seite
docs/PROTOCOL.md        Protokoll-Notizen (Reverse Engineering)
start_evo.*             Starter (Windows/Linux)
evo.env.example         Vorlage für die lokale Konfiguration
secrets/                cert.pem, key.pem, evo_token.txt (lokal, nicht im Repo)
logs/                   Logdateien (lokal, nicht im Repo)
cache/                  letztes Standbild (lokal, nicht im Repo)
media/                  optionale eigene Klingeltöne für EVO_MEDIA_PORT
```

Protokolldetails in [docs/PROTOCOL.md](docs/PROTOCOL.md).
