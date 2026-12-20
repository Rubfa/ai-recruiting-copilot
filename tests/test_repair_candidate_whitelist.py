"""S3 候选-2 P1-1：repair 候选白名单与跨维隔离回归测试。

覆盖独立复评 P1-1：
- repair handler / graph 装配 / 共享校验三层过滤候选外 evidence_id；
- 非法 repair 输出不得导致其他维度被跨维重复降级；
- 可选维失败降级为 optional_missing / 0 分，核心维 7.0 不变；
- 重复 id 去重、非候选 id 丢弃、他维已用 id 不得抢占；
- 直接调用共享校验时 allowed_evidence_ids_by_dim 生效且不传参保持旧行为；
- 落库 evidence_spans 仅来自最终 state 白名单，无伪造/候选外 ID。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from app.core.config import load_config
from app.core.settings import REPO_ROOT, Settings
from app.domain.enums import LLMMode
from app.engine import ScreeningEngine
from app.providers.llm import LLMRequest, LLMResponse, MockProvider
from app.services.evidence_validation import (
    load_dimension_rules,
    validate_dimension_evidence,
)
from app.skills import build_registry
from app.skills.scenario1 import rubric_public_dims

pytestmark = pytest.mark.integration

JOB = {
    "job_id": "job-be-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

PASS = {"decision": "通过", "reason": "证据充分，进入面试"}

PII_RESUME = """# 个人简历
## 基本信息
姓名：李雷
电话：13800138000
邮箱：lilei@example.com
求职意向：后端开发工程师

## 教育背景
2014-2018 本科 计算机科学与技术 北辰大学

## 工作经历
2018-2023 后端开发工程师 星河科技
负责订单系统与推荐系统后端开发，使用 Python、FastAPI、PostgreSQL、Redis。
主导服务拆分，接口 P99 延迟下降 60%，团队 5 人协作交付。

## 项目经历
2021-2023 智能推荐平台 核心开发
负责推荐服务与特征工程，使用 Python 与 Redis。
吞吐提升 3 倍，延迟降低 40%。

## 技能清单
Python、FastAPI、PostgreSQL、Redis、Kafka、Docker
"""

PROFILE_A = {
    "major": "计算机科学与技术",
    "degree": "本科",
    "years": 5,
    "skills": ["Python", "FastAPI", "PostgreSQL", "Redis"],
}


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        llm_mode=LLMMode.MOCK,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 's3.sqlite'}",
        checkpoint_db_path=str(tmp_path / "s3-checkpoints.sqlite"),
        sqlite_busy_timeout_ms=5000,
        local_object_dir=str(tmp_path / "objects"),
        redis_url=None,
        config_dir=REPO_ROOT / "config",
    )


async def _run_engine(
    tmp_path: Path,
    app_id: str,
    *,
    provider: MockProvider,
    doc_id: str | None = None,
    pass_hr: bool = False,
) -> tuple[Any, MockProvider]:
    eng = ScreeningEngine(_settings(tmp_path), provider=provider, registry=build_registry())
    async with eng:
        target_doc = doc_id or f"resume:{app_id}"
        if doc_id:
            await eng.store.save_document(
                {
                    "doc_id": doc_id,
                    "kind": "resume",
                    "source_channel": "upload",
                    "filename": "resume-whitelist.md",
                    "sha256": hashlib.sha256(PII_RESUME.encode("utf-8")).hexdigest(),
                    "parser": "markdown",
                    "parse_status": "parsed",
                    "injection_hits": [],
                }
            )
        res = await eng.start(app_id, JOB, resume_text=PII_RESUME, resume_doc_id=target_doc)
        final = res
        if pass_hr:
            final = await eng.resume(app_id, PASS)
        return final, provider


class RepairStealProvider(MockProvider):
    """在 Mock 输出上按 purpose 注入伪造/候选外/跨维 evidence_ids 与篡改。"""

    def __init__(
        self,
        *,
        victim_id: str,
        initial_overrides: dict[str, dict[str, Any]] | None = None,
        repair_mode: str = "victim",
        tamper_repair: bool = False,
    ) -> None:
        super().__init__()
        self.victim_id = victim_id
        self.initial_overrides = initial_overrides or {}
        self.repair_mode = repair_mode
        self.tamper_repair = tamper_repair
        self.repair_misses: list[list[dict[str, Any]]] = []
        self.delivered_ids: dict[str, list[str]] = {}

    async def complete(self, request: LLMRequest) -> LLMResponse:
        resp = await super().complete(request)
        if request.purpose not in ("match_scores", "repair_evidence"):
            return resp
        data = json.loads(resp.content)
        if request.purpose == "match_scores":
            for dim in data.get("dimensions", []):
                override = self.initial_overrides.get(dim["id"])
                if override:
                    dim.update(override)
        elif request.purpose == "repair_evidence":
            misses = request.input_data.get("misses") or []
            self.repair_misses.append(misses)
            miss_map = {m["id"]: m for m in misses}
            for dim in data.get("dimensions", []):
                miss = miss_map.get(dim["id"], {})
                candidates = list(miss.get("candidate_evidence_ids") or [])
                mode = self.repair_mode
                if mode == "legal":
                    ids = [candidates[0]] if candidates else []
                elif mode == "legal_project":
                    # 选不与其他维度撞句的项目经历候选（验证合法修复不误伤他维）
                    project_ids = [c for c in candidates if ":project_experience." in c]
                    ids = [project_ids[0]] if project_ids else (candidates[:1] or [])
                elif mode == "mixed":
                    ids = ([candidates[0]] if candidates else []) + [
                        self.victim_id,
                        "ev:forged:random",
                    ]
                elif mode == "victim":
                    ids = [self.victim_id]
                elif mode == "random":
                    ids = ["ev:forged:unknown-other"]
                elif mode == "duplicate_legal":
                    ids = [candidates[0], candidates[0]] if candidates else []
                elif mode == "duplicate_victim":
                    ids = [self.victim_id, self.victim_id]
                else:  # pragma: no cover - 测试参数防御
                    raise AssertionError(f"unknown repair_mode: {mode}")
                dim["evidence_ids"] = ids
                if self.tamper_repair:
                    dim["score"] = 9.9
                    dim["status"] = "optional_missing"
                    dim["confidence"] = 0.01
                    dim["gap"] = "篡改后的缺口"
                self.delivered_ids[dim["id"]] = ids
        resp.content = json.dumps(data, ensure_ascii=False)
        return resp


def _dims(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {d["id"]: d for d in report["dimensions"]}


def _flag_ids(report: dict[str, Any], prefix: str) -> set[str]:
    return {
        str(f).split(":", 1)[1]
        for f in report.get("flags", [])
        if str(f).startswith(prefix)
    }


def _entry(
    eid: str,
    slot: str,
    field: str,
    quote: str,
    text: str,
    *,
    doc_id: str = "doc-u",
    section_id: str = "sec-1",
    section_label: str = "工作经历",
) -> dict[str, Any]:
    start = text.index(quote)
    end = start + len(quote)
    return {
        "evidence_id": eid,
        "doc_id": doc_id,
        "field": f"{slot}.{field}",
        "slot": slot,
        "item_index": 0,
        "field_in_item": field,
        "section_id": section_id,
        "section_label": section_label,
        "quote": quote,
        "char_start": start,
        "char_end": end,
        "sha256": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
    }


def _dim(dim_id: str, evidence_ids: list[str], **over: Any) -> dict[str, Any]:
    rubric = {d["id"]: d for d in rubric_public_dims(load_config())}
    base = dict(rubric[dim_id])
    base.update(
        {
            "status": "scored",
            "score": 7.0,
            "quote": "",
            "span": None,
            "gap": "",
            "confidence": 0.8,
            "evidence_ids": evidence_ids,
        }
    )
    base.update(over)
    return base


# --------------------------------------------------------------------------- #
# A. P1-1 原始故障：repair 将 d02 合法证据塞给 d01，d02 不得被降级
# --------------------------------------------------------------------------- #
async def test_p1_repair_cannot_steal_other_dimension_evidence(tmp_path: Path) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]
    assert base_rep["total"] == 59.6 and base_rep["score_status"] == "scored"
    assert base_dims["d02"]["status"] == "scored" and base_dims["d02"]["score"] == 7.0

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_mode="victim",
        tamper_repair=True,
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    assert len(prov.repair_misses) == 1 and len(prov.repair_misses[0]) == 1
    miss = prov.repair_misses[0][0]
    assert miss["id"] == "d01"
    assert victim_id not in miss["candidate_evidence_ids"]
    # repair 篡改字段不会生效：d01 走完 1 次 repair 仍失败 → 核心维降级
    assert dims["d01"]["status"] == "insufficient_evidence"
    assert dims["d01"]["score"] is None
    assert dims["d01"]["evidence_ids"] == []
    assert dims["d01"]["quote"] == ""
    assert dims["d01"]["span"] is None
    # 其他维度保持基线：d02 不得因 d01 抢证据被跨维重复降级
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["score"] == base_dims["d02"]["score"] == 7.0
    assert dims["d02"]["evidence_ids"] == [victim_id]
    assert dims["d02"]["quote"] == base_dims["d02"]["quote"]
    assert dims["d02"]["span"] is not None
    assert rep["total"] is None
    assert rep["score_status"] == "insufficient_evidence"
    downgraded = _flag_ids(rep, "evidence_downgraded:")
    assert "d01" in downgraded and "d02" not in downgraded
    assert "d02" not in _flag_ids(rep, "optional_dim_zeroed:")
    assert "d02" not in _flag_ids(rep, "insufficient_core:")
    assert not (res.state.get("repair_candidate_whitelist") or {})


# --------------------------------------------------------------------------- #
# B. 混合输入：合法候选 + 伪造 + 他维已用 → 仅保留合法候选
# --------------------------------------------------------------------------- #
async def test_repair_mixed_legal_victim_and_random_keeps_only_candidate(
    tmp_path: Path,
) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_mode="mixed",
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    miss = prov.repair_misses[0][0]
    legal_candidate = miss["candidate_evidence_ids"][0]
    assert prov.delivered_ids["d01"] == [
        legal_candidate,
        victim_id,
        "ev:forged:random",
    ]
    assert dims["d01"]["status"] == "scored"
    assert dims["d01"]["score"] == 7.0
    assert dims["d01"]["evidence_ids"] == [legal_candidate]
    assert dims["d01"]["quote"] and dims["d01"]["span"] is not None
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["score"] == base_dims["d02"]["score"]
    assert dims["d02"]["evidence_ids"] == [victim_id]
    assert dims["d02"]["quote"] == base_dims["d02"]["quote"]
    assert rep["total"] == base_rep["total"] == 59.6
    assert rep["score_status"] == "scored"
    downgraded = _flag_ids(rep, "evidence_downgraded:")
    assert "d01" not in downgraded and "d02" not in downgraded
    assert not (res.state.get("repair_candidate_whitelist") or {})


# --------------------------------------------------------------------------- #
# C. 非候选 / 重复 / 他维已用 id 单独覆盖
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("mode", "expect_scored", "expect_total"),
    [
        ("random", False, None),
        ("duplicate_legal", True, 59.6),
        ("duplicate_victim", False, None),
        ("victim", False, None),
    ],
)
async def test_repair_edge_ids_never_downgrade_other_dimensions(
    tmp_path: Path, mode: str, expect_scored: bool, expect_total: float | None
) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_mode=mode,
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)
    miss = prov.repair_misses[0][0]
    legal_candidate = miss["candidate_evidence_ids"][0]

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    # 任何场景都不得把 d02 的合法证据判给 d01 后连累 d02
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["score"] == base_dims["d02"]["score"]
    assert dims["d02"]["evidence_ids"] == [victim_id]
    assert dims["d02"]["quote"] == base_dims["d02"]["quote"]
    assert "d02" not in _flag_ids(rep, "evidence_downgraded:")
    assert "d02" not in _flag_ids(rep, "optional_dim_zeroed:")

    if expect_scored:
        assert dims["d01"]["status"] == "scored"
        assert dims["d01"]["score"] == 7.0
        # 重复合法 id 必须去重为单个
        assert dims["d01"]["evidence_ids"] == [legal_candidate]
        assert rep["total"] == expect_total
        assert "d01" not in _flag_ids(rep, "evidence_downgraded:")
    else:
        assert dims["d01"]["status"] == "insufficient_evidence"
        assert dims["d01"]["score"] is None
        assert dims["d01"]["evidence_ids"] == []
        assert rep["total"] is None
        assert "d01" in _flag_ids(rep, "evidence_downgraded:")
    assert not (res.state.get("repair_candidate_whitelist") or {})


# --------------------------------------------------------------------------- #
# D. 可选维：非法 repair 输出只降级 d08 为 optional_missing / 0，不影响核心维和 total
# --------------------------------------------------------------------------- #
async def test_optional_dim_repair_theft_downgrades_only_optional_dim(
    tmp_path: Path,
) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]
    assert base_rep["total"] == 59.6

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={
            "d08": {
                "status": "scored",
                "score": 7.5,
                "confidence": 0.9,
                "gap": "",
                "evidence_ids": ["ev:forged:d08"],
            }
        },
        repair_mode="victim",
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    assert len(prov.repair_misses) == 1 and len(prov.repair_misses[0]) == 1
    miss = prov.repair_misses[0][0]
    assert miss["id"] == "d08"
    assert victim_id not in miss["candidate_evidence_ids"]
    assert dims["d08"]["status"] == "optional_missing"
    assert dims["d08"]["score"] == 0.0
    assert dims["d08"]["evidence_ids"] == []
    assert dims["d08"]["quote"] == ""
    assert dims["d08"]["span"] is None
    assert "d08" in _flag_ids(rep, "optional_dim_zeroed:")
    assert "d08" in _flag_ids(rep, "evidence_downgraded:")
    # 核心维 d02 与其余维度不变，total 仍为基线
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["score"] == 7.0
    assert dims["d02"]["evidence_ids"] == [victim_id]
    assert "d02" not in _flag_ids(rep, "evidence_downgraded:")
    assert rep["total"] == 59.6
    assert rep["score_status"] == "scored"
    assert not (res.state.get("repair_candidate_whitelist") or {})


# --------------------------------------------------------------------------- #
# E. 直测共享校验 allowed_evidence_ids_by_dim
# --------------------------------------------------------------------------- #
def test_validate_shared_allowed_evidence_ids_by_dim() -> None:
    bundle = load_config()
    rules = load_dimension_rules(bundle.taxonomy)
    text = "负责订单系统开发\n负责推荐服务开发\n"
    resp_a = "负责订单系统开发"
    resp_b = "负责推荐服务开发"
    catalog = [
        _entry("ev:doc-e:resp:a", "work_experience", "responsibilities", resp_a, text),
        _entry("ev:doc-e:resp:b", "work_experience", "responsibilities", resp_b, text),
    ]
    base_dims = [
        _dim("d01", ["ev:doc-e:resp:a"]),
        _dim("d02", ["ev:doc-e:resp:b"]),
    ]

    # 不传白名单：旧行为，全部合法
    res0 = validate_dimension_evidence(
        json.loads(json.dumps(base_dims)),
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-e",
        parsed_text=text,
    )
    assert res0["misses"] == []
    assert res0["dimensions"][0]["evidence_ids"] == ["ev:doc-e:resp:a"]
    assert res0["dimensions"][1]["evidence_ids"] == ["ev:doc-e:resp:b"]

    # 传白名单但 d01 引用了 d02 的合法证据：按候选外丢弃，d02 不受影响
    tampered = json.loads(json.dumps(base_dims))
    tampered[0]["evidence_ids"] = ["ev:doc-e:resp:b"]
    res1 = validate_dimension_evidence(
        tampered,
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-e",
        parsed_text=text,
        allowed_evidence_ids_by_dim={"d01": {"ev:doc-e:resp:a"}},
    )
    assert res1["invalid_evidence_ids"]["ev:doc-e:resp:b"] == "not_in_candidate_set"
    reasons = {m["id"]: m["reason"] for m in res1["misses"]}
    assert reasons == {"d01": "evidence_validation_failed"}
    assert res1["misses"][0]["invalid_ids"] == ["ev:doc-e:resp:b"]
    out = {d["id"]: d for d in res1["dimensions"]}
    assert out["d01"]["evidence_ids"] == [] and out["d01"]["status"] == "scored"
    assert out["d01"]["quote"] == "" and out["d01"]["span"] is None
    assert out["d02"]["evidence_ids"] == ["ev:doc-e:resp:b"]
    assert out["d02"]["quote"] == resp_b and out["d02"]["span"] is not None

    # 白名单允许的维度正常通过
    res2 = validate_dimension_evidence(
        json.loads(json.dumps(base_dims)),
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-e",
        parsed_text=text,
        allowed_evidence_ids_by_dim={"d01": {"ev:doc-e:resp:a"}},
    )
    assert res2["misses"] == []
    assert res2["dimensions"][0]["evidence_ids"] == ["ev:doc-e:resp:a"]
    assert res2["dimensions"][1]["evidence_ids"] == ["ev:doc-e:resp:b"]


# --------------------------------------------------------------------------- #
# F. 正向回归与仍失败降级
# --------------------------------------------------------------------------- #
async def test_positive_repair_legal_candidate_and_tampered_fields_restored(
    tmp_path: Path,
) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    victim_id = _dims(base_rep)["d02"]["evidence_ids"][0]
    assert base_rep["total"] == 59.6

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d03": {"evidence_ids": ["ev:forged:d03"]}},
        repair_mode="legal_project",
        tamper_repair=True,
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)
    base_dims = _dims(base_rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    miss = prov.repair_misses[0][0]
    assert miss["id"] == "d03"
    legal_candidate = prov.delivered_ids["d03"][0]
    assert legal_candidate in miss["candidate_evidence_ids"]
    assert ":project_experience." in legal_candidate
    assert victim_id not in miss["candidate_evidence_ids"]
    # repair 篡改的 score/status/confidence/gap 全部被还原为 miss 原值
    assert dims["d03"]["status"] == "scored"
    assert dims["d03"]["score"] == miss["score"] == 7.0
    assert dims["d03"]["confidence"] == miss["confidence"]
    assert dims["d03"]["gap"] == miss["gap"]
    assert dims["d03"]["evidence_ids"] == [legal_candidate]
    assert dims["d03"]["quote"] and dims["d03"]["span"] is not None
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["evidence_ids"] == [victim_id]
    # 其余维度（含 d04）不得被合法修复误伤
    assert dims["d04"]["status"] == "scored"
    assert dims["d04"]["score"] == base_dims["d04"]["score"]
    assert dims["d04"]["evidence_ids"] == base_dims["d04"]["evidence_ids"]
    assert rep["total"] == 59.6 and rep["score_status"] == "scored"
    assert "d03" not in _flag_ids(rep, "evidence_downgraded:")
    assert "d04" not in _flag_ids(rep, "evidence_downgraded:")
    assert "d02" not in _flag_ids(rep, "evidence_downgraded:")
    assert not (res.state.get("repair_candidate_whitelist") or {})


async def test_repair_still_failing_downgrades_only_target_core_dim(
    tmp_path: Path,
) -> None:
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]

    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d03": {"evidence_ids": ["ev:forged:d03"]}},
        repair_mode="victim",
    )
    res, _ = await _run_engine(tmp_path / "adv", "app-w", provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    miss = prov.repair_misses[0][0]
    assert miss["id"] == "d03"
    assert victim_id not in miss["candidate_evidence_ids"]
    assert dims["d03"]["status"] == "insufficient_evidence"
    assert dims["d03"]["score"] is None
    assert dims["d03"]["evidence_ids"] == []
    assert dims["d03"]["quote"] == ""
    assert dims["d02"]["status"] == "scored"
    assert dims["d02"]["score"] == 7.0
    assert dims["d02"]["evidence_ids"] == [victim_id]
    assert rep["total"] is None and rep["score_status"] == "insufficient_evidence"
    assert "d03" in _flag_ids(rep, "evidence_downgraded:")
    assert "d02" not in _flag_ids(rep, "evidence_downgraded:")


# --------------------------------------------------------------------------- #
# G. 落库 evidence_spans 仅来自最终 state 白名单，无伪造/候选外 ID
# --------------------------------------------------------------------------- #
async def test_evidence_spans_persist_only_valid_state_whitelist_after_repair(
    tmp_path: Path,
) -> None:
    doc_id = "doc-whitelist-engine"
    base_res, _ = await _run_engine(
        tmp_path / "base", "app-w", provider=MockProvider(), doc_id=doc_id
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    victim_id = base_dims["d02"]["evidence_ids"][0]
    assert victim_id.startswith(f"ev:{doc_id}:")

    app_id = "app-whitelist-engine"
    prov = RepairStealProvider(
        victim_id=victim_id,
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_mode="mixed",
    )
    res, _ = await _run_engine(
        tmp_path / "adv", app_id, provider=prov, doc_id=doc_id, pass_hr=True
    )
    rep = res.state["match_report"]
    dims = _dims(rep)
    assert res.status == "completed"
    assert rep["total"] == 59.6
    assert dims["d01"]["status"] == "scored"
    assert dims["d01"]["span"] is not None
    assert dims["d02"]["status"] == "scored"

    final_ids = set(res.state["evidence_ids"])
    assert final_ids
    conn = sqlite3.connect(str(tmp_path / "adv" / "s3.sqlite"))
    conn.row_factory = sqlite3.Row
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT evidence_id, doc_id, field, quote, char_start, char_end FROM evidence_spans "
                "WHERE doc_id=?",
                (doc_id,),
            )
        ]
    finally:
        conn.close()
    stored_ids = {r["evidence_id"] for r in rows}
    assert stored_ids == final_ids
    assert not any("forged" in eid or eid == victim_id for eid in stored_ids)
    d01_rows = [r for r in rows if r["field"] == "dim:d01"]
    assert len(d01_rows) == 1
    assert d01_rows[0]["quote"] == dims["d01"]["quote"]
    assert d01_rows[0]["quote"] != base_dims["d02"]["quote"]
    d02_rows = [r for r in rows if r["field"] == "dim:d02"]
    assert len(d02_rows) == 1 and d02_rows[0]["quote"] == base_dims["d02"]["quote"]
