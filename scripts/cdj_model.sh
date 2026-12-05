# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced, not run. Loads a model profile from models/<id>.conf into MODEL_*
# variables, so the firmware and launch scripts carry no model specifics.
#
#   cdj_model_load [id]   id defaults to $CDJ_MODEL, else cdj2000nxs2
#   cdj_model_list        the ids that have a profile

CDJ_MODELS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../models" && pwd)"

cdj_model_list() {
    local f
    for f in "$CDJ_MODELS_DIR"/*.conf; do
        f="${f##*/}"
        printf '%s\n' "${f%.conf}"
    done
}

cdj_model_load() {
    local id="${1:-${CDJ_MODEL:-cdj2000nxs2}}"
    local f="$CDJ_MODELS_DIR/$id.conf"

    if [ ! -f "$f" ]; then
        echo "unknown model '$id'; known: $(cdj_model_list | tr '\n' ' ')" >&2
        return 1
    fi
    # Clear the previous profile so an unset field cannot leak across models.
    unset MODEL_TITLE MODEL_FAMILY MODEL_MAIN_MACHINE MODEL_GUI_MACHINE MODEL_EXTRACT \
          MODEL_FW_VERSION MODEL_UPD MODEL_UPD_SHA256 MODEL_MAIN_SECTION \
          MODEL_GUI_SECTION MODEL_MAIN_LZSS MODEL_FW_STEPS MODEL_EXPECTED \
          MODEL_LAUNCH MODEL_DISPLAY_UPD MODEL_DSP_IDLE MODEL_DSP_IDLE_KNOB MODEL_DSP_ISR_FAST \
          MODEL_DSP_RETURN_AT MODEL_DSP_GEN_ARGS MODEL_DSP_SUPPLEMENT_ARGS MODEL_DSP_LEFTOVER_ARGS \
          MODEL_PLATFORM MODEL_LINUX_FAMILY MODEL_CONTAINER MODEL_KEY MODEL_LINUX_KERNEL \
          MODEL_GUEST_ARCH MODEL_GUEST_MEM MODEL_GUEST_SMP MODEL_PLAYER MODEL_PLAYER_UNIT \
          MODEL_STANDINS MODEL_SCREEN MODEL_USB
    # A checkout with core.autocrlf can give the profile CRLF endings; a
    # value ending in a carriage return would name no machine.
    # shellcheck source=/dev/null
    . <(tr -d '\r' < "$f")
    local required="MODEL_TITLE MODEL_MAIN_MACHINE MODEL_EXTRACT MODEL_FW_VERSION
                    MODEL_UPD MODEL_UPD_SHA256 MODEL_MAIN_SECTION MODEL_MAIN_LZSS MODEL_FW_STEPS"
    if [ "${MODEL_PLATFORM:-sh}" = linux ]; then
        # The family's settings first, then the profile again: its own fields win.
        local family="$CDJ_MODELS_DIR/../linux/families/${MODEL_LINUX_FAMILY:-}/family.conf"
        if [ ! -f "$family" ]; then
            echo "model profile $f: no Linux family '${MODEL_LINUX_FAMILY:-}' in linux/families/" >&2
            return 1
        fi
        # shellcheck source=/dev/null
        . <(tr -d '\r' < "$family")
        # shellcheck source=/dev/null
        . <(tr -d '\r' < "$f")
        required="MODEL_TITLE MODEL_LINUX_FAMILY MODEL_EXTRACT MODEL_FW_VERSION MODEL_UPD
                  MODEL_UPD_SHA256 MODEL_CONTAINER MODEL_LINUX_KERNEL MODEL_FW_STEPS
                  MODEL_GUEST_ARCH MODEL_PLAYER MODEL_PLAYER_UNIT"
    fi
    MODEL_ID="$id"
    local v
    for v in $required; do
        if [ -z "${!v:-}" ]; then
            echo "model profile $f does not set $v" >&2
            return 1
        fi
    done
}
