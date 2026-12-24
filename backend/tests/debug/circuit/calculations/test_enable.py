"""The enable and boot pin calculation."""

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation
from tests.debug.fakes import _design


def _ldo(en_net: str, en_pin: str = "EN") -> Design:
    """An RT9013-style LDO U3: VIN on RAW, VOUT on +3V3, EN on ``en_net``."""
    nets = {"RAW": ["U3.1(VIN)"], "+3V3": ["U3.5(VOUT)"], "GND": ["U3.2(GND)"]}
    nets[en_net] = [*nets.get(en_net, []), f"U3.3({en_pin})"]
    return _design({"U3": ("RT9013-33GB", "x:y")}, nets)


def test_a_regulator_enabled_from_its_own_output_is_flagged():
    (c,) = calc_lookup(_ldo("+3V3"))
    assert c.kind == "enable_pin" and c.flagged and set(c.pins) == {"U3.3", "U3.5"}
    assert "never starts" in c.text and "tie U3.3 to RAW" in c.text

    def kinds(d: Design) -> set[str]:
        return {c.kind for c in calc_lookup(d)}

    assert "enable_pin" not in kinds(_ldo("RAW"))  # EN on the input: normal
    assert "enable_pin" not in kinds(_ldo("+3V3", en_pin="~{EN}"))  # active-low


def _boot0(
    nets: dict[str, list[str]], mcu: str = "STM32F030C8Tx", boot_net: str = "BOOT0"
) -> Design:
    """An STM32 U1 with BOOT0 on pin 44 (on ``boot_net``), a slide switch SW1,
    a resistor R1 and a MOSFET Q1. ``nets`` adds the other nodes."""
    parts = {
        "U1": (mcu, "MCU_ST_STM32F0:STM32F030C8Tx"),
        "SW1": ("BOOT0_SW", "Switch:SW_SPDT"),
        "R1": ("10k", "Device:R"),
        "Q1": ("2N7002", "Transistor_FET:2N7002"),
    }
    nets = {name: list(nodes) for name, nodes in nets.items()}
    nets[boot_net] = ["U1.44(BOOT0)", *nets.get(boot_net, [])]
    return _design(parts, nets)


def test_a_boot0_that_never_reaches_ground_is_flagged():
    def boot(d: Design) -> list[Calculation]:
        return [c for c in calc_lookup(d) if c.kind == "enable_pin"]

    # The switch picks +3V3 or R1, but R1 also goes to +3V3 (orbit-boot0-high).
    stuck = {"BOOT0": ["SW1.2"], "+3V3": ["SW1.3", "R1.1"], "Net-(SW1-1)": ["SW1.1", "R1.2"]}
    (c,) = boot(_boot0(stuck))
    assert c.flagged and c.pins == ["U1.44"]
    assert "R1 (10k)" in c.text and "SW1 (BOOT0_SW)" in c.text and "Table 3" in c.text
    # Tied straight to the rail.
    (c,) = boot(_boot0({"+3V3": ["C1.1"]}, boot_net="+3V3"))
    assert c.flagged and "through" not in c.text
    # F030xC: option bytes can override the pin, so it's a hint.
    (c,) = boot(_boot0(stuck, mcu="STM32F030CCT6"))
    assert not c.flagged and "nSWBOOT0" in c.text

    # The working switch: R1 is a pull-down (orbit-uart-swapped).
    ok = {"BOOT0": ["SW1.2"], "+3V3": ["SW1.3"], "GND": ["R1.1"], "Net-(SW1-1)": ["SW1.1", "R1.2"]}
    assert boot(_boot0(ok)) == []
    # Floating, or driven by a transistor: the netlist can't tell the level.
    assert boot(_boot0({})) == []
    assert boot(_boot0({"BOOT0": ["R1.1", "Q1.3"], "+3V3": ["R1.2"]})) == []
    # A family RM0360 doesn't cover.
    assert boot(_boot0(stuck, mcu="STM32G030K8Tx")) == []
