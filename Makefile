PYTHON ?= python3

.PHONY: check test swift-test build app cli release doctor clean

check:
	PYTHONPATH=src $(PYTHON) -m compileall -q src tests tools
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

ifeq ($(shell uname -s),Darwin)
	$(MAKE) swift-test
endif

swift-test:
	mkdir -p build
	xcrun swiftc -parse-as-library -swift-version 5 -target arm64-apple-macos13.0 macOS/Engine.swift macOS/Model.swift tests/swift/EngineTests.swift -o build/EngineTests
	./build/EngineTests

test:
	PYTHONPATH=src $(PYTHON) -m unittest discover -s tests -v

build: app

app:
	$(PYTHON) tools/build_app.py

release:
	$(PYTHON) tools/build_app.py --notarize

cli:
	$(PYTHON) tools/build_onefile.py

doctor:
	./blueStackRoot.command doctor

clean:
	rm -rf build dist
