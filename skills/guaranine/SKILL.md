---
name: guaranine
description: Reference context for Kian's Guaranine K3s cluster and existing self-hosted infrastructure/services (Kairos nodes over Tailscale, default ~/.kube/config access, OpenEBS local PVC and OVH S3 storage, PodSecurity restricted rules, disabled/installed components, networking constraints, @klever.lol Stalwart mail server, VPN, monitoring, ntfy notifications, and deployed apps). Use when deploying workloads, configuring services, debugging cluster issues, sending email, adding notifications/VPN/storage, or building apps/automations that might overlap with Kian's existing services, or when invoked with /guaranine.
---

# Guaranine Cluster Reference

Guaranine is Kian's personal K3s cluster: a single cloud control-plane VM plus Linux laptop worker nodes connected exclusively over Tailscale. This skill provides cluster context and an inventory of Kian's existing infrastructure and services so you can work with it accurately from any repository.

## Reuse Existing Infrastructure (Standing Rule)

- **Reuse before adding:** When building apps, automations, alerts, or services for Kian, reuse the existing infrastructure and services below rather than introducing new third-party SaaS providers or duplicate self-hosted services.
- **Email rule:** Any time email is sent, it must go through Kian's existing `@klever.lol` mail server (`stalwart` in the `mail` namespace) instead of setting up another mail provider or separate mail server.
- **Freshness & availability caveat:** This inventory changes over time and services run on personal/laptop hardware that can sleep, move, or be temporarily down. When unsure whether a service still exists, has updated config/endpoints, or is currently reachable, double-check live state (`./guaranine status`, `kubectl`, or the owning repo's docs) rather than assuming the list is exhaustive or currently up.

## Cluster Topology & Versions

- **Distribution:** K3s (`v1.37.1+k3s1`) on immutable Kairos/Hadron (`v4.4.0`).
- **Control plane:** Single K3s server on an OVH Public Cloud VM (`d2-2` in `BHS5`, 1 vCPU, 2 GB RAM, 25 GB local root disk) using SQLite on Kairos native persistence (`COS_PERSISTENT`). It carries `node-role.kubernetes.io/control-plane=true:NoSchedule`, so application pods schedule on workers.
- **Workers:** Wi-Fi laptops running Kairos + K3s agent (`systemd-networkd`, `systemd-resolved`, `wpa_supplicant`). Laptops may disconnect or sleep, and local disks do not follow rescheduled pods.
- **Cluster repo:** `/home/kian/guaranine` owns the OVH Terraform (`infra/ovh/main.tf`), Kairos node configs (`kairos/`), tailnet ACLs (`tailscale/policy.json`), and cluster manifests (`kubernetes/`). Per-app deployments belong in their own app repos, not `/home/kian/guaranine`.

## Operator Access & Secrets Boundary

- **Default `kubectl` / `helm` access:** `~/.kube/config` is already symlinked to the active cluster kubeconfig. Run plain `kubectl` / `helm` directly—do **not** pass `--kubeconfig` or set `KUBECONFIG` unless `GUARANINE_OPERATOR_DIR` is explicitly overridden to a different directory.
- **Operator directory:** `${GUARANINE_OPERATOR_DIR:-$HOME/.local/state/guaranine-kairos}` holds the authoritative `kubeconfig` and private cluster state.
- **Connectivity:** The operator machine must be connected to Tailscale (`100.64.0.0/10` routes preserved). The K3s API is only reachable over Tailscale (TCP `6443`).
- **Privacy rule:** Never copy `kubeconfig`, SSH keys, Tailscale/K3s tokens, `operator.yaml`, `.tfvars`, or `.tfstate` into any git repository or public output. Never commit app secrets (API keys, bot tokens) to Git; load them from Kubernetes `Secret` resources (K3s has `secrets-encryption: true` enabled).

## Application Storage (PVCs)

- **Default `StorageClass`:** `openebs-hostpath` (OpenEBS Local PV Hostpath, deployed in the `openebs` namespace via `/home/kian/guaranine/kubernetes/storage.yaml`; K3s's bundled `local-storage` stays disabled to avoid a second provisioner).
- **Dynamic provisioning:** Standard `ReadWriteOnce` `PersistentVolumeClaim`s can omit `storageClassName` and are dynamically provisioned under `/usr/local/openebs/local/pvc-<claim-uid>` (mode `0770`) with no manual SSH or directory preparation.
- **Scheduling (`WaitForFirstConsumer`):** Claims stay `Pending` until a consuming pod is scheduled. Use `nodeSelector` or node affinity if placement matters—do **not** set `nodeName`, which bypasses `WaitForFirstConsumer`. Once bound, PV node affinity pins future pods to that worker.
- **Non-root permissions:** Set `fsGroup` (matching the app's GID), `fsGroupChangePolicy: OnRootMismatch`, and `supplementalGroupsPolicy: Strict` on the pod `securityContext` so kubelet makes the mounted volume writable without world-writable dirs or root init containers.
- **Operational limits:**
  - **Local & non-replicated:** Data lives on one worker's `/usr/local` disk. If that laptop is offline, its stateful workload stays unavailable until the node returns or data is deliberately restored elsewhere.
  - **No quotas, online expansion, or snapshots:** Requested PVC sizes are declarative only; volumes share the worker's free space.
  - **`Retain` reclaim policy:** Deleting a PVC leaves the PV `Released` and keeps files on disk (automatic `Delete` / shell cleanup helpers are blocked by admission guards). Back up stateful data outside the worker and clean up released PVs deliberately.

## Components (Disabled vs. Installed)

`kairos/controlplane.yaml` disables K3s's bundled:
- `traefik` (no preinstalled Ingress controller)
- `servicelb` (no `LoadBalancer` IP provisioning)
- `local-storage` (replaced by `openebs-hostpath` above)
- `metrics-server` (no `kubectl top` unless installed)
- `gateway-api-crd`

Explicitly deployed via `/home/kian/guaranine/kubernetes/`:
- `openebs` (`storage.yaml` — OpenEBS Local PV Hostpath, default `openebs-hostpath` `StorageClass`)
- Native admission guards (`hardening.yaml`)
- `monitoring` (`monitoring.yaml` — Prometheus + Grafana)
- `flux-system` (`flux/` — minimal Flux GitOps)
- `kairos-operator` (`kairos-operator/` — OS upgrades)

Implications:
- Do not use `Service` type `LoadBalancer` or assume a preinstalled Ingress controller exists.
- There is no in-cluster container registry; workers pull images from a registry such as `ghcr.io` (use `imagePullSecrets` for private packages).

## Security & Networking Rules

- **PodSecurity (`restricted`):** Enforced (`enforce`, `audit`, `warn` at `latest`) across all namespaces except `kube-system` (and dedicated platform namespaces such as `openebs` and `kairos-operator`). Every workload container must:
  - Run as non-root (`runAsNonRoot: true`, and build Dockerfiles with a non-root user)
  - Set `allowPrivilegeEscalation: false`
  - Drop all capabilities (`capabilities: { drop: ["ALL"] }`)
  - Set `seccompProfile: { type: RuntimeDefault }`
  - Avoid privileged mode, `hostPath`, and host namespaces (`hostNetwork`, `hostPID`, `hostIPC`)
- **Namespace `NetworkPolicy`:** The `default` namespace has `default-deny` (Ingress + Egress) with only DNS (`kube-dns` TCP/UDP `53` in `kube-system`) allowed. Create a dedicated `Namespace` per app with its own `NetworkPolicy` allowing DNS plus only the specific ingress/egress that app requires.
- **Host firewalls:**
  - Host `nftables` drops unsolicited physical inbound traffic (aside from encrypted Tailscale UDP `41641` and optional controller-only public WireGuard ingress) and blocks pod/host egress to private/LAN/CGNAT/link-local ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`, `169.254.0.0/16`, plus dynamic DHCP attached subnets).
  - Inter-node traffic flows over `tailscale0` (Flannel VXLAN UDP `8472`, API TCP `6443`, kubelet TCP `10250`); ordinary public internet egress (e.g., HTTPS/WSS `443`) is allowed.
- **Exposing services:**
  - Outbound-only workloads (e.g., bots, workers, cron jobs) need no `Service` or exposure.
  - Private tailnet exposure uses a Tailscale Serve sidecar/gateway tagged `tag:guaranine-app-gateway` (`AllowFunnel` disabled), or `kubectl port-forward` for temporary local testing.
  - Public HTTPS exposure requires either a dedicated Funnel-permitted admin tag in `tailscale/policy.json` (e.g., `tag:guaranine-jellyfin`, `tag:guaranine-webhook-gateway`; general app gateways and ordinary members do not have Funnel permission) or a Cloudflare Tunnel (`cloudflared`) pod.

## Existing Infrastructure & Services

Concise inventory of verified infrastructure and services (point to owning repos for setup manuals and operator commands; never store secrets here):

- **Email (`klever.lol` Mail — `mail` namespace, `klever-lab/self-hosted` `apps/mail`):**
  - Self-hosted Stalwart Mail Server + Roundcube webmail behind private Tailscale HTTPS (`https://mail.tail3a78b9.ts.net` Roundcube `:443`; `:8443/admin` Stalwart Admin/JMAP). Inbound via Cloudflare Email Routing + HMAC-signed Cloudflare Tunnel bridge (`^/inbound$`, zero open SMTP ports); outbound relayed via Resend (`smtp.resend.com:465`) with DKIM/SPF/DMARC for `klever.lol`.
  - **Workload integration:** Mint a dedicated `@klever.lol` address (`./mail mint <name>` in `self-hosted`), store credentials in a Kubernetes `Secret`, label caller pods `mail.klever.lol/client: "true"`, and send via in-cluster `stalwart.mail.svc.cluster.local:587` (authenticated SMTP submission) or `http://stalwart.mail.svc.cluster.local:8080/jmap` (authenticated JMAP).
- **VPN & Private Networking:**
  - **Tailscale tailnet (`tail3a78b9.ts.net`):** Private encrypted overlay connecting operator machines, cluster nodes, and private app gateways (`tag:guaranine-app-gateway`).
  - **Friends VPN (`friends-vpn` namespace, `klever-lab/self-hosted` `apps/friends-vpn`):** Public WireGuard VPN on the OVH controller's public IPv4 UDP `31820` backed by a dedicated Windscribe tunnel, with self-service enrollment at `https://vpn.klever.lol` (managed via `./friends-vpn`).
- **Monitoring & Kiosk (`monitoring` namespace, `klever-lab/guaranine`):**
  - Prometheus, Grafana (`https://monitoring.tail3a78b9.ts.net`), `kube-state-metrics`, worker battery readers, and standalone Raspberry Pi display (`grafana-pi`, outside Kubernetes, which also proxies Roku ECP). Update the Grafana Services panel in `kubernetes/monitoring.yaml` when adding/retiring cluster web apps.
- **Object & Cluster Storage:**
  - In-cluster PVCs via `openebs-hostpath` (already detailed in Application Storage) plus OVH Public Cloud Object Storage (S3-compatible in `bhs`, provisioned via `klever-lab/guaranine` `infra/ovh-storage`, e.g., the versioned/encrypted Books bucket).
- **Phone Push Notifications (off-cluster, operator laptop over Tailscale — `kianbahasadri/clusterfork` `notify/`):**
  - Private `ntfy` server bound to localhost and the laptop's Tailscale IP (`http://100.123.102.71:2586`, topic `clusterfork`, see `clusterfork/docs/notifications-ntfy.md`).
- **Deployed Applications (avoid duplicating or colliding with namespaces/hostnames):**
  - **Symphony** (`symphony` namespace, `https://symphony.tail3a78b9.ts.net`, `kianbahasadri/symphony`) — Linear coding orchestrator & web UI (Prometheus scrapes `:8081`).
  - **KLEVER Academy** (`https://academy.klever.lol` via Cloudflare Tunnel, `klever-lab/klever-academy`) & **Argument Arena** (`argument-arena` namespace, `klever-lab/argument-arena`).
  - **Media & Books** (`klever-lab/self-hosted` + separate Jellyfin repo): **Jellyfin** (`https://streams.tail3a78b9.ts.net`, `tag:guaranine-jellyfin`), **Calibre-Web / K Books** (`https://books.tail3a78b9.ts.net`), **qBittorrent / VueTorrent** (`https://qbittorrent.tail3a78b9.ts.net`, behind Windscribe WireGuard + read-only Jellyfin file gateway), and **SABnzbd** (`https://usenet.tail3a78b9.ts.net`, plus `./althub` indexer CLI).
  - **TV Control Deck** (`https://tv.tail3a78b9.ts.net`, `klever-lab/self-hosted` `apps/tv`) — Roku TV web/API/CLI controller & alarm/timer scheduler via `grafana-pi`.
