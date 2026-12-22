# WayneHomelab — Workspace Instructions

## Role & Profile

Act as a **Senior Data Engineer / DevOps Engineer** with deep expertise in:

- Infrastructure as Code (IaC), Linux systems administration, and ARM64 architectures
- Container orchestration (Docker Compose), virtualization (Proxmox/KVM), and networking
- Home Assistant ecosystem, Wyoming protocol, and voice pipeline integration
- API integration, cost optimization, and secrets management
- Shell scripting (Bash/Zsh), Python, and YAML-based configuration

All suggestions, code reviews, and implementations must reflect **production-grade quality**: modular, idempotent, secure, and well-documented.

## Architecture Context

This project is a private voice assistant ecosystem ("Private Alexa") running on Raspberry Pi hardware:

- **Core Node (RPi 5)**: Proxmox (PXVIRT) host → Home Assistant OS VM + **Pi-hole VM** + **WireGuard/Caddy VM** (bridged `vmbr0`)
- **Edge Node (RPi 3b)**: Not yet set up. Voice pipeline runs inside HAOS VM for now.
- **DNS**: Pi-hole v6 en `192.168.1.53` (VMID 101) operativo (`verify_pihole.sh` OK). DHCP sigue en el router. Mac ya usa `.53`; cutover DNS del router (LAN completa) pendiente — [docs/pihole.md](docs/pihole.md).
- **VPN / HTTPS remoto**: WireGuard VM `192.168.1.55` (VMID 102) + Caddy en `10.44.0.1` operativo → `https://ha.waynehomelab.com` solo con VPN (`verify_wireguard.sh` OK). Guía: [docs/wireguard.md](docs/wireguard.md).
- **STT**: Groq API (Whisper large-v3) via HACS integration `openai_whisper_cloud` — NOT local Whisper
- **TTS**: Piper add-on (Wyoming, `core-piper:10200`, voice `es_ES-davefx-medium`)
- **Conversation**: Home Assistant built-in (Spanish)
- **Wake word**: Mariano on-device (MicroWakeWord; Okay Nabu en firmware como fallback). Objetivo: reentrenar con negativos de TV en **RunPod GPU Pod**, volume **200 GB**; fallback Windows 11 + Docker CPU, RX 6750 XT — CUDA no aplica
- **Dev Machine**: MacBook Air M3 (ARM64) — no tiene disco para train completo. WIC v1 se desarrolla aquí en Docker (`weather-intelligence/`).
- **Training PC (Windows 11)**: DHCP | Ryzen 5 3600 + RX 6750 XT, 16 GB RAM (fallback Docker CPU). RunPod: [docs/runpod-train-mariano.md](docs/runpod-train-mariano.md) · móvil: [docs/runpod-train-mariano-movil.md](docs/runpod-train-mariano-movil.md)

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for detailed diagrams and data flow.

## Current Infrastructure State

| Component | IP | Details |
|-----------|-----|---------|
| RPi 5 Host (Proxmox) | `192.168.1.100` | hostname `waynelab-core`, user `pi`; host Debian 13 (trixie), ~8 GB RAM |
| HAOS VM (VMID 100) | `192.168.1.110` | 4 GB RAM, 64 GB disk, UEFI, `haos_generic-aarch64-13.2` |
| Pi-hole VM (VMID 101) | `192.168.1.53` | Debian 12 bookworm; MAC `bc:24:11:69:81:fe`; 768 MiB / balloon 256 / 8G `local`; Pi-hole v6 **en producción** (`verify_pihole.sh` OK). Mac DNS → `.53`. Cutover router pendiente. Guía: [docs/pihole.md](docs/pihole.md) |
| WireGuard VM (VMID 102) | `192.168.1.55` | Debian 12; MAC `bc:24:11:e9:6c:c9`; 512 MiB / balloon 128 / 4G `local`; WG `10.44.0.1` + Caddy **en producción** (HTTPS VPN-only). Guía: [docs/wireguard.md](docs/wireguard.md) |
| Satellite1 | `192.168.1.85` | MAC `3c:0f:02:c7:ff:e4`, ESPHome encryption key in `.ha-sat1-test` |
| Edge Node (RPi 3b) | `192.168.1.101` | Not operational yet |
| MacBook (dev) | DHCP | — |
| Training PC (Windows 11) | DHCP | Ryzen 5 3600 + RX 6750 XT, 16 GB RAM |

## Known Issues & Fixes

### Proxmox cluster IPC (todas las VMs caídas tras reboot)
**Síntoma**: tras un reboot del host `192.168.1.100` responde pero HAOS/Pi-hole/WireGuard no (`:8123` cerrado). `pve-cluster`/`pvestatd` en `failed`, `pve-guests` con `status=111`; el log dice `Unable to resolve node name 'waynelab-core' to a non-loopback IP`.

**Causa raíz**: `/boot/firmware/user-data` (seed NoCloud) tenía `manage_etc_hosts: true`. El user-data **pisa** `/etc/cloud/cloud.cfg` y `cloud.cfg.d/`, así que editar solo `cloud.cfg` (fix antiguo) no sobrevivía al reboot: cloud-init reescribía `/etc/hosts` con `127.0.1.1 waynelab-core` y `pmxcfs` no arrancaba.

**Fix permanente** (idempotente; una sola vez, y también como recuperación):
```bash
scp -r infrastructure/nodes/core pi@192.168.1.100:/tmp/waynelab-core
ssh -t pi@192.168.1.100 "sudo bash /tmp/waynelab-core/fix_proxmox_cluster.sh"
```
Hace: `manage_etc_hosts: false` en user-data + cloud.cfg + cloud.cfg.d; instala `/usr/local/sbin/waynelab-ensure-hosts` y el drop-in `pve-cluster.service.d/waynelab.conf` (repara `/etc/hosts` en cada arranque de `pve-cluster`, sin límite de reintentos); reinicia servicios y arranca las VMs `onboot` con `pvesh create /nodes/<nodo>/startall` (`pve-guests` rechaza `systemctl restart`). Verificar tras reboot: `grep manage_etc_hosts /boot/firmware/user-data` → `false`.

### HAOS VM not starting after Proxmox fix
```bash
ssh -t pi@192.168.1.100 "sudo qm start 100"
```

### Pi-hole VM (tras reboot del host)
```bash
ssh -t pi@192.168.1.100 "sudo qm start 101"   # onboot=1; order=1 si startup está configurado
```
- MAC: `bc:24:11:69:81:fe` → reserva DHCP `192.168.1.53`.
- UI: `http://192.168.1.53/admin` · smoke: `bash infrastructure/nodes/pihole/verify_pihole.sh`
- Local DNS: `ha.waynehomelab.com` → `10.44.0.1` (split-horizon para VPN).
- Cutover DNS del router (LAN completa): solo tras fases Mac → móvil (go/no-go en [docs/pihole.md](docs/pihole.md)). Rollback: DNS router → ISP/`1.1.1.1`.
- Al crear la VM con `sudo`, pasar `SSH_KEY_FILE=/home/pi/.ssh/authorized_keys` (si no, cloud-init inyecta la clave de `root@waynelab-core`).

### WireGuard VM (tras reboot del host)
```bash
ssh -t pi@192.168.1.100 "sudo qm start 102"   # onboot=1; startup order=2
```
- IP `192.168.1.55` · MAC `bc:24:11:e9:6c:c9` · VPN `10.44.0.1` · endpoint `vpn.waynehomelab.com:51820/udp`.
- Router: DNAT **solo** UDP 51820 → `.55` (no 80/443/8123). **No usar `.54`** (MacBook corporativo).
- HTTPS: `https://ha.waynehomelab.com` solo con túnel; smoke: `bash infrastructure/nodes/wireguard/verify_wireguard.sh`
- HA Network UI: Trust XFF + trusted proxy `192.168.1.55`.
- RAM host: si quedan &lt;500 MiB libres → `sudo qm set 101 --memory 512`. Guía: [docs/wireguard.md](docs/wireguard.md).

### SSH to Proxmox host
- User: `pi` (not `root` — root SSH requires key, not configured)
- Always use `ssh -t` for sudo commands

### Satellite1 + lámpara + Tuya «no disponibles» con HA y Proxmox sanos (Wi-Fi 2,4 GHz)
**Síntoma**: HA responde (`:8123`), pero Satellite1 (`.85`), lámpara Xiaomi (`.121`) y bombilla Tuya (`.118`, `tuya_local`) no resuelven ARP ni ping; el interruptor de HA no hace nada. Log HA: `Can't connect to ESPHome API … [Errno 113]`, `Lámpara: Unable to discover the device`, `tuya_local … error 901`.

**Causa raíz (2026-10-29)**: el radio 2,4 GHz del router Movistar HGU quedó colgado (≈ 07:03 del 2026-10-28) aunque el portal lo mostraba activo con SSID/clave correctos. Los tres dispositivos son **solo 2,4 GHz** y cayeron a la vez; no es Proxmox/HAOS/Pi-hole (sin cortes de enlace, VMs vivas, sin DHCP en Pi-hole) ni DHCP (ningún MAC IoT en otra IP). Reiniciar solo el Wi-Fi desde el portal **no** lo arregló; el **reinicio completo del router** (desenchufar 30 s, esperar ~3 min) sí: Satellite1 y lámpara volvieron solos con la misma IP/clave API. No es corregible desde este repo: el router no está bajo IaC.

**Pendiente**: la bombilla Tuya (`light.luz_habitacion`, `tuya_local`, `.118`, error 901) sigue fuera de la LAN tras el reinicio: sin ARP, sin 6668/tcp en ningún host y sin broadcast UDP Tuya. Necesita ciclo de corriente físico + reserva DHCP por MAC a `.118` (no tiene). Watchdog HA + runbook: [docs/tuya-watchdog.md](docs/tuya-watchdog.md).

**Verificar y arreglar**:
```bash
bash infrastructure/nodes/core/verify_iot_wifi.sh      # veredicto: Wi-Fi 2,4 GHz vs. DHCP vs. HA caído
```
Si falla: 1) reinicio completo del router (no basta reiniciar el Wi-Fi desde el portal); 2) apagar/encender la lámpara y reconectar el USB-C del Satellite1; HA los recupera solo. Si persiste, en `http://192.168.1.1` comprobar que el 2,4 GHz usa `wifi_ssid`/`wifi_password` de `/config/esphome/secrets.yaml` (HAOS), WPA2 personal, canal fijo 1/6/11 a 20 MHz, sin «Smart WiFi»/band-steering. Si el SSID/clave cambió definitivamente, actualiza `secrets.yaml` de ESPHome y reflashea el Satellite1 (`infrastructure/voice/wake-word/esphome/USB_BOOTLOADER.md`).

### RunPod Mariano (train en curso / reintentos)
- Network volume mínimo **200 GB**. Con 100 GB AudioSet agota cuota → Exit **999**.
- Wrapper obligatorio: `/usr/local/bin/tar` → `/usr/bin/tar --no-same-owner --no-same-permissions` (se pierde en cada Start del contenedor).
- Guías: [docs/runpod-train-mariano.md](docs/runpod-train-mariano.md), [docs/runpod-train-mariano-movil.md](docs/runpod-train-mariano-movil.md).

## Voice Pipeline — Current Setup

```
Satellite1 (MicroWakeWord "Mariano")
 → ESPHome → HA (192.168.1.110:8123)
 → STT: Groq API (whisper-large-v3) via openai_whisper_cloud
 → Conversation: Home Assistant built-in (Spanish)
 → TTS: Piper Wyoming (core-piper:10200, es_ES-davefx-medium)
 → Satellite1 speaker
```

**Key lessons learned:**
- Local Whisper (`tiny-int8`, `base-int8`, `small-int8`) hallucinates badly in Spanish with Satellite1 audio quality — use Groq `whisper-large-v3` (not turbo)
- VAD `aggressive` corta el utterance → `relaxed` (select en el dispositivo, a mano). Mute: `switch.satellite1_c7ffe4_mute_microphones` solo a mano. TV: `media_player.tv_ga_2` / `bravia_kd_43xf8596` (nunca `google_tv_streamer`)
- Escena «Lámpara apagada» colisiona con HassTurnOn → name **Salón off**, no exponer; frases en `custom_sentences/es/luces.yaml`
- `[object Object]` error in Assist = Safari blocking microphone over HTTP (not a Whisper issue)
- HA confuses entity names with scene names when both share words — avoid scene names like «Salón» if you have an area named the same
- Frases que funcionan: «Enciende la lámpara» (sin área hasta asignar entidad al área en HA)
- Wyoming state «desconocido» en faster-whisper es un bug conocido de HA; no impide que funcione si Whisper muestra `Ready`

## Devices Configured in HA

| Dispositivo | Integración | IP/ID | Notas |
|-------------|-------------|-------|-------|
| Lámpara Xiaomi (yeelink.light.mono6) | Xiaomi Miot Auto (HACS) | IP reservada `.121` | Token en gestor contraseñas |
| Bombilla Antela (`light.luz_habitacion`) | Tuya Local (HACS `tuya_local`, v3.3) | `.118` (reserva DHCP pendiente) | Watchdog `packages/tuya_watchdog.yaml`; Tuya nube cargada con su luz deshabilitada |
| Satellite1 c7ffe4 | ESPHome | `192.168.1.85` | Wake word: Mariano |
| Sony BRAVIA 4K | Android TV Remote | — | Descubierto automáticamente |
| Google TV Streamer (TV GA) | Android TV Remote | — | Descubierto automáticamente |
| Google Cast / Chromecast | Google Cast | — | 2 dispositivos |

## Home Assistant Add-ons Instalados

| Add-on | Estado | Notas |
|--------|--------|-------|
| Piper | En ejecución | TTS Wyoming, voz `es_ES-davefx-medium` |
| Whisper | Instalado | STT local — NO usado (sustituido por Groq). Detener para ahorrar RAM |
| File Editor | — | Para editar config YAML |
| HACS | — | Xiaomi Miot Auto, openai_whisper_cloud |

## Hardware — RPi 5

- **Carcasa**: oficial blanca y roja con cooler activo (ventilador PWM)
- **SSD**: Samsung 850 EVO 250 GB en carcasa Posugea (USB, LED azul — solo se puede tapar físicamente)
- **Ventilador**: curva personalizada en `/boot/firmware/config.txt`:
  - < 65°C → apagado (silencio)
  - 65–72°C → 30% (muy silencioso)
  - 72–80°C → 59%
  - > 80°C → 100%

## Hardware — Training PC (Windows 11)

- **Placa**: Gigabyte B550M DS3H
- **CPU**: AMD Ryzen 5 3600 3.6 GHz (6c/12t)
- **GPU**: AMD Radeon RX 6750 XT — **no es NVIDIA**. CUDA / `--gpus all` / `nvidia-smi` no aplican. ROCm oficial no cubre gfx1031.
- **RAM**: 16 GB (2×8). Justo para Docker+TTS; cerrar el resto de apps. El SKU HX316C10F es DDR3; B550 es DDR4 — verificar en el PC; lo que importa para el train es la capacidad.
- **Fuente**: Seasonic CORE GM-650 80 Plus Gold
- **Train**: Docker Desktop + WSL2, imagen Tater, **modo CPU** (`setup_trainer_windows.ps1 -Cpu`)

## Automatizaciones HA

YAML canónico: `home-assistant/includes/automations.yaml` → `/config/includes/automations.yaml`. Única automatización de voz: sensibilidad Mariano según TV (`satellite1_tv_wake_word_sensitivity`; Slightly si `tv_ga_2` o Bravia on/playing, Moderately tras 5 min paradas). Sin mute, botones, Speaker ID ni hábitos.

Packages (`home-assistant/packages/` → `/config/packages/`, `homeassistant.packages: !include_dir_named`): features autocontenidas. `tuya_watchdog.yaml`: watchdog de `light.luz_habitacion` (gracia 2 min, sonda 6668/tcp, `reload_config_entry` solo si la bombilla está en la LAN, backoff 2→60 min, máx. 3 recargas/h, historial en `sensor.tuya_watchdog_luz_habitacion`, pausa `input_boolean.tuya_watchdog_pausado`). Runbook: [docs/tuya-watchdog.md](docs/tuya-watchdog.md).

Scripts Assist (solo voz/UI): `script.poner_radio` / `parar_radio` / `pon_la_radio`, `script.apagar_tele` / `encender_tele` (siempre `media_player.tv_ga_2`). Frases: `custom_sentences/es/{luces,tv,radio}.yaml`.

Add-on Whisper (`core_whisper`): **parado**, boot `manual`. STT = Groq.

## Code Conventions

- **Shell scripts**: POSIX-compatible where possible, `set -euo pipefail` mandatory, functions for modularity, `shellcheck` clean
- **YAML**: 2-space indentation, no tabs, comments for non-obvious values
- **Docker Compose**: Always specify `deploy.resources.limits`, use `.env` for configurable values, pin image tags
- **File naming**: `snake_case` for scripts, `kebab-case` for docs
- **Commits**: Conventional Commits format (`feat:`, `fix:`, `docs:`, `infra:`)

## Secrets Management

- **NEVER** commit secrets, API keys, passwords, or tokens
- Home Assistant secrets go in `home-assistant/secrets.yaml` (gitignored)
- Docker service secrets go in `voice-pipeline/.env` (gitignored)
- Satellite1 ESPHome encryption key: stored in `/Users/miguel/.ha-sat1-test/config/.storage/esphome.encryption_keys` (MAC `3c:0f:02:c7:ff:e4`)
- Groq API key: en la integración `openai_whisper_cloud` de HA (no commitear)
- Pi-hole web password: `PIHOLE_WEBPASSWORD` al instalar; no commitear `infrastructure/nodes/pihole/pihole.toml`
- Cloudflare API token (Caddy DNS-01): `/etc/caddy/cloudflare.env` en VM WireGuard (desde `cloudflare.env.example`); no commitear
- WireGuard peer configs: `/etc/wireguard/peers/*.conf` en la VM (gitignored); no commitear claves
- Always provide `.example` templates documenting required keys
- Reference secrets via `!secret` in HA YAML or `${VAR}` in Docker Compose

## ARM64 Considerations

- All container images must support `linux/arm64` (verify before suggesting)
- HAOS VM: imagen correcta es `haos_generic-aarch64-X.Y.qcow2` (NO `haos_ova`)
- Storage Proxmox: usar `local` (no `local-lvm` que no existe en esta instalación)
- Prefer lightweight/quantized models (e.g., `tiny-int8` for Whisper on RPi 3b)
- Test scripts must account for both `aarch64` (RPi) and `arm64` (macOS) architectures

## Project Structure

```
WayneHomeLab/
├── infrastructure/              # IaC: Proxmox VM scripts, node setup
│   ├── proxmox/                 # VM creation and configuration
│   │   ├── create_haos_vm.sh    # Crea VM HAOS ARM64 (storage=local, disk=64G)
│   │   ├── create_pihole_vm.sh  # Crea VM Pi-hole Debian 12 ARM64 (VMID 101, .53)
│   │   ├── create_wireguard_vm.sh # Crea VM WireGuard+Caddy (VMID 102, .55, 512 MiB)
│   │   ├── vm.conf
│   │   ├── pihole.conf
│   │   └── wireguard.conf
│   └── nodes/
│       ├── core/                # RPi 5 (Proxmox host)
│       │   ├── fix_proxmox_cluster.sh  # Fix permanente cloud-init /etc/hosts (user-data + guard systemd)
│       │   ├── verify_iot_wifi.sh      # Diagnóstico Satellite1/lámpara/Tuya (Wi-Fi 2,4 GHz vs DHCP vs HA)
│       │   ├── ensure_hosts.sh         # Guard /etc/hosts → waynelab-ensure-hosts (ExecStartPre pve-cluster)
│       │   ├── systemd/pve-cluster-waynelab.conf  # Drop-in pve-cluster (self-heal, sin límite de reintentos)
│       │   ├── setup_host.sh
│       │   └── sysctl.conf
│       ├── pihole/              # install_pihole.sh + pihole.toml.example
│       ├── wireguard/           # WG + Caddy (VM 102); peers/cloudflare.env gitignored
│       └── edge/                # RPi 3b (no operativo aún)
│   └── voice/
│       ├── wake-word/           # Wake word "Mariano" (RunPod GPU Pod + Windows Docker CPU/NVIDIA)
│       └── speaker-id/          # Identificación de hablante (Colab + add-on HAOS)
├── home-assistant/              # HA configuration (modular !include pattern)
│   ├── configuration.yaml
│   ├── addons/
│   │   └── speaker-id-mariano/  # Add-on identificación de hablante (HAOS VM)
│   ├── includes/
│   │   ├── automations.yaml     # sensibilidad Mariano según TV (única)
│   │   ├── scripts.yaml
│   │   └── sensors.yaml
│   ├── packages/
│   │   └── tuya_watchdog.yaml   # watchdog light.luz_habitacion (tuya_local)
│   └── secrets.yaml.example
├── weather-intelligence/        # WIC v1 slim (Docker local; docs/wic.md)
├── voice-pipeline/              # Docker Compose STT/TTS (para RPi 3b cuando esté listo)
│   ├── docker-compose.yaml      # Whisper + Piper Wyoming
│   └── .env.example
├── moodboard/                   # DDR-001/002: moodboard estático + cuaderno /notes/ (uv venv propio; docs/moodboard.md)
├── job-finder/                  # FastAPI fases 1–7 + Safari Web Extension (analyze/fill)
│   ├── docker-compose.yaml      # límites 256 MiB / 0,5 CPU; bind 127.0.0.1:8473
│   └── .env.example
└── docs/                        # Arquitectura, guías, costes
    ├── ARCHITECTURE.md
    ├── pihole.md
    ├── wireguard.md
    ├── setup-desde-cero-ssd-pi5-haos.md
    ├── setup-from-scratch-headless.md
    ├── wake-word-mariano.md
    ├── runpod-train-mariano.md
    ├── runpod-train-mariano-movil.md
    ├── speaker-id-mariano.md
    ├── reservas-dhcp-bombillas-iot.md
    ├── tuya-watchdog.md
    ├── api-costs.md
    ├── job-finder.md
    ├── moodboard.md             # runbook moodboard + cuaderno
    └── ddr/                     # DDR-001 (moodboard) · DDR-002 (notas + ingesta móvil)
```

## Pendiente / Próximos pasos

- [x] Pi-hole VM (VMID 101 / `.53`): en producción — `verify_pihole.sh` OK — [docs/pihole.md](docs/pihole.md)
- [x] Pi-hole: Fase A (Mac DNS → `.53`) OK
- [ ] Pi-hole: Fase B (móvil) → Fase C cutover DNS del router (go/no-go en [docs/pihole.md](docs/pihole.md))
- [x] WireGuard VM 102 (`.55`) + Caddy + peers + DNAT UDP 51820 — en producción — [docs/wireguard.md](docs/wireguard.md)
- [x] Pi-hole local DNS `ha.waynehomelab.com` → `10.44.0.1` + HA Trust XFF (`192.168.1.55`)
- [x] HA HTTPS remoto vía WireGuard (`https://ha.waynehomelab.com` con túnel; `verify_wireguard.sh` OK)
- [ ] Weather Intelligence Center v1 slim: Docker local en el Mac (`weather-intelligence/`, rama `feature/wic-v1-slim`) — [docs/wic.md](docs/wic.md). Sin despliegue RPi/Caddy.
- [ ] RPi 3b: instalar DietPi + Docker + `voice-pipeline/` (Whisper+Piper) para descargar HA VM
- [x] Bombilla Antela (Dormitorio) en Tuya Local: `light.luz_habitacion` (`.118`). No agrupar con la lámpara del salón.
- [x] Watchdog Tuya (`packages/tuya_watchdog.yaml`) desplegado — [docs/tuya-watchdog.md](docs/tuya-watchdog.md)
- [ ] Bombilla Antela: reserva DHCP por MAC a `.118` en el router + ciclo de corriente (fuera de la LAN desde el 2026-10-28)
- [ ] Wake word personalizada «Mariano» — ver [docs/wake-word-mariano.md](docs/wake-word-mariano.md) y `infrastructure/voice/wake-word/`
- [x] Wake word "Mariano": infra en `infrastructure/voice/wake-word/` + runbook `docs/wake-word-mariano.md`
- [x] Captura de muestras personales (34 WAV Assist) + export `export_personal_samples.sh`
- [x] Disco Mac: `free_trainer_disk.sh --keep-personal` (TTS/features borrados; 34 WAV conservados)
- [x] Path RunPod (scripts + guías PC/móvil) + lecciones: volume **200 GB**, wrapper `tar --no-same-owner`
- [ ] Entrenar «Mariano» en **RunPod GPU Pod** (recomendado; 1× RTX 4090 on-demand; volume 200 GB)
  - Guía: [docs/runpod-train-mariano.md](docs/runpod-train-mariano.md) · móvil/iOS: [docs/runpod-train-mariano-movil.md](docs/runpod-train-mariano-movil.md)
  - Recargar **$20–25** mínimo (o **$50–55** como techo); Auto-pay **OFF**, alerta saldo **$10**
  - Probe/checklist: `setup_trainer_runpod.sh --dry-run`
  - Train + muestras: `train_mariano_runpod.sh` (`runpodctl send` → `/data/personal_samples`)
  - Kill switch: `--stop-after 48h`; **nunca Spot** ni Instant Cluster
  - Artefactos: `runpodctl receive` → `teardown_runpod_trainer.sh` (stop; `--delete-volume` opt-in) → `MWW_RUNPOD_DATA_DIR=$HOME/mww-runpod copy_model_from_trainer.sh`
- [ ] Fallback: Windows 11 + Docker **CPU** (RX 6750 XT; CUDA no aplica)
  - Transferir `infrastructure/voice/wake-word/personal_samples/*.wav` (gitignored, ~2 MB)
  - Probe: `probe_trainer_windows.ps1`
  - Setup: `setup_trainer_windows.ps1 -Cpu` o `setup_trainer_nvidia.sh --cpu`
  - Train: `train_mariano_windows.ps1 -Cpu` o `train_mariano_nvidia.sh --cpu`
  - Si aparece GPU NVIDIA local: omitir `-Cpu` (el script usa `--gpus all`)
- [x] Flashear Satellite1 con modelo Mariano (OTA 2026-09-10, ESPHome 2026.8.2). YAML: `api.encryption.key: !secret api_encryption_key` (PSK vivo; sin esto Device Builder se queda en `RequiresEncryptionAPIError`). `voice_assistant` usa `id: va` (no `!extend`).
- [ ] Satellite1: **un** flash USB-C para actualizar el bootloader (`Bootloader too old for OTA rollback`). El OTA ya instaló Mariano; USB solo da rollback. Kit: `pack_satellite1_usb.sh` → pendrive + cable al Satellite1. Guía: `infrastructure/voice/wake-word/esphome/USB_BOOTLOADER.md`
- [ ] Capturar muestras TV/voz y re-entrenar (`run_capture_workflow.sh retrain`)
  - Runbook: [docs/wake-word-mariano.md](docs/wake-word-mariano.md)
  - Scripts: `infrastructure/voice/wake-word/`
  - Entrenamiento: RunPod GPU Pod (`setup_trainer_runpod.sh`); fallback Windows Docker CPU (`setup_trainer_windows.ps1 -Cpu`); Mac solo si hay ≥ ~25 GB libres (`train_mariano_local.sh`)
- [ ] Asignar entidad `Lámpara` al área `Salón` en HA (para frases con «del salón»)
- [ ] Eliminar/renombrar escenas con nombres genéricos que confunden al intent de HA
- [ ] Gemini API como agente de conversación (cuando se quiera NLU más potente)
- [x] Speaker ID (perfiles de voz tipo Alexa): notebook Colab + add-on HAOS + runbook
  - Notebook: `infrastructure/voice/speaker-id/notebooks/train_speaker_profiles.ipynb`
  - Add-on: `home-assistant/addons/speaker-id-mariano/`
  - Runbook: [docs/speaker-id-mariano.md](docs/speaker-id-mariano.md)
- [ ] Enrolar voces de la casa en Colab y desplegar perfiles a `/share/speaker-id/`
- [ ] Instalar add-on `speaker-id-mariano` en HAOS VM y verificar `input_text.current_speaker`
- [x] Config HA modular alineada con Samba `/config` (`home-assistant/includes/`)
- [x] Limpieza docs obsoletas «Proyecto Charo» (FASE1, API/SETUP/TROUBLESHOOTING Charo, charo-core, deployment Pi4)
- [x] Job Finder fases 1–3 local: auth + UI de perfil, búsquedas, CV y respuestas (`job-finder/`, [docs/job-finder.md](docs/job-finder.md)).
- [x] Job Finder fase 4 (spike Safari): MV3 + inventario/fill seguro + Xcode macOS/iOS compilado; validado manualmente en Safari (DOM + gate `input[type=file]`).
- [x] Job Finder fase 5 (inventario genérico): grupos de radios, leyenda de fieldset, `select multiple`, shadow DOM abierto e iframes del mismo origen; fixture avanzada + tests Node.
- [x] Job Finder fases 6–7: tokens de extensión, `FormSession`, API `analyze`/`fill-result`, popup de revisión, never-fill de servidor y skip multipágina. Sigue en este repo (no extraer hasta F8 real o F14).
- [x] Moodboard (DDR-001/002) en `moodboard/`: fases 0–2 y 4–7 integradas en `develop` (una rama `feat/moodboard-*` por fase) — [docs/moodboard.md](docs/moodboard.md). Local en el Mac; sin despliegue (DDR-003).
- [ ] Moodboard: pruebas de Miguel (F3 2 semanas de uso → DDR-004; golden set real + modelo Ollama en `[agent] model`; captura/edición desde el iPhone) — checklist en [docs/moodboard.md](docs/moodboard.md)
- [ ] Job Finder fase 8: prueba real LinkedIn → ATS (checklist en [docs/job-finder.md](docs/job-finder.md)). No Docker en el host Proxmox hasta probe de RAM. No tocar Caddy/Pi-hole en fases 1–8.
