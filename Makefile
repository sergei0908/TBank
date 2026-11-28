PYTHON ?= python
RUFF ?= ruff

.PHONY: check test mock build

check:
	$(RUFF) check .
	$(RUFF) format --check .
	$(MAKE) test

test:
	$(PYTHON) -m unittest discover -s tests -v

mock:
	$(PYTHON) scripts/generate_mock_data.py

build:
	docker compose build

.PHONY: demo decision
demo:
	$(PYTHON) -m src.pipeline --mock

decision:
	$(PYTHON) -m src.pipeline $(if $(HANDOFF),--handoff "$(HANDOFF)")

.PHONY: model
model:
	@test -s hackathon_cashback/transactions.csv && ! head -c 100 hackathon_cashback/transactions.csv | grep -q 'git-lfs.github.com/spec' || git lfs pull
	docker build --build-arg GIT_COMMIT="$$(git rev-parse HEAD)" -t tbank-final .
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -v "$(CURDIR):/work" -v "$(CURDIR)/hackathon_cashback:/work/hackathon_cashback:ro" tbank-final python -m scripts.run_final
