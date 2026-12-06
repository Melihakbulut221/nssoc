import hashlib
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ROOT / "hw/soc/pcie-evidence/20261128-interface-seven-net/measurement.json"


@pytest.mark.parametrize("fault", [None, "missing_def", "missing_odb", "missing_gds",
                                   "missing_routes", "missing_streamout_command", "wrong_digest", "wrong_routes", "missing_pin"])
def test_bundle_entry(tmp_path, fault):
    receipt = json.loads(RECEIPT.read_text())
    routes = "".join(f"- {n} ( x A ) + ROUTED Metal1 ( 0 0 ) ( 100 0 ) ;\n"
                     for n in receipt["changed_signal_routes"])
    design = "DESIGN soc_top ;\nNETS 7 ;\n" + routes + "END NETS\nEND DESIGN\n"
    for key, name, text in [
        ("def", "soc_top.def", design), ("odb", "soc_top.odb", "mock ODB"),
        ("gds", "soc_top.gds", "mock GDS"),
        ("streamout_command", "COMMANDS", "python stream_out.py soc_top.def --output soc_top.gds"), ("route_records", "routes.def", routes),
    ]:
        if fault == "wrong_routes" and key == "route_records":
            text = text.replace("( x A )", "( x B )", 1)
        payload = text.encode()
        receipt[key + "_sha256"] = hashlib.sha256(payload).hexdigest()
        if fault != "missing_" + ("routes" if key == "route_records" else key):
            (tmp_path / name).write_bytes(payload)
    if fault == "wrong_digest":
        receipt["odb_sha256"] = "0" * 64
    if fault == "missing_pin":
        del receipt["gds_sha256"]
    (tmp_path / "measurement.json").write_text(json.dumps(receipt))
    check = subprocess.run(["make", "check-seven-net-bundle", f"BUNDLE={tmp_path}"],
                           cwd=ROOT, capture_output=True, text=True)
    assert (check.returncode == 0) == (fault is None), check.stderr
    assert ("Verified seven-net bundle" in check.stdout) == (fault is None)


@pytest.mark.parametrize("fault", [None, "absent_command", "wrong_input", "wrong_command_hash", "wrong_odb"])
def test_retain_state_before_decks(tmp_path, fault):
    import sys
    receipt = json.loads(RECEIPT.read_text())
    records = "".join(f"    - {net} ( src Y ) ( sink A ) + ROUTED Metal1 ( 100 100 ) ( 200 * ) ;\n"
                      for net in receipt["changed_signal_routes"])
    step = tmp_path / "1-klayout-streamout"
    step.mkdir()
    layout = step / "soc_top.gds"
    database = tmp_path / "placed.odb"
    design = tmp_path / "placed.def"
    command = step / "COMMANDS"
    routes = tmp_path / "target-routes.def"
    routes.write_text(records)
    design.write_text("DESIGN soc_top ;\nNETS 7 ;\n" + records + "END NETS\nEND DESIGN\n")
    database.write_bytes(b"fixture ODB")
    layout.write_bytes(b"fixture GDS")
    command.write_text(f"python stream_out.py {database if fault == 'wrong_input' else design} --output {layout}\n")
    for key, path in [("def", design), ("odb", database), ("gds", layout),
                      ("route_records", routes), ("streamout_command", command)]:
        receipt[key + "_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    if fault == "wrong_command_hash":
        receipt["streamout_command_sha256"] = "0" * 64
    if fault == "absent_command":
        command.unlink()
    if fault == "wrong_odb":
        database.write_bytes(b"different ODB")
    measurement = tmp_path / "measurement.json"
    measurement.write_text(json.dumps(receipt))
    state = tmp_path / "state_out.json"
    state.write_text(json.dumps(dict(klayout_gds=str(layout), odb=str(database),
                                    **{"def": str(design)})))
    output = tmp_path / "bundle"
    result = subprocess.run([sys.executable, ROOT / "scripts/retain_seven_net_bundle.py",
                             state, measurement, routes, output], capture_output=True, text=True)
    assert (result.returncode == 0) == (fault is None), result.stderr
    assert output.exists() == (fault is None)
    if fault is None:
        subprocess.run(["make", "check-seven-net-bundle", f"BUNDLE={output}"], cwd=ROOT, check=True)
        assert (output / "COMMANDS").read_bytes() == command.read_bytes()
