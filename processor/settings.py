"""Settings of archive-processor and the API, read from a KEY=VALUE file (see settings.example.env)."""
from dataclasses import dataclass
from pathlib import Path

REQUIRED = ("BROKER_HOST", "CA_FILE", "CLIENT_ID", "PASSWORD", "DEVICES", "DB_PATH")


@dataclass(frozen=True)
class Settings:
    broker_host: str
    ca_file: Path
    client_id: str      # also the broker username
    password: str
    devices: tuple[str, ...]
    db_path: Path
    api_port: int


def load_settings(path: Path) -> Settings:
    """Reads the settings file; relative paths in it are relative to the file's folder."""
    values = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator:
            raise ValueError(f"{path}:{number}: expected KEY=VALUE, got {line!r}")
        values[key.strip()] = value.strip()
    missing = [key for key in REQUIRED if not values.get(key)]
    if missing:
        raise ValueError(f"{path}: missing settings {', '.join(missing)}")
    base = path.parent
    return Settings(
        broker_host=values["BROKER_HOST"],
        ca_file=base / values["CA_FILE"],
        client_id=values["CLIENT_ID"],
        password=values["PASSWORD"],
        devices=tuple(device.strip() for device in values["DEVICES"].split(",")),
        db_path=base / values["DB_PATH"],
        api_port=int(values.get("API_PORT", "8080")),
    )
