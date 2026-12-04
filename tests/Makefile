# Host unit tests for the firmware logic that has no HAL dependency.
# Runs on any PC:  make -C tests
CFLAGS := -std=c11 -Wall -Wextra -Werror -g -fsanitize=address,undefined \
          -I../firmware/common -I../firmware/stm32_engine_ecu/Core/Inc
APP := ../firmware/stm32_engine_ecu/Core/Src/app
TESTS := test_can_messages test_node_fsm

test: $(TESTS)
	@for t in $(TESTS); do ./$$t || exit 1; done

test_can_messages: test_can_messages.c ../firmware/common/can_messages.h
	$(CC) $(CFLAGS) $< -o $@

test_node_fsm: test_node_fsm.c $(APP)/node_fsm.c ../firmware/stm32_engine_ecu/Core/Inc/app/node_fsm.h
	$(CC) $(CFLAGS) test_node_fsm.c $(APP)/node_fsm.c -o $@

clean:
	rm -f $(TESTS)
.PHONY: test clean
