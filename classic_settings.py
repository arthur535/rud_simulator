"""Test support: import this before any simulator module.

The unit tests assert edges of the small "classic" thresholds. config.py holds
the kiwi defaults, so they are swapped here. KIWI keeps the real defaults.
"""
import config

KIWI = {key: getattr(config, key) for key in config.PROFILES["classic"]}
for key, value in config.PROFILES["classic"].items():
    setattr(config, key, value)
