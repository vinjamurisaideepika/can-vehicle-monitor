/* Prints frames packed by firmware/common/can_messages.h, one per line:
 *   <id hex> <8 bytes hex> <signal values...>
 * test_protocol.py compiles this and checks the DBC + Python agree. */
#include <stdio.h>
#include "can_messages.h"

static void dump(unsigned id, const uint8_t d[8])
{
    printf("%03X ", id);
    for (int i = 0; i < 8; i++) printf("%02X", d[i]);
}

int main(void)
{
    uint8_t d[8];
    for (int i = 0; i < 64; i++) {
        engine_status_t e = {
            .rpm = (uint16_t)(i * 997u % 8000u), .speed_kmh = (uint8_t)(i * 37 % 256),
            .coolant_c = (int16_t)(i * 7 % 255 - 40), .throttle_pct = (uint8_t)(i % 101),
            .gear = (uint8_t)(i % 7), .check_engine = (i & 1) != 0, .counter = (uint8_t)(i % 16) };
        engine_status_pack(&e, d);
        dump(CAN_ID_ENGINE_STATUS, d);
        printf(" %u %u %d %u %u %d %u\n", e.rpm, e.speed_kmh, e.coolant_c, e.throttle_pct,
               e.gear, e.check_engine, e.counter);

        body_status_t b = {
            .battery_mv = (uint16_t)(9000u + i * 150u), .fuel_pct = (uint8_t)(i * 3 % 101),
            .ignition_on = (i & 1) != 0, .door_open = (i & 2) != 0,
            .belt_fastened = (i & 4) != 0, .counter = (uint8_t)((i + 5) % 16) };
        body_status_pack(&b, d);
        dump(CAN_ID_BODY_STATUS, d);
        printf(" %u %u %d %d %d %u\n", b.battery_mv, b.fuel_pct, b.ignition_on, b.door_open,
               b.belt_fastened, b.counter);

        dash_status_t s = { .warnings = (uint8_t)(i * 29), .rx_ok = (uint8_t)(i * 13),
                            .rx_rejected = (uint8_t)i, .counter = (uint8_t)((i + 9) % 16) };
        dash_status_pack(&s, d);
        dump(CAN_ID_DASH_STATUS, d);
        printf(" %u %u %u %u\n", s.warnings, s.rx_ok, s.rx_rejected, s.counter);
    }
    return 0;
}
