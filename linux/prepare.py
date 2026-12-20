# SPDX-License-Identifier: GPL-2.0-or-later
"""The firmware steps of a Linux player, as firmware/run.py runs them
(firmware/recipes.tbl):

  python -m linux.prepare decrypt <container> <kernel> --key <keyfile> <update> <Image>
      the vendor kernel Image out of the update: <container> is the module of
      linux/unpack/ that opens it, <kernel> where the Image is in the
      decrypted image (MODEL_LINUX_KERNEL, "<file in the image>:<file in that
      tar.gz>", or "<image in the image>:<file in it>:<file in that tar.gz>"
      for an update that carries the player's image inside its own, or one
      file of the image taken as it is, such as a FIT image holding the
      kernel and its initramfs)
  python -m linux.prepare kernel_payload <Image> <outdir>
      its initramfs.cpio, and kernel.config when the Image carries one, into
      <outdir>; the Image is deleted once they are out
  python -m linux.prepare rootfs <container> --key <keyfile> <update> <initramfs.cpio> <part>...
      the player's root file system as one newc archive, for a player whose
      update carries it as file system images rather than in its kernel:
      each <part> (MODEL_LINUX_ROOTFS) is "<file in the image>:<dir>", a
      cramfs image (.cramfs), a squashfs image (.sfs) or a tar.gz unpacked
      at <dir> in the order given
  python -m linux.prepare bootlogo <container> <kernel> --key <keyfile> <update> <bootlogo.ppm>
      the boot logo built into the vendor kernel, a uImage at <kernel> in the
      decrypted image (MODEL_LINUX_KERNEL), as a binary PPM
  python -m linux.prepare mcu <container> --key <keyfile> <update> <outdir> <file>...
      the sub-MCUs' firmware images (MODEL_MCU), files of the decrypted
      image, into <outdir> under their own names
"""

import os
import posixpath
import shutil
import stat
import sys
import tarfile

from .cpio import Writer
from .unpack import KeyMismatch, atcfw, cramfs, iso9660, kernel_payload, open_image, squashfs


def decrypt(container, kernel, keyfile, upd, out):
    *iso_paths, tar_path = kernel.split(":")
    image = _open_update(container, keyfile, upd)
    if not iso_paths:
        with open(out, "wb") as dest:
            shutil.copyfileobj(iso9660.member(image, tar_path), dest, 1 << 20)
        print("%s: %d bytes, from %s" % (os.path.basename(out), os.path.getsize(out), kernel))
        return
    for iso_path in iso_paths[:-1]:
        image = iso9660.member(image, iso_path)
    member = iso9660.member(image, iso_paths[-1])
    # Newer updates wrap the kernel tarball in a signed GCM container; its
    # key comes from the player's own updater, a file beside it here.
    member = atcfw.plain_tarball(member, lambda: iso9660.member(image, "Updater"))
    with tarfile.open(fileobj=member, mode="r|gz") as tar:
        for entry in tar:
            if entry.isfile() and entry.name.lstrip("./") == tar_path:
                with open(out, "wb") as dest:
                    shutil.copyfileobj(tar.extractfile(entry), dest, 1 << 20)
                print("%s: %d bytes, from %s" % (os.path.basename(out), entry.size, kernel))
                return
    raise SystemExit("%s holds no %s" % (iso_paths[-1], tar_path))


def mcu(container, keyfile, upd, outdir, names):
    """The sub-MCUs' firmware images, files of the decrypted update, into outdir."""
    image = _open_update(container, keyfile, upd)
    for name in names:
        try:
            member = iso9660.member(image, name)
        except KeyError as e:
            raise SystemExit(e.args[0])
        out = os.path.join(outdir, posixpath.basename(name))
        with open(out, "wb") as dest:
            shutil.copyfileobj(member, dest, 1 << 20)
        print("%s: %d bytes, from %s" % (os.path.basename(out), os.path.getsize(out), name))


# The updates opened so far, so that the steps of one install, run in one
# process, open and key-check the update once.
_opened = {}


def _open_update(container, keyfile, upd):
    """The decrypted image of the update file `upd`, opened on first use and
    kept open for the steps after it."""
    key = (container, keyfile, os.path.abspath(upd))
    if key in _opened:
        return _opened[key]
    f = open(upd, "rb")
    try:
        iso = open_image(container, f, keyfile)
    except KeyMismatch as e:
        f.close()
        raise SystemExit(str(e))
    print("key matches %s" % os.path.basename(upd))
    _opened[key] = iso
    return iso


IMAGES = {".cramfs": cramfs, ".sfs": squashfs}


def _add_image(w, entries, at):
    for path, mode, payload in entries:
        name = at.rstrip("/") + path
        if stat.S_ISDIR(mode):
            w.dir(name, stat.S_IMODE(mode))
        elif stat.S_ISREG(mode):
            w.file(name, payload, stat.S_IMODE(mode))
        elif stat.S_ISLNK(mode):
            w.symlink(name, payload.decode("utf-8"))
        else:
            w.node(name, mode, payload or (0, 0))


def _add_tar(w, f, at):
    with tarfile.open(fileobj=f, mode="r|gz") as tar:
        for entry in tar:
            name = posixpath.normpath(posixpath.join(at, entry.name))
            if entry.isdir():
                w.dir(name, entry.mode)
            elif entry.isfile():
                w.file(name, tar.extractfile(entry).read(), entry.mode)
            elif entry.issym():
                w.symlink(name, entry.linkname)
            elif entry.ischr() or entry.isblk():
                w.node(name, (stat.S_IFCHR if entry.ischr() else stat.S_IFBLK) | entry.mode,
                       (entry.devmajor, entry.devminor))
            else:
                raise SystemExit("%s: %s is not a file, a directory, a symbolic link or a device" % (at, entry.name))


def rootfs(container, keyfile, upd, out, parts):
    iso = _open_update(container, keyfile, upd)
    with open(out, "wb") as dest:
        w = Writer(dest)
        for part in parts:
            member, at = part.rsplit(":", 1)
            data = iso9660.member(iso, member)
            image = IMAGES.get(posixpath.splitext(member)[1])
            if image:
                _add_image(w, image.entries(data.read()), at)
            else:
                _add_tar(w, data, at)
            print("%s: unpacked at %s" % (member, at))
        w.close()
    print("%s: %d bytes" % (os.path.basename(out), os.path.getsize(out)))


def bootlogo(container, kernel, keyfile, upd, out):
    iso = _open_update(container, keyfile, upd)
    logo = kernel_payload.boot_logo(iso9660.member(iso, kernel).read())
    if not logo:
        raise SystemExit("%s holds no boot logo" % kernel)
    width, height, rgb = logo
    with open(out, "wb") as dest:
        dest.write(b"P6\n%d %d\n255\n" % (width, height) + rgb)
    print("%s: %dx%d, from %s" % (os.path.basename(out), width, height, kernel))


def payload(image, outdir):
    config, cpio = os.path.join(outdir, "kernel.config"), os.path.join(outdir, "initramfs.cpio")
    found = kernel_payload.extract(image, config, cpio)
    if cpio not in found:
        raise SystemExit("%s: no gzip stream holding %s" % (image, os.path.basename(cpio)))
    # The embedded kernel.config is only hash-checked downstream; the guest
    # build takes its configuration from linux/kernel/. Some vendor kernels
    # (CDJ-3000X from v1.70) carry no config, which is allowed.
    for path in (config, cpio):
        if path in found:
            print("%s: %d bytes, from %s+0x%x" % (os.path.basename(path), os.path.getsize(path),
                                                 os.path.basename(image), found[path]))
    os.remove(image)


def main(argv):
    if argv[:1] == ["decrypt"] and len(argv) == 7 and argv[3] == "--key":
        decrypt(argv[1], argv[2], argv[4], argv[5], argv[6])
    elif argv[:1] == ["kernel_payload"] and len(argv) == 3:
        payload(argv[1], argv[2])
    elif argv[:1] == ["rootfs"] and len(argv) >= 7 and argv[2] == "--key":
        rootfs(argv[1], argv[3], argv[4], argv[5], argv[6:])
    elif argv[:1] == ["bootlogo"] and len(argv) == 7 and argv[3] == "--key":
        bootlogo(argv[1], argv[2], argv[4], argv[5], argv[6])
    elif argv[:1] == ["mcu"] and len(argv) >= 7 and argv[2] == "--key":
        mcu(argv[1], argv[3], argv[4], argv[5], argv[6:])
    else:
        sys.stderr.write(__doc__[__doc__.index("  python"):])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
