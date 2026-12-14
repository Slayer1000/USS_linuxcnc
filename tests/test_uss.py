"""USS-Protokoll, Konsolenwerkzeug und HAL-Komponente gegen den simulierten Umrichter."""

import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from uss_linuxcnc import protocol as uss  # noqa: E402

TOOL = os.path.join(os.path.dirname(__file__), "..", "bin", "uss_tool")


def test_frame_layout():
    f = uss.build_frame(1, uss.AK_READ, 13)
    assert len(f) == uss.FRAME_LEN == 14
    assert f[:3] == bytes([0x02, 12, 0x01])
    assert f[3:5] == bytes([0x10, 0x0D])  # AK 1, PNU 13
    x = 0
    for b in f[:-1]:
        x ^= b
    assert f[-1] == x


def test_parse_rejects_bad_checksum():
    f = bytearray(uss.build_frame(1))
    f[-1] ^= 0xFF
    with pytest.raises(uss.UssError, match="Prüfsumme"):
        uss.parse_frame(bytes(f))


def test_read_write_roundtrip():
    sim = uss.SimulatedInverter(addr=3, params={13: 5000, 922: 7})
    m = uss.UssMaster(sim, addr=3)
    assert m.read_param(13) == 5000
    assert m.write_param(13, 40000, eeprom=True) == 40000
    assert sim.params[13] == 40000 and sim.eeprom[13] == 40000
    with pytest.raises(uss.UssParameterError, match="nur lesbar"):
        m.write_param(922, 1)
    with pytest.raises(uss.UssParameterError, match="nicht vorhanden"):
        m.read_param(500)


def test_wrong_address_gives_no_answer():
    m = uss.UssMaster(uss.SimulatedInverter(addr=1, params={13: 1}), addr=2, retries=1)
    with pytest.raises(uss.UssError, match="Keine Antwort"):
        m.read_param(13)


def test_read_only_access_leaves_drive_alone():
    sim = uss.SimulatedInverter(addr=1, params={13: 1})
    uss.UssMaster(sim, addr=1).read_param(13)
    stw = int.from_bytes(sim.frames[-1][9:11], "big")
    assert not stw & uss.STW_CONTROL_VALID


def test_run_and_ack():
    sim = uss.SimulatedInverter(addr=1)
    m = uss.UssMaster(sim, addr=1)
    r = m.set_command(uss.STW_RUN_RIGHT, 40000)
    assert r.hiw == 40000
    sim.zsw |= 1 << 3
    assert not m.acknowledge().fault
    assert m.set_command(uss.STW_STOP, 0).hiw == 0


def run_tool(*args):
    return subprocess.run([sys.executable, TOOL, "--sim", "--yes", *args], capture_output=True,
                          text=True, check=False)


def test_tool_dump_and_load(tmp_path):
    out = tmp_path / "p.json"
    r = run_tool("dump", "--file", str(out))
    assert r.returncode == 0, r.stderr
    data = json.loads(out.read_text())
    assert data["parameter"]["P013"] == 5000
    data["parameter"]["P013"] = 40000
    out.write_text(json.dumps(data))
    r = run_tool("load", str(out))
    assert "P013" in r.stdout and "--apply" in r.stdout


def test_tool_run_needs_flag():
    r = run_tool("run", "100")
    assert r.returncode != 0 and "--allow-run" in r.stderr


# ----------------------------------------------------------------- HAL-Komponente cyclo-uss
from uss_linuxcnc import component as vfd  # noqa: E402


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_poller_reads_values_and_params():
    sim = vfd.SimDrive()
    sim.freq, sim.zsw = 40000, 0x0337 | (1 << 8)
    sim.params.update({132: 155, 133: 50, 134: 575})
    comp = vfd.make_component("t", use_hal=False)
    clock = _Clock()
    p = vfd.Poller(comp, lambda: sim, clock=clock)
    for _ in range(6):
        p.step()
    v = comp.v
    assert v["comm-ok"] and v["running"] and v["at-speed"] and not v["fault"]
    assert v["freq-hz"] == 400.0 and v["speed-rpm"] == 12000.0
    assert v["current-a"] == 15.5 and v["torque-pct"] == 50 and v["dcbus-v"] == 575
    assert v["p-ramp-up-s"] == 8.0 and v["p-fmax-hz"] == 400.0 and v["p-rated-current-a"] == 31.0
    assert v["p-inverter-kw"] == 18.5 and v["fault-code"] == 2
    assert v["load-pct"] == pytest.approx(50.0)
    # 50 % Moment bei 400 Hz (> Nennfrequenz 370 Hz): 0,5 * 11 kW * 400/370
    assert v["power-kw"] == pytest.approx(0.5 * 11 * 400 / 370)
    # Lesen lässt den Umrichter in Ruhe: Steuerwort-Bit 10 nie gesetzt
    assert all(not int.from_bytes(f[9:11], "big") & uss.STW_CONTROL_VALID for f in sim.frames)


def test_poller_fault_reset_and_lost_connection():
    sim = vfd.SimDrive()
    sim.zsw |= 1 << 3
    comp = vfd.make_component("t", use_hal=False)
    clock = _Clock()
    p = vfd.Poller(comp, lambda: sim, clock=clock)
    p.step()
    assert comp.v["fault"]
    comp.v["fault-reset"] = True
    p.step()
    assert not comp.v["fault"]
    # nach dem Quittieren wird das Steuerwort wieder ignoriert
    assert not int.from_bytes(sim.frames[-1][9:11], "big") & uss.STW_CONTROL_VALID

    def broken():
        raise OSError("kein Adapter")

    comp2 = vfd.make_component("t2", use_hal=False)
    p2 = vfd.Poller(comp2, broken, clock=clock)
    p2.step()
    assert not comp2.v["comm-ok"] and comp2.v["comm-errors"] == 1
    p2.step()  # Wiederholung erst nach RETRY_EVERY
    assert comp2.v["comm-errors"] == 1
    clock.t += vfd.RETRY_EVERY
    p2.step()
    assert comp2.v["comm-errors"] == 2


def test_poller_controls_spindle():
    sim = vfd.SimDrive()
    comp = vfd.make_component("t", use_hal=False)
    p = vfd.Poller(comp, lambda: sim, clock=_Clock(), control=True)
    p.step()
    assert comp.v["control"] and comp.v["freq-hz"] == 0
    # M3 S9000 -> 300 Hz rechts
    comp.v["enable"], comp.v["speed-cmd-rpm"] = True, 9000.0
    p.step()
    stw = int.from_bytes(sim.frames[-1][9:11], "big")
    assert stw == uss.STW_RUN_RIGHT and sim.freq == 30000 and comp.v["freq-hz"] == 300.0
    # M4 S15000 -> begrenzt auf P013 = 400 Hz, links
    comp.v["speed-cmd-rpm"] = -15000.0
    p.step()
    assert int.from_bytes(sim.frames[-1][9:11], "big") == uss.STW_RUN_LEFT and sim.freq == 40000
    # M5 -> AUS1 (Rampe), Sollwert 0
    comp.v["enable"] = False
    p.step()
    assert int.from_bytes(sim.frames[-1][9:11], "big") == uss.STW_STOP and sim.freq == 0


def test_poller_no_restart_after_fault_until_spindle_off():
    sim = vfd.SimDrive()
    comp = vfd.make_component("t", use_hal=False)
    p = vfd.Poller(comp, lambda: sim, clock=_Clock(), control=True)
    p.step()
    comp.v["enable"], comp.v["speed-cmd-rpm"] = True, 6000.0
    p.step()
    assert sim.freq == 20000
    sim.zsw |= 1 << 3  # Störung
    p.step()
    p.step()
    comp.v["fault-reset"] = True
    p.step()
    comp.v["fault-reset"] = False
    p.step()
    # Quittiert, aber M3 steht noch an: Spindel bleibt aus
    assert not comp.v["fault"]
    assert int.from_bytes(sim.frames[-1][9:11], "big") == uss.STW_STOP
    comp.v["enable"] = False
    p.step()
    comp.v["enable"] = True
    p.step()
    assert int.from_bytes(sim.frames[-1][9:11], "big") == uss.STW_RUN_RIGHT
