/**
 * @file    node_fsm.c
 * @brief   Engine ECU node state machine (see node_fsm.h for the diagram).
 */
#include "app/node_fsm.h"

static void enter(node_fsm_t *fsm, node_state_t next, uint32_t now_ms)
{
    if (next == fsm->state) {
        return;
    }
    fsm->prev       = fsm->state;
    fsm->state      = next;
    fsm->entered_ms = now_ms;
    fsm->changed    = true;
}

void node_fsm_init(node_fsm_t *fsm, uint32_t now_ms)
{
    fsm->state             = NODE_INIT;
    fsm->prev              = NODE_INIT;
    fsm->entered_ms        = now_ms;
    fsm->recovery_attempts = 0;
    fsm->changed           = false;
}

node_action_t node_fsm_step(node_fsm_t *fsm, const node_inputs_t *in)
{
    /* Unsigned subtraction: correct across the 49-day HAL_GetTick() wrap. */
    uint32_t in_state_ms = in->now_ms - fsm->entered_ms;
    node_action_t act = NODE_ACT_NONE;
    fsm->changed = false;

    switch (fsm->state) {
    case NODE_INIT:
        enter(fsm, NODE_DEGRADED, in->now_ms); /* until we hear the dashboard */
        break;

    case NODE_RUNNING:
        if (in->bus_off) {
            enter(fsm, NODE_BUS_OFF, in->now_ms);
        } else if (!in->dash_alive) {
            enter(fsm, NODE_DEGRADED, in->now_ms);
        }
        break;

    case NODE_DEGRADED:
        if (in->bus_off) {
            enter(fsm, NODE_BUS_OFF, in->now_ms);
        } else if (in->dash_alive) {
            enter(fsm, NODE_RUNNING, in->now_ms);
        }
        break;

    case NODE_BUS_OFF:
        /* Stay quiet for a while before trying to rejoin the bus. */
        if (in_state_ms >= NODE_BUSOFF_WAIT_MS) {
            fsm->recovery_attempts++;
            act = NODE_ACT_START_RECOVERY;
            enter(fsm, NODE_RECOVERING, in->now_ms);
        }
        break;

    case NODE_RECOVERING:
        /* The controller stays bus-off until it has seen 128 x 11
         * recessive bits, so "still bus-off" right after the restart is
         * expected and NOT a failure. Only give up after a timeout.
         * (v1.0.0 jumped straight back to BUS_OFF here - see README,
         * debugging case study #1.) */
        if (!in->bus_off) {
            enter(fsm, in->dash_alive ? NODE_RUNNING : NODE_DEGRADED, in->now_ms);
        } else if (in_state_ms >= NODE_RECOVERY_TIMEOUT_MS) {
            enter(fsm, NODE_BUS_OFF, in->now_ms);
        }
        break;

    default:
        enter(fsm, NODE_INIT, in->now_ms);
        break;
    }
    return act;
}

bool node_fsm_tx_allowed(const node_fsm_t *fsm)
{
    return fsm->state == NODE_RUNNING || fsm->state == NODE_DEGRADED;
}

const char *node_state_name(node_state_t s)
{
    static const char *const names[NODE_STATE_COUNT] = {
        "INIT", "RUNNING", "DEGRADED", "BUS_OFF", "RECOVERING"
    };
    return (s < NODE_STATE_COUNT) ? names[s] : "?";
}
