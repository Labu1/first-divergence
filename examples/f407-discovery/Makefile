CLANG ?= clang
OPT ?= -Os
PLUGIN ?= ../../plugin/FdivPass.so
ARCH = --target=arm-none-eabi -mcpu=cortex-m4 -mthumb -mfloat-abi=soft
CFLAGS = $(ARCH) $(OPT) -g -ffreestanding -Wall -Wextra -Wno-empty-body
BUILD ?= build

$(BUILD)/demo.elf: $(BUILD)/main.o $(BUILD)/startup.o $(BUILD)/fdiv_rt.o link.ld
	$(CLANG) $(ARCH) -nostdlib -fuse-ld=lld -Wl,-T,link.ld -o $@ $(filter %.o,$^)

# Only your own code gets the plugin.
$(BUILD)/main.o: main.c $(PLUGIN) | $(BUILD)
	$(CLANG) $(CFLAGS) -fpass-plugin=$(PLUGIN) -c -o $@ $<

$(BUILD)/startup.o: startup.c | $(BUILD)
	$(CLANG) $(CFLAGS) -c -o $@ $<

$(BUILD)/fdiv_rt.o: ../../runtime/fdiv_rt.c ../../runtime/fdiv.h ../../runtime/fdiv_core.h | $(BUILD)
	$(CLANG) $(ARCH) -O2 -g -ffreestanding -Wall -DFDIV_CAPACITY=4096 -c -o $@ $<

# Same program, recorder compiled in but never called. STOP_DELAY reproduces
# finding 1 in docs/findings.md without any of our instrumentation.
STOP_DELAY ?= 0
plain: | $(BUILD)
	$(CLANG) $(CFLAGS) -DSTOP_DELAY=$(STOP_DELAY) -DFDIV_CAPACITY=4096 -nostdlib \
	  -fuse-ld=lld -Wl,-T,link.ld -o $(BUILD)/plain.elf main.c startup.c ../../runtime/fdiv_rt.c

$(BUILD):
	mkdir -p $@
clean:
	rm -rf $(BUILD)
.PHONY: clean plain
