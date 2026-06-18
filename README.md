# GIF Player — LEDMatrix Plugin

Plays animated GIFs in your [LEDMatrix](https://github.com/ChuckBuilds/LEDMatrix) display rotation, one GIF per turn. Comes with its own web portal to upload, reorder, toggle, and delete your animations — no config file editing needed after setup.

GIFs are scaled automatically to whatever panel size your display reports, so the same library works on any matrix.

![Web upload portal](docs/portal-screenshot.png)

---

## Installation

### 1. Copy the plugin in

```bash
cp -r gif-player ~/LEDMatrix/plugin-repos/
```

### 2. Install dependencies

```bash
pip3 install flask Pillow --break-system-packages
```

> **Tip:** Install these manually *before* first start so the plugin loads
> cleanly on the first boot.

### 3. Add to `config/config.json`

```json
"gif-player": {
  "enabled": true,
  "portal_port": 5007,
  "fit_mode": "fit",
  "loops_per_turn": 1
}
```

### 4. Restart

```bash
sudo systemctl restart ledmatrix
```

---

## Using the Web Portal

Open it in any browser on your network:

```
http://<PI_IP>:5007
```

From there you can:

- **Upload** — drop in one or more `.gif` files (or tap to browse)
- **Reorder** — drag the rows by the handle; the rotation follows your order
- **Toggle** — flip the switch to rest a GIF without deleting it
- **Delete** — remove a GIF and its file for good

Changes take effect on the next rotation cycle — no restart needed.

---

## How GIFs Fit the Panel

Set `fit_mode` in config:

| Mode | Behavior |
|------|----------|
| `fit` | Preserve aspect ratio, letterbox to fit (default) |
| `stretch` | Stretch to fill the whole panel, ignoring aspect |
| `crop` | Scale to fill, cropping overflow (no bars) |

GIFs are scaled to the panel dimensions reported by the display manager, so this works on 64×32, 128×32, 128×64, or any other configuration.

---

## Configuration Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `enabled` | bool | `true` | Enable/disable plugin |
| `portal_port` | int | `5007` | Port for the web portal |
| `fit_mode` | string | `fit` | `fit` `stretch` `crop` |
| `loops_per_turn` | int | `1` | Times each GIF loops before the next plugin |
| `max_upload_mb` | int | `16` | Max upload size per file |

---

## How It Works

- Each enabled GIF plays for `loops_per_turn` full loops, then hands off to the next plugin in the rotation.
- Frames animate at their native per-frame durations (respects the GIF's own timing).
- Decoded frames are cached in memory after first play for smooth repeat playback.
- The library and order persist in `library.json`; uploaded files live in `uploads/`.

---

## License

GPL-3.0 — same as the [LEDMatrix](https://github.com/ChuckBuilds/LEDMatrix) project.
