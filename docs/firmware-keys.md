# Bringing your player's key

[Front page](../README.md) › [Documentation](README.md) › Bringing your player's key

The newer players' firmware updates are **encrypted**. Like the firmware
itself, the key is **not included** and never will be: it belongs to the
player, and you supply it from a unit you own. The emulator reads it only while
it unpacks the update, and never copies or stores it.

This page explains which players need a key, what the key file looks like, and
how to give it to setup. It does **not** distribute any key, and the method of
reading a key off a specific unit is left to its owner — this project treats the
key purely as something you provide.

> Use this only with firmware you are entitled to run, on hardware you own, for
> your own interoperability. Keep the key file on your own machine. Never share
> it, and never share a decrypted image — doing either defeats the point and is
> not something this project supports.

## Which players need a key

| players | family | container | key file? |
|---|---|---|---|
| CDJ-3000, CDJ-3000X, CDJ-1500X, OPUS-QUAD, OMNIS-DUO, XDJ-AZ | RK3399 / RK3566 | `luks1_iso` | yes |
| XDJ-RX, XDJ-RX2, XDJ-RX3, XDJ-RR, XDJ-XZ, DJS-1000, TORAIZ SP-16 | i.MX6 | `aescbc_sector_iso` | yes |
| every SH-based CDJ/XDJ (CDJ-2000NXS2, XDJ-700, …) | SH | — | no (plain `.UPD`) |

The SH players' updates are not encrypted, so they need only the `.UPD` file
(see [setup](setup.md)). The container a model uses is `MODEL_CONTAINER` in its
`players/<id>/model.conf`.

## What the key file is

A plain file. Its format depends on the container:

- **`luks1_iso`** (RK players). The update's payload is a LUKS1 volume. The key
  file is **the passphrase of a key slot, exactly as `cryptsetup --key-file`
  reads it** — the whole file, every byte including any trailing newline, counts.
  A file holding the volume's **64-byte master key** works too. (Some of these
  updates put a decoy LUKS header first, whose slots no passphrase opens; the
  tool skips past it to the real one.)
- **`aescbc_sector_iso`** (i.MX6 players). AES-256-CBC over the image sectors.
  The key is the **first 31 bytes of the key file's first line**, NUL-padded to
  32 bytes. So a one-line file with the key on it is enough; anything after the
  first newline is ignored.

In both cases the tool **verifies** the key by decrypting the start of the image
and checking it is a real filesystem; a wrong key fails fast with a clear
"does not decrypt / key does not open it" message rather than producing garbage.

## Giving the key to setup

During `./setup.sh`, the firmware step asks for your update file and, for an
encrypted player, the key file. Non-interactively:

```
./setup.sh --firmware <your-update.UPD> --key <your-key-file>
```

or straight to the firmware tool:

```
python -m launcher firmware --model <id> --key <your-key-file> <your-update.UPD>
```

The key is read while the update is unpacked and is **not** copied or stored
anywhere; the temporary folder that briefly holds decrypted firmware is removed
when unpacking finishes (or if it fails). Decrypting an encrypted update needs
Python's `cryptography` package (setup prints the exact `pip install` line if it
is missing); the rest of the launcher needs only the standard library.

## Keeping it private

- The key file stays on your machine. Do not commit it, put it in the repo, or
  attach it to an issue — the project never wants a key, and `.gitignore` is not
  a safety net you should rely on.
- A decrypted image is as sensitive as the key. Don't share one.
- If you are packaging or scripting setup, pass the key by a path the user
  controls; never bake a key into a script, an image, or a CI secret that ends
  up published.
