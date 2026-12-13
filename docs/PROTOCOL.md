# UMSP-Protokollnotizen

Notizen zum nativen P2P-/UMSP-Steuerprotokoll der Balter-EVO-Türstation
(Qualvision/XM-Sofia-OEM, Modul `NPC_C_PVM_DP_UMSP`) so weit, wie es zum Wecken des Sensors, Öffnen der Tür und zum Gegensprechen nötig ist.
Rekonstruiert aus dem Datenverkehr der Hersteller-App gegen das Gerät im LAN.


## Transport

TCP, Port 5801. Jeder Frame:

```
ee ee ff ff | len (uint32 LE) | cmd (2) | payload
```

`len` ist die Gesamtlänge inkl. 8-Byte-Header (`magic` + `len`). `cmd` sind die
ersten zwei Bytes nach dem Header.

Beobachtete Kommandos:

| cmd    | Bedeutung                          |
|--------|------------------------------------|
| `0101` | Consult / Handshake                |
| `0501` | Login                              |
| `0100` | Keepalive                          |
| `2302` | Config-Abfrage                     |
| `010a` | Config lesen / setzen (auch Tür)   |
| `2102` | Realplay (Stream starten)          |
| `010e` | Video-Nutzlast (inline)            |
| `020e` | Audio-Nutzlast (inline)            |
| `0104` | Talk starten                       |
| `0505` | Alarm-/Klingel-Event (Push)        |

## Login

1. `0101` senden. Die Antwort enthält ein base64-Server-Token (beginnt `LTE…`).
2. Login-Hash = `md5( server_token + ":" + sofia(PIN) )`, hex, ASCII.
   `sofia()` ist der XMeye/Sofia-8-Zeichen-Passwort-Hash: `md5(PIN)` (16 Rohbytes)
   nehmen und für jedes der 8 Byte-Paare `n = (b[i] + b[i+1]) % 62` rechnen,
   abgebildet auf `0-9A-Za`.
3. `0501` senden (Template mit dem Hash bei Body-Offset 52..84). Die Antwort
   echot den Hash und trägt die Session-ID.

Session-ID: die vier Bytes nach dem Marker `01 00 00 00 05 00 00 00` in der
Login-Antwort (Fallback: absoluter Offset 316). Alle vier Bytes unverändert in
die Folge-Frames übernehmen. Die ersten zwei wirken konstant, können sich aber
ändern (beobachtet: `03 00`, nach Offline-Phase der Station `04 00`). Mit falscher
ID antwortet das Gerät auf `2302` mit Status `06` und der Sensor bleibt aus.

## Sensor wecken

Realplay allein weckt den Sensor **nicht**, das Bild bleibt dunkel. Das Wecken
braucht die volle Control-Sequenz nach dem Login, so wie die App sie schickt:

```
Keepalive (0100)
Config-Abfrage (2302)   Session-ID bei Offset 20
Config lesen (010a) x4  Subtypen fa07, a007, 0008, f807
```

Danach Realplay auf einer zweiten TCP-Verbindung:

```
2102   Session-ID bei Offset 20, Kanal 1, Stream 1
```

Das Gerät streamt dann `010e`-Video (und während eines Rufs `020e`-Audio)
inline. Der Sensor bleibt etwa 60 bis 90 s an, dann schaltet das Gerät ihn kurz zwangsweise ab (Duty-Cycle, geräteweit). Offene Sessions verlängern das nicht; es braucht ein frisches Cold-Wake, mit unvermeidbarer Lücke.

## Tür (Türöffner 2)

Türsteuerung ist ein `010a`-Config-Set mit Subtyp `0x07fe`, gesendet auf einer
eingeloggten Control-Verbindung (kein Realplay nötig):

```
Offset  Bytes            Bedeutung
0  (8)   ee ee ff ff ..  Header (len = 0x40)
8  (2)   01 0a           cmd
14 (2)   ….              zufälliger Request-Token
20 (4)   fe 07 00 00     Subtyp 0x07fe
24 (4)   24 00 00 00     Payload-Länge 0x24 (36)
30 (2)   01 00           Tür-Index (1 = Türöffner 2; 0 = Türöffner 1)
32 (8)   ….              sofia(PIN), 8 Bytes
40 (24)  00…             Null-Padding
```

Das Gerät bestätigt mit einem `010a`-Frame; die App zeigt „Unlock successfully".

## Talk (Zwei-Wege-Audio)

Neue TCP-Verbindung zu 5801 öffnen (kein zweiter Login). `0104` mit der
aktuellen Session-ID senden:

```
0104  44 Bytes gesamt; Session-ID bei Offset 20
```

Uplink-Audio: `020e`-Frames, je 352 Bytes = 32-Byte-Header + 320 Bytes G.711
A-law (8 kHz, 40 ms). Der Header ist konstant (kein Sequence-/Timestamp-Zähler
beobachtet). Talk endet durch Schließen der TCP-Verbindung.

Downlink-Audio: `020e`-Frames mit 160-Byte-A-law-Blöcken auf der Realplay-Verbindung nur solange das Mikrofon der Station aktiv ist (echter Ruf), sonst trägt die Realplay-Verbindung nur Video.

## Klingel-Event

Beim Klingeln schickt das Gerät unaufgefordert einen `0505`-Frame (Länge 200)
auf der Steuer-Verbindung. Das Abo dafür hängt an der Login-/Config-Sequenz
(`2302` + die vier `010a`-Reads), **nicht** an Realplay.
Eine reine Steuer-Session empfängt die Events, ohne den Sensor zu wecken.

Payload (ab Body-Offset 0):

```
0   (10)  00…00
10  (20)  ASCII-Alarm-ID "AI" + JJJJMMTT + HHMMSS + Seq   (z.B. AI202612121144079184)
30  (16)  00…00
46  (8)   SystemTime: u16 Jahr, u8 Monat, u8 ?, u8 Tag, u8 Std, u8 Min, u8 Sek
54  (4)   00 00 00 00
58  (4)   Typ (uint32 LE), beim Ruf beobachtet: 7
```

Die Seq-Nummer steigt pro Event; die eingebettete Zeit entspricht der Geräte-RTC.
