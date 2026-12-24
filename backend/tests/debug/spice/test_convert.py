"""Converting each found SPICE model to run in ngspice and checking that it
loads: the deck, the pins, the safety refusals and the verdict on canned
logs; then PSpice and LTspice constructs in the real ngspice, skipped when
it isn't installed. Vendor models aren't committed; ``make spice-corpus``
runs real ones."""

import re
import shutil
from pathlib import Path

import pytest

from app.features.debug.schemas import SpiceModelStatus
from app.features.debug.spice.convert import (
    break_loops,
    check,
    convert,
    deck,
    missing_param,
    pspice_rewrite,
    reached,
    spiceinit,
    subckt_pins,
    unsafe,
    verdict,
)
from app.features.debug.spice.ngspice import Ngspice
from app.features.debug.spice.runner import Log

LOADED = "Circuit: * load check\nDoing analysis at TEMP = 27.000000\nNo. of Data Rows : 1\n"
SOLVED = Log(0, LOADED)


class FakeLoader:
    """Answers each load with ``log``; records the deck and files it got."""

    def __init__(self, log: Log | None = SOLVED) -> None:
        self.log = log
        self.calls: list[tuple[str, dict[str, bytes]]] = []

    async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
        self.calls.append((netlist, files))
        return self.log


def _kept(
    tmp_path: Path, text: bytes, status: str = "pspice", subckt: str = "M"
) -> SpiceModelStatus:
    folder = tmp_path / "TPS1"
    folder.mkdir(exist_ok=True)
    (folder / "m.lib").write_bytes(text)
    (folder / "record.json").write_text("{}")
    found = SpiceModelStatus(
        ref="U1",
        value="TPS1",
        status="pspice",
        source="web",
        file="m.lib",
        subckt=subckt,
        path=str(folder / "m.lib"),
    )
    return found.model_copy(update={"status": status})


# --- the deck ---------------------------------------------------------------------


def test_subckt_pins_follow_continuations_and_stop_at_params():
    text = b"""* x
.SUBCKT TPS63802_TRANS VIN VOUT
+ EN GND PARAMS: FSW=2.5meg
R1 VIN 0 1
.ENDS
.subckt other a b c
.ends
"""
    assert subckt_pins(text, "tps63802_trans") == ["VIN", "VOUT", "EN", "GND"]
    assert subckt_pins(b".subckt amp in out gain=10\n.ends\n", "amp") == ["in", "out"]
    assert subckt_pins(text, "missing") is None


def test_deck_grounds_each_pin_through_a_megohm_and_runs_an_op():
    text = deck("lib/m.lib", "AMP", ["IN", "OUT"])
    assert text.splitlines() == [
        "* load check: AMP",
        '.include "lib/m.lib"',
        "X1 p1 p2 AMP",
        "R1 p1 0 1meg",
        "R2 p2 0 1meg",
        ".op",
        ".end",
    ]


def test_spiceinit_sets_the_dialect_mode():
    assert spiceinit("pspice").startswith("set ngbehavior=ps\n")
    assert spiceinit("ltspice").startswith("set ngbehavior=lt\n")
    assert "ngbehavior" not in spiceinit("ngspice")
    assert "optran" in spiceinit("ngspice")


# --- the PSpice rewrites ------------------------------------------------------------

# TI's XNOR gate and current clamp (TPS63802), continuation lines included.
XNOR = b"""E_ABMGATE  YINT 0 VALUE {{IF(V(A) > {VTHRESH}  ^  \r
+ V(B) > {VTHRESH},{VSS},{VDD})}}\r
RINT YINT Y 1\r
"""
CLAMP = b"""G_U1 0 ICTRL VALUE { LIMIT(V(COMP) * 2,
+ -1, V(CL)) }
"""


def test_pspice_rewrite_turns_xor_into_a_comparison_of_truth_values():
    assert pspice_rewrite(XNOR) == (
        b"E_ABMGATE  YINT 0 VALUE {{IF( (((V(A) > {VTHRESH}) != 0) != "
        b"((V(B) > {VTHRESH}) != 0)) ,{VSS},{VDD})}}\r\nRINT YINT Y 1\r\n"
    )


def test_pspice_rewrite_turns_limit_into_min_and_max():
    assert pspice_rewrite(CLAMP) == (
        b"G_U1 0 ICTRL VALUE { min(max(V(COMP) * 2, min(-1, V(CL))), max(-1, V(CL))) }\n"
    )


def test_pspice_rewrite_leaves_other_files_and_comments_alone():
    plain = b"E1 a 0 VALUE {V(b) * 2}\n+ \xb5 kept\n"
    assert pspice_rewrite(plain) is plain
    comment = b"* 2^10 LIMIT(a, b, c)\nR1 a 0 1k\n"
    assert pspice_rewrite(comment) == comment


def test_convert_rewrites_pspice_only():
    files = {"m.lib": CLAMP}
    assert b"LIMIT" not in convert(files, "pspice")["m.lib"]
    assert convert(files, "ltspice") is files


# TI's one-shot (TPS63802): ``ch`` reads ``out`` and ``out`` reads ``ch``.
ONE_SHOT = b""".subckt one_shot in out
+ params:  t=100
e_abm1         ch 0 value { if( v(in)>0.5 | v(out)>0.5,1,0)    }\r
e_abm3         out 0 value { if( v(meas)<0.5 &
+ v(ch)>0.5,1,0)    }\r
r_r1         meas ch  {t}
c_c1         0 meas  1.4427n
.ends one_shot
"""


def test_break_loops_delays_the_loops_output_pin():
    assert break_loops(ONE_SHOT) == (
        b".subckt one_shot in out\n+ params:  t=100\n"
        b"e_abm1         ch 0 value { if( v(in)>0.5 | v(out)>0.5,1,0)    }\r\n"
        b"e_abm3         out_hxd 0 value { if( v(meas)<0.5 &\n+ v(ch)>0.5,1,0)    }\r\n"
        b"R_hxd_e_abm3 out_hxd out 1\r\nC_hxd_e_abm3 out 0 100p\r\n"
        b"r_r1         meas ch  {t}\nc_c1         0 meas  1.4427n\n.ends one_shot\n"
    )


def test_break_loops_cuts_every_loop_and_leaves_chains_alone():
    # a <-> b is a loop at the top level (no pins: the first is cut); c only
    # reads a, and d reads b through a resistor, so neither is in a loop.
    text = (
        b"Ea a 0 VALUE {V(b)}\nEb b 0 VALUE {V(a, c)}\nEc c 0 VALUE {V(a)}\n"
        b"Rd b bd 1k\nEd d 0 VALUE {V(bd)}\nEe e 0 VALUE {V(e) + 1}\n"
    )
    out = break_loops(text).decode()
    assert "Ea a_hxd 0" in out and "Ee e_hxd 0" in out  # a self-loop too
    assert out.count("R_hxd_") == 2
    chain = b"E1 x 0 VALUE {V(in)}\nE2 y 0 VALUE {V(x) * 2}\n* E3 x 0 VALUE {V(y)}\n"
    assert break_loops(chain) is chain


def test_convert_breaks_loops_in_pspice_only():
    assert b"out_hxd" in convert({"m.lib": ONE_SHOT}, "pspice")["m.lib"]
    assert convert({"m.lib": ONE_SHOT}, "ltspice")["m.lib"] is ONE_SHOT


# --- what isn't run ---------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        ".control\nshell cat /etc/passwd\n.endc",
        "  .ENDC",
        ".include /etc/passwd",
        '.inc "~/.ssh/id_rsa"',
        ".lib ../../secrets.lib",
        ".include C:\\models\\x.lib",
        ".include \\\\server\\share\\x.lib",
        # ngspice runs a ``*#`` line as a command, and skips carriage returns
        # at the start of a line.
        "*#shell id",
        " \t*# shell id",
        "*#-;shell id",
        "\r*#shell id",
        "\r.control\nshell id",
        "\r \r.control\nshell id",
        "R1 a b 1\r.control\rshell id",
        "\r.include /etc/passwd",
        ".include\v/etc/passwd",
        ".include\f/etc/passwd",
    ],
)
def test_unsafe_refuses_commands_and_includes_outside_the_folder(line):
    assert unsafe({"m.lib": f".subckt M a b\n{line}\n.ends\n".encode()}) is not None


def test_unsafe_lets_includes_inside_the_folder_through():
    files = {"m.lib": b'.include "sub/x.lib"\n.lib TT\n.subckt M a b\n.ends\n'}
    assert unsafe(files) is None


@pytest.mark.parametrize("line", ["*#", "*#########", "*# # a # b #", "*#*** TPS1 ***", "* a *#b"])
def test_unsafe_lets_comments_that_ngspice_doesnt_run_through(line):
    assert unsafe({"m.lib": f"{line}\r\n.subckt M a b\r\n.ends\r\n".encode()}) is None


def test_reached_follows_includes_from_the_picked_file_only():
    files = {
        "m.lib": b'.include "sub/a.lib"\n.subckt M a b\n.ends\n',
        "sub/a.lib": b".inc b.lib\n",
        "sub/b.lib": b"* b\n",
        "bench.cir": b".include ..\\SCHEMATIC1.net\n",
    }
    assert sorted(reached(files, "m.lib")) == ["m.lib", "sub/a.lib", "sub/b.lib"]


async def test_check_ignores_a_test_bench_the_model_doesnt_include(tmp_path):
    status = _kept(tmp_path, b".subckt M a b\nR1 a b 1\n.ends\n")
    (tmp_path / "TPS1" / "transient.cir").write_text(".include ..\\SCHEMATIC1.net\n")
    loader = FakeLoader()
    [got] = await check([status], {}, loader)
    assert got.loads is True
    assert sorted(loader.calls[0][1]) == [".spiceinit", "m.lib"]


async def test_check_refuses_an_unsafe_model_without_running_it(tmp_path):
    status = _kept(tmp_path, b".subckt M a b\n.ends\n.control\nshell id\n.endc\n")
    loader = FakeLoader()
    [got] = await check([status], {}, loader)
    assert got.loads is False and ".control" in got.reason
    assert loader.calls == []


async def test_check_leaves_out_uploaded_files_outside_the_project(tmp_path):
    status = SpiceModelStatus(
        ref="U1", value="X", status="ltspice", source="upload", file="lib/m.lib", subckt="M"
    )
    upload = {
        "lib/m.lib": b".subckt M a b\nR1 a b 1\n.ends\n",
        "../evil.lib": b"x",
        "/abs.lib": b"x",
        "board.kicad_sch": b"(kicad_sch)",
    }
    loader = FakeLoader()
    [got] = await check([status], upload, loader)
    assert got.loads is True
    netlist, files = loader.calls[0]
    assert sorted(files) == [".spiceinit", "lib/m.lib"]
    assert '.include "lib/m.lib"' in netlist
    assert files[".spiceinit"].startswith(b"set ngbehavior=lt\n")


# --- the verdict ------------------------------------------------------------------


def test_verdict_on_canned_logs():
    assert verdict(Log(0, LOADED)) == (True, "")
    no_op = "Doing analysis at TEMP = 27\nError: no convergence in transient op\n"
    assert verdict(Log(1, no_op)) == (True, "loads; no operating point with the pins grounded")
    assert verdict(Log(None, "Doing analysis at TEMP = 27\n"))[0] is True
    assert verdict(Log(None, "")) == (False, "ngspice ran out of time loading it")
    failed = """Note: Compatibility modes selected: lt
Circuit: * load check
Error on line 2 or its substitute:
  c1 a 0 1u rser=10m
unknown parameter (rser)
Simulation interrupted due to error!
ERROR: fatal error in ngspice, exit(1)
"""
    loads, reason = verdict(Log(1, failed))
    assert loads is False
    assert (
        reason == "Error on line 2 or its substitute: c1 a 0 1u rser=10m unknown parameter (rser)"
    )
    assert verdict(Log(1, "nothing useful\n")) == (False, "ngspice exited with 1")


async def test_check_sets_a_parameter_the_model_leaves_to_the_schematic(tmp_path):
    lib = b".SUBCKT M A B\nR1 A B {8.77Meg/((V_out/0.8)-1)}\n.ENDS\n"
    status = _kept(tmp_path, lib)
    undefined = Log(1, "Undefined parameter [v_out]\nExpression err: v_out/0.8)-1)}\n")

    class Loader(FakeLoader):
        async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
            self.calls.append((netlist, files))
            return self.log if ".param v_out=1" in netlist else undefined

    loader = Loader()
    [got] = await check([status], {}, loader)
    assert got.loads is True
    assert got.reason == "needs v_out set by the schematic (1 here)"
    assert len(loader.calls) == 2


async def test_check_doesnt_define_a_name_ngspice_misread():
    files = {"m.lib": b"E1 a 0 LAPLACE {V(b)} = {1/(1+s)}\n"}
    assert missing_param(Log(1, "Undefined parameter [v]\n"), files) is None
    assert missing_param(Log(1, "Undefined parameter [vo]\n"), {"m.lib": b"R1 a b {VO}\n"}) == "vo"


# --- which statuses are checked ---------------------------------------------------


async def test_check_runs_each_found_subckt_once_and_skips_the_rest(tmp_path):
    lib = b".SUBCKT M A B\nR1 A B 1\n.ENDS\n.model D1 D(Is=1e-14)\n"
    found = _kept(tmp_path, lib)
    twin = found.model_copy(update={"ref": "U2"})
    card = found.model_copy(update={"ref": "U3", "subckt": "D1"})
    encrypted = SpiceModelStatus(ref="U4", value="X", status="encrypted", file="x.lib")
    none = SpiceModelStatus(ref="U5", value="Y", status="none", reason="no model")
    loader = FakeLoader()
    got = await check([found, twin, card, encrypted, none], {}, loader)
    assert [g.loads for g in got] == [True, True, None, None, None]
    assert got[2].reason == "a .model card; only subcircuits are load-checked"
    assert got[4].reason == "no model"
    [(netlist, files)] = loader.calls
    assert sorted(files) == [".spiceinit", "m.lib"]
    assert "X1 p1 p2 M" in netlist


async def test_check_says_nothing_when_ngspice_is_missing(tmp_path):
    status = _kept(tmp_path, b".subckt M a b\n.ends\n").model_copy(update={"reason": "picked"})
    [got] = await check([status], {}, FakeLoader(None))
    assert got.loads is None and got.reason == "picked"


async def test_check_keeps_the_finders_note_beside_ngspices_error(tmp_path):
    status = _kept(tmp_path, b".subckt M a b\n.ends\n").model_copy(update={"reason": "picked"})
    [got] = await check([status], {}, FakeLoader(Log(1, "Error: unknown subckt: x1 m\n")))
    assert got.loads is False and got.reason == "picked; Error: unknown subckt: x1 m"


# --- Ngspice.load -----------------------------------------------------------------


def _script(tmp_path: Path, body: str) -> str:
    path = tmp_path / "ngspice"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


async def test_ngspice_load_writes_the_files_and_keeps_the_log(tmp_path):
    ok = _script(
        tmp_path,
        'test "$*" = "-b -o load.log load.cir" && test -f .spiceinit && test -f sub/m.lib'
        " && echo 'Doing analysis' > load.log && echo stdout\n",
    )
    got = await Ngspice(binary=ok).load("* deck\n", {".spiceinit": b"", "sub/m.lib": b""})
    assert got == Log(0, "Doing analysis\nstdout\n")
    slow = _script(tmp_path, "echo 'Doing analysis' > load.log; sleep 5\n")
    assert await Ngspice(binary=slow, timeout_s=0.2).load("* deck\n", {}) == Log(
        None, "Doing analysis\n"
    )
    assert await Ngspice(binary=str(tmp_path / "missing")).load("* deck\n", {}) is None
    with pytest.raises(ValueError):
        await Ngspice(binary=ok).load("* deck\n", {"../out.lib": b""})


# --- the real ngspice -------------------------------------------------------------

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")

# Constructs from vendor models, each in a two-pin subcircuit ``M``. The
# ones ngspice's compatibility modes don't read are kept as failures, so a
# newer ngspice that reads them shows up here; a rewrite is added only when
# a real model needs one (plan 004 steps 5 and 6).
LOADS = {
    "pspice VALUE": ("pspice", "E1 a 0 VALUE={ V(b)*2 + 1 }\nR1 b 0 1k"),
    "pspice PARAMS": ("pspice", "E1 a 0 VALUE={ V(b)*{G} }\nR1 b 0 1k", "PARAMS: G=2"),
    "pspice IF": ("pspice", "E1 a 0 VALUE={ IF(V(b) > 0.5, 1, 0) }\nR1 b 0 1k"),
    "pspice TABLE": ("pspice", "E1 a 0 TABLE {V(b)} = (0,0) (1,2) (2,3)\nR1 b 0 1k"),
    "pspice STP": ("pspice", "E1 a 0 VALUE={ STP(V(b)) }\nR1 b 0 1k"),
    "pspice G VALUE": ("pspice", "G1 a 0 VALUE={ V(b)/1k }\nR1 b 0 1k\nR2 a 0 1k"),
    "pspice VSWITCH": (
        "pspice",
        "S1 a 0 b 0 SW1\nR1 b 0 1k\n.model SW1 VSWITCH (RON=1 ROFF=1meg VON=1 VOFF=0)",
    ),
    "ltspice uplim": ("ltspice", "B1 a 0 V=uplim(V(b), 1, 0.1)\nR1 b 0 1k"),
    "ltspice params": ("ltspice", "B1 a 0 V=V(b)*G\nR1 b 0 1k", "params: G=2"),
    "ltspice SW": (
        "ltspice",
        "S1 a 0 b 0 SWL\nR1 b 0 1k\n.model SWL SW(Ron=1 Roff=1meg Vt=0.5 Vh=0.1)",
    ),
    "ltspice diode": ("ltspice", "D1 a b DL\n.model DL D(Is=1e-14 Rs=0.1 Vfwd=0.7 Ron=0.1)"),
}
FAILS = {
    "pspice LAPLACE": ("pspice", "E1 a 0 LAPLACE {V(b)} = {1/(1+s*1u)}\nR1 b 0 1k"),
    "ltspice Rser": ("ltspice", "C1 a 0 1u Rser=10m\nL1 a b 1u Rser=1m"),
    "ltspice if()": ("ltspice", "B1 a 0 V=if(V(b) > 0.5, 1, 0)\nR1 b 0 1k"),
}


def _snippet(tmp_path: Path, case: tuple[str, ...]) -> SpiceModelStatus:
    status, body, *params = case
    head = f".subckt M a b {params[0]}" if params else ".subckt M a b"
    return _kept(tmp_path, f"{head}\n{body}\n.ends\n".encode(), status)


@needs_ngspice
@pytest.mark.parametrize("name", LOADS)
async def test_ngspice_loads_vendor_construct(tmp_path, name):
    [got] = await check([_snippet(tmp_path, LOADS[name])], {}, Ngspice())
    assert got.loads is True, got.reason


@needs_ngspice
@pytest.mark.parametrize("name", FAILS)
async def test_ngspice_refuses_vendor_construct_with_its_error(tmp_path, name):
    [got] = await check([_snippet(tmp_path, FAILS[name])], {}, Ngspice())
    assert got.loads is False
    assert got.reason and "exited with" not in got.reason, got.reason


@needs_ngspice
@pytest.mark.parametrize(
    "command",
    [
        ".control\nshell touch {canary}\n.endc",
        "\r.control\nshell touch {canary}\n",
        "*#shell touch {canary}",
    ],
)
async def test_real_ngspice_never_runs_a_models_command(command, tmp_path_factory):
    # ngspice lowercases a ``*#`` line, so the path must be lowercase to be
    # touched; ``tmp_path`` would carry the parameter's text.
    tmp_path = tmp_path_factory.mktemp("model")
    canary = tmp_path / "ran"
    assert str(canary) == str(canary).lower()
    lib = f".subckt M a b\nR1 a b 1\n.ends\n{command.format(canary=canary)}\n"
    [got] = await check([_kept(tmp_path, lib.encode(), "ngspice")], {}, Ngspice())
    assert got.loads is False and not canary.exists()


@pytest.mark.parametrize("command", ["*#shell id", ".control\nshell id"])
async def test_check_refuses_a_command_the_conversion_puts_on_its_own_line(command, tmp_path):
    # ngspice reads the vertical tab as part of the E source's line, but
    # ``break_loops`` splits there and adds its RC in between.
    lib = f".subckt M a b\nE1 a 0 VALUE {{V(a)}}\v{command}\nR1 a b 1\n.ends\n"
    loader = FakeLoader()
    [got] = await check([_kept(tmp_path, lib.encode(), "pspice")], {}, loader)
    assert got.loads is False and loader.calls == []


# What the rewrites compute, read off an operating point: (a, b) -> volts.
XNOR_TABLE = {(0, 0): 1, (0, 1): 0, (1, 0): 0, (1, 1): 1}
XNOR_LIB = b""".subckt XN A B Y PARAMS: VDD=1 VSS=0 VTHRESH=0.5
E_ABMGATE YINT 0 VALUE {{IF(V(A) > {VTHRESH}  ^
+ V(B) > {VTHRESH},{VSS},{VDD})}}
RINT YINT Y 1
.ends
.subckt CL IN Y
E1 Y 0 VALUE { LIMIT(V(IN), -1,
+ 0.5) }
.ends
"""


@needs_ngspice
@pytest.mark.parametrize(("a", "b"), list(XNOR_TABLE))
async def test_real_ngspice_runs_the_rewritten_xnor_and_limit(a, b):
    netlist = (
        f'* rewrites\n.include "m.lib"\nVA a 0 DC {a}\nVB b 0 DC {b}\n'
        "X1 a b y XN\nX2 a c CL\n.op\n.end\n"
    )
    files = {**convert({"m.lib": XNOR_LIB}, "pspice"), ".spiceinit": spiceinit("pspice").encode()}
    log = await Ngspice().load(netlist, files)
    assert log is not None
    volts = dict(re.findall(r"^\s*(\w+)\s+(\S+)$", log.text, re.MULTILINE))
    assert float(volts["y"]) == pytest.approx(XNOR_TABLE[(a, b)])
    assert float(volts["c"]) == pytest.approx(min(a, 0.5))
