# The CDJ-400 board

Pioneer CDJ-400 (v1.33, `CDJ400.HEX`) emulation on `qemu-system-m68k`
(`-M cdj400`). `scripts/dev/ghidra/cdj400-annotations.json`
holds firmware symbol names for Ghidra.

---

## 1. Platform

Unlike the SH7263 (SH-2A) of the CDJ-850 and CDJ-350, the CDJ-400 MAIN board
(`DWG1652`) is built around a **Freescale ColdFire MCF5249** (`SCF5249VM140`,
140 MHz) running **Express Logic ThreadX**:

- **CPU:** `IC114` MCF5249 (`m5249` in QEMU: ColdFire ISA_A with EMAC, dual
  `MBAR`/`MBAR2`, dual `RAMBAR`), 16.9344 MHz crystal, 70 MHz bus.
- **Flash:** `IC101` S29AL016D70 (2 MB, 16-bit AMD CFI NOR on CS0 at `0x0`).
- **SDRAM:** `IC102` K4S561632H (32 MB at `0x31000000`).
- **On-chip SRAM:** 96 KB (64 KB SRAM1 at `0x10000000`, 32 KB SRAM0 at
  `0x10010000`).
- **Audio DSP:** `IC105` DSPC56371AF180, the same core as the CDJ-850/350,
  programmed over QSPI (`QSPISCK`/`QSPISO`/`DSPSIN`/`XDSPCS`/`DSPRST`/`DSPDREQ`).
- **FPGA:** `IC106` Xilinx XC3S50 on CS1 (`0xC0000000`): the panel link and a
  44.1 kHz stereo audio FIFO.
- **USB OTG:** `IC113` TransDimension TD242LP on CS3 (`0xD0000000`), serving
  the top USB-A port (mass-storage host) and the rear USB-B port (device:
  MIDI and HID, for PC mode).
- **Panel:** the panel CPU (`IC1100`) drives the DEL1064 VFD, the lamps, keys,
  jog and tempo slider over the FPGA's serial link.

`CDJ400.HEX` is an Intel HEX image with a two-line ASCII header, covering
`0x000000..0x17FFFF` of the flash. The boot code copies the program to SDRAM
and SRAM and starts ThreadX; `COPY_INFORMATION` at `0x17FFC4` describes the
copies.

| Address | Size | Target |
|---|---|---|
| `0x00000000` | 2 MB | CS0 NOR flash (`pflash_cfi02`) |
| `0x10000000` | 96 KB | on-chip SRAM |
| `0x31000000` | 32 MB | SDRAM |
| `0x40000000` | 2 KB | MCF5249 `MBAR1` (SIM, INTC, chip selects, timers, UARTs, I2C, DMA 0-3, QSPI) |
| `0x80000000` | 1 KB | MCF5249 `MBAR2` (GPIO, audio/IIS, second INTC, `PLLCR`, ADC) |
| `0xC0000000` | 64 KB | CS1 FPGA |
| `0xD0000000` | 64 KB | CS3 TD242LP |

## 2. Build and run

`./setup.sh --model cdj400 --firmware path/to/CDJ400.HEX` does all of it; by hand:

```bash
./build.sh m68k
scripts/firmware/prepare_firmware.sh --model cdj400 --install /path/to/CDJ400.HEX
CDJ_MODEL=cdj400 bash ./scripts/run/boot_main.sh cdj400-boot 10
```

`./start.sh --model cdj400 --app` opens the deck in the virtual deck app, with
the VFD and lamps drawn from the panel frame. The CD drive mechanism (disc
load and eject) is not emulated: media comes from the USB-A stick.

## 3. Panel link and keys

The FPGA exchanges panel frames with MAIN: a 24-byte RX packet (twelve
big-endian words w0-w11) from the panel and a 114-byte TX frame to it. The
board sends each TX frame as `pnl <hex>` on `CDJ_PANEL_STATESOCK`, and the app
draws the VFD and lamps from it (`players/cdj400/vfd.py`, `art.py`,
`face.json`).

Key datagrams `<off>:<val>:<dur_ms>[:<op>]` arrive on `CDJ_PANEL_KEYSOCK`;
`off` is a byte of the RX packet. The ops are `or`/`hold`/`rel` for keys
(bytes 12-18), `lvl` for the analogue words (bytes 2-11) and `rot` for the
select knob (w1) and jog (w4) counters.

| RX word | Contents |
|---|---|
| w1 | select knob, an absolute counter with one count per detent |
| w2, w3 | tempo wiper and its centre reference (both start at `0x8000`, 0.00 %) |
| w4 | jog counter, 3600 counts per revolution |
| w5 | jog pulse period |
| w6 | `0x8000` jog motion, `0x2000` jog touch, `0x0100` select push |
| w7 | `0x0001` USB, `0x0002` CD, `0x0004`/`0x0008` folder -/+, `0x0100`/`0x0200` track -/+, `0x0400` RELOOP, `0x0800` LOOP OUT, `0x1000` LOOP IN, `0x2000` PLAY, `0x4000` CUE |
| w8 | `0x0100` MT, `0x0200` TEMPO, `0x0400` VINYL |
| byte 18 | jog effects: `0x08` JET/BUBBLE, `0x02` WAH, `0x04` ROLL/TRANS, `0x01` HOLD |

The panel TX frame holds six 18-byte groups of two 5x7 glyphs plus icon and
digit words, the tempo digits, the 32 playing-address bars and the 24 jog
ring LEDs (bytes 108-113, two bits per LED). The complete lamp map is in
`players/cdj400/vfd.py` and `players/cdj400/face.json`.

Without the app, `CDJ400_KEYS` presses keys on a schedule:
`<key>@<start_ms>:<dur_ms>`, comma separated, with the names of the table
above (`usb`, `select`, `play`, `cue`, ...) or raw `w6:`, `w7:`, `w8:` and
`b18:` masks.

## 4. What the deck does

- **USB playback.** A USB stick on the front port is enumerated by the
  TD242LP host model. Press USB, browse with the select knob and press PLAY:
  the track plays through the FPGA FIFO into the DSP56371, which emulates
  the deck's own audio program, and out through the host audio backend. The
  VFD shows the title, the elapsed time and the playing-address bars.
- **Transport and tempo.** PLAY/PAUSE, CUE, VINYL jog (touch, scratch and
  pitch bend), the tempo slider with its ranges, MASTER TEMPO, direction
  reverse, TIME MODE (REMAIN, and AUTO CUE on a long press), TEXT MODE (and
  UTILITY on a long press, with JOG ILLUMINATION, MIDI CH and A.CUE LEVEL).
- **Loops.** LOOP IN/OUT, RELOOP/EXIT, LOOP DIVIDE, OUT ADJUST with the jog
  or SEARCH, and MEMORY/CALL. MEMORY writes the cue file to the stick.
- **Jog effects.** JET/BUBBLE, WAH and ROLL/TRANS, selected by VINYL or CDJ
  mode, are applied by the DSP when the jog is touched and turned.
- **PC mode.** With `CDJ_USBF_HOST` set, the rear USB-B port enumerates as
  `08e4:0143` (MIDI in, HID in/out). Pressing USB enters PC MODE, and the
  deck streams HID reports and MIDI notes to the host and draws the HID
  output reports on the VFD and lamps.

## 5. Audio

The FPGA sends two stereo frames per transfer to the DSP's ESAI RX0-RX3,
scheduled from elapsed virtual time. The DSP runs a 384-instruction budget
per slot, enough for 44.1 kHz on a typical desktop host. `CDJ_DSP56K_IPS`
changes the budget and `CDJ_DSP56K_IDLE_PC` the idle-loop skip address
(`0` turns it off). The CDJ-850 and CDJ-350 read the same knobs, and their
older `CDJ850_DSP_*` spellings still work.

The DSP56371 core has an x86_64 JIT (`hw/dj/dsp56300/dsp56300_jit_x64.h`,
shared with the CDJ-850 and CDJ-350): basic blocks of up to 16 instructions
compile to native code in a 2 MiB buffer, and a write to P memory drops them.
Anything the JIT does not compile runs on the interpreter. It is built on
x86_64 hosts (Linux, macOS and Windows), is on by default there, and
`CDJ_DSP_NOJIT=1` turns it off. Arm hosts run the interpreter alone.

The ColdFire `MAC.L`/`MSAC.L` forms of the EMAC the audio decoder uses are
implemented as the ColdFire reference manual defines them, for the `m5249`
only; the other ColdFire CPUs keep QEMU's behaviour.

Real-time playback needs the DSP to keep up. `CDJ_DSP_RTSTAT=1`
prints, every 5 s of virtual time, the frames per second against 44,100, the
frames lost, and the worker's busy time. Fewer than 44,100 frames/s with the
worker near 100 % busy means the host lacks CPU. `CDJ_DSP_AUDIO=1:<prefill>:0`
sets the host audio prefill (the default hides short stalls).

## 6. Knobs

| Variable | Effect |
|---|---|
| `CDJ400_KEYS` | scripted key presses (section 3) |
| `CDJ400_SHI_LOG=1` | log the DSP boot segments and each new MAIN to DSP command |
| `CDJ400_TD242_LOG=1` | log every USB host packet |
| `CDJ400_FPGA_LOG=1` | log each new panel TX frame |
| `CDJ400_FPGA_TRACE=1` | log every FPGA register access in order, a run of the same access folded into a count |
| `CDJ400_QSPI_LOG=1` | log every QSPI byte with its command word |
| `CDJ400_GPIO_LOG=1` | log MBAR2 GPIO accesses below `+0xB8` (repeated polls folded) |
| `CDJ_REPORT=1` | print the interrupt and transfer counters of every device at exit |
| `CDJ_USBF_HOST` | relay the rear USB-B port to a host (PC mode) |
| `CDJ_PANEL_KEYSOCK`, `CDJ_PANEL_STATESOCK` | the app's key and state sockets |
| `CDJ_DSP56K_IPS`, `CDJ_DSP56K_IDLE_PC`, `CDJ_DSP56K_DEBUG` | the DSP's slot budget, idle skip and status lines |
| `CDJ_DSP_RTSTAT=1` | DSP real-time report |
| `CDJ_DSP_NOJIT=1` | run the DSP on the interpreter even where the JIT is built |

## 7. Limits

- No disc drive: the CD servo registers are accepted but nothing is read from
  a disc.
- Snapshots (`savevm`) are not supported: the board's devices carry no
  VM state.
- The CDJ-400 is a different architecture from the other decks, so it builds
  as its own `qemu-system-m68k`.

## 8. The CDJ-800MK2 on the same board

The CDJ-800MK2 (v2.10, `800MK2.HEX`) is an MCF5249 ThreadX deck with the
CDJ-400's boot code, so it runs on this board with the differences set as
machine properties (`players/cdj800mk2/model.conf`, `MODEL_MAIN_MACHINE_OPTS`):

| Property | CDJ-400 (default) | CDJ-800MK2 |
|---|---|---|
| `sdram-base`, `-m` | `0x31000000`, 32 MB | `0x30000000`, 8 MB |
| `flash-size` (`MODEL_FLASH_SIZE`) | 2 MB | 1 MB |
| `fpga-base` | `0xC0000000` | `0xC0000000` |
| `usb-chip` | on (TD242LP on CS3) | off |
| `dsp-chip` | on (DSP56371 on the QSPI bus) | on (the firmware downloads three bootstrap stages over QSPI and waits on DSPDREQ) |
| `rx-words` | 12 | 10 |
| `tx-words` | 57 | 49 |
| `gpio-high` | none | `0x0000020040000000`: GPIO_READ bit 30 and GPIO1_READ `+0xB2` bit 1, the loader's two position sensors, read as high |
| `carriage-bit`, `-ms`, `-fall`, `-rise` | no carriage | bit 41 (the `+0xB2` sensor), 200 ms, drive words `0x20` / `0x60` |

`scripts/firmware/c400_decode.py` decodes both updates: it takes the flash
size, finds `COPY_INFORMATION` itself (`0xAFFC4` here) and checks the ID the
deck's name gives. The 800MK2's update has no firmware download; bring the
file (`./setup.sh --model cdj800mk2 --firmware 800MK2.HEX`).

The deck boots, the ThreadX scheduler reaches its idle loop, it sends 49-word
panel frames, which the FPGA stand-in passes on, and the display settles on
` NO DISC `. Two things the firmware tests on the way there, both answered by
the board:

- The start-up check downloads three bootstrap blocks (`0x3005C7A4`) to the
  DSP over QSPI and, after each, reads MBAR2 `+0xB3` bit 7 (DSPDREQ), wanting
  high, low, high. With no DSP the check fails and the error screen `E-8303`
  (then `E-6002`) comes up; with `dsp-chip=on` it passes.
- The loader's homing sequence (`0x3000F2B8`) drives a carriage with the FPGA
  word at `+0x18` and watches two position sensors, GPIO_READ bit 30 and
  `+0xB2` bit 1. At rest both read high. Writing `0x20` must make the second
  one fall within two seconds, `0x60` must make it rise again, and any other
  value stops the carriage; if the sensor does not follow, the firmware reports
  error `E-9101`. Without a disc it then settles on `NO DISC`.

What the firmware does on those buses is what `CDJ400_FPGA_TRACE`, `CDJ400_QSPI_LOG` and `CDJ400_GPIO_LOG` record:

- MAIN configures the FPGA over the QSPI bus: the first bytes after the idle
  `0xFF`s are the Xilinx sync word `AA 99 55 66` and its configuration
  commands, sent with the command words `0x8F00`, `0x8E00` and `0x4F00`; the
  bytes after the sync word are a Xilinx configuration bitstream.
- The panel link has the CDJ-400's register layout with shorter transfers:
  MAIN writes `0x0004` to `+0x0000`, reads ten words from `+0x000A` (the
  CDJ-400's packet is twelve), writes `0x0002` to `+0x0000`, then writes
  forty-nine words (98 bytes; the CDJ-400's frame is 114) to `+0x0008`, over
  and over. `+0x001C` is read as a status and `+0x001E` once, as the FPGA
  version.
- The ThreadX idle loop is `tst.l 0x30089C94 / beq` at `0x3007E8AC`; the timer
  interrupt stub is at `0x300004E0`.

The panel's key bits (RX bytes 14 and 15) decode at `0x30016E60` into a
16-bit mask at `0x3063C464`: byte 14 `0x80`/`0x40`/`0x20`/`0x10`/`0x08`/`0x04`/
`0x02`/`0x01` give `0x0200`/`0x0800`/`0x2000`/`0x0400`/`0x0002`/`0x0001`/
`0x8000`/`0x4000`, byte 15 `0x01` and `0x02` give `0x0100` and `0x1000`. All
ten arrive in the mask when pressed through the key socket (`off:val:dur_ms`
with `off` 14 or 15), but with no disc none changes the display, so which
physical key each one is needs a loaded disc or the front-panel layout.

The display is twelve text cells, multiplexed over the 49 words: the panel
task fills six groups of eight words (five display words, then three more)
and ends with one word. The five words of a group are the five columns of two
cells, the glyph bits of one cell in the high bit of each 2-bit pair and the
other cell's in the low bit; the glyphs come from a 10-byte-a-glyph font at
`0x3003AFF8` indexed by ASCII code. The firmware's text buffer is
`0x30602140` (twelve bytes); the `E-` error screen builds it at `0x30030144`
onwards from the error code in `0x305F98CE..0x305F98D1`. The key bits come from
panel bytes 14 and 15 (see the decode at `0x30016E60`).
