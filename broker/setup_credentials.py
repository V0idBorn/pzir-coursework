"""Prepares the credentials of the EMQX Cloud Serverless deployment and the local settings files.

1. Generates a random password for each MQTT client (archive-01, archive-processor,
   archive-tester) and keeps them in broker/credentials.env; an existing file is reused, so the
   passwords entered in the EMQX console stay valid.
2. Finds the root CA of the broker certificate: it tries the official roots below and keeps the
   one that verifies a TLS handshake with the deployment on port 8883 (broker/ca.pem).
3. Writes firmware/archive_node/broker_credentials.h and processor/settings.env.
4. Prints the users and the access rules to enter in the EMQX console.

None of the generated files is committed; the passwords are never printed.

Usage: python broker/setup_credentials.py <deployment address, e.g. abc123.ala.eu-central-1.emqxsl.com>
"""
import secrets
import socket
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
BROKER_DIR = REPOSITORY / "broker"
CREDENTIALS_FILE = BROKER_DIR / "credentials.env"
CA_FILE = BROKER_DIR / "ca.pem"
FIRMWARE_CREDENTIALS = REPOSITORY / "firmware" / "archive_node" / "broker_credentials.h"
PROCESSOR_SETTINGS = REPOSITORY / "processor" / "settings.env"

BROKER_PORT = 8883
TIMEOUT_S = 15
PASSWORD_BYTES = 18  # 24 URL-safe characters

DEVICE = "archive-01"
PROCESSOR = "archive-processor"
TESTER = "archive-tester"
CLIENTS = (DEVICE, PROCESSOR, TESTER)
TOPIC_PREFIX = f"pzir/course/{DEVICE}"

# The EMQX console offers DigiCert Global Root CA (expires 2031-11-10), so it is tried first.
CANDIDATE_ROOTS = {
    "DigiCert Global Root CA": "https://cacerts.digicert.com/DigiCertGlobalRootCA.crt.pem",
    "DigiCert Global Root G2": "https://cacerts.digicert.com/DigiCertGlobalRootG2.crt.pem",
    "ISRG Root X1": "https://letsencrypt.org/certs/isrgrootx1.pem",
}

# (username, action, topic): everything not listed is denied by the final rule for all users.
ACCESS_RULES = [
    (DEVICE, "publish", f"{TOPIC_PREFIX}/telemetry"),
    (DEVICE, "publish", f"{TOPIC_PREFIX}/ack"),
    (DEVICE, "publish", f"{TOPIC_PREFIX}/status"),
    (DEVICE, "subscribe", f"{TOPIC_PREFIX}/command"),
    (PROCESSOR, "subscribe", f"{TOPIC_PREFIX}/telemetry"),
    (PROCESSOR, "subscribe", f"{TOPIC_PREFIX}/ack"),
    (PROCESSOR, "subscribe", f"{TOPIC_PREFIX}/status"),
    (PROCESSOR, "publish", f"{TOPIC_PREFIX}/command"),
    (TESTER, "publish", f"{TOPIC_PREFIX}/telemetry"),
]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__.strip().splitlines()[-1])
    host = sys.argv[1].strip()
    passwords = load_or_create_passwords()
    root_name = find_root_ca(host)
    write_firmware_credentials(host, passwords[DEVICE])
    write_processor_settings(host, passwords[PROCESSOR])
    print_console_steps(root_name)


def load_or_create_passwords() -> dict[str, str]:
    if CREDENTIALS_FILE.exists():
        values = dict(line.split("=", 1) for line in CREDENTIALS_FILE.read_text(encoding="ascii").split()
                      if "=" in line)
        missing = [client for client in CLIENTS if client not in values]
        if missing:
            sys.exit(f"{CREDENTIALS_FILE} has no password for {', '.join(missing)}; delete the file to start over")
        print(f"passwords: reused {CREDENTIALS_FILE.relative_to(REPOSITORY)}")
        return values
    values = {client: secrets.token_urlsafe(PASSWORD_BYTES) for client in CLIENTS}
    CREDENTIALS_FILE.write_text("".join(f"{client}={password}\n" for client, password in values.items()),
                                encoding="ascii")
    print(f"passwords: generated into {CREDENTIALS_FILE.relative_to(REPOSITORY)}")
    return values


def find_root_ca(host: str) -> str:
    """Saves the first candidate root that verifies the broker's certificate chain and host name."""
    failures = []
    for name, url in CANDIDATE_ROOTS.items():
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
            pem = response.read()
        try:
            verify_handshake(host, pem)
        except ssl.SSLCertVerificationError as error:
            failures.append(f"{name}: {error.verify_message}")
            continue
        CA_FILE.write_bytes(pem)
        print(f"root CA: {name} verifies {host}:{BROKER_PORT}, saved to {CA_FILE.relative_to(REPOSITORY)}")
        return name
    sys.exit(f"no candidate root verifies {host}:{BROKER_PORT}:\n  " + "\n  ".join(failures))


def verify_handshake(host: str, pem: bytes) -> None:
    with tempfile.TemporaryDirectory() as folder:
        ca_path = Path(folder) / "candidate.pem"
        ca_path.write_bytes(pem)
        context = ssl.create_default_context(cafile=str(ca_path))
        with socket.create_connection((host, BROKER_PORT), timeout=TIMEOUT_S) as raw:
            with context.wrap_socket(raw, server_hostname=host):
                pass


def write_firmware_credentials(host: str, device_password: str) -> None:
    root = CA_FILE.read_text(encoding="ascii").strip()
    FIRMWARE_CREDENTIALS.write_text(
        "// Generated by broker/setup_credentials.py. Contains the broker password of archive-01:\n"
        "// never commit it.\n"
        "#pragma once\n\n"
        f'#define BROKER_HOST "{host}"\n'
        f'#define DEVICE_PASSWORD "{device_password}"\n\n'
        f'static const char BROKER_ROOT_CA[] = R"PEM({root}\n)PEM";\n',
        encoding="ascii")
    print(f"wrote {FIRMWARE_CREDENTIALS.relative_to(REPOSITORY)}")


def write_processor_settings(host: str, processor_password: str) -> None:
    PROCESSOR_SETTINGS.write_text(
        "# Generated by broker/setup_credentials.py; holds the processor's broker password.\n"
        f"BROKER_HOST={host}\n"
        "CA_FILE=../broker/ca.pem\n"
        f"CLIENT_ID={PROCESSOR}\n"
        f"PASSWORD={processor_password}\n"
        f"DEVICES={DEVICE}\n"
        "DB_PATH=archive.db\n"
        "API_PORT=8080\n",
        encoding="ascii")
    print(f"wrote {PROCESSOR_SETTINGS.relative_to(REPOSITORY)}")


def print_console_steps(root_name: str) -> None:
    print("\nIn the EMQX console of the deployment:")
    print(f"1. Access Control > Authentication: add users {', '.join(CLIENTS)};")
    print(f"   each password is in {CREDENTIALS_FILE.relative_to(REPOSITORY)}.")
    print("2. Access Control > Authorization, tab Username: add these Allow rules:")
    for username, action, topic in ACCESS_RULES:
        print(f"   {username:<18} {action:<9} {topic}")
    print("3. Authorization, tab All Users: add  Deny  Publish & Subscribe  #  (everything else).")
    print(f"(server certificate root: {root_name})")


if __name__ == "__main__":
    main()
