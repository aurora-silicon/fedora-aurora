# Plymouth carries

This carries Plymouth 26.134.222 on Fedora 44 and Fedora 45
with nonblocking terminal input, script keyboard lifetime and SDR display handoff fixes. Fedora's subpackage names and existing patches are
retained. Build with `scripts/build-rpm plymouth` on Fedora aarch64.

The terminal open path requests `O_NONBLOCK` and then clears it. Both the
event-loop readiness notification and `ply_buffer_append_from_fd()`'s poll
can become stale before the subsequent read. Reading from the separate
nonblocking input descriptor lets the handler return when that happens.
The buffer helper already ignores `EAGAIN` without appending data.
The existing descriptor remains blocking for output, including direct
writes from the text display. Reasserting raw mode alone would still
leave a race between changing termios and reading.

`0001-ply-terminal-Keep-terminal-input-nonblocking.patch` contains the
production change. `test-terminal-input.c` is the same PTY regression
submitted with the upstream patch. The release predates upstream's Meson
test harness, so `%check` builds it against the newly built libraries.
It covers empty input, input consumed after readiness, a console reset
between readiness and reading, a partial canonical line, a subsequent
complete line, and close/reopen cleanup. It requires no physical console.

## Source provenance

- [Fedora 45 packaging, commit 790078d](https://src.fedoraproject.org/rpms/plymouth/tree/790078d)
  provides the spec, charge theme descriptor and two existing patches.
  Both Fedora 44 and Fedora 45 build it as `6%{?dist}.aurora5`. Fedora 44
  must not go back to 24.004.60: the published Fedora 44 repository already
  carries 26.134.222-6, and an older build would never install on update.
- [Plymouth 26.134.222](https://gitlab.freedesktop.org/plymouth/plymouth/-/tree/1aacf818fd5d1b6a7695546eb08fcbc46893dd0b)
  is pinned by commit and archive SHA-256 in `sources.json`. The archive
  also matches Fedora's published SHA-512.
- [Terminal open and raw-mode handling](https://gitlab.freedesktop.org/plymouth/plymouth/-/blob/1aacf818fd5d1b6a7695546eb08fcbc46893dd0b/src/libply-splash-core/ply-terminal.c),
  [keyboard reads](https://gitlab.freedesktop.org/plymouth/plymouth/-/blob/1aacf818fd5d1b6a7695546eb08fcbc46893dd0b/src/libply-splash-core/ply-keyboard.c),
  and [buffer reads](https://gitlab.freedesktop.org/plymouth/plymouth/-/blob/1aacf818fd5d1b6a7695546eb08fcbc46893dd0b/src/libply/ply-buffer.c)
  define the affected path. The sources are GPL-2.0-or-later.

## Splash start ordering

`0001-systemd-units-Start-plymouthd-without-waiting-for-coldplug.patch`
orders `plymouth-start.service` after `systemd-udevd.service` and
`dracut-pre-trigger.service` instead of `systemd-udev-trigger.service`.
A systemd drop-in cannot do this: drop-ins can add ordering dependencies
but cannot remove one. The `systemd-udev-trigger.service` ordering dates
from plymouth commit aaad73c3, when plymouthd read an empty udev queue as
"coldplug complete". Plymouth 26's device manager no longer reads the
queue. It adds renderers from udev add events and falls back after
`DeviceTimeout`. With aurora-platform's `91aurora-early-kms`, which
coldplugs the display in dracut's pre-trigger hook, a J700 draws the
splash at 3.0 s instead of 3.65 s.

## Equivalent distribution carries

ALARM and NixOS carry the same terminal and keyboard-lifetime patches in
one Plymouth recipe each. They run the PTY regression and native lifecycle
fixtures against their built libraries and require the lifetime capability
from theme 1-4. Rebuild the distribution's initramfs after installation.

Retire the carry once the distribution package includes an upstream
fix that guarantees nonblocking terminal keyboard reads.

## Script splash renderer removal

The carry also fixes keyboard lifetime during renderer removal on Fedora 44
and 45, both on 26.134.222. See
[KEYBOARD-LIFETIME.md](KEYBOARD-LIFETIME.md) for the cause, source provenance,
regression checks, package dependency, and rollback requirements.

## SDR display handoff

The DRM renderer draws SDR pixels. Legacy `drmModeSetCrtc()` changes the
framebuffer and mode but leaves connector `HDR_OUTPUT_METADATA` and
`Colorspace` intact. A compositor may drop DRM master before closing its
file, so a driver's last-close cleanup cannot guarantee SDR for the next
client. This applies to reboot, shutdown and a VT handoff alike.

`0002-drm-Reset-inherited-HDR-connector-state-before-SDR.patch` clears the
HDR blob and restores the Default colorspace in one blocking atomic commit
before setting Plymouth's scanout buffer. Only the connectors attached to
that head are touched, including clones. A failed reset leaves scanout for
a later retry. Drivers without atomic support retain the legacy path;
outputs without these properties require no colour commit. Each activation
marks scanout for reset so a returning splash checks the current state.
The compositor remains responsible for restoring its own HDR state when it
next takes control.

`test-drm-sdr.c` includes the production renderer and mocks the libdrm
boundary. It checks that no SDR framebuffer is presented while either
inherited property remains set, that cloned connectors reset together, and
that unrelated properties and connectors remain unchanged. It also tests
SDR redraws, missing properties, legacy drivers, allocation/query/commit
failures and retry. It needs no DRM device. `%check` runs it alongside the
terminal regression. Rebuild the initramfs after installing the carry so
early boot uses the same renderer.

The fix changes the renderer, not the theme, service ordering or Mutter's
colour policy. Physical brightness, DCP firmware state and HDR restoration
after login still require testing on the affected display.

## Damage-only flushes

`0003-drm-Flush-only-the-damaged-areas.patch` passes the rectangles that
`flush_head()` copied to `drmModeDirtyFB()` instead of the whole buffer.
Plymouth draws into the scan-out buffer and asks the driver to flush it on
every redraw. With the whole buffer as the clip, a driver that copies damage
to the hardware framebuffer (simpledrm, the splash's device until the
display driver binds) copies the whole screen for each spinner frame. The
clips are merged into their bounding box past 16 rectangles, and the whole
buffer is still flushed after the scan-out buffer is set again. Upstream
main has the same full-buffer flush.

Measured on a J616s (3456x2234 boot framebuffer, same kernel and command
line, `sched_switch` traced from boot): on simpledrm plymouthd spent a
median 18 ms of CPU per frame and drew about 30 frames per second; with
the patch 0.55 ms per frame, with no frame gap over 40 ms. Drivers without
a dirty callback (appledrm) are unaffected: `drmModeDirtyFB()` returns
`ENOSYS` once and Plymouth stops calling it.

`test-drm-damage.c` runs `flush_head()` against a mocked DRM device: one
sprite gives one clip of its size, separate areas are each covered, more
than 16 areas are merged and still covered, an unchanged frame flushes
nothing, and a scan-out reset flushes the whole buffer. It fails on the
unpatched renderer.

## Displays that refuse XRGB8888

Plymouth's frame buffers are XRGB8888. The external outputs of M4 Pro and
M4 Max take ARGB8888 but not XRGB8888. The device still accepts the frame
buffer, because the built-in panel can show it, and only the mode set on the
external output fails. Plymouth tried again on every redraw, and the monitor
showed neither the splash nor the passphrase prompt.

`0013-drm-Fall-back-to-ARGB8888-where-XRGB8888-can-t-be-sc.patch` adds an
ARGB8888 frame buffer for the same memory when the mode set is refused with
`EINVAL`, and copies every pixel to it as opaque. Outputs that take XRGB8888
keep it. Upstream main has the same fault.

`test-drm-argb.c` runs `flush_head()` against a mocked DRM device that
refuses XRGB8888, both formats, or the caller. It fails on the unpatched
renderer: nothing is shown. It also checks that no frame has see-through
pixels and that no frame buffer is left behind.
