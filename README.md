# Balter EVO Server

Steuert eine Balter-EVO-Türsprechanlage (Qualvision/XM-Sofia-OEM, UMSP-P2P auf
Port 5801) aus einem Python-Prozess, nur mit der Standardbibliothek:

- weckt den On-Demand-Sensor, damit der RTSP-Stream ein echtes Live-Bild liefert
- RTSP-Proxy auf `:8554`, der die Kamera nur weckt, solange jemand zuschaut
- HTTPS-API auf `:8443` (Token-Auth) für Türöffner, Wake und Status
- Gegensprechen über WebSocket mit mitgelieferter Intercom-Seite

Läuft auf Windows und Linux.

Getestet mit der Balter-EVO-Türstation-Firmware **V500R001B003**.

## Einschränkungen

Der Sensor der Station hat einen festen Duty-Cycle (~60-90s an, dann kurz aus,
geräteweit, nicht pro Verbindung). Daraus folgen ~75-80% Live-Bild mit kurzen
Schwarz-Phasen von ~3-5 s. Dieselbe Grenze hat die Hersteller-App. Lückenloses
Dauerbild geht nur über die Hardware (UART-Root, Duty-Cycle in der Firmware aus).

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

Weitere Variablen: `EVO_MODE` (`ondemand`/`always`), `EVO_BIND` (Lausch-IP,
Default `0.0.0.0`; `127.0.0.1` = nur lokal; mehrere per Komma, z.B.
`192.168.178.203,172.18.0.1`), `EVO_TOKEN`, `EVO_HTTPS_PORT`, `EVO_RTSP_PORT`,
`EVO_DOOR_FIELD` (1 = Türöffner 2).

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
After=network-online.target

[Service]
WorkingDirectory=/opt/balter-evo
ExecStart=/opt/balter-evo/start_evo.sh ondemand
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

`ondemand` gibt die Station frei, sobald niemand mehr zuschaut, sodass die
Hersteller-App zugreifen kann. `always` hält sie dauerhaft wach und blockiert
die App.

## API

Token bei jedem Aufruf per `?token=…`, `Authorization: Bearer …` oder
`X-Auth-Token`. Es steht in `secrets/evo_token.txt` (beim ersten Start erzeugt). TLS ist
self-signed, Clients also ohne Zertifikatsprüfung (`curl -k`, `verify_ssl: false`).

| Methode / Pfad | Body | Funktion |
|---|---|---|
| `GET /` | - | Intercom-Seite (Tür + Push-to-Talk) |
| `GET /api/status` | - | Modus, Wake-Status, Zähler |
| `GET /api/snapshot.jpg` | - | JPEG-Standbild (braucht ffmpeg auf dem Server) |
| `POST /api/door/open` | `{"door":2}` | Türöffner 2 auslösen |
| `POST /api/wake` | `{"seconds":60}` | Kamera N Sekunden wach halten |
| `GET /ws/talk` | WebSocket | Gegensprechen (a-law) |

RTSP für Player und Home Assistant.
**TCP erzwingen** (VLC: `--rtsp-tcp`):

```
rtsp://admin:<PIN>@<server-ip>:8554/mode=real&idc=1&ids=1
```

Beispiele:

```
TOKEN=$(cat secrets/evo_token.txt)
curl -sk "https://<server-ip>:8443/api/status?token=$TOKEN"
curl -sk -X POST "https://<server-ip>:8443/api/door/open?token=$TOKEN" -d '{"door":2}'
```

## Home Assistant

Kamera über den RTSP-Proxy, die "Generische Kamera" wird in aktuellen HA-Versionen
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
> und weckt das Gerät im Normalbetrieb nicht: das Standbild wird **passiv**
> mitgeschnitten, solange ohnehin ein RTSP-Client streamt (Gerät dann wach), und
> das zuletzt gesehene Bild bleibt gespeichert. So bleibt der Klingelruf frei.
> Nur beim allerersten Abruf (noch nie ein Bild) wird einmalig im Hintergrund
> eines geholt. Braucht `ffmpeg` auf dem Server (`EVO_FFMPEG`, Default `ffmpeg`;
> `EVO_SNAP_FPS` = Mitschnitt-Rate, Default 1).

> Läuft HA im Docker-Container auf demselben Rechner wie der Server, erreicht der
> HA-Core-Container die wg/LAN-IP des Hosts oft nicht. Dann den Server zusätzlich
> auf die Docker-Gateway-IP binden (`EVO_BIND=<lan-ip>,<docker-gw>`) und in den
> HA-URLs die Gateway-IP verwenden. Gateway ermitteln:
> `docker exec <ha-container> ip route | grep default` (z.B. `172.18.0.1`).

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

## Dateien

```
src/evo_server.py       Server (Wake, RTSP-Proxy, HTTPS-API, Talk)
src/evo_waker.py        UMSP-Primitive (Login, Wake, Realplay)
web/intercom.html       Gegensprech-Seite
docs/PROTOCOL.md        Protokoll-Notizen (Reverse Engineering)
start_evo.*             Starter (Windows/Linux)
evo.env.example         Vorlage für die lokale Konfiguration
secrets/                cert.pem, key.pem, evo_token.txt (lokal, nicht im Repo)
logs/                   Logdateien (lokal, nicht im Repo)
```

Protokolldetails in [docs/PROTOCOL.md](docs/PROTOCOL.md).
