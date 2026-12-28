"""End-to-end tests over a committed fixture database (tests/fixtures/sample.db,
built from sample.sv). Every command and every option is exercised through the
real CLI; assertions read the stable --json envelope, not the human text.

Run under pytest, or standalone without it:
    pytest tests/
    python tests/test_rtltracer.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DB = str(REPO / "tests" / "fixtures" / "sample.db")
BITS = str(REPO / "tests" / "fixtures" / "bits.db")   # nibble-split, for bit-level
SAMEPAIR = str(REPO / "tests" / "fixtures" / "samepair.db")  # one net pair, two slice edges
EXPRCONN = str(REPO / "tests" / "fixtures" / "exprconn.db")  # connection_expression tie
DEADCODE = str(REPO / "tests" / "fixtures" / "deadcode.db")  # constant-false branch arm
CALL_CONTEXT = str(REPO / "tests" / "fixtures" / "call_context.db")


def run(*args: str) -> tuple[int, str, str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    p = subprocess.run([sys.executable, "-m", "rtltracer", *args],
                       cwd=REPO, env=env, capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def j(*args: str) -> dict:
    code, out, err = run(*args, "--json")
    assert out, f"no stdout for {args}: {err}"
    return json.loads(out)


# --- info -------------------------------------------------------------------

def test_info():
    d = j("info", DB)
    assert d["status"] == "ok"
    assert d["data"]["schema_version"] == 23
    assert d["data"]["analysis"]["status"] == "complete"
    assert d["summary"]["sources"] >= 1


def test_info_human_exit_zero():
    code, out, _ = run("info", DB)
    assert code == 0 and "Schema:" in out


def test_version_gate_rejects_other_schema():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v22.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE v_db_info(schema_version INT, tool TEXT, "
                    "tool_version TEXT, slang_version TEXT, producer_revision TEXT, "
                    "top TEXT, analysis_status TEXT, error_count INT, unresolved_count INT, "
                    "empty_procedure_count INT, duplicate_path_count INT, recursion_count INT, "
                    "truncated_call_count INT, checker_inst_count INT, unanalysed_inst_count INT, "
                    "config_digest TEXT)")
        con.execute("INSERT INTO v_db_info(schema_version) VALUES (22)")
        con.commit()
        con.close()
        d = j("info", str(path))
        assert d["status"] == "error"
        assert d["errors"][0]["code"] == "DB_UNREADABLE"
        assert "schema v22" in d["errors"][0]["message"]
        assert "reads v23" in d["errors"][0]["message"]


# --- tree -------------------------------------------------------------------

def test_tree_root():
    paths = [lv["path"] for lv in j("tree", DB)["data"]["levels"]]
    assert "top" in paths and "top.u_sub" in paths


def test_tree_scope_instance():
    d = j("tree", DB, "top.u_sub")
    assert d["data"]["root"] == "top.u_sub"
    assert len(d["data"]["levels"]) == 1   # u_sub is a leaf instance


def test_tree_scope_by_net_does_not_crash():
    # A net names the instance that declares it; the walk roots there.
    code, _, _ = run("tree", DB, "top.q")
    assert code == 0


def test_tree_depth_and_limit():
    assert len(j("tree", DB, "--depth", "1")["data"]["levels"]) == 2
    s = j("tree", DB, "--limit", "1")["summary"]
    assert s["shown"] == 1 and s["truncated"] is True


# --- find -------------------------------------------------------------------

def test_find_nets():
    paths = [h["path"] for h in j("find", DB, "q")["data"]["hits"]]
    assert "top.q" in paths


def test_find_instances():
    paths = [h["path"] for h in j("find", DB, "u_*", "--instances")["data"]["hits"]]
    assert "top.u_sub" in paths


def test_find_modules():
    names = [h["path"] for h in j("find", DB, "*", "--modules")["data"]["hits"]]
    assert {"top", "sub"} <= set(names)


def test_find_truncation():
    d = j("find", DB, "*", "--limit", "1")
    assert len(d["data"]["hits"]) == 1 and d["summary"]["truncated"] is True


def test_find_limit_zero_is_all():
    capped = j("find", DB, "*", "--limit", "1")["data"]["hits"]
    allh = j("find", DB, "*", "--limit", "0")
    assert len(allh["data"]["hits"]) > len(capped)
    assert allh["summary"]["truncated"] is False


# --- trace ------------------------------------------------------------------

def test_trace_driver_boundary():
    d = j("trace", DB, "top.q")["data"]
    assert d["direction"] == "driver" and d["status"] == "boundary_only"


def test_trace_internal_register():
    d = j("trace", DB, "top.u_sub.dout")["data"]
    assert d["status"] == "resolved"
    assert any(h.get("timing") for h in d["hops"])   # always_ff clocking
    assert any(h.get("gates") for h in d["hops"])    # if (rst) gating


def test_trace_load():
    assert j("trace", DB, "top.a", "--load")["data"]["direction"] == "load"


def test_trace_ctl_adds_control_reads():
    plain = len(j("trace", DB, "top.muxed")["data"]["hops"])
    ctl = len(j("trace", DB, "top.muxed", "--ctl")["data"]["hops"])
    assert ctl > plain


def test_trace_load_ctl_adds_control_reads():
    # v_load folds control deps into dataflow; without --ctl the reads from
    # the case selector must be filtered, with --ctl they must appear and
    # carry dep_kind="control" so bit mode does not treat them as dataflow.
    plain = j("trace", DB, "top.sel", "--load")["data"]["hops"]
    ctl = j("trace", DB, "top.sel", "--load", "--ctl")["data"]["hops"]
    assert plain == []
    assert len(ctl) == 3
    assert all(h["dep_kind"] == "control" for h in ctl)
    assert all(h["kind"] == "dataflow" for h in ctl)

def test_trace_top_option():
    assert j("trace", DB, "top.q", "--top", "top")["status"] == "ok"


def test_top_option_selects_a_real_top():
    # A --top that names no elaborated top must fail, not be ignored.
    code, _, _ = run("trace", DB, "top.q", "--top", "not_a_top")
    assert code == 1
    assert j("trace", DB, "top.q", "--top", "not_a_top")["errors"][0]["code"] == "NO_TOP"


def test_trace_bit_select():
    assert j("trace", DB, "top.q[3:0]")["data"]["bits"] == "[3:0]"


def test_trace_bit_select_maps_driver_window():
    # mid[7:4] = b[3:0]; mid[3:0] = a[3:0].  mid[7] feeds only from b, and
    # the exact slice maps it back to b[3].
    d = j("trace", BITS, "bits.mid[7]")["data"]
    assert d["granularity"] == "bit"
    assert d["start_window"] == [7, 7]
    assert len(d["hops"]) == 1
    hop = d["hops"][0]
    assert hop["signals"] == ["bits.b"]
    assert hop["far_windows"] == {"bits.b": [[3, 3]]}
    assert hop["widened_far"] == []


def test_trace_bit_select_prunes_disjoint_driver():
    # mid[0] belongs to a's nibble; b's row does not touch it.
    d = j("trace", BITS, "bits.mid[0]")["data"]
    assert d["granularity"] == "bit"
    assert [s for h in d["hops"] for s in h["signals"]] == ["bits.a"]


def test_trace_bit_select_widens_arithmetic():
    # w = a + b has no bit correspondence, so w[3] names whole a and b.
    d = j("trace", BITS, "bits.w[3]")["data"]
    assert d["granularity"] == "bit"
    assert {"bits.a", "bits.b"} <= {s for h in d["hops"] for s in h["signals"]}
    widened = {s for h in d["hops"] for s in h.get("widened_far", [])}
    assert {"bits.a", "bits.b"} <= widened
    assert all(h["far_windows"].get(s) is None
               for h in d["hops"] for s in h["signals"])


def test_trace_bit_select_load_maps_window():
    # a[0] is read exactly into mid[0] and without correspondence into w.
    d = j("trace", BITS, "bits.a[0]", "--load")["data"]
    assert d["direction"] == "load"
    assert d["granularity"] == "bit"
    by_sig = {s: h for h in d["hops"] for s in h["signals"]}
    assert by_sig["bits.mid"]["far_windows"]["bits.mid"] == [[0, 0]]
    assert by_sig["bits.w"]["far_windows"]["bits.w"] is None
    assert "bits.w" in by_sig["bits.w"]["widened_far"]


def test_trace_bad_select():
    code, _, _ = run("trace", DB, "top.q[99]")
    assert code == 1
    assert j("trace", DB, "top.q[99]")["errors"][0]["code"] == "BAD_SELECT"


def test_trace_keeps_bit_across_whole_net_exact_arc():
    # `assign y = mid;` is a whole-net exact copy (signal_lo/driver_lo NULL).
    # Tracing y[3] must carry the bit to mid[3], exactly as fanin does across
    # the same arc; trace must not widen to the whole net. Regression guard for
    # the map_kind derivation dropping the whole-to-whole exact case.
    hops = j("trace", BITS, "bits.y[3]")["data"]["hops"]
    assert len(hops) == 1
    hop = hops[0]
    assert hop["signals"] == ["bits.mid"]
    assert hop["far_windows"] == {"bits.mid": [[3, 3]]}
    assert hop.get("widened_far", []) == []


def test_trace_keeps_bit_across_mixed_whole_concrete_exact_arc():
    # top.sel[1] <- mode, where mode is a 1-bit net: the driver end is whole
    # (driver_lo NULL) and the signal end concrete (sel[1]), an exact tie of
    # equal width. trace must carry it to mode[0], matching fanin, rather than
    # widening because one end is whole and the other concrete.
    hops = j("trace", DB, "top.sel[1]")["data"]["hops"]
    hop = next(h for h in hops if h["signals"] == ["top.mode"])
    assert hop["far_windows"] == {"top.mode": [[0, 0]]}
    assert hop.get("widened_far", []) == []


def test_trace_testbench_prefix_discarded():
    assert j("trace", DB, "tb.dut.top.q")["data"]["signal"] == "top.q"


# --- fanin (transitive backward cone) ---------------------------------------

def test_fanin_is_transitive():
    # Regression: the walk must reach the leaf operands, not stop at depth 1.
    d = j("fanin", DB, "top.q", "--depth", "0")
    names = {n["path"].split(".")[-1] for n in d["data"]["nodes"]}
    assert {"a", "b"} <= names
    assert d["summary"]["max_depth_reached"] >= 3


def test_fanin_depth_bounds():
    one = j("fanin", DB, "top.q", "--depth", "1")["summary"]
    full = j("fanin", DB, "top.q", "--depth", "0")["summary"]
    assert one["max_depth_reached"] == 1
    assert full["nodes"] > one["nodes"]


def test_fanin_comb_stops_at_state():
    d = j("fanin", DB, "top.q", "--depth", "0", "--comb")["summary"]
    assert d["stopped_at_state"] >= 1
    assert d["nodes"] < j("fanin", DB, "top.q", "--depth", "0")["summary"]["nodes"]


def test_fanin_through_latch_crosses():
    comb = j("fanin", DB, "top.ql", "--depth", "0", "--comb")["summary"]["nodes"]
    thru = j("fanin", DB, "top.ql", "--depth", "0", "--comb", "--through-latch")["summary"]["nodes"]
    assert thru > comb


def test_fanin_no_ctl_drops_control():
    assert j("fanin", DB, "top.q", "--depth", "0", "--no-ctl")["summary"]["control_edges"] == 0


def test_fanin_follow_ctl_and_ctl_depth():
    base = j("fanin", DB, "top.q", "--depth", "0")["summary"]["nodes"]
    assert j("fanin", DB, "top.q", "--depth", "0", "--follow-ctl")["summary"]["nodes"] >= base
    assert j("fanin", DB, "top.q", "--depth", "0", "--ctl-depth", "1")["summary"]["nodes"] >= base


# --- dead branches ----------------------------------------------------------

def test_fanin_marks_dead_branch_unreachable():
    # `if (USE_B) y = b;` with USE_B constantly 0: the b -> y arc is in the
    # design but gated by a statically-dead branch. The gating branch lives on
    # the statement, not on the edge, so the arc must still be marked
    # unreachable; the live `y = a` arc must not.
    edges = {e["source"]: e["unreachable"]
             for e in j("fanin", DEADCODE, "deadcode.y", "--depth", "0")["data"]["edges"]}
    assert edges["deadcode.b"] is True
    assert edges["deadcode.a"] is False


def test_path_prunes_dead_branch():
    # b reaches y only through the dead arm, so no path exists; a reaches y
    # through the live arm.
    assert j("path", DEADCODE, "deadcode.b", "deadcode.y")["data"]["found"] is False
    assert j("path", DEADCODE, "deadcode.a", "deadcode.y")["data"]["found"] is True


def test_trace_constant_and_unevaluated_drivers():
    hops = j("trace", CALL_CONTEXT, "call_context.literal")["data"]["hops"]
    assert sorted(h["const_value"] for h in hops) == ["4'b10xz", "4'b110"]
    for signal, expected in (
        ("literal[2]", "4'b10xz"),
        ("literal[7]", "4'b110"),
        ("tied.value", "4'b11"),
    ):
        [hop] = j("trace", CALL_CONTEXT, f"call_context.{signal}")["data"]["hops"]
        assert hop["kind"] == "constant"
        assert hop["const_value"] == expected
    code, out, _ = run("trace", CALL_CONTEXT, "call_context.tied.value")
    assert code == 0 and "4'b11" in out
    for signal in ("dynamic_value", "dynamic_pin.value"):
        [hop] = j("trace", CALL_CONTEXT, f"call_context.{signal}")["data"]["hops"]
        assert hop["kind"] == "unevaluated"
        assert hop.get("const_value") is None


def test_trace_bindings_in_conditions_keep_call_context():
    hops = j("trace", CALL_CONTEXT, "call_context.outer.mask")["data"]["hops"]
    by_value = {h["const_value"]: h for h in hops}
    assert set(by_value) == {"1'b0", "1'b1"}
    assert by_value["1'b1"]["line"] == 24
    assert by_value["1'b1"]["unreachable"]
    assert by_value["1'b0"]["line"] == 27
    assert by_value["1'b0"]["gates"][0]["reads"] == ["enabled"]
    assert not by_value["1'b0"]["unreachable"]
    assert all(h["call_chain"] == ["outer()"] for h in hops)
    [binding] = j("trace", CALL_CONTEXT, "call_context.a", "--load")["data"]["hops"]
    assert binding["call_chain"] == ["outer()"]
    assert binding["unreachable"]


def test_cone_prunes_dead_call_binding_and_follows_nested_live_call():
    dead = j("fanout", CALL_CONTEXT, "call_context.a")["data"]["edges"]
    assert any(e["target"] == "call_context.outer.from_outer" and e["unreachable"]
               for e in dead)
    assert all(e["depth"] == 1 for e in dead)
    assert not j("path", CALL_CONTEXT, "call_context.a", "call_context.inner.inner")["data"]["found"]
    live = j("path", CALL_CONTEXT, "call_context.b", "call_context.inner.inner")["data"]
    assert live["found"] and live["length"] == 3


def test_comb_marks_nonblocking_target_but_not_its_constant_argument():
    cone = j("fanin", CALL_CONTEXT, "call_context.choose.choose", "--comb")["data"]
    [mode] = [e for e in cone["edges"] if e["source"] == "call_context.choose.mode"]
    assert not mode["ends_at_state"]
    cone = j("fanout", CALL_CONTEXT, "call_context.clock_data", "--comb")["data"]
    assert any(e["target"] == "call_context.clocked_result" and e["ends_at_state"]
               for e in cone["edges"])


# --- fanout -----------------------------------------------------------------

def test_fanout_transitive():
    assert j("fanout", DB, "top.mode", "--depth", "0")["summary"]["nodes"] > 1


def test_fanout_depth_bounds():
    one = j("fanout", DB, "top.mode", "--depth", "1")["summary"]["nodes"]
    full = j("fanout", DB, "top.mode", "--depth", "0")["summary"]["nodes"]
    assert full >= one


# --- bit-level (over the nibble-split fixture) -------------------------------

def _leaves(d):
    return {n["path"].split(".")[-1] for n in d["data"]["nodes"]}


def test_fanin_bit_select_prunes():
    # y[7:4] is b's nibble, y[3:0] is a's; a fan-in of one bit reaches one input.
    hi = j("fanin", BITS, "bits.y[7]", "--depth", "0")
    assert hi["data"]["granularity"] == "bit"
    assert "b" in _leaves(hi) and "a" not in _leaves(hi)
    lo = j("fanin", BITS, "bits.y[0]", "--depth", "0")
    assert "a" in _leaves(lo) and "b" not in _leaves(lo)


def test_fanin_bit_window_maps_through_chain():
    # y[7] <- mid[7] <- b[3], carried exactly across the whole-copy and slice.
    d = j("fanin", BITS, "bits.y[7]", "--depth", "0")["data"]
    reached = {(e["source"].split(".")[-1], tuple(e["source_window"] or ()))
               for e in d["edges"]}
    assert ("b", (3, 3)) in reached
    assert all(not e["widened"] for e in d["edges"])


def test_fanin_whole_net_is_net_level():
    d = j("fanin", BITS, "bits.y", "--depth", "0")
    assert d["data"]["granularity"] == "net"
    assert {"a", "b"} <= _leaves(d)


def test_fanin_widens_on_arithmetic():
    # w = a + b has no bit correspondence, so w[3] widens to whole a and b.
    d = j("fanin", BITS, "bits.w[3]", "--depth", "0")["data"]
    assert {"a", "b"} <= {n["path"].split(".")[-1] for n in d["nodes"]}
    assert all(e["widened"] and e["source_window"] is None for e in d["edges"])


def test_fanout_bit_select():
    d = j("fanout", BITS, "bits.a[0]", "--depth", "0")["data"]
    edges = {(e["target"].split(".")[-1], tuple(e["target_window"] or ()), e["widened"])
             for e in d["edges"]}
    assert ("mid", (0, 0), False) in edges     # precise forward map
    assert ("w", (), True) in edges            # arithmetic widens


def test_offset_syntax_matches_declared():
    # For a [7:0] vector the declared index equals the flattened offset.
    a = j("fanin", BITS, "bits.y[7]", "--depth", "0")
    b = j("fanin", BITS, "bits.y@[7]", "--depth", "0")
    assert _leaves(a) == _leaves(b) == {"b", "mid", "y"}


def test_path_carries_bits():
    d = j("path", BITS, "bits.a[0]", "bits.y")["data"]
    assert d["found"] and d["granularity"] == "bit"
    assert d["edges"][-1]["target_window"] == [0, 0]


def test_path_bit_to_bit_exact():
    d = j("path", BITS, "bits.a[0]", "bits.y[0]")["data"]
    assert d["found"] is True
    assert d["from_window"] == [0, 0]
    assert d["to_window"] == [0, 0]
    assert d["granularity"] == "bit"


def test_path_bit_to_wrong_bit_not_found():
    d = j("path", BITS, "bits.a[0]", "bits.y[7]")["data"]
    assert d["found"] is False
    assert d.get("reason") is None


def test_path_net_to_bit():
    d = j("path", BITS, "bits.a", "bits.y[0]")["data"]
    assert d["found"] is True
    assert d["from_window"] is None
    assert d["to_window"] == [0, 0]
    assert d["edges"][0]["source_window"] == [0, 0]


def test_path_bit_precision_lost_on_arithmetic():
    d = j("path", BITS, "bits.a[3]", "bits.w[3]")["data"]
    assert d["found"] is False
    assert d["reason"] == "bit_precision_lost"


def test_path_net_to_arithmetic_bit_succeeds():
    d = j("path", BITS, "bits.a", "bits.w[3]")["data"]
    assert d["found"] is True
    assert d["from_window"] is None
    assert d["to_window"] == [3, 3]


def test_path_same_net_bit_zero_length():
    same = j("path", BITS, "bits.a[3]", "bits.a[3]")["data"]
    assert same["found"] is True and same["length"] == 0
    diff = j("path", BITS, "bits.a[3]", "bits.a[7]")["data"]
    assert diff["found"] is False and diff["length"] == 0


def test_path_reverse_keeps_traversed_slice_edge():
    d = j("path", SAMEPAIR, "samepair.a[7]", "samepair.y[7]")["data"]
    assert d["found"] is True
    assert len(d["edges"]) == 1
    e = d["edges"][0]
    assert e["source_window"] == [7, 7]
    assert e["target_window"] == [7, 7]
    assert e["line"] == 10
    assert e["kind"] == "data"


def test_path_crosses_connection_expression_and_widens():
    # child u(.in(a & b)): the boundary edge is a connection_expression, so a
    # bit query crosses it but must widen to the whole child input instead of
    # claiming a bit-to-bit correspondence.
    d = j("path", EXPRCONN, "exprconn.a[0]", "exprconn.y")["data"]
    assert d["found"] is True
    first, second, third = d["edges"]
    assert first["kind"] == "connection_expression"
    assert first["source_window"] == [0, 0]
    assert first["target_window"] is None
    assert first["widened"] is True
    assert second["source_window"] is None
    assert third["target_window"] is None


def test_path_bit_through_connection_expression_is_not_fabricated():
    # Reverse search maps y[0] back to out[0] and in[0], but the expression
    # tie is inexact, so the source image widens to whole a: no bit-to-bit
    # correspondence may be claimed across it.
    d = j("path", EXPRCONN, "exprconn.a[0]", "exprconn.y[0]")["data"]
    assert d["found"] is False
    assert d["reason"] == "bit_precision_lost"


def test_fanin_crosses_connection_boundary():
    # Both operands feed the expression tie; the fanin must reach them through
    # the conn_arc boundary edges and report them as traversed boundary edges.
    d = j("fanin", EXPRCONN, "exprconn.y", "--depth", "0")["data"]
    names = {n["path"] for n in d["nodes"]}
    assert {"exprconn.a", "exprconn.b"} <= names
    boundary = [(e["source"], e["kind"]) for e in d["edges"] if e["boundary"]]
    assert ("exprconn.u.out", "connection") in boundary
    assert ("exprconn.a", "connection_expression") in boundary
    assert ("exprconn.b", "connection_expression") in boundary
def test_path_uses_the_edge_bfs_actually_walked():
    # y[3:0]=a[3:0] and y[7:4]=a[7:4] share the same net pair.  The backtrace
    # must use the slice edge the walk followed for a[7], not guess with a
    # LIMIT 1 lookup that could return the low-nibble assignment.
    d = j("path", SAMEPAIR, "samepair.a[7]", "samepair.y")["data"]
    assert d["found"]
    assert len(d["edges"]) == 1
    e = d["edges"][0]
    assert e["source_window"] == [7, 7]
    assert e["target_window"] == [7, 7]
    assert e["line"] == 10
    assert e["statement"] is None or "a[7:4]" in e["statement"]


def test_path_comb_state_as_source_consistent():
    """A state element as source must be reachable in reverse --comb too,
    mirroring forward where the walk simply starts at the flop output."""
    from rtltracer.cone import Facts, _path_bfs
    con = sqlite3.connect(BITS)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    facts = Facts(clocked={1}, latch=set(), dead=set(),
                  call_parent={}, body_local=set())
    # bits.a (net 1) treated as a flop output driving mid -> y combinationally.
    fwd, _ = _path_bfs(cur, facts, 1, 3, None, None, "forward", 0, {1})
    rev, _ = _path_bfs(cur, facts, 3, 1, (0, 0), None, "reverse", 0, {1})
    assert fwd is not None
    assert rev is not None


def test_path_range_to_range_narrows_to_overlap():
    d = j("path", BITS, "bits.a[0]", "bits.y[3:0]")["data"]
    assert d["found"] is True
    # Reverse-derived window at the source is a[3:0]; the user only asked for
    # a[0], so every reported window must be narrowed to the overlap.
    assert d["edges"][0]["source_window"] == [0, 0]
    assert d["edges"][-1]["target_window"] == [0, 0]
    assert all(e["source_window"] == [0, 0] for e in d["edges"])
    assert all(e["target_window"] == [0, 0] for e in d["edges"])


# --- path -------------------------------------------------------------------

def test_path_found():
    d = j("path", DB, "top.a", "top.q")["data"]
    assert d["found"] is True and d["length"] == 4


def test_path_same_net():
    d = j("path", DB, "top.a", "top.a")["data"]
    assert d["found"] is True and d["length"] == 0
    assert d["nodes"] == ["top.a"]


def test_path_not_found():
    assert j("path", DB, "top.q", "top.a")["data"]["found"] is False


def test_path_comb_blocks_through_flop():
    assert j("path", DB, "top.a", "top.q", "--comb")["data"]["found"] is False


def test_path_option_smoke():
    for extra in (["--no-ctl"], ["--follow-ctl"], ["--ctl-depth", "1"],
                  ["--comb", "--through-latch"], ["--depth", "10"]):
        code, _, _ = run("path", DB, "top.a", "top.q", *extra)
        assert code == 0


def test_path_render_tolerates_null_kind():
    # A trail edge with no matching driver row has kind=None; the human
    # renderer must not crash concatenating it into the connector.
    from rtltracer.cli import _human
    data = {"from": "a", "to": "b", "found": True, "length": 1,
            "nodes": ["a", "b"],
            "edges": [{"source": "a", "target": "b", "kind": None,
                       "file": None, "line": None, "statement": None}]}
    out = _human("path", data, {"found": True, "length": 1, "_ms": 0})
    assert "via ?" in out


# --- envelope / exit codes --------------------------------------------------

def test_json_envelope_shape():
    d = j("info", DB)
    assert {"tool", "version", "status", "command", "data", "summary"} <= set(d)


def test_unknown_signal_exits_one():
    code, _, err = run("trace", DB, "top.does_not_exist")
    assert code == 1 and "error" in err.lower()


# --- regression: path --comb direction consistency ---

def test_path_comb_target_bit_matches_forward():
    whole = j("path", DB, "top.a", "top.q", "--comb")["data"]
    bit = j("path", DB, "top.a", "top.q[0]", "--comb")["data"]
    assert whole["found"] is False
    assert bit["found"] is False
    assert whole["reason"] == bit["reason"] == "crosses_register"
    assert whole["blocked_by"] == bit["blocked_by"] == "top.u_sub.dout"
    assert whole["sequential_length"] == bit["sequential_length"] == 4


def test_path_comb_target_is_register():
    for target in ("top.u_sub.dout", "top.u_sub.dout[0]"):
        r = j("path", DB, "top.a", target, "--comb")
        d = r["data"]
        assert d["found"] is False and d["comb"] is True
        assert d["reason"] == "target_is_register"
        assert d["blocked_by"] == "top.u_sub.dout"
        assert d["sequential_length"] == 3
        assert r["summary"]["reason"] == "target_is_register"
        assert r["summary"]["sequential_length"] == 3
    code, out, _ = run("path", DB, "top.a", "top.u_sub.dout", "--comb")
    assert code == 0
    assert "(combinational)" in out
    assert "target is a register (3 hops without --comb)" in out


def test_path_comb_target_is_latch():
    d = j("path", DB, "top.a", "top.u_sub.latched", "--comb")["data"]
    assert d["found"] is False
    assert d["reason"] == "target_is_latch"
    assert d["blocked_by"] == "top.u_sub.latched"
    assert d["sequential_length"] == 3
    code, out, _ = run("path", DB, "top.a", "top.u_sub.latched", "--comb")
    assert code == 0 and "target is a latch (3 hops with --through-latch)" in out
    thru = j("path", DB, "top.a", "top.u_sub.latched", "--comb", "--through-latch")["data"]
    assert thru["found"] is True and thru["length"] == 3


def test_path_comb_crosses_register_and_latch():
    code, out, _ = run("path", DB, "top.a", "top.q", "--comb")
    assert code == 0 and "crosses register top.u_sub.dout (4 hops without --comb)" in out
    ql = j("path", DB, "top.a", "top.ql", "--comb")["data"]
    assert ql["found"] is False and ql["reason"] == "crosses_latch"
    assert ql["blocked_by"] == "top.u_sub.latched" and ql["sequential_length"] == 4
    code, out, _ = run("path", DB, "top.a", "top.ql", "--comb")
    assert code == 0 and "crosses latch top.u_sub.latched (4 hops with --through-latch)" in out


def test_path_comb_truly_unreachable_has_no_reason():
    for src, dst in (("top.q", "top.a"), ("top.q", "top.u_sub.dout")):
        d = j("path", DB, src, dst, "--comb")["data"]
        assert d["found"] is False and d["reason"] is None
        assert "blocked_by" not in d and "sequential_length" not in d
        code, out, _ = run("path", DB, src, dst, "--comb")
        assert code == 0 and "no path found" in out


def test_path_comb_diagnosis_respects_depth():
    too_short = j("path", DB, "top.a", "top.u_sub.dout", "--comb", "--depth", "2")["data"]
    assert too_short["found"] is False and too_short["reason"] is None
    exact = j("path", DB, "top.a", "top.u_sub.dout", "--comb", "--depth", "3")["data"]
    assert exact["found"] is False and exact["reason"] == "target_is_register"
    assert exact["sequential_length"] == 3


def test_path_comb_latch_target_behind_clocked_reports_register():
    from rtltracer.cone import Facts, _classify_state_block, _path_search
    con = sqlite3.connect(BITS)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    # bits.a (1) -> bits.mid (4, clocked) -> bits.y (3, latch)
    mid_id = cur.execute("SELECT net_id FROM v_net WHERE net_name = 'mid'").fetchone()[0]
    a_id = cur.execute("SELECT net_id FROM v_net WHERE net_name = 'a'").fetchone()[0]
    y_id = cur.execute("SELECT net_id FROM v_net WHERE net_name = 'y'").fetchone()[0]
    facts = Facts(clocked={mid_id}, latch={y_id}, dead=set(),
                  call_parent={}, body_local=set())
    stop = {mid_id, y_id}
    trail, _, blocked = _path_search(cur, facts, a_id, y_id, None, None,
                                     "forward", 0, stop, 0, check_state_block=True)
    assert trail is None and blocked is not None
    reason, blocker, length = _classify_state_block(cur, facts, stop, y_id, blocked, False)
    assert reason == "crosses_register" and blocker == "bits.mid" and length == 2
    con.close()


def test_path_reverse_widened_flag():
    d = j("path", BITS, "bits.a", "bits.w[3]")["data"]
    assert d["found"] is True
    assert d["edges"][0]["widened"] is True


# --- regression: source-state candidate fallback + stale not quoted ---

def test_source_state_falls_back_across_candidates():
    import hashlib
    from rtltracer.source import source_state
    with tempfile.TemporaryDirectory() as tmp:
        stale = Path(tmp) / "stale.sv"
        good = Path(tmp) / "good.sv"
        stale.write_text("old content", encoding="utf-8")
        good.write_text("new content", encoding="utf-8")
        digest = hashlib.sha256(good.read_bytes()).hexdigest()
        db = Path(tmp) / "src.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE file(id INTEGER PRIMARY KEY, path TEXT, src_file_id INTEGER)")
        con.execute("CREATE TABLE src_file(id INTEGER PRIMARY KEY, path TEXT, digest TEXT)")
        con.execute("INSERT INTO src_file VALUES (1, ?, ?)", (str(stale), digest))
        con.execute("INSERT INTO file VALUES (1, ?, 1)", (str(good),))
        con.commit()
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        assert source_state(cur, str(good))[2] == "current"
        con.close()


def test_source_stale_not_quoted():
    import hashlib
    from rtltracer.source import Source, source_state
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "src.sv"
        src.write_text("line1\nline2\n", encoding="utf-8")
        wrong_digest = "0" * 64
        db = Path(tmp) / "src.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE file(id INTEGER PRIMARY KEY, path TEXT, src_file_id INTEGER)")
        con.execute("CREATE TABLE src_file(id INTEGER PRIMARY KEY, path TEXT, digest TEXT)")
        con.execute("INSERT INTO src_file VALUES (1, ?, ?)", (str(src), wrong_digest))
        con.execute("INSERT INTO file VALUES (1, ?, 1)", (str(src),))
        con.commit()
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        assert source_state(cur, str(src))[2] == "stale"
        assert Source(cur).line(str(src), 1) == (None, "stale")
        con.close()


def test_trace_far_windows_merge_intervals():
    import shutil
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "merge.db"
        shutil.copyfile(SAMEPAIR, db)
        con = sqlite3.connect(db)
        con.execute("UPDATE net_dep SET stmt_id=1, src_lo=6, src_hi=7, tgt_lo=6, tgt_hi=7 WHERE id=2")
        con.commit()
        con.close()
        d = j("trace", str(db), "samepair.y@[0:7]")["data"]
        assert len(d["hops"]) == 1
        fw = d["hops"][0]["far_windows"]
        assert fw.get("samepair.a") == [[0, 3], [6, 7]]


def test_offset_select_out_of_range():
    code, _, _ = run("trace", BITS, "bits.y@[99]")
    assert code == 1
    assert j("trace", BITS, "bits.y@[99]")["errors"][0]["code"] == "BAD_SELECT"


# --- rebind + source-availability warnings ---------------------------------

_SEAL_DDL = (
    "CREATE TABLE v_db_info(schema_version INT, tool TEXT, tool_version TEXT, "
    "slang_version TEXT, producer_revision TEXT, top TEXT, analysis_status TEXT, "
    "error_count INT, unresolved_count INT, empty_procedure_count INT, "
    "duplicate_path_count INT, recursion_count INT, truncated_call_count INT, "
    "checker_inst_count INT, unanalysed_inst_count INT, config_digest TEXT)")


def _rebindable_db(path: Path, src_file_path: str, digest: str) -> None:
    """A minimal database rebind can open: a v23 seal plus one file/src_file."""
    con = sqlite3.connect(path)
    con.execute(_SEAL_DDL)
    con.execute("INSERT INTO v_db_info(schema_version) VALUES (23)")
    con.execute("CREATE TABLE file(id INTEGER PRIMARY KEY, path TEXT, src_file_id INTEGER)")
    con.execute("CREATE TABLE src_file(id INTEGER PRIMARY KEY, path TEXT, digest TEXT)")
    con.execute("INSERT INTO src_file VALUES (1, ?, ?)", (src_file_path, digest))
    con.execute("INSERT INTO file VALUES (1, ?, 1)", (src_file_path,))
    con.commit()
    con.close()


def _src_path(db: Path) -> str:
    con = sqlite3.connect(db)
    row = con.execute("SELECT path FROM src_file").fetchone()
    con.close()
    return row[0]


def test_rebind_rewrites_path_by_content_hash():
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        f = root / "mod.sv"
        f.write_text("module m; endmodule\n", encoding="utf-8")
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        db = Path(tmp) / "d.db"
        _rebindable_db(db, "/gone/mod.sv", digest)
        d = j("rebind", str(db), "--src-root", str(root))
        assert d["summary"]["matched"] == 1 and d["summary"]["resolved"] is True
        new_path = _src_path(db)
        assert Path(new_path).is_absolute() and Path(new_path).exists()
        assert hashlib.sha256(Path(new_path).read_bytes()).hexdigest() == digest


def test_rebind_matches_windows_stored_path():
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        f = root / "mod.sv"
        f.write_text("module m; endmodule\n", encoding="utf-8")
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        db = Path(tmp) / "d.db"
        _rebindable_db(db, r"C:\proj\src\mod.sv", digest)  # export machine path
        d = j("rebind", str(db), "--src-root", str(root))
        assert d["summary"]["matched"] == 1 and d["summary"]["resolved"] is True
        assert d["data"]["files"][0]["basename"] == "mod.sv"
        assert Path(_src_path(db)).exists()


def test_rebind_skips_same_name_different_content():
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        (root / "mod.sv").write_text("different bytes\n", encoding="utf-8")
        digest = hashlib.sha256(b"the original bytes\n").hexdigest()
        db = Path(tmp) / "d.db"
        _rebindable_db(db, "/gone/mod.sv", digest)
        d = j("rebind", str(db), "--src-root", str(root))
        assert d["summary"]["matched"] == 0 and d["summary"]["resolved"] is False
        assert _src_path(db) == "/gone/mod.sv"  # kept, never NULL


def test_rebind_is_idempotent():
    import hashlib
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        f = root / "mod.sv"
        f.write_text("x\n", encoding="utf-8")
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        db = Path(tmp) / "d.db"
        _rebindable_db(db, "/gone/mod.sv", digest)
        d1 = j("rebind", str(db), "--src-root", str(root))
        p1 = _src_path(db)
        d2 = j("rebind", str(db), "--src-root", str(root))
        p2 = _src_path(db)
        assert p1 == p2
        assert d1["summary"]["matched"] == d2["summary"]["matched"] == 1


def test_rebind_bad_root_exits_one():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "d.db"
        _rebindable_db(db, "/gone/mod.sv", "0" * 64)
        missing = str(Path(tmp) / "nope")
        code, _, _ = run("rebind", str(db), "--src-root", missing)
        assert code == 1
        assert j("rebind", str(db), "--src-root", missing)["errors"][0]["code"] == "REBIND_BAD_ROOT"


def test_trace_warns_on_stale_source_at_top():
    import shutil
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "s.db"
        shutil.copyfile(DB, db)
        con = sqlite3.connect(db)
        con.execute("UPDATE src_file SET digest = ?", ("0" * 64,))
        con.commit()
        con.close()
        code, out, _ = run("trace", str(db), "top.q")
        assert code == 0
        first = out.splitlines()[0]
        assert first.startswith("warning: ") and "changed since export" in first
        assert "run the `rebind` subcommand" in out
        d = j("trace", str(db), "top.q")
        assert "SOURCE_STALE" in [x["code"] for x in d["diagnostics"]]
        # results still produced; stale hops give location only, never quoted text
        assert d["data"]["hops"]
        assert all(h["statement"] is None for h in d["data"]["hops"] if h["source"] == "stale")
        assert any(h.get("file") and h.get("line") for h in d["data"]["hops"])


def test_trace_warns_on_missing_source_at_top():
    import shutil
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "s.db"
        shutil.copyfile(DB, db)
        con = sqlite3.connect(db)
        con.execute("UPDATE src_file SET path = '/gone/x.sv'")
        con.execute("UPDATE file SET path = '/gone/x.sv'")
        con.commit()
        con.close()
        code, out, _ = run("trace", str(db), "top.q")
        assert code == 0
        first = out.splitlines()[0]
        assert first.startswith("warning: ") and "not found" in first
        assert "if the source is available" in out
        d = j("trace", str(db), "top.q")
        assert "SOURCE_MISSING" in [x["code"] for x in d["diagnostics"]]


def test_info_stale_shows_remediation():
    import shutil
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "s.db"
        shutil.copyfile(DB, db)
        con = sqlite3.connect(db)
        con.execute("UPDATE src_file SET digest = ?", ("0" * 64,))
        con.commit()
        con.close()
        code, out, _ = run("info", str(db))
        assert code == 0 and "restore the original source" in out
        assert j("info", str(db))["summary"]["sources_stale"] >= 1


def _run_standalone() -> int:
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"  ok   {name}")
        except Exception as e:
            failed += 1
            print(f"  FAIL {name}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_run_standalone())
