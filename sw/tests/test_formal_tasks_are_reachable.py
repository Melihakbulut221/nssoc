# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Every SymbiYosys task is reachable from the formal Makefile.

WHY THIS GUARD EXISTS, AND IT IS THE SECOND TIME. A property set that
no target runs is worse than one that does not exist: a sweep of the
directory reports the design proved, and the proof it did not run is
the one somebody added because they were unsure. It has happened twice
in two days. `clkgate_wake_gnt.sby` was committed and passing on
2026-09-15 with no target at all, so `make -C hw/soc/formal` would
never have elaborated the parameter it exists for. `soc_bus.sby` gained
three `_rr` tasks on 2026-09-16 carrying `REQ_REG = 1`, and the `bus`
target ran the three original ones, so the fabric's contract was being
proved at one setting of a parameter the same commit offered at two.

THE PROPERTY, not the name: every task named in every `.sby` file's
`[tasks]` section appears somewhere in the Makefile, either as a bare
word in a task list or in the target that runs that job. A job may opt
out DELIBERATELY, and `regfile_scrub.sby` does -- every engine stalls
on the codec's parity network and a target that never returns is not a
regression test -- so the opt-out is declared here, in one place, with
its reason, rather than being the silent default for anything anyone
forgets.
"""

from collections import Counter
import pathlib
import shutil
import subprocess

import pytest
import re
import json

ROOT = pathlib.Path(__file__).resolve().parents[2]
FORMAL = ROOT / "hw" / "soc" / "formal"

# Jobs deliberately outside the sweep, with the reason they are out.
POLICY = json.loads((FORMAL / "sweep-policy.json").read_text())
OPTED_OUT = POLICY["excluded_jobs"]

# Individual tasks outside the sweep, with the reason each is out. A
# task belongs here when it is kept for the record rather than for the
# gate -- a measurement of what an engine could not do is worth keeping
# in the .sby and is not worth failing a sweep over.
TASK_OPTED_OUT = {tuple(key.split(":")): value
                  for key, value in POLICY["excluded_tasks"].items()}


def _tasks(sby_text):
    """Task names from a [tasks] section. A line may carry groups after
    the name -- 'bmc          sound' is task bmc in group sound -- so the
    task is the first token and the rest is not one."""
    m = re.search(r"(?m)^\[tasks\]\s*$(.*?)(?=^\[|\Z)", sby_text, re.S)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(line.split()[0])
    return out


def _calls_config(makefile, filename):
    command = re.compile(r"\$\(SBY\)\s+-f\s+" + re.escape(filename) + r"(?=\s|$)")
    return any(line.startswith("\t") and command.search(line.partition("#")[0])
               for line in makefile.splitlines())


def test_config_at_recipe_end():
    recipe = "\t$(SBY) -f pcie_stream_skid.sby"
    assert _calls_config(recipe, "pcie_stream_skid.sby")
    assert not _calls_config(recipe + ".backup", "pcie_stream_skid.sby")
    assert not _calls_config("\t# " + recipe, "pcie_stream_skid.sby")


@pytest.mark.parametrize("omit_input_tasks", [False, True])
def test_bus_task_dispatch(tmp_path, omit_input_tasks):
    formal = tmp_path / "hw/soc/formal"
    formal.mkdir(parents=True)
    shutil.copyfile(ROOT / "tools.mk", tmp_path / "tools.mk")
    makefile = (FORMAL / "Makefile").read_text()
    missing = ["prove_input_rr", "cover_input_rr"]
    if omit_input_tasks:
        makefile, count = re.subn(
            r"(?m)^(BUS_TASKS := [^\n]+) prove_input_rr cover_input_rr$",
            r"\1 # prove_input_rr cover_input_rr", makefile)
        assert count == 1
    (formal / "Makefile").write_text(makefile)
    recorder = formal / "record"
    recorder.write_text(
        '#!/bin/sh\n[ "$#" = 3 ] && [ "$1" = -f ] && [ "$2" = soc_bus.sby ] || exit 1\n'
        'echo "$3" >> calls\n')
    recorder.chmod(0o700)
    subprocess.run(["make", "bus", "SBY=./record"], cwd=formal, check=True)
    expected = Counter(_tasks((FORMAL / "soc_bus.sby").read_text()))
    actual = Counter((formal / "calls").read_text().splitlines())
    if omit_input_tasks:
        assert expected - actual == Counter(missing)
        assert not actual - expected
    else:
        assert actual == expected


def test_every_formal_task_is_reachable_from_the_makefile():
    mk = (FORMAL / "Makefile").read_text()
    unreachable = []
    for sby in sorted(FORMAL.glob("*.sby")):
        if sby.name in OPTED_OUT:
            assert not _calls_config(mk, sby.name), (
                "{} is listed as deliberately out of the sweep but the "
                "Makefile runs it; remove it from OPTED_OUT or from the "
                "Makefile".format(sby.name))
            continue
        if not _calls_config(mk, sby.name):
            unreachable.append("%s: no target runs this job" % sby.name)
            continue
        for task in _tasks(sby.read_text()):
            if (sby.name, task) in TASK_OPTED_OUT:
                continue
            if not re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(task), mk):
                unreachable.append("%s: task %s is in no task list"
                                   % (sby.name, task))
    assert not unreachable, (
        "these SymbiYosys tasks cannot be reached from "
        "hw/soc/formal/Makefile, so a sweep reports the design proved "
        "without running them: {}".format(unreachable))


def test_the_default_target_runs_every_reachable_job():
    """`all` is what a sweep means; a target outside it is a target
    nobody runs by accident."""
    mk = (FORMAL / "Makefile").read_text()
    m = re.search(r"(?m)^all:(.*)$", mk)
    assert m, "the formal Makefile has no all target"
    in_all = set(m.group(1).split())
    targets = set(re.findall(r"(?m)^([a-z][a-z0-9_]*):", mk))
    # Targets that are machinery rather than jobs.
    machinery = {"all", "clean", "wdog_tmr_params", "boot_tmr_params"}
    missing = sorted(t for t in targets - machinery - in_all)
    assert not missing, (
        "these formal targets exist but are not in `all`: {}".format(missing))
