# Starting Linux without U-Boot and GRUB

`aurora-direct-boot` lets Stage 2 load the kernel, initramfs and device tree from the ESP and start
Linux itself. It is off until you enable it:

```sh
sudo dnf install aurora-direct-boot
sudo systemctl enable --now aurora-direct-boot.service
```

`systemctl disable --now` or removing the package ends it.

There is no boot menu in such a start and no EFI runtime in Linux. `sudo aurora-direct-boot menu`
makes the next start go through GRUB and show its menu.

## When a start is direct

Stage 1 takes an image named in `aura-try` once, so every direct start has to be allowed anew. The
service does that at a clean shutdown, with the kernel and options of GRUB's default entry. That
default can come from `custom.cfg`, `GRUB_DEFAULT` or `grubenv`; if it does not name an entry in
`/boot/loader/entries`, the next start goes through GRUB. Nothing runs at the start.

| This start | The next one |
| --- | --- |
| good: a user, not root, was logged in for two minutes; then a clean restart or power-off | direct |
| a hang, a power cut or a shutdown before it was good | GRUB, with its menu |
| a power cut after it was good | GRUB |
| a kernel or an entry was chosen with `grub2-reboot`, or the menu was asked for | GRUB |
| a Stage 2 update is waiting, for example the device trees of a new kernel | GRUB, which sets up the usual trial. The start after that is the trial, through GRUB too, and then they are direct again |
| `update-aura` is still at work during the shutdown | GRUB |
| an offline update ("Restart and update") is due | GRUB |
| a Stage 2 trial is set up or not committed yet | that trial, or GRUB |
| a Stage 2 trial failed | GRUB, until `sudo update-aura --retry` succeeds or a later update is committed |
| two direct starts in a row with the same files ended in a hang or a power cut | GRUB, until the files change or `aurora-direct-boot retry` |
| the Mac has another device tree for some firmware: MacBook Air (M2, M3), Mac mini (M2), 13-inch MacBook Pro (M2) | GRUB, always: only Stage 2 can choose the right one |
| a stage takes signed files only (`SECBOOT=enforce`) | GRUB: files on the ESP carry no signature |

`aurora-direct-boot status` and `journalctl -u aurora-direct-boot` say why.

## Files

The ESP needs about 85 MB for `aurora/direct/` and `m1n1/boot-direct.bin`. The configured Stage 2 is
never changed. Direct starts use the same lines of `/etc/aura.conf` as it does.

`/etc/sysconfig/aurora-direct-boot` can name another Stage 2 for direct starts: one built with
`NO_DISPLAY=1` starts sooner on a Mac without a built-in display, since Linux lights the displays
itself.
