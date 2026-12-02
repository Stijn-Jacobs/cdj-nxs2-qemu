# SPDX-License-Identifier: GPL-2.0-or-later
# Sourced, not run. Loads a model profile from models/<id>.conf into MODEL_*
# variables, so the firmware and launch scripts carry no model specifics.
#
#   cdj_model_load [id]   id defaults to $CDJ_MODEL, else cdj2000nxs2
#   cdj_model_list        the ids that have a profile
#   cdj_model_foreign_boards
#                         one line "<arch> <board> [common file ...]" per board
#                         whose MAIN runs on a QEMU target other than sh4/sh4eb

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
    unset MODEL_TITLE MODEL_MAIN_MACHINE MODEL_MAIN_ARCH MODEL_MAIN_BOOT MODEL_MAIN_FLASH MODEL_MAIN_COMMON \
          MODEL_GUI_MACHINE MODEL_EXTRACT MODEL_FW_VERSION MODEL_UPD MODEL_UPD_SHA256 \
          MODEL_MAIN_SECTION MODEL_GUI_SECTION MODEL_MAIN_LZSS MODEL_MAIN_BASE \
          MODEL_UPDATE_WINDOW_END MODEL_FW_STEPS MODEL_EXPECTED MODEL_KERNEL \
          MODEL_LAUNCH MODEL_APP_FACE MODEL_IDLE_S MODEL_LOAD_STEPS \
          MODEL_DISPLAY_UPD MODEL_DSP_IDLE MODEL_DSP_IDLE_KNOB MODEL_DSP_ISR_FAST \
          MODEL_DSP_RETURN_AT MODEL_DSP_GEN_ARGS MODEL_DSP_SUPPLEMENT_ARGS MODEL_DSP_LEFTOVER_ARGS
    # A checkout with core.autocrlf can give the profile CRLF endings; a
    # value ending in a carriage return would name no machine.
    # shellcheck source=/dev/null
    . <(tr -d '\r' < "$f")
    MODEL_ID="$id"
    local v
    for v in MODEL_TITLE MODEL_MAIN_MACHINE MODEL_EXTRACT MODEL_FW_VERSION \
             MODEL_UPD MODEL_UPD_SHA256 MODEL_MAIN_SECTION MODEL_MAIN_LZSS \
             MODEL_FW_STEPS; do
        if [ -z "${!v:-}" ]; then
            echo "model profile $f does not set $v" >&2
            return 1
        fi
    done
}

# A board for another QEMU target (MODEL_MAIN_ARCH) is not built from
# hw/sh4/cdj/: install_machine.sh copies hw/cdj/boards/<MODEL_MAIN_MACHINE>/
# whole into the target's hw/<arch>/<board>/, with the hw/cdj/common/ files
# named in MODEL_MAIN_COMMON beside it. Each board is listed once, however many
# profiles boot it.
cdj_model_foreign_boards() {
    local id
    for id in $(cdj_model_list); do
        (
            cdj_model_load "$id" >/dev/null 2>&1 || exit 0
            case "${MODEL_MAIN_ARCH:-sh4}" in sh4 | sh4eb) exit 0 ;; esac
            # shellcheck disable=SC2086  # one line: the list may span several
            set -- ${MODEL_MAIN_COMMON:-}
            printf '%s %s %s\n' "$MODEL_MAIN_ARCH" "$MODEL_MAIN_MACHINE" "$*"
        )
    done | awk '!seen[$2]++'
}
