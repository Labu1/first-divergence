/* Demo for the STM32F407G-DISC1 board. Needs no wiring: it talks to the
 * CS43L22 audio codec that is already on the board (I2C1, PB6/PB9).
 *
 * clocks -> codec out of reset -> read its ID and four registers over I2C ->
 * one timer interrupt -> print the result on USART2 (PA2, 115200 baud). */
#include "../../runtime/fdiv.h"
#include <stdint.h>

#define REG(a) (*(volatile uint32_t *)(a))
#define RCC(o) REG(0x40023800u + (o))
#define FLASH_ACR REG(0x40023C00u)
#define GPIO(p, o) REG(0x40020000u + 0x400u * (p) + (o))
#define I2C1(o) REG(0x40005400u + (o))
#define USART2(o) REG(0x40004400u + (o))
#define TIM2(o) REG(0x40000000u + (o))
#define NVIC_ISER0 REG(0xE000E100u)

enum { PA, PB, PC, PD };
enum { MODER = 0x00, OTYPER = 0x04, OSPEEDR = 0x08, PUPDR = 0x0C, BSRR = 0x18, AFRL = 0x20, AFRH = 0x24 };
enum { I2C_CR1 = 0x00, I2C_CR2 = 0x04, I2C_DR = 0x10, I2C_SR1 = 0x14, I2C_SR2 = 0x18, I2C_CCR = 0x1C, I2C_TRISE = 0x20 };
enum { SB = 1u << 0, ADDR = 1u << 1, BTF = 1u << 2, RXNE = 1u << 6, TXE = 1u << 7, AF = 1u << 10 };
enum { PE = 1u << 0, START = 1u << 8, STOP = 1u << 9, ACK = 1u << 10 };

#define CODEC 0x4Au       /* 7-bit address */
#define CODEC_ID 0x01u    /* chip ID register: 11100xxx */
#define CODEC_INCR 0x80u  /* auto-increment flag in the register address */

static volatile uint32_t ticks;

void TIM2_IRQHandler(void) {
  if (TIM2(0x10) & 1u) {
    TIM2(0x10) = ~1u;
    ticks++;
  }
}

static void clocks_168mhz(void) {
  RCC(0x00) |= 1u << 16; /* HSE on */
  while (!(RCC(0x00) & (1u << 17)))
    ;
  FLASH_ACR = 0x705;                 /* 5 wait states, caches, prefetch */
  RCC(0x04) = 0x07405408;            /* 8 MHz / 8 * 336 / 2 = 168 MHz */
  RCC(0x08) = (5u << 10) | (4u << 13); /* APB1 /4, APB2 /2 */
  RCC(0x00) |= 1u << 24;             /* PLL on */
  while (!(RCC(0x00) & (1u << 25)))
    ;
  RCC(0x08) |= 2u;
  while ((RCC(0x08) & 0xCu) != 0x8u)
    ;
}

static void pins(void) {
  /* |= matters: bit 20 keeps the CCM clock on, and the recorder lives there. */
  RCC(0x30) |= (1u << PA) | (1u << PB) | (1u << PD);
  RCC(0x40) |= (1u << 0) | (1u << 17) | (1u << 21); /* TIM2, USART2, I2C1 */
  (void)RCC(0x40);

  GPIO(PA, AFRL) |= 7u << 8; /* PA2 = USART2_TX */
  GPIO(PA, MODER) |= 2u << 4;

  GPIO(PB, OTYPER) |= (1u << 6) | (1u << 9); /* PB6/PB9 open drain, AF4 */
  GPIO(PB, PUPDR) |= (1u << 12) | (1u << 18);
  GPIO(PB, AFRL) |= 4u << 24;
  GPIO(PB, AFRH) |= 4u << 4;
  GPIO(PB, MODER) |= (2u << 12) | (2u << 18);

  GPIO(PD, MODER) |= 1u << 8; /* PD4 = codec reset, active low */
  GPIO(PD, BSRR) = 1u << (4 + 16);
  for (volatile int i = 0; i < 20000; i++)
    ;
  GPIO(PD, BSRR) = 1u << 4;
  for (volatile int i = 0; i < 20000; i++)
    ;

  USART2(0x08) = 365; /* 42 MHz / 115200 */
  USART2(0x0C) = (1u << 13) | (1u << 3);

  I2C1(I2C_CR2) = 42;
  I2C1(I2C_CCR) = 210; /* 100 kHz */
  I2C1(I2C_TRISE) = 43;
  I2C1(I2C_CR1) = PE;
}

/* 0 = flag seen, -1 = no answer from the device or timeout */
static int i2c_wait(uint32_t flag) {
  for (uint32_t i = 0; i < 200000; i++) {
    uint32_t sr1 = I2C1(I2C_SR1);
    if (sr1 & AF) {
      I2C1(I2C_SR1) = ~(uint32_t)AF;
      I2C1(I2C_CR1) |= STOP;
      return -1;
    }
    if (sr1 & flag)
      return 0;
  }
  return -1;
}

static int i2c_start(uint32_t address_byte) {
  /* RM0090: CR1 must not be written while a STOP is still pending. */
  uint32_t left = 200000;
  while (I2C1(I2C_CR1) & STOP)
    if (!--left)
      return -1;
  I2C1(I2C_CR1) |= START;
  if (i2c_wait(SB))
    return -1;
  I2C1(I2C_DR) = address_byte;
  return i2c_wait(ADDR);
}

static int codec_read(uint8_t reg, uint8_t *out, unsigned n) {
  if (i2c_start(CODEC << 1))
    return -1;
  (void)I2C1(I2C_SR2);
  I2C1(I2C_DR) = reg;
  if (i2c_wait(BTF))
    return -1;

  I2C1(I2C_CR1) |= ACK;
  if (i2c_start(CODEC << 1 | 1u))
    return -1;
  if (n == 1)
    I2C1(I2C_CR1) &= ~(uint32_t)ACK;
  (void)I2C1(I2C_SR2);
  for (unsigned i = 0; i < n; i++) {
#ifdef STOP_DELAY /* a slower program, or one that got interrupted here */
    for (volatile int d = 0; d < STOP_DELAY; d++)
      ;
#endif
    if (i == n - 1) { /* last byte: answer NACK, then stop */
      I2C1(I2C_CR1) &= ~(uint32_t)ACK;
      I2C1(I2C_CR1) |= STOP;
    }
    if (i2c_wait(RXNE))
      return -1;
    out[i] = (uint8_t)I2C1(I2C_DR);
  }
  return 0;
}

static void put(char c) {
  while (!(USART2(0x00) & (1u << 7)))
    ;
  USART2(0x04) = (uint8_t)c;
}

static void print(const char *s) {
  while (*s)
    put(*s++);
}

static void print_hex(uint8_t v) {
  put("0123456789ABCDEF"[v >> 4]);
  put("0123456789ABCDEF"[v & 15]);
}

static void wait_one_tick(void) {
  TIM2(0x28) = 83;  /* 84 MHz / 84 = 1 MHz */
  TIM2(0x2C) = 999; /* 1 ms */
  TIM2(0x14) = 1;   /* load PSC/ARR; also sets UIF */
  TIM2(0x10) = 0;
  TIM2(0x0C) = 1;
  NVIC_ISER0 = 1u << 28;
  TIM2(0x00) = (1u << 3) | 1u; /* one pulse */
  while (!ticks)
    ;
}

int main(void) {
  uint8_t id = 0, regs[4] = {0};
  clocks_168mhz();
  pins();
  int bad = codec_read(CODEC_ID, &id, 1) ||
            codec_read(CODEC_INCR | CODEC_ID, regs, sizeof regs);
  wait_one_tick();
  if (bad) {
    print("codec: no answer\r\n");
  } else {
    print("codec: ");
    print_hex(id);
    for (unsigned i = 0; i < sizeof regs; i++) {
      put(' ');
      print_hex(regs[i]);
    }
    print("\r\n");
  }
  fdiv_done();
  for (;;)
    ;
}
