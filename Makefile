PYTHON ?= python3

.PHONY: check test build doctor clean

check:
	PYTHONPATH=src $(PYTHON) -m compileall -q src tests tools
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

build:
	$(PYTHON) tools/build_onefile.py

doctor:
	./blueStackRoot.command doctor

clean:
	rm -rf build dist
