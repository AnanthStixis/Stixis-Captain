# Licence register

Written by `backend/scripts/licence_register.py` from the installed packages. Do not edit by
hand; re-run the script at each release (`--check` runs in CI). Policy (v0.9 section 8.2):
permissive licences by default; weak copyleft (MPL-2.0) only for tooling or libraries we do
not modify; anything else needs a recorded reason below.

## Python (backend)

| Package | Group | Licence |
|---|---|---|
| pydantic | runtime | MIT |
| httpx | runtime | BSD-3-Clause |
| cryptography | runtime | Apache-2.0 OR BSD-3-Clause |
| PyJWT | runtime | MIT |
| rfc8785 | runtime | Apache Software License |
| sqlalchemy | runtime | MIT |
| alembic | runtime | MIT |
| psycopg | runtime | GNU Lesser General Public License v3 (LGPLv3) **EXCEPTION** |
| fastapi | runtime | MIT |
| uvicorn | runtime | BSD-3-Clause |
| jsonschema | runtime | MIT |
| openpyxl | runtime | MIT |
| boto3 | aws | not installed here (not checked) |
| azure-storage-blob | azure | not installed here (not checked) |
| azure-identity | azure | not installed here (not checked) |
| azure-keyvault-keys | azure | not installed here (not checked) |
| presidio-analyzer | presidio | MIT |
| pytest | dev | MIT |
| ruff | dev | MIT |
| mypy | dev | MIT |
| types-jsonschema | dev | Apache-2.0 |
| types-openpyxl | dev | Apache-2.0 |
| openai | dev | Apache-2.0 |

## npm (`console`)

| Package | Group | Licence |
|---|---|---|
| @fontsource-variable/public-sans | dependencies | OFL-1.1 **EXCEPTION** |
| @mantine/charts | dependencies | MIT |
| @mantine/core | dependencies | MIT |
| @mantine/hooks | dependencies | MIT |
| @mantine/notifications | dependencies | MIT |
| @tabler/icons-react | dependencies | MIT |
| @tanstack/react-query | dependencies | MIT |
| react | dependencies | MIT |
| react-dom | dependencies | MIT |
| react-router-dom | dependencies | MIT |
| recharts | dependencies | MIT |
| @testing-library/react | devDependencies | MIT |
| @types/react | devDependencies | MIT |
| @types/react-dom | devDependencies | MIT |
| @vitejs/plugin-react | devDependencies | MIT |
| jsdom | devDependencies | MIT |
| typescript | devDependencies | Apache-2.0 |
| vite | devDependencies | MIT |
| vitest | devDependencies | MIT |

## npm (`ide/vscode`)

| Package | Group | Licence |
|---|---|---|
| @types/node | devDependencies | MIT |
| @types/vscode | devDependencies | MIT |
| @vscode/vsce | devDependencies | MIT |
| esbuild | devDependencies | MIT |
| typescript | devDependencies | Apache-2.0 |
| vitest | devDependencies | MIT |

## npm (`sdk/js`)

| Package | Group | Licence |
|---|---|---|
| @types/node | devDependencies | MIT |
| typescript | devDependencies | Apache-2.0 |

## Accepted exceptions

| Package | Reason |
|---|---|
| psycopg | LGPL-3.0. Installed unmodified from PyPI as a separate library and imported, never copied into Captain's code. Proposed: accept; confirm with legal before a client handover. |
| @fontsource-variable/public-sans | SIL OFL-1.1. A font file, not code; the licence allows bundling a font with software. Proposed: accept. |

## Infrastructure (written by hand)

| Component | Licence | Use |
|---|---|---|
| Open Policy Agent | Apache-2.0 | Policy engine |
| PostgreSQL | PostgreSQL licence | Database |
| Kubernetes, Helm | Apache-2.0 | Deployment |
| OpenTofu | MPL-2.0 | Infrastructure as code (tooling only, not distributed in Captain) |
| Node.js, Python (container base images) | MIT / PSF | Runtime in the QA image |

Direct dependencies only; their own dependencies are not listed. LiteLLM is optional: a
client may run it as a separate proxy in front of real providers. It is not a dependency of
Captain and none of its code ships in the Captain image, so its licence is the client's to
record (use the MIT open-source core, not the Enterprise folders).
