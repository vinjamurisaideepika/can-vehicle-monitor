# Hardware debugging lab

Step-by-step bring-up and fault tests for the real boards. Each step says
what to do, what the CAN standard says you should see, and has a 📝 field
for what was actually measured. Work through it top to bottom: every step
assumes the previous one passed.

Equipment: NUCLEO-F446RE, ESP32-S3-DevKitC-1, 2 × 1N4148 (or BAT85),
4.7 kΩ, USB logic analyser (8 ch, ≥ 2 MS/s) with PulseView, multimeter,
optionally an oscilloscope.

## 0. Before anything is connected

| Check | How | Expected | 📝 Measured |
|---|---|---|---|
| Common ground | multimeter continuity Nucleo GND ↔ ESP32 GND | < 1 Ω | |
| Diode direction | diode test, red probe on bus line, black on TX pin | ~0.6 V (1N4148) / ~0.3 V (BAT85) | |
| Idle bus level | DC voltage bus line, both boards powered, firmware not started | ≈ 3.3 V (recessive) | |

## 1. STM32 alone in loopback mode

CubeMX: CAN1 *Operating Mode* = **Loopback**. The controller receives its own
frames internally and generates its own ACK, so bit timing, filters and
the RX interrupt can be tested without a second node.

* Expected on the console with `log on`: every `TX 0x0C0` followed by `RX 0x0C0 [8] ...`.
* `status`: `error-active TEC=0 REC=0`.
* If nothing is received: check the filter bank (`SlaveStartFilterBank = 14`)
  and that the **CAN1 RX0** interrupt is enabled in NVIC.

📝 Result:

## 2. Bit timing on the pin

Back to **Normal** mode, ESP32 not connected yet. Logic analyser on PA12 (CAN1_TX).

* The ECU transmits SOF + frame, gets no ACK, retransmits.
* Measure the shortest pulse: it must be **one bit = 8.0 µs** (125 kbit/s).
* Compare a whole frame with `canmon wire 0C0 <the 8 data bytes>`: same
  stuff-bit positions, SOF..EOF duration as printed.

📝 Shortest pulse: ___ µs. Frame duration: ___ µs (expected ___ µs).

## 3. Missing ACK (single node on the bus)

See README case study 4. Run `status` once per second for 10 s.

| t | TEC | REC | bus state | last-error |
|---|---|---|---|---|
| 📝 0 s | | | | |
| 📝 1 s | | | | |
| 📝 5 s | | | | |

Expected: `last-error=ack`, TEC rises by 8 per attempt to **128**, then
stays there (error-passive transmitter + ACK error exception), so no
bus-off. In PulseView: the ACK slot after the CRC delimiter stays high.

## 4. Two nodes

Connect the ESP32 (diode + RX), start both.

* ECU console: `[state] DEGRADED -> RUNNING`, LED blinks at 1 Hz.
* ESP32 Serial Monitor: `[DASH] ... | OK`, RGB LED green.
* PulseView with the CAN decoder on the bus line: decoded IDs 0x0C0, 0x3C0,
  0x2A0, and **ACK slot dominant**, driven by the *other* node's TX channel.

📝 Screenshot: `docs/img/ack-slot.png`

## 5. Monitor the real bus from the PC (no CAN adapter)

```bash
# ESP32 sees the ECU's frames; type 'l' in its serial monitor first
canmon serial /dev/ttyUSB0 --ignore 2A0
# ECU sees the dashboard's frames; type 'log on' first
canmon serial /dev/ttyACM0 --ignore 0C0 --ignore 3C0
```

Timestamps are taken on the PC, so they include UART + USB latency; use
them for decoding and E2E checks, not for jitter measurements.

📝 Paste the `canmon serial` summary here.

## 6. Fault injection on hardware

| ECU command | Expected on the ESP32 | 📝 Seen |
|---|---|---|
| `fault crc` | 10 × `[e2e] 0x0C0 rejected: bad DLC/checksum`, E2E_ERROR, ENGINE_TIMEOUT after 500 ms | |
| `fault counter` | `[e2e] 0x0C0 counter jump` once the counter resumes | |
| `mute on` | ENGINE_TIMEOUT + BODY_TIMEOUT, red LED | |
| `drive accel` for ~70 s | OVERSPEED, then OVERHEAT and CHECK_ENGINE | |

## 7. Bus-off and recovery

Pull the ECU's TX diode (PA12) out of the breadboard for ~2 s and leave RX
connected. The ECU now drives SOF dominant, but reads the bus as recessive,
so every transmission fails with a **bit0 error** (`last-error=bit-dominant`)
and TEC +8 each time. Unlike an ACK error, there is no exception for this in
error-passive, so TEC passes 255 after 32 attempts (a few milliseconds with
automatic retransmission) and the node goes
bus-off.

(Shorting the bus to GND does *not* reliably cause bus-off: a node that is
not already transmitting waits for an idle bus forever and only its REC rises.)

Expected ECU log:

```
[state] RUNNING -> BUS_OFF
[info] attempting bus-off recovery #1      (1 s later, diode still out)
[state] BUS_OFF -> RECOVERING
[state] RECOVERING -> RUNNING              (BOFF clears after 128 x 11 recessive bits)
[state] RUNNING -> BUS_OFF                 (the next frames fail again)
...                                        (put the diode back)
[state] RECOVERING -> RUNNING              (and it stays there)
```

The ESP32 is not affected; it reports ENGINE_TIMEOUT while the ECU is off the bus.

📝 Paste the logs, and note how long the ECU took from re-inserting the diode to RUNNING.

## Error code cheat sheet

| bxCAN LEC (`status`) | SocketCAN error frame (`candump -e`) | Typical cause on this setup |
|---|---|---|
| ack | `no-ack` | other node unpowered, not started, or its RX not on the bus line |
| bit-recessive (bit1) | `prot=bit1` | bus stuck dominant (short to GND, diode reversed) |
| bit-dominant (bit0) | `prot=bit0` | TX diode open / missing, bus cannot be pulled low |
| stuff / form | `prot=stuff` / `prot=form` | bit-rate or sample-point mismatch, slow diode edges |
| crc | `prot=... at=CRC` | noise, long wires, marginal dominant level |
