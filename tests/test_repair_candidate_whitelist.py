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
    normalize_quote_key,
    validate_dimension_evidence,
)
from app.services.pii import build_llm_redacted_text
from app.skills import SkillContext, build_registry
from app.skills.manifest import default_manifest_dir, load_manifests_dir, validate_payload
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
    resume_text: str | None = None,
    registry: Any | None = None,
) -> tuple[Any, MockProvider]:
    text = PII_RESUME if resume_text is None else resume_text
    eng = ScreeningEngine(
        _settings(tmp_path),
        provider=provider,
        registry=registry if registry is not None else build_registry(),
    )
    async with eng:
        target_doc = doc_id or f"resume:{app_id}"
        if doc_id:
            await eng.store.save_document(
                {
                    "doc_id": doc_id,
                    "kind": "resume",
                    "source_channel": "upload",
                    "filename": "resume-whitelist.md",
                    "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "parser": "markdown",
                    "parse_status": "parsed",
                    "injection_hits": [],
                }
            )
        res = await eng.start(app_id, JOB, resume_text=text, resume_doc_id=target_doc)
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
        custom_ids: list[str] | None = None,
        repair_ids_by_dim: dict[str, list[str]] | None = None,
    ) -> None:
        super().__init__()
        self.victim_id = victim_id
        self.initial_overrides = initial_overrides or {}
        self.repair_mode = repair_mode
        self.tamper_repair = tamper_repair
        self.custom_ids = list(custom_ids) if custom_ids is not None else []
        self.repair_ids_by_dim = {
            str(k): list(v) for k, v in (repair_ids_by_dim or {}).items()
        }
        self.repair_misses: list[list[dict[str, Any]]] = []
        self.repair_requests: list[LLMRequest] = []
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
            self.repair_requests.append(request)
            miss_map = {m["id"]: m for m in misses}
            for dim in data.get("dimensions", []):
                miss = miss_map.get(dim["id"], {})
                candidates = list(miss.get("candidate_evidence_ids") or [])
                mode = self.repair_mode
                if dim["id"] in self.repair_ids_by_dim:
                    # 按维度直接注入指定 evidence_id（用于同句异 ID 等负例）
                    ids = list(self.repair_ids_by_dim[dim["id"]])
                elif mode == "custom":
                    ids = list(self.custom_ids)
                elif mode == "legal":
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


# --------------------------------------------------------------------------- #
# H. 候选-3 P1-1 残留：同句异 ID（claimed_quotes）三层拦截
# --------------------------------------------------------------------------- #
SAME_SENTENCE_QUOTE = "主导服务拆分，接口 P99 延迟下降 60%，团队 5 人协作交付。"
AWARDS_RESUME = PII_RESUME + "\n## 荣誉奖项\n2023 年度优秀员工\n"


def _same_sentence_ids(doc_id: str) -> tuple[str, str]:
    start = PII_RESUME.index(SAME_SENTENCE_QUOTE)
    end = start + len(SAME_SENTENCE_QUOTE)
    return (
        f"ev:{doc_id}:work_experience.responsibilities:{start}:{end}",
        f"ev:{doc_id}:work_experience.achievements:{start}:{end}",
    )


async def test_core_repair_same_sentence_alt_id_cannot_steal_legit_quote(
    tmp_path: Path,
) -> None:
    """核心维 d01 的 repair 输出与 d04 同句异 ID：handler/装配/共享校验拦截，d04 不受损。"""
    app_id = "app-same-core"
    doc_id = f"resume:{app_id}"
    base_res, _ = await _run_engine(
        tmp_path / "base", app_id, provider=MockProvider()
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    assert base_rep["total"] == 59.6
    d04_id = base_dims["d04"]["evidence_ids"][0]
    assert d04_id == f"ev:{doc_id}:work_experience.achievements:190:224"
    alt_id, ach_id = _same_sentence_ids(doc_id)
    assert ach_id == d04_id
    assert base_dims["d04"]["quote"] == SAME_SENTENCE_QUOTE

    prov = RepairStealProvider(
        victim_id=base_dims["d02"]["evidence_ids"][0],
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_ids_by_dim={"d01": [alt_id]},
    )
    res, _ = await _run_engine(tmp_path / "adv", app_id, provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    miss = prov.repair_misses[0][0]
    # 第三层（共享校验）最终候选已剔除同句异 ID
    assert alt_id not in miss["candidate_evidence_ids"]
    assert ach_id not in miss["candidate_evidence_ids"]
    # 第一层：handler 收到的 repair 输入绝不包含 claimed_*（仅代码过滤）
    req = prov.repair_requests[0]
    assert "claimed_evidence_ids" not in req.input_data
    assert "claimed_quotes" not in req.input_data
    assert all("claimed_" not in k for m in req.input_data["misses"] for k in m)
    assert "claimed_evidence_ids" not in json.dumps(req.messages, ensure_ascii=False)
    # 核心维 d01 抢同句异 ID 失败 → 降级；d04 保持基线
    assert dims["d01"]["status"] == "insufficient_evidence"
    assert dims["d01"]["score"] is None
    assert dims["d01"]["evidence_ids"] == []
    assert dims["d01"]["quote"] == "" and dims["d01"]["span"] is None
    assert dims["d04"]["status"] == "scored"
    assert dims["d04"]["score"] == base_dims["d04"]["score"] == 5.0
    assert dims["d04"]["evidence_ids"] == [d04_id]
    assert dims["d04"]["quote"] == SAME_SENTENCE_QUOTE
    assert dims["d04"]["span"] is not None
    assert rep["total"] is None and rep["score_status"] == "insufficient_evidence"
    downgraded = _flag_ids(rep, "evidence_downgraded:")
    assert "d01" in downgraded and "d04" not in downgraded
    assert "d04" not in _flag_ids(rep, "insufficient_core:")
    assert not (res.state.get("repair_candidate_whitelist") or {})
    # 最终维度与 evidence_ids 不携带被拒的同句异 ID
    for d in rep["dimensions"]:
        assert alt_id not in (d.get("evidence_ids") or [])


def test_shared_validation_processes_non_repair_dimension_first_for_same_sentence(
) -> None:
    """第三层直测：即使白名单放行同句异 ID，非 repair 维度先校验，合法证据不被抢占。"""
    bundle = load_config()
    rules = load_dimension_rules(bundle.taxonomy)
    ach_id, resp_id = _same_sentence_ids("doc-same")
    catalog = [
        {
            **_entry(
                ach_id,
                "work_experience",
                "achievements",
                SAME_SENTENCE_QUOTE,
                PII_RESUME,
                doc_id="doc-same",
                section_id="sec-2",
                section_label="工作经历",
            )
        },
        {
            **_entry(
                resp_id,
                "work_experience",
                "responsibilities",
                SAME_SENTENCE_QUOTE,
                PII_RESUME,
                doc_id="doc-same",
                section_id="sec-2",
                section_label="工作经历",
            )
        },
    ]

    # 情形 1：d01 初始伪造，d04 合法；白名单只放行 d01 的同句异 ID。
    dims = [
        _dim("d01", ["ev:forged:d01"]),
        _dim("d04", [ach_id], score=5.0),
    ]
    res = validate_dimension_evidence(
        json.loads(json.dumps(dims)),
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-same",
        parsed_text=PII_RESUME,
        allowed_evidence_ids_by_dim={"d01": {resp_id}},
    )
    out = {d["id"]: d for d in res["dimensions"]}
    assert out["d04"]["status"] == "scored"
    assert out["d04"]["score"] == 5.0
    assert out["d04"]["evidence_ids"] == [ach_id]
    assert out["d04"]["quote"] == SAME_SENTENCE_QUOTE
    assert out["d04"]["span"] is not None
    assert out["d01"]["evidence_ids"] == []
    d01_miss = next(m for m in res["misses"] if m["id"] == "d01")
    assert resp_id not in d01_miss["candidate_evidence_ids"]
    assert "d04" not in res["invalid_evidence_ids"]

    # 情形 2：绕过 handler/装配，直接把 d01 的同句异 ID 塞进白名单维度。
    malicious = [
        _dim("d01", [resp_id]),
        _dim("d04", [ach_id], score=5.0),
    ]
    res2 = validate_dimension_evidence(
        json.loads(json.dumps(malicious)),
        catalog=catalog,
        rules=rules,
        profile=PROFILE_A,
        doc_id="doc-same",
        parsed_text=PII_RESUME,
        allowed_evidence_ids_by_dim={"d01": {resp_id}},
    )
    out2 = {d["id"]: d for d in res2["dimensions"]}
    assert out2["d04"]["status"] == "scored"
    assert out2["d04"]["evidence_ids"] == [ach_id]
    assert out2["d04"]["span"] is not None
    assert out2["d01"]["evidence_ids"] == []
    assert out2["d01"]["span"] is None
    assert res2["invalid_evidence_ids"].get(resp_id) == "same_sentence_duplicate"
    reasons2 = {m["id"]: m["reason"] for m in res2["misses"]}
    assert reasons2 == {"d01": "evidence_validation_failed"}
    # 输出列表仍按原维度顺序返回
    assert [d["id"] for d in res2["dimensions"]] == ["d01", "d04"]


class _BypassRepairRegistry:
    """绕过 handler 层过滤，直接篡改 repair Skill 返回的 evidence_ids，用于验证 graph 装配层。"""

    def __init__(self, inner: Any, inject: Any) -> None:
        self._inner = inner
        self._inject = inject
        self.inject_calls = 0

    async def invoke(self, name: str, payload: dict[str, Any], ctx: SkillContext) -> Any:
        res = await self._inner.invoke(name, payload, ctx)
        if name == "repair-evidence" and res.ok:
            self.inject_calls += 1
            self._inject(res.data)
        return res


async def test_graph_assembly_filters_same_sentence_alt_even_if_handler_bypassed(
    tmp_path: Path,
) -> None:
    """第二层：handler 被绕过注入 [合法候选, 同句异 ID]，装配层只保留合法候选。"""
    app_id = "app-bypass-core"
    doc_id = f"resume:{app_id}"
    base_res, _ = await _run_engine(
        tmp_path / "base", app_id, provider=MockProvider()
    )
    base_dims = _dims(base_res.state["match_report"])
    alt_id, ach_id = _same_sentence_ids(doc_id)
    assert base_dims["d04"]["evidence_ids"] == [ach_id]
    assert base_dims["d01"]["evidence_ids"], "基线 d01 应有合法证据"
    legal_id = base_dims["d01"]["evidence_ids"][0]
    assert legal_id != alt_id

    prov = RepairStealProvider(
        victim_id=base_dims["d02"]["evidence_ids"][0],
        initial_overrides={"d01": {"evidence_ids": ["ev:forged:d01"]}},
        repair_mode="legal",
    )

    def inject(data: dict[str, Any]) -> None:
        for d in data.get("dimensions", []):
            if d.get("id") == "d01":
                d["evidence_ids"] = [legal_id, alt_id]

    wrapper = _BypassRepairRegistry(build_registry(), inject)
    res, _ = await _run_engine(
        tmp_path / "adv", app_id, provider=prov, registry=wrapper
    )
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert wrapper.inject_calls == 1
    assert prov.calls_by_purpose.get("repair_evidence") == 1
    assert dims["d01"]["status"] == "scored"
    assert dims["d01"]["score"] == 7.0
    assert dims["d01"]["evidence_ids"] == [legal_id]
    assert alt_id not in dims["d01"]["evidence_ids"]
    assert dims["d04"]["status"] == "scored"
    assert dims["d04"]["score"] == 5.0
    assert dims["d04"]["evidence_ids"] == [ach_id]
    assert dims["d04"]["quote"] == SAME_SENTENCE_QUOTE
    assert dims["d04"]["span"] is not None
    assert rep["total"] == 59.6 and rep["score_status"] == "scored"
    assert "d04" not in _flag_ids(rep, "evidence_downgraded:")
    assert "d01" not in _flag_ids(rep, "evidence_downgraded:")
    assert not (res.state.get("repair_candidate_whitelist") or {})
    for d in rep["dimensions"]:
        assert alt_id not in (d.get("evidence_ids") or [])


async def test_two_repaired_dims_competing_for_same_sentence_never_double_occupy(
    tmp_path: Path,
) -> None:
    """两个待修维度抢同一同句 quote：先处理者获准，后者被剔除不得双占。"""
    app_id = "app-compete"
    doc_id = f"resume:{app_id}"
    resp_q, ach_q = _same_sentence_ids(doc_id)
    prov = RepairStealProvider(
        victim_id="ev:forged:other",
        initial_overrides={
            "d01": {"evidence_ids": ["ev:forged:d01"]},
            "d04": {"evidence_ids": ["ev:forged:d04"]},
        },
        repair_ids_by_dim={"d01": [resp_q], "d04": [ach_q]},
    )
    res, _ = await _run_engine(tmp_path / "adv", app_id, provider=prov)
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    assert [m["id"] for m in prov.repair_misses[0]] == ["d01", "d04"]
    # d01 先到先得 Q；d04 同句异 ID 被装配层剔除 → 仍为原 miss，回验后降级
    assert dims["d01"]["status"] == "scored"
    assert dims["d01"]["score"] == 7.0
    assert dims["d01"]["evidence_ids"] == [resp_q]
    assert dims["d01"]["quote"] == SAME_SENTENCE_QUOTE
    assert dims["d01"]["span"] is not None
    assert dims["d04"]["status"] == "insufficient_evidence"
    assert dims["d04"]["score"] is None
    assert dims["d04"]["evidence_ids"] == []
    assert dims["d04"]["quote"] == "" and dims["d04"]["span"] is None
    assert rep["total"] is None and rep["score_status"] == "insufficient_evidence"
    downgraded = _flag_ids(rep, "evidence_downgraded:")
    assert "d04" in downgraded and "d01" not in downgraded
    # 全报告同一句只允许一个维度占用，且 ach_q 不得进入任何维度或最终 evidence_ids
    quote_owners = [
        d["id"] for d in rep["dimensions"] if d.get("quote") == SAME_SENTENCE_QUOTE
    ]
    assert quote_owners == ["d01"]
    for d in rep["dimensions"]:
        assert ach_q not in (d.get("evidence_ids") or [])
    assert not any(str(x) == ach_q for x in res.state["evidence_ids"])
    assert not (res.state.get("repair_candidate_whitelist") or {})


async def test_optional_repair_same_sentence_alt_does_not_downgrade_other_optional_dim(
    tmp_path: Path,
) -> None:
    """可选维 d08 抢可选维 d09 同句异 ID：d08 走 optional_missing，d09 与 total 不变。"""
    app_id = "app-opt-awards"
    base_res, _ = await _run_engine(
        tmp_path / "base", app_id, provider=MockProvider(), resume_text=AWARDS_RESUME
    )
    base_rep = base_res.state["match_report"]
    base_dims = _dims(base_rep)
    assert base_rep["score_status"] == "scored" and base_rep["total"] is not None
    assert base_dims["d08"]["status"] == "optional_missing"
    assert base_dims["d09"]["status"] == "scored"
    assert base_dims["d09"]["score"] == 7.0
    d09_id = base_dims["d09"]["evidence_ids"][0]
    assert base_dims["d09"]["quote"] == "2023 年度优秀员工"
    catalog = base_res.state["resume_evidence_bundle"]["evidence_catalog"]
    awards_ids = [
        e["evidence_id"]
        for e in catalog
        if "certifications." in str(e.get("field") or "")
        and e.get("quote") == "2023 年度优秀员工"
    ]
    assert len(awards_ids) == 2 and d09_id in awards_ids
    alt_id = next(eid for eid in awards_ids if eid != d09_id)

    prov = RepairStealProvider(
        victim_id=base_dims["d02"]["evidence_ids"][0],
        initial_overrides={
            "d08": {
                "status": "scored",
                "score": 7.5,
                "confidence": 0.9,
                "gap": "",
                "evidence_ids": ["ev:forged:d08"],
            }
        },
        repair_ids_by_dim={"d08": [alt_id]},
    )
    res, _ = await _run_engine(
        tmp_path / "adv",
        app_id,
        provider=prov,
        resume_text=AWARDS_RESUME,
    )
    rep = res.state["match_report"]
    dims = _dims(rep)

    assert prov.calls_by_purpose.get("repair_evidence") == 1
    assert prov.delivered_ids["d08"] == [alt_id]
    miss = prov.repair_misses[0][0]
    assert miss["id"] == "d08"
    assert alt_id not in miss["candidate_evidence_ids"]
    assert d09_id not in miss["candidate_evidence_ids"]
    # d08 失败仅降级自身；d09 与基线完全一致
    assert dims["d08"]["status"] == "optional_missing"
    assert dims["d08"]["score"] == 0.0
    assert dims["d08"]["evidence_ids"] == []
    assert dims["d08"]["quote"] == "" and dims["d08"]["span"] is None
    assert "d08" in _flag_ids(rep, "evidence_downgraded:")
    assert "d08" in _flag_ids(rep, "optional_dim_zeroed:")
    assert dims["d09"]["status"] == "scored"
    assert dims["d09"]["score"] == 7.0
    assert dims["d09"]["evidence_ids"] == [d09_id]
    assert dims["d09"]["quote"] == "2023 年度优秀员工"
    assert dims["d09"]["span"] is not None
    assert "d09" not in _flag_ids(rep, "evidence_downgraded:")
    assert "d09" not in _flag_ids(rep, "optional_dim_zeroed:")
    assert rep["total"] == base_rep["total"]
    assert rep["score_status"] == "scored"
    for d in rep["dimensions"]:
        assert alt_id not in (d.get("evidence_ids") or [])
    assert not any(str(x) == alt_id for x in res.state["evidence_ids"])
    assert not (res.state.get("repair_candidate_whitelist") or {})


async def test_repair_handler_filters_claimed_ids_and_normalized_quotes() -> None:
    """第一层直测：handler 按 claimed IDs / 归一化引文过滤并去重，且不把 claimed_* 暴露给 LLM。"""
    bundle = load_config()
    reg = build_registry()
    prov = RepairStealProvider(
        victim_id="ev:forged:random",
        repair_mode="custom",
        custom_ids=[],
        tamper_repair=True,
    )
    ctx = SkillContext(provider=prov, bundle=bundle, trace_id="trace-c3-handler")
    redacted, _ = build_llm_redacted_text(PII_RESUME)
    doc_id = "doc-handler-c3"
    ex_res = await reg.invoke(
        "resume-extract",
        {
            "doc_id": doc_id,
            "parsed_text": PII_RESUME,
            "llm_redacted_text": redacted,
            "injection_hits": [],
        },
        ctx,
    )
    assert ex_res.ok, ex_res.error
    catalog = ex_res.data["evidence_catalog"]
    legal_id = next(
        e["evidence_id"]
        for e in catalog
        if e["slot"] == "work_experience"
        and e["field_in_item"] == "responsibilities"
        and str(e["quote"]).startswith("负责订单系统与推荐系统后端开发")
    )
    alt_id = next(
        e["evidence_id"]
        for e in catalog
        if e["slot"] == "work_experience"
        and e["field_in_item"] == "responsibilities"
        and e["quote"] == SAME_SENTENCE_QUOTE
    )
    claimed_id = next(
        e["evidence_id"]
        for e in catalog
        if e["slot"] == "work_experience"
        and e["field_in_item"] == "achievements"
        and e["quote"] == SAME_SENTENCE_QUOTE
    )
    miss = {
        "id": "d01",
        "name": "工作/项目职责与成果",
        "core": True,
        "status": "scored",
        "score": 6.5,
        "confidence": 0.77,
        "gap": "原缺口",
        "reason": "evidence_validation_failed",
        "detail": "测试直调",
        "allowed_slots": ["work_experience"],
        "allowed_fields": ["responsibilities", "achievements", "tech_stack"],
        "candidate_evidence_ids": [legal_id, alt_id, claimed_id],
        "invalid_ids": ["ev:forged:d01"],
    }
    base_payload = {
        "job": JOB,
        "parsed_text": PII_RESUME,
        "llm_redacted_text": redacted,
        "profile": PROFILE_A,
        "doc_id": doc_id,
        "resume_evidence_bundle": ex_res.data,
        "misses": [miss],
        # judged 引文带额外空白/换行，必须按 normalize_quote_key 归一化后拦截同句异 ID
        "claimed_evidence_ids": [claimed_id],
        "claimed_quotes": [
            "  主导服务拆分，接口 P99 延迟下降\n60%，团队  5 人协作交付。 "
        ],
    }
    assert normalize_quote_key(base_payload["claimed_quotes"][0]) == normalize_quote_key(
        SAME_SENTENCE_QUOTE
    )
    assert normalize_quote_key(miss["candidate_evidence_ids"][0]) != normalize_quote_key(
        SAME_SENTENCE_QUOTE
    )

    prov.custom_ids = [legal_id, alt_id, claimed_id, "ev:forged:random", legal_id]
    res = await reg.invoke("repair-evidence", base_payload, ctx)
    assert res.ok, res.error
    dims = res.data["dimensions"]
    assert len(dims) == 1
    d01 = dims[0]
    assert d01["id"] == "d01"
    assert d01["evidence_ids"] == [legal_id]
    # 篡改字段全部还原为 miss 原值
    assert d01["score"] == 6.5
    assert d01["status"] == "scored"
    assert d01["confidence"] == 0.77
    assert d01["gap"] == "原缺口"

    # 第一层：claimed_* 不进入 LLM 输入（input_data / misses / messages）
    req = prov.repair_requests[-1]
    assert set(req.input_data) == {
        "job",
        "rubric_dims",
        "dimension_rules",
        "misses",
        "evidence_catalog",
    }
    assert "claimed_evidence_ids" not in req.input_data
    assert "claimed_quotes" not in req.input_data
    assert all("claimed_" not in k for m in req.input_data["misses"] for k in m)
    dumped_messages = json.dumps(req.messages, ensure_ascii=False)
    assert "claimed_evidence_ids" not in dumped_messages
    assert "claimed_quotes" not in dumped_messages
    # handler 只对输出做候选/占用过滤；输入侧 misses 由共享校验提供最终候选集
    assert set(req.input_data["misses"][0]) == {
        "id",
        "name",
        "core",
        "status",
        "score",
        "confidence",
        "gap",
        "reason",
        "detail",
        "allowed_slots",
        "allowed_fields",
        "candidate_evidence_ids",
        "invalid_ids",
    }

    # 全部非法/被占用/同句异 ID → 空数组，且原评分字段仍被保留
    prov.custom_ids = [alt_id, claimed_id, "ev:forged:random"]
    res2 = await reg.invoke("repair-evidence", base_payload, ctx)
    assert res2.ok, res2.error
    d01_2 = res2.data["dimensions"][0]
    assert d01_2["evidence_ids"] == []
    assert d01_2["score"] == 6.5
    assert d01_2["status"] == "scored"
    assert d01_2["confidence"] == 0.77
    assert d01_2["gap"] == "原缺口"

    # claimed_* 类型非法必须 fail-closed
    bad_payload = dict(base_payload)
    bad_payload["claimed_quotes"] = [123]  # type: ignore[list-item]
    bad = await reg.invoke("repair-evidence", bad_payload, ctx)
    assert not bad.ok
    assert bad.error is not None and bad.error.code == "INVALID_INPUT"


def test_repair_manifest_claimed_filter_fields_optional_and_strict() -> None:
    """manifest 契约：claimed_* 为可选字段，不改变 required，additionalProperties=false 保持。"""
    manifests = {
        m.name: m for m in load_manifests_dir(default_manifest_dir())
    }
    m = manifests["repair-evidence"]
    assert m.prompt_version == "match-evidence-repair@v0.2"
    schema = m.input_schema
    assert schema["additionalProperties"] is False
    assert schema["required"] == [
        "job",
        "parsed_text",
        "profile",
        "resume_evidence_bundle",
        "misses",
    ]
    props = schema["properties"]
    for key in ("claimed_evidence_ids", "claimed_quotes"):
        assert key in props
        assert props[key]["type"] == "array"
        assert props[key]["items"]["type"] == "string"
    base_payload = {
        "job": JOB,
        "parsed_text": PII_RESUME,
        "profile": PROFILE_A,
        "resume_evidence_bundle": {"evidence_catalog": []},
        "misses": [{"id": "d01"}],
    }
    assert validate_payload(schema, base_payload) == []
    assert validate_payload(
        schema,
        {
            **base_payload,
            "claimed_evidence_ids": ["ev:x"],
            "claimed_quotes": ["覆盖订单系统"],
        },
    ) == []
    bad_type = validate_payload(schema, {**base_payload, "claimed_quotes": "not-list"})
    assert bad_type
    bad_extra = validate_payload(
        schema, {**base_payload, "unexpected_claim_field": []}
    )
    assert bad_extra
