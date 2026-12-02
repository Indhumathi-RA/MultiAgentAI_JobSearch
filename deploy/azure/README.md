# Private Azure VM deployment

This deployment runs the API, Streamlit dashboard, PostgreSQL, and Ollama on one
Ubuntu VM using Docker Compose. The dashboard is published only on the VM's
loopback interface. The API, PostgreSQL, and Ollama ports are not published to
the host.

## Provision the VM

Create an Ubuntu 24.04 LTS VM in Azure with at least 16 GiB RAM and 64 GiB of
disk. Ollama downloads the configured model (about 5 GB for `llama3.1:8b`), in
addition to the app image, embedding model, and database.

In the VM's network security group, allow SSH only from a trusted IP range or
your VPN/Bastion path. Do not add inbound rules for ports 8501, 8000, 11434, or
5432. Install Docker Engine and the Docker Compose plugin using Docker's
official Ubuntu instructions:
<https://docs.docker.com/engine/install/ubuntu/>.

Copy the project files to the VM using a trusted channel. Do not copy `.env`,
`.venv`, or `.browser_profiles` from a development machine.

## Configure and start

From the project root on the VM:

1. Create the private environment file and set a unique database password:

   ```bash
   cp deploy/azure/.env.azure.example deploy/azure/.env.azure
   openssl rand -hex 32
   chmod 600 deploy/azure/.env.azure
   ```

   Put the generated value in `DB_PASSWORD`. Keep `.env.azure` private; it is
   excluded from Git and the Docker build context.

2. Copy your resume into `resumes/resume.pdf`. The container runs as UID 10001
   and mounts the resume read-only. On the VM, allow that UID to read the file:

   ```bash
   sudo chown 10001:10001 resumes/resume.pdf
   sudo chmod 0440 resumes/resume.pdf
   ```

3. Build and start the services:

   ```bash
   docker compose \
     --env-file deploy/azure/.env.azure \
     -f deploy/azure/compose.yaml \
     up -d --build
   ```

   The first start downloads the Ollama model and can take several minutes.
   The database schema is initialized by the API on startup.

4. Check service status and startup logs:

   ```bash
   docker compose --env-file deploy/azure/.env.azure \
     -f deploy/azure/compose.yaml ps
   docker compose --env-file deploy/azure/.env.azure \
     -f deploy/azure/compose.yaml logs --tail=100 api dashboard ollama
   ```

## Open the dashboard privately

From your computer, create an SSH tunnel to the VM:

```bash
ssh -N -L 8501:127.0.0.1:8501 <ssh-user>@<vm-address>
```

For a private VM, connect through your VPN or Azure Bastion SSH first. Then
open <http://127.0.0.1:8501> locally. Keep the tunnel running while using the
dashboard. Do not publish the dashboard or API ports to the internet. Production API
requests require a bearer token, but this deployment intentionally keeps all
service ports private and binds the dashboard to the VM's loopback interface.

## Operations

Run Compose commands from the project root and include both the environment
file and compose file, for example:

```bash
docker compose --env-file deploy/azure/.env.azure \
  -f deploy/azure/compose.yaml logs -f api
docker compose --env-file deploy/azure/.env.azure \
  -f deploy/azure/compose.yaml pull
docker compose --env-file deploy/azure/.env.azure \
  -f deploy/azure/compose.yaml up -d --build
```

PostgreSQL and Ollama data are stored in named Docker volumes. Back up the
database and VM regularly. `docker compose down -v` deletes the persistent
database and model volumes; do not use `-v` for routine restarts.

The AIA Workday browser submission flow launches a visible browser and therefore
is not available in this headless VM setup. Review and track applications in
the dashboard, but submit Workday applications from a supported local browser.
