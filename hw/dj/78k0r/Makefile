# SPDX-License-Identifier: GPL-2.0-or-later
# Out-of-tree build of the tests, the disassembler and the offline runner:
#   make -C hw/dj/78k0r O=~/build/78k0r check
O      ?= $(HOME)/build/78k0r
CC     ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter
CFLAGS += -std=gnu11 -I.

CORE   = k0r_core.c k0r_exec.c k0r_decode.c k0r_kx3.c k0r_kx3_sfr.c
OBJS   = $(patsubst %.c,$(O)/%.o,$(CORE))
HDRS   = $(wildcard *.h) ../common/fpga_window.h ../common/serial_flash.h
TESTS  = $(O)/decode_test $(O)/exec_test $(O)/kx3_test

all: $(O)/k0rrun $(O)/k0rdis $(O)/format_check $(TESTS)

$(O):
	mkdir -p $(O)

$(O)/%.o: %.c $(HDRS) | $(O)
	$(CC) $(CFLAGS) -c $< -o $@

$(O)/k0rrun: k0rrun.c $(OBJS) $(HDRS) | $(O)
	$(CC) $(CFLAGS) $(filter-out %.h,$^) -o $@

$(O)/k0rdis: k0rdis.c $(OBJS) | $(O)
	$(CC) $(CFLAGS) $^ -o $@

$(O)/%: tests/%.c $(OBJS) $(HDRS) | $(O)
	$(CC) $(CFLAGS) $(filter-out %.h,$^) -o $@

check: $(TESTS) $(O)/k0rrun
	$(O)/decode_test
	$(O)/exec_test
	$(O)/kx3_test
	python3 tests/test_window.py $(O)

clean:
	rm -rf $(O)

.PHONY: all check clean
