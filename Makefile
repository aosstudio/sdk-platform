PYTHON ?= python3
BUILD_COMMON_PYTHON := $(abspath build-common/python)
export PYTHON
export PYTHONPATH := $(BUILD_COMMON_PYTHON)$(if $(PYTHONPATH),:$(PYTHONPATH))
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: check check-build-host fetch build verify

check: export MYPYPATH := $(BUILD_COMMON_PYTHON)$(if $(MYPYPATH),:$(MYPYPATH))
check:
	$(PYTHON) -m ruff format --check scripts
	$(PYTHON) -m ruff check scripts
	$(PYTHON) -m mypy --strict scripts/*.py
	for lock in locks/*.json; do $(PYTHON) -m json.tool "$$lock" >/dev/null || exit 1; done

fetch:
	mkdir -p out
	flock out/build.lock $(PYTHON) scripts/inputs.py

check-build-host:
	@test "$$(uname -sm)" = 'Linux x86_64' && getconf GNU_LIBC_VERSION >/dev/null || \
		{ printf '%s\n' 'Use Debian x86-64 with glibc for the SDK Platform build.' >&2; exit 1; }

build: check-build-host
	mkdir -p out
	flock out/build.lock $(PYTHON) scripts/build.py

verify: check-build-host
	flock out/build.lock $(PYTHON) scripts/verify.py
