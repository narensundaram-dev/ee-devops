#!/bin/sh
set -eu
umask 077

cert_dir=.tls
config=tls/openssl.cnf
mkdir -p "$cert_dir"
chmod 700 "$cert_dir"

if ! mkdir "$cert_dir/.lock"; then
    echo "Certificate generation is locked: $cert_dir/.lock" >&2
    exit 1
fi

scratch=
cleanup() {
    if [ -n "$scratch" ]; then
        rm -rf "$scratch"
    fi
    rmdir "$cert_dir/.lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

if [ -r "$cert_dir/localhost.key" ] &&
    openssl verify -purpose sslserver -CAfile "$cert_dir/ca.crt" \
        "$cert_dir/localhost.crt" >/dev/null 2>&1 &&
    key_pub=$(openssl pkey -in "$cert_dir/localhost.key" -pubout) &&
    cert_pub=$(openssl x509 -in "$cert_dir/localhost.crt" -noout -pubkey) &&
    [ "$key_pub" = "$cert_pub" ]; then
    chmod 600 "$cert_dir/localhost.key"
    exit 0
fi

scratch=$(mktemp -d "$cert_dir/.new.XXXXXXXX")
openssl ecparam -name prime256v1 -genkey -noout -out "$scratch/ca.key"
openssl req -new -x509 -sha256 -days 366 -config "$config" \
    -extensions local_ca -subj "/CN=ee-devops local development CA" \
    -key "$scratch/ca.key" -out "$scratch/ca.crt"
openssl ecparam -name prime256v1 -genkey -noout -out "$scratch/localhost.key"
openssl req -new -sha256 -config "$config" -subj "/CN=localhost" \
    -key "$scratch/localhost.key" -out "$scratch/localhost.csr"
serial=$(openssl rand -hex 16)
openssl x509 -req -sha256 -days 365 -extfile "$config" -extensions localhost \
    -in "$scratch/localhost.csr" -CA "$scratch/ca.crt" -CAkey "$scratch/ca.key" \
    -set_serial "0x$serial" -out "$scratch/localhost.crt"
openssl verify -purpose sslserver -CAfile "$scratch/ca.crt" "$scratch/localhost.crt"

# Only install the public CA and server credentials. The signing key is discarded.
for file in localhost.key localhost.crt ca.crt; do
    mv -f "$scratch/$file" "$cert_dir/$file"
done
echo "Generated HTTPS certificates. Trust .tls/ca.crt in your client."
