"""
GIF Player Plugin for LEDMatrix

Plays animated GIFs in the display rotation, one GIF per turn. Includes a
web portal (its own Flask app) to upload, reorder, toggle, and delete GIFs.

GIFs are auto-scaled to whatever panel size the display reports, so the same
library works on any matrix configuration.

Storage layout (under the plugin directory):
    uploads/<id>.gif          — original uploaded file
    library.json              — ordered list of {id, name, enabled, added}
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from src.plugin_system.base_plugin import BasePlugin

# ── Optional Flask ────────────────────────────────────────────────────────────
try:
    from flask import Flask, request, jsonify, send_file, Response
    FLASK_AVAILABLE = True
except ImportError:
    FLASK_AVAILABLE = False


# ═══════════════════════════════════════════════════════════════════════════════
# Library entry
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class GifEntry:
    id:      str
    name:    str
    enabled: bool = True
    added:   float = field(default_factory=time.time)


# ═══════════════════════════════════════════════════════════════════════════════
# Frame cache — decode a GIF into scaled RGB frames + per-frame durations
# ═══════════════════════════════════════════════════════════════════════════════

class GifFrames:
    """Holds pre-scaled RGB frames and their durations for one GIF."""

    def __init__(self, frames: List[Image.Image], durations: List[float]):
        self.frames    = frames
        self.durations = durations
        self.count     = len(frames)
        self.total_ms  = sum(durations)

    @classmethod
    def load(cls, path: str, target_w: int, target_h: int,
             fit: str = "fit") -> Optional["GifFrames"]:
        try:
            img = Image.open(path)
        except Exception:
            return None

        frames:    List[Image.Image] = []
        durations: List[float]       = []

        try:
            frame_index = 0
            while True:
                img.seek(frame_index)
                frame = img.convert("RGB")
                scaled = cls._scale_frame(frame, target_w, target_h, fit)
                frames.append(scaled)
                dur = img.info.get("duration", 100)
                durations.append(max(20, float(dur)))  # clamp min 20ms
                frame_index += 1
        except EOFError:
            pass
        except Exception:
            if not frames:
                return None

        if not frames:
            return None
        return cls(frames, durations)

    @staticmethod
    def _scale_frame(frame: Image.Image, tw: int, th: int, fit: str) -> Image.Image:
        """Scale a single frame to the panel using the chosen fit mode."""
        fw, fh = frame.size
        canvas = Image.new("RGB", (tw, th), (0, 0, 0))

        if fit == "stretch":
            return frame.resize((tw, th), Image.LANCZOS)

        if fit == "crop":
            scale = max(tw / fw, th / fh)
            nw, nh = int(fw * scale), int(fh * scale)
            resized = frame.resize((nw, nh), Image.LANCZOS)
            left = (nw - tw) // 2
            top  = (nh - th) // 2
            return resized.crop((left, top, left + tw, top + th))

        # default: "fit" — preserve aspect, letterbox, center
        scale = min(tw / fw, th / fh)
        nw, nh = max(1, int(fw * scale)), max(1, int(fh * scale))
        resized = frame.resize((nw, nh), Image.LANCZOS)
        ox = (tw - nw) // 2
        oy = (th - nh) // 2
        canvas.paste(resized, (ox, oy))
        return canvas


# ═══════════════════════════════════════════════════════════════════════════════
# Plugin
# ═══════════════════════════════════════════════════════════════════════════════

class GifPlayerPlugin(BasePlugin):
    """Plays a rotating library of animated GIFs, with a web management portal."""

    def __init__(self, plugin_id, config, display_manager, cache_manager, plugin_manager):
        super().__init__(plugin_id, config, display_manager, cache_manager, plugin_manager)

        # Config
        self.portal_port: int   = int(config.get("portal_port", 5007))
        self.fit_mode:    str   = config.get("fit_mode", "fit")  # fit | stretch | crop
        self.loops_per_turn: int = int(config.get("loops_per_turn", 1))
        self.max_upload_mb:  int = int(config.get("max_upload_mb", 16))

        # Dimensions from the display manager (works on any panel size)
        self.W: int = display_manager.width
        self.H: int = display_manager.height

        # Paths
        self.plugin_dir   = Path(__file__).parent
        self.uploads_dir  = self.plugin_dir / "uploads"
        self.library_path = self.plugin_dir / "library.json"
        self.static_dir   = self.plugin_dir / "static"
        self.uploads_dir.mkdir(exist_ok=True)

        # Library + frame cache
        self._lib_lock   = threading.Lock()
        self._library: List[GifEntry] = self._load_library()
        self._frame_cache: Dict[str, GifFrames] = {}

        # Playback state
        self._play_order:   List[str] = []
        self._order_idx:    int   = 0
        self._cur_frames:   Optional[GifFrames] = None
        self._cur_frame_i:  int   = 0
        self._cur_loops:    int   = 0
        self._frame_started: float = 0.0
        self._cycle_done:   bool  = False

        # 60fps render mode
        self.enable_scrolling = True

        # Web portal
        if FLASK_AVAILABLE:
            self._start_portal()
        else:
            self.logger.warning("Flask not installed — GIF portal disabled. "
                                "Run: pip3 install flask --break-system-packages")

        self.logger.info("GIF Player ready  W=%d H=%d  portal=:%d  library=%d gifs",
                         self.W, self.H, self.portal_port, len(self._library))

    # ── Library persistence ───────────────────────────────────────────────────

    def _load_library(self) -> List[GifEntry]:
        if not self.library_path.exists():
            return []
        try:
            data = json.loads(self.library_path.read_text())
            return [GifEntry(**e) for e in data]
        except Exception as e:
            self.logger.error("Failed to load library.json: %s", e)
            return []

    def _save_library(self) -> None:
        try:
            self.library_path.write_text(
                json.dumps([asdict(e) for e in self._library], indent=2)
            )
        except Exception as e:
            self.logger.error("Failed to save library.json: %s", e)

    def _gif_path(self, gif_id: str) -> Path:
        return self.uploads_dir / f"{gif_id}.gif"

    # ── Frame cache ───────────────────────────────────────────────────────────

    def _get_frames(self, gif_id: str) -> Optional[GifFrames]:
        if gif_id in self._frame_cache:
            return self._frame_cache[gif_id]
        path = self._gif_path(gif_id)
        if not path.exists():
            return None
        frames = GifFrames.load(str(path), self.W, self.H, self.fit_mode)
        if frames:
            self._frame_cache[gif_id] = frames
        return frames

    def _invalidate_cache(self, gif_id: str) -> None:
        self._frame_cache.pop(gif_id, None)

    # ── BasePlugin interface ──────────────────────────────────────────────────

    def update(self) -> None:
        """Rebuild play order from enabled GIFs; advance to next GIF if needed."""
        with self._lib_lock:
            enabled_ids = [e.id for e in self._library if e.enabled]

        # If play order changed or empty, rebuild preserving position where possible
        if enabled_ids != self._play_order:
            self._play_order = enabled_ids
            if self._order_idx >= len(self._play_order):
                self._order_idx = 0

        # Load current GIF if we don't have one and the queue isn't empty
        if self._cur_frames is None and self._play_order:
            self._load_current()

    def _load_current(self) -> None:
        if not self._play_order:
            self._cur_frames = None
            return
        if self._order_idx >= len(self._play_order):
            self._order_idx = 0
        gif_id = self._play_order[self._order_idx]
        self._cur_frames    = self._get_frames(gif_id)
        self._cur_frame_i   = 0
        self._cur_loops     = 0
        self._frame_started = time.time()
        self._cycle_done    = False

    def _advance_gif(self) -> None:
        """Move to the next GIF in the play order."""
        self._order_idx = (self._order_idx + 1) % max(1, len(self._play_order))
        self._cur_frames = None
        self._cycle_done = True  # signal handoff after a full GIF turn

    def display(self, force_clear: bool = False) -> None:
        if self._cur_frames is None:
            if self._play_order:
                self._load_current()
            if self._cur_frames is None:
                self._show_empty()
                return

        frames = self._cur_frames
        now = time.time()

        # Show current frame
        img = frames.frames[self._cur_frame_i]
        self.display_manager.image = img.copy()
        try:
            from PIL import ImageDraw
            self.display_manager.draw = ImageDraw.Draw(self.display_manager.image)
        except Exception:
            pass
        self.display_manager.update_display()

        # Advance frame on its own duration
        frame_dur = frames.durations[self._cur_frame_i] / 1000.0
        if now - self._frame_started >= frame_dur:
            self._frame_started = now
            self._cur_frame_i += 1
            if self._cur_frame_i >= frames.count:
                self._cur_frame_i = 0
                self._cur_loops += 1
                if self._cur_loops >= self.loops_per_turn:
                    self._advance_gif()

    def get_display_duration(self) -> float:
        """Duration = however long it takes to play the GIF loops_per_turn times."""
        if self._cur_frames and self._cur_frames.total_ms > 0:
            secs = (self._cur_frames.total_ms / 1000.0) * self.loops_per_turn
            return max(2.0, secs)
        return self.config.get("display_duration", 10.0)

    def is_cycle_complete(self) -> bool:
        return self._cycle_done

    def reset_cycle_state(self) -> None:
        self._cycle_done = False

    def has_live_content(self) -> bool:
        return False

    def _show_empty(self) -> None:
        img = Image.new("RGB", (self.W, self.H), (0, 0, 0))
        self.display_manager.image = img
        try:
            from PIL import ImageDraw
            self.display_manager.draw = ImageDraw.Draw(img)
        except Exception:
            pass
        self.display_manager.update_display()

    # ── Web portal ────────────────────────────────────────────────────────────

    def _start_portal(self) -> None:
        app = Flask(f"gif_player_{self.plugin_id}")
        app.config["MAX_CONTENT_LENGTH"] = self.max_upload_mb * 1024 * 1024

        @app.route("/", methods=["GET"])
        def index():
            return Response(self._portal_html(), mimetype="text/html")

        @app.route("/api/gifs", methods=["GET"])
        def list_gifs():
            with self._lib_lock:
                return jsonify([asdict(e) for e in self._library])

        @app.route("/api/upload", methods=["POST"])
        def upload():
            if "file" not in request.files:
                return jsonify({"error": "No file provided"}), 400
            f = request.files["file"]
            if not f.filename:
                return jsonify({"error": "Empty filename"}), 400
            if not f.filename.lower().endswith(".gif"):
                return jsonify({"error": "Only .gif files are accepted"}), 400

            gif_id = uuid.uuid4().hex[:12]
            dest   = self._gif_path(gif_id)
            f.save(str(dest))

            # Validate it actually decodes
            test = GifFrames.load(str(dest), self.W, self.H, self.fit_mode)
            if test is None:
                try:
                    dest.unlink()
                except Exception:
                    pass
                return jsonify({"error": "That file could not be read as a GIF"}), 400

            name = os.path.splitext(os.path.basename(f.filename))[0][:40]
            entry = GifEntry(id=gif_id, name=name, enabled=True)
            with self._lib_lock:
                self._library.append(entry)
                self._save_library()
            self.logger.info("Uploaded GIF: %s (%s)", name, gif_id)
            return jsonify(asdict(entry)), 200

        @app.route("/api/gifs/<gif_id>/toggle", methods=["POST"])
        def toggle(gif_id):
            with self._lib_lock:
                for e in self._library:
                    if e.id == gif_id:
                        e.enabled = not e.enabled
                        self._save_library()
                        return jsonify(asdict(e)), 200
            return jsonify({"error": "Not found"}), 404

        @app.route("/api/gifs/<gif_id>", methods=["DELETE"])
        def delete(gif_id):
            with self._lib_lock:
                self._library = [e for e in self._library if e.id != gif_id]
                self._save_library()
            self._invalidate_cache(gif_id)
            try:
                self._gif_path(gif_id).unlink()
            except Exception:
                pass
            return jsonify({"status": "deleted"}), 200

        @app.route("/api/reorder", methods=["POST"])
        def reorder():
            data = request.get_json(force=True) or {}
            new_order = data.get("order", [])
            with self._lib_lock:
                by_id = {e.id: e for e in self._library}
                reordered = [by_id[i] for i in new_order if i in by_id]
                # Append any not mentioned (safety)
                for e in self._library:
                    if e.id not in new_order:
                        reordered.append(e)
                self._library = reordered
                self._save_library()
            return jsonify({"status": "ok"}), 200

        @app.route("/api/gifs/<gif_id>/preview", methods=["GET"])
        def preview(gif_id):
            path = self._gif_path(gif_id)
            if not path.exists():
                return jsonify({"error": "Not found"}), 404
            return send_file(str(path), mimetype="image/gif")

        def _run():
            import logging as _log
            _log.getLogger("werkzeug").setLevel(_log.ERROR)
            app.run(host="0.0.0.0", port=self.portal_port,
                    debug=False, use_reloader=False)

        threading.Thread(target=_run, daemon=True, name="gif-portal").start()
        self.logger.info("GIF portal started on port %d", self.portal_port)

    def _portal_html(self) -> str:
        # Served from static file so we keep the Python clean
        html_path = self.static_dir / "portal.html"
        if html_path.exists():
            return html_path.read_text()
        return "<h1>GIF Player</h1><p>portal.html missing from static/</p>"

    # ── Validation ────────────────────────────────────────────────────────────

    def validate_config(self) -> bool:
        if not super().validate_config():
            return False
        port = self.config.get("portal_port", 5007)
        if not isinstance(port, int) or not (1024 <= port <= 65535):
            self.logger.error("portal_port must be 1024-65535")
            return False
        fit = self.config.get("fit_mode", "fit")
        if fit not in ("fit", "stretch", "crop"):
            self.logger.error("fit_mode must be fit, stretch, or crop")
            return False
        return True
