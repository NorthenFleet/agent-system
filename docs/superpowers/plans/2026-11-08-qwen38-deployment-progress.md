# Qwen3.8 deployment progress — 2026-11-08

Plan: 2026-11-08-qwen38-3090-deployment.md. Status: INCOMPLETE, blocked by server network connectivity. User cannot currently access the physical network equipment.

## Verified

- Target abc@100.73.142.95: Ubuntu 25.10, RTX 3090 24GiB, driver 580.159.03, 350W, PCIe Gen3 x16; 123GiB RAM, 4.6TiB free disk.
- No gcc/g++/cmake/nvcc; Docker socket denied; sudo requires interactive authentication.
- User systemd running and Linger=yes.
- Default route and DNS gateway 192.168.137.1, server LAN IP 192.168.137.6. DNS resolution times out; gateway TCP/53 refuses connection. HTTPS to api.github.com and github.com also fails using fixed resolved addresses. Therefore DNS-only failure is not sufficient to explain the observed failures.
- Tailscale marks server online, but only DERP(nue) was observed. MacBook direct SSH intermittently times out. Mini to server TCP/22 sometimes succeeds. A temporary Mini-to-MacBook localhost SSH forward allowed commands, but bulk upload also failed. No root cause inside router/firewall confirmed.

## Prepared remotely

Directory: /home/abc/Workspace/qwen38-27b/

- config/baseline.env, config/mtp.env, config/active.env
- config/api-key, generated remotely with 0600 permissions, never printed/copied
- bin/start.sh, passed bash -n
- bench/smoke.py, passed Python syntax compilation; runtime test NOT run
- deploy/qwen38.service: user service template, NOT installed/enabled
- DEPLOYMENT.md and DEPLOYMENT-LOG.txt
- downloads/: incomplete small .partial files; no usable runtime or model installed

## Local artifacts for resume

- /tmp/qwen-llama-runtime.tar.gz: complete official b12201 CUDA 12.8 binary archive, SHA256 afbb0c9f796fd04c3696bcb72903d9509c1ab40df3a3e33d2dfa870787d3cf11 verified.
- /tmp/qwen-cudart.tar.gz: complete matching runtime archive, SHA256 db17380427c3431e290ed1654d9eafbf4f73f523f431cf1a869929a5161fa82a verified.
- /tmp/Qwen3.8-27B-UD-Q4_K_M.gguf: incomplete download paused with SIGINT; use curl -C - to resume and validate full SHA256 before use. Temporary files may be cleared by OS; check existence.
- Model source: unsloth/Qwen3.8-27B-GGUF revision 4ca720788d1e01f1bff70c033e0d0028fd02e502, expected size 16464440224 bytes, expected SHA256 322e194ff79741c7baa497c240f677f54b201b0efab44ca8e50f122b39123482.
- /tmp/qwen_remote.py, /tmp/qwen_upload.py, /tmp/qwen-prepare.py contain transfer/preparation helpers. Current helper points at the now-closed MacBook localhost:18022 forward, so recreate the tunnel or restore direct target address before reuse.
- MacBook /private/tmp/qwen38-deploy/download.sh and download.log record failed download attempts. Those attempts exited; do not resume stale script without checking connection path.

## Rulings

- Official CUDA 12.8 prebuilt archives replace source compilation; no host compiler or sudo available, no driver changes needed. Validate published digest and actual GPU load before accepting.
- Use user systemd with existing Linger=yes instead of system-wide systemd; verify restart and boot availability after installation.
- Keep deployment isolated in remote directory; existing local agent-system changes untouched. No git code implementation or unrelated branch changes.
- Network workarounds were temporary SSH forwarding only; no DNS/firewall/router changes and no private key copying. Created SSH control master and localhost:18022 tunnel closed on pause; model download paused, partial file kept.

## Remaining

Restore stable server network or an alternative reliable file-transfer path; resume/verify all downloads; extract runtime and generate runtime.env; run GPU load and smoke tests; baseline/MTP benchmarks; context/JSON/tools/cancellation/auth tests; user service activation and remote access; 30-minute soak/restart verification. No inference service is running and no performance result has been measured.
