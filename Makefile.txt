SIM_DIR := $(dir $(lastword $(MAKEFILE_LIST)))
VENV_PYTHON := $(SIM_DIR).venv/bin/python
PYTHON ?= $(if $(wildcard $(VENV_PYTHON)),$(VENV_PYTHON),python3)
OPEN ?= open

# Unspecified options inherit config.py defaults.
OPTIONS = $(if $(COUNT),--count $(COUNT)) $(if $(RX_COUNT),--rx-count $(RX_COUNT)) \
          $(if $(MESSAGES),--messages $(MESSAGES)) $(if $(MESSAGE_SIZE),--message-size $(MESSAGE_SIZE)) \
          $(if $(PACKET_SIZE),--packet-size $(PACKET_SIZE)) $(if $(PATHS),--paths $(PATHS)) \
          $(if $(LIMIT),--outstanding-limit $(LIMIT)) $(ARGS)
SIM = $(PYTHON) $(SIM_DIR)main.py

.PHONY: help web run ordered reordered capture inspect open clean test

help:
	@printf '%s\n' 'RUD simulator' \
	  '  make web         Open the local browser dashboard' \
	  '  make run         Run headlessly using config.py defaults' \
	  '  make ordered     Run headlessly with fixed delays' \
	  '  make reordered   Run with fixed per-path delays' \
	  '  make capture     Run headlessly and save an HTML packet capture' \
	  '  make inspect     Capture and open the result in your browser' \
	  '  make open        Open the latest saved capture' \
	  '  make clean       Delete all timestamped run captures, including the latest' \
	  '  make test        Run the unit tests' \
	  '' 'Examples' \
	  '  make run MESSAGES=20 MESSAGE_SIZE=5000 PACKET_SIZE=4096 PATHS=4' \
	  '  make inspect MESSAGES=125 ARGS=--no-reordering' \
	  '  make web MESSAGES=25 PATHS=1'

web:
	$(SIM) --web $(OPTIONS)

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
