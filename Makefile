# AI 招聘助手 MVP · 常用命令（M0：test / demo 已可用；其余为 M1–M4 目标入口）

PY ?= .venv/Scripts/python.exe

.PHONY: install test test-twice demo config-sync seed up down dev eval

install:
	uv pip install --python $(PY) -e . --no-deps

test:
	$(PY) -m pytest

test-twice:
	$(PY) -m pytest && $(PY) -m pytest

# M0 最小可运行演示：Mock LLM、无 Key、纯本地；产出 MatchReport + QuestionSet 摘要
demo:
	$(PY) -m app.cli demo --use-golden-sample

# 以下目标在 M1+ 落地（当前未验收）
config-sync:
	$(PY) scripts/config_sync.py

seed:
	$(PY) scripts/seed_demo.py

up:
	docker compose up -d

down:
	docker compose down

dev:
	$(PY) -m uvicorn app.main:app --reload --port 8000

eval:
	$(PY) scripts/run_eval.py
