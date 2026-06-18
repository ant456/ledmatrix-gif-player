# GIF Player — Developer Notes

## Target hardware

- **Pi address:** 192.168.0.125
- **User:** ledpi
- **Plugin directory:** `~/LEDMatrix/plugin-repos/gif-player/`

## Deploying

Copy from Mac, then restart the service:

```bash
scp -r /Users/anthony/Downloads/gif-player/ ledpi@192.168.0.125:~/LEDMatrix/plugin-repos/gif-player/
ssh ledpi@192.168.0.125 "sudo systemctl restart ledmatrix"
```

The Pi cannot clone from GitHub directly (TLS issue), so scp is the only deploy path — do not suggest `git clone` or `git pull` on the Pi.

## First-run dependency install

Install these on the Pi manually **before** the first `systemctl start` — the LEDMatrix plugin loader has a short timeout and will fail if pip runs during load:

```bash
pip3 install flask Pillow paho-mqtt --break-system-packages
```

## Notes

- `library.json` and `uploads/` are runtime-generated on the Pi; don't overwrite them during deploy if you want to preserve the existing GIF library.
- The web portal runs on port 5007 by default: `http://192.168.0.125:5007`
