# SPDX-License-Identifier: GPL-2.0-or-later
# Out-of-tree build of the JPU and VEU unit test: make -C hw/cdj/boards/nxs2/tests O=~/build/nxs2
O      ?= $(HOME)/build/nxs2
CC     ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra
CFLAGS += -std=gnu11 -I..

$(O):
	mkdir -p $(O)

$(O)/jpu_codec_test: jpu_codec_test.c jpu_fixtures.h ../jpu_codec.c ../jpu_codec.h \
                     ../veu_xform.c ../veu_xform.h | $(O)
	$(CC) $(CFLAGS) jpu_codec_test.c ../jpu_codec.c ../veu_xform.c -o $@ -lm

check: $(O)/jpu_codec_test
	$(O)/jpu_codec_test

clean:
	rm -rf $(O)

.PHONY: check clean
