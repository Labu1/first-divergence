# Differences found in Renode

Checked with Renode 1.17.1 (2026-11-23). "Expected" comes from ST's documentation.
**None of these has been confirmed on a board by this project.**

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

The STOP symptom was already reported by someone else before we found it:
[renode/renode#1132](https://github.com/renode/renode/issues/1132).

In 1.16.1 a different model was used, and a burst read delivered only its first byte.

## 2. RCC: AHB1ENR starts at 0

*Expected:* `0x00100000`. Bit 20 (`CCMDATARAMEN`) is 1 after reset.
*Renode:* `0x00000000`. Harmless for most programs, but it shows up in every comparison.

## 3. I2C: ACK in CR1 always reads back as 0

*Expected:* it reads back what was written.
*Renode 1.17.1:* not modelled, which a comment in the model's source says is deliberate.
*Renode 1.16.1:* reads back correctly, so this changed when the I2C model was replaced.

## 4. STM32F4: no CCM RAM

`platforms/cpus/stm32f4.repl` has no memory at `0x10000000`. `fdiv sim` adds it when needed.

# What changed for this demo between Renode 1.16.1 and 1.17.1

From `fdiv versions` (see the README). No board involved.

| Register | Change | Closer to ST's documentation |
|---|---|---|
| `I2C1.SR2` BUSY | 0 during a transfer in 1.16.1, 1 in 1.17.1 | 1.17.1 |
| `I2C1.CR1` ACK | no longer reads back | 1.16.1 |
| `I2C1.CR1` STOP, `I2C1.SR1` BTF | STOP can stay set, see finding 1 | 1.16.1 |

The clock and GPIO setup before that gave identical values. The runs split at step 69,
still in the I2C part, so the timer and UART were not compared.
