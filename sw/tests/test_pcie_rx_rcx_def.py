# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hw/soc/flow"))
import prepare_pcie_rx_rcx_def as view


def layout():
    records = tuple(view.REPLACEMENTS)
    via = b"  NEW Metal1 ( 2387520 1503600 ) Via1_XY ;\n"
    other = b"- clock ( inst CLK )\n  " + records[0] + b"\n" + via
    top = b"NETS 2 ;\n" + other + view.NET_HEADER + b"( inst DIN )\n"
    before = top + b"".join(b"  " + line + b"\n" for line in records) + via
    after = top + b"".join(b"  " + line + b"\n" for line in view.REPLACEMENTS.values() if line) + via
    return before + b"END NETS\n", after + b"END NETS\n"


def test_only_target_segments_change_and_source_is_immutable(tmp_path, monkeypatch):
    original, expected = layout()
    source, target = tmp_path / "source.def", tmp_path / "view.def"
    source.write_bytes(original)
    monkeypatch.setattr(view, "SOURCE", hashlib.sha256(original).hexdigest())
    monkeypatch.setattr(view, "OUTPUT", hashlib.sha256(expected).hexdigest())
    view.prepare(source, target)
    assert source.read_bytes() == original
    assert target.read_bytes() == expected
    with pytest.raises(FileExistsError):
        view.prepare(source, target)


@pytest.mark.parametrize("fault", ["wrong_source", "wrong_output", "missing", "duplicate", "wrong_net"])
def test_rejects_changed_identity_or_junction_without_publishing(tmp_path, monkeypatch, fault):
    original, expected = layout()
    record = list(view.REPLACEMENTS)[1]
    changes = {"missing": (record, b"NEW missing"), "duplicate": (record, record + b"\n" + record),
               "wrong_net": (view.NET_HEADER, b"- clock2 ")}
    bad = original.replace(*changes[fault]) if fault in changes else original
    source, target = tmp_path / "source.def", tmp_path / "view.def"
    source.write_bytes(bad)
    monkeypatch.setattr(view, "SOURCE", "0" * 64 if fault == "wrong_source" else hashlib.sha256(bad).hexdigest())
    monkeypatch.setattr(view, "OUTPUT", "0" * 64 if fault == "wrong_output" else hashlib.sha256(expected).hexdigest())
    with pytest.raises(ValueError):
        view.prepare(source, target)
    assert not target.exists()
