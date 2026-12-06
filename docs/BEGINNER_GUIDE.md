# Beginner guide: CAN Bus Vehicle Monitor

This guide explains the project in plain words. Every technical word is
explained the first time it appears. After reading it you should be able to
wire it, find your way around the code, debug it step by step with the parts
you own, and explain it to an interviewer.

The README and `docs/hardware-debugging.md` are the detailed technical
versions. Read this first.

---

## 1. The project in one minute

**CAN** (Controller Area Network) is the network inside every car. The
engine computer, the dashboard, the ABS and so on all share the same pair of
wires and send short messages to each other.

This project builds a **mini car network with two "computers"**:

| Node | Board | Role |
|---|---|---|
| **Engine ECU** (ECU = electronic control unit) | NUCLEO-F446RE (STM32) | Pretends to be a car: calculates speed, rpm, fuel, gear... and sends it on the bus. |
| **Dashboard** | ESP32-S3 | Receives the data, checks it, shows it as text, raises warnings (overspeed, low fuel, data missing...) and replies with its own status. |
| **canmon** | Your Mac (Python) | A tool that decodes, checks and reports CAN traffic, and can simulate the whole network without any hardware. |

**What makes it stand out:** it is not just "send a message, receive a
message". Every message is **protected** (checksum + counter), the dashboard
**notices** when data is wrong, missing or frozen, and the ECU handles the
worst case (**bus-off**, see below) and **recovers** by itself. Each of
these faults can be triggered on purpose.

**Two-sentence interview answer:**
> "I built a two-node CAN network, an STM32 engine ECU and an ESP32
> dashboard, with protected messages, timeout supervision and bus-off
> recovery, plus a Python monitor that decodes the traffic with a DBC file.
> Every fault can be injected and is covered by tests, so I can show how the
> system detects and recovers from it."

---

## 2. Words you will meet (the mini dictionary)

| Word | Plain meaning |
|---|---|
| **CAN frame / message** | One short message: an **ID** (what it is about) + up to **8 data bytes**. |
| **ID** | A number naming the message, e.g. `0x0C0` = engine data. It is also its priority: **lower ID wins**. |
| **Arbitration** | When two nodes start talking at the same moment, the one with the lower ID continues, the other one stops and retries. Nobody's message is destroyed. |
| **Dominant / recessive** | The two bus levels. Dominant (0) = someone pulls the line LOW. Recessive (1) = nobody pulls, line rests HIGH. **Dominant always wins.** |
| **ACK** | After every frame, any receiver pulls the line LOW for one bit: "I got it". No ACK = nobody heard you. |
| **bit rate** | Speed. Here **125 kbit/s** = one bit every 8 µs. |
| **Transceiver** | A chip that turns the controller's 3.3 V signal into the two-wire car bus (CANH/CANL). **We don't have one** (see wiring). |
| **bxCAN / TWAI** | The CAN controller built into the STM32 / ESP32. TWAI is Espressif's name for CAN. |
| **TEC / REC** | Transmit/Receive Error Counters. Each node counts its own errors. |
| **Error-active / error-passive / bus-off** | The "health levels" of a node based on TEC/REC. Bus-off (TEC > 255) means "you made too many errors, you're off the bus". |
| **Checksum** | A number computed from the data. If one byte is corrupted, the checksum no longer matches. |
| **Rolling counter** | A number 0..15 that goes up by one in every frame. A jump = lost frames; no change = frozen sender. |
| **E2E protection** | "End-to-end": checksum + counter together, as in real cars (AUTOSAR). |
| **DBC file** | A text file that describes every message and signal (like a dictionary). Tools such as SavvyCAN or canmon read it. |
| **State machine** | Code that is always in one named state (RUNNING, DEGRADED, BUS_OFF...) and changes state only on clear rules. |
| **Logic analyser** | A USB gadget that records HIGH/LOW on up to 8 wires and shows the picture on the Mac (software: **PulseView**). It can decode CAN frames for you. |

---

## 3. What you need (only what you own)

NUCLEO-F446RE, ESP32-S3 board, breadboard, jumper wires, USB logic analyser
(PulseView), MacBook Air M4 + USB hub, **one** mini-B cable/adapter, the
ESP32's own USB cable.

Not needed: CAN transceivers, resistors, diodes, oscilloscope. The
transistors and capacitors from your kit are **not used** here (a capacitor
on the bus would even make it worse, see section 4).

---

## 4. Wiring, step by step

### Why one wire is enough here

A real car bus uses transceiver chips and two twisted wires. We have none.
But CAN only needs one rule on the wire: **"if anyone pulls LOW, the line is
LOW"** (called *wired-AND*).

We get that rule like this:
- Both boards set their CAN **TX** pin to **open-drain**. An open-drain pin
  can only *pull LOW* or *let go*. It can never push HIGH. So two boards can
  never fight (one pushing HIGH, one pulling LOW would be a short circuit).
- The chips' **internal pull-ups** hold the line HIGH when nobody pulls.
- Both **RX** pins sit on the same line, so each board hears everything,
  including its own bits and the other board's ACK.

This is fine for a short line on one breadboard. It is **not** a real car
bus (no noise immunity), and the README says so.

### The connections

> **Safety rules**
> 1. **Flash both boards before you connect the bus line.** An old program
>    that drives these pins normally (push-pull) could fight the other board.
> 2. Unplug USB while you move wires.
> 3. **GND to GND** between Nucleo, ESP32 and analyser.
> 4. Never connect 5 V or 3V3 to the bus line.

Pick one empty row of the breadboard. That row **is** the CAN bus.

| Wire | From | To |
|---|---|---|
| 1 | Nucleo **PA12** (CAN TX) = long right header **CN10 pin 12** | bus row |
| 2 | Nucleo **PA11** (CAN RX) = **CN10 pin 14** | bus row |
| 3 | ESP32 **GPIO4** (TWAI TX) | bus row |
| 4 | ESP32 **GPIO5** (TWAI RX) | bus row |
| 5 | Nucleo **GND** | ESP32 **GND** |
| 6 | Logic analyser **D0** | bus row |
| 7 | Logic analyser **D1** | Nucleo **PA2** = **CN10 pin 35** (the Nucleo's text output, explained in section 5) |
| 8 | Logic analyser **GND** | GND |

```
         one breadboard row = the bus line
 ────┬──────────┬──────────┬──────────┬──────────┬────
     PA12       PA11       GPIO4      GPIO5      analyser D0
     └─ Nucleo ─┘          └── ESP32 ──┘
 GND (Nucleo) ─────── GND (ESP32) ─────── GND (analyser)
```

**Why it is slow to go HIGH:** the pull-ups are weak (about 20 kΩ together),
so the line rises slowly when everyone lets go. The calculation in
`docs/wiring.md` says it still rises in time at 125 kbit/s, and the logic
analyser lets you check that. If you see errors, use shorter wires or drop
both boards to 50 kbit/s.

---

## 5. The one-cable problem (and how to work with it)

**The situation:** the Nucleo's ST-LINK and your logic analyser both use a
mini-B USB socket, and you have one mini-B cable/adapter.

**The idea:** let the **ESP32 power the Nucleo**. The ESP32 keeps its own USB
cable in all the time, and its **5V** pin carries that USB 5 V. The Nucleo
has an input for external 5 V called **E5V** and a jumper (JP5) that
chooses the power source.

### One-time setup
1. Unplug everything.
2. Nucleo jumper **JP5** (labelled PWR): move it from **U5V** (pins 1-2) to
   **E5V** (pins 2-3).
3. Wire **ESP32 5V → Nucleo E5V** (left long header **CN7 pin 6**).
4. Wire **ESP32 GND → Nucleo GND** (CN7 pin 8, or any GND).

> ⚠ Only the 5V pin goes to E5V, never to a 3V3 or signal pin.
> ⚠ ST's manual (UM1724) allows 4.75 V to 5.25 V on E5V. You have no
> multimeter, so watch for symptoms: if the Nucleo resets by itself or its
> LEDs flicker, stop using this method.
> ⚠ Some cheap ESP32-S3 boards only pass 5 V to the 5V pin after a small pad
> marked "IN-OUT" is soldered closed. If the Nucleo's red power LED stays
> off, that is the likely reason. Use the fallback at the end of this section.

### Daily routine
**Power up:** ESP32 USB into the hub first (both boards come on), *then* the
mini-B cable into the Nucleo if you need it.

**Phase A: cable in the Nucleo** – flash, open the console (115200 baud),
type commands (`status`, `log on`, `fault crc`, `mute on`, `drive accel`).

**Phase B: cable in the analyser** – unplug the mini-B from the Nucleo. The
Nucleo keeps running on ESP32 power. Plug the cable into the analyser and
record with PulseView. You lose nothing important:

| You want to see... | How, without the Nucleo cable |
|---|---|
| the frames on the bus | PulseView CAN decoder on **D0**, 125000 bit/s |
| what the Nucleo prints | PulseView **UART decoder on D1** (PA2), 115200 baud |
| what the dashboard sees | the ESP32's own Serial Monitor (always available): speed, rpm, warnings, TEC/REC |
| change the drive mode | blue **B1** button on the Nucleo (idle → accel → cruise → brake) |
| "dashboard disappears" test | pull the ESP32's **GPIO4** wire out of the bus row (do **not** unplug the ESP32, it powers the Nucleo now) |

**Check it yourself:** I could not test on your board whether pulling the
ST-LINK cable restarts the Nucleo. Watch the PulseView UART decode on D1
while you pull the cable: if the welcome banner appears, it restarted, and
settings typed in Phase A are gone. Then use the button and the ESP32 side
for experiments in Phase B.

**Clock note:** our CubeMX setup uses the STM32's internal clock (HSI). Keep
it that way. The other option, the 8 MHz clock from the ST-LINK chip, may be
missing when the ST-LINK has no USB, and the board would not start. If it
ever does not start on E5V, press the black RESET button once.

**Back to normal:** unplug everything, remove the E5V wire, move JP5 back to U5V.

**Fallback (if the ESP32 can't power the Nucleo):** almost all debugging
works in Phase A alone: `status` (TEC, REC, last error type), `log on`,
the ESP32's Serial Monitor, and `canmon serial` on the Mac. You only lose
the waveform pictures.

### What the logic analyser is for in this project
| Question | What you look at |
|---|---|
| Is anything sent at all? | D0 toggles. Idle bus = steady HIGH. |
| Is the frame correct? | CAN decoder: ID (`0C0`, `3C0`, `2A0`), DLC 8, 8 data bytes, CRC. |
| Does the other node answer? | The **ACK** bit after the CRC. Missing ACK = nobody received it. |
| Are the bit timings right? | Each bit should be 8 µs wide (125 kbit/s). |
| Is the single-wire bus fast enough? | Zoom on a LOW→HIGH edge at 24 MHz: how many samples until it reads HIGH. |
| Do our bits match the theory? | `canmon wire 0C0 <data bytes>` prints the exact bit pattern, including **stuff bits** (after 5 equal bits CAN inserts one opposite bit). Compare with the capture. |

Set the sample rate to **at least 2 MHz** for decoding and **24 MHz** to
look at edges.

---

## 6. The folders, and what lives where

```
can-vehicle-monitor/
├── firmware/
│   ├── common/can_messages.h          THE message dictionary in C (IDs, byte layout, checksum, counter)
│   ├── stm32_engine_ecu/Core/.../app/ the Engine ECU code (our files only)
│   └── esp32s3_dashboard_node/        the Dashboard sketch (+ an identical copy of can_messages.h)
├── host/
│   ├── canmon/                        the Python monitor/simulator package
│   ├── tests/                         Python tests (pytest)
│   └── scripts/make_figures.py        makes the plots in docs/img
├── tests/                             C unit tests of the firmware logic (run on the Mac)
├── tools/ci/                          command-line STM32 build for GitHub Actions
├── docs/
│   ├── vehicle.dbc                    the same message dictionary as a DBC file
│   ├── wiring.md, cubemx-config.md    technical wiring and CubeMX settings
│   ├── hardware-debugging.md          the technical step-by-step lab
│   ├── results/, img/                 saved simulation outputs and figures
│   └── BEGINNER_GUIDE.md              this file
└── .github/workflows/build.yml        automatic checks on every push
```

**One dictionary, three copies, kept equal by tests:** the message layout
exists in C (`can_messages.h`), as a DBC file and in Python (`protocol.py`).
A test packs messages with the C code and checks the DBC and Python decode
exactly the same bytes, so the three can never drift apart unnoticed.

---

## 7. The code, file by file, in plain words

### `firmware/common/can_messages.h` – the dictionary

Three messages:

| ID | Name | From → to | How often | Contains |
|---|---|---|---|---|
| `0x0C0` | ENGINE_STATUS | ECU → all | every 100 ms | rpm, speed, coolant temp, throttle, gear, check-engine |
| `0x2A0` | DASH_STATUS | Dashboard → ECU | every 200 ms | warning flags, how many frames it received OK / rejected |
| `0x3C0` | BODY_STATUS | ECU → all | every 500 ms | battery, fuel, ignition, door, seat belt |

Engine data has the **lowest ID**, so it wins arbitration: the most
important data goes first.

Every message ends the same way:
- **byte 6:** the rolling counter (0..15),
- **byte 7:** the checksum = all data bytes **plus the ID** added up, then
  inverted. Including the ID means a message that lands under the wrong ID is
  also caught.

Functions: `engine_status_pack()` turns readable values (rpm = 2500) into 8
bytes; `engine_status_unpack()` does the reverse. `can_checksum_ok()` and
`can_counter_ok()` are the two checks.

### `stm32_engine_ecu/.../app.c` – the ECU boss
- A timer ticks every **10 ms**. The ISR only adds 1 to a counter.
- `app_loop()` turns ticks into jobs: every 100 ms → step the car simulation
  and send ENGINE_STATUS; every 500 ms → send BODY_STATUS; every tick → run
  the state machine and the LED.
- Received frames are processed in `handle_frame()`: if it's the dashboard's
  status, note the time ("dashboard is alive") and print new warnings.
- `handle_command()` runs what you type (`drive accel`, `fuel 5`,
  `mute on`, `fault crc` ...).

### `vehicle_sim.c` – the pretend car
Speed and rpm go up in `accel`, stay in `cruise`, go down in `brake`. Gear is
chosen from speed. Fuel slowly goes down. A little random noise makes it look
real. Called every 100 ms.

### `can_driver.c` – talking to the CAN hardware
- `can_drv_init()`: switches TX to open-drain (for our one-wire bus), sets
  the filter to "accept every ID", starts the controller, enables interrupts.
- `can_drv_send()`: puts a frame into one of 3 hardware "mailboxes". If all 3
  are full (usually because nobody ACKs), it throws the old frames away:
  stale car data is worthless.
- The RX interrupt copies each received frame into a 16-slot queue. The main
  loop reads from the queue with `can_drv_receive()`. Interrupt short, work in
  the loop.
- The error interrupt remembers the **type** of the last error: stuff, form,
  ack, bit, crc. `status` prints it, together with TEC and REC.
- `can_drv_recover()`: restarts the controller after bus-off.

### `node_fsm.c` – the ECU's health state machine (pure logic)
```
 INIT → DEGRADED ⇄ RUNNING
          │           │
          └─→ BUS_OFF ←┘    (too many errors)
                 │  ↑
        wait 1 s │  │ still bus-off after 500 ms
                 ↓  │
             RECOVERING → RUNNING or DEGRADED
```
- **DEGRADED** = "I'm sending, but I don't hear the dashboard".
- **RUNNING** = all good. LED blinks slowly (1 Hz). DEGRADED: fast (5 Hz).
  BUS_OFF: LED on solid.
- **The bug that was found here** (README case 1): after a bus-off the
  controller needs to see 128 × 11 quiet bits (about 11 ms) before it may
  rejoin. The first version checked after 10 ms, saw "still bus-off" and
  gave up every time. The fix waits up to 500 ms. A unit test proves it.
- It's "pure logic" (no hardware calls), so it's tested on the Mac.

### `uart_console.c` + `ring_buffer.c`
The text console: received characters go into a ring buffer (a small
circular queue) from the interrupt; the main loop builds lines from it.

### `esp32s3_dashboard_node.ino` – the dashboard
- `canStart()`: starts TWAI at 125 kbit/s on GPIO4/5, TX open-drain.
- `handleFrame()` → `e2eCheck()`: checks the checksum and the counter. Bad
  frames are **rejected and counted**; good ones update the dashboard.
- `timedOut()`: no ENGINE_STATUS for 5 periods (500 ms) = ENGINE_TIMEOUT.
- `computeWarnings()`: overheat > 105 °C, overspeed > 130 km/h, fuel < 10 %,
  battery < 11.8 V, timeouts, E2E errors.
- `sendDashStatus()`: every 200 ms tells the ECU its warnings and counts.
- `handleAlerts()`: prints error-passive / bus-off events and recovers.
- `printCluster()`: one text line per second like a dashboard. Type `l` +
  Enter in its Serial Monitor to print every frame instead.
- RGB LED: green OK, yellow warning, red timeout or bus problem.

### `host/canmon/` – the Mac tool (Python)
| File | Does |
|---|---|
| `protocol.py`, `database.py` | the message dictionary in Python, and reading the DBC file |
| `monitor.py` | checks a stream of frames: checksum, counter, timing, timeouts, bus load |
| `simulator.py` | simulates both nodes, with faults you choose (`crc`, `mute`, `counter`, ...) |
| `serial_bridge.py` | reads the boards' `RX 0x0C0 [8] ...` text lines, so you can monitor real hardware **without** a CAN adapter |
| `wire.py` | builds the exact bit pattern of a frame (with stuff bits and CRC) to compare with the analyser |
| `errorframes.py`, `faultconf.py` | explain error frames, and model how TEC grows until bus-off |
| `cli.py` | the `canmon` commands |

---

## 8. Debugging, step by step

Go from simple to complex.

### Step 0: is each board alive?
| Check | Good | If not |
|---|---|---|
| Nucleo red power LED | on | power: cable, or JP5/E5V (section 5) |
| Nucleo green LED | blinking | program not running: flash again |
| ECU console after RESET | welcome banner + help | wrong port / baud (115200) |
| ESP32 Serial Monitor | `TWAI started: 125 kbit/s, TX=GPIO4 RX=GPIO5` | sketch not uploaded |

### Step 1: each board alone
Test the STM32 in **loopback mode** first (CubeMX: CAN1 Operating Mode =
Loopback). It receives its own frames, so you know the CAN setup works
before the second board is involved. (Details: `hardware-debugging.md`
section 1.)

### Step 2: both boards, read the symptoms
| What you see | Meaning | What to check |
|---|---|---|
| ECU `status`: last error **ack**, TEC climbing, LED fast | the ECU sends but nobody ACKs | ESP32 running? ESP32 GPIO4/5 in the bus row? common GND? same bit rate? |
| Dashboard: `-- no engine data --` | ESP32 hears nothing | ECU muted (`mute off`)? PA11/PA12 in the bus row? |
| **stuff** or **form** errors | bits get misread: timing or signal quality | shorter wires, remove the analyser probe for a test, try 50 kbit/s on both |
| **bit-dominant / bit-recessive** errors | a node reads back a different bit than it sent | a TX pin is not open-drain (old firmware?) or wiring |
| Dashboard: `E2E_ERROR` | frames arrive but checksum/counter is wrong | expected after `fault crc` / `fault counter`; otherwise a layout mismatch between the two copies of `can_messages.h` |
| Dashboard: `ENGINE_TIMEOUT` | ENGINE_STATUS missing for 500 ms | expected after `mute on`; otherwise the ECU stopped (bus-off? LED solid?) |
| ECU LED solid on | BUS_OFF | it retries by itself after 1 s; `status` shows recovery attempts |

### Step 3: look at the wire (logic analyser)
1. Phase B of the one-cable routine (section 5).
2. PulseView: driver **fx2lafw** (the common 8-channel 24 MHz analysers),
   sample rate 2 MHz (decoding) or 24 MHz (edges), record 1 s.
3. Add a **CAN** decoder on D0 at 125000 bit/s, and a **UART** decoder on D1
   at 115200 for the Nucleo's text.
4. Look for: ID `0C0` every 100 ms, `3C0` every 500 ms, `2A0` every 200 ms,
   and an **ACK** at the end of each frame.
5. Compare one frame with `canmon wire` on the Mac.

On a Mac with Apple Silicon: install PulseView from sigrok.org; the first
time, allow it under **System Settings → Privacy & Security**.

### Step 4: let the Mac check the traffic
In the ESP32 Serial Monitor, tick "Show timestamp", type `l` + Enter, let it
run, then copy the text into a file `esp32.log`. On the Mac:
```bash
pip install -e "host[dev]"
canmon serial --file esp32.log      # decodes and checks every frame
```

### Step 5: everything without hardware (simulation, works on the Mac)
```bash
canmon sim --offline run.log --duration 20 --fault crc@5 --fault mute@10+2
canmon report run.log -v           # shows exactly when and what went wrong
make -C tests                      # C unit tests (state machine, messages)
cd host && python -m pytest -q     # Python tests (the vcan test needs Linux, it is skipped on a Mac)
```
`vcan` (virtual CAN) only exists on Linux, which is why the Mac uses the
`--offline` mode.

---

## 9. Experiments you can do (and which cable phase)

| Experiment | Do | Expect | Phase |
|---|---|---|---|
| Normal traffic | nothing | dashboard prints speed/rpm, ECU LED 1 Hz | either |
| Overspeed | `drive accel` or press B1 until accel | above 130 km/h: `OVERSPEED` on the dashboard | A, or B with B1 |
| Low fuel | `fuel 5` | `LOW_FUEL` | A |
| Corrupted data | `fault crc` | 10 frames rejected, `E2E_ERROR` | A, capture in B if no restart |
| Frozen sender | `fault counter` | counter errors on the dashboard | A |
| ECU goes silent | `mute on` | `ENGINE_TIMEOUT`, red LED on ESP32 | A |
| Dashboard disappears | pull ESP32 GPIO4 out of the bus row | ECU: no ACK, TEC rises, error-passive, DEGRADED | either |
| Bus-off | pull the Nucleo's **PA12 (TX)** wire out of the bus row | the ECU sends a 0 but reads back a 1, so every attempt fails; the simulation predicts bus-off after 32 attempts, then LED solid, then recovery once you put the wire back | either |

---

## 10. What is real, what is simulated (be honest in interviews)

| Result | Status |
|---|---|
| C and Python unit tests, contract test C ⇄ DBC ⇄ Python | real, run in GitHub CI |
| SocketCAN `vcan0` integration | real, Linux CI runner |
| Fault scenarios, TEC timeline, bus-off timing | **simulation / CAN-standard model** |
| Rise-time margin of the single-wire bus | **calculated** with assumed capacitance |
| Analyser captures, real TEC values from the boards | **still to do on your bench.** Add them once you have them, never invent them |

---

## 11. Likely interview questions, with simple answers

- **How can CAN work without transceivers?** CAN needs a wired-AND bus.
  Open-drain TX pins plus pull-ups give exactly that on a short line. A real
  vehicle needs transceivers for differential signalling and noise immunity.
- **What happens if two nodes send at the same time?** Arbitration: they
  compare IDs bit by bit; the one that sends a 1 but reads a 0 stops. The
  lower ID wins without being damaged.
- **What is bus-off and how do you recover?** After too many transmit errors
  (TEC > 255) the node must stop sending. My state machine waits 1 s,
  restarts the controller, and gives it time to see 128 × 11 idle bits.
- **Why a checksum if CAN already has a CRC?** The CRC protects the wire.
  The E2E checksum and counter protect the whole path, from software to
  software: a frozen sender or a wrong layout would still pass the CRC.
- **How do you know the three copies of the message layout agree?** A test
  packs frames with the C header and decodes them with the DBC and with
  Python; CI fails on any difference.
- **How do you debug without a CAN adapter?** Logic analyser with a CAN
  decoder, the boards' own error counters, and `canmon serial` reading the
  boards' frame log.
