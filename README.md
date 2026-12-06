# CAN Bus Vehicle Monitoring System

[![firmware-build](https://github.com/vinjamurisaideepika/can-vehicle-monitor/actions/workflows/build.yml/badge.svg)](https://github.com/vinjamurisaideepika/can-vehicle-monitor/actions)

A two-node **CAN 2.0A** network at **125 kbit/s** that exchanges simulated
vehicle data, plus a **Linux SocketCAN monitor** that decodes the bus with a
DBC file, checks every frame end to end and makes faults visible.

| Part | Runs on | What it does |
|---|---|---|
| **Engine ECU** | STM32 NUCLEO-F446RE, bxCAN, STM32 HAL | simulates the vehicle, sends ENGINE/BODY status, supervises the dashboard, recovers from bus-off |
| **Dashboard** | ESP32-S3, TWAI driver | validates frames (checksum, counter, timeout), raises warnings, sends DASH_STATUS |
| **canmon** | Linux / any PC, Python | DBC decoding, E2E checks, cycle-time supervision, error-frame decoding, bus load, two-node simulator with fault injection |

I built this to learn CAN from the controller registers up: interrupt-driven
firmware, a node state machine with error and bus-off handling, a message
database shared by C, Python and a DBC, and a test setup in which I can
reproduce every fault without hardware. The
[debugging case studies](#debugging-case-studies) describe the bugs I found
and how I found them.

---

## Architecture

```mermaid
flowchart LR
    subgraph HW["Breadboard (single-wire open-drain bus, 125 kbit/s)"]
        ECU["STM32 Engine ECU<br/>bxCAN · TIM6 scheduler<br/>node_fsm · UART console"]
        DASH["ESP32-S3 Dashboard<br/>TWAI · E2E checks<br/>warnings · RGB LED"]
        ECU <-- "0x0C0 / 0x3C0" --> DASH
        DASH -- "0x2A0" --> ECU
    end
    subgraph PC["Linux PC"]
        SIM["canmon sim<br/>(same model, fault injection)"]
        VCAN[("vcan0<br/>SocketCAN")]
        MON["canmon monitor<br/>DBC · E2E · timeouts<br/>error frames · bus load"]
        LOG["candump .log<br/>events.csv"]
        SIM --> VCAN --> MON --> LOG
    end
    ECU -. "UART frame log" .-> MON
    DASH -. "UART frame log" .-> MON
    LOG -. "canmon report" .-> MON
```

The same message database is used everywhere:
[`firmware/common/can_messages.h`](firmware/common/can_messages.h) (both
firmware nodes), [`docs/vehicle.dbc`](docs/vehicle.dbc) (canmon,
SavvyCAN, cantools) and [`host/canmon/protocol.py`](host/canmon/protocol.py).
A test compiles the C header and checks that all three produce **identical
bytes**, so they cannot drift apart without CI failing.

```
firmware/common/              can_messages.h: IDs, packing, checksum, counter
firmware/stm32_engine_ecu/    Core/{Src,Inc}/app: app, can_driver, node_fsm, vehicle_sim, uart_console
firmware/esp32s3_dashboard_node/  Arduino sketch (TWAI)
host/canmon/                  monitor, simulator, DBC, E2E, error frames, wire-level bit stuffing
host/tests/                   pytest: C-vs-DBC check, fault scenarios, vcan0 integration
tests/                        C unit tests of firmware logic (gcc, ASan + UBSan)
tools/ci/                     command-line STM32 build + flash (also used by CI)
docs/                         wiring, CubeMX settings, DBC, hardware debugging lab
```

## Quick start without hardware (Linux, 2 minutes)

```bash
# 1. a virtual CAN interface
sudo modprobe vcan
sudo ip link add dev vcan0 type vcan && sudo ip link set up vcan0

# 2. the tools
pip install -e "host[dev]"

# 3. terminal 1: both nodes, with faults at t = 10 s and t = 20 s
canmon sim --fault crc@10 --fault mute@20+2

# 4. terminal 2: live decoded view          terminal 3: raw view
canmon monitor --live --log run.log          candump -ta vcan0
```

On macOS or Windows (no SocketCAN), the simulator can write a candump log
directly:

```bash
canmon sim --offline run.log --duration 20 --fault crc@5 --fault mute@10+2 --fault counter@15
canmon report run.log -v
```

<details>
<summary>Output of that command (simulated run, not hardware)</summary>

```
       5.000 ERROR CHECKSUM        0x0C0 ENGINE_STATUS checksum 0xD6, expected 0x8C
       5.001 WARN  DASH_WARNINGS   0x2A0 E2E_ERROR
       ...
       5.401 WARN  DASH_WARNINGS   0x2A0 ENGINE_TIMEOUT E2E_ERROR
       6.001 INFO  DASH_WARNINGS   0x2A0 none
      10.600 ERROR TIMEOUT         0x0C0 ENGINE_STATUS missing for > 500 ms (5 periods)
      10.600 WARN  DASH_WARNINGS   0x2A0 ENGINE_TIMEOUT
      12.000 INFO  RECOVERED       0x0C0 ENGINE_STATUS back after 2100 ms
      12.000 WARN  COUNTER_JUMP    0x3C0 BODY_STATUS counter 4 -> 9 (4 frame(s) lost)
      15.000 WARN  COUNTER_REPEAT  0x0C0 ENGINE_STATUS counter stuck at 6
       ...
ID    name            frames  cycle    mean    std    min     max  e2e lost  rep  t/o
0x0C0 ENGINE_STATUS      180    100   100.0    0.2     99     101   10    0   10    1
0x2A0 DASH_STATUS        100    200   200.0    0.2    199     201    0    0    0    0
0x3C0 BODY_STATUS         36    500   557.1  338.1    500    2500    0    4    0    0
frames=316 error_frames=0 peak_load=1.8% @ 125 kbit/s
verdict: PROBLEMS FOUND
```
</details>

| `canmon` command | Use |
|---|---|
| `monitor [-i socketcan -c can0] [--live] [--log x.log] [--events e.csv]` | live decoding and supervision on any python-can interface |
| `sim [--fault KIND@START[+DUR]] [--drive cycle\|accel\|...] [--no-dash] [--offline x.log]` | Engine ECU + Dashboard simulator. Faults: `crc counter mute dlc wrongid jitter babble dashoff` |
| `report x.log [-v] [--events e.csv]` | offline analysis of `candump -l`, `.asc` or `.blf` logs; exit code 1 if problems |
| `serial /dev/ttyACM0 [--ignore 2A0]` | monitor the **real boards without a CAN adapter**: parses the nodes' `RX 0x0C0 [8] ..` UART log |
| `wire 0C0 2C0B57732A051DF2` | prints the frame's bit stream with stuff bits, to compare with a logic-analyser capture |
| `faultsim ack\|bit0` | ISO 11898-1 error-counter model: how TEC and the error state evolve when every attempt fails |

## Building and flashing the boards

```bash
# STM32 Engine ECU (arm-none-eabi-gcc + OpenOCD)
make -C tools/ci deps        # STM32F4 HAL + CMSIS into tools/ci/vendor (once)
make -C tools/ci -j          # build/firmware.elf + firmware.bin
make -C tools/ci flash       # program the Nucleo over the on-board ST-LINK

# ESP32-S3 Dashboard (arduino-cli, Arduino-ESP32 core 3.x)
arduino-cli core install esp32:esp32
arduino-cli compile --fqbn esp32:esp32:esp32s3 firmware/esp32s3_dashboard_node
arduino-cli upload  --fqbn esp32:esp32:esp32s3 -p /dev/cu.usbmodem* firmware/esp32s3_dashboard_node

./check.sh                   # every check CI runs: C tests, Python tests, lint, cross-build
```

Both consoles run at 115200 baud. The bus wiring is in
[docs/wiring.md](docs/wiring.md), the bring-up order in
[docs/hardware-debugging.md](docs/hardware-debugging.md).

## Message database

| ID | Name | Sender | Period | Content |
|---|---|---|---|---|
| 0x0C0 | ENGINE_STATUS | ECU | 100 ms | rpm, speed, coolant, throttle, gear, check-engine |
| 0x2A0 | DASH_STATUS | Dashboard | 200 ms | warning flags, RX statistics |
| 0x3C0 | BODY_STATUS | ECU | 500 ms | battery, fuel, ignition, door, seat belt |

Lower ID = higher arbitration priority, so engine data gets the lowest ID.
Every frame carries a **4-bit rolling counter** (byte 6) and a **checksum
that includes the CAN ID** (byte 7), similar to AUTOSAR E2E protection.
Receivers can therefore tell a **corrupted** frame (checksum), a **lost**
frame (counter jumps), a **frozen sender** (counter repeats), a frame
**under the wrong ID** (checksum, because the ID is included) and a **silent
node** (no frame for 5 periods).

## Engine ECU firmware

* **TIM6 at 100 Hz** only increments a tick counter; `app_loop()` turns ticks
  into the 10/100/500 ms jobs. ISRs only copy or flag; all work happens in
  the main loop.
* **CAN driver:** RX FIFO0 interrupt → 16-frame software queue; error
  interrupts (warning, passive, bus-off, last error code) are counted;
  `status` prints TEC, REC and the last error type.
* **State machine** ([`node_fsm.c`](firmware/stm32_engine_ecu/Core/Src/app/node_fsm.c),
  pure C, no HAL, unit-tested on the PC):

```
 INIT ──> DEGRADED <──────────────> RUNNING
             │   dashboard silent /    │
             │   dashboard back        │
             └──────> BUS_OFF <────────┘   (TEC > 255)
                      │    ^
              wait 1 s│    │ still bus-off after 500 ms
                      v    │
                    RECOVERING ──> RUNNING / DEGRADED
```

Green LED: 1 Hz = RUNNING, 5 Hz = DEGRADED, solid = BUS_OFF.
ESP32-S3 RGB LED: green = OK, yellow = warning, red = timeout or bus error.

### UART console (STM32, 115200 baud)

| Command | Expected result |
|---|---|
| `drive accel` (or press B1) | speed and rpm rise; above 130 km/h the dashboard raises OVERSPEED |
| `fuel 5` | dashboard raises LOW_FUEL |
| `fault crc` | 10 corrupted frames → dashboard rejects them, E2E_ERROR warning |
| `fault counter` | frozen counter → dashboard reports counter jumps |
| `mute on` | ECU stops sending → dashboard: ENGINE_TIMEOUT, red LED |
| unplug the ESP32 | no ACK → TEC rises, ECU goes error-passive and DEGRADED |
| `log on` / `status` | every frame in hex / error counters, TEC, REC, last error code |

The hardware has no CAN transceivers, diodes or resistors: both
controllers share **one jumper-wire bus line**. Each firmware switches its
CAN TX pin to **open-drain** and enables the internal pull-ups, which gives
the wired-AND behaviour CAN needs (dominant LOW wins). Only for a short
breadboard bus; see **[docs/wiring.md](docs/wiring.md)** and
**[docs/cubemx-config.md](docs/cubemx-config.md)**.

**My bench:** NUCLEO-F446RE, ESP32-S3, breadboard, jumper wires, USB logic
analyser (PulseView). I debug with the logic analyser's CAN decoder, the
firmware's own diagnostics and the PC tools below; there is no oscilloscope
or CAN adapter.

## How it is tested

| Level | What | Where |
|---|---|---|
| Target build | STM32 firmware compiled with `-Wall -Wextra -Werror` against the real HAL | CI `stm32` job |
| Firmware logic on the PC | message packing, state machine timing incl. 49-day tick wrap-around, with ASan/UBSan | `make -C tests` |
| Contract | C header ⇄ DBC ⇄ Python: 192 frames packed by C must decode and re-encode identically | `host/tests/test_protocol.py` |
| Wire level | CRC-15 residue, bit stuffing never leaves 6 equal bits, 135-bit worst case | `host/tests/test_wire.py` |
| Fault scenarios | each injectable fault → exact events expected from monitor *and* dashboard | `host/tests/test_scenarios.py` |
| Integration | simulator → real SocketCAN `vcan0` → monitor; `candump` log → `canmon report` | CI `vcan-integration` job |

```bash
make -C tests                         # firmware logic (C)
cd host && python -m pytest -q        # host tools (vcan test is skipped without vcan0)
```

---

## Debugging case studies

Each case lists **symptom → how it was found → root cause → fix → how it
stays fixed**. Cases 1 to 3 came up while I built this repository; the
evidence is in the code and the tests. Cases 4 to 6 are about the physical
bus: the numbers there come from simulation and calculation (clearly
marked), and the on-board validation follows the procedures in
[docs/hardware-debugging.md](docs/hardware-debugging.md).

### 1. Bus-off recovery that never succeeds

* **Symptom:** after a bus-off the state machine judged *every* recovery
  attempt as failed. It went `RECOVERING -> BUS_OFF` 10 ms after starting
  recovery, added another second of silence each round and logged
  failures that had not happened.
* **How found:** while moving the state machine out of `app.c` into a pure
  module, I wrote a host test that models the real controller: after a
  restart, `ESR.BOFF` stays set until the bxCAN has seen **128 × 11
  recessive bits**.
  ```
  test_node_fsm: test_node_fsm.c:95: test_recovery_takes_128x11_bits:
  Assertion `fsm.state == NODE_RECOVERING' failed.
  ```
* **Root cause:** `RECOVERING` went back to `BUS_OFF` on the *first* 10 ms
  tick that still read bus-off. 1408 bit times at 125 kbit/s are **11.264 ms
  on an idle bus**, and more when the other node is transmitting, so the
  check always came too early.
* **Fix:** stay in `RECOVERING` until BOFF clears, and give up only after
  500 ms ([node_fsm.c](firmware/stm32_engine_ecu/Core/Src/app/node_fsm.c)).
  A second test covers a node that never recovers (e.g. TX shorted): it
  must retry about every 1.5 s instead of busy-looping.
* **Timeline (simulated, `canmon faultsim bit0`):** with the ECU's TX wire
  out of the bus row, every attempt fails at SOF, TEC +8 each time, **bus-off after 32
  attempts = 5.6 ms**. The FSM then waits 1 s and the controller needs
  ≥ 11.264 ms of idle bus before it may send again.
* **Lesson:** a state machine that depends on time should not call the HAL
  directly. Once its inputs are plain values, these timing cases can be
  tested in milliseconds on a PC.

### 2. The monitor counted corrupted frames twice

* **Symptom:** with `--fault crc@5` the report showed **10 checksum
  errors *and* "10 frames lost"**, although every frame was on the bus.
* **How found:** reading the event log of the first simulated run:
  `COUNTER_JUMP 0x0C0 counter 2 -> 13 (10 frame(s) lost)` right after
  ten `CHECKSUM` events.
* **Root cause:** rejected frames did not update the expected counter, so
  the next valid frame looked like a jump of 11.
* **Fix:** count frames rejected since the last valid one and subtract
  them from the gap. A first version used modulo-16 arithmetic and turned
  "1 − 1 − 2" into **14 lost frames** when two *foreign* frames arrived
  under the BODY ID (the `wrongid` fault), so it is now `max(0, …)`.
* **Stays fixed:** `test_checksum_fault` (no `COUNTER_JUMP`) and
  `test_payload_under_wrong_id_is_caught_by_checksum` (exactly 2 lost).

### 3. A corrupted stream looks like a dead ECU

* **Observation:** during `fault crc` the dashboard raises
  **ENGINE_TIMEOUT** after 500 ms, although the ECU sends every 100 ms.
* **Why:** the dashboard drops frames that fail the checksum, so they
  don't reset its timeout. That is the safe behaviour (corrupted data must
  not count as fresh), but a single warning flag can't tell a dead node from
  a corrupted link.
* **How to tell them apart:** look at the bus from a third point.
  `candump -ta vcan0` (or `canmon monitor`) still shows `0x0C0` every
  100 ms → the sender is alive and the payload is wrong. No frames at all
  → the sender or its wiring is the problem. The dashboard also reports
  `E2E_ERROR` together with the timeout, which a silent node never causes.

  ![Simulated run with jitter, checksum and mute faults](docs/img/fault-timeline-simulated.png)

  *Simulated run analysed by canmon: the jitter fault spreads the period
  between 40 and 300 ms but stays under the 500 ms limit; during the crc
  fault (orange) frames keep arriving every 100 ms; only the mute fault
  crosses the limit and triggers TIMEOUT / RECOVERED. Full event log:
  [docs/results/canmon-report.txt](docs/results/canmon-report.txt).*
* **Stays covered:** `test_checksum_fault` and `test_mute_causes_timeout_then_recovery`.

### 4. Unplugged dashboard: no ACK, error-passive, but never bus-off

* **Scenario:** ECU running alone on the bus (ESP32 wires taken out of the bus row).
* **Analysis (ISO 11898-1 fault confinement):** every frame fails with an
  **ACK error** (`last-error=ack`), TEC +8 per attempt, error-warning at
  96, **error-passive at 128**, and then it **stops at 128**: an
  error-passive transmitter that only misses the ACK does not increment
  TEC, so a lone node never goes bus-off. In the firmware the mailboxes fill
  up, `tx_fail` counts the aborted stale frames and the FSM goes
  `RUNNING -> DEGRADED`.
* **Simulated result** (`canmon faultsim ack`, frame 0x0C0, 125 kbit/s):

  | attempt | time | TEC | state |
  |---|---|---|---|
  | 1 | 0.98 ms | 8 | error-active |
  | 12 | 11.8 ms | 96 | error-warning |
  | 16 | 15.7 ms | 128 | error-passive |
  | 200 | 208.6 ms | 128 | error-passive (no bus-off) |

  ![Simulated TEC for missing ACK and bit0 errors](docs/img/tec-simulated.png)

  The same model with a bit0 error (case 1) reaches bus-off after 32
  attempts. The difference comes from the ACK exception alone, which is
  why "unplugged node" and "broken TX path" look so different in `status`.
* **Stays covered:** `host/tests/test_faultconf.py`.
* **Hardware validation in progress:** compare the ECU's `status` output
  with this table ([lab step 3](docs/hardware-debugging.md#3-missing-ack-single-node-on-the-bus)).

### 5. Single-wire bus: is the rising edge fast enough?

* **Risk:** without transceivers or resistors the bus is pulled HIGH only by
  the chips' internal pull-ups (~40 kΩ each, ~20 kΩ in parallel). If the
  line rises too slowly, a recessive bit is still read as dominant at the
  sample point.
* **Calculation:** with an assumed 30 to 50 pF (breadboard row, four pins,
  analyser probe), τ = R·C ≈ 0.6 to 1.0 µs. The ESP32-S3 reads HIGH above
  0.75 × 3.3 V, reached after ≈ 1.4 τ = **0.8 to 1.5 µs**. The sample point
  is at 78.6 % of 8 µs ≈ **6.3 µs**, so about 4× margin at 125 kbit/s. The
  falling (dominant) edge is driven actively and is fast; resynchronisation
  uses that edge.
* **Design decision:** the transistors and capacitors in the kit are not
  used. A capacitor on the line would only slow the edge further, and the
  open-drain pins already do what a transistor driver would do.
* **Symptom if wrong:** `last-error=stuff/form`, REC rising on the ESP32.
  Fix: shorter wires, or 50 kbit/s on both nodes.
* **Hardware validation in progress:** measure the edge with the logic
  analyser at 24 MHz ([lab step 2](docs/hardware-debugging.md#2-bit-timing-on-the-pin)).

### 6. Matching the bit timing of two different controllers

* STM32: 42 MHz / 24 → 14 tq per bit, sample point **78.6 %**. ESP32-S3 TWAI
  `TWAI_TIMING_CONFIG_125KBITS()`: sample point **80 %**. The two are close
  enough for a short bus; a large mismatch shows up as form/stuff errors.
* **Reference waveform (generated):** `canmon wire 0C0 2C0B57732A051DF2`
  builds the exact bit stream with CRC-15 and stuffing: 6 stuff bits,
  **SOF to end of EOF = 114 bits = 912 µs**.

  ![Generated bit stream of an ENGINE_STATUS frame](docs/img/frame-0x0C0-bitstream.png)

* **Hardware validation in progress:** a PulseView capture of the same frame
  must show the same 912 µs and the stuff bits in the same positions.

## Results at a glance

| What | Value | Source |
|---|---|---|
| Firmware size (STM32F446RE) | 24.0 KB flash, 2.8 KB RAM | `make -C tools/ci`, arm-none-eabi-gcc 13.2 |
| ENGINE_STATUS period on `vcan0` | mean 100.0 ms, std 1.0 ms, min 99 / max 102 ms | CI `vcan-integration` job (simulator → SocketCAN → canmon, kernel timestamps) |
| Fault detection on `vcan0` | 10/10 corrupted frames rejected, timeout + recovery detected | same CI job, `candump` log → `canmon report` |
| Bus load, 3 messages | 1.8 % of 125 kbit/s | canmon, from stuffed frame lengths |
| ENGINE_STATUS on the wire | 114 bits / 912 µs, 6 stuff bits (worst case 135 bits) | `canmon wire` |
| Lone node (no ACK) | TEC stops at 128 after 16 attempts / 15.7 ms, no bus-off | `canmon faultsim ack` (model) |
| TX path broken (bit0) | bus-off after 32 attempts / 5.6 ms | `canmon faultsim bit0` (model) |
| Bus-off recovery minimum | 1408 bits = 11.264 ms | ISO 11898-1, 128 × 11 recessive bits |
| Tests | 54 Python tests (incl. the vcan0 one in CI) + 2 C test programs, ASan/UBSan | `pytest`, `make -C tests` |

Figures and text results are regenerated with `python host/scripts/make_figures.py`.

## Debugging toolbox

| Tool | Used for |
|---|---|
| `candump -ta -e vcan0` / `can0` | raw frames with timestamps; `-e` also shows error frames |
| `cansend vcan0 0C0#...` | inject a hand-crafted frame (e.g. wrong checksum) |
| `canbusload can0@125000 -r` | cross-check the bus load that canmon computes |
| Wireshark on `vcan0` / `can0` | raw frames and SocketCAN error frames, filter `can.id == 0x0c0` |
| `canmon monitor --events e.csv` | timestamped anomaly log for later analysis |
| PulseView + CAN decoder (USB logic analyser) | bit-level view, ACK slot, stuff bits, rising-edge timing (see [wiring](docs/wiring.md#logic-analyser)) |
| STM32 `status`, `log on` | TEC/REC, last error code, every frame in hex |

## What I learned

* **Make timing logic testable.** The bus-off bug only showed up once the
  state machine took time as an input. Testing it on the PC took
  milliseconds; finding it on the board would have meant waiting for a
  rare bus-off and reading logs.
* **Know the standard, not just the API.** The 128 × 11-bit recovery rule
  and the ACK-error exception explain behaviour that looks like a bug
  (a lone node stuck at TEC 128) but is correct.
* **One database, checked everywhere.** Packing in C, a DBC for tools and
  Python for the monitor drift apart quickly; a test that compares their
  bytes keeps them honest.
* **Observe the bus from a third point.** A receiver's warning flags alone
  can't tell a dead node from a corrupted link; an independent monitor can.
* **Reproduce faults on purpose.** Fault injection in both the firmware
  and the simulator turned every debugging case into a repeatable test.
