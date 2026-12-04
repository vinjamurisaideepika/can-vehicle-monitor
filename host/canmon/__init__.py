"""canmon - host-side tooling for the CAN Bus Vehicle Monitoring System.

Decodes traffic with docs/vehicle.dbc, checks the E2E protection (checksum +
rolling counter) exactly like the firmware does, supervises cycle times,
decodes SocketCAN error frames and estimates bus load from the real
bit-stuffed frame length.
"""

__version__ = "1.0.0"
