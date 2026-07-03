#!/bin/bash
# Generate WireGuard key pairs for all nodes.
# Run once. Save the output — you need both private and public keys.
# Private keys go in each node's [Interface] section.
# Public keys go in all OTHER nodes' [Peer] sections.

set -euo pipefail

OUTDIR="$(dirname "$0")/keys"
mkdir -p "$OUTDIR"

for NODE in guard middle exit registry; do
    PRIV="$OUTDIR/${NODE}.private"
    PUB="$OUTDIR/${NODE}.public"

    wg genkey | tee "$PRIV" | wg pubkey > "$PUB"
    chmod 600 "$PRIV"

    echo "=== $NODE ==="
    echo "  PrivateKey: $(cat "$PRIV")"
    echo "  PublicKey:  $(cat "$PUB")"
    echo ""
done

echo "Keys saved to $OUTDIR/"
echo "Next: fill in the public IPs in wireguard/*.conf.template, then rename to *.conf"
