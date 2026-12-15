"""USS-Konsolentest für Siemens MICRO MASTER / MIDI MASTER (6SE31/6SE32).

Erst die Verbindung prüfen, dann Parameter lesen, sichern und gezielt schreiben.
Beispiele:

    uss_tool --port /dev/ttyUSB0 ping
    uss_tool --port /dev/ttyUSB0 ping --loop                 # Dauerping, auch ohne Antwort
    uss_tool --port /dev/ttyUSB0 loopback                    # Schnittstelle prüfen (TxD/RxD gebrückt)
    uss_tool --port /dev/ttyUSB0 read 13 81 82 83 84
    uss_tool --port /dev/ttyUSB0 dump --file umrichter_2026-12-13.json
    uss_tool --port /dev/ttyUSB0 write 2 80              # Rohwert, Rückfrage vor dem Schreiben
    uss_tool --port /dev/ttyUSB0 load umrichter.json      # nur Unterschiede anzeigen
    uss_tool --port /dev/ttyUSB0 status --loop
    uss_tool --sim read 13                                # ohne Hardware

Werte werden als Rohwerte (16 Bit) übertragen: die Anzeige am Gerät ohne Komma, z. B. P013 = 400,00 Hz
als 40000, P002 = 8,0 s als 80. ``read`` zeigt beides; ``write`` erwartet den Rohwert.
"""

import argparse
import json
import sys
import time

from . import protocol as uss

# Parameter laut Betriebsanleitung G85139-E1720-U325-B, Abschnitt 7.8:
# Nummer -> (Kurzname, Nachkommastellen in der Anzeige)
PARAMS = {
    1: ("Anzeigeauswahl", 0), 2: ("Hochlaufzeit s", 1), 3: ("Rücklaufzeit s", 1),
    4: ("Verrundung s", 1), 5: ("Frequenzsollwert digital Hz", 2), 6: ("Sollwertauswahl", 0),
    7: ("Frontplatte frei/gesperrt", 0), 9: ("Parameterschutz", 0), 10: ("Anzeigenskalierung", 2),
    11: ("Sollwertspeicher", 0), 12: ("Min. Frequenz Hz", 2), 13: ("Max. Frequenz Hz", 2),
    14: ("Frequenzausblendung Hz", 2), 15: ("Autom. Wiederanlauf", 0), 16: ("Fangschaltung", 0),
    17: ("Art der Verrundung", 0), 18: ("Wiederanlauf nach Störung", 0),
    21: ("Min. Frequenz analog Hz", 2), 22: ("Max. Frequenz analog Hz", 2),
    23: ("Art Analogeingang", 0), 24: ("Analogsollwert addieren", 0), 25: ("Analogausgang", 0),
    31: ("JOG rechts Hz", 2), 32: ("JOG links Hz", 2), 33: ("JOG Hochlauf s", 1),
    34: ("JOG Rücklauf s", 1), 41: ("Festfrequenz 1 Hz", 2), 42: ("Festfrequenz 2 Hz", 2),
    43: ("Festfrequenz 3 Hz", 2), 44: ("Festfrequenz 4 Hz", 2), 45: ("Festfrequenz Richtung", 0),
    46: ("Festfrequenz 5 Hz", 2), 47: ("Festfrequenz 6 Hz", 2), 48: ("Festfrequenz 7 Hz", 2),
    49: ("Festfrequenz 8 Hz", 2), 50: ("Festfrequenz Richtung 5-8", 0),
    51: ("DIN1", 0), 52: ("DIN2", 0), 53: ("DIN3", 0), 54: ("DIN4", 0), 55: ("DIN5", 0),
    56: ("DIN Entprellzeit", 0), 61: ("Relais RL1", 0), 62: ("Relais RL2", 0),
    63: ("Bremse Freigabeverzögerung s", 1), 64: ("Bremse Haltezeit s", 1),
    65: ("Stromschwelle Relais A", 1), 70: ("Lastspiel Bremswiderstand", 0),
    71: ("Schlupfkompensation %", 0), 72: ("Schlupfbegrenzung %", 0),
    73: ("Gleichstrombremsung %", 0), 74: ("Motor-Reduktionskurve", 0),
    75: ("Bremswiderstand Ohm", 0), 76: ("Pulsfrequenz", 0), 77: ("Regelungsprinzip", 0),
    78: ("Stromanhebung (Boost) %", 0), 79: ("Losbrechmoment %", 0),
    81: ("Motornennfrequenz Hz", 2), 82: ("Motornenndrehzahl 1/min", 0),
    83: ("Motornennstrom A", 1), 84: ("Motornennspannung V", 0), 85: ("Motornennleistung kW", 2),
    86: ("Motor-Strombegrenzung %", 0), 87: ("Motor-PTC", 0), 88: ("Autokalibrierung", 0),
    89: ("Statorwiderstand Ohm", 2), 91: ("Slave-Adresse", 0), 92: ("Baudrate", 0),
    93: ("Zeitüberwachung s", 0), 94: ("Nenn-Frequenz seriell Hz", 2), 95: ("USS-Kompatibilität", 0),
    101: ("Europa/USA", 0), 111: ("Umrichter-Nennleistung kW", 1), 121: ("EIN-Taste", 0),
    122: ("Richtungstaste", 0), 123: ("JOG-Taste", 0), 124: ("Pfeiltasten", 0),
    131: ("Frequenzsollwert Hz", 2), 132: ("Motorstrom A", 1), 133: ("Motordrehmoment %", 0),
    134: ("Zwischenkreisspannung V", 0), 135: ("Motordrehzahl 1/min", 0),
    201: ("PID-Modus", 0), 202: ("PID P", 1), 203: ("PID I", 2), 204: ("PID D", 1),
    205: ("PID Abtastintervall", 0), 206: ("PID Filter", 0), 207: ("PID I-Begrenzung %", 0),
    208: ("PID Sensortyp", 0), 210: ("Sensor-Messwert %", 2), 211: ("0%-Sollwert", 2),
    212: ("100%-Sollwert", 2), 220: ("Minimalfrequenzmodus", 0), 720: ("Sonder-E/A", 0),
    721: ("Analogeingang V", 2), 722: ("Analogausgang mA", 1), 723: ("Status DIN", 0),
    724: ("Relaissteuerung", 0), 910: ("Vorort/Fern", 0), 922: ("Software-Stand", 0),
    923: ("Anlagennummer", 0), 930: ("Letzter Fehler", 0), 931: ("Letzte Warnung", 0),
    971: ("EEPROM-Speicherung", 0),
}
#: Nur lesbar oder Istwerte: werden gesichert, aber nie zurückgeschrieben
READ_ONLY = {111, 131, 132, 133, 134, 135, 210, 721, 723, 922, 930, 931}
#: Nie automatisch schreiben (Werksreset, Autokalibrierung, Schnittstelle selbst)
NEVER_LOAD = READ_ONLY | {9, 88, 91, 92, 910, 944}


def label(pnu):
    return PARAMS.get(pnu, ("?", 0))[0]


def fmt(pnu, raw):
    dec = PARAMS.get(pnu, ("", 0))[1]
    if dec:
        return f"{raw / 10 ** dec:10.{dec}f}   (Rohwert {raw})"
    return f"{raw:7d}"


def make_master(args):
    trace = None
    if args.raw:
        def trace(direction, data):
            print(f"  {direction} {data.hex(' ') if data else '(nichts)'}", file=sys.stderr)
    if args.sim:
        port = uss.SimulatedInverter(addr=args.addr, params={
            p: 0 for p in PARAMS} | {13: 5000, 81: 5000, 91: args.addr, 92: 6, 910: 4, 922: 1})
    else:
        if not args.port:
            sys.exit("--port fehlt (z. B. /dev/ttyUSB0) oder --sim verwenden")
        port = uss.open_serial(args.port, args.baud, args.timeout)
    m = uss.UssMaster(port, addr=args.addr, retries=args.retries, trace=trace, rts=args.rts,
                      rts_guard=args.rts_guard / 1000.0, rts_kernel=not args.rts_soft)
    if args.rts and args.raw:
        print(f"  RTS-Umschaltung: {'Linux-Treiber (RS485-Modus)' if m.rts_kernel else 'Programm (Zeit)'}",
              file=sys.stderr)
    return m


def confirm(text, yes):
    if yes:
        return True
    answer = input(f"{text} [j/N] ").strip().lower()
    return answer in ("j", "ja", "y", "yes")


def cmd_ping(m, args):
    if args.loop:
        return ping_loop(m, args)
    r = m.poll()
    print(f"Antwort von Adresse {r.addr}: ZSW={r.zsw:04x} ({r.zsw_text()}), Istwert={r.hiw}")
    for pnu in (922, 910, 930, 931):
        try:
            print(f"P{pnu:03d} {label(pnu):28s} {m.read_param(pnu)}")
        except uss.UssError as e:
            print(f"P{pnu:03d} {label(pnu):28s} Fehler: {e}")


def ping_loop(m, args):
    """Dauerping: sendet weiter, auch wenn keine Antwort kommt (zum LED-Prüfen am Wandler)."""
    ok = bad = 0
    try:
        while True:
            try:
                r = m.poll()
                ok += 1
                print(f"OK    {ok:6d}/{ok + bad:<6d} ZSW={r.zsw:04x} Istwert={r.hiw}", flush=True)
            except uss.UssError as e:
                bad += 1
                print(f"FEHLER {bad:5d}/{ok + bad:<6d} {e}", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print(f"\n{ok} Antworten, {bad} ohne Antwort")


def loopback(args):
    """Schnittstelle ohne Umrichter prüfen: TxD und RxD am Stecker brücken (RS232: Pin 2-3)."""
    if not args.port:
        sys.exit("--port fehlt")
    port = uss.open_serial(args.port, args.baud, 0.5)
    port.reset_input_buffer()
    test = b"USS-LOOPBACK-1234"
    port.write(test)
    got = port.read(len(test))
    if got == test:
        print(f"OK: {args.port} sendet und empfängt ({got!r}).")
    elif got:
        sys.exit(f"Falsche Daten zurück: {got!r} – Baudrate/Störung?")
    else:
        sys.exit(f"Nichts zurück auf {args.port}: Brücke gesteckt? Richtiger Port? Im BIOS aktiv?")


def cmd_read(m, args):
    for pnu in args.pnu:
        try:
            print(f"P{pnu:03d} {label(pnu):28s} {fmt(pnu, m.read_param(pnu))}")
        except uss.UssError as e:
            print(f"P{pnu:03d} {label(pnu):28s} Fehler: {e}")


def cmd_dump(m, args):
    values = {}
    for pnu in sorted(PARAMS):
        try:
            values[pnu] = m.read_param(pnu)
            print(f"P{pnu:03d} {label(pnu):28s} {fmt(pnu, values[pnu])}")
        except uss.UssParameterError as e:
            print(f"P{pnu:03d} {label(pnu):28s} -- {e}")
    if args.file:
        data = {"adresse": args.addr,
                "zeit": time.strftime("%Y-%m-%d %H:%M:%S"),
                "parameter": {f"P{p:03d}": v for p, v in values.items()}}
        with open(args.file, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        print(f"{len(values)} Parameter gesichert in {args.file}")


def _write_checked(m, pnu, value, eeprom):
    back = m.write_param(pnu, value, eeprom=eeprom)
    now = m.read_param(pnu)
    ok = back == value and now == value
    print(f"P{pnu:03d} {label(pnu):28s} -> {value}  gelesen: {now}  {'OK' if ok else 'ABWEICHUNG'}")
    return ok


def cmd_write(m, args):
    pnu, value = args.pnu, args.value
    if pnu in READ_ONLY:
        sys.exit(f"P{pnu:03d} ist nur lesbar")
    old = m.read_param(pnu)
    where = "RAM + EEPROM" if args.eeprom else "nur RAM (weg nach Netz-Aus)"
    if not confirm(f"P{pnu:03d} {label(pnu)}: {old} -> {value} schreiben ({where})?", args.yes):
        sys.exit("abgebrochen")
    if not _write_checked(m, pnu, value, args.eeprom):
        sys.exit(1)


def cmd_load(m, args):
    with open(args.file, encoding="utf-8") as f:
        wanted = {int(k.lstrip("Pp")): int(v) for k, v in json.load(f)["parameter"].items()}
    diffs = []
    for pnu in sorted(wanted):
        if pnu in NEVER_LOAD:
            continue
        try:
            now = m.read_param(pnu)
        except uss.UssParameterError as e:
            print(f"P{pnu:03d} {label(pnu):28s} -- {e}")
            continue
        if now != wanted[pnu]:
            diffs.append((pnu, now, wanted[pnu]))
            print(f"P{pnu:03d} {label(pnu):28s} Umrichter {now:6d}  Datei {wanted[pnu]:6d}")
    if not diffs:
        print("Keine Unterschiede.")
        return
    if not args.apply:
        print(f"{len(diffs)} Unterschiede. Mit --apply schreiben.")
        return
    if not confirm(f"{len(diffs)} Parameter schreiben (EEPROM: {'ja' if args.eeprom else 'nein'})?",
                   args.yes):
        sys.exit("abgebrochen")
    failed = [p for p, _, v in diffs if not _write_checked(m, p, v, args.eeprom)]
    if failed:
        sys.exit(f"Abweichung bei {', '.join(f'P{p:03d}' for p in failed)}")


def cmd_status(m, args):
    while True:
        r = m.poll()
        line = f"ZSW={r.zsw:04x} Istwert={r.hiw:6d}  {r.zsw_text()}"
        if r.fault:
            try:
                line += f"  | letzter Fehler F{m.read_param(930):03d}"
            except uss.UssError:
                pass
        print(line, flush=True)
        if not args.loop:
            return
        time.sleep(args.interval)


def cmd_ack(m, args):
    r = m.acknowledge()
    print(f"Quittiert. ZSW={r.zsw:04x} ({r.zsw_text()})")
    print("Hinweis: Quittieren per USS wirkt nur bei P910 = 1, 3 oder 4.")


def cmd_run(m, args):
    if not args.allow_run:
        sys.exit("Spindel starten nur mit --allow-run (nur bei P910 = 1 wirksam, Spindel muss frei sein!)")
    hz = args.hz
    if not 0 <= hz <= 650:
        sys.exit("Frequenz 0..650 Hz")
    hsw = round(hz * 100)  # P095 = 2: absolut in 0,01 Hz
    stw = uss.STW_RUN_LEFT if args.left else uss.STW_RUN_RIGHT
    if not confirm(f"Motor mit {hz} Hz ({'links' if args.left else 'rechts'}) für {args.time:.0f} s starten?", args.yes):
        sys.exit("abgebrochen")
    try:
        m.set_command(stw, hsw)
        end = time.time() + args.time
        while time.time() < end:
            r = m.poll()
            print(f"ZSW={r.zsw:04x} Istwert={r.hiw:6d}  {r.zsw_text()}", flush=True)
            if r.fault:
                break
            time.sleep(0.2)
    finally:
        r = m.set_command(uss.STW_STOP, 0)
        print(f"Stopp gesendet. ZSW={r.zsw:04x}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", help="serielle Schnittstelle, z. B. /dev/ttyUSB0")
    p.add_argument("--baud", type=int, default=9600, help="Baudrate (P092: 6 = 9600, 7 = 19200)")
    p.add_argument("--addr", type=int, default=1, help="Slave-Adresse (P091)")
    p.add_argument("--timeout", type=float, default=0.2, help="Antwortzeit in s")
    p.add_argument("--retries", type=int, default=3)
    p.add_argument("--raw", action="store_true", help="Telegramme hexadezimal ausgeben")
    p.add_argument("--rts", choices=("high", "low"),
                   help="Senderichtung per RTS schalten (RS232/RS485-Wandler ohne Automatik): "
                        "RTS beim Senden high bzw. low")
    p.add_argument("--rts-guard", type=float, default=0.2,
                   help="ms nach dem letzten Zeichen, bevor RTS auf Empfang geht (Standard 0,2)")
    p.add_argument("--rts-soft", action="store_true",
                   help="RTS immer vom Programm schalten, nicht vom Linux-Treiber")
    p.add_argument("--sim", action="store_true", help="simulierter Umrichter statt Hardware")
    p.add_argument("--yes", action="store_true", help="ohne Rückfrage")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("ping", help="Verbindung prüfen, Software-Stand und letzte Fehler lesen")
    s.add_argument("--loop", action="store_true", help="Dauerping, läuft auch ohne Antwort weiter (Strg+C)")
    s.add_argument("--interval", type=float, default=0.3)
    sub.add_parser("loopback", help="Schnittstelle ohne Umrichter testen (TxD/RxD gebrückt)")
    s = sub.add_parser("read", help="Parameter lesen")
    s.add_argument("pnu", type=int, nargs="+")
    s = sub.add_parser("dump", help="alle Parameter lesen und optional als JSON sichern")
    s.add_argument("--file")
    s = sub.add_parser("write", help="einen Parameter schreiben (Rohwert)")
    s.add_argument("pnu", type=int)
    s.add_argument("value", type=int)
    s.add_argument("--eeprom", action="store_true", help="dauerhaft speichern")
    s = sub.add_parser("load", help="JSON-Sicherung vergleichen und mit --apply schreiben")
    s.add_argument("file")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--eeprom", action="store_true")
    s = sub.add_parser("status", help="Zustandswort und Istwert")
    s.add_argument("--loop", action="store_true")
    s.add_argument("--interval", type=float, default=0.5)
    sub.add_parser("ack", help="Störung quittieren")
    s = sub.add_parser("run", help="Spindel kurz drehen lassen (nur P910 = 1)")
    s.add_argument("hz", type=float)
    s.add_argument("--time", type=float, default=5.0, help="Laufzeit in s")
    s.add_argument("--left", action="store_true")
    s.add_argument("--allow-run", action="store_true")

    args = p.parse_args(argv)
    if args.cmd == "loopback":
        return loopback(args)
    m = make_master(args)
    try:
        globals()[f"cmd_{args.cmd}"](m, args)
    except uss.UssError as e:
        sys.exit(f"USS-Fehler: {e}")


if __name__ == "__main__":
    main()
