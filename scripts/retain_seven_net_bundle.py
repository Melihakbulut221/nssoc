"""Archive the measured interface state before starting physical deck checks."""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import tempfile

from check_seven_net_bundle import verify


def retain(state_path, measurement, routes, destination):
    state = json.loads(state_path.read_text())
    receipt = json.loads(measurement.read_text())
    layout = Path(state["klayout_gds"]).resolve(strict=True)
    command = layout.parent / "COMMANDS"
    args = shlex.split(command.read_text())
    if len(args) < 4 or Path(args[1]).name != "stream_out.py" or args.count("--output") != 1:
        raise ValueError("expected one recorded KLayout stream_out.py invocation")
    def_path = Path(state["def"]).resolve(strict=True)
    def source(arg):
        return (command.parent / arg).resolve(strict=True)
    if source(args[2]) != def_path or source(args[args.index("--output") + 1]) != layout:
        raise ValueError("stream-out command disagrees with measured DEF or GDS")
    if not receipt.get("streamout_command_sha256"):
        raise ValueError("measurement lacks stream-out command identity")
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        bundle = Path(scratch) / "bundle"
        bundle.mkdir()
        for src, name in [(def_path, "soc_top.def"), (state["odb"], "soc_top.odb"),
                          (layout, "soc_top.gds"), (command, "COMMANDS"),
                          (routes, "routes.def"), (measurement, "measurement.json")]:
            shutil.copyfile(src, bundle / name)
        verify(bundle)
        bundle.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("state", "measurement", "routes", "destination"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        retain(args.state, args.measurement, args.routes, args.destination)
    except (KeyError, OSError, IndexError, TypeError, ValueError) as exc:
        parser.exit(1, f"Cannot retain candidate: {exc}\n")
