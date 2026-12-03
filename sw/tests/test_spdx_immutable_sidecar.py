# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
# REUSE-IgnoreStart
"""REUSE sidecars must preserve captured bytes and still reject wrong licences."""
from pathlib import Path
import importlib.util
import sys

import pytest

PATH = Path(__file__).resolve().parents[2] / 'scripts/spdx_check.py'
SPEC = importlib.util.spec_from_file_location('sidecar_spdx', PATH)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


@pytest.mark.parametrize('apply', [False, True])
def test_valid_sidecar_never_rewrites_frozen_bytes(tmp_path, monkeypatch, apply):
    source = tmp_path / 'capture.spice'
    original = b'.subckt captured a b\nR1 a b 1\n.ends\n'
    source.write_bytes(original)
    Path(str(source) + '.license').write_text(
        'SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut\n'
        'SPDX-License-Identifier: CERN-OHL-W-2.0\n'
    )
    monkeypatch.setattr(M, 'ROOT', tmp_path)
    monkeypatch.setattr(M, 'tracked', lambda: ['capture.spice'])
    monkeypatch.setattr(sys, 'argv', ['spdx_check.py', *(['--apply'] if apply else [])])
    assert M.main() == 0
    assert source.read_bytes() == original


@pytest.mark.parametrize('sidecar', [
    '',
    'SPDX-License-Identifier: CERN-OHL-W-2.0\n',
    'SPDX-FileCopyrightText:\nSPDX-License-Identifier: CERN-OHL-W-2.0\n',
    'SPDX-FileCopyrightText: Owner\nprose SPDX-License-Identifier: CERN-OHL-W-2.0\n',
    'SPDX-FileCopyrightText: Owner\nSPDX-License-Identifier: CERN-OHL-W-2.0 junk\n',
    'SPDX-FileCopyrightText: Owner\nSPDX-License-Identifier: CERN-OHL-W-2.0\nSPDX-License-Identifier: Apache-2.0\n',
])
def test_missing_or_ambiguous_sidecar_is_not_a_valid_header(tmp_path, sidecar):
    source = tmp_path / 'capture.v'
    source.write_text('module capture; endmodule\n')
    Path(str(source) + '.license').write_text(sidecar)
    assert M.read_sidecar_tag(source) is None


@pytest.mark.parametrize('inline,sidecar', [
    ('', 'Apache-2.0'),
    ('// SPDX-License-Identifier: Apache-2.0\n', 'CERN-OHL-W-2.0'),
])
def test_wrong_license_or_conflicting_inline_still_fails(tmp_path, monkeypatch, inline, sidecar):
    source = tmp_path / 'capture.v'
    source.write_text(inline + 'module capture; endmodule\n')
    Path(str(source) + '.license').write_text(
        f'SPDX-FileCopyrightText: Owner\nSPDX-License-Identifier: {sidecar}\n'
    )
    monkeypatch.setattr(M, 'ROOT', tmp_path)
    monkeypatch.setattr(M, 'tracked', lambda: ['capture.v'])
    monkeypatch.setattr(sys, 'argv', ['spdx_check.py'])
    assert M.main() == 1

@pytest.mark.parametrize('licence,expected', [
    ('Apache-2.0', 0), ('CERN-OHL-W-2.0', 1), ('', 1),
])
def test_makefile_metadata_does_not_need_its_own_sidecar(
        tmp_path, monkeypatch, licence, expected):
    source = tmp_path / 'Makefile.captured'
    original = b'all:\n\ttrue\n'
    source.write_bytes(original)
    sidecar = Path(str(source) + '.license')
    sidecar.write_text(
        f'SPDX-FileCopyrightText: Owner\nSPDX-License-Identifier: {licence}\n'
    )
    monkeypatch.setattr(M, 'ROOT', tmp_path)
    monkeypatch.setattr(M, 'tracked', lambda: [source.name, sidecar.name])
    monkeypatch.setattr(sys, 'argv', ['spdx_check.py'])
    assert M.main() == expected
    assert source.read_bytes() == original
@pytest.mark.parametrize('name', ['dctran.c', 'traninit.c'])
@pytest.mark.parametrize('licence,expected', [('BSD-3-Clause', 0), ('Apache-2.0', 1)])
def test_exact_upstream_capture_keeps_its_own_license(tmp_path, monkeypatch, name, licence, expected):
    rel = ('hw/soc/pcie-evidence/20261006-compact-rc-and-repair/records/'
           'pcie-pll-acquisition-v3-20261005/numerical-convergence-plan01/' + name)
    source = tmp_path / rel
    source.parent.mkdir(parents=True)
    original = b'/* Copyright 1990 Regents of the University of California. */\nint x;\n'
    source.write_bytes(original)
    Path(str(source) + '.license').write_text(
        'SPDX-FileCopyrightText: 1990 Regents of the University of California\n'
        f'SPDX-License-Identifier: {licence}\n')
    monkeypatch.setattr(M, 'ROOT', tmp_path)
    monkeypatch.setattr(M, 'tracked', lambda: [rel])
    monkeypatch.setattr(sys, 'argv', ['spdx_check.py'])
    assert M.main() == expected
    assert source.read_bytes() == original
    assert M.classify('scripts/' + name)[0] == 'Apache-2.0'



@pytest.mark.parametrize("mutation,expected", [
    ("none", 0), ("changed bytes", 1), ("missing source", 1),
    ("wrong grant", 1), ("wrong holder", 1), ("no sidecar", 1),
])
def test_frozen_vendor_gates_source_grant_and_owner(tmp_path, monkeypatch, mutation, expected):
    rel = "hw/soc/rtl/pcie/vendor/benz_8b10b_encode.v"
    original = (M.ROOT / rel).read_bytes()
    source = tmp_path / rel
    source.parent.mkdir(parents=True)
    if mutation != "missing source":
        source.write_bytes(original + (b" " if mutation == "changed bytes" else b""))
    holder = "NSSoC" if mutation == "wrong holder" else "2002 Chuck Benz"
    grant = "CERN-OHL-W-2.0" if mutation == "wrong grant" else "LicenseRef-Chuck-Benz-2002"
    if mutation != "no sidecar":
        Path(str(source) + ".license").write_text(
            f"SPDX-FileCopyrightText: {holder}\nSPDX-License-Identifier: {grant}\n"
        )
    monkeypatch.setattr(M, "ROOT", tmp_path)
    monkeypatch.setattr(M, "tracked", lambda: [rel])
    monkeypatch.setattr(sys, "argv", ["spdx_check.py", "--apply"])
    assert M.main() == expected
    if mutation not in ("changed bytes", "missing source"):
        assert source.read_bytes() == original


@pytest.mark.parametrize("rel", [
    "hw/soc/flow/qspi_output_hold_eco.tcl",
    "scripts/pcie_timing/por_antenna_diodes.tcl",
    "scripts/pcie_timing/por_route_guides.tcl",
    "scripts/pcie_timing/reset_cts_env.tcl",
    "scripts/pcie_timing/reset_endpoint_slacks.tcl",
    "scripts/pcie_timing/reset_global_guides.tcl",
    "scripts/pcie_timing/reset_macro_supplies.tcl",
    "scripts/pcie_timing/reset_physical_clocks.tcl",
    "scripts/pcie_timing/reset_tree.tcl",
])
@pytest.mark.parametrize("license_id,expected", [
    ("Apache-2.0", 0), ("CERN-OHL-W-2.0", 1), ("", 1),
])
def test_named_flow_driver_still_requires_its_grant(tmp_path, monkeypatch, rel, license_id, expected):
    source = tmp_path / rel
    source.parent.mkdir(parents=True)
    source.write_text(f"# SPDX-License-Identifier: {license_id}\nset i 1\n")
    monkeypatch.setattr(M, "ROOT", tmp_path)
    monkeypatch.setattr(M, "tracked", lambda: [rel])
    monkeypatch.setattr(sys, "argv", ["spdx_check.py"])
    assert M.main() == expected
    assert M.classify("hw/soc/flow/new_hardware.tcl")[0] == "CERN-OHL-W-2.0"
    assert M.classify("scripts/pcie_timing/new_hardware.tcl")[0] == "CERN-OHL-W-2.0"

# REUSE-IgnoreEnd
