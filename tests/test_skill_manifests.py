"""G4 · Skill manifest 契约测试（P0-G4-1）。

验收点：
1. 注册表从 manifest.yaml 加载（7 个实际注册 Skill，无空壳），字段与 manifest 一致；
2. YAML 只走 safe_load，危险 tag（!!python/* / !custom）在加载前被显式拒绝且不执行任何代码；
3. 非法 manifest（字段/结构/重名/order 冲突/目录名不符/未知 handler/scenario 不符）fail-closed；
4. 入参/出参 schema 由注册表强制校验（确定性）；
5. 7 个 Skill 真实走 MockProvider 全链路，出参全部通过 manifest output_schema。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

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
from app.skills.manifest import assert_only_safe_yaml_tags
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
    assert len(manifests) == len(registry.list()) == 7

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
        file = root / name / "manifest.yaml"
        assert file.is_file(), f"缺少 {file}"
        m = parse_manifest(file.read_text(encoding="utf-8"), str(file))
        assert m.name == name
        assert m.handler.startswith("_")


def test_registration_is_single_source_from_manifest(monkeypatch, tmp_path):
    """注册走同一份 manifest：篡改 manifest 字段后注册结果随之变化（不存在硬编码第二份）。"""
    src = default_manifest_dir() / "ingest-parse" / "manifest.yaml"
    text = src.read_text(encoding="utf-8").replace(
        "version: 1.0.0", "version: 9.9.9"
    ).replace(
        "description: 解析简历/JD 文本或文件（txt/md/docx/pdf）并标记提示注入（确定性）",
        "description: manifest 篡改验证",
    )
    (tmp_path / "ingest-parse").mkdir()
    (tmp_path / "ingest-parse" / "manifest.yaml").write_text(text, encoding="utf-8")
    reg = SkillRegistry()
    register_scenario1_skills(reg, tmp_path)
    spec = reg.get("ingest-parse")
    assert spec.version == "9.9.9"
    assert spec.description == "manifest 篡改验证"
    assert [s["name"] for s in reg.list()] == ["ingest-parse"]


# --------------------------------------------------------------------------- #
# 2) 危险 YAML tag 拒绝 + safe_load 实测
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


def test_dangerous_python_tag_rejected_without_execution(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(_PY_TAG_PAYLOAD, "evil.yaml")
    assert ei.value.code == "DANGEROUS_YAML_TAG"
    assert not (tmp_path / "PWNED_MARKER").exists()


def test_yaml_safe_load_itself_rejects_python_tag():
    """实测：直接 yaml.safe_load 同样拒绝（不允许 Loader/UnsafeLoader 兜底）。"""
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load(_PY_TAG_PAYLOAD)


@pytest.mark.parametrize(
    "bad_text",
    [
        "description: !custom_tag value\n",
        "description: !!python/name:os.system\n",
        "description: !!python/module:os\n",
        "description: !<tag:yaml.org,2002:python/object/apply:os.system> ['echo x']\n",
    ],
)
def test_non_whitelisted_tags_rejected(bad_text):
    with pytest.raises(ManifestError) as ei:
        assert_only_safe_yaml_tags(bad_text, "bad.yaml")
    assert ei.value.code == "DANGEROUS_YAML_TAG"


def test_core_yaml_tags_allowed():
    assert_only_safe_yaml_tags("a: !!str hello\nb: !!int 3\nc: !!bool true\nd: !!null ''\n", "ok.yaml")
    m = parse_manifest(
        """manifest_version: 1
order: 1
name: core-tags
version: !!str 1.0.0
description: !!str 核心 tag 允许
handler: _ingest_parse
timeout: 10
max_tokens: 512
required_providers: []
side_effects: []
limits: {max_input_chars: 1000, max_output_chars: 1000}
input_schema: {type: object}
output_schema: {type: object}
""",
        "core-tags.yaml",
    )
    assert m.version == "1.0.0"
    assert m.description == "核心 tag 允许"


def test_yaml_syntax_error_maps_to_structured_error():
    with pytest.raises(ManifestError) as ei:
        parse_manifest("name: [unclosed\n", "broken.yaml")
    assert ei.value.code == "YAML_PARSE_ERROR"


# --------------------------------------------------------------------------- #
# 3) 非法 manifest fail-closed
# --------------------------------------------------------------------------- #
_VALID_TEXT = """manifest_version: 1
order: 1
name: sample-skill
version: 1.0.0
scenario: scenario1
description: 样例 skill
handler: _ingest_parse
prompt_version: deterministic
deterministic: true
timeout: 10
max_tokens: 512
required_providers: []
side_effects: [read_file]
limits:
  max_input_chars: 500000
  max_output_chars: 500000
input_schema:
  type: object
  required: [text]
  properties:
    text: {type: string}
output_schema:
  type: object
  required: [ok]
  properties:
    ok: {type: boolean}
"""


def test_valid_sample_manifest_parses():
    m = parse_manifest(_VALID_TEXT, "sample.yaml")
    assert m.name == "sample-skill"
    assert m.input_schema["required"] == ["text"]


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("name: sample-skill\n", "", "MANIFEST_INVALID"),
        ("version: 1.0.0\n", "", "MANIFEST_INVALID"),
        ("manifest_version: 1\n", "manifest_version: 2\n", "MANIFEST_INVALID"),
        ("order: 1\n", "order: 1\nextra_field: boom\n", "MANIFEST_INVALID"),
        ("handler: _ingest_parse\n", "handler: os.system\n", "MANIFEST_INVALID"),
        ("name: sample-skill\n", "name: Bad_Name\n", "MANIFEST_INVALID"),
        ("text: {type: string}\n", "text: {type: string, pattern: '.*'}\n", "MANIFEST_INVALID_SCHEMA"),
        ("input_schema:\n  type: object\n", "input_schema:\n  type: array\n", "MANIFEST_INVALID_SCHEMA"),
        ("  required: [text]\n", "  required: text\n", "MANIFEST_INVALID_SCHEMA"),
    ],
)
def test_invalid_manifest_rejected_with_structured_code(old, new, code):
    text = _VALID_TEXT.replace(old, new, 1)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad.yaml")
    assert ei.value.code == code


def _write_manifest(root: Path, dirname: str, text: str) -> None:
    d = root / dirname
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.yaml").write_text(text, encoding="utf-8")


def test_manifest_dir_rejects_name_mismatch(tmp_path):
    _write_manifest(tmp_path, "wrong-dir", _VALID_TEXT)
    with pytest.raises(ManifestError) as ei:
        load_manifests_dir(tmp_path)
    assert ei.value.code == "MANIFEST_NAME_MISMATCH"


def test_manifest_dir_rejects_duplicate_order(tmp_path):
    _write_manifest(tmp_path, "sample-skill", _VALID_TEXT)
    other = _VALID_TEXT.replace("name: sample-skill", "name: other-skill")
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
    _write_manifest(
        tmp_path,
        "sample-skill",
        _VALID_TEXT.replace("handler: _ingest_parse", "handler: _no_such_handler"),
    )
    with pytest.raises(ManifestError) as ei:
        register_scenario1_skills(SkillRegistry(), tmp_path)
    assert ei.value.code == "MANIFEST_HANDLER_MISSING"

    tmp2 = tmp_path / "s2"
    _write_manifest(
        tmp2,
        "sample-skill",
        _VALID_TEXT.replace("scenario: scenario1", "scenario: scenario2"),
    )
    with pytest.raises(ManifestError) as ei2:
        register_scenario1_skills(SkillRegistry(), tmp2)
    assert ei2.value.code == "MANIFEST_SCENARIO_MISMATCH"


# --------------------------------------------------------------------------- #
# 3b) P0-G4-1 必填资源字段：timeout/max_tokens/required_providers/side_effects/limits
# --------------------------------------------------------------------------- #
_REQUIRED_RESOURCE_FIELDS = [
    ("timeout", "timeout: 10@@"),
    ("max_tokens", "max_tokens: 512@@"),
    ("required_providers", "required_providers: []@@"),
    ("side_effects", "side_effects: [read_file]@@"),
    ("limits", "limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@"),
]
_REQUIRED_RESOURCE_FIELDS = [(f, b.replace("@@", chr(10))) for f, b in _REQUIRED_RESOURCE_FIELDS]


@pytest.mark.parametrize(("field", "block"), _REQUIRED_RESOURCE_FIELDS)
def test_missing_required_manifest_field_fails_with_skill_and_field(tmp_path, field, block):
    # 缺任一必填资源字段 → 注册失败，且错误消息同时指出 skill 名与字段名
    assert block in _VALID_TEXT
    text = _VALID_TEXT.replace(block, "", 1)
    assert text != _VALID_TEXT
    root = tmp_path / "missing"
    _write_manifest(root, "sample-skill", text)
    with pytest.raises(ManifestError) as ei:
        register_scenario1_skills(SkillRegistry(), root)
    assert ei.value.code == "MANIFEST_INVALID"
    assert "sample-skill" in ei.value.message
    assert field in ei.value.message
    with pytest.raises(ManifestError) as ei2:
        parse_manifest(text, "app/skills/manifests/sample-skill/manifest.yaml")
    assert ei2.value.code == "MANIFEST_INVALID"
    assert "sample-skill" in ei2.value.message and field in ei2.value.message


def test_all_real_manifests_have_required_resource_fields():
    manifests = load_manifests_dir(default_manifest_dir())
    assert len(manifests) == 7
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
    ("timeout: 10@@", "timeout: 0@@"),
    ("timeout: 10@@", "timeout: -1@@"),
    ("timeout: 10@@", "timeout: abc@@"),
    ("max_tokens: 512@@", "max_tokens: 0@@"),
    ("max_tokens: 512@@", "max_tokens: -5@@"),
    ("max_tokens: 512@@", "max_tokens: many@@"),
    ("max_tokens: 512@@", "max_tokens: [512]@@"),
    ("required_providers: []@@", "required_providers: [123]@@"),
    ("required_providers: []@@", "required_providers: {}@@"),
    ("side_effects: [read_file]@@", "side_effects: [rm_rf]@@"),
    ("side_effects: [read_file]@@", "side_effects: [read_file, read_file]@@"),
    ("side_effects: [read_file]@@", "side_effects: read_file@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits:@@  max_input_chars: 500000@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits:@@  max_input_chars: 0@@  max_output_chars: 500000@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits:@@  max_input_chars: abc@@  max_output_chars: 500000@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits:@@  max_input_chars: 500000@@  max_output_chars: true@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits: []@@"),
    ("limits:@@  max_input_chars: 500000@@  max_output_chars: 500000@@", "limits: {}@@"),
]
_RESOURCE_TYPE_ERRORS = [
    (a.replace("@@", chr(10)), b.replace("@@", chr(10))) for a, b in _RESOURCE_TYPE_ERRORS
]


@pytest.mark.parametrize(("old", "new"), _RESOURCE_TYPE_ERRORS)
def test_manifest_resource_fields_type_errors_rejected(old, new):
    assert old in _VALID_TEXT
    text = _VALID_TEXT.replace(old, new, 1)
    assert text != _VALID_TEXT
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad-resource.yaml")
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
# 5) 7 个 Skill 全链路真实出参通过 output_schema（registry 内部已强校验）
# --------------------------------------------------------------------------- #
async def test_all_seven_skills_flow_outputs_match_manifest(registry, bundle):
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
    match = await call(
        "match-score",
        {"job": JOB, "parsed_text": ing["parsed_text"], "profile": profile},
    )
    dims = match["dimensions"]
    miss = {"id": dims[0]["id"], "score": dims[0]["score"], "gap": dims[0]["gap"], "reason": "manifest 测试"}
    await call(
        "repair-evidence",
        {"job": JOB, "parsed_text": ing["parsed_text"], "profile": profile, "misses": [miss]},
    )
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

    assert seen == EXPECTED_NAMES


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
    data = yaml.safe_load((default_manifest_dir() / "ingest-parse" / "manifest.yaml").read_text(encoding="utf-8"))
    data["version"] = bad_version
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    with pytest.raises(ManifestError) as ei:
        parse_manifest(text, "bad-version.yaml")
    assert "version" in str(ei.value)
