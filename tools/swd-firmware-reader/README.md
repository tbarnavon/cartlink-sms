# SWD firmware reader (ESP32-S3 + MicroPython)

Reads the flash of an STM32F1 through its SWD port, using an ESP32-S3 as a bit-banged probe.

Wiring: ESP32 GPIO15 -> SWCLK (SCLK), GPIO16 <-> SWDIO (DIO), GND <-> GND. Do not connect 3V3.

```
set MPY_PORT=COM5
python mpy.py put swd.py
python mpy.py run "import swd; swd.catch(120) and swd.info()"   # press the STM32 RST button
python mpy.py run "import swd; swd.connect(); swd.dump_robust('stm32.bin')"
python mpy.py get stm32.bin firmware.bin
python mpy.py run "import swd; swd.connect(); swd.resume_and_reset()"
```

Notes: the pins use `Pin.DRIVE_0` (low drive strength), which removed all SWD errors on long
jumper wires. `catch()` halts the core right after a reset, before the firmware disables SWD.
Read protection (RDP) must be off.
