# Command-line firmware build for the Engine ECU (also used by GitHub Actions).
#
#   make deps     clone STM32F4 HAL + CMSIS into vendor/ (once)
#   make -j       build build/firmware.elf (+ .bin)
#   make flash    program the Nucleo through the on-board ST-LINK (OpenOCD)
#
# HAL_DIR / CMSIS_DEVICE_DIR / CMSIS_CORE_DIR point at existing copies instead
# of vendor/.
HAL_DIR          ?= vendor/stm32f4xx_hal_driver
CMSIS_DEVICE_DIR ?= vendor/cmsis_device_f4
CMSIS_CORE_DIR   ?= vendor/CMSIS_5/CMSIS/Core
APP_DIR          ?= ../../firmware/stm32_engine_ecu/Core
COMMON_DIR       ?= ../../firmware/common
HAL_MODULES      ?= hal hal_cortex hal_rcc hal_rcc_ex hal_gpio hal_dma hal_pwr hal_pwr_ex \
                    hal_flash hal_flash_ex hal_can hal_tim \
                    hal_tim_ex hal_uart hal_exti
BUILD := build
TARGET := $(BUILD)/firmware.elf

CC := arm-none-eabi-gcc
MCU := -mcpu=cortex-m4 -mthumb -mfpu=fpv4-sp-d16 -mfloat-abi=hard
CFLAGS := $(MCU) -std=c11 -Os -g -Wall -Wextra -Werror -ffunction-sections -fdata-sections \
          -DSTM32F446xx -DUSE_HAL_DRIVER \
          -IInc -I$(APP_DIR)/Inc -I$(COMMON_DIR) -I$(HAL_DIR)/Inc \
          -I$(CMSIS_DEVICE_DIR)/Include -I$(CMSIS_CORE_DIR)/Include
LDFLAGS := $(MCU) -TSTM32F446RETX_FLASH.ld -Wl,--gc-sections -Wl,-Map=$(BUILD)/firmware.map \
           --specs=nano.specs --specs=nosys.specs -Wl,--print-memory-usage

APP_SRCS := $(wildcard $(APP_DIR)/Src/app/*.c)
HAL_SRCS := $(foreach m,$(HAL_MODULES),$(HAL_DIR)/Src/stm32f4xx_$(m).c)
SRCS := $(wildcard Src/*.c) $(APP_SRCS) $(HAL_SRCS) \
        $(CMSIS_DEVICE_DIR)/Source/Templates/system_stm32f4xx.c
OBJS := $(patsubst %.c,$(BUILD)/%.o,$(notdir $(SRCS))) $(BUILD)/startup.o
vpath %.c $(sort $(dir $(SRCS)))

all: $(TARGET)

# HAL sources are third-party: don't fail the build on their warnings.
$(BUILD)/stm32f4xx_%.o $(BUILD)/system_stm32f4xx.o: CFLAGS := $(filter-out -Werror -Wextra,$(CFLAGS))

$(BUILD)/%.o: %.c | $(BUILD)
	$(CC) $(CFLAGS) -c $< -o $@

$(BUILD)/startup.o: $(CMSIS_DEVICE_DIR)/Source/Templates/gcc/startup_stm32f446xx.s | $(BUILD)
	$(CC) $(MCU) -c $< -o $@

$(TARGET): $(OBJS)
	$(CC) $(OBJS) $(LDFLAGS) -o $@
	arm-none-eabi-objcopy -O binary $@ $(BUILD)/firmware.bin
	arm-none-eabi-size $@

deps:
	mkdir -p vendor
	[ -d vendor/stm32f4xx_hal_driver ] || git clone --depth 1 https://github.com/STMicroelectronics/stm32f4xx_hal_driver.git vendor/stm32f4xx_hal_driver
	[ -d vendor/cmsis_device_f4 ] || git clone --depth 1 https://github.com/STMicroelectronics/cmsis_device_f4.git vendor/cmsis_device_f4
	[ -d vendor/CMSIS_5 ] || ( git clone --depth 1 --filter=blob:none --sparse https://github.com/ARM-software/CMSIS_5.git vendor/CMSIS_5 && \
	  git -C vendor/CMSIS_5 sparse-checkout set CMSIS/Core/Include )

flash: $(TARGET)
	openocd -f board/st_nucleo_f4.cfg -c "program $(TARGET) verify reset exit"

$(BUILD):
	mkdir -p $@

clean:
	rm -rf $(BUILD)
.PHONY: all clean deps flash
