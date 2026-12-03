# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Make this directory importable, so tests can share one helper.

`sw/tests/evidence.py` resolves a run's recorded evidence, and more
than one test file needs it. pytest adds a test file's directory to
sys.path under rootdir-based import modes but not reliably under all of
them, and the suite is run three ways here: from the repository root,
from scripts/ci_local.sh, and from the checks workflow. This removes
the question.
"""

import pathlib
import sys
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


@pytest.fixture(scope='session')
def historical_snapshot(tmp_path_factory):
    """Hash-verified original F6 files restored outside all live/frozen trees."""
    from evidence import ROOT, recorded_bundle
    return recorded_bundle(ROOT / 'docs/evidence/historical-recovery-20260920.json',
                           tmp_path_factory.mktemp('recorded-historical'))


@pytest.fixture(scope='session')
def prepared_sources(tmp_path_factory):
    """Pinned replayed dependencies, plus the current explicit fault-port patch."""
    import hashlib
    import importlib.util
    import json
    import re
    from evidence import ROOT, recorded_bundle
    metadata = ROOT / 'docs/evidence/prepared-sources-current-20261115.json'
    record = json.loads(metadata.read_text())
    pin = re.search(r'^IBEX_COMMIT\s*\?=\s*(\w+)',
                    (ROOT / 'hw/soc/tools.soc.mk').read_text(), re.M).group(1)
    assert pin == record['ibex_commit'], 'Ibex source snapshot needs regeneration'
    for name, digest in record['transform_sha256'].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, (
            'Dependency transform changed; regenerate source snapshot: ' + name)
    # Prepared RTL lives in a hash-pinned Release asset, not a new binary in Git.
    # A verified local cache keeps this usable offline after the first fetch.
    import shutil
    sys.path.insert(0, str(ROOT / 'scripts'))
    from fetch_evidence_assets import validate, fetch
    rows = validate(record['release_assets'])
    assert len(rows) == 1 and rows[0]['name'] == record['archive']['file']
    cache = ROOT / 'hw/soc/out/prepared-source-cache'
    cache.mkdir(parents=True, exist_ok=True)
    fetch(rows[0], cache)
    package = tmp_path_factory.mktemp('prepared-source-package')
    shutil.copy2(metadata, package / metadata.name)
    shutil.copy2(metadata.parent / record['component_notices']['file'],
                 package / record['component_notices']['file'])
    shutil.copy2(cache / rows[0]['name'], package / rows[0]['name'])
    restored = recorded_bundle(package / metadata.name, tmp_path_factory.mktemp('prepared-sources'))
    soc = restored / 'hw/soc'
    spec = importlib.util.spec_from_file_location('recorded_ibex_patch',
                                                 ROOT / 'hw/soc/flow/ibex_fault_port.py')
    patcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patcher)
    (soc / 'genp').mkdir()
    (soc / 'genp/ibex_top.v').write_text(patcher.patch((soc / 'gen/ibex_top.v').read_text(), 'secded'))
    return soc


@pytest.fixture
def tclsh():
    """Only tests that execute Tcl depend on the optional system shell."""
    import shutil
    executable = shutil.which("tclsh")
    if executable is None:
        pytest.skip("tclsh not available; apt install tcl")
    return executable


def historical_git_dir(tmp_path_factory, root, revision):
    """Keep a missing historical revision in a private, blob-filtered Git store."""
    import subprocess
    if subprocess.run(["git", "cat-file", "-e", revision + "^{commit}"], cwd=root).returncode == 0:
        return subprocess.check_output(["git", "rev-parse", "--absolute-git-dir"], cwd=root, text=True).strip()

    remote = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=root, text=True).strip()
    store = tmp_path_factory.mktemp("frozen-git")
    subprocess.run(["git", "init", "--quiet", "--bare", str(store)], check=True)
    for args in (["remote", "add", "origin", remote],
                 ["config", "remote.origin.promisor", "true"],
                 ["config", "remote.origin.partialclonefilter", "blob:none"],
                 ["fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", revision]):
        subprocess.run(["git", *args], cwd=store, check=True)
    fetched = subprocess.check_output(["git", "rev-parse", "FETCH_HEAD^{commit}"], cwd=store, text=True)
    assert fetched.strip() == revision, "Unexpected frozen revision"
    return str(store)


@pytest.fixture(scope="session")
def hard_bit_git_dir(tmp_path_factory):
    import prove_alu_hard_bits as proof
    return historical_git_dir(tmp_path_factory, proof.ROOT, proof.FROZEN_COMMIT)


@pytest.fixture(autouse=True)
def frozen_hold_inputs(request):
    """Replay pinned hold methods while checking the exact live workflow delta."""
    import json
    import subprocess
    from test_alu_cloud_workflow_identity import PUSH, FILTER, matches_dispatch_update
    from pathlib import Path

    module = request.module
    targets = {
        ("test_cloud_critical_followup.py", "test_current_lock_retains_complete_prior_method_and_parent_chain"): "repair",
        ("test_explicit_hold.py", "test_frozen_chain_preserves_rejected_parent_and_all_six_guards"): "m",
        ("test_hold_ablation.py", "test_exact_parent_and_reusable_sources_remain_frozen"): "m",
    }
    pair_positive = (request.path.name, request.node.name) == (
        "test_pair_hold.py", "test_exact_existing_single_producer_and_all_history")
    method = "m" if pair_positive else targets.get((request.path.name, request.node.name))
    if method is None:
        return
    tmp_path_factory = request.getfixturevalue("tmp_path_factory")
    root = module.ROOT
    lock = getattr(module, method).LOCK
    snapshot = tmp_path_factory.mktemp("hold-producer")
    pair_inputs = tmp_path_factory.mktemp("pair-live-inputs") if pair_positive else None
    locks = [lock]
    if method == "m" and hasattr(module.m, "pair"):
        locks.append(module.m.pair.LOCK)

    for manifest in locks:
        source = root / manifest
        target = snapshot / manifest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        if pair_inputs is not None:
            pair_manifest = pair_inputs / manifest
            pair_manifest.parent.mkdir(parents=True, exist_ok=True)
            pair_manifest.write_bytes(target.read_bytes())
        row = json.loads(target.read_bytes())
        for name, pin in (row["frozen_method_pins"] | row.get("reuse_method_pins", {})).items():
            live = root / name
            assert live.is_file() and not live.is_symlink(), name
            data = live.read_bytes()
            if name == "scripts/timing_process_guard.py":
                revision = row["producer"]["source_commit"]
                store = historical_git_dir(tmp_path_factory, root, revision)
                data = subprocess.check_output(["git", "--git-dir", store, "show", f"{revision}:{name}"])
            elif name.startswith(".github/workflows/"):
                assert matches_dispatch_update(data, pin), name
                data = data.replace(PUSH + FILTER, PUSH, 1)
            elif name == "hw/soc/flow/check_eco_logic_clones.py":
                data = Path(__file__).with_name("pair_hold_producer_checker.py.txt").read_bytes()
            elif name == "sw/tests/test_pair_hold.py":
                rev = "25f2486d473c7e6ca6dda116336040d8787f38df"
                store = historical_git_dir(tmp_path_factory, root, rev)
                data = subprocess.check_output(["git", "--git-dir", store, "show", f"{rev}:{name}"])
            dest = snapshot / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            getattr(module, method).common.verify_file(dest, pin)
            if pair_inputs is not None:
                # The pair test independently verifies the live dispatch filters and connector model.
                pair_file = pair_inputs / name
                pair_file.parent.mkdir(parents=True, exist_ok=True)
                pair_file.write_bytes(data if name == "scripts/timing_process_guard.py" else live.read_bytes())
    request.getfixturevalue("monkeypatch").setattr(module, "ROOT", pair_inputs or snapshot)


@pytest.fixture(autouse=True)
def frozen_alu_lock_inputs(request):
    """Run only the historical lock and its mutations against their recorded inputs."""
    consumers = {
        "test_alu_hard_bits.py": {
            "test_exact_frozen_method_dependency_closure", "test_changed_original_contract_rejected",
        },
        "test_alu_remaining_bits.py": {
            "test_actual_lock_keeps_original_graph_methods_and_fixed_limits",
            "test_changed_lock_contract_rejected",
            "test_available_metadata_mismatch_never_uses_permanent_fallback",
            "test_same_byte_permanent_archive_survives_expiry",
        },
    }
    if getattr(request.node, "originalname", None) not in consumers.get(request.node.path.name, ()):
        return

    import json
    import subprocess
    from test_alu_cloud_workflow_identity import WORKFLOWS, matches_dispatch_update

    module = request.module
    import prove_alu_hard_bits as proof
    source = module.ROOT
    snapshot = request.getfixturevalue("tmp_path_factory").mktemp("alu-lock")
    patch = request.getfixturevalue("monkeypatch")
    lock = source / proof.LOCK
    manifest = json.loads(lock.read_bytes())
    dispatch = {f".github/workflows/timing-alu-{name}.yml" for name in WORKFLOWS}
    assert dispatch <= manifest["dependencies"].keys()
    gitdir = request.getfixturevalue("hard_bit_git_dir")
    for name, pin in manifest["dependencies"].items():
        live = source / name
        assert live.is_file() and not live.is_symlink()
        if name in dispatch:
            assert matches_dispatch_update(live.read_bytes(), pin), name
        else:
            proof.state.common.verify_file(live, pin)
        data = subprocess.check_output(["git", "--git-dir", gitdir, "show", f"{proof.FROZEN_COMMIT}:{name}"], cwd=source)
        dest = snapshot / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        proof.state.common.verify_file(dest, pin)

    (snapshot / proof.LOCK).write_bytes(lock.read_bytes())
    # The original verifier independently reads the frozen Git blobs from its ROOT.
    (snapshot / ".git").write_text(f"gitdir: {gitdir.strip()}\n")
    for target in (module, proof, proof.remaining, proof.remaining.bench, proof.remaining.ref):
        patch.setattr(target, "ROOT", snapshot)
