# Adding fdiv to a firmware project

## 1. Compile

Add the plugin to **your own** source files:

```
clang ... -g -fpass-plugin=/path/to/plugin/FdivPass.so -c app.c
```

`-g` gives you source lines. The plugin must be built with the headers of the same LLVM
major version as your `clang`.

Compile `runtime/fdiv_rt.c` **without** the plugin, or it would record itself. Leave
startup code out too.

| Option for `fdiv_rt.c` | Default | Meaning |
|---|---|---|
| `-DFDIV_CAPACITY=N` | 1024 | Records in the buffer, 16 bytes each |
| `-DFDIV_LO=` / `-DFDIV_HI=` | `0x40000000` / `0x5FFFFFFF` | Address window to record |
| `-DFDIV_CTL_SECTION=` / `-DFDIV_BUF_SECTION=` | `.noinit.fdiv_ctl` / `.noinit.fdiv_buf` | Where the data goes |

The plugin prints a warning for volatile accesses it cannot record, such as a volatile
`memcpy`.

## 2. Link

The host fills in the control block while the CPU is halted at reset, so startup code
must not clear it. Add to your linker script:

```
.fdiv_ctl (NOLOAD) : { . = ALIGN(4); KEEP(*(.noinit.fdiv_ctl)) } > RAM
.fdiv_buf (NOLOAD) : { . = ALIGN(4); KEEP(*(.noinit.fdiv_buf)) } > RAM
```

**CCM RAM (STM32F405/407/415/417/42x/43x).** The buffer fits well there, but the CCM clock
is a bit in `RCC->AHB1ENR`. It is on after reset. Code that writes `AHB1ENR = ...`
instead of `|=` turns it off and the recording is lost. If you cannot rule that out, put
the buffer in normal RAM. `fdiv sim` adds CCM to Renode when the ELF uses it.

## 3. Mark the end

```c
#include "fdiv.h"
...
fdiv_done();
```

Without it, recording ends when the buffer is full or `--time` / `--timeout` runs out.
The comparison still works.

If the buffer fills before the interesting part, use `--skip N` with the same N for
`fdiv board` and `fdiv sim`.

## Reading the result

| Message | Usual meaning |
|---|---|
| same register read returned a different value | The model of this register is wrong or incomplete |
| simulator never leaves this wait loop | A flag is missing from the model |
| simulator never raised this interrupt | Missing interrupt connection or condition |
| program wrote a different value | The cause is something not recorded: RAM, DMA, a library |
| program took a different path | Same, or a core register such as SysTick |

Loops over a data register (`DR`, `RDR`, `RXDR`, `FIFO`) count as transfers and are never
shortened. Other registers with that behaviour can be listed in the rules file:

```yaml
data_registers: [GPIOA.IDR]
```

## Without the plugin

`fdiv.h` has `FDIV_RD32(reg)` and `FDIV_WR32(reg, value)`, which work with GCC. Accesses you
do not wrap are not seen.
