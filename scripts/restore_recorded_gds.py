#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Recover a recorded GDS from a fresh stream-out that differs only in its dates.

Both commands require the SHA-256 of the uncompressed original GDS. Store the
capture receipt alongside the original measurement. Restore publishes raw GDS
only after verifying every record and the expected original file digest.
"""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile

from extract_gds_hierarchy import records


@contextmanager
def open_layout(path):
    with path.open('rb') as stream:
        compressed = stream.read(2) == b'\x1f\x8b'
        stream.seek(0)
        if compressed:
            with gzip.GzipFile(fileobj=stream) as layout:
                yield layout
        else:
            yield stream


def inspect_stream(stream, dates=None, output=None):
    source = hashlib.sha256()
    stable = hashlib.sha256()
    restored = hashlib.sha256()
    timestamps = []
    size = count = libraries = structures = 0
    ended = False
    for _, kind, payload, record in records(stream):
        if ended or (count == 0 and kind != 0x00):
            raise ValueError('Unexpected record outside the library')
        source.update(record)
        if kind in (0x01, 0x05):  # BGNLIB and BGNSTR each contain two timestamps.
            header = record[:4]
            stable.update(header + bytes(24))
            if dates is not None:
                index = len(timestamps)
                if index >= len(dates) or dates[index][0] != kind:
                    raise ValueError('Timestamp record sequence changed')
                date = bytes.fromhex(dates[index][1])
                if len(date) != 24:
                    raise ValueError('Invalid timestamp record length')
                record = header + date
            timestamps.append([kind, payload.hex()])
            libraries += kind == 0x01
            structures += kind == 0x05
        else:
            stable.update(record)
        size += len(record)
        count += 1
        restored.update(record)
        if output is not None:
            output.write(record)
        ended = kind == 0x04  # ENDLIB
    if not ended or libraries != 1 or not structures:
        raise ValueError('Incomplete GDS library')
    if dates is not None and len(dates) != len(timestamps):
        raise ValueError('Timestamp record count changed')
    return {
        'source_sha256': source.hexdigest(), 'restored_sha256': restored.hexdigest(),
        'nontime_sha256': stable.hexdigest(), 'records': count, 'bytes': size,
        'structures': structures, 'timestamps': timestamps,
    }


def capture(layout, expected):
    with open_layout(layout) as stream:
        receipt = inspect_stream(stream)
    if receipt['source_sha256'] != expected:
        raise ValueError('Reference GDS digest mismatch')
    return receipt


def restore(layout, receipt, expected, destination):
    if receipt['source_sha256'] != expected:
        raise ValueError('Receipt does not identify the recorded GDS')
    if destination.exists():
        raise FileExistsError(destination)
    # The hard link publishes the verified file atomically, without replacing
    # an existing checkpoint if another writer won the race during verification.
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        temporary = Path(directory) / 'verified.gds'
        with temporary.open('xb') as output, open_layout(layout) as stream:
            result = inspect_stream(stream, receipt['timestamps'], output)
        for field in ('nontime_sha256', 'bytes', 'records', 'structures'):
            if result[field] != receipt[field]:
                raise ValueError(f'Layout identity differs in {field}')
        if result['restored_sha256'] != expected:
            raise ValueError('Restored GDS digest differs from the recorded original')
        os.link(temporary, destination)
    return {key: value for key, value in result.items() if key != 'timestamps'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('capture', 'restore'):
        sub = commands.add_parser(command)
        sub.add_argument('layout', type=Path, help='Raw or gzip-compressed GDS')
        sub.add_argument('receipt', type=Path)
        sub.add_argument('--expected', required=True, help='Recorded original SHA-256')
        if command == 'restore':
            sub.add_argument('output', type=Path, help='New, uncompressed GDS file')
    args = parser.parse_args()
    if args.command == 'capture':
        result = capture(args.layout, args.expected)
        with args.receipt.open('x') as output:
            json.dump(result, output, separators=(',', ':'))
            output.write('\n')
    else:
        result = restore(args.layout, json.loads(args.receipt.read_text()), args.expected, args.output)
        print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
