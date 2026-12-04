/**
 * Host unit tests for the Engine ECU state machine (node_fsm.c).
 * The FSM has no HAL dependency, so time is just a number we control.
 */
#include <assert.h>
#include <stdio.h>
#include "app/node_fsm.h"

static int passed;
#define CHECK(cond) do { assert(cond); passed++; } while (0)

static node_fsm_t fsm;
static node_inputs_t in;

/* Advance simulated time in 10 ms steps (the firmware's tick). */
static int run_for(uint32_t ms)
{
    int recover_calls = 0;
    for (uint32_t t = 0; t < ms; t += 10u) {
        in.now_ms += 10u;
        if (node_fsm_step(&fsm, &in) == NODE_ACT_START_RECOVERY) {
            recover_calls++;
        }
    }
    return recover_calls;
}

static void reset(uint32_t start_ms)
{
    in.now_ms = start_ms;
    in.bus_off = false;
    in.dash_alive = false;
    node_fsm_init(&fsm, start_ms);
}

static void test_startup_waits_for_dashboard(void)
{
    reset(0);
    run_for(10);
    CHECK(fsm.state == NODE_DEGRADED);
    CHECK(node_fsm_tx_allowed(&fsm)); /* keep sending so the dash can wake up */
    in.dash_alive = true;
    run_for(10);
    CHECK(fsm.state == NODE_RUNNING);
    in.dash_alive = false;
    run_for(10);
    CHECK(fsm.state == NODE_DEGRADED && fsm.prev == NODE_RUNNING);
}

static void test_bus_off_is_silent_for_one_second(void)
{
    reset(0);
    in.dash_alive = true;
    run_for(50);
    in.bus_off = true;
    run_for(10);
    CHECK(fsm.state == NODE_BUS_OFF);
    CHECK(!node_fsm_tx_allowed(&fsm));
    CHECK(run_for(NODE_BUSOFF_WAIT_MS - 20u) == 0); /* no recovery yet */
    CHECK(fsm.state == NODE_BUS_OFF);
    CHECK(run_for(20) == 1);
    CHECK(fsm.state == NODE_RECOVERING);
}

static void test_recovery_back_to_running(void)
{
    reset(0);
    in.dash_alive = true;
    in.bus_off = true;
    run_for(20);
    run_for(NODE_BUSOFF_WAIT_MS);
    CHECK(fsm.state == NODE_RECOVERING);
    in.bus_off = false;           /* controller rejoined the bus */
    run_for(300);
    CHECK(fsm.state == NODE_RUNNING);
}

/*
 * Realistic bus-off recovery: after the restart the bxCAN keeps BOFF set
 * until it has seen 128 x 11 recessive bits (>= 11.3 ms at 125 kbit/s,
 * longer on a busy bus). The FSM must wait for that, not treat the first
 * "still bus-off" sample as a failed recovery.
 */
static void test_recovery_takes_128x11_bits(void)
{
    static const uint32_t hw_recovery_ms[] = { 20u, 150u };
    for (unsigned i = 0; i < sizeof hw_recovery_ms / sizeof hw_recovery_ms[0]; i++) {
        reset(0);
        in.dash_alive = true;
        in.bus_off = true;
        run_for(20);
        CHECK(run_for(NODE_BUSOFF_WAIT_MS) == 1);
        CHECK(fsm.state == NODE_RECOVERING);
        CHECK(run_for(hw_recovery_ms[i]) == 0);  /* hardware still counting */
        CHECK(fsm.state == NODE_RECOVERING);
        in.bus_off = false;
        run_for(10);
        CHECK(fsm.state == NODE_RUNNING);
        CHECK(fsm.recovery_attempts == 1u);
    }
}

static void test_recovery_gives_up_and_retries(void)
{
    reset(0);
    in.bus_off = true;            /* e.g. TX shorted to the bus: never recovers */
    run_for(20);
    int calls = run_for(10000);
    CHECK(calls >= 5 && calls <= 8); /* one attempt every 1 s + timeout */
    CHECK(fsm.state == NODE_BUS_OFF || fsm.state == NODE_RECOVERING);
}

static void test_tick_wraparound(void)
{
    reset(0xFFFFFF00u);           /* HAL_GetTick() wraps after 49.7 days */
    in.bus_off = true;
    run_for(20);
    CHECK(fsm.state == NODE_BUS_OFF);
    run_for(NODE_BUSOFF_WAIT_MS); /* time crosses 0 here */
    CHECK(fsm.state == NODE_RECOVERING);
}

int main(void)
{
    test_startup_waits_for_dashboard();
    test_bus_off_is_silent_for_one_second();
    test_recovery_back_to_running();
    test_recovery_takes_128x11_bits();
    test_recovery_gives_up_and_retries();
    test_tick_wraparound();
    printf("node_fsm: all %d checks passed\n", passed);
    return 0;
}
