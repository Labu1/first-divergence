# Differences found in Renode

Checked with Renode 1.17.1 (2026-11-23). "Expected" comes from ST's documentation.
**None of these has been confirmed on a board yet.** Please do so before reporting
them upstream.

## 1. I2C: receiving starts before ADDR is cleared, and STOP can stay set forever

*Model:* `I2C.STM32F1_I2C`, used for I2C1-3 in `platforms/cpus/stm32f4.repl`.

*Expected:* in master receive mode the clock line is held low from the moment ADDR is
set until software has read SR1 and SR2. No data can arrive before that, so RXNE and BTF
are 0.

*Renode:* the receive timer starts when the address is written. If the program is slow
between that point and setting STOP, RXNE and BTF are both set already. When STOP is then
set for a one-byte read, reading DR takes the "not the last read yet" branch because BTF
was set. STOP is never cleared and the next transfer cannot start.

This does not depend on the recorder. Reproduce it with the uninstrumented demo:

```sh
cd examples/f407-discovery
make plain STOP_DELAY=0       # prints: codec: E3 E3 01 00 05
make plain STOP_DELAY=10000   # prints: codec: no answer
renode --disable-xwt --plain --hide-analyzers -e 'include @plain.resc'
cat build/plain.txt
```

`STOP_DELAY` is an empty loop before STOP is set, as if an interrupt had run there. In our
runs 1,000 turns still worked and 2,000 failed.

In 1.16.1 a different model was used, and a burst read delivered only its first byte.

## 2. RCC: AHB1ENR starts at 0

*Expected:* `0x00100000`. Bit 20 (`CCMDATARAMEN`) is 1 after reset.
*Renode:* `0x00000000`. Harmless for most programs, but it shows up in every comparison.

## 3. I2C: ACK in CR1 always reads back as 0

*Expected:* it reads back what was written.
*Renode:* not modelled, which a comment in the model's source says is deliberate.

## 4. STM32F4: no CCM RAM

`platforms/cpus/stm32f4.repl` has no memory at `0x10000000`. `fdiv sim` adds it when needed.
