from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6 import QtCore, QtGui

from .image_io import animated_format, gif_payload, image_reader
from .theme import tokens


@dataclass(frozen=True)
class ImageKey:
    generation: int
    revision: int
    profile: str
    source: str
    name: str
    width: int
    height: int
    cover: bool
    path: Path | None = None
    animate: bool = False


@dataclass(frozen=True)
class CachedImage:
    pixmap: QtGui.QPixmap
    cost: int
    gif: bytes | None
    animation_format: str | None


def decode_image(cfg, key: ImageKey, path_for) -> tuple[QtGui.QImage, bytes | None, str | None]:
    return _decode_image(cfg, key, path_for)


def _decode_image(cfg, key: ImageKey, path_for) -> tuple[QtGui.QImage, bytes | None, str | None]:
    path = key.path if key.path is not None else path_for(cfg, key.name)
    if path is None:
        return QtGui.QImage(), None, None
    target = QtCore.QSize(key.width, key.height)
    aspect = QtCore.Qt.KeepAspectRatioByExpanding if key.cover else QtCore.Qt.KeepAspectRatio
    with image_reader(path) as reader:
        format_name = animated_format(reader) if key.cover else None
        gif = gif_payload(reader) if key.animate else None
        source = reader.size()
        if source.isValid():
            reader.setScaledSize(source.scaled(target, aspect))
        image = reader.read()
    if image.isNull():
        return image, None, None
    image = image.scaled(target, aspect, QtCore.Qt.SmoothTransformation)
    if key.cover:
        image = image.copy((image.width() - target.width()) // 2,
                           (image.height() - target.height()) // 2, target.width(), target.height())
    return image, gif, format_name


class ImageCache(QtCore.QObject):
    ready = QtCore.Signal(object)

    def __init__(self, runner, path_for, parent=None):
        super().__init__(parent)
        self.runner = runner
        self.path_for = path_for
        self._cache = OrderedDict()
        self._pending = OrderedDict()
        self._priority = set()
        self._active = {}
        self._tiles = OrderedDict()
        self._tile_done = set()
        self._generation = 0
        self._revisions = {}
        self._bytes = 0
        self._closed = False
        self._detail_key: ImageKey | None = None
        self._oversize_detail: CachedImage | None = None

    @property
    def byte_count(self) -> int:
        return self._bytes

    def _key(self, cfg, name, size, cover, path=None, animate=False):
        return ImageKey(self._generation, self._revisions.get(name, 0),
                        str(cfg.get("active_game_profile_id") or ""), str(cfg.get("mods_source_dir") or ""),
                        name, max(1, size.width()), max(1, size.height()), cover, path, animate)

    def set_tile_window(self, cfg, requests):
        snapshot = deepcopy(cfg)
        self._tiles = OrderedDict((self._key(cfg, name, size, True, *path), snapshot)
                                  for name, size, *path in requests)
        self._tile_done.intersection_update(self._tiles)
        for key in list(self._pending):
            if key.cover and key not in self._priority:
                self._pending.pop(key)
        self._dispatch()

    def _fill_tiles(self):
        for key, cfg in self._tiles.items():
            if len(self._pending) >= tokens.IMAGE_PENDING_LIMIT:
                break
            if key not in self._cache and key not in self._active and key not in self._tile_done:
                self._pending.setdefault(key, cfg)

    def request(self, cfg, name: str, size: QtCore.QSize, *, cover=False, priority=False,
                path: Path | None = None, animate=False):
        key = self._key(cfg, name, size, cover, path, animate)
        if animate and key != self._detail_key:
            self.clear_detail()
            self._detail_key = key
        if key == self._detail_key and self._oversize_detail is not None:
            return self._oversize_detail.pixmap
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key].pixmap
        if self._closed:
            return None
        if key not in self._active:
            self._pending[key] = deepcopy(cfg)
            if priority:
                self._priority.add(key)
                self._pending.move_to_end(key, last=False)
            elif key not in self._priority:
                self._pending.move_to_end(key)
            while len(self._pending) > tokens.IMAGE_PENDING_LIMIT:
                discarded = next((candidate for candidate in self._pending if candidate not in self._priority),
                                 next(reversed(self._pending)))
                self._pending.pop(discarded)
                self._priority.discard(discarded)
            self._dispatch()
        entry = self._oversize_detail if key == self._detail_key else None
        entry = entry or self._cache.get(key)
        return entry.pixmap if entry is not None else None

    def detail_gif(self) -> bytes | None:
        entry = self._oversize_detail or self._cache.get(self._detail_key)
        return entry.gif if entry is not None else None

    def animation_format(self, cfg, name: str, size: QtCore.QSize, *, cover=False,
                         path: Path | None = None) -> str | None:
        entry = self._cache.get(self._key(cfg, name, size, cover, path))
        return entry.animation_format if entry is not None else None

    def clear_detail(self) -> None:
        self._detail_key = None
        self._oversize_detail = None

    def _dispatch(self) -> None:
        self._fill_tiles()
        while self._pending and len(self._active) < tokens.IMAGE_WORKERS and not self._closed:
            key, cfg = self._pending.popitem(last=False)
            self._priority.discard(key)
            slot = next(slot for slot in range(tokens.IMAGE_WORKERS) if slot not in self._active.values())
            self._active[key] = slot
            self.runner.background(
                lambda cfg=cfg, key=key: decode_image(cfg, key, self.path_for),
                lambda result, error, key=key: self._completed(key, result, error),
                file_key=f"image-{slot}",
            )

    def _completed(self, key, result, error) -> None:
        self._active.pop(key, None)
        if self._closed:
            return
        if key.generation == self._generation and key.revision == self._revisions.get(key.name, 0):
            if key in self._tiles:
                self._tile_done.add(key)
            image, gif, format_name = result if error is None else (QtGui.QImage(), None, None)
            if not key.animate:
                gif = None
            pixmap = QtGui.QPixmap.fromImage(image) if error is None else QtGui.QPixmap()
            cost = max(1, pixmap.width() * pixmap.height() * max(1, pixmap.depth() // 8))
            cost += len(gif) if gif is not None else 0
            entry = CachedImage(pixmap, cost, gif, format_name)
            if cost <= tokens.IMAGE_CACHE_BYTES:
                self._cache[key] = entry
                self._bytes += cost
                while self._bytes > tokens.IMAGE_CACHE_BYTES or len(self._cache) > tokens.IMAGE_CACHE_ENTRIES:
                    _old, evicted = self._cache.popitem(last=False)
                    self._bytes -= evicted.cost
            elif key == self._detail_key:
                self._oversize_detail = entry
            self.ready.emit(key)
        self._dispatch()

    def invalidate(self, name: str) -> None:
        self._revisions[name] = self._revisions.get(name, 0) + 1
        if self._detail_key is not None and self._detail_key.name == name:
            self.clear_detail()
        for key in list(self._cache):
            if key.name == name:
                self._bytes -= self._cache.pop(key).cost
        for key in list(self._pending):
            if key.name == name:
                self._pending.pop(key)
                self._priority.discard(key)
        self._tiles = OrderedDict((self._key_for_revision(key), cfg) for key, cfg in self._tiles.items())
        self._tile_done = {key for key in self._tile_done if key.name != name}

    def _key_for_revision(self, key):
        return replace(key, revision=self._revisions.get(key.name, 0))

    def reset(self) -> None:
        self._generation += 1
        self.clear_detail()
        self._cache.clear()
        self._pending.clear()
        self._priority.clear()
        self._tiles.clear()
        self._tile_done.clear()
        self._revisions.clear()
        self._bytes = 0

    def shutdown(self) -> None:
        self._closed = True
        self.reset()
