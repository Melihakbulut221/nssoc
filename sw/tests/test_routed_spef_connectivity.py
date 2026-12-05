# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""A capacitive load can be listed in the SPEF while its resistor path is open."""
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "hw/soc/flow/check_routed_spef_connectivity.py"
spec = importlib.util.spec_from_file_location("routed_continuity", SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

SPEF = r'''*DESIGN "soc_top"
*NAME_MAP
*1 rx_data[2]
*2 bank\[5\]
*3 input_pin
*PORTS
input_pin I
*D_NET *1 0.20
*CONN
*P input_pin I
*I *2:DIN[2] I *D memory
*CAP
1 *3 *2:DIN[2] 0.20
*RES
1 *3 *1:7 2.0
2 *1:7 *2:DIN[2] 0.0
*END
'''


def run(path, text, **overrides):
    path.write_text(text)
    args = {"top": "soc_top", "expected_nets": 1,
            "expected_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    return checker.audit(path, **(args | overrides))


def test_mapped_port_zero_resistance_and_cycle(tmp_path):
    result = run(tmp_path / "cycle.spef", SPEF.replace("*END", "3 *2:DIN[2] *3 1.25\n*END"))
    assert result["declared_terminals"] == 2
    assert result["disconnected_nets"] == {}


def test_missing_wire_cannot_be_bridged_by_a_coupling_capacitor(tmp_path):
    path = tmp_path / "open.spef"
    text = SPEF.replace("2 *1:7 *2:DIN[2] 0.0", "2 *1:9 *2:DIN[2] 0.0")
    result = run(path, text)
    assert result["disconnected_nets"] == {
        "rx_data[2]": [{"nodes": 2, "terminals": ["bank[5]:DIN[2]"]},
                       {"nodes": 2, "terminals": ["input_pin"]}]}
    cmd = [sys.executable, str(SCRIPT), str(path), "--top", "soc_top", "--expect-nets", "1",
           "--sha256", result["sha256"]]
    assert subprocess.run(cmd, capture_output=True).returncode == 1


def test_floating_resistor_island_and_cap_only_sink(tmp_path):
    path = tmp_path / "island.spef"
    text = SPEF.replace("*END", "3 *1:8 *1:9 12\n*END")
    assert {"nodes": 2, "terminals": []} in run(path, text)["disconnected_nets"]["rx_data[2]"]
    text = SPEF.replace("2 *1:7 *2:DIN[2] 0.0\n", "")
    assert {"nodes": 1, "terminals": ["bank[5]:DIN[2]"]} in (
        run(path, text)["disconnected_nets"]["rx_data[2]"])


def test_literal_port_colon_cannot_alias_an_instance_terminal(tmp_path):
    text = SPEF.replace("input_pin", r"bank\[5\]\:DIN[2]")
    text = text.replace("2 *1:7 *2:DIN[2] 0.0", "2 *1:8 *2:DIN[2] 0.0")
    islands = run(tmp_path / "colon.spef", text)["disconnected_nets"]["rx_data[2]"]
    assert {tuple(g["terminals"]) for g in islands} == {
        (r"bank[5]\:DIN[2]",), ("bank[5]:DIN[2]",)}


def test_coincident_coordinates_do_not_connect_two_resistor_islands(tmp_path):
    text = SPEF.replace("*CAP", "*N *1:7 *C 2387.52 1503.60\n*N *1:9 *C 2387.52 1503.60\n*CAP")
    text = text.replace("2 *1:7 *2:DIN[2] 0.0", "2 *1:9 *2:DIN[2] 0.0")
    path = tmp_path / "coincident.spef"
    assert len(run(path, text)["disconnected_nets"]["rx_data[2]"]) == 2
    joined = text.replace("*END", "3 *1:7 *1:9 0.01\n*END")
    assert run(path, joined)["disconnected_nets"] == {}


@pytest.mark.parametrize("old,new", [
    ("*END", ""), ("*D_NET", "*R_NET"), ("*2:DIN[2] 0.0", "*2:DIN[2] nan"),
    ("*1:7 2.0", "*1:7 -0.1"), ("*1:7 2.0", "*999:7 2.0"),
    ("*P input_pin I", "*P input_pin I\n*P *3 I"),
    ("*CAP\n", "*CONN\n*CAP\n"), ("*RES\n", "*NAME_MAP\n*RES\n"),
    ("*CAP\n", "*N *1:7 *C nan 1503.60\n*CAP\n"),
    ("*NAME_MAP", "*DELIMITER ;\n*NAME_MAP"), ("*1 0.20", "*1 nan"),
    ("1 *3 *2:DIN[2] 0.20", "1 *3 *2:DIN[2] nan"),
    ("1 *3 *2:DIN[2] 0.20", "1 *999 *2:DIN[2] 0.20"),
])
def test_invalid_or_unsupported_input(tmp_path, old, new):
    with pytest.raises(ValueError):
        run(tmp_path / "bad.spef", SPEF.replace(old, new))


@pytest.mark.parametrize("wrong", [{"top": "wrong_top"}, {"expected_nets": 2},
                                    {"expected_sha256": "f" * 64}])
def test_identity_and_inventory(tmp_path, wrong):
    with pytest.raises(ValueError):
        run(tmp_path / "other.spef", SPEF, **wrong)


ROUTED_DEF = r'''DESIGN soc_top ;
NETS 4 ;
- rx_data[2] ( PIN input_pin )
  ( bank\[5\] DIN[2] ) + USE SIGNAL
  + ROUTED Metal2 ( 0 0 ) ( * 200 ) ;
- other ( PIN out_pin ) ( second Q ) + USE SIGNAL
  + FIXED Metal1 ( 100 0 ) ( * 200 ) ;
- unused ( spare Z ) + USE SIGNAL ;
- stub + USE SIGNAL ;
END NETS
END DESIGN
'''

SECOND_NET = '''*D_NET other 0.10
*CONN
*P out_pin O
*I second:Q O
*RES
1 second:Q out_pin 1.0
*END
'''


def def_args(tmp_path, text=ROUTED_DEF):
    path = tmp_path / "layout.def"
    path.write_text(text)
    return {"def_path": path, "def_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@pytest.mark.parametrize("section,declaration", [
    ("*CAP", "*N {node} *C 2387.52 1503.60"),
    ("*RES", "2 {node} 0.03"),
    ("*RES", "2 {node} other:8 0.03"),
])
def test_local_parasitic_node_requires_a_resistive_path(tmp_path, section, declaration):
    path = tmp_path / "parasitic.spef"
    physical = def_args(tmp_path)
    # The remote coupling node belongs to a different, fully connected resistor network.
    other = SECOND_NET.replace("1 second:Q out_pin 1.0",
                               "1 second:Q other:8 0.4\n2 other:8 out_pin 0.6")
    original = SPEF.replace(section, declaration + "\n" + section)
    if section == "*RES":
        original = original.replace("*D_NET *1 0.20", "*D_NET *1 0.23")
    joined = original.format(node="*1:7") + other
    positive = run(path, joined, expected_nets=2, **physical)
    assert positive["disconnected_nets"] == positive["terminal_mismatches"] == {}

    floating = original.format(node="*1:9") + other
    negative = run(path, floating, expected_nets=2, **physical)
    assert negative["terminal_mismatches"] == {}
    assert negative["disconnected_nets"] == {
        "rx_data[2]": [{"nodes": 3, "terminals": ["bank[5]:DIN[2]", "input_pin"]},
                       {"nodes": 1, "terminals": []}]}

    repaired = floating.replace("*END", "3 *1:7 *1:9 0.01\n*END", 1)
    assert run(path, repaired, expected_nets=2, **physical)["disconnected_nets"] == {}


def test_equal_count_wrong_pin_membership_fails_even_when_every_resistor_is_connected(tmp_path):
    path = tmp_path / "chip.spef"
    original = SPEF + SECOND_NET
    kwargs = def_args(tmp_path)
    result = run(path, original, expected_nets=2, **kwargs)
    assert result["physical_def"] == {"sha256": kwargs["def_sha256"], "nets": 4,
                                      "routed_nets": 2, "routed_terminals": 4}
    assert result["disconnected_nets"] == result["terminal_mismatches"] == {}

    # Swap instance terminals on two nets, moving each resistor endpoint with it.
    # Both networks still conduct, and neither the net count nor the pin count changes.
    swap = original.replace("*2:DIN[2]", "SWAP").replace("second:Q", "*2:DIN[2]").replace("SWAP", "second:Q")
    result = run(path, swap, expected_nets=2, **kwargs)
    assert result["declared_terminals"] == 4 and result["disconnected_nets"] == {}
    assert result["terminal_mismatches"] == {
        "rx_data[2]": {"missing": ["bank[5]:DIN[2]"], "unexpected": ["second:Q"]},
        "other": {"missing": ["second:Q"], "unexpected": ["bank[5]:DIN[2]"]},
    }
    args = [sys.executable, str(SCRIPT), str(path), "--top", "soc_top", "--expect-nets", "2",
            "--sha256", result["sha256"], "--def-file", str(kwargs["def_path"]),
            "--def-sha256", kwargs["def_sha256"]]
    completed = subprocess.run(args, capture_output=True, text=True)
    assert completed.returncode == 1
    assert json.loads(completed.stdout) == result


def test_renamed_net_with_same_terminals_or_literal_port_colon(tmp_path):
    result = run(tmp_path / "rename.spef", (SPEF + SECOND_NET).replace("*D_NET other", "*D_NET renamed"),
                 expected_nets=2, **def_args(tmp_path))
    assert set(result["terminal_mismatches"]) == {"other", "renamed"}
    port = r"bank\[5\]\:DIN[2]"
    result = run(tmp_path / "literal.spef", (SPEF + SECOND_NET).replace("input_pin", port),
                 expected_nets=2, **def_args(tmp_path, ROUTED_DEF.replace("input_pin", port)))
    assert result["terminal_mismatches"] == {} and result["physical_def"]["routed_terminals"] == 4


@pytest.mark.parametrize("old,new", [
    ("NETS 4 ;", "NETS 5 ;"), ("END NETS", ""), ("DESIGN soc_top", "DESIGN unrelated"),
    ("+ ROUTED Metal2 ( 0 0 ) ( * 200 )", ""), ("- other", "- rx_data[2]"),
    ("( spare Z )", "( spare Z ) ( spare Z )"),
    ("- stub + USE SIGNAL ;", "- stub + USE SIGNAL ( extra Z ) ;"),
])
def test_bad_def_cannot_satisfy_physical_inventory(tmp_path, old, new):
    with pytest.raises(ValueError):
        run(tmp_path / "reject.spef", SPEF + SECOND_NET, expected_nets=2,
            **def_args(tmp_path, ROUTED_DEF.replace(old, new)))


def test_def_and_spef_source_contract(tmp_path):
    kwargs = def_args(tmp_path)
    for invalid in ({"def_path": kwargs["def_path"]}, {"def_sha256": kwargs["def_sha256"]},
                    {**kwargs, "def_sha256": "0" * 64}):
        with pytest.raises(ValueError):
            run(tmp_path / "pinning.spef", SPEF + SECOND_NET, expected_nets=2, **invalid)
    with pytest.raises(ValueError, match="disagrees with"):
        run(tmp_path / "port_kind.spef", SPEF.replace("*P input_pin I", "*I input_pin I"))
