/* Every kind of volatile access the plugin claims to handle, aimed at a
 * scratch memory that the simulator logs by itself. */
#include "../../runtime/fdiv.h"
#define BASE 0x50000000u

typedef struct {
  volatile uint32_t a;
  volatile uint16_t h;
  volatile uint8_t b;
  volatile uint8_t pad;
  volatile uint32_t arr[4];
  void *volatile p;
  volatile float f;
  volatile struct { uint32_t lo : 4, hi : 28; } bits;
} regs_t;
#define S ((regs_t *)BASE)

static volatile uint32_t in_ram; /* must not be recorded */

static inline uint32_t bump(volatile uint32_t *r) { return *r += 3; }

__attribute__((noinline)) static uint32_t through_pointer(volatile uint32_t *r) {
  return r[1] + r[2];
}

int main(void) {
  uint32_t x = 0;
  S->a = 0x12345678;
  x += S->a;
  S->h = 0xBEEF;
  x += S->h;
  S->b = 0x5A;
  x += S->b;
  for (int i = 0; i < 4; i++)
    S->arr[i] = i * x;
  for (int i = 0; i < 9; i++)
    bump(&S->arr[i & 3]);
  x += through_pointer(S->arr);
  S->p = (void *)0x20000010;
  x += (uint32_t)S->p;
  S->f = 1.5f;
  S->bits.hi = 7;
  *(volatile uint64_t *)(BASE + 0x40) = 0x1122334455667788ull;
  x += (uint32_t)*(volatile uint64_t *)(BASE + 0x40);
  in_ram = x;
  while (in_ram != x)
    ;
  S->a = in_ram;
  fdiv_done();
  for (;;)
    ;
}
void TIM2_IRQHandler(void) {}
