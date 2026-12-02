# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Actual native port benches must reject four credit-accounting defects."""
from pathlib import Path
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from cocotb_results import count_results  # noqa: E402


@pytest.mark.parametrize('before,after,witness,port', [
    ("+12'd3", "+12'd0", 'initialization_and_finite_atomic_reservations', 'data_consumed_o'),
    ('reserve_valid_i && grant && !reserve_replay_i', 'reserve_valid_i && !reserve_replay_i',
     'initialization_and_finite_atomic_reservations', 'header_consumed_o'),
    ('reserve_valid_i && grant && !reserve_replay_i', 'reserve_valid_i && grant',
     'infinite_pools_replay_and_link_reset', 'data_consumed_o'),
    ('if (h_ok && d_ok)', "if (1'b1)",
     'corrupt_credit_events_never_grant_or_reset_limits', 'protocol_error_o'),
])
def test_native_credit_port_checks_reject_real_faults(tmp_path, before, after, witness, port):
    if not shutil.which('iverilog') or not (Path(sys.executable).parent / 'cocotb-config').is_file():
        pytest.skip('Actual Icarus and cocotb interpreter required')
    source = ROOT / 'hw/soc/rtl/pcie/soc_pcie_credit_tx.v'
    text = source.read_text()
    assert text.count(before) == 1
    rtl = tmp_path / 'rtl'
    rtl.mkdir()
    (rtl / source.name).write_text(text.replace(before, after))
    out = tmp_path / 'run'
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/check_pcie_flow.py'),
                             '--out', str(out), '--rtl-dir', str(rtl)],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 1
    passed, failed, skipped = count_results([out / 'results.xml'])
    expected_cases = {
        'initialization_and_finite_atomic_reservations',
        'infinite_pools_replay_and_link_reset',
        'modulo_counters_random_credit_return_and_stalls',
        'corrupt_credit_events_never_grant_or_reset_limits',
        'same_cycle_update_debit_exhausts_exactly_once',
        'coincident_debit_validity_boundaries',
        'held_requests_across_init_pipeline',
    }
    cases = ET.parse(out / 'results.xml').findall('.//testcase')
    assert {case.get('name') for case in cases} == expected_cases
    assert len(cases) == passed + failed == len(expected_cases)
    assert failed > 0 and skipped == 0
    failure = next(case for case in cases if case.get('name') == witness).find('failure')
    assert failure is not None and failure.get('error_type') == 'AssertionError'
    assert port in failure.get('error_msg', '')
