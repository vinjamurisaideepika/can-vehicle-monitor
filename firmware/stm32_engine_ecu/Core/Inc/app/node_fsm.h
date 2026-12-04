/**
 * @file    node_fsm.h
 * @brief   Engine ECU node state machine - pure C, no HAL.
 *
 * The state machine only sees three inputs (time, bus-off flag, "dashboard
 * alive") and returns an action. Keeping it free of HAL calls means it is
 * compiled and unit-tested on the host (tests/test_node_fsm.c), so
 * timing corner cases such as bus-off recovery are tested without a board.
 *
 *        +------+  CAN started   +---------+  no DASH_STATUS   +----------+
 *        | INIT | -------------> | RUNNING | ----------------> | DEGRADED |
 *        +------+                +---------+ <---------------- +----------+
 *                                     |       DASH_STATUS back       |
 *                     bus-off (TEC>255)|                              | bus-off
 *                                     v                              v
 *                               +---------+   wait 1 s   +------------+
 *                               | BUS_OFF | -----------> | RECOVERING |--> RUNNING
 *                               +---------+ <----------- +------------+    (or DEGRADED)
 *                                         still bus-off after
 *                                         NODE_RECOVERY_TIMEOUT_MS
 */
#ifndef APP_NODE_FSM_H
#define APP_NODE_FSM_H

#include <stdbool.h>
#include <stdint.h>

/** Time the node stays silent in BUS_OFF before it tries to rejoin. */
#define NODE_BUSOFF_WAIT_MS        1000u

/**
 * How long RECOVERING waits for the controller to leave bus-off.
 * ISO 11898-1: a bus-off node must see 128 x 11 recessive bits before it
 * may rejoin = 1408 bit times = 11.3 ms at 125 kbit/s on an idle bus, and
 * longer when other nodes are transmitting. 500 ms is a generous ceiling.
 */
#define NODE_RECOVERY_TIMEOUT_MS   500u

typedef enum {
    NODE_INIT = 0,
    NODE_RUNNING,
    NODE_DEGRADED,
    NODE_BUS_OFF,
    NODE_RECOVERING,
    NODE_STATE_COUNT
} node_state_t;

typedef enum {
    NODE_ACT_NONE = 0,
    NODE_ACT_START_RECOVERY /* caller must call can_drv_recover() */
} node_action_t;

typedef struct {
    uint32_t now_ms;
    bool     bus_off;    /* controller reports bus-off (ESR.BOFF)       */
    bool     dash_alive; /* DASH_STATUS received within its timeout     */
} node_inputs_t;

typedef struct {
    node_state_t state;
    node_state_t prev;            /* state before the last transition  */
    uint32_t     entered_ms;      /* time the current state was entered */
    uint32_t     recovery_attempts;
    bool         changed;         /* true for one step after a transition */
} node_fsm_t;

void          node_fsm_init(node_fsm_t *fsm, uint32_t now_ms);
node_action_t node_fsm_step(node_fsm_t *fsm, const node_inputs_t *in);
bool          node_fsm_tx_allowed(const node_fsm_t *fsm);
const char   *node_state_name(node_state_t s);

#endif /* APP_NODE_FSM_H */
