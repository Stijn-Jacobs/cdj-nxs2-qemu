# CDJ-400 service manual: agent reference

Digest of the Pioneer CDJ-400 service manual (order no. **RRV3679**, Nov. 2007,
91 pages; types KUCXJ, WYXJ5, TLFXJ), read from `400ServiceManual.pdf`
(ManualsLib copy). Viewer page numbers are offset by +3 from the printed
manual page numbers (**p.N** below notes PDF page / printed page where relevant).
Firmware-side findings live in [cdj400.md](cdj400.md) and
`scripts/dev/ghidra/cdj400-annotations.json`.

---

## 1. Hardware at a glance

### 1.1 Main ICs (pp. 53–60, 88–90)

| Ref | Part | Role | Assy |
|---|---|---|---|
| `IC114` | `SCF5249VM140` | MAIN CPU (Freescale ColdFire MCF5249, 140 MHz) | MAIN |
| `IC101` | `DYW1763` (`S29AL016D70TFI010`) | 2 MB (16 Mbit) 16-bit NOR Flash on CS0 | MAIN |
| `IC102` | `K4S561632H-UC75` | 32 MB (256 Mbit) 16-bit SDRAM (`CLK_70M`, 70 MHz bus) | MAIN |
| `IC105` | `DSPC56371AF180` | Audio DSP (Freescale DSP56371, 180 MHz) | MAIN |
| `IC106` | `XC3S50-4VQG100C` | Xilinx Spartan-3 FPGA (50k gates) on CS1 | MAIN |
| `IC113` | `TDOTG242-0F0C8` | TransDimension TD242LP Dual-Port USB OTG on CS3 | MAIN |
| `IC103` | `PCM1742KE` | 24-bit Stereo Audio DAC (fed by DSP56371) | MAIN |
| `IC502` | `TC94A15FG` | Toshiba CD Servo / EFM DSP | MAIN |
| `IC503` | `BD7956FS` | BTL CD Servo Driver | MAIN |
| `IC504` | `NJM2903M` | Comparator (`TCOUNT`) | MAIN |
| `IC112` | `BU4230G` | MAIN Reset IC (3.0 V) | MAIN |
| `IC1100` | `PEG482A8` | Panel / Display MCU | PNLB |
| `IC1101` | `BU4242G` | Panel Reset IC (4.2 V) | PNLB |
| `IC1105` | `R5523N001B` | USB-A VBUS power switch (`USBPE` / `USBPFLG`) | PNLB |
| `V1101` | `DEL1064` | FL (VFD) Indicator Tube (12-char dot matrix + segments) | PNLB |
| `IC1701` | `GP1S94` | Jog touch photo-interrupter (`TCH`) | TCHB |

### 1.2 Other MAIN & REGB ICs (pp. 88, 90)

| Ref | Part | Role |
|---|---|---|
| `IC104` | `MM1562FF` | Regulator |
| `IC107` | `NJM4580MD` | Audio output op-amp (Lch/Rch) |
| `IC108, IC110` | `BD00KA5WFP` | LDO regulators |
| `IC109, IC111, IC117` | `TC7W04FU` / `TC7SU04FU` | Inverters / clock buffers |
| `IC116` | `MM1561JF` | Regulator |
| `IC118` | `TC7SH04FUS1` | Single inverter |
| `IC119, IC120, IC505` | `NJM2872BF05` / `NJM2872BF33` | 5.0 V / 3.3 V LDOs |
| `IC1901` | `BD9300FV` | DC-DC converter |
| `IC1902–IC1904` | `BD9305AFVM` | DC-DC converters |
| `IC1905` | `BD9306AFVM` | DC-DC converter |

### 1.3 Crystals (pp. 73, 88–89)

| Ref | Frequency | Use | Assy |
|---|---|---|---|
| `X101` | `16.9 MHz` (16.9344 MHz, `VSS1084`) | MAIN CPU / Audio / Servo clock reference | MAIN |
| `X102` | `6 MHz` (`VSS1210`) | TD242LP USB OTG (`IC113`) | MAIN |
| `X1101` | `15.975 MHz` (`DSS1166`) | Panel MCU (`IC1100`) | PNLB |

### 1.4 PCB Assemblies (PDF p. 18 / printed p. 15)

| Assembly | Part No. | Contents |
|---|---|---|
| `MAIN ASSY` | `DWG1652` | MCF5249, Flash, SDRAM, DSP56371, FPGA, TD242LP, DAC, Servo |
| `PNLB ASSY` | `DWX2756` | Panel MCU `IC1100`, FL tube `V1101`, keys, LEDs, tempo VR `VR1100`, USB-A `JA1101` |
| `JACB ASSY` | `DWX2759` | Analog/digital/control jacks, rear USB-B `JA1504` |
| `JOGB ASSY` | `DWX2760` | Jog encoder (`SEDS-7573`) |
| `TCHB ASSY` | `DWX2761` | Jog touch sensor (`IC1701`) |
| `SLMB ASSY` | `DWS1404` | Slot-in mechanism switches (`S1801`, `S1802`) |
| `CNCT ASSY` | `DWX2762` | Interconnect (`S2002` slide switch) |
| `REGB ASSY` | `DWR1442` | DC-DC regulators |
| `SW POWER SUPPLY` | `DWR1443` | AC/DC SMPS |

---

## 2. Key Signal Interconnects (PDF pp. 53–60)

- **Bus & Memory:**
  - `CS0` → Flash ROM `IC101` (`S29AL016D`, `XCSFLASH`).
  - `SDRAM_CS1` → SDRAM `IC102` (`K4S561632H`, `XCSSDRAM`, `XWESDRAM`, `CLK_70M`).
  - `CS1` (GPIO58) → FPGA `IC106` (`XC3S50`).
  - `CS3` → USB OTG `IC113` (`TDOTG242` / TD242LP `USBCS`, `USBIRQ`, `USBRST`).
- **Audio DSP (`IC105` DSP56371) & FPGA (`IC106` XC3S50):**
  - Programs for both Audio DSP and FPGA are stored inside MAIN flash and downloaded at power-on (PDF p. 31).
  - Signals: `QSPISCK`, `QSPISO`, `DSPSIN`, `XDSPCS`, `DSPRST`, `DSPDREQ`, `FPGASCLK`, `FPGALRCK`, `FPGASDATA`, `SRVSCLK`, `BCK`.
  - `IC106` sends `DATAL1`/`DATAR1` to `IC105` ESAI0 `SDI0`/`SDI1`
    (pins 80/1), and `DATAL2`/`DATAR2` to `SDI2`/`SDI3` (pins 4/5).
    `VALID` goes to ESAI1 `SDI0` (pin 59). The MAIN `PLAY` signal
    drives DSP `PF10` (pin 23).
- **Panel Link (`MAIN CN103` ↔ `PNLB CN1108`):**
  - Serial lines: `TXD`, `RXD`, `SCLK`, `DISPRESET` (`TSCLK`/`TSI`/`TSO`/`TSCS` in waveform labels, PDF p. 73).
  - Jog quadrature `JOG1`/`JOG2`, touch `TCH`, USB-A host lines `USBA_P`/`USBA_N`, `USBPE`, `USBPFLG`.

---

## 3. Power-On Sequence (PDF p. 26 / printed p. 23)

1. **Reset Root 1 (MAIN):** `IC112` (`BU4230G`) → `IC114` (MAIN MPU) → `IC106` (FPGA pin 72) → `IC105` (DSP pin 47) + DSP program download → `IC502` (Servo DSP pin 90).
2. **Reset Root 2 (Display):** `IC1101` (`BU4242G`) → `IC1100` (Display MCU pin 12) → shows `"POWER ON"` (stored in Display MCU) → starts serial communication with MAIN MPU.
3. **CD Drive Init:** Inside switch check → Laser Diode ON → focus/tracking offset → spindle kick & focus sweep → CLV servo → TOC read.

---

## 4. Service Modes & Factory Settings (PDF pp. 27–34 / printed pp. 24–31)

- **Display Check mode:** Hold **TIME MODE** + **RELOOP/EXIT** (with TEMPO slider off ±max, PDF p. 27); exercises all keys, FL segments (`1G`–`15G`), and LEDs (table on PDF p. 28, FL diagram on PDF p. 29).
- **Jog Load Check:** PDF p. 30.
- **Version Check mode:** Hold **RELOOP/EXIT** for ~10s at power-on (PDF p. 31) — cycles MAIN, Display, DSP, and FPGA versions; pressing **JOG MODE** inspects up to 16 stored error logs (PDF p. 32).
- **Clear Error Logs & User Settings:** Power on while holding **BACK** + **USB** (PDF p. 32). Defaults:
  - `AUTO CUE`: OFF (`-60 dB`)
  - `TIME MODE`: REMAIN
  - `JOG MODE`: VINYL
  - `MASTER TEMPO`: OFF
  - `TEMPO RANGE`: ±10%
  - `JOG illumination pattern`: Pattern 1
  - `MIDI channel`: Channel 1
- **Updating Mode:** Power on into updater with FAT USB stick containing `CDJ400.HEX` (PDF p. 31).

---

## 5. Error Codes (PDF p. 32 / printed p. 29)

| Code | Name | Cause |
|---|---|---|
| `E-6002` | `DSP PROGRAM DOWNLOAD ERROR` | Program could not be written to `IC105` DSP56371 |
| `E-7201` | `TOC READ ERROR` (`26`) | Disc TOC could not be read |
| `E-8301` | `PLAYER ERROR` (Startup) | `12` seek fail, `15` address read fail, `22` focus fail, `91` inner track fail |
| `E-8302` | `PLAYER ERROR` (Playback) | `12` / `15` / `22` during play |
| `E-8303` | `PLAYER ERROR` (Buffer) | `99` abnormality writing to buffer |
| `E-8304` | `MP3 DECODE ERROR` | MP3 decoding error |
| `E-8305` | `DATA FORMAT ERROR` | Non-MP3 data format |
| `E-8709` | `COMMUNICATION ERROR` | Serial communication between Display MCU (`IC1100`) and MAIN MPU (`IC114`) failed |
| `E-9101` | `MECHANICAL TIME OUT` (`90`) | Slot-in loading mechanism timeout |
