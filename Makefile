PYTHON ?= python3
PREFIX ?= /usr/local
BUILD ?= build

.PHONY: all check-deps check check-ui export-web install uninstall clean
all: check-deps
	@mkdir -p $(BUILD)
	install -m755 ubuntunes $(BUILD)/ubuntunes
	@echo 'Python player ready. Run ./ubuntunes (no compilation needed).'

check-deps:
	$(PYTHON) -m ubuntunes_player --check-deps

check: check-deps
	$(PYTHON) -Werror -m compileall -q ubuntunes_player tests scripts
	$(PYTHON) -m unittest discover -s tests -p 'test_*.py' -v

check-ui: check-deps
	$(PYTHON) tests/ui_smoke.py

export-web:
	$(PYTHON) -m ubuntunes_player.web_export --output "$(BUILD)/web-player"

install:
	$(PYTHON) scripts/install.py --prefix "$(PREFIX)" --destdir "$(DESTDIR)"

uninstall:
	$(PYTHON) scripts/install.py --prefix "$(PREFIX)" --destdir "$(DESTDIR)" --uninstall

clean:
	$(PYTHON) scripts/install.py --clean
