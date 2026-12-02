# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hw/soc/flow"))
import project_pcie_control_vias as vias


def record(kind, payload=b"", datatype=0):
    return struct.pack(">HBB", len(payload) + 4, kind, datatype) + payload


def shape(layer, datatype, kind=0x08):
    return (record(kind) + record(0x0d, struct.pack(">H", layer), 2)
            + record(vias.TYPE_RECORD[kind], struct.pack(">H", datatype), 2)
            + record(0x10, struct.pack(">ii", 17, -8), 3) + record(0x11))


def library(level):
    cut, bottom = {1: (19, 8), 2: (29, 10), 3: (49, 30), 4: (66, 50)}[level]
    master = record(5) + record(6, b"CH", 6)
    top = record(5) + record(6, b"TOP\x00", 6)
    ref = record(10) + record(18, b"CH", 6) + record(26, b"\x80\x00", 1) + record(0x11)
    array = record(11) + record(18, b"CH", 6) + record(19, struct.pack(">HH", 3, 4), 2) + record(0x11)
    keep = shape(cut, 0) + shape(bottom, 0, kind=9) + shape(39, 0) + shape(189, 4)
    tail = record(7) + top + ref + array + record(7) + record(4)
    return master + keep + shape(cut, 1) + shape(1, 0) + tail, master + keep + tail


@pytest.mark.parametrize("level", [1, 2, 3, 4])
def test_filters_only_drawing_elements_and_preserves_transforms_and_hierarchy(level):
    source, expected = library(level)
    output = BytesIO()
    actual = vias.copy_records(BytesIO(source), output, vias.LAYERS[level] | vias.EXTENT_AND_SEAL)
    assert actual == sha256(source).hexdigest()
    assert output.getvalue() == expected


@pytest.mark.parametrize("broken", [
    b"\x00\x04", b"\x00\x06\x08\x00", b"\x00\x03\x08\x00", record(0x08),
    record(0x08) + record(0x08), record(0x08) + record(0x11),
    record(0x08) + record(0x0d, b"\x00\x08", 2) * 2 + record(0x11), record(0x14),
])
def test_malformed_or_unknown_records_raise(broken):
    with pytest.raises(ValueError):
        vias.copy_records(BytesIO(broken), BytesIO(), set())


def test_only_the_bound_source_and_verified_projection_can_be_published(tmp_path, monkeypatch):
    original, expected = library(2)
    source = tmp_path / "control.gds"
    output = tmp_path / "v2.gds"
    source.write_bytes(original)
    with pytest.raises(ValueError, match="Source differs"):
        vias.prepare(source, output, 2)
    assert not output.exists()
    approved = {}
    monkeypatch.setitem(vias.VIEWS, sha256(original).hexdigest(), approved)
    with pytest.raises(ValueError, match="No verified geometry"):
        vias.prepare(source, output, 2)
    # This changes the retained geometry on a real cut in the fixture.
    shifted = expected.replace(struct.pack(">ii", 17, -8), struct.pack(">ii", 18, -8), 1)
    approved[2] = sha256(shifted).hexdigest()
    with pytest.raises(ValueError, match="Output differs"):
        vias.prepare(source, output, 2)
    assert not output.exists()
    approved[2] = sha256(expected).hexdigest()
    assert vias.prepare(source, output, 2)["qualified_rules"] == ["V2.a", "V2.b", "V2.c"]
    assert output.read_bytes() == expected
    output.write_bytes(b"preserved")
    with pytest.raises(FileExistsError):
        vias.prepare(source, output, 2)
    assert output.read_bytes() == b"preserved"
