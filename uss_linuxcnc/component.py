"""HAL-Komponente ``uss-vfd``: Siemens MICRO MASTER / MIDI MASTER (6SE31/6SE32) per USS.

Liest zyklisch Zustand, Ausgangsfrequenz, Strom, Moment, Zwischenkreisspannung, Störung/Warnung und
die wichtigsten Parameter und legt sie auf HAL-Pins.

Ohne ``--control`` wird nur gelesen: Das Steuerwort geht mit Bit 10 = 0 raus, der Umrichter
ignoriert es (Umrichter P910 = 4). Einzige Ausnahme ist ``fault-reset`` (steigende Flanke quittiert).

Mit ``--control`` (Umrichter P910 = 1, P006 = 0) steuert die Komponente die Spindel: ``enable``
(z. B. spindle.0.on) und ``speed-cmd-rpm`` (z. B. spindle.0.speed-out, Vorzeichen = Richtung) gehen
mit jedem Telegramm als Steuerwort (EIN rechts/links bzw. AUS1 = Rampe runter) und Frequenzsollwert
(P095 = 2: absolut in 0,01 Hz) an den Umrichter. Bricht die Verbindung ab, schaltet der Umrichter
nach P093 Sekunden mit F008 ab.

Fehlt der Adapter oder antwortet der Umrichter nicht, läuft die Komponente weiter (``comm-ok`` = 0)
und versucht es alle paar Sekunden neu. LinuxCNC startet also auch ohne Umrichter.

    loadusr -Wn uss-vfd uss_vfd --port /dev/ttyUSB0 --control
"""

import argparse
import math
import time

from . import protocol as uss

# Istwerte, reihum je Telegramm gelesen: Parameter -> (Pin, Teiler)
ACTUALS = {132: ("current-a", 10.0), 133: ("torque-pct", 1.0), 134: ("dcbus-v", 1.0), 135: ("speed-inv-rpm", 1.0)}
# Parameter, beim Start und dann alle PARAM_EVERY Sekunden gelesen: Parameter -> (Pin, Teiler)
PARAMS = {
    2: ("p-ramp-up-s", 10.0), 3: ("p-ramp-down-s", 10.0), 12: ("p-fmin-hz", 100.0), 13: ("p-fmax-hz", 100.0),
    76: ("p-pulse-mode", 1.0), 77: ("p-control-mode", 1.0), 78: ("p-boost-pct", 1.0), 79: ("p-boost-start-pct", 1.0),
    81: ("p-rated-freq-hz", 100.0), 82: ("p-rated-speed-rpm", 1.0), 83: ("p-rated-current-a", 10.0),
    84: ("p-rated-voltage-v", 1.0), 85: ("p-rated-power-kw", 100.0), 86: ("p-current-limit-pct", 1.0),
    111: ("p-inverter-kw", 100.0), 910: ("p-remote-mode", 1.0), 922: ("p-software", 1.0),
}
PARAM_EVERY = 30.0
FAULT_EVERY = 1.0
RETRY_EVERY = 3.0

# Zustandswort-Bits -> Pins
ZSW_PINS = {"ready": 1, "running": 2, "fault": 3, "warning": 7, "at-speed": 8}


class Values:
    """Pin-Speicher ohne HAL (für --sim ohne LinuxCNC und für Tests)."""

    def __init__(self):
        self.v = {}

    def newpin(self, name, typ, direction):
        self.v[name] = 0

    def __getitem__(self, k):
        return self.v[k]

    def __setitem__(self, k, val):
        self.v[k] = val

    def ready(self):
        pass


def make_component(name, use_hal=True):
    if use_hal:
        import hal

        c = hal.component(name)
        F, B, S = hal.HAL_FLOAT, hal.HAL_BIT, hal.HAL_S32
        OUT, IN = hal.HAL_OUT, hal.HAL_IN
    else:
        c = Values()
        F = B = S = OUT = IN = None
    for p in ("freq-hz", "speed-rpm", "speed-inv-rpm", "current-a", "torque-pct", "dcbus-v", "power-kw",
              "load-pct", "power-pct"):
        c.newpin(p, F, OUT)
    for p, _ in PARAMS.values():
        c.newpin(p, F, OUT)
    for p in list(ZSW_PINS) + ["comm-ok"]:
        c.newpin(p, B, OUT)
    for p in ("fault-code", "warning-code", "comm-errors", "status-word"):
        c.newpin(p, S, OUT)
    c.newpin("fault-reset", B, IN)
    c.newpin("pole-pairs", S, IN)
    c.newpin("enable", B, IN)
    c.newpin("speed-cmd-rpm", F, IN)
    c.newpin("freq-cmd-hz", F, OUT)
    c.newpin("control", B, OUT)
    c.ready()
    return c


class Poller:
    """Ein Zyklus pro Aufruf von ``step()``; trennt Protokoll und HAL, damit es testbar bleibt."""

    def __init__(self, comp, open_port, addr=1, pole_pairs=2, clock=time.monotonic, control=False, rts=None):
        self.rts = rts
        self.c, self.open_port, self.addr, self.clock = comp, open_port, addr, clock
        self.control = control
        self.c["pole-pairs"] = pole_pairs
        self.c["control"] = control
        self.m = None
        self.next_retry = 0.0
        self.next_params = 0.0
        self.next_fault = 0.0
        self.idx = 0
        self.errors = 0
        self.last_reset = False
        self.params = {}
        self.blocked = False  # nach einer Störung erst wieder starten, wenn enable einmal 0 war

    # -- Verbindung
    def _connect(self):
        now = self.clock()
        if now < self.next_retry:
            return False
        self.next_retry = now + RETRY_EVERY
        try:
            self.m = uss.UssMaster(self.open_port(), addr=self.addr, retries=2, rts=self.rts)
            self._command()
            self.m.poll()
        except Exception:
            self._lost()
            return False
        self.next_params = 0.0
        return True

    def _lost(self):
        if self.m is not None:
            try:
                self.m.port.close()
            except Exception:
                pass
        self.m = None
        self.c["comm-ok"] = False
        self.errors += 1
        self.c["comm-errors"] = self.errors

    # -- Werte
    def _status(self, r):
        self.c["comm-ok"] = True
        self.c["status-word"] = r.zsw
        for pin, bit in ZSW_PINS.items():
            self.c[pin] = bool(r.zsw & (1 << bit))
        f = r.hiw / 100.0  # P095 = 2: Istfrequenz absolut in 0,01 Hz
        self.c["freq-hz"] = f
        pp = max(1, int(self.c["pole-pairs"] or 2))
        self.c["speed-rpm"] = f * 60.0 / pp

    def _derived(self):
        rated_i = self.params.get(83, 0)
        rated_p = self.params.get(85, 0)
        rated_f = self.params.get(81, 0)
        i = self.c["current-a"]
        self.c["load-pct"] = 100.0 * i / rated_i if rated_i else 0.0
        # Moment in % des Nennmoments; Leistung wächst mit der Frequenz bis zur Nennfrequenz (P081)
        f = abs(self.c["freq-hz"])
        p = self.c["torque-pct"] / 100.0 * rated_p * (f / rated_f if rated_f else 0.0)
        p = max(0.0, p) if math.isfinite(p) else 0.0
        self.c["power-kw"] = p
        self.c["power-pct"] = 100.0 * p / rated_p if rated_p else 0.0

    def _command(self):
        """Steuerwort und Frequenzsollwert aus enable/speed-cmd-rpm (nur mit --control)."""
        if not self.control:
            return
        pp = max(1, int(self.c["pole-pairs"] or 2))
        rpm = float(self.c["speed-cmd-rpm"] or 0.0)
        fmax = self.params.get(13) or 400.0
        if self.c["fault"] or not self.c["comm-ok"]:
            self.blocked = True
        if not self.c["enable"]:
            self.blocked = False
        hz = min(abs(rpm) * pp / 60.0, fmax) if math.isfinite(rpm) else 0.0
        if self.c["enable"] and hz > 0 and not self.blocked:
            stw = uss.STW_RUN_LEFT if rpm < 0 else uss.STW_RUN_RIGHT
        else:
            stw, hz = uss.STW_STOP, 0.0
        self.c["freq-cmd-hz"] = hz if rpm >= 0 else -hz
        self.m.stw, self.m.hsw = stw, int(round(hz * 100))

    def _read(self, pnu, div):
        self._command()
        r = self.m.transact(uss.AK_READ, pnu)
        self._status(r)
        if r.rk == uss.RK_WORD and r.pnu == pnu:
            v = r.pwe - 0x10000 if (pnu == 133 and r.pwe & 0x8000) else r.pwe
            return v / div
        return None

    def step(self):
        if self.m is None and not self._connect():
            return
        try:
            now = self.clock()
            self._command()
            # Quittieren auf steigende Flanke
            rst = bool(self.c["fault-reset"])
            if rst and not self.last_reset:
                self.m.acknowledge()
            self.last_reset = rst
            if now >= self.next_params:
                for pnu, (pin, div) in PARAMS.items():
                    v = self._read(pnu, div)
                    if v is not None:
                        self.params[pnu] = v
                        self.c[pin] = v
                self.next_params = now + PARAM_EVERY
            if now >= self.next_fault:
                for pnu, pin in ((930, "fault-code"), (931, "warning-code")):
                    v = self._read(pnu, 1)
                    if v is not None:
                        self.c[pin] = int(v)
                self.next_fault = now + FAULT_EVERY
            pnu = list(ACTUALS)[self.idx % len(ACTUALS)]
            self.idx += 1
            pin, div = ACTUALS[pnu]
            v = self._read(pnu, div)
            if v is not None:
                self.c[pin] = v
            self._derived()
        except Exception:
            self._lost()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--addr", type=int, default=1)
    ap.add_argument("--pole-pairs", type=int, default=2, help="Polpaare des Motors (4-polig = 2)")
    ap.add_argument("--name", default="uss-vfd", help="Name der HAL-Komponente")
    ap.add_argument("--sim", action="store_true", help="simulierter Umrichter")
    ap.add_argument("--no-hal", action="store_true", help="ohne HAL, Werte auf der Konsole ausgeben")
    ap.add_argument("--control", action="store_true",
                    help="Spindel per USS steuern (Umrichter P910 = 1, P006 = 0); sonst nur lesen")
    ap.add_argument("--rts", choices=("high", "low"),
                    help="Senderichtung per RTS schalten (RS232/RS485-Wandler ohne Automatik)")
    args = ap.parse_args(argv)

    if args.sim:
        sim = SimDrive(args.addr)

        def open_port():
            return sim
    else:
        def open_port():
            return uss.open_serial(args.port, args.baud, timeout=0.1)

    comp = make_component(args.name, use_hal=not args.no_hal)
    poller = Poller(comp, open_port, args.addr, args.pole_pairs, control=args.control, rts=args.rts)
    last_print = 0.0
    try:
        while True:
            poller.step()
            if args.sim:
                sim.tick()
                time.sleep(0.03)
            elif poller.m is None:
                time.sleep(0.2)
            if args.no_hal and time.monotonic() - last_print > 0.5:
                last_print = time.monotonic()
                v = comp.v
                print(f"{'OK ' if v['comm-ok'] else '-- '} {v['freq-hz']:7.2f} Hz {v['speed-rpm']:7.0f} 1/min "
                      f"{v['current-a']:5.1f} A {v['torque-pct']:4.0f} % {v['power-kw']:5.2f} kW "
                      f"ZK {v['dcbus-v']:4.0f} V  F{v['fault-code']:03d}", flush=True)
    except KeyboardInterrupt:
        pass


class SimDrive(uss.SimulatedInverter):
    """Simulierter Umrichter (Beispielparameter einer 11-kW-Frässpindel), fährt eine Spindel hoch und runter."""

    def __init__(self, addr=1):
        params = {2: 80, 3: 50, 12: 0, 13: 40000, 76: 4, 77: 0, 78: 0, 79: 7, 81: 37000, 82: 8500, 83: 310,
                  84: 350, 85: 1100, 86: 110, 111: 1850, 910: 4, 922: 5180, 930: 2, 931: 0,
                  132: 0, 133: 0, 134: 575, 135: 0}
        super().__init__(addr=addr, params=params)
        self.t0 = time.monotonic()

    def tick(self):
        t = (time.monotonic() - self.t0) % 40.0
        # 0-8 s hochfahren, 8-25 s 12000 1/min mit wechselnder Last, 25-30 s runter, 30-40 s Stillstand
        if t < 8:
            f = 400.0 * t / 8
        elif t < 25:
            f = 400.0
        elif t < 30:
            f = 400.0 * (30 - t) / 5
        else:
            f = 0.0
        load = 0.35 + 0.3 * max(0.0, math.sin((t - 8) * 0.7)) if 8 <= t < 25 else (0.6 if t < 8 else 0.0)
        self.freq = int(f * 100)
        self.params[132] = int(10 * (6 + 22 * load)) if f > 0 else 0
        self.params[133] = int(100 * load) if f > 0 else 0
        self.params[135] = int(f * 8500 / 370)
        self.zsw = 0x0333 | ((1 << 2) if f > 0 else 0) | ((1 << 8) if 8 <= t < 25 else 0)


if __name__ == "__main__":
    main()
