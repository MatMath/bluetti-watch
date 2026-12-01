"""bluetti-watch: keep a BLUETTI power station's AC/DC outputs ON via the BLUETTI cloud.

Safety rule baked into this package: it can only ever send the value "1" (ON)
to a short allowlist of output switches. There is no code path that turns
anything off.
"""

__version__ = "0.1.0"
