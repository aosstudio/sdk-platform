PYTHON ?= python3
HOST_ARCH ?= $(shell uname -m)
HOST_LIBC ?= gnu
HOST_TRIPLET := $(HOST_ARCH)-linux-$(HOST_LIBC)
BUILD_COMMON_PYTHON := $(abspath build-common/python)
export PYTHON HOST_TRIPLET
export PYTHONPATH := $(BUILD_COMMON_PYTHON)$(if $(PYTHONPATH),:$(PYTHONPATH))
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: check fetch build verify

check: export MYPYPATH := $(BUILD_COMMON_PYTHON)$(if $(MYPYPATH),:$(MYPYPATH))
check:
	$(PYTHON) -m ruff format --check scripts
	$(PYTHON) -m ruff check scripts
	$(PYTHON) -m mypy --strict scripts/*.py
	$(PYTHON) -m json.tool locks/inputs.json >/dev/null

fetch:
	mkdir -p out
	flock out/build.lock $(PYTHON) scripts/inputs.py

build:
	mkdir -p out
	flock out/build.lock $(PYTHON) scripts/build.py

verify:
	flock out/build.lock $(PYTHON) scripts/verify.py
