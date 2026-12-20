"""G4 · Skill manifest 契约测试（P0-G4-1）。

验收点：
1. 注册表从 manifest.json 加载（7 个实际注册 Skill，无空壳），字段与 manifest 一致；
2. Skill manifest 全 JSON：严格 json.loads 拒绝非法 JSON、重复 key、尾随内容、NaN/Infinity 与非对象顶层；
   YAML 风格 tag（!!python/* / !custom）在 JSON 下按非法 JSON 直接语法错误拒绝且不执行任何代码；
3. 非法 manifest（字段/结构/重名/order 冲突/目录名不符/未知 handler/scenario 不符）fail-closed；
4. 入参/出参 schema 由注册表强制校验（确定性）；
5. 7 个 Skill 真实走 MockProvider 全链路，出参全部通过 manifest output_schema。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import app.skills.manifest as manifest_module
from app.core.config import load_config
from app.providers.llm import MockProvider
from app.skills import (
    ManifestError,
    SkillContext,
    SkillOutcome,
    SkillRegistry,
    SkillSpec,
    build_registry,
    default_manifest_dir,
    load_manifests_dir,
    parse_manifest,
    validate_payload,
)
from app.skills.scenario1 import register_scenario1_skills

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit, pytest.mark.mock]

EXPECTED_NAMES = [
    "ingest-parse",
    "extract-profile",
    "match-score",
    "repair-evidence",
    "blue-team-review",
    "question-gen",
    "supplement-questions",
    "resume-extract",
    "evidence-audit",
]

JOB = {
    "job_id": "job-be-01",
    "title": "后端开发工程师",
    "domain": "互联网",
    "must_have": ["Python", "FastAPI", "PostgreSQL", "Redis"],
    "nice_to_have": ["Kafka", "Docker"],
    "years_required": 3,
    "min_degree": "bachelor",
}

RESUME = """张伟
电话：13800138000 邮箱：zhangwei@example.com

教育背景
2014-2018 本科 计算机科学与技术 某大学

工作经历
5年工作经验
负责订单系统与推荐系统后端开发，使用 Python、FastAPI、PostgreSQL、Redis 等技术。
主导服务拆分与性能优化，接口 P99 延迟下降 60%，团队 5 人协作交付。

项目经历
订单中台项目：使用 Python 与 FastAPI 重构，吞吐提升 80%。

技能
熟练掌握 Python、FastAPI、PostgreSQL、Redis、Kafka、Docker 等后端技术。
"""


@pytest.fixture(scope="module")
def bundle():
    return load_config()


@pytest.fixture()
def registry():
    return build_registry()


def _ctx(bundle, provider=None) -> SkillContext:
    return SkillContext(provider=provider or MockProvider(), bundle=bundle, trace_id="trace-manifest")


# --------------------------------------------------------------------------- #
# 1) manifest 数量与注册字段一致性
# --------------------------------------------------------------------------- #
def test_registry_loads_exactly_manifest_defined_skills(registry):
    manifests = load_manifests_dir(default_manifest_dir())
    assert [m.name for m in manifests] == EXPECTED_NAMES
    assert [s["name"] for s in registry.list()] == EXPECTED_NAMES
    assert len(manifests) == len(registry.list()) == 9

    for m in manifests:
        spec = registry.get(m.name)
        assert spec.version == m.version
        assert spec.description == m.description
        assert spec.prompt_version == m.prompt_version
        assert spec.deterministic == m.deterministic
        assert spec.scenario == m.scenario == "scenario1"
        assert spec.input_schema == m.input_schema
        assert spec.output_schema == m.output_schema
        assert spec.input_schema.get("type") == "object"
        assert spec.output_schema.get("type") == "object"
        assert callable(spec.handler)


def test_manifest_schema_files_exist_under_expected_dirs():
    root = default_manifest_dir()
    for name in EXPECTED_NAMES:
        file = root / name / "manifest.json"
        assert file.is_file(), f"缺少 {file}"
        m = parse_manifest(file.read_text(encoding="utf-8"), str(file))
        assert m.name == name
        assert m.handler.startswith("_")


def test_default_manifest_dir_only_json_single_source():
    root = default_manifest_dir()
    assert sorted(p.parent.name for p in root.glob("*/manifest.json")) == sorted(EXPECTED_NAMES)
    legacy = "manifest." + "yaml"
    assert list(root.glob(f"*/{legacy}")) == []
    assert list(root.glob("*/manifest.yml")) == []


def test_all_real_manifests_are_canonical_json():
    root = default_manifest_dir()
    for name in EXPECTED_NAMES:
        file = root / name / "manifest.json"
        raw = file.read_text(encoding="utf-8")
        assert raw.endswith("\n")
        data = json.loads(raw)
        expected = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        assert raw == expected, f"{file} 不是规范 JSON 格式"
        assert "//" not in raw and "/*" not in raw


def test_registration_is_single_source_from_manifest(monkeypatch, tmp_path):
    src = default_manifest_dir() / "ingest-parse" / "manifest.json"
    data = json.loads(src.read_text(encoding="utf-8"))
    data["version"] = "9.9.9"
    data["description"] = "manifest 篡改验证"
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    (tmp_path / "ingest-parse").mkdir()
    (tmp_path / "ingest-parse" / "manifest.json").write_text(text, encoding="utf-8")
    reg = SkillRegistry()
    register_scenario1_skills(reg, tmp_path)
    spec = reg.get("ingest-parse")
    assert spec.version == "9.9.9"
    assert spec.description == "manifest 篡改验证"
    assert [s["name"] for s in reg.list()] == ["ingest-parse"]


# --------------------------------------------------------------------------- #
# 2) 严格 JSON 解析：非法 JSON / 重复 key / 顶层非对象 / YAML tag 语法错
# --------------------------------------------------------------------------- #
_PY_TAG_PAYLOAD = """manifest_version: 1
order: 1
name: evil
version: 1.0.0
scenario: scenario1
description: !!python/object/apply:os.system ["echo pwned > PWNED_MARKER"]
handler: _ingest_parse
timeout: 10
max_tokens: 512
required_providers: []
side_effects: []
limits: {max_input_chars: 1000, max_output_chars: 1000}
input_schema: {type: object}
output_schema: {type: object}
"""


def test_yaml_payload_rejected_as_json_syntax_without_execution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(_PY_TAG_PAYLOAD, "evil.yaml")
    assert ei.value.code == "JSON_PARSE_ERROR"
    assert not (tmp_path / "PWNED_MARKER").exists()


def test_dangerous_yaml_tag_string_in_json_is_inert_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = _sample_data()
    data["description"] = "!!python/object/apply:os.system ['echo pwned > PWNED_MARKER']"
    m = parse_manifest(json.dumps(data, ensure_ascii=False), "plain.json")
    assert m.description.startswith("!!python/object/apply")
    assert not (tmp_path / "PWNED_MARKER").exists()


@pytest.mark.parametrize(
    "bad_text",
    [
        '{"a": !custom_tag value}',
        '{"a": !!python/name:os.system}',
        '{"a": !!python/module:os}',
        '{"a": !<tag:yaml.org,2002:python/object/apply:os.system> ["echo x"]}',
    ],
)
def test_non_json_yaml_style_tags_rejected(bad_text):
    with pytest.raises(ManifestError) as ei:
        parse_manifest(bad_text, "bad.json")
    assert ei.value.code == "JSON_PARSE_ERROR"


def test_manifest_module_no_longer_depends_on_yaml_loader():
    assert not hasattr(manifest_module, "assert_only_safe_yaml_tags")
    assert not hasattr(manifest_module, "safe_load_yaml")
    src = Path(manifest_module.__file__).read_text(encoding="utf-8")
    assert "yaml" not in src.lower()
    assert "json.loads" in src


def test_json_syntax_error_maps_to_structured_error():
    with pytest.raises(ManifestError) as ei:
        parse_manifest('{"name": [unclosed', "broken.json")
    assert ei.value.code == "JSON_PARSE_ERROR"
    assert "broken.json" in ei.value.message


@pytest.mark.parametrize(
    "bad_text",
    [
        "",
        "   ",
        "name: [unclosed\n",
        '{"name": ',
        '{"a": 1} {"b": 2}',
        '{"a": 1} trailing',
        '{"a": NaN}',
        '{"a": Infinity}',
        '{"a": -Infinity}',
        '{"a": "line\nbreak"}',
    ],
)
def test_invalid_json_syntax_rejected(bad_text):
    with pytest.raises(ManifestError) as ei:
        parse_manifest(bad_text, "bad.json")
    assert ei.value.code == "JSON_PARSE_ERROR"


@pytest.mark.parametrize(
    "bad_json",
    [
        '{"manifest_version": 1, "manifest_version": 1}',
        '{"name": "a", "order": 1, "order": 2}',
        '{"name": "a", "input_schema": {"type": "object", "type": "object"}}',
        '{"a": {"b": 1, "b": 2}}',
    ],
)
def test_duplicate_json_keys_rejected(bad_json):
    with pytest.raises(ManifestError) as ei:
        parse_manifest(bad_json, "dup.json")
    assert ei.value.code == "JSON_PARSE_ERROR"
    assert "重复 key" in ei.value.message


@pytest.mark.parametrize("bad_text", ["[]", '["a"]', '"str"', "123", "null", "true"])
def test_top_level_non_object_rejected(bad_text):
    with pytest.raises(ManifestError) as ei:
        parse_manifest(bad_text, "nonobj.json")
    assert ei.value.code == "MANIFEST_INVALID"
    assert "顶层必须是对象" in ei.value.message


def test_trailing_whitespace_and_valid_json_accepted():
    data = _sample_data()
    text = "\n  " + json.dumps(data, ensure_ascii=False, indent=2) + "\n\n"
    m = parse_manifest(text, "ok.json")
    assert m.name == "sample-skill"
    assert m.version == "1.0.0"


# --------------------------------------------------------------------------- #
# 3) 非法 manifest fail-closed
# --------------------------------------------------------------------------- #
_VALID_DATA: dict[str, Any] = {
    "manifest_version": 1,
    "order": 1,
    "name": "sample-skill",
    "version": "1.0.0",
    "scenario": "scenario1",
    "description": "样例 skill",
    "handler": "_ingest_parse",
    "prompt_version": "deterministic",
    "deterministic": True,
    "timeout": 10,
    "max_tokens": 512,
    "required_providers": [],
    "side_effects": ["read_file"],
    "limits": {"max_input_chars": 500000, "max_output_chars": 500000},
    "input_schema": {
        "type": "object",
        "required": ["text"],
        "properties": {"text": {"type": "string"}},
    },
    "output_schema": {
        "type": "object",
        "required": ["ok"],
        "properties": {"ok": {"type": "boolean"}},
    },
}
_VALID_TEXT = json.dumps(_VALID_DATA, ensure_ascii=False, indent=2) + "\n"


def _sample_data() -> dict[str, Any]:
    return json.loads(json.dumps(_VALID_DATA))  # 深拷贝，避免用例间互相污染


def test_valid_sample_manifest_parses():
    m = parse_manifest(_VALID_TEXT, "sample.json")
    assert m.name == "sample-skill"
    assert m.input_schema["required"] == ["text"]


def _drop(key: str):
    def mutate(d: dict[str, Any]) -> None:
        d.pop(key, None)

    return mutate


def _set(key: str, value: Any):
    def mutate(d: dict[str, Any]) -> None:
        d[key] = value

    return mutate


def _nested(section: str, key: str, value: Any):
    def mutate(d: dict[str, Any]) -> None:
        d[section][key] = value

    return mutate


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (_drop("name"), "MANIFEST_INVALID"),
        (_drop("version"), "MANIFEST_INVALID"),
        (_set("manifest_version", 2), "MANIFEST_INVALID"),
        (_set("extra_field", "boom"), "MANIFEST_INVALID"),
        (_set("handler", "os.system"), "MANIFEST_INVALID"),
        (_set("name", "Bad_Name"), "MANIFEST_INVALID"),
        (_nested("input_schema", "properties", {"text": {"type": "string", "pattern": ".*"}}), "MANIFEST_INVALID_SCHEMA"),
        (_set("input_schema", {"type": "array"}), "MANIFEST_INVALID_SCHEMA"),
        (_nested("input_schema", "required", "text"), "MANIFEST_INVALID_SCHEMA"),
    ],
)
def test_invalid_manifest_rejected_with_structured_code(mutate, code):
    data = _sample_data()
    mutate(data)
    text = json.dumps(data, ensure_ascii=False)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad.json")
    assert ei.value.code == code


def _write_manifest(root: Path, dirname: str, text: str) -> None:
    d = root / dirname
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(text, encoding="utf-8")


def test_manifest_dir_rejects_name_mismatch(tmp_path):
    _write_manifest(tmp_path, "wrong-dir", _VALID_TEXT)
    with pytest.raises(ManifestError) as ei:
        load_manifests_dir(tmp_path)
    assert ei.value.code == "MANIFEST_NAME_MISMATCH"


def test_manifest_dir_rejects_duplicate_order(tmp_path):
    _write_manifest(tmp_path, "sample-skill", _VALID_TEXT)
    data = _sample_data()
    data["name"] = "other-skill"
    other = json.dumps(data, ensure_ascii=False, indent=2) + chr(10)
    _write_manifest(tmp_path, "other-skill", other)
    with pytest.raises(ManifestError) as ei:
        load_manifests_dir(tmp_path)
    assert ei.value.code == "MANIFEST_DUPLICATE"


def test_manifest_dir_rejects_empty_and_missing(tmp_path):
    with pytest.raises(ManifestError) as ei:
        load_manifests_dir(tmp_path)
    assert ei.value.code == "MANIFEST_DIR_EMPTY"
    with pytest.raises(ManifestError) as ei2:
        load_manifests_dir(tmp_path / "nope")
    assert ei2.value.code == "MANIFEST_DIR_MISSING"


def test_register_rejects_unknown_handler_and_wrong_scenario(tmp_path):
    bad_handler = _sample_data()
    bad_handler["handler"] = "_no_such_handler"
    _write_manifest(
        tmp_path,
        "sample-skill",
        json.dumps(bad_handler, ensure_ascii=False, indent=2) + chr(10),
    )
    with pytest.raises(ManifestError) as ei:
        register_scenario1_skills(SkillRegistry(), tmp_path)
    assert ei.value.code == "MANIFEST_HANDLER_MISSING"

    tmp2 = tmp_path / "s2"
    wrong_scenario = _sample_data()
    wrong_scenario["scenario"] = "scenario2"
    _write_manifest(
        tmp2,
        "sample-skill",
        json.dumps(wrong_scenario, ensure_ascii=False, indent=2) + chr(10),
    )
    with pytest.raises(ManifestError) as ei2:
        register_scenario1_skills(SkillRegistry(), tmp2)
    assert ei2.value.code == "MANIFEST_SCENARIO_MISMATCH"


# --------------------------------------------------------------------------- #
# 3b) P0-G4-1 必填资源字段：timeout/max_tokens/required_providers/side_effects/limits
# --------------------------------------------------------------------------- #
_REQUIRED_RESOURCE_FIELDS = [
    ("timeout", _drop("timeout")),
    ("max_tokens", _drop("max_tokens")),
    ("required_providers", _drop("required_providers")),
    ("side_effects", _drop("side_effects")),
    ("limits", _drop("limits")),
]


@pytest.mark.parametrize(("field", "mutate"), _REQUIRED_RESOURCE_FIELDS)
def test_missing_required_manifest_field_fails_with_skill_and_field(tmp_path, field, mutate):
    data = _sample_data()
    mutate(data)
    text = json.dumps(data, ensure_ascii=False)
    assert text != _VALID_TEXT
    root = tmp_path / "missing"
    _write_manifest(root, "sample-skill", text)
    with pytest.raises(ManifestError) as ei:
        register_scenario1_skills(SkillRegistry(), root)
    assert ei.value.code == "MANIFEST_INVALID"
    assert "sample-skill" in ei.value.message
    assert field in ei.value.message
    with pytest.raises(ManifestError) as ei2:
        parse_manifest(text, "app/skills/manifests/sample-skill/manifest.json")
    assert ei2.value.code == "MANIFEST_INVALID"
    assert "sample-skill" in ei2.value.message and field in ei2.value.message


def test_all_real_manifests_have_required_resource_fields():
    manifests = load_manifests_dir(default_manifest_dir())
    assert len(manifests) == 9
    for m in manifests:
        assert isinstance(m.timeout, float) and 0 < m.timeout <= 600
        assert isinstance(m.max_tokens, int) and not isinstance(m.max_tokens, bool) and m.max_tokens > 0
        assert isinstance(m.required_providers, list)
        assert isinstance(m.side_effects, list)
        assert set(m.side_effects) <= {"read_file"}
        assert isinstance(m.limits, dict)
        for key in ("max_input_chars", "max_output_chars"):
            assert isinstance(m.limits[key], int) and m.limits[key] > 0
        if m.deterministic:
            assert m.required_providers == []
    ingest = next(m for m in manifests if m.name == "ingest-parse")
    assert ingest.side_effects == ["read_file"]
    for m in manifests:
        if m.name != "ingest-parse":
            assert m.side_effects == []


_RESOURCE_TYPE_ERRORS = [
    ("timeout", 0),
    ("timeout", -1),
    ("timeout", "abc"),
    ("max_tokens", 0),
    ("max_tokens", -5),
    ("max_tokens", "many"),
    ("max_tokens", [512]),
    ("required_providers", [123]),
    ("required_providers", {}),
    ("side_effects", ["rm_rf"]),
    ("side_effects", ["read_file", "read_file"]),
    ("side_effects", "read_file"),
    ("limits", {"max_input_chars": 500000}),
    ("limits", {"max_input_chars": 0, "max_output_chars": 500000}),
    ("limits", {"max_input_chars": "abc", "max_output_chars": 500000}),
    ("limits", {"max_input_chars": 500000, "max_output_chars": True}),
    ("limits", []),
    ("limits", {}),
]


@pytest.mark.parametrize(("field", "value"), _RESOURCE_TYPE_ERRORS)
def test_manifest_resource_fields_type_errors_rejected(field, value):
    data = _sample_data()
    data[field] = value
    text = json.dumps(data, ensure_ascii=False)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad-resource.json")
    assert ei.value.code == "MANIFEST_INVALID"
    assert "sample-skill" in ei.value.message


# --------------------------------------------------------------------------- #
# 4) schema 校验确定性 + 注册表强制入参/出参门
# --------------------------------------------------------------------------- #
def test_validate_payload_subset_rules():
    schema = {
        "type": "object",
        "required": ["a", "b"],
        "additionalProperties": False,
        "properties": {
            "a": {"type": "string", "minLength": 2, "enum": ["ok", "yes"]},
            "b": {"type": ["integer", "null"], "minimum": 0},
            "c": {"type": "array", "items": {"type": "string"}},
        },
        "anyOf": [{"required": ["a"]}],
    }
    assert validate_payload(schema, {"a": "ok", "b": 1, "c": ["x"]}) == []
    assert validate_payload(schema, {"a": "ok", "b": None}) == []
    errs = validate_payload(schema, {"a": "no", "b": True, "c": [1], "d": 1})
    assert any("缺少必填字段 'b'" in e or "期望类型" in e for e in errs)
    assert any("不在枚举" in e for e in errs)
    assert any("不允许的额外字段" in e for e in errs)
    assert any("c[0]" in e for e in errs)
    assert validate_payload({"type": "object", "anyOf": [{"required": ["x"]}, {"required": ["y"]}]}, {})
    assert validate_payload(
        {"type": "object", "anyOf": [{"required": ["x"]}, {"required": ["y"]}]}, {"x": 1}
    ) == []


def test_registry_enforces_input_schema_before_handler():
    called: list[dict[str, Any]] = []

    async def handler(payload, ctx):
        called.append(payload)
        return SkillOutcome(data={"ok": True})

    reg = SkillRegistry()
    reg.register(
        SkillSpec(
            name="schema-gate",
            version="1.0.0",
            description="入参门测试",
            handler=handler,
            input_schema={
                "type": "object",
                "required": ["text"],
                "properties": {"text": {"type": "string"}},
            },
            output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        )
    )
    ctx = SkillContext(
        provider=MockProvider(),
        bundle=load_config(),
        trace_id="t",
    )

    import asyncio

    r1 = asyncio.run(reg.invoke("schema-gate", {}, ctx))
    assert r1.ok is False and r1.error.code == "INVALID_INPUT"
    assert "manifest schema" in r1.error.message
    r2 = asyncio.run(reg.invoke("schema-gate", {"text": 123}, ctx))
    assert r2.ok is False and r2.error.code == "INVALID_INPUT"
    assert called == []  # schema 不合法时 handler 从未被调用

    r3 = asyncio.run(reg.invoke("schema-gate", {"text": "hi"}, ctx))
    assert r3.ok is True and len(called) == 1


def test_registry_enforces_output_schema():
    async def bad_handler(payload, ctx):
        return SkillOutcome(data={"wrong": 1})

    reg = SkillRegistry()
    reg.register(
        SkillSpec(
            name="out-gate",
            version="1.0.0",
            description="出参门测试",
            handler=bad_handler,
            input_schema={"type": "object", "properties": {}},
            output_schema={"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
        )
    )
    ctx = SkillContext(provider=MockProvider(), bundle=load_config(), trace_id="t")

    import asyncio

    res = asyncio.run(reg.invoke("out-gate", {}, ctx))
    assert res.ok is False
    assert res.error.code == "SKILL_OUTPUT_SCHEMA_ERROR"
    assert "ok" in res.error.message


async def test_registry_manifest_input_gate_on_real_skill(registry, bundle):
    ctx = _ctx(bundle)
    res = await registry.invoke("match-score", {"job": JOB, "parsed_text": 123, "profile": {}}, ctx)
    assert res.ok is False and res.error.code == "INVALID_INPUT"
    assert "manifest schema" in res.error.message

    res2 = await registry.invoke("extract-profile", {"parsed_text": "x"}, ctx)
    assert res2.ok is False and res2.error.code == "INVALID_INPUT"
    assert "doc_id" in res2.error.message

    res3 = await registry.invoke("ingest-parse", {"doc_id": "only-id"}, ctx)
    assert res3.ok is False and res3.error.code == "INVALID_INPUT"
    assert "anyOf" in res3.error.message


# --------------------------------------------------------------------------- #
# 5) 9 个 Skill 全链路真实出参通过 output_schema（registry 内部已强校验）
# --------------------------------------------------------------------------- #
async def test_all_skills_flow_outputs_match_manifest(registry, bundle):
    ctx = _ctx(bundle)
    seen: list[str] = []

    async def call(name: str, payload: dict[str, Any]) -> dict[str, Any]:
        res = await registry.invoke(name, payload, ctx)
        assert res.ok, f"{name} 失败: {res.error}"
        assert validate_payload(registry.get(name).output_schema, res.data) == []
        seen.append(name)
        return res.data

    ing = await call("ingest-parse", {"text": RESUME, "doc_id": "resume_flow"})
    prof = await call(
        "extract-profile",
        {"doc_id": "resume_flow", "parsed_text": ing["parsed_text"], "injection_hits": ing["injection_hits"]},
    )
    profile = prof["profile"]
    # 证据 v2：resume-extract 产出已核验证据目录，评分/修复/审计均只消费该目录
    resume = await call(
        "resume-extract",
        {
            "doc_id": "resume_flow",
            "parsed_text": ing["parsed_text"],
            "llm_redacted_text": ing.get("llm_redacted_text") or ing["parsed_text"],
            "injection_hits": ing.get("injection_hits") or [],
        },
    )
    match_payload = {
        "job": JOB,
        "parsed_text": ing["parsed_text"],
        "profile": profile,
        "doc_id": "resume_flow",
        "resume_evidence_bundle": resume,
    }
    match = await call("match-score", match_payload)
    dims = match["dimensions"]
    await call(
        "evidence-audit",
        {
            "job": JOB,
            "parsed_text": ing["parsed_text"],
            "doc_id": "resume_flow",
            "profile": profile,
            "dimensions": dims,
            "resume_evidence_bundle": resume,
        },
    )
    miss = {
        "id": dims[0]["id"],
        "score": dims[0]["score"],
        "status": dims[0]["status"],
        "confidence": dims[0]["confidence"],
        "gap": dims[0]["gap"],
        "reason": "manifest 测试",
        "candidate_evidence_ids": [],
    }
    await call("repair-evidence", {**match_payload, "misses": [miss]})
    await call(
        "blue-team-review",
        {
            "job": JOB,
            "parsed_text": ing["parsed_text"],
            "profile": profile,
            "initial": {d["id"]: d["score"] for d in dims},
        },
    )
    required_gaps = [d["id"] for d in dims if d["gap"]]
    ev_ids = [s["evidence_id"] for s in profile["source_spans"]]
    qpayload = {
        "job": JOB,
        "parsed_text": ing["parsed_text"],
        "required_gaps": required_gaps,
        "gap_texts": {g: "需要核实的缺口" for g in required_gaps},
        "evidence_ids": ev_ids,
        "question_round": 0,
        "set_id": "qs:flow:v1",
        "set_version": 1,
        "config_snapshot": {"versions": {}, "bundle_hash": "h"},
        "previous_errors": [],
    }
    await call("question-gen", qpayload)
    await call(
        "supplement-questions",
        {**qpayload, "question_round": 1, "set_version": 2, "previous_errors": ["高危 gap 未覆盖"]},
    )
    # 调用顺序按依赖（resume-extract → match-score/evidence-audit/repair），
    # 覆盖集合与注册清单（按 order 排序）逐一对应，且无重复调用。
    assert set(seen) == set(EXPECTED_NAMES)
    assert len(seen) == len(EXPECTED_NAMES)
    assert len(seen) == len(set(seen))


# --------------------------------------------------------------------------- #
# F-P0-06：重复 name 不覆盖 + 非法版本号拒绝（MUT-14）
# --------------------------------------------------------------------------- #
def test_register_duplicate_name_rejected_without_overwriting() -> None:
    from app.skills.base import SkillOutcome, SkillRegistry, SkillSpec

    reg = SkillRegistry()

    def handler(payload, ctx):  # noqa: ANN001
        return SkillOutcome(data={})

    schemas = {"input_schema": {"type": "object", "properties": {}}, "output_schema": {"type": "object", "properties": {}}}
    first = SkillSpec(name="dup-skill", version="1.0.0", description="first", handler=handler, **schemas)
    reg.register(first)
    before = reg.get("dup-skill")
    second = SkillSpec(name="dup-skill", version="2.0.0", description="second", handler=handler, **schemas)
    with pytest.raises(ValueError, match="重复注册"):
        reg.register(second)
    after = reg.get("dup-skill")
    assert after is before
    assert after.version == "1.0.0"
    assert after.description == "first"


@pytest.mark.parametrize("bad_version", ["", "1", "1.2", "v1.0.0", "1.0.0 ", "1.0.0.0", "abc"])
def test_register_rejects_invalid_version_with_skill_name(bad_version: str) -> None:
    from app.skills.base import SkillOutcome, SkillRegistry, SkillSpec

    reg = SkillRegistry()

    def handler(payload, ctx):  # noqa: ANN001
        return SkillOutcome(data={})

    with pytest.raises(ValueError) as ei:
        reg.register(
            SkillSpec(
                name="bad-ver",
                version=bad_version,
                description="x",
                handler=handler,
                input_schema={"type": "object", "properties": {}},
                output_schema={"type": "object", "properties": {}},
            )
        )
    assert "bad-ver" in str(ei.value)
    assert "bad-ver" not in reg


@pytest.mark.parametrize("bad_version", ["", "1", "1.2", "v1.0.0", "1.0.0.0"])
def test_manifest_rejects_invalid_version_field(bad_version: str) -> None:
    data = json.loads((default_manifest_dir() / "ingest-parse" / "manifest.json").read_text(encoding="utf-8"))
    data["version"] = bad_version
    text = json.dumps(data, ensure_ascii=False)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad-version.json")
    assert "version" in str(ei.value)
