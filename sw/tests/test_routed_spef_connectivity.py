# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""A capacitive load can be listed in the SPEF while its resistor path is open."""
import hashlib
import importlib.util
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
