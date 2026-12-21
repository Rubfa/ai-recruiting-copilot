"""B2 冻结契约：场景一图拓扑快照（节点/边/条件分支/路由结果）。

拆分节点实现到 app/engine/nodes/* 前后，本快照必须完全一致。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.domain.enums import HardGateStatus, RunStatus
from app.engine.graph import (
    SCENE1_AUX_NODES,
    SCENE1_MAIN_NODES,
    SCENE1_NODE_NAMES,
    _after_blue_team_reflect,
    _after_evidence_verify,
    _after_extract,
    _after_hard_filter,
    _after_hr_gate,
    _after_ingest,
    _after_match,
    _after_validate,
    build_screening_graph,
)


class _Registry:
    def list(self):
        return []


def _builder_snapshot():
    deps = SimpleNamespace(
        bundle=SimpleNamespace(rubric={}),
        provider=SimpleNamespace(mode="mock"),
        registry=_Registry(),
        store=None,
    )
    graph = build_screening_graph(deps)
    return {
        "nodes": list(graph.nodes),
        "edges": sorted(graph.edges),
        "branches": {k: sorted(v.keys()) for k, v in graph.branches.items()},
    }


def test_scene1_node_names_snapshot():
    assert SCENE1_MAIN_NODES == (
        "ingest_parse",
        "extract_profile",
        "hard_filter",
        "match_draft",
        "evidence_verify",
        "aggregate_score",
        "blue_team_reflect",
        "hr_gate",
        "question_gen",
        "question_validate",
        "lock_question_set",
        "persist_and_notify",
    )
    assert SCENE1_AUX_NODES == (
        "repair_evidence",
        "question_supplement",
        "rejected_hard_gate",
        "needs_manual_education",
    )
    assert len(SCENE1_NODE_NAMES) == 16


def test_scene1_graph_edges_and_branches_snapshot():
    snap = _builder_snapshot()
    assert snap["nodes"] == [
        "ingest_parse",
        "extract_profile",
        "hard_filter",
        "match_draft",
        "evidence_verify",
        "aggregate_score",
        "blue_team_reflect",
        "hr_gate",
        "question_gen",
        "question_validate",
        "lock_question_set",
        "persist_and_notify",
        "repair_evidence",
        "question_supplement",
        "rejected_hard_gate",
        "needs_manual_education",
    ]
    assert snap["edges"] == [
        ("__start__", "ingest_parse"),
        ("aggregate_score", "blue_team_reflect"),
        ("lock_question_set", "persist_and_notify"),
        ("needs_manual_education", "persist_and_notify"),
        ("persist_and_notify", "__end__"),
        ("question_gen", "question_validate"),
        ("question_supplement", "question_gen"),
        ("rejected_hard_gate", "persist_and_notify"),
        ("repair_evidence", "evidence_verify"),
    ]
    assert snap["branches"] == {
        "ingest_parse": ["_after_ingest"],
        "extract_profile": ["_after_extract"],
        "hard_filter": ["_after_hard_filter"],
        "match_draft": ["_after_match"],
        "evidence_verify": ["_after_evidence_verify"],
        "blue_team_reflect": ["_after_blue_team_reflect"],
        "hr_gate": ["_after_hr_gate"],
        "question_validate": ["_after_validate"],
    }


def test_scene1_routing_matrix_snapshot():
    assert _after_ingest({"rerun_from": "match_draft", "parsed_text": "x"}) == "match_draft"
    assert _after_ingest({"status": RunStatus.ERROR.value, "parsed_text": "x"}) == "persist_and_notify"
    assert _after_ingest({"parsed_text": " "}) == "persist_and_notify"
    assert _after_ingest({"parsed_text": "x"}) == "extract_profile"

    assert _after_extract({"status": RunStatus.ERROR.value, "profile": {}}) == "persist_and_notify"
    assert _after_extract({"status": RunStatus.PENDING.value, "profile": {"x": 1}}) == "hard_filter"
    assert _after_extract({}) == "persist_and_notify"

    assert _after_hard_filter({"hard_gate": {"status": HardGateStatus.PASSED.value}}) == "match_draft"
    assert _after_hard_filter({"hard_gate": {"status": HardGateStatus.REJECTED.value}}) == "rejected_hard_gate"
    assert _after_hard_filter({"hard_gate": {"status": "unknown"}}) == "needs_manual_education"
    assert _after_hard_filter({}) == "needs_manual_education"

    assert _after_match({"status": RunStatus.ERROR.value, "dimensions": []}) == "persist_and_notify"
    assert _after_match({"dimensions": None}) == "persist_and_notify"
    assert _after_match({"dimensions": []}) == "evidence_verify"

    assert _after_evidence_verify({"repair_misses": [{"x": 1}]}) == "repair_evidence"
    assert _after_evidence_verify({"repair_misses": []}) == "aggregate_score"

    assert _after_blue_team_reflect({"route_after_reflection": "self"}) == "blue_team_reflect"
    assert _after_blue_team_reflect({}) == "hr_gate"

    assert _after_hr_gate({"route_after_hr": "hold"}) == "hold"
    assert _after_hr_gate({"route_after_hr": "reject"}) == "reject"
    assert _after_hr_gate({"route_after_hr": "illegal"}) == "persist_and_notify"
    assert _after_hr_gate({}) == "persist_and_notify"

    assert _after_validate({"route_after_validate": "lock"}) == "lock_question_set"
    assert _after_validate({"route_after_validate": "supplement"}) == "question_supplement"
    assert _after_validate({"route_after_validate": "x"}) == "persist_and_notify"
    assert _after_validate({}) == "persist_and_notify"