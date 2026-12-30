#!/bin/sh
# Builds a VM directory from an Android system image that the SDK has installed.
#
#   ./setup.sh VM_DIR [IMAGE_DIR]
#
# The system and vendor images are APFS clones, so they take no extra space.
# Only the AOSP arm64 image for API 35 has been tested:
#   sdkmanager "system-images;android-35;default;arm64-v8a" emulator platform-tools
set -e
VM=$1
SDK=${ANDROID_HOME:-$HOME/Library/Android/sdk}
IMG=${2:-$SDK/system-images/android-35/default/arm64-v8a}
die() { echo "setup: $*" >&2; exit 1; }
[ -n "$VM" ] || die "usage: ./setup.sh VM_DIR [IMAGE_DIR]"
[ -e "$VM" ] && die "$VM already exists"
[ -f "$IMG/kernel-ranchu" ] || die "no system image in $IMG
install one with: sdkmanager \"system-images;android-35;default;arm64-v8a\" emulator platform-tools"
[ -x "$SDK/platform-tools/mke2fs" ] || die "platform-tools is missing from $SDK"
[ -f "$HOME/.android/adbkey.pub" ] || "$SDK/platform-tools/adb" start-server || die "adb has no key yet; run adb once"

mkdir -p "$VM"
gzip -dc "$IMG/kernel-ranchu" > "$VM/Image"
cp "$IMG/ramdisk.img" "$VM/ramdisk.img"
cp -c "$IMG/system.img" "$VM/system.img"
cp -c "$IMG/vendor.img" "$VM/vendor.img"
cp -c "$IMG/encryptionkey.img" "$VM/metadata.img"
for disk in userdata:6g cache:66m; do
    file=$VM/${disk%:*}.img
    mkfile -n "${disk#*:}" "$file"
    MKE2FS_CONFIG=$SDK/platform-tools/mke2fs.conf "$SDK/platform-tools/mke2fs" -q -t ext4 -b 4096 -I 256 "$file"
done

{
    # The same boot properties the stock emulator passes, less those for devices bloodsim lacks.
    cat <<PROPS
androidboot.hardware = "ranchu"
androidboot.hardware.gltransport = "pipe"
androidboot.hardware.vulkan = "ranchu"
androidboot.opengles.version = "196608"
androidboot.dalvik.vm.heapsize = "576m"
androidboot.debug.hwui.renderer = "skiagl"
androidboot.debug.sf.nobootanimation = "1"
androidboot.logcat = "-f/dev/null"
androidboot.qemu = "1"
androidboot.qemu.avd_name = "bloodsim"
androidboot.qemu.cpuvulkan.version = "4206592"
androidboot.qemu.gltransport.drawFlushInterval = "800"
androidboot.qemu.gltransport.name = "pipe"
androidboot.qemu.settings.system.screen_off_timeout = "2147483647"
androidboot.qemu.skin = "1080x2400"
androidboot.qemu.virtiowifi = "1"
androidboot.qemu.vsync = "60"
androidboot.serialno = "BLOODSIM"
androidboot.veritymode = "enforcing"
androidboot.boot_devices = "a003600.virtio_mmio"
PROPS
    sed -n 's/^param: "\(androidboot[^=]*\)=\(.*\)"$/\1 = "\2"/p' "$IMG/VerifiedBootParams.textproto"
    # Lets this Mac's adb in without a prompt. The key stays in the VM directory.
    printf 'androidboot.qemu.adb.pubkey = "%s"\n' "$(cat "$HOME/.android/adbkey.pub")"
} > "$VM/bootconfig.txt"
# SME and SVE state makes every context switch in the guest slower, and Android apps rarely use either.
echo "8250.nr_uarts=1 console=ttynull loop.max_part=7 printk.devkmsg=on bootconfig mac80211_hwsim.radios=0 arm64.nosme arm64.nosve" > "$VM/cmdline.txt"
echo "setup: $VM is ready; start it with: out/bloodsim $VM"
