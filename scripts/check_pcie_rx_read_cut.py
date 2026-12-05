# SPDX-FileCopyrightText: 2026 Hasan Melih Akbulut
# SPDX-License-Identifier: Apache-2.0
"""Check RX memory reads with arbitrary initialized contents and addresses.

This supplements sequential equivalence: initially undefined memories must not
make an incorrect read expression vacuously pass. Only language-defined array
addresses are required. There is no output-valid or reachable-state assumption.
"""

import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_SHA = "ea4977440f6e111cb87967385012835720cf2581d8b1c3d03608d55f097ffae8"


def pin(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_expression(text):
    # Fail closed on changes to the state shape that this cut represents.
    for declaration in (
        "CAP=MAX_TLP_DWORDS*4+6", "SLOTS=3*SLOTS_PER_CLASS",
        "CW=$clog2(CAP+2),SW=$clog2(SLOTS+1)",
        "reg [7:0] packets[0:SLOTS*CAP-1];", "reg [7:0] dllp[0:5];",
    ):
        if text.count(declaration) != 1:
            raise ValueError("RX read-cut state shape changed: " + declaration)
    if len(re.findall(r"\bassign\s+out_data_o\s*=", text)) != 1:
        raise ValueError("Unique RX data output assignment required")
    starts = [text.find(s) for s in (
        "    localparam integer READ_VALUES=", "    wire [7:0] bank_byte",
        "    assign out_data_o=",
    )]
    start = min(s for s in starts if s >= 0)
    end = text.index("    assign out_sop_o", start)
    return text[start:end]


def historical_banked_rx():
    """Reproduce the banked RX at d4373d0659b18e5dbb3544184b5a0905d88d1798."""
    # This single hunk reconstructs the banked implementation from f37a3d34.
    fixture = ROOT / "sw/tests/fixtures/pcie_chip_timing/flat-rx.v"
    if pin(fixture) != REFERENCE_SHA:
        raise ValueError("Frozen RX reference changed")
    flat = fixture.read_text()
    banked_read = """    // Read each constant-base bank in parallel. The queue-head decode selects
    // an already-read byte instead of driving a multiply/add and a flat mux.
    // Keep the flat array bounds (including reads across a bank boundary) so
    // this is cycle-exact even outside the valid output-index range.
    wire [7:0] bank_byte [0:SLOTS-1];
    genvar bank;
    generate for(bank=0;bank<SLOTS;bank=bank+1) begin: read_bank
        assign bank_byte[bank]=packets[bank*CAP+output_index];
    end endgenerate
    assign out_data_o=select_dllp ? dllp[output_index] : bank_byte[head_slot];
"""
    source = flat.replace(read_expression(flat), banked_read)
    if hashlib.sha256(source.encode()).hexdigest() != "9e4be63ab58b3f5038ad8634256b423bec9da89c553e93cf4e8facd6513e9e84":
        raise ValueError("Reconstructed historical banked RX digest differs")
    return source


def registered_read_cut(text, header, reference, slots):
    """Compare one active bank-register edge with the frozen arbitrary-address read."""
    def section(first, after):
        return text[text.index(first):text.index(after, text.index(first))]

    bank = section("    genvar bank,read_bit,read_offset;", "    end endgenerate")
    edge = "always @(posedge clk_i)\n            registered<="
    if bank.count(edge) != 1:
        raise ValueError("Unexpected bank register transition")
    # Expose the D input at the edge, with arbitrary Q immediately before it.
    prefix, assignment = bank.split(edge)
    rhs, suffix = assignment.split(";", 1)
    rhs = re.sub(r"\bregistered\b", "prior[8*bank+:8]", rhs)
    bank = prefix + "always @* registered=" + rhs + ";" + suffix
    bank += "    end endgenerate\n"
    cursor = section("    wire [READ_CHOICES-1:0] next_onehot=", "    wire handshake=")
    mux = section("    reg [7:0] tlp_byte;", "    assign out_sop_o")
    header = header.replace("output [7:0] out_data_o", """input [8*SLOT_COUNT-1:0] prior,
 input [SLOT_COUNT-1:0] commit_bank,input [7:0] stage_byte,
 input handshake,restart,output [7:0] out_data_o""")
    header = header.replace("SLOT_COUNT", str(slots))
    shared = """
 localparam integer READ_CHOICES=1<<CW;
 wire [CW-1:0] previous_index=output_index-1'b1;
 wire [READ_CHOICES-1:0] read_onehot=1'b1 << previous_index;
 wire [SLOTS-1:0] head_onehot=1'b1 << head_slot;
 wire [7:0] staging[0:0]; assign staging[0]=stage_byte;
"""
    gold = header.replace("NAME", "gold") + reference.replace(
        "assign out_data_o=", "wire [7:0] flat_byte=") + """
 assign out_data_o=select_dllp ? flat_byte : commit_bank[head_slot] ? stage_byte :
     restart ? packets[head_slot*CAP] : handshake ? flat_byte : prior[8*head_slot+:8];
endmodule
"""
    gate = header.replace("NAME", "gate") + shared + cursor + bank + mux + "\nendmodule\n"
    return gold, gate


def run(candidate, out, yosys, parameters=None):
    candidate, out, yosys = map(lambda p: Path(p).resolve(), (candidate, out, yosys))
    parameters = parameters or {}
    dwords = parameters.get("MAX_TLP_DWORDS", 8)
    per_class = parameters.get("SLOTS_PER_CLASS", 2)
    if type(dwords) is not int or type(per_class) is not int or dwords < 3 or per_class < 1:
        raise ValueError("Unsupported RX memory dimensions")
    cap, slots = dwords * 4 + 6, 3 * per_class
    reference = ROOT / "sw/tests/fixtures/pcie_chip_timing/flat-rx.v"
    if pin(reference) != REFERENCE_SHA:
        raise ValueError("Frozen RX reference changed")
    candidate_text = candidate.read_text()
    gold, gate = read_expression(reference.read_text()), read_expression(candidate_text)
    out.mkdir(parents=True, exist_ok=False)
    header = f"""module NAME(
 input [8*{slots*cap}-1:0] packet_bits,input [47:0] dllp_bits,
 input [$clog2({cap}+2)-1:0] output_index,
 input [$clog2({slots}+1)-1:0] head_slot,input select_dllp,
 output [7:0] out_data_o,output defined_read);
 localparam integer CAP={cap},SLOTS={slots},CW=$clog2(CAP+2),SW=$clog2(SLOTS+1);
 wire [7:0] packets[0:SLOTS*CAP-1]; wire [7:0] dllp[0:5];
 genvar cut_n;
 generate for(cut_n=0;cut_n<SLOTS*CAP;cut_n=cut_n+1)begin: cut_packet
 assign packets[cut_n]=packet_bits[8*cut_n+:8];end
 for(cut_n=0;cut_n<6;cut_n=cut_n+1)begin: cut_dllp
 assign dllp[cut_n]=dllp_bits[8*cut_n+:8];end endgenerate
 assign defined_read=select_dllp ? output_index<6 :
 head_slot<SLOTS && head_slot*CAP+output_index<SLOTS*CAP;
"""
    # Both bank implementations use the read_bank generate label. A direct
    # combinational read can go into the SAT miter without replacing an edge.
    clocked_read = re.search(
        r"^\s*always(?:_ff)?\s*@\s*\(\s*(?:posedge|negedge)\b", gate, re.MULTILINE
    )
    if clocked_read:
        modules = registered_read_cut(candidate_text, header, gold, slots)
    else:
        modules = tuple(header.replace("NAME", name) + body + "\nendmodule\n"
                        for name, body in (("gold", gold), ("gate", gate)))
    for name, module in zip(("gold", "gate"), modules):
        (out / (name + ".v")).write_text(module)
    recipe = """read_verilog -sv gold.v gate.v
proc
memory_map
opt
miter -equiv -ignore_gold_x -make_outputs -make_assert -flatten gold gate miter
hierarchy -top miter
opt_clean
sat -enable_undef -set-def-inputs -set gold_defined_read 1 -verify -prove-asserts -show-inputs -show-outputs
"""
    (out / "proof.ys").write_text(recipe)
    inputs = {str(p): pin(p) for p in (
        reference, candidate, yosys, Path(__file__),
        out / "gold.v", out / "gate.v", out / "proof.ys",
    )}
    with (out / "proof.log").open("w") as log:
        process = subprocess.run([yosys, "-s", "proof.ys"], cwd=out,
                                 stdout=log, stderr=subprocess.STDOUT)
    unchanged = all(pin(Path(p)) == digest for p, digest in inputs.items())
    passed = (process.returncode == 0 and unchanged
              and "SAT proof finished - no model found: SUCCESS!" in (out / "proof.log").read_text())
    result = dict(status="PASS" if passed else "FAIL", returncode=process.returncode,
                  parameters=parameters, inputs=inputs, inputs_unchanged=unchanged,
                  scope="Arbitrary defined memory bits, head slot and byte index; all language-defined array addresses including cross-bank reads. No out_valid mask or sequential/physical timing claim.")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
