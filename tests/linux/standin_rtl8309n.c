/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * The stand-in's rtl8309n kind on the host, for tests/linux/test_standin_rtl8309n.py:
 * the MII requests the player's driver makes, from stdin.
 *
 *   row <name> <path> <kind> <args...>   the switch's table row
 *   w <phy> <reg> <value>                SIOCSMIIREG
 *   r <phy> <reg>                        SIOCGMIIREG: the value in hex, or "err"
 *   mac <6 bytes>                        a frame from that address
 */
#include <stdarg.h>
#include <stdlib.h>

#include "../../linux/standin/kinds/rtl8309n.c"

int standin_arg(const StandinRow *row, const char *key, char *buf, size_t len)
{
    size_t klen = strlen(key);

    for (const char *p = row->args; *p; ) {
        size_t n = strcspn(p, " ");

        if (n > klen && !strncmp(p, key, klen) && p[klen] == '=') {
            snprintf(buf, len, "%.*s", (int)(n - klen - 1), p + klen + 1);
            return 1;
        }
        p += n;
        p += strspn(p, " ");
    }
    return 0;
}

int main(void)
{
    static StandinRow row;
    char line[512];

    while (fgets(line, sizeof(line), stdin)) {
        MiiReq m = {0};
        unsigned phy, reg, val = 0;
        int n = 0;

        line[strcspn(line, "\n")] = 0;
        if (!strncmp(line, "row ", 4)) {
            sscanf(line + 4, "%31s %63s %15s %n", row.name, row.path, row.kind, &n);
            snprintf(row.args, sizeof(row.args), "%s", line + 4 + n);
            continue;
        }
        if (!strncmp(line, "mac ", 4)) {
            uint8_t mac[6];

            sscanf(line + 4, "%hhx %hhx %hhx %hhx %hhx %hhx", &mac[0], &mac[1], &mac[2], &mac[3], &mac[4], &mac[5]);
            learn(mac, -1);
            continue;
        }
        if (sscanf(line + 1, "%i %i %i", &phy, &reg, &val) < 2) {
            continue;
        }
        snprintf(m.name, sizeof(m.name), "%s", row.path);
        m.phy_id = phy;
        m.reg_num = reg;
        m.val_in = val;
        if (standin_rtl8309n.mii(&row, line[0] == 'w' ? SIOCSMIIREG : SIOCGMIIREG, &m) < 0) {
            puts("err");
        } else if (line[0] == 'r') {
            printf("%04x\n", m.val_out);
        }
        fflush(stdout);
    }
    return 0;
}
