/* STM32F407VG. The two fdiv sections are what matters for porting. */
MEMORY {
  FLASH (rx)  : ORIGIN = 0x08000000, LENGTH = 1024K
  RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 128K
  CCM   (rw)  : ORIGIN = 0x10000000, LENGTH = 64K
}
_estack = ORIGIN(RAM) + LENGTH(RAM);
ENTRY(Reset_Handler)
SECTIONS {
  .vectors : { KEEP(*(.vectors)) } > FLASH
  .text    : { *(.text*) *(.rodata*) } > FLASH
  .ARM.exidx : { *(.ARM.exidx*) } > FLASH
  .data : { _sdata = .; *(.data*) . = ALIGN(4); _edata = .; } > RAM AT > FLASH
  _sidata = LOADADDR(.data);
  .bss (NOLOAD) : { _sbss = .; *(.bss*) *(COMMON) . = ALIGN(4); _ebss = .; } > RAM
  /* Not cleared by Reset_Handler: fdiv writes here before the program starts. */
  .fdiv_ctl (NOLOAD) : { . = ALIGN(4); KEEP(*(.noinit.fdiv_ctl)) } > RAM
  .fdiv_buf (NOLOAD) : { . = ALIGN(4); KEEP(*(.noinit.fdiv_buf)) } > CCM
}
