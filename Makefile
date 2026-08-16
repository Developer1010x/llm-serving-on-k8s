.PHONY: help check test lint kind-up kind-down exp-sched-01 exp-sched-02 \
        dry-run gpu-up gpu-down exp-gpu-01 exp-gpu-02 exp-gpu-03 exp-validate numbers clean

KIND_CLUSTER := llm-serving-lab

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

## ---------------------------------------------------------------- GPU half
## Costs money. dry-run is the gate, enforced here rather than by discipline.

dry-run: ## run every GPU script end to end against a CPU stub
	@echo "NOT IMPLEMENTED — must pass before gpu-up is allowed to run."
	@exit 1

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
