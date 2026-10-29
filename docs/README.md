# Documentation map

*Italiano: [README.it.md](README.it.md)*

Find the page by what you need to do. Each link opens the document that
answers it.

| I need to… | Read |
|---|---|
| Install ERI Brain on my computer | [Quickstart](install/quickstart.md) ([it](install/quickstart.it.md)) |
| Install on Linux, macOS or Unraid (platform notes) | [Install by platform](install/README.md) ([it](install/README.it.md)) |
| Know what hardware it needs | [Hardware requirements](#hardware-requirements) below |
| Learn to use it | [Using ERI](guide/using-eri.md) |
| Share projects with other people | [Spaces and projects](guide/spaces-and-projects.md) |
| Connect Nextcloud, calendar, mail, Home Assistant or other services | [Modules](guide/modules/README.md) |
| Know which parts are stable and which are experimental | [README: Stable and experimental](../README.md#stable-and-experimental) |
| Understand how the parts fit together | [README: Architecture](../README.md#architecture), [Architecture for developers](dev/architecture.md) |
| Upgrade, fix a problem, change a setting | [Upgrade](operate/upgrade.md), [Troubleshooting](operate/troubleshooting.md), [Configuration](operate/configuration.md) |
| Put it on the internet or on my LAN | [Deployment and exposure](deploy/README.md) |
| Back up and restore my data | [Backup and restore](deploy/backup-restore.md) |
| Contribute code or documentation | [CONTRIBUTING](../CONTRIBUTING.md), [Developer guides](dev/README.md), [AGENTS](../AGENTS.md) |
| Report a vulnerability or read the security model | [SECURITY](../SECURITY.md), [Security for developers](dev/security.md) |
| Check the licence and third-party code | [LICENSE](../LICENSE), [Third-party notices](../THIRD_PARTY_NOTICES.md) |

## Hardware requirements

- **Docker:** Docker Desktop on macOS, or Docker Engine with the compose
  plugin on Linux. Docker Compose 2.24 or newer.
- **Memory:** at least 6 GB for Docker. On Docker Desktop, give it 4 CPUs too.
- **Disk:** about 15 GB free.
- **GPU:** not needed. No local model is needed either: a cloud-only model
  works. The reranker runs on CPU.
- **Model:** any OpenAI-compatible endpoint, hosted or your own. Its embedding
  model must return 1024 dimensions (`bge-m3` is the reference).
- **git**, to clone the repository.

Source: [Quickstart, "What you need"](install/quickstart.md#what-you-need),
[README, Architecture](../README.md#architecture).

