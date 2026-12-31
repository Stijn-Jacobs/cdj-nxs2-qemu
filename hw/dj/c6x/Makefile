# SPDX-License-Identifier: GPL-2.0-or-later
# Out-of-tree build: make -C hw/dj/c6x O=~/build/c6x
# Builds the core library objects, the offline runner and the decode check tool.
O      ?= $(HOME)/build/c6x
CC     ?= gcc
# -O3 is ~25% faster than -O2 on the interpreter.
CFLAGS ?= -O3 -g -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers
# No FP contraction: the DSP's float results must be IEEE-exact per operation.
CFLAGS += -std=gnu11 -I. -ffp-contract=off -frounding-math -pthread
# C66X_JIT_AUTO's defaults: the generator in this tree, the core library it loads
CFLAGS += -DC66X_JIT_TOOLS=\"$(abspath tools)\" -DC66X_JIT_LIBDIR=\"$(O)\"

# The core loads its JIT module through GModule, so the standalone tools need
# glib explicitly (QEMU already pulls it in).
GLIB_CFLAGS := $(shell pkg-config --cflags gmodule-2.0 2>/dev/null)
GLIB_LIBS   := $(shell pkg-config --libs gmodule-2.0 2>/dev/null)
CFLAGS += $(GLIB_CFLAGS)
# Winsock, for c6747run's links.
ifneq ($(findstring mingw,$(shell $(CC) -dumpmachine)),)
SOCK_LIBS = -lws2_32
endif
SRC     = $(abspath .)

CORE    = c66x_decode.c c66x_image.c c66x_ais.c c66x_core.c c66x_mem.c c66x_exec.c c66x_step.c c66x_jit.c c66x_native.c c66x_native_play.c c66x_native_engine.c c66x_native_ring.c c66x_native_levels.c c66x_native_phase.c c66x_native_fft.c c66x_native_vocoder.c c66x_native_c6747.c
CORE_O  = $(patsubst %.c,$(O)/%.o,$(CORE))
HDRS    = $(wildcard *.h binutils/*.h)

# libc66x.so is the core tools/dsp_jitgen.py describes packets with: it must be
# rebuilt with the core, or the generator plans against an older one.
all: $(O)/c6xdis $(O)/c6xrun $(O)/c6747run $(O)/pcm_rate $(O)/c6xreplay $(O)/libc66x.so

$(O):
	mkdir -p $(O)

$(O)/%.o: %.c $(HDRS) | $(O)
	$(CC) $(CFLAGS) -c $< -o $@

$(O)/c6xdis: tools/c6xdis.c $(O)/c66x_decode.o $(O)/c66x_image.o | $(O)
	$(CC) $(CFLAGS) $^ -o $@

# SoC models, linked when present.
SOC_SRC = $(filter-out soc_uhpi.c,$(wildcard soc_*.c))
SOC_O   = $(patsubst %.c,$(O)/%.o,$(SOC_SRC))

# The scripted MAIN peer for corpus replay, when present.
PEER_SRC = $(wildcard peer_*.c)
PEER_O   = $(patsubst %.c,$(O)/%.o,$(PEER_SRC))

$(O)/c6xrun: c6xrun.c $(CORE_O) $(SOC_O) $(PEER_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

# A C6747-class DSP booted from a TI AIS image (raw, or in gzip'd S-records).
# Its EDMA3 is the C6747 decks' model.
$(O)/c6747run: c6747run.c soc_uhpi.c soc_aisboot.c soc_gpio.c ../c67x/dsp_edma3.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) -I../c67x $^ -o $@ -lm -lz -lpthread $(GLIB_LIBS) $(SOCK_LIBS)

# Players at one sample rate for a DSP at a higher one. The core's arithmetic changes
# the rounding mode; this does not, and without that promise the compiler makes no
# vectors of its sums.
$(O)/pcm_rate.o: CFLAGS += -fno-rounding-math
$(O)/pcm_rate: pcm_rate_link.c $(O)/pcm_rate.o | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(SOCK_LIBS)

# Re-runs a c66x_record_open log with no SoC: the core's benchmark and oracle.
$(O)/c6xreplay: c6xreplay.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

# The core as a shared library, for tools/dsp_jitgen.py (ctypes): the generator
# asks the real decoder for every packet it compiles.
$(O)/libc66x.so: $(CORE) $(HDRS) | $(O)
	$(CC) $(CFLAGS) -fPIC -shared $(CORE) -o $@ -lm $(GLIB_LIBS)

TIC6X ?= $(HOME)/opt/tic6x/bin/tic6x-elf-

CORE_TESTS = pipeline sploop_irq idle brchain splexit mmio mp3 resv rs idleirq xstall wlat memord splmem stall splexit16 splsweep

$(O)/core_%.bin: tests/core_%.s | $(O)
	$(TIC6X)as -mlittle-endian -march=c674x $< -o $(O)/core_$*.o
	$(TIC6X)objcopy -O binary -j .text $(O)/core_$*.o $@

$(O)/core_test: tests/core_test.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

core-test: $(O)/core_test $(patsubst %,$(O)/core_%.bin,$(CORE_TESTS))
	$(O)/core_test $(O)/core_pipeline.bin $(O)/core_sploop_irq.bin $(O)/core_idle.bin \
	    $$($(TIC6X)nm $(O)/core_idle.o | awk '$$3 == "poll" { print $$1 }') \
	    $(O)/core_brchain.bin $(O)/core_splexit.bin $(O)/core_mmio.bin \
	    $(O)/core_mp3.bin $(O)/core_resv.bin $(O)/core_rs.bin \
	    $(O)/core_idleirq.bin $$($(TIC6X)nm $(O)/core_idleirq.o | awk '$$3 == "poll" { print $$1 }') \
	    $(O)/core_xstall.bin $(O)/core_wlat.bin $(O)/core_memord.bin $(O)/core_splmem.bin $(O)/core_stall.bin \
	    $(O)/core_splexit16.bin
	$(O)/core_test --splsweep $(O)/core_splsweep.bin

$(O)/ext_test: tests/ext_test.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

ext-test: $(O)/ext_test
	$(O)/ext_test

# The DSP program MAIN ships, from the default player's extract.
MAIN_UNPACKED = $(firstword $(wildcard ../../../extract/main_unpacked.bin ../../../../extract/main_unpacked.bin))

$(O)/native_test: tests/native_test.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

native-test: $(O)/native_test
	$(O)/native_test $(MAIN_UNPACKED)

# A mixer program's wait loops, natively and interpreted: WAIT_RAM is the RAM a DSP profile kept of the
# running program, its address and the loops, as in "ram_1.bin 0x11803400 1181d348:1181d360:11".
$(O)/wait_test: tests/wait_test.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

wait-test: $(O)/wait_test
	$(O)/wait_test $(WAIT_RAM)

$(O)/fft_test: tests/fft_test.c $(CORE_O) | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm $(GLIB_LIBS)

# the same with the native FFT's portable loops in place of SSE2
$(O)/fft_test_scalar: tests/fft_test.c $(filter-out $(O)/c66x_native_fft.o,$(CORE_O)) c66x_native_fft.c | $(O)
	$(CC) $(CFLAGS) -U__SSE2__ $^ -o $@ -lm $(GLIB_LIBS)

fft-test: $(O)/fft_test $(O)/fft_test_scalar
	$(O)/fft_test $(MAIN_UNPACKED)
	$(O)/fft_test_scalar $(MAIN_UNPACKED)

copy-burst-test:
	CC="$(CC)" python3 tests/test_jit_copy_burst.py

$(O)/pcm_rate_test: tests/pcm_rate_test.c $(O)/pcm_rate.o | $(O)
	$(CC) $(CFLAGS) $^ -o $@ -lm

pcm-rate-test: $(O)/pcm_rate_test $(O)/pcm_rate
	$(O)/pcm_rate_test
	python3 tests/test_pcm_rate_link.py $(O)

# c6747run's linked SPI master, looped back through a scripted MIXER_CONT.
c6747-spilink-test: $(O)/c6747run
	python3 tests/test_c6747_spilink.py $(O) $(TIC6X)

# The thread that sends for -spithread: the order over two sockets, and its end
# with a peer that reads and with one that does not.
link-writer-test: $(O)/link_writer_test
	$(O)/link_writer_test

$(O)/link_writer_test: tests/link_writer_test.c link_writer.h host_sock.h | $(O)
	$(CC) $(CFLAGS) -I. $< -o $@ -lpthread $(SOCK_LIBS)

# c6747run's UHPI host, played by a script that boots a three-section program.
c6747-hpilink-test: $(O)/c6747run
	python3 tests/test_c6747_hpilink.py $(O) $(TIC6X)
	python3 tests/test_c6747_hpiahead.py $(O)

# The UHPI's address registers alone, one and two; needs no TI tool.
uhpi-test: | $(O)
	$(CC) $(CFLAGS) tests/uhpi_test.c soc_uhpi.c -o $(O)/uhpi_test $(SOCK_LIBS)
	$(O)/uhpi_test

# c6747run's -record and -replay, over the same program and host.
c6747-replay-test: $(O)/c6747run
	python3 tests/test_c6747_replay.py $(O) $(TIC6X)

# The interrupt selector's reset values, over a program the test encodes itself.
c6747-intmux-test: $(O)/c6747run
	python3 tests/test_c6747_intmux.py $(O)
.PHONY: c6747-intmux-test

# c6747run's boot ROM, driven by a script that plays the master MCU.
c6747-aisboot-test: $(O)/c6747run
	python3 tests/test_c6747_aisboot.py $(O) $(TIC6X)
	python3 tests/test_c6747_horizon_links.py $(O)
	python3 tests/test_c6747_aiscue.py $(O)
	python3 tests/test_c6747_wclk.py $(O)

# A double-precision source read late, interpreted and from a compiled module.
jit-dpread-test: $(O)/libc66x.so
	CC="$(CC)" python3 tests/test_jit_dpread.py $(O) $(TIC6X)

m1: $(O)/c6xdis
	python3 tools/c1_m1diff.py $(O)/c6xdis $(MAIN_UNPACKED)

clean:
	rm -rf $(O)

# c6747run's -pcmlink lane options, over a program that passes McASP0's words through,
# and the data delay that program sets.
c6747-pcmlanes-test: $(O)/c6747run
	python3 tests/test_c6747_pcmlanes.py $(O) $(TIC6X)
	python3 tests/test_c6747_datdly.py $(O) $(TIC6X)

# c6747run's -pcmlink with a sender that connects and stays quiet a while.
c6747-pcmquiet-test: $(O)/c6747run
	python3 tests/test_c6747_pcmquiet.py $(O) $(TIC6X)

# The player's sound late, one deck of it paused, and all of it stopped, at the
# launcher's own wait.
c6747-pcmlate-test: $(O)/c6747run
	python3 tests/test_c6747_pcmlate.py $(O) $(TIC6X)

# A quiet sender while a UHPI host reads: it is answered though the core waits.
c6747-hpipcm-test: $(O)/c6747run
	python3 tests/test_c6747_hpipcm.py $(O) $(TIC6X)

# The host with its words of the DSP's L2 in shared memory.
c6747-hpishare-test: $(O)/c6747run $(O)/hpishare_host
	python3 tests/test_c6747_hpishare.py $(O) $(TIC6X)

$(O)/hpishare_host: tests/hpishare_host.c soc_hpishare.h host_sock.h | $(O)
	$(CC) $(CFLAGS) $< -o $@ $(SOCK_LIBS)

# c6747run's -spiflash and -window, over a program the test encodes itself.
c6747-window-test: $(O)/c6747run
	python3 tests/test_c6747_window.py $(O)

# The same with a listener that stops reading; needs no assembler.
c6747-pcmstall-test: $(O)/c6747run
	python3 tests/test_c6747_pcmstall.py $(O)

# The same with a sender that stands still for a moment and then sends all of it at once; needs no assembler.
c6747-pcmburst-test: $(O)/c6747run
	python3 tests/test_c6747_pcmburst.py $(O)

# c6747run's -pollskip loop search, over the mixer programs in MIXER_CONT_UCOM_IMAGE
# and MIXER_BIN_XZ_IMAGE when they are given.
c6747-pollskip-test: $(O)/c6747run
	python3 tests/test_c6747_pollskip.py $(O)

# A program that waits for an input pin: the runner sleeps until its boot master sends something.
c6747-pinwait-test: $(O)/c6747run
	python3 tests/test_c6747_pinwait.py $(O)

.PHONY: all m1 core-test ext-test native-test wait-test fft-test copy-burst-test jit-dpread-test c6747-pcmlate-test c6747-spilink-test link-writer-test c6747-hpilink-test uhpi-test c6747-replay-test c6747-aisboot-test c6747-pcmlanes-test c6747-pcmquiet-test c6747-pcmstall-test c6747-hpipcm-test c6747-hpishare-test c6747-pcmburst-test c6747-pollskip-test c6747-pinwait-test c6747-window-test pcm-rate-test clean
