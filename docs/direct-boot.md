# Starting Linux without U-Boot and GRUB

`aurora-direct-boot` lets Stage 2 load the kernel, initramfs and device tree from the ESP and start
Linux itself. It is off until you enable it:

```sh
sudo dnf install aurora-direct-boot
sudo systemctl enable --now aurora-direct-boot.service aurora-direct-boot-good.path
```

There is no boot menu in such a start and no EFI runtime in Linux. `sudo aurora-direct-boot menu`
makes the next start go through GRUB and show its menu.

## When a start is direct

Stage 1 takes an image named in `aura-try` once, so every direct start has to be allowed anew. The
service does that at a clean shutdown, with the kernel and options of GRUB's default entry.

| This start | The next one |
| --- | --- |
| good: someone was logged in for two minutes, then a clean shutdown | direct |
| hang, power cut, or a shutdown before it was good | GRUB |
| a kernel or an entry was chosen with `grub2-reboot`, or the menu was asked for | GRUB |
| a Stage 2 update is waiting | GRUB, and the update is installed there as usual |
| an offline update ("Restart and update") is due | GRUB |
| a Stage 2 trial is set up or not committed yet | that trial, or GRUB |
| two direct starts in a row with the same files did not reach Linux | GRUB, until the files change or `aurora-direct-boot retry` |
| a stage takes signed files only (`SECBOOT=enforce`) | GRUB: files on the ESP carry no signature |

`aurora-direct-boot status` and `journalctl -u aurora-direct-boot` say why.

## Files

The ESP needs about 85 MB for `aurora/direct/` and `m1n1/boot-direct.bin`. The configured Stage 2 is
never changed. Direct starts use the same lines of `/etc/aura.conf` as it does, and the device tree it
would take for this Mac and its firmware.

`/etc/sysconfig/aurora-direct-boot` can name another Stage 2 for direct starts: one built with
`NO_DISPLAY=1` starts sooner on a Mac without a built-in display, since Linux lights the displays
itself.
