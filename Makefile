SIM_DIR := $(dir $(lastword $(MAKEFILE_LIST)))
VENV_PYTHON := $(SIM_DIR).venv/bin/python
PYTHON ?= $(if $(wildcard $(VENV_PYTHON)),$(VENV_PYTHON),python3)
OPEN ?= open

# Unspecified options inherit config.py defaults.
OPTIONS = $(if $(COUNT),--count $(COUNT)) $(if $(RX_COUNT),--rx-count $(RX_COUNT)) \
          $(if $(LIMIT),--outstanding-limit $(LIMIT)) $(ARGS)
SIM = $(PYTHON) $(SIM_DIR)main.py

.PHONY: help gui web replay run ordered reordered capture inspect open clean test

help:
	@printf '%s\n' 'RUD simulator' \
	  '  make web         Open the local browser dashboard' \
	  '  make gui         Open the desktop dashboard' \
	  '  make replay      Open the dashboard with replay enabled' \
	  '  make run         Run headlessly using config.py defaults' \
	  '  make ordered     Run headlessly with fixed delays' \
	  '  make reordered   Run headlessly with random delays' \
	  '  make capture     Run headlessly and save an HTML packet capture' \
	  '  make inspect     Capture and open the result in your browser' \
	  '  make open        Open the latest saved capture' \
	  '  make clean       Delete all timestamped run captures, including the latest' \
	  '  make test        Run the unit tests' \
	  '' 'Examples' \
	  '  make run COUNT=10000 LIMIT=8' \
	  '  make inspect COUNT=500 ARGS=--no-reordering' \
	  '  make replay COUNT=100 RX_COUNT=0'

web:
	$(SIM) --web $(OPTIONS)

gui:
	$(SIM) --ui $(OPTIONS)

replay:
	$(SIM) --visualize $(OPTIONS)

run:
	$(SIM) --headless $(OPTIONS)

ordered:
	$(SIM) --headless --no-reordering $(OPTIONS)

reordered:
	$(SIM) --headless --reordering $(OPTIONS)

capture:
	$(SIM) --headless --capture $(OPTIONS)

inspect: capture
	@$(MAKE) --no-print-directory -C $(SIM_DIR) open

# Capture filenames contain sortable timestamps.
open:
	@set -- $(SIM_DIR)captures/rud-*.html; \
	if [ ! -f "$$1" ]; then echo "No captures yet. Run make capture first."; exit 1; fi; \
	for file do latest="$$file"; done; \
	$(OPEN) "$$latest"

clean:
	@$(PYTHON) $(SIM_DIR)capture.py --clean

test:
	$(PYTHON) -m unittest discover -s $(SIM_DIR) -v
