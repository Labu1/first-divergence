/* Vector table and reset code. Compiled without the plugin. */
#include <stdint.h>
extern uint32_t _estack, _sidata, _sdata, _edata, _sbss, _ebss;
int main(void);
void TIM2_IRQHandler(void);
void Reset_Handler(void);

static void Default_Handler(void) {
  for (;;)
    __asm__ volatile("nop");
}

__attribute__((noreturn)) void Reset_Handler(void) {
  uint32_t *src = &_sidata;
  for (uint32_t *d = &_sdata; d < &_edata;)
    *d++ = *src++;
  for (uint32_t *d = &_sbss; d < &_ebss;)
    *d++ = 0;
  main();
  for (;;)
    __asm__ volatile("wfi");
}

typedef void (*handler_t)(void);
__attribute__((used, section(".vectors"))) const handler_t vectors[16 + 82] = {
    (handler_t)&_estack,
    Reset_Handler,
    [2 ... 15] = Default_Handler,
    [16 ... 43] = Default_Handler,
    [16 + 28] = TIM2_IRQHandler,
    [45 ... 97] = Default_Handler,
};
