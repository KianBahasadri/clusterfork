---
name: guaranine
description: Reference context for Kian's Guaranine K3s cluster (Kairos nodes over Tailscale, default ~/.kube/config access, OpenEBS local PVC storage, PodSecurity restricted rules, disabled/installed components, and networking constraints). Use when deploying workloads, configuring services, debugging cluster issues, or answering questions about the Guaranine cluster, or when invoked with /guaranine.
---

# Guaranine Cluster Reference

Guaranine is Kian's personal K3s cluster: a single cloud control-plane VM plus Linux laptop worker nodes connected exclusively over Tailscale. This skill provides cluster context so you can work with it accurately from any application repository.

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
