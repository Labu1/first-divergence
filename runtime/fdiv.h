/* first-divergence: on-target access recorder.  SPDX-License-Identifier: MIT
 *
 * Compile fdiv_rt.c WITHOUT the compiler plugin and link it into the firmware.
 * Everything here works the same on the board and in the simulator.
 */
#ifndef FDIV_H
#define FDIV_H
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define FDIV_MAGIC 0x46444956u /* "FDIV" */
#define FDIV_VERSION 1u

/* One access, or one repeat marker. 16 bytes.
 * info: bit 0      1 = write, 0 = read
 *       bits 1-2   log2(size in bytes)
 *       bits 3-11  active exception number (IPSR), 0 = thread mode
 * Repeat marker: info = FDIV_REPEAT, the `pc` records before it occur `value`
 * more times. */
typedef struct {
  uint32_t addr;
  uint32_t value;
  uint32_t pc; /* return address of the recorder call */
  uint32_t info;
} fdiv_record_t;
#define FDIV_REPEAT 0xFFFFFFFFu

#define FDIV_DONE 1u /* fdiv_done() was called */
#define FDIV_FULL 2u /* the buffer is full, recording stopped */

/* Control block. The host fills it in while the CPU is halted at reset
 * ("arming"), so accesses made before main() are captured too. */
typedef struct {
  uint32_t magic;    /* FDIV_MAGIC = armed; anything else = recorder is off */
  uint32_t version;  /* FDIV_VERSION */
  uint32_t skip;     /* do not store the first `skip` accesses */
  uint32_t capacity; /* number of records that fit */
  uint32_t done;     /* 0 = running, FDIV_DONE or FDIV_FULL */
  uint32_t count;    /* accesses seen, including skipped ones */
  uint32_t used;     /* records written to the buffer */
  uint32_t literal;  /* how many of the last records can start a repetition */
  uint32_t period;   /* repetition in progress: its length, 0 = none, */
  uint32_t base;     /*   its first record, */
  uint32_t pos;      /*   the position inside the current round, */
  uint32_t reps;     /*   and the finished extra rounds */
  uint32_t busy;     /* 1 while an entry is being written; the host must not
                      * read the log at that moment */
} fdiv_ctl_t;

extern volatile fdiv_ctl_t __fdiv_ctl;

/* Optional: arm from firmware instead of from the host. */
void fdiv_arm(uint32_t skip);
/* Call when the scenario is finished. Stops recording. */
void fdiv_done(void);

/* Called by code the plugin inserts. Can also be called by hand, which is how
 * you use the recorder with a compiler the plugin does not support. */
void __fdiv_read(uint32_t addr, uint32_t value, uint32_t log2size);
void __fdiv_write(uint32_t addr, uint32_t value, uint32_t log2size);

/* Hand instrumentation helpers, for GCC and others. */
#define FDIV_RD32(reg)                                                         \
  __extension__({                                                              \
    uint32_t fdiv_v_ = (reg);                                                  \
    __fdiv_read((uint32_t)&(reg), fdiv_v_, 2);                                 \
    fdiv_v_;                                                                   \
  })
#define FDIV_WR32(reg, val)                                                    \
  do {                                                                         \
    uint32_t fdiv_v_ = (val);                                                  \
    __fdiv_write((uint32_t)&(reg), fdiv_v_, 2);                                \
    (reg) = fdiv_v_;                                                           \
  } while (0)

#ifdef __cplusplus
}
#endif
#endif
