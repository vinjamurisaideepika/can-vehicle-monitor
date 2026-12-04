# Hardware debugging lab

Step-by-step bring-up and fault tests for the real boards. Each step says
what to do and what to expect. Expected values come from the CAN standard,
from calculation or from the canmon models (`canmon wire`, `canmon
faultsim`), and are marked as such. Work through it top to bottom: every
step assumes the previous one passed.

**Status:** all steps below are verified in simulation and on SocketCAN
`vcan0` (CI). Hardware validation on the boards is in progress.

Equipment (nothing else is needed): NUCLEO-F446RE, ESP32-S3 DevKit,
breadboard, jumper wires, USB logic analyser (8 ch, up to 24 MS/s) with
PulseView. There is no multimeter or oscilloscope, so every electrical
check below is done with the logic analyser or with the firmware's own
diagnostics (`status`, error counters, last error code).

## 0. Before anything is connected

| Check | How | Expected |
|---|---|---|
| Firmware first | flash both boards *before* wiring the bus | TX pins are open-drain from start-up, so the boards can't drive against each other |
| Common ground | one jumper Nucleo GND ↔ ESP32 GND ↔ analyser GND | without it the analyser shows noise and nodes see form errors |
| Idle bus level | analyser D0 on the bus row, both boards running, ECU `mute on` | line stays HIGH (recessive) |
| Open-drain works | ECU `mute off`, ESP32 unplugged from the bus row | line toggles LOW/HIGH, the ECU retransmits (step 2/3) |

## 1. STM32 alone in loopback mode

CubeMX: CAN1 *Operating Mode* = **Loopback**. The controller receives its own
frames internally and generates its own ACK, so bit timing, filters and
the RX interrupt can be tested without a second node.

* Expected on the console with `log on`: every `TX 0x0C0` followed by `RX 0x0C0 [8] ...`.
* `status`: `error-active TEC=0 REC=0`.
* If nothing is received: check the filter bank (`SlaveStartFilterBank = 14`)
  and that the **CAN1 RX0** interrupt is enabled in NVIC.

Expected result: as above. (Loopback needs no wiring, so this step does not depend on the bus at all.)

## 2. Bit timing on the pin

Back to **Normal** mode, ESP32 not connected yet. Logic analyser D0 on the
bus row (PA11 + PA12), sample rate 24 MHz.

* The ECU transmits SOF + frame, gets no ACK, retransmits.
* Measure the shortest pulse: it must be **one bit = 8.0 µs** (125 kbit/s).
* Compare a whole frame with `canmon wire 0C0 <the 8 data bytes>`: same
  stuff-bit positions, SOF..EOF duration as printed.
* Rising edge: zoom on a LOW → HIGH transition and count the samples from
  the bit boundary to the first HIGH sample (41.7 ns each). Expected from
  the pull-up estimate in [wiring.md](wiring.md#limits-be-honest-about-them):
  well under 1.5 µs, far before the 6.3 µs sample point.

Expected (generated with `canmon wire 0C0 2C0B57732A051DF2`): shortest pulse 8.0 µs, frame SOF..EOF **114 bits = 912 µs**, 6 stuff bits. Reference waveform: [docs/img/frame-0x0C0-bitstream.png](img/frame-0x0C0-bitstream.png).

## 3. Missing ACK (single node on the bus)

Take the ESP32's two wires (GPIO4, GPIO5) out of the bus row. See README
case study 4. Run `status` once per second for 10 s.

Expected (model, `canmon faultsim ack`; the `status` command samples once
per second, so on the board you only see the final value):

| attempt | time after unplugging | TEC | bus state | last-error |
|---|---|---|---|---|
| 1 | 0.98 ms | 8 | error-active | ack |
| 12 | 11.8 ms | 96 | error-warning | ack |
| 16 | 15.7 ms | 128 | error-passive | ack |
| any later | > 15.7 ms | 128 | error-passive | ack |

Expected: `last-error=ack`, TEC rises by 8 per attempt to **128**, then
stays there (error-passive transmitter + ACK error exception), so no
bus-off. In PulseView: the ACK slot after the CRC delimiter stays high.

## 4. Two nodes

Put GPIO4 and GPIO5 back into the bus row, start both.

* ECU console: `[state] DEGRADED -> RUNNING`, LED blinks at 1 Hz.
* ESP32 Serial Monitor: `[DASH] ... | OK`, RGB LED green.
* PulseView with the CAN decoder on the bus line: decoded IDs 0x0C0, 0x3C0,
  0x2A0, DLC 8, CRC OK and **ACK slot dominant**.

Expected in PulseView: the ACK slot (bit after the CRC delimiter) is LOW. On a
single wire the analyser can't show *which* node pulled it low, but only the
receiver can: the sender itself sends that bit recessive. Compare with the
green ACK bit in the [generated waveform](img/frame-0x0C0-bitstream.png).

## 5. Monitor the real bus from the PC (no CAN adapter)

```bash
# ESP32 sees the ECU's frames; type 'l' in its serial monitor first
canmon serial /dev/ttyUSB0 --ignore 2A0
# ECU sees the dashboard's frames; type 'log on' first
canmon serial /dev/ttyACM0 --ignore 0C0 --ignore 3C0
```

Timestamps are taken on the PC, so they include UART + USB latency; use
them for decoding and E2E checks, not for jitter measurements.

Expected: the same summary format as [docs/results/canmon-report.txt](results/canmon-report.txt), with `verdict: OK` on a healthy bus.

## 6. Fault injection on hardware

| ECU command | Expected on the ESP32 | Reproduced in simulation with |
|---|---|---|
| `fault crc` | 10 × `[e2e] 0x0C0 rejected: bad DLC/checksum`, E2E_ERROR, ENGINE_TIMEOUT after 500 ms | `canmon sim --fault crc@5` |
| `fault counter` | `[e2e] 0x0C0 counter jump` while the counter is frozen | `canmon sim --fault counter@5` |
| `mute on` | ENGINE_TIMEOUT + BODY_TIMEOUT, red LED | `canmon sim --fault mute@5+5` |
| `drive accel` for ~70 s | OVERSPEED, then OVERHEAT and CHECK_ENGINE | `canmon sim --drive accel` |

## 7. Bus-off and recovery

Take the ECU's TX wire (PA12) out of the bus row for ~2 s and leave RX
(PA11) connected. The ECU now drives SOF dominant, but reads the bus as recessive,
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
[info] attempting bus-off recovery #1      (1 s later, TX wire still out)
[state] BUS_OFF -> RECOVERING
[state] RECOVERING -> RUNNING              (BOFF clears after 128 x 11 recessive bits)
[state] RUNNING -> BUS_OFF                 (the next frames fail again)
...                                        (put the TX wire back)
[state] RECOVERING -> RUNNING              (and it stays there)
```

The ESP32 is not affected; it reports ENGINE_TIMEOUT while the ECU is off the bus.

Expected timing (model, `canmon faultsim bit0`): bus-off **5.6 ms** after the TX wire is pulled (32 failed attempts, TEC 256). After putting it back, the ECU waits for the next 1 s recovery attempt, then needs at least 11.264 ms of idle bus (128 × 11 bits), so RUNNING comes back within about 1 s.

## Error code cheat sheet

| bxCAN LEC (`status`) | SocketCAN error frame (`candump -e`) | Typical cause on this setup |
|---|---|---|
| ack | `no-ack` | other node unpowered, not started, or its RX not on the bus line |
| bit-recessive (bit1) | `prot=bit1` | bus stuck dominant (bus row touching GND, a pin left push-pull LOW) |
| bit-dominant (bit0) | `prot=bit0` | TX wire not in the bus row, bus cannot be pulled low |
| stuff / form | `prot=stuff` / `prot=form` | bit-rate or sample-point mismatch, rising edge too slow (long wires, extra load) |
| crc | `prot=... at=CRC` | noise, long wires, missing common GND |
