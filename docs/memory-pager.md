# Test the dynamic memory pager

Installing `aurora-memory-pager` selects a different swap policy on the next
boot. The daemon manages encrypted swapfiles under pressure. The package
also disables Fedora's generated zram0 swap so that zswap never writes
compressed pages back to that device. Other swap entries in fstab remain
in effect. The package is separate from the platform metapackage.

Before installing, save work and check free space on the filesystem
containing `/var/swap`. The default policy leaves the larger of 2 GiB or
10% free. Allow space above that floor for the workload. On an unencrypted
filesystem the Fedora build requires a temporary dm-crypt mapping and will
refuse to add swap if it cannot create one. Check that loop and dm-crypt
are available.

Install the RPM with DNF and reboot. Avoid starting the unit by hand on a
busy system because it conflicts with the existing zram swap unit. Keep
`zram-generator-defaults` installed for rollback.

## Verify the running policy

```sh
systemctl is-enabled aurora-pagerd.service
systemctl is-active aurora-pagerd.service
aurora-pagerd check --json
aurora-pagerd status --json
swapon --show --bytes
cat /sys/module/zswap/parameters/enabled
cat /sys/module/zswap/parameters/compressor
cat /proc/sys/vm/swappiness
```

Expect no active zram0 and, at idle on a new installation, no managed
files. The service asks systemd to load the optional compression modules
before probing `/proc/crypto`. The Apple driver is called `apple-wkdm` and
registers the compressor `wkdm`. A kernel without it can use `zstd` or `lz4`. Check
the active compressor above. When zswap is configured, the default
swappiness is 180. Kernels without backingless zswap need an active swap
area before zswap can store pages.

On a test machine, increase memory use gradually while watching
`aurora-pagerd status --json`, `swapon --show` and
`journalctl -fu aurora-pagerd.service`. Check that the first 1 GiB file
appears, then that later files grow in 2 GiB and 4 GiB steps as needed.
Confirm the files are on encrypted storage or use dm-crypt mappings.
Stop if swap cannot grow, the desktop stalls or the free-space floor
is reached. Check the kernel and audit logs for errors and denials.

After releasing the load, allow at least 180 seconds of normal pressure.
The daemon releases the newest file first when RAM has enough headroom.
Check the file count and the grow and shrink counters in the status output.

## Return to Fedora's zram policy

Close memory-intensive applications and allow the pager to release its
files. Remove `aurora-memory-pager` with DNF and reboot. Check
`swapon --show` for the previous configuration. Disabling only the service
leaves the zram-generator drop-in installed. Never delete an active swapfile.
