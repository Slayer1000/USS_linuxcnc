# USS_linuxcnc

**Siemens MICRO MASTER / MIDI MASTER (6SE31 / 6SE32) per USS-Bus an LinuxCNC**

*English summary at the end.*

Mit diesem Projekt redet LinuxCNC über eine einfache RS485-Leitung (USS-Protokoll) mit einem
älteren Siemens-Frequenzumrichter der Reihe MICRO MASTER / MIDI MASTER. Statt nur 0–10 V
analog bekommt man:

- **Istwerte** im HAL: Frequenz, Drehzahl, Strom, Moment, Leistung, Zwischenkreisspannung
- **Zustand**: bereit, läuft, Störung, Warnung, „auf Drehzahl“ – und die **Fehlernummer** (z. B. F002)
- **Störung quittieren** aus LinuxCNC heraus
- **Spindel steuern** (optional): EIN/AUS, Richtung und Drehzahl gehen digital über den Bus –
  keine Analogkarte, kein Abgleich, keine Störungen auf der 0–10-V-Leitung
- **Parameter lesen, sichern und schreiben** am PC, ohne sich durch das Bedienfeld zu tippen

Das Projekt besteht aus zwei Programmen:

| Befehl     | Wofür                                                                                     |
|------------|-------------------------------------------------------------------------------------------|
| `uss_tool` | Konsolenwerkzeug: Verbindung testen, Parameter lesen/sichern/schreiben, Zustand anzeigen |
| `uss_vfd`  | HAL-Komponente `uss-vfd` für LinuxCNC (nur lesen oder lesen + steuern)                    |

Getestet an einem **MIDI MASTER MD1850/3 (6SE3122-4DG40)** mit Hochfrequenzspindel (bis 400 Hz)
unter LinuxCNC 2.9/2.10 auf Debian. Andere Geräte der Reihe 6SE31/6SE32 sollten genauso
funktionieren, weil sie dasselbe USS-Telegramm (3 PKW + 2 PZD) benutzen.
Die neueren MICROMASTER 4 (MM420/MM440) sprechen ebenfalls USS, haben aber andere
Parameternummern – dafür ist dieses Projekt **nicht** gemacht.

> ⚠️ **Sicherheit:** USS ist ein serieller Bus und läuft im LinuxCNC-Userspace, nicht in Echtzeit.
> Not-Aus und Reglerfreigabe müssen weiterhin **fest verdrahtet** sein. Bei Verbindungsabbruch
> schaltet der Umrichter nach der Zeit in P093 selbst mit F008 ab.

---

## Inhalt

1. [Was man braucht](#1-was-man-braucht)
2. [Verkabelung](#2-verkabelung)
3. [Software installieren](#3-software-installieren)
4. [Umrichter für den ersten Test einstellen](#4-umrichter-für-den-ersten-test-einstellen)
5. [Erster Test in der Konsole](#5-erster-test-in-der-konsole)
6. [Parameter sichern, lesen und schreiben](#6-parameter-sichern-lesen-und-schreiben)
7. [In LinuxCNC einbinden – nur überwachen](#7-in-linuxcnc-einbinden--nur-überwachen)
8. [Spindel über den Bus steuern](#8-spindel-über-den-bus-steuern)
9. [Anzeige-Panel (PyVCP)](#9-anzeige-panel-pyvcp)
10. [Alle HAL-Pins](#10-alle-hal-pins)
11. [Fehlersuche](#11-fehlersuche)
12. [Technische Details](#12-technische-details)

---

## 1. Was man braucht

- LinuxCNC-PC (Debian/Ubuntu mit LinuxCNC, Python 3)
- **USB-RS485-Adapter**, am besten mit FTDI-Chip, z. B. Digitus DA-70157.
  Besser noch ein **galvanisch getrennter** Adapter – im Schaltschrank gibt es viel Störung.
  Alternativ eine eingebaute RS485-Schnittstelle oder ein RS232/RS485-Wandler an einer COM-Schnittstelle.
- Geschirmtes, paarig verdrilltes Kabel, z. B. LiYCY 2×2×0,25 oder ein PROFIBUS-Kabel
- Bedienungsanleitung des Umrichters (Parameterliste)

## 2. Verkabelung

![Schaltplan](docs/uss_schaltplan.png)

Der Umrichter hat die RS485-Schnittstelle zweimal (intern verbunden) – Sie brauchen nur **eine** davon:

**a) Steuerklemmleiste X1**

| Umrichter X1 | Signal         | Adapter                 |
|--------------|----------------|-------------------------|
| Klemme 13    | B/P  (RS485 +) | D+ (bei manchen „B“ oder „Data+“) |
| Klemme 14    | A/N  (RS485 –) | D– (bei manchen „A“ oder „Data–“) |
| Klemme 2     | 0 V            | GND                     |
| Klemme 15    | PE             | Schirm (nur auf dieser Seite auflegen) |

**b) Sub-D-Buchse (9-polig) am Bedienfeld**

| Sub-D Pin | Signal         |
|-----------|----------------|
| 3         | B/P (RS485 +)  |
| 8         | A/N (RS485 –)  |
| 5         | 0 V            |
| 6         | +5 V (nicht anschließen!) |

Praktisch: Ein **PROFIBUS-Stecker** (z. B. Siemens 6ES7972-0BB…) passt direkt auf diese Buchse
(Pin 3 und 8 sind dieselben). Den Abschlussschalter am Stecker auf **ON** stellen.

**Wichtig beim Anschluss:**

1. **A und B sind bei den Herstellern verschieden benannt.** Kommt keine Antwort: die zwei Datenadern
   einfach tauschen. Dabei geht nichts kaputt.
   Prüfen mit dem Multimeter: Adapter eingesteckt, Datenleitungen offen → die Leitung, die gegenüber der
   anderen **positiv** ist, ist D+ (B/P).
2. **0 V mitführen** (Klemme 2 bzw. Sub-D Pin 5 zum GND des Adapters). Ohne gemeinsames Bezugspotenzial
   kommt es zu Aussetzern.
3. **Abschlusswiderstand:** 120 Ω je Leitungsende zwischen D+ und D–. Bei kurzer Leitung und 9600 Baud geht
   es oft ohne; nachrüsten, wenn Telegrammfehler auftreten. Ein PROFIBUS-Stecker hat den Abschluss
   eingebaut (390/220/390 Ω) – das passt.
4. **Keine zusätzlichen 5 V** einspeisen. Der Adapter wird über USB versorgt.
5. Kabel **getrennt von Motor- und Leistungsleitungen** verlegen, Schirm an PE.

### RS232/RS485-Wandler an einer COM-Schnittstelle (z. B. Phoenix PSM-EG-RS232/RS485-P/2D)

Statt eines USB-Adapters geht auch ein Wandler an der eingebauten COM-Schnittstelle (`/dev/ttyS0`).
Viele dieser Wandler schalten die Senderichtung über die **RTS-Leitung** um. Dann gilt:

1. **1:1-Kabel mit allen Adern** (mindestens Pin 2, 3, 5, 7, 8). Ein gekreuztes 3-Draht-Nullmodemkabel
   geht nicht, weil RTS fehlt.
2. Am Wandler die RTS-Logik so einstellen, dass **RTS = 1 Senden** bedeutet
   (Phoenix PSM-EG: Brücke X6 auf 3–4, S1 auf DTE, Abschluss 180R aus, wenn der Stecker terminiert).
3. Die Programme mit **`--rts high`** aufrufen: RTS geht nur während des Sendens auf 1 und wird nach
   der berechneten Sendezeit sofort auf Empfang geschaltet. Der Umrichter antwortet sehr schnell –
   ohne diese Option kommt keine oder nur eine halbe Antwort.

```bash
uss_tool --port /dev/ttyS0 --rts high --raw ping
```

Fehlt der Anfang der Antwort trotzdem, mit `--rts-guard 0` probieren. Kann der Linux-Treiber den
RS485-Modus selbst, wird er automatisch genutzt (`--raw` zeigt, wer umschaltet; `--rts-soft` erzwingt
das Programm). In der HAL-Datei: `loadusr -Wn uss-vfd uss_vfd --port /dev/ttyS0 --rts high ...`

## 3. Software installieren

Auf dem LinuxCNC-Rechner im Terminal:

```bash
# 1. Herunterladen
git clone https://github.com/Slayer1000/USS_linuxcnc.git
cd USS_linuxcnc

# 2. Installieren (kopiert nach /opt/uss_linuxcnc, legt uss_tool und uss_vfd in /usr/local/bin an,
#    installiert bei Bedarf python3-serial)
sudo ./install.sh

# 3. Eigenen Benutzer für die serielle Schnittstelle freischalten (einmalig, danach ab- und anmelden)
sudo usermod -aG dialout $USER
```

Adapter einstecken und nachsehen, wie er heißt:

```bash
ls /dev/ttyUSB*            # meist /dev/ttyUSB0
ls -l /dev/serial/by-id/   # fester Name, der sich nicht ändert
```

> Tipp: Den Namen aus `/dev/serial/by-id/…` verwenden, wenn mehrere USB-Seriell-Adapter am Rechner hängen.
> `/dev/ttyUSB0` kann sonst nach einem Neustart ein anderes Gerät sein.

Ohne Hardware ausprobieren geht auch: `uss_tool --sim read 13` bzw. `uss_vfd --sim --no-hal`.

Deinstallieren: `sudo ./install.sh --remove`

## 4. Umrichter für den ersten Test einstellen

Am Bedienfeld des Umrichters (Taste **P**, mit ▲/▼ Parameter wählen, **P** zum Ändern, **P** zum Bestätigen):

| Parameter | Wert | Bedeutung |
|-----------|------|-----------|
| P009      | 3    | alle Parameter sichtbar/änderbar |
| P091      | 1    | USS-Adresse 1 |
| P092      | 6    | 9600 Baud |
| P093      | 0    | Telegrammausfallzeit aus (nur für den ersten Test!) |
| P095      | 2    | Sollwert/Istwert absolut in 0,01 Hz |
| P910      | 4    | **Vor-Ort-Steuerung bleibt**, USS darf nur lesen, Parameter schreiben und quittieren |
| P001      | 6    | Anzeige zeigt den USS-Status (zum Prüfen der Verbindung) |

In diesem Zustand läuft die Maschine genau wie vorher. Der Bus kann nichts starten.

Notieren Sie sich vorher die alten Werte (oder sichern Sie später alles mit `uss_tool dump`, siehe Schritt 6).

## 5. Erster Test in der Konsole

```bash
uss_tool --port /dev/ttyUSB0 ping
```

**So sieht Erfolg aus:**

```
Antwort von Adresse 1: ZSW=0633 (einschaltbereit, betriebsbereit, ...), Istwert=0
P922 Software-Stand               5180
P910 Vorort/Fern                  4
P930 Letzter Fehler               2
P931 Letzte Warnung               0
```

(P930 = 2 heißt: letzte Störung war F002.)

**Keine Antwort?** Dann in dieser Reihenfolge prüfen:

1. Anzeige am Umrichter (P001 = 6) ansehen – Bedeutung siehe [Fehlersuche](#11-fehlersuche).
2. Datenleitungen D+ / D– tauschen.
3. Richtiger Port? `ls /dev/ttyUSB*`
4. P091 / P092 wirklich gespeichert? Baudrate am PC: `--baud 9600`.
5. 0 V verbunden?

**Schnittstelle prüfen ohne Umrichter (Loopback):** Am Adapter bzw. am RS232-Stecker TxD und RxD
brücken (RS232 Sub-D: Pin 2 und 3, Büroklammer reicht), dann:

```bash
uss_tool --port /dev/ttyUSB0 loopback
```

`OK` heißt: Port sendet und empfängt. `Nichts zurück` heißt: falscher Port, Brücke fehlt oder
Schnittstelle im BIOS aus.

**Dauerping** – sendet weiter, auch wenn keine Antwort kommt, und zählt OK/Fehler. Praktisch, um in Ruhe
an den Schaltschrank zu gehen und die LEDs am Wandler bzw. die USS-Anzeige am Umrichter (P001 = 6)
anzusehen:

```bash
uss_tool --port /dev/ttyUSB0 ping --loop
```

Den laufenden Zustand live ansehen (Strg+C beendet):

```bash
uss_tool --port /dev/ttyUSB0 status --loop
```

## 6. Parameter sichern, lesen und schreiben

**Zuerst immer sichern:**

```bash
uss_tool --port /dev/ttyUSB0 dump --file umrichter_sicherung.json
```

**Lesen** – Nummern ohne „P“:

```bash
uss_tool --port /dev/ttyUSB0 read 2 13 81 82 83 84 85
```

```
P002 Hochlaufzeit s                      8.0   (Rohwert 80)
P013 Max. Frequenz Hz                 400.00   (Rohwert 40000)
...
```

**Schreiben** – wichtig: Werte werden als **Rohwert** übertragen, das ist die Anzeige am Gerät **ohne Komma**:

| Gewünscht              | Rohwert |
|------------------------|---------|
| P002 = 8,0 s           | 80      |
| P013 = 400,00 Hz       | 40000   |
| P083 = 31,0 A          | 310     |
| P085 = 11,00 kW        | 1100    |

```bash
uss_tool --port /dev/ttyUSB0 write 2 80              # nur RAM (weg nach Netz-Aus)
uss_tool --port /dev/ttyUSB0 write --eeprom 2 80     # RAM + EEPROM (bleibt gespeichert)
```

Das Werkzeug fragt vor jedem Schreiben nach (`j` zum Bestätigen) und liest den Wert danach zur Kontrolle zurück.

**Sicherung vergleichen / zurückspielen:**

```bash
uss_tool --port /dev/ttyUSB0 load umrichter_sicherung.json            # zeigt nur Unterschiede
uss_tool --port /dev/ttyUSB0 load umrichter_sicherung.json --apply    # schreibt die Unterschiede
```

Schnittstellenparameter (P009, P088, P091, P092, P910, P944) und reine Anzeigeparameter werden dabei
nie geschrieben, damit man sich nicht selbst aussperrt.

**Störung quittieren:** `uss_tool --port /dev/ttyUSB0 ack`

Alle Befehle: `uss_tool --help` bzw. `uss_tool write --help` usw.

## 7. In LinuxCNC einbinden – nur überwachen

Die Spindel läuft weiter wie bisher (analog), LinuxCNC liest nur mit. Umrichter bleibt auf **P910 = 4**.

1. Beispiel kopieren:
   ```bash
   cp /opt/uss_linuxcnc/examples/uss_vfd_nur_lesen.hal ~/linuxcnc/configs/MEINE_MASCHINE/
   ```
2. Port und Polpaare in der Datei anpassen (`--pole-pairs 2` = 4-poliger Motor; für die Drehzahl-Anzeige).
3. In der INI-Datei im Abschnitt `[HAL]` eintragen:
   ```ini
   [HAL]
   HALFILE = meine_maschine.hal
   HALFILE = uss_vfd_nur_lesen.hal
   ```
   > ❗ **Als normale `HALFILE`, nicht als `POSTGUI_HALFILE`.** `loadusr -W` in einer POSTGUI-Datei kann
   > die Oberfläche beim Start blockieren (schwarzer Bildschirm).
4. LinuxCNC starten und prüfen:
   ```bash
   halcmd show pin uss-vfd
   ```
   `uss-vfd.comm-ok` muss `TRUE` sein.

Fehlt der Adapter oder ist der Umrichter aus, startet LinuxCNC trotzdem; `comm-ok` ist dann `FALSE`
und die Komponente versucht es alle paar Sekunden neu.

## 8. Spindel über den Bus steuern

Jetzt übernimmt LinuxCNC die Spindel ganz über USS: EIN/AUS, Richtung und Drehzahl.

**Schritt 8.1 – vorher prüfen:** Schritte 5 und 7 funktionieren, `comm-ok` ist stabil `TRUE`.

**Schritt 8.2 – Umrichter umstellen** (mit `uss_tool` oder am Bedienfeld):

| Parameter | Wert | Bedeutung |
|-----------|------|-----------|
| P006      | 0    | Sollwert digital (nicht mehr analog) |
| P910      | 1    | Steuerwort **und** Sollwert kommen über USS |
| P093      | 1    | Bei 1 s ohne Telegramm: Abschalten mit F008 |
| P001      | 0    | Anzeige wieder auf Frequenz |

```bash
uss_tool --port /dev/ttyUSB0 write --eeprom 6 0
uss_tool --port /dev/ttyUSB0 write --eeprom 93 1
uss_tool --port /dev/ttyUSB0 write --eeprom 1 0
uss_tool --port /dev/ttyUSB0 write --eeprom 910 1     # als letztes
```

Ab jetzt läuft der Umrichter mit F008 auf Störung, sobald kein Telegramm mehr kommt (z. B. LinuxCNC aus).
Das ist gewollt. Beim nächsten Start einfach quittieren.

**Schritt 8.3 – HAL umstellen:**

1. Die alten Netze zum Analogausgang auskommentieren (z. B. Mesa `spinout`, `spinena`, `spindir`).
   Am Umrichter die alte Freigabe-/Richtungs-Verdrahtung wie in der Anleitung beschrieben belassen oder
   entfernen – mit P910 = 1 werden die Klemmen für EIN/Richtung nicht mehr ausgewertet.
2. `examples/uss_vfd.hal` in die Konfiguration kopieren und als `HALFILE` eintragen (wieder **nicht** POSTGUI).
   Der Kern:
   ```
   loadusr -Wn uss-vfd uss_vfd --port /dev/ttyUSB0 --baud 9600 --addr 1 --pole-pairs 2 --control
   net spindle-speed-cmd  spindle.0.speed-out  => uss-vfd.speed-cmd-rpm
   net spindle-on         spindle.0.on         => uss-vfd.enable
   net spindle-at-speed   uss-vfd.at-speed     => spindle.0.at-speed
   ```
   `speed-cmd-rpm` hat ein Vorzeichen: positiv = rechts (M3), negativ = links (M4).
   Die Drehzahl wird auf P013 (Maximalfrequenz) begrenzt.

**Schritt 8.4 – testen** (ohne Werkzeug, Tür zu):

1. LinuxCNC starten, ggf. F008 quittieren (Pin `uss-vfd.fault-reset` oder `uss_tool ack` vor dem Start).
2. MDI: `M3 S1000` → Spindel läuft hoch, `uss-vfd.running` = TRUE, `at-speed` kommt.
3. `M5` → Spindel läuft über die Rampe runter.
4. `M4 S1000` → Linkslauf.
5. Höhere Drehzahlen in Stufen, Strom beobachten (`halcmd show pin uss-vfd.current-a`).
6. **Abbruchtest:** Spindel läuft, USB-Stecker ziehen → nach P093 Sekunden schaltet der Umrichter mit F008 ab.

**Wiederanlaufsperre:** Nach einer Störung oder einem Verbindungsabbruch startet die Komponente die Spindel
**nicht** von selbst wieder. Erst muss `enable` einmal 0 gewesen sein (also M5 bzw. Programmende) und
die Störung quittiert sein.

## 9. Anzeige-Panel (PyVCP)

Im Ordner `examples/pyvcp/` liegt ein fertiges Panel mit Drehzahl, Frequenz, Strom, Leistung, Auslastung,
Zwischenkreisspannung, LEDs und einem Quittier-Knopf.

In der INI:

```ini
[DISPLAY]
PYVCP = uss_panel.xml

[HAL]
HALFILE = uss_vfd.hal                       ; oder uss_vfd_nur_lesen.hal
POSTGUI_HALFILE = uss_panel_postgui.hal     ; nur "net"-Zeilen, kein loadusr
```

## 10. Alle HAL-Pins

Präfix `uss-vfd.` (änderbar mit `--name`).

**Ausgänge – Istwerte (float)**

| Pin | Einheit | Quelle |
|-----|---------|--------|
| `freq-hz` | Hz | Ausgangsfrequenz (Istwert HIW) |
| `speed-rpm` | 1/min | `freq-hz × 60 / pole-pairs` |
| `speed-inv-rpm` | 1/min | vom Umrichter berechnete Drehzahl (P135) |
| `current-a` | A | Motorstrom (P132) |
| `torque-pct` | % | Moment (P133), mit Vorzeichen |
| `dcbus-v` | V | Zwischenkreisspannung (P134) |
| `power-kw` | kW | Schätzung: Moment × Nennleistung × f / f-Nenn |
| `load-pct` | % | Strom bezogen auf Motornennstrom P083 |
| `power-pct` | % | Leistung bezogen auf Nennleistung P085 |
| `freq-cmd-hz` | Hz | gesendeter Frequenzsollwert (nur mit `--control`) |

**Ausgänge – Zustand (bit)**

| Pin | Bedeutung |
|-----|-----------|
| `comm-ok` | Umrichter antwortet |
| `ready` | betriebsbereit |
| `running` | Wechselrichter läuft |
| `fault` | Störung liegt an |
| `warning` | Warnung liegt an |
| `at-speed` | Frequenz erreicht (Soll = Ist) |
| `control` | Komponente steuert (`--control`) |

**Ausgänge – Zahlen (s32):** `fault-code` (letzte Störung P930, z. B. 2 = F002), `warning-code` (P931),
`comm-errors` (Anzahl fehlerhafter Telegramme), `status-word` (Zustandswort roh).

**Ausgänge – Parameter (float, alle 30 s gelesen):** `p-ramp-up-s` (P002), `p-ramp-down-s` (P003),
`p-fmin-hz` (P012), `p-fmax-hz` (P013), `p-pulse-mode` (P076), `p-control-mode` (P077), `p-boost-pct` (P078),
`p-boost-start-pct` (P079), `p-rated-freq-hz` (P081), `p-rated-speed-rpm` (P082), `p-rated-current-a` (P083),
`p-rated-voltage-v` (P084), `p-rated-power-kw` (P085), `p-current-limit-pct` (P086), `p-inverter-kw` (P111),
`p-remote-mode` (P910), `p-software` (P922).

**Eingänge**

| Pin | Typ | Bedeutung |
|-----|-----|-----------|
| `fault-reset` | bit | steigende Flanke quittiert eine Störung |
| `pole-pairs` | s32 | Polpaare; Startwert aus `--pole-pairs`, mit `setp` änderbar |
| `enable` | bit | Spindel EIN (nur mit `--control`) |
| `speed-cmd-rpm` | float | Drehzahl mit Vorzeichen (nur mit `--control`) |

**Aufrufoptionen** (`uss_vfd --help`): `--port`, `--baud` (9600), `--addr` (1), `--pole-pairs` (2), `--rts high|low`,
`--name` (uss-vfd), `--control`, `--sim` (simulierter Umrichter), `--no-hal` (Werte auf der Konsole ausgeben).

## 11. Fehlersuche

**USS-Status in der Anzeige (P001 = 6)**

| Anzeige | Bedeutung | Abhilfe |
|---------|-----------|---------|
| 001 | Telegramme werden korrekt empfangen | alles gut |
| 002 | Telegramm an eigene Adresse erkannt | – |
| 100 | Fehler Abschluss/Zeichenrahmen | Abschluss, Baudrate prüfen, A/B tauschen |
| 102 | Prüfsumme falsch | Störungen auf der Leitung, Schirm/0 V prüfen |
| 104 | Paritätsfehler | Baudrate/Format; Störungen |

**Häufige Probleme**

| Problem | Ursache / Lösung |
|---------|------------------|
| `Permission denied: /dev/ttyUSB0` | Benutzer nicht in der Gruppe `dialout` (Schritt 3), danach ab- und anmelden |
| Keine Antwort | A/B tauschen, 0 V verbinden, P091/P092 prüfen, richtiger Port; bei RS232/RS485-Wandler `--rts high` (siehe Schritt 2) |
| Antwort ohne Anfang („Antwort hat 7 statt 14 Bytes“) | Wandler schaltet zu spät auf Empfang: `--rts high`, ggf. `--rts-guard 0` |
| Gelegentlich Telegrammfehler (`comm-errors` steigt) | Abschlusswiderstand, Schirm an PE, Kabel weg von Motorleitungen, getrennter Adapter |
| Schreiben wird abgelehnt („keine Rechte“) | P009 = 3 setzen; manche Parameter nur bei stehendem Motor änderbar |
| Bildschirm bleibt beim Start schwarz | `loadusr` steht in einer POSTGUI-Datei → in eine normale `HALFILE` verschieben |
| F008 beim Start | Telegrammausfall (P093) während LinuxCNC aus war – quittieren, normal |
| Spindel startet nach Störung nicht wieder | Wiederanlaufsperre: erst M5, dann quittieren, dann neu M3 |
| Drehzahl stimmt nicht | `--pole-pairs` prüfen (2-polig = 1, 4-polig = 2) |

**Fehler F002 (Überstrom) beim Hochlaufen** – kein Busproblem, aber häufig bei Spindeln:
Hochlaufzeit P002 zu kurz, Boost P078/P079 zu hoch, Motordaten P081–P085 falsch. Mit `uss_tool read`
die Werte prüfen und schrittweise anpassen (zuerst P002 verlängern).

## 12. Technische Details

- Protokoll USS, 9600 Baud, 8 Datenbits, gerade Parität, 1 Stoppbit (8E1)
- Telegramm: STX, LGE = 12, ADR, 3 PKW-Wörter (Parameterkennung, Index, Wert), 2 PZD-Wörter
  (Steuerwort/Sollwert bzw. Zustandswort/Istwert), BCC (XOR)
- Auftragskennung: 1 = lesen, 2 = schreiben RAM, 14 = schreiben RAM + EEPROM
- Ohne `--control` geht das Steuerwort mit Bit 10 = 0 raus – der Umrichter ignoriert es
- Antwortzeit je Telegramm ca. 20–30 ms; Istwerte werden reihum gelesen, Störungen jede Sekunde,
  Parameter alle 30 s
- Python 3, benötigt nur `pyserial` (und das `hal`-Modul von LinuxCNC)

Tests ausführen (ohne Hardware): `python3 -m pytest tests/`

### Dateien

```
bin/uss_tool, bin/uss_vfd      Startskripte
uss_linuxcnc/protocol.py       USS-Telegramme, Master, simulierter Umrichter
uss_linuxcnc/component.py      HAL-Komponente uss-vfd
uss_linuxcnc/tool.py           Konsolenwerkzeug
examples/                      HAL-Beispiele und PyVCP-Panel
docs/uss_schaltplan.*          Schaltplan
install.sh                     Installation nach /opt + /usr/local/bin
```

---

## English summary

**USS_linuxcnc** connects old Siemens MICRO MASTER / MIDI MASTER inverters (6SE31/6SE32) to LinuxCNC
via RS485 (USS protocol).

- `uss_tool` – console tool: `ping`, `read`, `dump --file backup.json`, `write [--eeprom] PNU RAW`,
  `load [--apply]`, `status --loop`, `ack`. Values are raw 16-bit integers = display value without
  decimal point (P013 = 400.00 Hz → 40000).
- `uss_vfd` – HAL userspace component `uss-vfd`: frequency, speed, current, torque, power, DC bus,
  ready/running/fault/warning/at-speed, fault code, fault reset. With `--control` it drives the spindle
  (`enable`, signed `speed-cmd-rpm`); inverter settings P006 = 0, P910 = 1, P093 = 1, P095 = 2.

Quick start:

```bash
git clone https://github.com/Slayer1000/USS_linuxcnc.git && cd USS_linuxcnc
sudo ./install.sh && sudo usermod -aG dialout $USER
# inverter: P091=1, P092=6 (9600), P095=2, P910=4
uss_tool --port /dev/ttyUSB0 ping
```

Wiring: X1 terminal 13 = B/P (+), 14 = A/N (–), 2 = 0 V; or Sub-D pin 3 / 8 / 5. If there is no answer,
swap the data lines. Load the component from a normal `HALFILE`, never from `POSTGUI_HALFILE`.
E-stop must stay hard-wired – USS is not real-time.

## Lizenz / License

GPL-2.0 – siehe [LICENSE](LICENSE).
