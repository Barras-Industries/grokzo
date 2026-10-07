#!/usr/bin/env bash
# Create a small Debian 13 VM for Grokzo on a Proxmox VE host (run ON the Proxmox host as root).
#
#   ./create-vm.sh <vmid> <ssh-public-key-file> [storage] [bridge]
#
# Result: Debian 13 (trixie) cloud image, 2 vCPU, 2 GB RAM, 20 GB disk, DHCP on the bridge, the given SSH key for
# user "grokzo", Docker + compose plugin installed by cloud-init, unattended security upgrades on, no root login.
# Then on the VM: clone Grokzo, create .env, `docker compose -f deploy/compose.tunnel.yml up -d --build`.
set -euo pipefail

VMID=${1:?vmid}
KEY=${2:?ssh public key file}
STORAGE=${3:-local-lvm}
BRIDGE=${4:-vmbr0}
NAME=grokzo
IMG_URL=https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2
SUMS_URL=https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS
CACHE=/var/lib/vz/template/cache
SNIPPETS=/var/lib/vz/snippets

if qm status "$VMID" >/dev/null 2>&1; then
  echo "VM $VMID already exists; refusing to touch it" >&2
  exit 1
fi
mkdir -p "$CACHE" "$SNIPPETS"
IMG="$CACHE/debian-13-genericcloud-amd64.qcow2"
if [ ! -f "$IMG" ]; then
  curl -fsSL -o "$IMG.part" "$IMG_URL"
  curl -fsSL "$SUMS_URL" | grep ' debian-13-genericcloud-amd64.qcow2$' | sed "s#  .*#  $IMG.part#" | sha512sum -c -
  mv "$IMG.part" "$IMG"
fi

cat > "$SNIPPETS/grokzo-user.yaml" <<EOF
#cloud-config
hostname: grokzo
users:
  - name: grokzo
    groups: [sudo, docker]
    shell: /bin/bash
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
    ssh_authorized_keys:
      - $(cat "$KEY")
disable_root: true
ssh_pwauth: false
package_update: true
package_upgrade: true
packages: [docker.io, docker-compose, docker-buildx, git, unattended-upgrades, qemu-guest-agent, sqlite3]
runcmd:
  - systemctl enable --now docker qemu-guest-agent unattended-upgrades
  - usermod -aG docker grokzo
EOF

qm create "$VMID" --name "$NAME" --memory 2048 --cores 2 --cpu host --ostype l26 \
  --net0 "virtio,bridge=$BRIDGE" --scsihw virtio-scsi-single --agent enabled=1 \
  --serial0 socket --vga serial0 --onboot 1 --tags grokzo
qm importdisk "$VMID" "$IMG" "$STORAGE" >/dev/null
qm set "$VMID" --scsi0 "$STORAGE:vm-$VMID-disk-0,discard=on,ssd=1" --boot order=scsi0 \
  --ide2 "$STORAGE:cloudinit" --ipconfig0 ip=dhcp --cicustom "user=local:snippets/grokzo-user.yaml"
qm resize "$VMID" scsi0 20G
qm start "$VMID"
echo "VM $VMID started. IP (once the guest agent is up):"
for _ in $(seq 1 60); do
  ip=$(qm guest cmd "$VMID" network-get-interfaces 2>/dev/null \
    | grep -oE '"ip-address" *: *"(192|10|172)\.[0-9.]+"' | head -1 | grep -oE '[0-9.]+$' || true)
  [ -n "$ip" ] && { echo "$ip"; exit 0; }
  sleep 5
done
echo "guest agent not up yet; check the Proxmox UI" >&2
