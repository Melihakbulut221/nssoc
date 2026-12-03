# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hw/soc/flow"))
import reproduce_pcie_fourth_fill as fill


@pytest.fixture
def pinned_inputs(tmp_path, monkeypatch):
    control, pattern = tmp_path / "control.gds", tmp_path / "pattern.gds"
    control.write_bytes(b"control")
    pattern.write_bytes(b"proposal source")
    monkeypatch.setattr(fill, "CONTROL", fill.digest(control))
    monkeypatch.setattr(fill, "PATTERN", fill.digest(pattern))
    return control, pattern, tmp_path / "trial.gds"


@pytest.mark.parametrize("invalid", ["control", "pattern", "swapped"])
def test_changed_or_exchanged_inputs_cannot_publish(pinned_inputs, invalid):
    control, pattern, output = pinned_inputs
    if invalid == "swapped":
        control, pattern = pattern, control
    else:
        (control if invalid == "control" else pattern).write_bytes(b"other layout")
    with pytest.raises(ValueError, match="recorded proposal source"):
        fill.reproduce(control, pattern, output)
    assert not output.exists()


def test_verified_inputs_do_not_overwrite_a_checkpoint(pinned_inputs):
    control, pattern, output = pinned_inputs
    output.write_bytes(b"retained checkpoint")
    with pytest.raises(FileExistsError):
        fill.reproduce(control, pattern, output)
    assert output.read_bytes() == b"retained checkpoint"
