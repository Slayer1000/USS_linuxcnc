"""USS-Protokoll für Siemens MICRO MASTER / MIDI MASTER der Baureihe 6SE31/6SE32 (MM3-Generation).

Telegrammaufbau (RS485, 8 Datenbits, gerade Parität, 1 Stoppbit):

    STX(02h) LGE ADR | PKE IND PWE | STW/ZSW HSW/HIW | BCC

- LGE zählt ADR, Nutzdaten und BCC (bei 3 PKW + 2 PZD Wörtern: 12).
- ADR: Bit 0-4 Slave-Adresse (P091), Bit 5 Broadcast, Bit 6 Spiegeltelegramm.
- BCC: XOR über alle vorherigen Bytes einschließlich STX.
- PKE: Bit 12-15 Auftrags-/Antwortkennung (AK), Bit 0-10 Parameternummer (PNU).
- PKW hat bei dieser Gerätegeneration nur 3 Wörter, Parameterwerte sind also 16 Bit breit.

Das Modul hat keine Abhängigkeit von LinuxCNC. Die serielle Schnittstelle wird als Objekt mit
read(n)/write(b)/reset_input_buffer() übergeben, damit Tests einen simulierten Umrichter benutzen
können; Konsolenwerkzeug und HAL-Komponente verwenden denselben Code.
"""

import struct
import time
from dataclasses import dataclass

STX = 0x02
PKW_WORDS = 3
PZD_WORDS = 2
NET_BYTES = 2 * (PKW_WORDS + PZD_WORDS)
LGE = NET_BYTES + 2  # ADR + Nutzdaten + BCC
FRAME_LEN = LGE + 2  # + STX + LGE

# Auftragskennungen (Master -> Umrichter)
AK_NONE = 0
AK_READ = 1
AK_WRITE = 2  # Wert ändern (RAM)
AK_WRITE_EEPROM = 14  # Wert ändern (RAM und EEPROM)

# Antwortkennungen (Umrichter -> Master)
RK_NONE = 0
RK_WORD = 1
RK_DWORD = 2
RK_ERROR = 7
RK_NO_RIGHTS = 8

PKW_ERRORS = {
    0: "Parameter nicht vorhanden",
    1: "Parameter nur lesbar",
    2: "Wert außerhalb der Grenzen",
    3: "Index falsch",
    5: "Datentyp falsch",
    17: "Auftrag im aktuellen Umrichterzustand nicht ausführbar",
}

# Steuerwort-Bits (STW)
STW_ON = 1 << 0  # EIN / AUS1
STW_NO_OFF2 = 1 << 1  # 0 = AUS2 (Austrudeln)
STW_NO_OFF3 = 1 << 2  # 0 = AUS3 (Schnellhalt)
STW_PULSE_ENABLE = 1 << 3
STW_RFG_ENABLE = 1 << 4  # Hochlaufgeber freigeben
STW_RFG_START = 1 << 5
STW_SETPOINT_ENABLE = 1 << 6
STW_FAULT_ACK = 1 << 7  # Flanke 0->1 quittiert
STW_CONTROL_VALID = 1 << 10  # 0 = Umrichter ignoriert STW/HSW
STW_RIGHT = 1 << 11
STW_LEFT = 1 << 12

#: Steuerwort, das der Umrichter ignoriert (Bit 10 = 0). Für reine Parameterzugriffe.
STW_IGNORED = 0x0000
#: Betriebsbereit, aber nicht EIN: alle Freigaben gesetzt, Bit 0 = 0 -> Rampe runter (AUS1).
STW_STOP = 0x047E
STW_RUN_RIGHT = 0x047F | STW_RIGHT
STW_RUN_LEFT = 0x047F | STW_LEFT

# Zustandswort-Bits (ZSW), Siemens-Standardbelegung
ZSW_BITS = {
    0: "einschaltbereit",
    1: "betriebsbereit",
    2: "Betrieb freigegeben",
    3: "Störung",
    4: "kein AUS2",
    5: "kein AUS3",
    6: "Einschaltsperre",
    7: "Warnung",
    8: "Soll/Ist im Toleranzbereich",
    9: "Führung gefordert",
    10: "Frequenz erreicht",
}


class UssError(Exception):
    """Kommunikations- oder Protokollfehler."""


class UssParameterError(UssError):
    """Umrichter hat einen Parameterauftrag abgelehnt."""

    def __init__(self, pnu, code, text):
        super().__init__(f"P{pnu:03d}: {text}")
        self.pnu = pnu
        self.code = code


@dataclass
class Reply:
    addr: int
    rk: int  # Antwortkennung
    pnu: int
    ind: int
    pwe: int
    zsw: int
    hiw: int
    raw: bytes

    def zsw_text(self):
        return ", ".join(t for b, t in ZSW_BITS.items() if self.zsw & (1 << b)) or "-"

    @property
    def fault(self):
        return bool(self.zsw & (1 << 3))


def bcc(data):
    x = 0
    for b in data:
        x ^= b
    return x


def build_frame(addr, ak=AK_NONE, pnu=0, ind=0, pwe=0, stw=STW_IGNORED, hsw=0):
    """Telegramm Master -> Umrichter bauen."""
    if not 0 <= addr <= 31:
        raise ValueError("Slave-Adresse 0..31")
    if not 0 <= pnu <= 0x7FF:
        raise ValueError("Parameternummer 0..2047")
    if not 0 <= ak <= 15:
        raise ValueError("Auftragskennung 0..15")
    pke = (ak << 12) | pnu
    body = struct.pack(">BBB5H", STX, LGE, addr & 0x1F, pke, ind & 0xFFFF, pwe & 0xFFFF,
                       stw & 0xFFFF, hsw & 0xFFFF)
    return body + bytes([bcc(body)])


def parse_frame(frame):
    """Antworttelegramm prüfen und zerlegen."""
    if len(frame) != FRAME_LEN:
        raise UssError(f"Antwort hat {len(frame)} statt {FRAME_LEN} Bytes: {frame.hex(' ')}")
    if frame[0] != STX:
        raise UssError(f"Ungültiges Startzeichen {frame[0]:02x}")
    if frame[1] != LGE:
        raise UssError(f"Ungültige Länge LGE={frame[1]}")
    if bcc(frame[:-1]) != frame[-1]:
        raise UssError(f"Prüfsummenfehler: {frame.hex(' ')}")
    addr = frame[2] & 0x1F
    pke, ind, pwe, zsw, hiw = struct.unpack(">5H", frame[3:3 + NET_BYTES])
    return Reply(addr=addr, rk=pke >> 12, pnu=pke & 0x7FF, ind=ind, pwe=pwe, zsw=zsw, hiw=hiw,
                 raw=bytes(frame))


def open_serial(port, baud=9600, timeout=0.2):
    """Serielle Schnittstelle für USS öffnen (pyserial)."""
    import serial  # erst hier, damit Tests und Simulation ohne pyserial laufen

    return serial.Serial(port, baudrate=baud, bytesize=8, parity=serial.PARITY_EVEN,
                         stopbits=1, timeout=timeout)


class UssMaster:
    """Einfacher USS-Master für einen Umrichter."""

    def __init__(self, port, addr=1, retries=3, trace=None, rts=None, rts_guard=0.0002, rts_kernel=True):
        self.port = port
        self.addr = addr
        self.retries = retries
        self.trace = trace  # Funktion(richtung, bytes) für Rohdaten-Ausgabe
        # Richtungsumschaltung per RTS für RS232/RS485-Wandler ohne Automatik:
        # None = nicht anfassen, "high" = RTS beim Senden 1, "low" = RTS beim Senden 0
        self.rts = rts
        self.rts_guard = rts_guard  # Sicherheitszeit nach dem letzten Stoppbit (s)
        self.rts_kernel = False
        if rts:
            self.port.rts = rts != "high"  # Ruhezustand = Empfangen
            self.rts_kernel = rts_kernel and self._try_kernel_rs485()
        self.stw = STW_IGNORED
        self.hsw = 0

    def _try_kernel_rs485(self):
        """RTS-Umschaltung vom Linux-Treiber machen lassen (TIOCSRS485), falls er das kann.
        Das ist am genauesten. Geht es nicht, schaltet _send RTS selbst nach Zeit um."""
        try:
            import serial.rs485
            high = self.rts == "high"
            self.port.rs485_mode = serial.rs485.RS485Settings(
                rts_level_for_tx=high, rts_level_for_rx=not high,
                delay_before_tx=0.0, delay_before_rx=0.0)
            return True
        except Exception:
            try:
                self.port.rs485_mode = None
            except Exception:
                pass
            return False

    def _send(self, frame):
        if not self.rts or self.rts_kernel:
            self.port.write(frame)
            return
        # Nicht auf tcdrain/flush warten: das kommt unter Linux oft erst Millisekunden später zurück,
        # und der Umrichter antwortet sofort. Stattdessen die Sendezeit ausrechnen
        # (11 Bit je Zeichen: Start, 8 Daten, Parität, Stopp) und genau dann umschalten.
        baud = getattr(self.port, "baudrate", 9600) or 9600
        t_end = len(frame) * 11.0 / baud + self.rts_guard
        self.port.rts = self.rts == "high"
        t0 = time.perf_counter()
        self.port.write(frame)
        rest = t_end - (time.perf_counter() - t0)
        if rest > 0.002:
            time.sleep(rest - 0.0015)
        while time.perf_counter() - t0 < t_end:
            pass
        self.port.rts = self.rts != "high"

    def _read_frame(self):
        """Antwort lesen; Störbytes vor dem Startzeichen (z. B. beim Umschalten des Wandlers) überspringen."""
        junk = b""
        while True:
            b = self.port.read(1)
            if not b:
                return junk  # leer oder nur Störbytes -> Fehler beim Auswerten
            if b[0] == STX:
                break
            junk += b
            if len(junk) > 3 * FRAME_LEN:
                return junk
        return b + self._read_exact(FRAME_LEN - 1)

    def _read_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.port.read(n - len(buf))
            if not chunk:
                break
            buf += chunk
        return buf

    def transact(self, ak=AK_NONE, pnu=0, ind=0, pwe=0):
        """Ein Telegramm senden und die Antwort lesen; bei Übertragungsfehlern wiederholen."""
        frame = build_frame(self.addr, ak, pnu, ind, pwe, self.stw, self.hsw)
        last = None
        for _ in range(max(1, self.retries)):
            self.port.reset_input_buffer()
            if self.trace:
                self.trace(">", frame)
            self._send(frame)
            raw = self._read_frame()
            if self.trace:
                self.trace("<", raw)
            if not raw:
                last = UssError("Keine Antwort (Adresse, Baudrate, Verdrahtung A/B, P091/P092 prüfen)")
                continue
            try:
                reply = parse_frame(raw)
            except UssError as e:
                last = e
                time.sleep(0.05)
                continue
            if reply.addr != self.addr:
                last = UssError(f"Antwort von Adresse {reply.addr} statt {self.addr}")
                continue
            return reply
        raise last

    def _pkw(self, ak, pnu, ind=0, pwe=0):
        r = self.transact(ak, pnu, ind, pwe)
        if r.rk == RK_ERROR:
            raise UssParameterError(pnu, r.pwe, PKW_ERRORS.get(r.pwe, f"Fehlernummer {r.pwe}"))
        if r.rk == RK_NO_RIGHTS:
            raise UssParameterError(pnu, None, "keine Schreibrechte (P910 und P009 prüfen)")
        # Die erste Antwort kann noch zum vorigen Auftrag gehören -> PNU vergleichen
        if r.pnu != pnu and ak != AK_NONE:
            r = self.transact(ak, pnu, ind, pwe)
            if r.pnu != pnu:
                raise UssError(f"Antwort zu P{r.pnu:03d} statt P{pnu:03d}")
        return r

    def read_param(self, pnu, ind=0):
        """Parameterwert als Rohwert (16 Bit) lesen."""
        return self._pkw(AK_READ, pnu, ind).pwe

    def write_param(self, pnu, value, eeprom=False, ind=0):
        """Parameterwert als Rohwert schreiben; gibt den zurückgemeldeten Wert zurück."""
        if not 0 <= value <= 0xFFFF:
            raise ValueError("Rohwert 0..65535")
        return self._pkw(AK_WRITE_EEPROM if eeprom else AK_WRITE, pnu, ind, value).pwe

    def poll(self):
        """Nur Prozessdaten austauschen (ZSW und Istwert)."""
        return self.transact(AK_NONE)

    def acknowledge(self):
        """Störung quittieren: Flanke auf STW Bit 7 (nur bei P910 = 1, 3 oder 4 wirksam)."""
        before = self.stw
        base = STW_STOP  # nie mit EIN quittieren: Antrieb läuft danach nicht von selbst an
        try:
            self.stw = base & ~STW_FAULT_ACK
            self.poll()
            self.stw = base | STW_FAULT_ACK
            self.poll()
            self.stw = base & ~STW_FAULT_ACK
            self.poll()
        finally:
            self.stw = before  # danach wieder wie vorher (bei reinem Lesen: Steuerwort ignoriert)
        return self.poll()

    def set_command(self, stw, hsw):
        self.stw = stw & 0xFFFF
        self.hsw = hsw & 0xFFFF
        return self.poll()


class SimulatedInverter:
    """Simulierter Umrichter als serielle Gegenstelle, für Tests und Trockenübungen ohne Hardware."""

    def __init__(self, addr=1, params=None, read_only=(0, 922, 930, 931)):
        self.addr = addr
        self.params = dict(params or {})
        self.eeprom = {}
        self.read_only = set(read_only)
        self.zsw = 0b0000_0110_0011_0011
        self.freq = 0
        self._out = b""
        self.frames = []
        self.controlled = False  # erst ein EIN-Befehl per USS übernimmt Frequenz und Laufzustand

    # pyserial-ähnliche Schnittstelle
    def reset_input_buffer(self):
        self._out = b""

    def write(self, data):
        self.frames.append(bytes(data))
        try:
            req = parse_frame(bytes(data))
        except UssError:
            return len(data)
        if req.addr != self.addr:
            return len(data)
        ak, pnu, pwe = req.rk, req.pnu, req.pwe
        rk, val = RK_NONE, 0
        if ak == AK_READ:
            if pnu in self.params:
                rk, val = RK_WORD, self.params[pnu]
            else:
                rk, val = RK_ERROR, 0
        elif ak in (AK_WRITE, AK_WRITE_EEPROM):
            if pnu not in self.params:
                rk, val = RK_ERROR, 0
            elif pnu in self.read_only:
                rk, val = RK_ERROR, 1
            else:
                self.params[pnu] = pwe
                if ak == AK_WRITE_EEPROM:
                    self.eeprom[pnu] = pwe
                rk, val = RK_WORD, pwe
        stw = req.zsw  # im Anfragetelegramm stehen an dieser Stelle STW und HSW
        if stw & STW_CONTROL_VALID:  # sonst ignoriert der Umrichter das Steuerwort
            if stw & STW_FAULT_ACK:
                self.zsw &= ~(1 << 3)
            if self.controlled or stw & STW_ON:
                self.controlled = True
                self.freq = req.hiw if stw & STW_ON else 0
                self.zsw = (self.zsw | (1 << 2)) if stw & STW_ON else (self.zsw & ~(1 << 2))
        body = struct.pack(">BBB5H", STX, LGE, self.addr, (rk << 12) | pnu, req.ind, val,
                           self.zsw, self.freq)
        self._out = body + bytes([bcc(body)])
        return len(data)

    def read(self, n):
        out, self._out = self._out[:n], self._out[n:]
        return out
