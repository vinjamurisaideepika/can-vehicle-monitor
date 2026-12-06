# STM32CubeMX configuration - Engine ECU node

For debugging in STM32CubeIDE I generate the project `firmware/stm32_engine_ecu/`
from the **NUCLEO-F446RE** board preset with default peripheral
initialisation, then change the settings below. Only my application code
(`Core/{Inc,Src}/app/`) is committed. The command-line build in `tools/ci/`
sets up the same clocks, pins and peripherals in `Src/main.c`.

## Clock Configuration
* HCLK = **84** MHz → APB1 = 42 MHz (the CAN clock), APB1 timers = 84 MHz.

## Pinout & Configuration

| Peripheral | Setting | Value |
|---|---|---|
| **CAN1** | Activated | yes |
| | Pins | **PA11 → CAN1_RX**, **PA12 → CAN1_TX** (moved from the default PB8/PB9) |
| | Prescaler (for Time Quantum) | **24** → tq = 571.4 ns |
| | Time Quanta in Bit Segment 1 | **10 Times** |
| | Time Quanta in Bit Segment 2 | **3 Times** |
| | ReSynchronization Jump Width | **2 Times** |
| | → resulting **Baud Rate** | **125000 bit/s** |
| | Operating Mode | **Normal** (**Loopback** for bring-up step 1, see [hardware-debugging.md](hardware-debugging.md)) |
| | Automatic Bus-Off Management | **Disable** (`node_fsm` handles recovery) |
| | Automatic Retransmission | **Enable** |
| | NVIC | **CAN1 TX**, **CAN1 RX0**, **CAN1 SCE** interrupts enabled |
| **TIM6** | Prescaler / Period | **8399** / **99** → 100 Hz; NVIC: TIM6 global interrupt |
| **USART2** | 115200 8N1 | NVIC: USART2 global interrupt |
| **NVIC** | EXTI line[15:10] | enabled (button B1) |

**Pins for the single-wire bus:** CubeMX makes PA12 push-pull. I leave that
in the `.ioc` and let `can_drv_init()` switch PA11/PA12 to open-drain with
internal pull-ups before CAN starts (see [wiring.md](wiring.md)).
`CAN_BUS_OPEN_DRAIN = 0` restores push-pull for a board with a real
transceiver.

Bit timing explained: 42 MHz / 24 = 1.75 MHz → one tq = 571 ns.
One bit = 1 (sync) + 10 + 3 = 14 tq = 8 µs → **125 kbit/s**, sampled at
11/14 = **78.6 %** of the bit (the ESP32 TWAI samples at 80 %).

## Hooking the application into the generated project
* Include path `${ProjDirPath}/../common` (= `firmware/common`) for the shared
  message database.
* Generated `main.c`: `#include "app/app.h"` in *USER CODE Includes*,
  `app_init();` in *USER CODE 2*, `app_loop();` in *USER CODE 3*. Everything
  else lives in `Core/{Inc,Src}/app/`, so regenerating never touches it.
