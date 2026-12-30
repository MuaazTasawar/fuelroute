# Deployment

One Ubuntu server on AWS that runs everything in Docker: Caddy, the API, PostgreSQL and Redis.

## Needs

- [Terraform](https://developer.hashicorp.com/terraform/install) 1.9 or newer
- An [AWS CLI](https://aws.amazon.com/cli/) profile that may manage EC2
- Windows with its built-in OpenSSH client, and git

## Create or update

```powershell
.\deploy\deploy.ps1 -AwsProfile myprofile
```

Terraform shows what it will change and asks first. Without a domain, the site gets a name made from its address, such as `203-0-113-7.sslip.io`. With one, point it at the server and add `-Domain api.example.com`.

| Step | What happens |
|---|---|
| 1 | Creates an SSH key on your PC, if there is none, and allows SSH from your current address only |
| 2 | Terraform creates or updates the server |
| 3 | Sends the files as git sees them, uncommitted changes included |
| 4 | The server builds the image, migrates, imports the prices and switches over |
| 5 | If the new version is not healthy within 3 minutes, the previous one returns |
| 6 | Checks the site over HTTPS |

Run it again if your own address changed and SSH stops working.

## Remove

```powershell
.\deploy\deploy.ps1 -AwsProfile myprofile -Destroy
```

## Cost

List prices in Stockholm before tax, December 2026: `t3.small` $0.0216 an hour, public address $0.005, 20 GB disk about $0.0023. **About $0.69 a day**, plus traffic. Processor credits are capped, so load cannot raise the bill, only slow the server.

## Good to know

- **Keep `deploy/terraform/terraform.tfstate`.** It is the only record of what was created, and git ignores it.
- **There is nothing to back up.** The database holds only what the files in `data/` give it. Its password and Django's key are created on the server.
- **Updates:** Ubuntu installs security updates by itself and may restart at 04:30 UTC. The site is then away for about a minute.
- **Logs:** `ssh -i ~/.ssh/fuelroute ubuntu@<address> docker logs fuelroute-api-1`
