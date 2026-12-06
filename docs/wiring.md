# Wiring: a CAN bus with only jumper wires

A real CAN bus uses transceiver chips (MCP2551, TJA1050, SN65HVD230) that
drive two differential wires, CANH and CANL. I don't have transceivers,
diodes or resistors. For a short bus on one breadboard the two CAN
controllers can still share **one wire**, because CAN only needs a
**wired-AND** bus, and that is how I built it.

Parts used: NUCLEO-F446RE, ESP32-S3 DevKit, breadboard, jumper wires,
USB logic analyser. Nothing else.

## Why it works

CAN has two bus levels:

* **recessive (1):** nobody drives the bus, a pull-up holds it HIGH
* **dominant (0):** at least one node pulls it LOW

Both firmwares set their CAN **TX pin to open-drain**
([`can_driver.c`](../firmware/stm32_engine_ecu/Core/Src/app/can_driver.c),
[`esp32s3_dashboard_node.ino`](../firmware/esp32s3_dashboard_node/esp32s3_dashboard_node.ino)).
An open-drain output can only pull LOW or let go; it can never drive HIGH.
So when one node sends 0 and the other 1, the line is LOW and nobody is
damaged: exactly the CAN rule "dominant wins". The **internal pull-up
resistors** of the TX and RX pins (about 40 kΩ each on both chips) hold the
line HIGH when everybody lets go. Every RX pin reads the same line, so each
node sees its own bits (needed for arbitration) and the other node's ACK.

```
                     one row of the breadboard = the BUS LINE
   ┌──────────────┬───────────────────────┬──────────────┬──────────────┐
   │              │                       │              │              │
  PA12           PA11                   GPIO4          GPIO5      logic analyser D0
  CAN1_TX        CAN1_RX                TWAI_TX        TWAI_RX
  (open-drain,   (pull-up)              (open-drain,   (pull-up)
   pull-up)                              pull-up)
  └──── NUCLEO-F446RE ────┘             └────── ESP32-S3 ──────┘

  GND (Nucleo) ──────────────── GND (ESP32-S3) ──────────── GND (analyser)   ← mandatory
```

> **Both boards are flashed before the bus wire goes in.** An old sketch or
> a CubeMX default that drives these pins push-pull would fight the other
> board. This firmware switches TX to open-drain at start-up.

## Pin map

| Signal | NUCLEO-F446RE | Where | ESP32-S3 |
|---|---|---|---|
| CAN TX → bus line | PA12 (CAN1_TX) | Morpho **CN10 pin 12** | GPIO4 |
| CAN RX ← bus line | PA11 (CAN1_RX) | Morpho **CN10 pin 14** | GPIO5 |
| GND | GND | CN6 / CN10 pin 9 | GND |

## Limits

* **Short and on one breadboard only.** This is not a vehicle bus: no
  differential signal, no termination, no noise immunity.
* **Slow rising edge.** The two internal pull-ups in parallel are about
  20 kΩ. With an estimated 30 to 50 pF (breadboard row, pins, analyser
  probe), τ = R·C ≈ 0.6 to 1.0 µs. The ESP32-S3 reads HIGH above
  0.75 × 3.3 V, reached after about 1.4 τ ≈ **0.8 to 1.5 µs**. The bit is
  sampled at 78.6 % (STM32) / 80 % (ESP32) of 8 µs ≈ **6.3 µs**, so there
  is roughly 4× margin at 125 kbit/s. (Calculation with assumed
  capacitance; the logic analyser shows the real value, see below.)
* The falling (dominant) edge is fast because the pin actively pulls LOW.
  Resynchronisation uses that edge, which is why the slow rise is tolerable.
* **Stuff/form errors** point to the rising edge: shorter wires, the analyser
  probe removed to rule out its load, or **50 kbit/s** on both nodes
  (STM32 prescaler 60; ESP32 `TWAI_TIMING_CONFIG_50KBITS()`).
* The transistors and capacitors in my kit are **not used** here. A
  capacitor on the bus line would slow the rising edge even more.

## Logic analyser

| Channel | Signal | PulseView decoder |
|---|---|---|
| D0 | Bus line | **CAN**, bit rate 125000 |
| GND | GND | |

Sample rate **≥ 2 MHz** for decoding, **24 MHz** to see edge timing.
In the decoded frame look for: the ID (0x0C0, 0x3C0, 0x2A0), DLC 8, the
8 data bytes, the CRC and the **ACK slot**. Because all pins share one
wire, the analyser cannot tell *which* node pulled a bit low; use the
CAN decoder's ACK annotation and compare frames with `canmon wire`.

**Measuring the rising edge without a scope:** at 24 MHz each sample is
41.7 ns. Zoom on a dominant → recessive transition: the time from the
expected bit edge (multiple of 8 µs after SOF) to the first HIGH sample is
how long the line needs to reach the analyser's logic threshold (about
1.5 V on common 8-channel analysers, lower than the ESP32's 2.5 V). That
is a coarse but real lower bound for the pull-up rise time.
