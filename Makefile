# Paytrail. Windows: run the commands after each target by hand, with .venv\Scripts\python.
PY ?= .venv/bin/python

.PHONY: demo demo-stage demo-drive verify install data seed test validate sim scorecard scorecard-fcm live-one live-one-azure api worker dashboard dashboard-build smoke-sie smoke-llm check-tls live-read live-trips live-all up down reset

DEMO_ENV = SIE_MODE=mock LLM_MODE=mock WHATSAPP_PROVIDER=mock INLINE_JOBS=true DATABASE_URL=sqlite:///./paytrail.db MEDIA_BACKEND=local

$(PY):              # make demo on a fresh clone installs first
	uv venv .venv && uv pip install --python $(PY) -e ".[dev]"

demo: $(PY) data dashboard-build ## no keys: mock SIE + LLM, replay every trip, leave T11 T16 T20 T35 waiting, serve http://localhost:8000
	$(DEMO_ENV) $(PY) -m sim.timelapse --hold T11 T16 T20 T35
	@echo ""
	@echo "  Paytrail demo: http://localhost:8000"
	@echo "  1. Overview: 'Needs your attention' lists the four demo drafts."
	@echo "  2. Approvals: approve T11's POD retake request (watch it arrive on the driver's phone, right)."
	@echo "  3. Trips > LR 4511 > Submit a document > Use a sample: 'Stamped POD (retake)'. The bill follows."
	@echo "  4. Trips > LR 4516: the story from photos to bill, with the detention timestamp evidence."
	@echo "  5. Approvals: T35's one reply (contest / accept per line); Recovery: every deduction in plain words."
	@echo ""
	$(DEMO_ENV) $(PY) -m uvicorn paytrail.api.main:app --port 8000

STAGE_ENV = WHATSAPP_PROVIDER=mock INLINE_JOBS=true DATABASE_URL=sqlite:///./paytrail.db MEDIA_BACKEND=local DEMO_CONTROLS=true

demo-stage: $(PY) data dashboard-build ## recorded demo: replay on mock with T11 T16 T35 stopped before their moments; serve with .env modes
	$(PY) scripts/voice_truth.py
	$(STAGE_ENV) SIE_MODE=mock LLM_MODE=mock $(PY) -m sim.timelapse --stage
	@echo ""
	@echo "  Paytrail staged: http://localhost:8000   then, in a second terminal: make demo-drive   (see DEMO.md)"
	@echo ""
	$(STAGE_ENV) $(PY) -m uvicorn paytrail.api.main:app --port 8000

demo-drive:         ## play the staged demo live, step by step (ARGS="--auto" for a dry run, "--fallback-mock" when recording)
	$(PY) -m sim.demo_driver $(ARGS)

verify:             ## the judge checklist (mock mode): one test per check, then a PASS/FAIL table
	@status=0; SIE_MODE=mock LLM_MODE=mock $(PY) -m pytest -q tests/test_judge_checklist.py || status=$$?; \
	echo ""; cat runs/judge_checklist.md; exit $$status

install:            ## create the venv and install (needs uv: https://docs.astral.sh/uv/)
	uv venv .venv && uv pip install --python $(PY) -e ".[dev]"

data:               ## generate the seed world, Ramesh's gold set and the forward-charge gold set
	$(PY) -m data.generate.build
	$(PY) -m data.generate.build_fcm

seed: data          ## reset the database and load the seed
	$(PY) scripts/seed_db.py

validate:           ## check the knowledge base
	$(PY) knowledge/validate.py

test: validate      ## offline tests (mock SIE + mock LLM)
	$(PY) -m pytest

sim: data           ## replay all 38 trips through the webhook (uses .env modes)
	$(PY) -m sim.timelapse

scorecard: data     ## replay + score against the answer key (always mock: logic only); writes runs/<ts>/scorecard.md
	SIE_MODE=mock LLM_MODE=mock $(PY) -m eval.scorecard

scorecard-fcm: data ## the forward-charge operator (Basava Logistics): CGST/SGST, IGST, TDS on GST, GST withheld
	SIE_MODE=mock LLM_MODE=mock $(PY) -m eval.scorecard --gold data/gold_fcm

api:                ## API + built dashboard on :8000
	$(PY) -m uvicorn paytrail.api.main:app --reload --port 8000

worker:             ## job worker + scheduler (use with INLINE_JOBS=false)
	INLINE_JOBS=false $(PY) -m paytrail.orchestrator.worker

dashboard:          ## dashboard dev server on :5173 (proxies /api to :8000)
	cd dashboard && npm install && npm run dev

dashboard-build:    ## build the dashboard so the API serves it at /
	cd dashboard && npm install && npm run build

smoke-sie:          ## one real call per SIE role (needs SIE_API_KEY or SIE_BASE_URL)
	$(PY) scripts/smoke_sie.py

check-tls:         ## why HTTPS to SIE / the LLM fails: issuer seen, certifi vs system vs bundle, one-line fix
	$(PY) scripts/check_tls.py

smoke-llm:          ## one real tool call with LLM_PROVIDER (anthropic | foundry | azure_openai); --check: config only
	$(PY) scripts/smoke_llm.py $(ARGS)

live-read: data     ## SIE live, Claude mocked: measures reading quality on 4 trips
	SIE_MODE=live LLM_MODE=mock $(PY) -m eval.scorecard --trips T11 T16 T20 T26

live-trips: data    ## SIE + Claude live on 4 trips (retake, detention, TDS, shortage)
	SIE_MODE=live LLM_MODE=live $(PY) -m eval.scorecard --trips T11 T16 T20 T24

live-one: data      ## one trip (T20) with Claude live (LLM_PROVIDER from .env: anthropic or foundry), SIE mocked
	LLM_MODE=live SIE_MODE=mock $(PY) -m eval.scorecard --trips T20

live-one-azure: data ## one trip (T20) with an OpenAI model on Azure (AZURE_OPENAI_*), SIE mocked
	LLM_PROVIDER=azure_openai LLM_MODE=live SIE_MODE=mock $(PY) -m eval.scorecard --trips T20

live-all: data      ## everything live on all 38 trips
	SIE_MODE=live LLM_MODE=live $(PY) -m eval.scorecard

up:                 ## Postgres + MinIO + API + worker in Docker
	docker compose up -d --build

down:
	docker compose down

reset:
	$(PY) scripts/reset.py
