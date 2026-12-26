/* first-divergence: loss-free trace compression.  SPDX-License-Identifier: MIT
 *
 * A 168 MHz core polls a status register thousands of times while one I2C byte
 * is on the wire, so storing every access fills any on-chip buffer at once.
 * Exact repetitions of the last 1..FDIV_MAX_PERIOD records are stored as one
 * "repeat" record. Nothing is lost: the host expands them again.
 *
 * Kept free of target code so that tests can run it on a PC. */
#ifndef FDIV_CORE_H
#define FDIV_CORE_H
#include "fdiv.h"

#define FDIV_MAX_PERIOD 4u

static inline __attribute__((always_inline)) int
fdiv_same(const fdiv_record_t *r, uint32_t addr, uint32_t value, uint32_t pc,
          uint32_t info) {
  return r->addr == addr && r->value == value && r->pc == pc && r->info == info;
}

static inline __attribute__((always_inline)) void
fdiv_put(volatile fdiv_ctl_t *c, fdiv_record_t *buf, uint32_t addr,
         uint32_t value, uint32_t pc, uint32_t info) {
  uint32_t w = c->used;
  if (w >= c->capacity) {
    c->done = FDIV_FULL;
    return;
  }
  buf[w].addr = addr;
  buf[w].value = value;
  buf[w].pc = pc;
  buf[w].info = info;
  c->used = w + 1;
}

/* Must run with interrupts masked. */
static inline void fdiv_step(volatile fdiv_ctl_t *c, fdiv_record_t *buf,
                             uint32_t addr, uint32_t value, uint32_t pc,
                             uint32_t info) {
  uint32_t n = c->count;
  c->count = n + 1;
  if (n < c->skip)
    return;

  uint32_t k = c->period;
  if (k) { /* inside a repetition: does it go on? */
    uint32_t base = c->base, pos = c->pos;
    if (fdiv_same(&buf[base + pos], addr, value, pc, info)) {
      if (++pos == k) {
        pos = 0;
        c->reps++;
      }
      c->pos = pos;
      return;
    }
    /* It ended. Write the count, then the unfinished round in full. */
    c->period = 0;
    if (c->reps)
      fdiv_put(c, buf, 0, c->reps, k, FDIV_REPEAT);
    for (uint32_t i = 0; i < pos; i++)
      fdiv_put(c, buf, buf[base + i].addr, buf[base + i].value,
               buf[base + i].pc, buf[base + i].info);
    c->literal = pos; /* only these may start the next repetition */
    if (c->done) {
      c->count = n; /* this access was not stored */
      return;
    }
  }

  uint32_t w = c->used, lit = c->literal;
  for (uint32_t p = 1; p <= FDIV_MAX_PERIOD && p <= lit; p++) {
    if (fdiv_same(&buf[w - p], addr, value, pc, info)) {
      c->period = p;
      c->base = w - p;
      c->pos = p == 1 ? 0 : 1;
      c->reps = p == 1 ? 1 : 0;
      return;
    }
  }
  fdiv_put(c, buf, addr, value, pc, info);
  if (c->done)
    c->count = n;
  else if (lit < FDIV_MAX_PERIOD)
    c->literal = lit + 1;
}
#endif
