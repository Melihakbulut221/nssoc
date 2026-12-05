# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Exercise timestamp recovery and rejection through the public GDS command."""
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts/restore_recorded_gds.py'


def record(kind, datatype=0, data=b''):
    return struct.pack('>HBB', 4 + len(data), kind, datatype) + data


def layout_bytes(year, layer=8, shift=0):
    dates = struct.pack('>12h', *((year, 12, 3, 9, 21, 2) * 2))
    shape = [(0, 0), (1000, 0), (1000, 1000), (0, 1000), (0, 0)]
    xy = b''.join(struct.pack('>ii', x + shift, y) for x, y in shape)
    return b''.join((
        record(0, 2, struct.pack('>h', 600)), record(1, 2, dates),
        record(2, 6, b'NSSOC\0'), record(3, 5, bytes.fromhex('3e4189374bc6a7f03944b82fa09b5a54')),
        record(5, 2, dates), record(6, 6, b'TOP\0'), record(8),
        record(13, 2, struct.pack('>h', layer)), record(14, 2, b'\0\0'),
        record(16, 3, xy), record(17), record(7), record(4),
    ))


def invoke(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


@pytest.fixture
def recorded(tmp_path):
    source = tmp_path / 'original.gds'
    source.write_bytes(layout_bytes(2025))
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    receipt = tmp_path / 'record.json'
    proc = invoke('capture', source, receipt, '--expected', expected)
    assert proc.returncode == 0, proc.stderr
    return source, expected, receipt


def test_fresh_gzip_recovers_exact_original(recorded, tmp_path):
    source, expected, receipt = recorded
    fresh = tmp_path / 'reexport.gds.gz'
    layout = layout_bytes(2026)
    fresh.write_bytes(gzip.compress(layout))
    output = tmp_path / 'restored.gds'
    proc = invoke('restore', fresh, receipt, output, '--expected', expected)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)['source_sha256'] == hashlib.sha256(layout).hexdigest() != expected
    assert output.read_bytes() == source.read_bytes()


@pytest.mark.parametrize('fault', ['layer', 'coordinate', 'truncated', 'trailing', 'wrong-date', 'extra-date', 'wrong-receipt'])
def test_differences_cannot_publish(recorded, tmp_path, fault):
    _, expected, receipt = recorded
    data = layout_bytes(2026, layer=10 if fault == 'layer' else 8, shift=5 if fault == 'coordinate' else 0)
    if fault == 'truncated':
        data = data[:-2]
    if fault == 'trailing':
        data += record(4)
    meta = json.loads(receipt.read_text())
    if fault == 'wrong-date':
        meta['timestamps'][0][1] = '0001' + meta['timestamps'][0][1][4:]
    elif fault == 'extra-date':
        meta['timestamps'].append(meta['timestamps'][-1])
    elif fault == 'wrong-receipt':
        meta['source_sha256'] = '0' * 64
    receipt.write_text(json.dumps(meta))
    source = tmp_path / 'other.gds'
    source.write_bytes(data)
    output = tmp_path / 'result.gds'
    proc = invoke('restore', source, receipt, output, '--expected', expected)
    assert proc.returncode != 0
    assert not output.exists()


def test_keeps_existing_checkpoint_and_receipt(recorded, tmp_path):
    source, expected, receipt = recorded
    earlier = receipt.read_bytes()
    assert invoke('capture', source, receipt, '--expected', expected).returncode != 0
    assert receipt.read_bytes() == earlier
    target = tmp_path / 'retained.gds'
    target.write_bytes(b'other measurement')
    assert invoke('restore', source, receipt, target, '--expected', expected).returncode != 0
    assert target.read_bytes() == b'other measurement'
