"""Create a local .env once without printing passwords."""
from pathlib import Path
from secrets import token_urlsafe

root = Path(__file__).resolve().parents[1]
destination = root / ".env"
lines = (root / ".env.example").read_text(encoding="utf-8").splitlines()
secrets = {"POSTGRES_PASSWORD", "POSTGRES_ADMIN_PASSWORD"}
try:
    with destination.open("x", encoding="utf-8", newline="\n") as file:
        for line in lines:
            if line.removesuffix("=") in secrets and line.endswith("="):
                line += token_urlsafe(32)
            file.write(line + "\n")
except FileExistsError:
    print(".env exists; no changes made.")
else:
    print("Created .env with separate database and administrator passwords.")
