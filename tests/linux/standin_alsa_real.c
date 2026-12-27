/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Stand-in for libasound under standin_alsa: one real card, number 0, with one
 * device, and PCMs whose handle is the name they were opened by, with a
 * channel count in their hw params (0 for any), that cannot be linked (as
 * alsa-lib's null PCM).
 */
#include <stdlib.h>
#include <string.h>

int snd_card_next(int *card)
{
    *card = *card < 0 ? 0 : -1;
    return 0;
}

int snd_ctl_open(void **ctl, const char *name, int mode)
{
    static char handle;

    *ctl = &handle;
    return 0;
}

int snd_ctl_close(void *ctl)
{
    return 0;
}

int snd_ctl_card_info(void *ctl, void *info)
{
    memset(info, 0, 376);
    strcpy((char *)info + 8, "Real");
    strcpy((char *)info + 40, "Real card");
    return 0;
}

int snd_ctl_pcm_next_device(void *ctl, int *device)
{
    *device = *device < 0 ? 0 : -1;
    return 0;
}

/* libasound's list for a machine with the one real card: the null device, in its own string form. */
int snd_device_name_hint(int card, const char *iface, void ***hints)
{
    char **list = malloc(2 * sizeof(*list));

    list[0] = strdup("NAMEnull|DESCDiscard all samples");
    list[1] = NULL;
    *hints = (void **)list;
    return 0;
}

int snd_pcm_open(void **pcm, const char *name, int stream, int mode)
{
    char *handle = calloc(1, 64);

    strncpy(handle, name, 63);
    *pcm = handle;
    return 0;
}

int snd_pcm_hw_params_any(void *pcm, void *params)
{
    *(unsigned *)params = 0;
    return 0;
}

int snd_pcm_hw_params_set_channels(void *pcm, void *params, unsigned channels)
{
    *(unsigned *)params = channels;
    return 0;
}

int snd_pcm_close(void *pcm)
{
    free(pcm);
    return 0;
}

int snd_pcm_link(void *pcm1, void *pcm2)
{
    return -38;
}
