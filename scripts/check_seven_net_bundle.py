"""Verify retained seven-net measurement inputs against a trusted receipt."""
import argparse
import hashlib
import json
import re
from pathlib import Path

NETS = {"_019116_", "_019117_", "_019122_", "_019136_", "_019137_", "_019138_", "_019139_"}


def verify(bundle):
    receipt = json.loads((bundle / "measurement.json").read_text())
    if receipt["top"] != "soc_top" or sorted(receipt["changed_signal_routes"]) != sorted(NETS):
        raise ValueError("wrong top or changed signal set")
    files = {"def": "soc_top.def", "odb": "soc_top.odb", "gds": "soc_top.gds", "route_records": "routes.def"}
    files["streamout_command"] = "COMMANDS"
    for kind, name in files.items():
        path = bundle / name
        with path.open("rb") as stream:
            if not stream.read(1):
                raise ValueError(f"{name} is empty")
            stream.seek(0)
            if hashlib.file_digest(stream, "sha256").hexdigest() != receipt[kind + "_sha256"]:
                raise ValueError(f"{name} digest mismatch")

    pattern = re.compile(rb"(?ms)^\s*-\s+(\S+)\s+[^;]+;")
    records = {}
    data = (bundle / "routes.def").read_bytes()
    for match in pattern.finditer(data):
        name = match[1].decode()
        if name in records or b"+ ROUTED " not in match[0]:
            raise ValueError(f"duplicate or unrouted record {name}")
        records[name] = match[0].split()
    if pattern.sub(b"", data).strip() or set(records) != NETS:
        raise ValueError("unexpected route records")

    # Compare only within DEF NETS. Keep at most one selected record in memory.
    design = None
    in_nets = False
    record = []
    with (bundle / "soc_top.def").open("rb") as stream:
        for line in stream:
            words = line.split()
            if words[:1] == [b"DESIGN"]:
                design = words[1:]
            if words[:1] == [b"NETS"]:
                if design != [b"soc_top", b";"]:
                    raise ValueError("unexpected DEF design")
                in_nets = True
            elif words == [b"END", b"NETS"]:
                break
            elif in_nets and words[:1] == [b"-"]:
                name = words[1].decode()
                record = list(words) if name in NETS else []
            elif record:
                record.extend(words)
            if record and record[-1].endswith(b";"):
                if records.pop(name, None) != record:
                    raise ValueError(f"candidate DEF disagrees on {name}")
                record = []
        else:
            raise ValueError("missing END NETS")
    if records:
        raise ValueError("candidate DEF lacks selected routes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    try:
        verify(parser.parse_args().bundle)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        parser.exit(1, f"Bundle verification failed: {exc}\n")
    print("Verified seven-net bundle identities and DEF route records")
