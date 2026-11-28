#!/usr/bin/env python3
"""Imager — human-facing shim. The service launches as `python -m imager`
(see imager/__main__.py and the long-running-services skill)."""
from imager.__main__ import main

if __name__ == "__main__":
    main()
