/* first-divergence: on-target access recorder.  SPDX-License-Identifier: MIT
 * Must be compiled WITHOUT the plugin, otherwise it would record itself. */
#include "fdiv.h"
#include "fdiv_core.h"

#ifndef FDIV_CAPACITY
#define FDIV_CAPACITY 1024 /* records; 16 bytes each */
#endif
/* Neither section may be cleared by startup code: the host arms the control
 * block before the first instruction runs. */
#ifndef FDIV_CTL_SECTION
#define FDIV_CTL_SECTION ".noinit.fdiv_ctl"
#endif
#ifndef FDIV_BUF_SECTION
#define FDIV_BUF_SECTION ".noinit.fdiv_buf"
#endif
/* Default window: APB/AHB peripherals. Core registers (0xE000xxxx) are left
 * out because the debugger itself changes some of them. */
#ifndef FDIV_LO
#define FDIV_LO 0x40000000u
#endif
#ifndef FDIV_HI
#define FDIV_HI 0x5FFFFFFFu
#endif

__attribute__((used, section(FDIV_CTL_SECTION))) volatile fdiv_ctl_t __fdiv_ctl;
__attribute__((used, aligned(4), section(FDIV_BUF_SECTION)))
fdiv_record_t __fdiv_buf[FDIV_CAPACITY];

static __attribute__((noinline)) void record(uint32_t addr, uint32_t value,
                                             uint32_t info, uint32_t pc) {
  uint32_t primask, ipsr;
  if (addr - FDIV_LO > FDIV_HI - FDIV_LO)
    return;
  __asm__ volatile("mrs %0, ipsr" : "=r"(ipsr));
  /* Interrupt handlers use the same log, so entries must not interleave. */
  __asm__ volatile("mrs %0, primask\n\tcpsid i" : "=r"(primask) : : "memory");
  if (__fdiv_ctl.magic == FDIV_MAGIC && !__fdiv_ctl.done) {
    __fdiv_ctl.busy = 1;
    __asm__ volatile("" : : : "memory");
    fdiv_step(&__fdiv_ctl, __fdiv_buf, addr, value, pc,
              info | ((ipsr & 0x1FFu) << 3));
    __asm__ volatile("" : : : "memory");
    __fdiv_ctl.busy = 0;
  }
  __asm__ volatile("msr primask, %0" : : "r"(primask) : "memory");
}

__attribute__((noinline)) void __fdiv_read(uint32_t addr, uint32_t value,
                                           uint32_t log2size) {
  record(addr, value, log2size << 1, (uint32_t)__builtin_return_address(0));
}

__attribute__((noinline)) void __fdiv_write(uint32_t addr, uint32_t value,
                                            uint32_t log2size) {
  record(addr, value, (log2size << 1) | 1u,
         (uint32_t)__builtin_return_address(0));
}

void fdiv_arm(uint32_t skip) {
  volatile uint32_t *w = (volatile uint32_t *)&__fdiv_ctl;
  for (uint32_t i = 0; i < sizeof(fdiv_ctl_t) / 4; i++)
    w[i] = 0;
  __fdiv_ctl.version = FDIV_VERSION;
  __fdiv_ctl.skip = skip;
  __fdiv_ctl.capacity = FDIV_CAPACITY;
  __fdiv_ctl.magic = FDIV_MAGIC;
}

void fdiv_done(void) {
  if (!__fdiv_ctl.done)
    __fdiv_ctl.done = FDIV_DONE;
}
