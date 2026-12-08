.PHONY: help check test lint kind-up kind-down exp-sched-01 exp-sched-02 \
        cpu-lane-up cpu-lane-down exp-cpu-02 exp-cpu-03 \
        dry-run gpu-up gpu-down exp-gpu-01 exp-gpu-02 exp-gpu-03 exp-validate numbers clean

KIND_CLUSTER := llm-serving-lab
# Every kubectl call names the context explicitly: on a machine with other clusters configured,
# "whatever the current context happens to be" is how an experiment lands on the wrong cluster.
KUBE_CONTEXT := kind-$(KIND_CLUSTER)

help: ## show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

## ---------------------------------------------------------------- laptop half
## Everything below runs on any machine with Docker. No GPU, no cloud account.

check: lint test ## everything that must be green before claiming anything
	@echo "check: ok"

test: ## discipline tests — stdlib only, nothing to install
	@python3 -m unittest discover -s tests -v

lint: ## byte-compile; ruff and shellcheck if present
	# `cmd && A || B` is WRONG here: if A FAILS, B runs and can mask the failure.
	# Each tool gets an explicit if/else so a real error propagates.
	@if command -v ruff >/dev/null 2>&1; then ruff check .; \
	 else python3 -m compileall -q bench scripts tests; fi
	@if command -v shellcheck >/dev/null 2>&1; then shellcheck k8s/*.sh infra/k3s/*.sh; \
	 else echo "  (shellcheck not installed — skipping; CI runs it)"; fi

kind-up: ## create the pinned kind cluster and advertise a fake GPU
	kind create cluster --config k8s/kind-cluster.yaml
	./k8s/advertise-capacity.sh $(KIND_CLUSTER)-control-plane 1

kind-down: ## delete the kind cluster
	kind delete cluster --name $(KIND_CLUSTER)

exp-sched-01: ## GPU indivisibility: 4 replicas vs 1 GPU, against a CPU control
	@echo "NOT IMPLEMENTED — see k8s/sched-01-*.yaml. Writes data/sched-01/."
	@exit 1

exp-sched-02: ## API-server rejection of fractional quantity and request!=limit
	@echo "NOT IMPLEMENTED — see k8s/sched-02-*.yaml. Writes data/sched-02/ golden files."
	@exit 1

## ---------------------------------------------------------------- CPU lane
## The paged-attention-engine on kind: the laptop analogue of GPU-02 and GPU-03, and the stub
## that dry-run drives. Needs the engine image built locally. See docs/guide-cpu-lane.md.

ENGINE_IMAGE ?= paged-attention-engine:dev
# Checkout of https://github.com/Developer1010x/paged-attention-engine the image was built from.
# Its commit goes into every provenance header; cpu_lane.py refuses to run without one.
ENGINE_SRC   ?= ../paged-attention-engine
ENGINE_REF   ?= $(shell git -C $(ENGINE_SRC) rev-parse --short HEAD 2>/dev/null)
CPU_LANE      = python3 bench/cpu_lane.py --context $(KUBE_CONTEXT) \
                  --engine-ref "$(ENGINE_REF)" --image $(ENGINE_IMAGE)

cpu-lane-up: ## kind cluster + the paged engine Deployment; waits until /readyz is 200
	@if kind get clusters | grep -qx $(KIND_CLUSTER); then echo "kind cluster $(KIND_CLUSTER) already exists"; \
	 else kind create cluster --config k8s/kind-cluster.yaml; fi
	kind load docker-image $(ENGINE_IMAGE) --name $(KIND_CLUSTER)
	kubectl --context $(KUBE_CONTEXT) apply -f k8s/engine-cpu.yaml
	kubectl --context $(KUBE_CONTEXT) rollout status deployment/paged-engine --timeout=300s

cpu-lane-down: kind-down ## delete the kind cluster, engine included

exp-cpu-02: ## CPU analogue of GPU-02: concurrency sweep into KV-cache saturation. Writes data/cpu-02/
	$(CPU_LANE) --experiment cpu-02 --command "make exp-cpu-02" --out data/cpu-02/raw.jsonl \
	  --num-kv-blocks 32 --concurrency 1,2,4,8,16 --requests-per-level 4 \
	  --prompt-tokens 64 --max-tokens 64
	python3 scripts/analyse.py data/cpu-02/raw.jsonl --correlate
	python3 scripts/make_numbers.py

exp-cpu-03: ## CPU analogue of GPU-03: where batching stops buying throughput. Writes data/cpu-03/
	$(CPU_LANE) --experiment cpu-03 --command "make exp-cpu-03" --out data/cpu-03/raw.jsonl \
	  --num-kv-blocks 512 --concurrency 1,2,4,8,16,32,64 --requests-per-level 8 \
	  --prompt-tokens 32 --max-tokens 32
	python3 scripts/analyse.py data/cpu-03/raw.jsonl --correlate
	python3 scripts/make_numbers.py

## ---------------------------------------------------------------- GPU half
## Costs money. dry-run is the gate, enforced here rather than by discipline.

# The CPU engine is the stub: the same driver -> scraper -> analyse -> make_numbers path the GPU
# experiments will use, first live against the engine on kind, then against a replay of that run.
# Writes only under scratch/ (gitignored) and deletes the kind cluster after the live leg.
# Not covered: GPU-01 (no script exists yet) and the vLLM metric names (unconfirmed until day one).
DRY_RUN_DIR := scratch/dry-run
DRY_RUN_LOAD = --concurrency 1,2 --requests-per-level 2 --prompt-tokens 16 --max-tokens 8

dry-run: ## run the bench scripts end to end against the CPU engine, then against its replay
	$(MAKE) cpu-lane-up
	$(CPU_LANE) --experiment dry-run --command "make dry-run" --out $(DRY_RUN_DIR)/live/raw.jsonl \
	  --num-kv-blocks 64 $(DRY_RUN_LOAD)
	python3 scripts/analyse.py $(DRY_RUN_DIR)/live/raw.jsonl --correlate
	$(MAKE) cpu-lane-down
	python3 bench/replay_server.py $(DRY_RUN_DIR)/live/raw.jsonl --port 18081 & pid=$$!; \
	 trap 'kill $$pid' EXIT; \
	 for _ in 1 2 3 4 5 6 7 8 9 10; do curl -sf http://127.0.0.1:18081/healthz >/dev/null && break; sleep 0.5; done; \
	 python3 bench/driver.py --url http://127.0.0.1:18081 $(DRY_RUN_LOAD) \
	   --out $(DRY_RUN_DIR)/replay/raw.jsonl --command "make dry-run (replay leg)" && \
	 python3 scripts/analyse.py $(DRY_RUN_DIR)/replay/raw.jsonl --correlate
	python3 scripts/make_numbers.py
	@echo "dry-run: ok — live against the CPU engine and against its replay"

gpu-up: dry-run ## apply the OpenTofu module (BILLABLE)
	cd infra/opentofu && tofu init && tofu apply

gpu-down: ## destroy it. Not optional. Verify with an empty tofu plan.
	cd infra/opentofu && tofu destroy && tofu plan -detailed-exitcode

exp-gpu-01: ## cold start decomposed into five timed phases
	@echo "NOT IMPLEMENTED — writes data/gpu-01/."
	@exit 1

exp-gpu-02: ## concurrency sweep to KV-cache saturation
	@echo "NOT IMPLEMENTED — writes data/gpu-02/."
	@exit 1

exp-gpu-03: ## TTFT/ITL p50-p90-p99 and tokens/sec at concurrency 1..32
	@echo "NOT IMPLEMENTED — writes data/gpu-03/."
	@exit 1

exp-validate: ## replay the scheduling manifests against the real device plugin
	@echo "NOT IMPLEMENTED — writes data/validate/ as an N-of-M table."
	@exit 1

## ---------------------------------------------------------------- honesty
numbers: ## regenerate every figure in README.md and FINDINGS.md from data/
	@python3 scripts/make_numbers.py

clean:
	@find . -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
