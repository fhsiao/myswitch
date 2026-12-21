#!/usr/bin/env bash
# Diagnose and fix "x509: certificate signed by unknown authority" in Colima
# when a company TLS proxy (Zscaler) re-signs HTTPS traffic.
# Safe to run more than once.
set -uo pipefail

TEST_HOST="${TEST_HOST:-registry-1.docker.io}"
# Company CAs seen in the proxy chain. -c matches substrings, so
# "Fidelity Trusted ZIA" also matches "Fidelity Trusted ZIA (t)".
CA_NAMES=("FICA Root" "FICA Intermediate" "Fidelity Trusted ZIA")

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
BUNDLE="$WORK/fmr-bundle.pem"
: > "$BUNDLE"

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    OK: %s\n' "$*"; }
bad()  { printf '    PROBLEM: %s\n' "$*"; }

subjects() {  # print subject + expiry of every cert in a PEM file
  awk '/BEGIN CERT/{n++; f=sprintf("%s/s-%03d.pem",d,n)} f{print > f} /END CERT/{close(f); f=""}' d="$WORK" "$1"
  for c in "$WORK"/s-*.pem; do
    [ -e "$c" ] || continue
    printf '    - %s | expires %s\n' \
      "$(openssl x509 -in "$c" -noout -subject 2>/dev/null | sed 's/^subject= *//')" \
      "$(openssl x509 -in "$c" -noout -enddate 2>/dev/null | cut -d= -f2)"
    rm -f "$c"
  done
}

# --- 1. Colima running? -------------------------------------------------------
say "Checking Colima"
if colima status >/dev/null 2>&1; then ok "Colima is running"; else
  bad "Colima is not running. Run: colima start"; exit 1; fi

# --- 2. Find the company CAs on the Mac --------------------------------------
say "Looking for company CA certificates in your keychains"
for name in "${CA_NAMES[@]}"; do
  security find-certificate -a -c "$name" -p \
    "$HOME/Library/Keychains/login.keychain-db" \
    /Library/Keychains/System.keychain >> "$BUNDLE" 2>/dev/null || true
done

COUNT=$(grep -c 'BEGIN CERTIFICATE' "$BUNDLE" || true)
if [ "$COUNT" -gt 0 ]; then
  ok "Found $COUNT certificate(s) in keychains:"
  subjects "$BUNDLE"
else
  bad "No company CAs found in login or System keychain."
  say "Falling back: taking the CA certificates from the proxy's own chain"
  # Skip cert 0 (the Zscaler-made leaf); keep the CAs above it.
  openssl s_client -connect "$TEST_HOST:443" -showcerts </dev/null 2>/dev/null \
    | awk '/BEGIN CERT/{n++} n>1{print} /END CERT/{if(n>1)print ""}' > "$BUNDLE"
  COUNT=$(grep -c 'BEGIN CERTIFICATE' "$BUNDLE" || true)
  if [ "$COUNT" -eq 0 ]; then bad "Could not get any CA certificates. Are you on VPN?"; exit 1; fi
  ok "Took $COUNT CA certificate(s) from the chain (check these are FMR CAs):"
  subjects "$BUNDLE"
fi

# --- 3. Prove the bundle is enough, on the Mac -------------------------------
say "Testing the bundle against $TEST_HOST from the Mac"
RES=$(openssl s_client -connect "$TEST_HOST:443" -servername "$TEST_HOST" \
        -CAfile "$BUNDLE" </dev/null 2>/dev/null | grep 'Verify return code')
if echo "$RES" | grep -q 'code: 0'; then ok "$RES"; else
  bad "${RES:-no result}"
  echo "    The bundle does not complete the chain. Send this output to Claude."; exit 1; fi

# --- 4. Install in the VM, one certificate per file ---------------------------
say "Installing certificates in the Colima VM"
colima ssh -- sudo rm -f /usr/local/share/ca-certificates/corp-ca.crt \
                         '/usr/local/share/ca-certificates/fmr-*.crt'
colima ssh -- sudo mkdir -p /usr/local/share/ca-certificates
awk '/BEGIN CERT/{n++; f=sprintf("%s/fmr-%02d.crt",d,n)} f{print > f} /END CERT/{close(f); f=""}' d="$WORK" "$BUNDLE"
for f in "$WORK"/fmr-*.crt; do
  colima ssh -- sudo tee "/usr/local/share/ca-certificates/$(basename "$f")" < "$f" >/dev/null
done
colima ssh -- sudo update-ca-certificates --fresh 2>&1 | grep -E 'added|removed|done' | sed 's/^/    /'

# --- 5. Verify inside the VM --------------------------------------------------
say "Testing TLS from inside the VM"
VMRES=$(colima ssh -- sh -c "openssl s_client -connect $TEST_HOST:443 -servername $TEST_HOST \
         -CAfile /etc/ssl/certs/ca-certificates.crt </dev/null 2>/dev/null | grep 'Verify return code'")
if echo "$VMRES" | grep -q 'code: 0'; then ok "$VMRES"; else bad "${VMRES:-no result}"; fi

# --- 6. Restart Docker in the VM and pull -------------------------------------
say "Restarting Docker in the VM"
colima ssh -- sudo systemctl restart docker
for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 1; done
docker info >/dev/null 2>&1 && ok "Docker is back" || { bad "Docker did not come back"; exit 1; }

say "Test pull"
if docker pull -q portainer/portainer-ce:lts; then
  ok "Pull works. Rerun setup-docker-mac.sh to start Portainer."
else
  bad "Pull still fails. If the error is no longer x509 (e.g. 403/denied),"
  echo "    Docker Hub is blocked by policy; use the Artifactory Docker Hub mirror."
fi

echo
echo "Note: this survives 'colima stop/start' but not 'colima delete'. Rerun it after recreating the VM."
