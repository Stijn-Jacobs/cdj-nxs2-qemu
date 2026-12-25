! SPDX-License-Identifier: GPL-2.0-or-later
!
! Draws the overview strip again for a new beat grid, for the CDJ-2000NXS2
! display firmware (SH7269, SH-2A, big-endian). The strip is drawn when a
! track loads, which can be before its beat grid arrives, and the firmware
! never redraws it for a new grid alone: gui_gridstrip.s's markers would stand
! where the previous track's phrases were. A hook in the grid builder, once it
! has taken a new grid, that sets the firmware's own flag for a redraw.
!
! r0-r7 are clobbered.

        .text
        .global gridnew
gridnew:
        mov.l   redraw,r1
        mov     #1,r0
        rts
        mov.l   r0,@r1

        .p2align 2
redraw: .long   0x0e592d8c              ! the strip's redraw flag
