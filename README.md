# first-divergence

Your firmware passes in the simulator and fails on the board. Where do the two
stop agreeing?

`fdiv` runs the **same binary** on the real chip and in [Renode](https://renode.io),
records every peripheral register access on both sides, and prints the first one
that differs, with the source line.

[Türkçe](README.tr.md)

> **Status: early.** The recorder, the compiler plugin, the Renode side and the
> comparison are tested end to end. The board side is written and tested against
> a fake debug probe, but **has not run on real hardware yet**. If you have an
> STM32F407G-DISC1, the [demo](#try-it-on-a-board) needs no wiring, and a report
> either way is the most useful contribution right now.

## What it looks like

Output from the demo in this repository. Both columns are Renode here: a run
where the I2C model behaves stands in for the board.

```
FIRST DIFFERENCE: the same register read returned a different value
  where      examples/f407-discovery/main.c:87 in i2c_wait(), inlined at examples/f407-discovery/main.c:109
  register   I2C1.SR1 (0x40005414)
  context    main program
  step       58
  board      read  I2C1.SR1       0x00000002
  simulator  read  I2C1.SR1       0x00000046
             BTF: board 0, simulator 1
             RXNE: board 0, simulator 1
```

That is a real bug in Renode 1.17.1
([renode/renode#1132](https://github.com/renode/renode/issues/1132), reported independently). The visible symptom is a STOP bit that never
clears, several steps later. See [docs/findings.md](docs/findings.md).

## How it works

1. A Clang plugin adds a call after every `volatile` read and before every
   `volatile` write. It logs the value the program already read. It never reads a
   register a second time, because that can change the hardware.
2. A small C runtime stores each access in RAM. Repeated polling is compressed
   without loss: in the demo, 200,111 accesses take 113 records.
3. The host collects the log through the debug probe, or from Renode.
4. The logs are matched **by order, not by time**. Interrupts are compared
   separately, wait loops are reduced to the value that ended them, and bits that
   vary between repeated board runs are ignored.

## Install

You need Linux, Python 3.10+, Clang 18 with its LLVM headers, and Renode 1.17.1.

```sh
sudo apt install clang-18 llvm-18 llvm-18-dev lld-18
export PATH=/usr/lib/llvm-18/bin:$PATH
git clone https://github.com/Labu1/first-divergence && cd first-divergence
make -C plugin
pip install '.[board]'
export RENODE=/path/to/renode
```

## Try it in Renode

```sh
cd examples/f407-discovery
make
fdiv sim build/demo.elf --platform platforms/boards/stm32f4_discovery.repl \
     --setup codec.resc --offline -o sim.trace
fdiv show sim.trace --elf build/demo.elf
```

`--offline` stops the platform file from downloading ST's register description.

## Try it on a board

The demo talks to the audio codec that is already on the STM32F407G-DISC1. Plug in
the board's ST-LINK USB port and run:

```sh
pyocd pack install stm32f407vg
fdiv board build/demo.elf --target stm32f407vg --runs 3 -o board
fdiv compare --board board.*.trace --sim sim.trace --elf build/demo.elf \
     --rules known-differences.yaml
```

`fdiv board` erases and rewrites the flash it needs. Do not use a board connected to
mains power, motors or large batteries: the recorder changes the program's timing.

## Compare two Renode versions

No board needed. Run the same firmware in two Renode releases and see what the upgrade
changed for you:

```sh
fdiv versions build/demo.elf --old ~/renode_1.16.1/renode --new ~/renode_1.17.1/renode \
     --platform platforms/boards/stm32f4_discovery.repl --setup codec.resc --offline
```

```
FIRST DIFFERENCE: the same register read returned a different value
  where      main.c:115 in codec_read()
  register   I2C1.SR2 (0x40005418)
  1.16.1     read  I2C1.SR2       0x00000005
  1.17.1     read  I2C1.SR2       0x00000007
             BUSY: 1.16.1 0, 1.17.1 1

All registers whose values changed:
  read  I2C1.SR2         2x  BUSY                     first at main.c:115 in codec_read()
  read  I2C1.CR1         4x  ACK, STOP                first at main.c:102 in i2c_start()
  write I2C1.CR1         1x  ACK                      first at main.c:105 in i2c_start()
  read  I2C1.SR1         1x  BTF                      first at main.c:87 in i2c_wait(), ...
```

(Shortened.) It tells you *what* changed, not which version is right.

## Use it in your project

See [docs/porting.md](docs/porting.md). In short: compile your code with
`-fpass-plugin=plugin/FdivPass.so`, link `runtime/fdiv_rt.c` built *without* the
plugin, add two linker sections, and call `fdiv_done()` where the scenario ends.

`fdiv compare` exits with 0 (no difference), 1 (difference) or 2 (error), so it can
run in CI against a board recording you commit once.

Accepted differences go in a YAML file, and every entry must give a reason:

```yaml
ignore:
  - register: I2C1.CR1
    bits: 10
    reason: Renode does not model ACK, it always reads back as 0
```

## Limits

- **Timing changes.** Every access gets a function call with interrupts briefly
  masked. Bugs that depend on exact timing can move or disappear. The slowdown on
  real hardware has not been measured.
- **Clang only** for automatic recording. With GCC you can wrap accesses by hand
  using `FDIV_RD32` / `FDIV_WR32`. GCC support is the next big step.
- **Not seen:** precompiled libraries, inline assembly, DMA transfers and core
  registers such as SysTick and NVIC.
- Register names are built in for common STM32F4 peripherals. For anything else pass
  `--svd`. The runtime should work on any Cortex-M3/M4, but only the F407 has been
  tried, in simulation.

## Tests

```sh
pip install '.[test]' && make -C plugin && pytest
```

What they check:

| Question | How |
|---|---|
| Is every access recorded exactly once? | Compared with Renode's own access log, at -O0, -O1, -Os, -O2 and -O3 |
| Is the compression loss-free? | 6,000 random sequences through the real C code |
| Does it find the right place? | 10 deliberately broken chips, with the expected line written down beforehand. 10 of 10 found |
| Does it cry wolf? | The same program at 4 other CPU speeds. No false alarm |

Tests that need Clang or Renode are skipped when those are missing.

## License

MIT. The idea of recording peripheral accesses with compile-time instrumentation is
described in the paper *Conware: Automated Modeling of Hardware Peripherals* (2021).
No code from that project is used here.
