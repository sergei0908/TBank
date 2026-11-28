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
